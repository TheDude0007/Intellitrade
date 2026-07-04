"""
VMEDA Coordinator — runs multiple parallel Claude mesh orchestrator instances.

Each instance is an independent AgentMesh with its own concurrency slot.
Signals are dispatched via least-busy selection; overflow waits on the pool semaphore.
"""
import asyncio
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Awaitable

from app.config import get_settings
from app.agents.mesh import AgentMesh, FlowSignal, AlertDecision

logger = logging.getLogger(__name__)
settings = get_settings()

BroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class MeshInstance:
    instance_id: str
    mesh: AgentMesh
    active: bool = False
    jobs_completed: int = 0
    jobs_failed: int = 0
    last_job_at: str | None = None
    current_ticker: str | None = None


@dataclass
class MeshJobResult:
    instance_id: str
    decision: AlertDecision
    wait_ms: int
    duration_ms: int


class VMEDACoordinator:
    """
    Manages N parallel AgentMesh orchestrator instances.
    Instance count is controlled by VMEDA_MESH_INSTANCES (default 3).
    """

    def __init__(self, instance_count: int | None = None) -> None:
        count = instance_count or settings.vmeda_mesh_instances
        self._instance_count = max(1, count)
        self._instances: list[MeshInstance] = [
            MeshInstance(instance_id=f"mesh-{i:02d}", mesh=AgentMesh())
            for i in range(self._instance_count)
        ]
        self._semaphore = asyncio.Semaphore(self._instance_count)
        self._lock = asyncio.Lock()
        self._total_jobs = 0
        self._started_at = datetime.now(timezone.utc).isoformat()
        self._node_id = os.environ.get("FLY_ALLOC_ID", os.environ.get("HOSTNAME", "local"))

        logger.info(
            "VMEDA Coordinator: %d mesh instances on node %s",
            self._instance_count, self._node_id,
        )

    @property
    def instance_count(self) -> int:
        return self._instance_count

    @property
    def node_id(self) -> str:
        return self._node_id

    async def run_mesh(
        self,
        signal: FlowSignal,
        *,
        broadcast_fn: BroadcastFn | None = None,
    ) -> AlertDecision:
        """Dispatch a flow signal to the least-busy mesh instance."""
        if not settings.agent_mesh_enabled:
            return self._instances[0].mesh._heuristic_fallback(signal)

        wait_start = time.monotonic()
        async with self._semaphore:
            wait_ms = int((time.monotonic() - wait_start) * 1000)
            instance = await self._acquire_instance()
            job_id = str(uuid.uuid4())[:8]

            instance.active = True
            instance.current_ticker = signal.ticker
            self._total_jobs += 1

            if broadcast_fn:
                await broadcast_fn("vmeda_job_started", {
                    "job_id": job_id,
                    "instance_id": instance.instance_id,
                    "ticker": signal.ticker,
                    "wait_ms": wait_ms,
                    "node_id": self._node_id,
                })

            job_start = time.monotonic()
            try:
                decision = await instance.mesh.run(signal, broadcast_fn=broadcast_fn)
                instance.jobs_completed += 1
                instance.last_job_at = datetime.now(timezone.utc).isoformat()

                if broadcast_fn:
                    await broadcast_fn("vmeda_job_completed", {
                        "job_id": job_id,
                        "instance_id": instance.instance_id,
                        "ticker": signal.ticker,
                        "wait_ms": wait_ms,
                        "duration_ms": int((time.monotonic() - job_start) * 1000),
                        "confidence": decision.confidence,
                    })

                return decision
            except Exception as e:
                instance.jobs_failed += 1
                logger.error("VMEDA mesh job failed on %s: %s", instance.instance_id, e)
                if broadcast_fn:
                    await broadcast_fn("vmeda_job_failed", {
                        "job_id": job_id,
                        "instance_id": instance.instance_id,
                        "error": str(e),
                    })
                return instance.mesh._heuristic_fallback(signal)
            finally:
                instance.active = False
                instance.current_ticker = None

    async def _acquire_instance(self) -> MeshInstance:
        """Pick the least-busy instance (prefer idle, then lowest job count)."""
        async with self._lock:
            idle = [i for i in self._instances if not i.active]
            if idle:
                return idle[0]
            return min(self._instances, key=lambda i: i.jobs_completed)

    def status(self) -> dict[str, Any]:
        active = sum(1 for i in self._instances if i.active)
        return {
            "node_id": self._node_id,
            "instance_count": self._instance_count,
            "active_jobs": active,
            "total_jobs": self._total_jobs,
            "started_at": self._started_at,
            "mesh_enabled": settings.agent_mesh_enabled,
            "instances": [
                {
                    "id": i.instance_id,
                    "active": i.active,
                    "current_ticker": i.current_ticker,
                    "jobs_completed": i.jobs_completed,
                    "jobs_failed": i.jobs_failed,
                    "last_job_at": i.last_job_at,
                }
                for i in self._instances
            ],
        }


# Singleton — initialized at import with settings
vmeda_coordinator = VMEDACoordinator()
