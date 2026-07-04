"""
IntelliTrade NEXUS — Main Application Entry Point

Background engines:
  - FlowScanner: options chain scanner (30s intervals)
  - AlertEngine: Redis Streams consumer → Claude mesh → alerts
  - CausalEngine: Granger causality graph updater (hourly)
  - WebSocket keepalive

Glass-box AI transparency: every agent deliberation is broadcast via
WebSocket as agent.event messages, visible in real-time to iOS clients.
"""
import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db.database import init_db, AsyncSessionLocal
from app.ws.hub import hub
from app.ws.streams import stream_bus
from app.flow.scanner import flow_scanner
from app.alerts.engine import alert_engine
from app.causal.engine import causal_engine

# Routers
from app.ws.router import router as ws_router
from app.auth.router import router as auth_router
from app.alerts.router import router as alerts_router
from app.flow.router import router as flow_router
from app.market.router import router as market_router
from app.chat.router import router as chat_router
from app.compete.router import router as compete_router
from app.agents.router import router as agents_router
from app.calendar.router import router as calendar_router
from app.users.router import router as users_router
from app.ml.router import router as ml_router
from app.causal.router import router as causal_router
from app.notifications.router import router as notifications_router
from app.watchlist.router import router as watchlist_router
from app.tournaments.router import router as tournaments_router
from app.vmeda.router import router as vmeda_router
from app.compete.router import get_leaderboard
from app.vmeda.coordinator import vmeda_coordinator
from app.alerts.outcome_tracker import outcome_tracker

settings = get_settings()
logging.basicConfig(
    level=logging.DEBUG if not settings.is_production else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        "IntelliTrade NEXUS starting (env=%s, mesh=%s, vmeda_instances=%d)",
        settings.app_env, settings.agent_mesh_enabled, settings.vmeda_mesh_instances,
    )

    await init_db()
    await _seed_default_channels()
    await stream_bus.connect()

    logger.info("Database + Redis initialized")

    tasks = [
        asyncio.create_task(flow_scanner.run(), name="flow-scanner"),
        asyncio.create_task(alert_engine.run(), name="alert-engine"),
        asyncio.create_task(causal_engine.run(), name="causal-engine"),
        asyncio.create_task(hub.run_keepalive(interval=30), name="ws-keepalive"),
        asyncio.create_task(outcome_tracker.run(), name="outcome-tracker"),
    ]
    logger.info("Background engines launched: %s", [t.get_name() for t in tasks])

    yield

    flow_scanner.stop()
    alert_engine.stop()
    causal_engine.stop()
    outcome_tracker.stop()
    for task in tasks:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    await stream_bus.disconnect()
    logger.info("NEXUS shut down cleanly")


async def _seed_default_channels() -> None:
    """Ensure the community always has at least its baseline channels."""
    from sqlalchemy import select
    from app.db.models import Channel

    defaults = [
        ("general", "General discussion", "general"),
        ("alerts", "Live trade alert callouts", "alerts"),
        ("analysis", "Chart & flow analysis", "analysis"),
    ]
    async with AsyncSessionLocal() as session:
        existing = (await session.execute(select(Channel.name))).scalars().all()
        for name, description, room_type in defaults:
            if name not in existing:
                session.add(Channel(
                    id=str(uuid.uuid4()), name=name, description=description,
                    room_type=room_type,
                ))
        await session.commit()


app = FastAPI(
    title="IntelliTrade NEXUS API",
    version="2.0.0",
    description="Agentic options intelligence — world's first multi-agent trading platform",
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if not settings.is_production else ["https://intellitrade.app"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(alerts_router)
app.include_router(flow_router)
app.include_router(market_router)
app.include_router(chat_router)
app.include_router(compete_router)
app.include_router(agents_router)
app.include_router(calendar_router)
app.include_router(ml_router)
app.include_router(causal_router)
app.include_router(notifications_router)
app.include_router(watchlist_router)
app.include_router(tournaments_router)
app.include_router(vmeda_router)

# iOS's ITEndpoint hits bare `/leaderboard` (no /compete prefix); alias it to
# the same handler rather than duplicating the query logic.
app.add_api_route("/leaderboard", get_leaderboard, methods=["GET"], tags=["compete"])


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "version": "2.0.0",
        "env": settings.app_env,
        "ws_connections": hub.total_connections,
        "active_users": hub.active_users,
        "redis_connected": stream_bus.connected,
        "mesh_enabled": settings.agent_mesh_enabled,
        "vmeda": {
            "mesh_instances": settings.vmeda_mesh_instances,
            "active_jobs": vmeda_coordinator.status()["active_jobs"],
            "node_id": vmeda_coordinator.node_id,
        },
    }


@app.get("/")
async def root():
    return {
        "name": "IntelliTrade NEXUS API",
        "version": "2.0.0",
        "innovations": [
            "Claude multi-agent mesh (8 agents, glass-box transparency)",
            "Predictive flow ML (ONNX + CoreML)",
            "TimescaleDB hypertables",
            "Redis Streams event bus",
            "Institutional DNA fingerprinting",
            "Causal market graph",
            "AI Dungeon Master quests",
            "VMEDA multi-instance orchestration (Claude Code integration)",
        ],
    }
