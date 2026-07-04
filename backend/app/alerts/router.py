from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, desc, and_
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone
import uuid

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import Alert, AlertReaction, TradeStatus, User

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("")
async def list_alerts(
    ticker: str | None = None,
    status: str | None = None,
    min_confidence: float = 0.0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conditions = []
    if ticker:
        conditions.append(Alert.ticker == ticker.upper())
    if status:
        conditions.append(Alert.trade_status == status)
    if min_confidence > 0:
        conditions.append(Alert.orchestrator_confidence >= min_confidence)

    q = select(Alert).order_by(desc(Alert.created_at)).limit(min(limit, 200))
    if conditions:
        q = q.where(and_(*conditions))
    result = await db.execute(q)
    alerts = result.scalars().all()
    return page_out([_serialize(a) for a in alerts])


@router.get("/{alert_id}")
async def get_alert(
    alert_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Alert).where(Alert.id == alert_id))
    alert = result.scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    return _serialize(alert, include_deliberation=True)


@router.post("/{alert_id}/react")
async def react(
    alert_id: str,
    emoji: str = Query(..., max_length=8),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    reaction = AlertReaction(
        id=str(uuid.uuid4()), alert_id=alert_id,
        user_id=current_user.id, emoji=emoji,
    )
    db.add(reaction)
    await db.commit()
    return {"ok": True}


@router.patch("/{alert_id}/close")
async def close_alert(
    alert_id: str,
    pnl_percentage: float | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Alert).where(Alert.id == alert_id))
    alert = result.scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    alert.trade_status = TradeStatus.closed
    alert.closed_at = datetime.now(timezone.utc)
    if pnl_percentage is not None:
        alert.pnl_percentage = pnl_percentage
    await db.commit()
    return {"ok": True, "closed_at": alert.closed_at.isoformat()}


def _serialize(a: Alert, include_deliberation: bool = False) -> dict:
    data = {
        "id": a.id, "ticker": a.ticker,
        "securityType": a.security_type.value,
        "fillPrice": a.fill_price, "targetPrice": a.target_price,
        "stopPrice": a.stop_price, "tradeStatus": a.trade_status.value,
        "pnlPercentage": a.pnl_percentage,
        "riskLevel": a.risk_level.value, "timeHorizon": a.time_horizon.value,
        "sentiment": a.sentiment.value, "rationale": a.rationale,
        "flowScore": a.flow_score, "confidence": a.orchestrator_confidence,
        "institutionalMatch": a.institutional_match,
        "meshDurationMs": a.mesh_duration_ms,
        "hasMeshDeliberation": a.agent_deliberation is not None,
        "strike": a.strike, "expiry": a.expiry, "dte": a.dte,
        "optionSide": a.option_side,
        "executionTime": a.execution_time.isoformat(),
        "closedAt": a.closed_at.isoformat() if a.closed_at else None,
        "createdAt": a.created_at.isoformat(),
    }
    if include_deliberation and a.agent_deliberation:
        data["agentDeliberation"] = a.agent_deliberation
    return data
