"""
Agents router — real-time mesh status, glass-box deliberation feed, manual trigger.
"""
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import AgentEvent, OptionsFlow, User
from app.config import get_settings

router = APIRouter(prefix="/agents", tags=["agents"])
settings = get_settings()

# Live agent registry
_REGISTRY: dict[str, dict[str, Any]] = {
    "orchestrator": {
        "type": "orchestrator", "displayName": "Orchestrator",
        "model": settings.agent_orchestrator_model,
        "description": "Synthesizes all worker findings into final AlertDecision",
        "status": "active", "icon": "brain.fill",
        "config": {"maxTokens": settings.agent_max_tokens, "timeout": settings.agent_mesh_timeout_seconds},
    },
    "context_agent": {
        "type": "context_agent", "displayName": "Context Agent",
        "model": settings.agent_worker_model,
        "description": "News, earnings dates, and catalyst detection",
        "status": "active", "icon": "newspaper.fill",
    },
    "greeks_agent": {
        "type": "greeks_agent", "displayName": "Greeks Agent",
        "model": settings.agent_worker_model,
        "description": "IV surface, term structure, and greeks analysis",
        "status": "active", "icon": "function",
    },
    "sentiment_agent": {
        "type": "sentiment_agent", "displayName": "Sentiment Agent",
        "model": settings.agent_worker_model,
        "description": "Put/call ratio, flow skew, smart-money vs. retail divergence",
        "status": "active", "icon": "gauge.with.needle.fill",
    },
    "macro_agent": {
        "type": "macro_agent", "displayName": "Macro Agent",
        "model": settings.agent_worker_model,
        "description": "Market regime detection and macro calendar context",
        "status": "active", "icon": "globe.americas.fill",
    },
    "risk_agent": {
        "type": "risk_agent", "displayName": "Risk Agent",
        "model": settings.agent_worker_model,
        "description": "Stop loss, target, and risk classification",
        "status": "active", "icon": "shield.fill",
    },
    "dna_agent": {
        "type": "dna_agent", "displayName": "DNA Agent",
        "model": settings.agent_worker_model,
        "description": "Institutional pattern matching (Goldman, Citadel, SoftBank...)",
        "status": "active", "icon": "dna",
    },
    "narrator_agent": {
        "type": "narrator_agent", "displayName": "Narrator (AI DM)",
        "model": settings.agent_worker_model,
        "description": "AI Dungeon Master — generates Trader Realms quest narratives from market events",
        "status": "active", "icon": "book.fill",
    },
    "flow_scanner": {
        "type": "flow_scanner", "displayName": "Flow Scanner",
        "model": "heuristic+yfinance",
        "description": "Options chain scanner with Black-Scholes IV and multi-factor scoring",
        "status": "active", "icon": "waveform.path.ecg",
        "config": {
            "minPremium": settings.flow_min_premium,
            "minVolOiRatio": settings.flow_min_vol_oi_ratio,
            "scoreThreshold": settings.flow_score_threshold,
            "meshThreshold": settings.flow_agent_mesh_threshold,
            "scanIntervalSeconds": settings.flow_scan_interval_seconds,
        },
    },
    "causal_engine": {
        "type": "causal_engine", "displayName": "Causal Engine",
        "model": "granger+ols",
        "description": "Granger causality tests — builds the live causal market graph",
        "status": "active", "icon": "arrow.triangle.branch",
        "config": {"windowMinutes": settings.causal_window_minutes, "updateIntervalSeconds": 300},
    },
}


@router.get("")
async def list_agents(current_user: User = Depends(get_current_user)):
    return page_out(list(_REGISTRY.values()))


@router.get("/signals")
async def get_agent_signals(
    limit: int = 20,
    current_user: User = Depends(get_current_user),
):
    """
    NOTE: iOS's AgentSignal/AgentType model (scalper/swingTrader/trendFollower/
    optionsTrader) predates the NEXUS mesh rewrite and doesn't correspond to any
    concept this backend actually produces (the mesh emits AgentEvent glass-box
    deliberations from `orchestrator`/`context_agent`/etc., not per-persona
    directional signals). Returning an honest empty list rather than fabricating
    data until that product-model gap is resolved. Route must stay ahead of
    `/{agent_type}` below, which would otherwise 404 "signals" as an agent type.
    """
    return page_out([])


@router.get("/{agent_type}")
async def get_agent(agent_type: str, current_user: User = Depends(get_current_user)):
    agent = _REGISTRY.get(agent_type)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.get("/events/recent")
async def get_recent_events(
    limit: int = 50,
    ticker: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Recent agent mesh deliberation events — powers the glass-box UI."""
    q = select(AgentEvent).order_by(desc(AgentEvent.created_at)).limit(limit)
    if ticker:
        q = q.where(AgentEvent.ticker == ticker.upper())
    result = await db.execute(q)
    events = result.scalars().all()
    return page_out([
        {
            "id": e.id, "eventType": e.event_type.value,
            "agentName": e.agent_name, "ticker": e.ticker,
            "durationMs": e.duration_ms, "payload": e.payload,
            "createdAt": e.created_at.isoformat(),
        }
        for e in events
    ])


@router.post("/mesh/trigger")
async def trigger_mesh(
    flow_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Manually trigger the agent mesh on a specific flow (for demo/testing)."""
    from app.agents.mesh import agent_mesh, FlowSignal
    from app.ws.hub import hub, WSEvent, WSEventType

    result = await db.execute(select(OptionsFlow).where(OptionsFlow.id == flow_id))
    flow = result.scalar_one_or_none()
    if not flow:
        raise HTTPException(status_code=404, detail="Flow not found")

    signal = FlowSignal(
        flow_id=flow.id, ticker=flow.ticker, side=flow.side.value,
        strike=flow.strike, expiry=flow.expiry, dte=flow.dte,
        premium=flow.premium, volume=flow.volume, open_interest=flow.open_interest,
        implied_vol=flow.implied_vol, is_sweep=flow.is_sweep, score=flow.score,
        spot_price=float(flow.spot_price or 0), sentiment=flow.sentiment.value,
    )

    async def broadcast_fn(event_type: str, payload: dict):
        await hub.broadcast(WSEvent(type=WSEventType.AGENT_EVENT, payload={
            "event_type": event_type, **payload
        }))

    decision = await agent_mesh.run(signal, broadcast_fn=broadcast_fn)
    return {
        "flow_id": flow_id,
        "decision": {
            "should_alert": decision.should_alert,
            "confidence": decision.confidence,
            "rationale": decision.rationale,
            "risk_level": decision.risk_level,
            "institutional_match": decision.institutional_match,
            "duration_ms": decision.total_duration_ms,
        },
        "agent_summaries": decision.agent_summaries,
    }
