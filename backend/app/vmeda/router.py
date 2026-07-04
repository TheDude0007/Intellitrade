"""
VMEDA API — orchestration status, mesh pool control, Claude Code automation.
"""
import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.db.models import User
from app.config import get_settings
from app.vmeda.coordinator import vmeda_coordinator
from app.vmeda.claude_code import claude_code_bridge, AutomationTask
from app.vmeda.layers import VMEDALayer, PlatformTarget, LAYER_DESCRIPTIONS, LayerStatus
from app.ws.streams import stream_bus

router = APIRouter(prefix="/vmeda", tags=["vmeda"])
settings = get_settings()

# In-memory release pipeline status (per-node)
_pipeline_status: dict[str, Any] = {"running": False, "last_result": None}


class ReleaseRequest(BaseModel):
    platforms: list[PlatformTarget] = Field(
        default=[PlatformTarget.BACKEND, PlatformTarget.IOS, PlatformTarget.WEB, PlatformTarget.MACOS]
    )


class AutomationRequest(BaseModel):
    platform: PlatformTarget
    task: AutomationTask
    prompt: str | None = None


@router.get("/status")
async def vmeda_status(current_user: User = Depends(get_current_user)):
    """Full VMEDA orchestration layer status."""
    mesh_status = vmeda_coordinator.status()
    layers = [
        LayerStatus(
            layer=VMEDALayer.MESH,
            healthy=settings.agent_mesh_enabled,
            instances=mesh_status["instance_count"],
            active_jobs=mesh_status["active_jobs"],
            metadata=mesh_status,
        ),
        LayerStatus(
            layer=VMEDALayer.EVENT,
            healthy=stream_bus.connected,
            instances=1,
            metadata={"redis_connected": stream_bus.connected},
        ),
        LayerStatus(
            layer=VMEDALayer.AUTOMATION,
            healthy=claude_code_bridge.available,
            metadata={
                "cli_path": claude_code_bridge.cli_path,
                "enabled": settings.claude_code_enabled,
            },
        ),
        LayerStatus(
            layer=VMEDALayer.VIEWPORT,
            healthy=True,
            instances=4,
            metadata={
                "platforms": [p.value for p in PlatformTarget],
            },
        ),
        LayerStatus(
            layer=VMEDALayer.DEPLOYMENT,
            healthy=True,
            metadata={
                "fly_app": "intellitrade-nexus",
                "pipeline_running": _pipeline_status["running"],
                "last_result": _pipeline_status.get("last_result"),
            },
        ),
    ]

    return {
        "node_id": mesh_status["node_id"],
        "layers": [
            {
                "layer": ls.layer.value,
                "description": LAYER_DESCRIPTIONS[ls.layer],
                "healthy": ls.healthy,
                "instances": ls.instances,
                "active_jobs": ls.active_jobs,
                "metadata": ls.metadata,
            }
            for ls in layers
        ],
        "config": {
            "mesh_instances": settings.vmeda_mesh_instances,
            "mesh_enabled": settings.agent_mesh_enabled,
            "claude_code_enabled": settings.claude_code_enabled,
        },
    }


@router.get("/mesh")
async def mesh_pool_status(current_user: User = Depends(get_current_user)):
    """Mesh orchestrator instance pool details."""
    return vmeda_coordinator.status()


@router.post("/release")
async def trigger_release(
    body: ReleaseRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """
    Trigger VMEDA multi-platform release pipeline via Claude Code automation.
    Runs asynchronously — poll /vmeda/status for pipeline state.
    """
    if not claude_code_bridge.available:
        raise HTTPException(
            status_code=503,
            detail="Claude Code CLI not available. Install: npm i -g @anthropic-ai/claude-code",
        )
    if _pipeline_status["running"]:
        raise HTTPException(status_code=409, detail="Release pipeline already running")

    async def _run():
        _pipeline_status["running"] = True
        try:
            result = await claude_code_bridge.run_release_pipeline(body.platforms)
            _pipeline_status["last_result"] = result
        finally:
            _pipeline_status["running"] = False

    background_tasks.add_task(_run)
    return {
        "status": "started",
        "platforms": [p.value for p in body.platforms],
        "message": "VMEDA release pipeline started. Poll GET /vmeda/status for progress.",
    }


@router.post("/automate")
async def run_automation(
    body: AutomationRequest,
    current_user: User = Depends(get_current_user),
):
    """Run a single Claude Code automation task for a platform."""
    if not claude_code_bridge.available:
        raise HTTPException(status_code=503, detail="Claude Code CLI not available")

    result = await claude_code_bridge.run_task(
        body.platform, body.task, custom_prompt=body.prompt,
    )
    return {
        "platform": result.platform.value,
        "task": result.task.value,
        "success": result.success,
        "skipped": result.skipped,
        "skip_reason": result.skip_reason,
        "duration_ms": result.duration_ms,
        "output": result.output,
        "ran_at": result.ran_at,
    }


@router.get("/platforms")
async def list_platforms(current_user: User = Depends(get_current_user)):
    """Registered platform targets for VMEDA release."""
    from app.vmeda.layers import PLATFORM_PATHS
    return {
        "platforms": [
            {"target": p.value, "path": PLATFORM_PATHS.get(p, ""), "layer": VMEDALayer.VIEWPORT.value}
            for p in PlatformTarget
        ]
    }
