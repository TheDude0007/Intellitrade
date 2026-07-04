from datetime import timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, and_

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import OptionsFlow, User
from app.ml.predictor import flow_predictor
from app.causal.engine import causal_engine

router = APIRouter(prefix="/flow", tags=["flow"])


@router.get("")
async def list_flows(
    ticker: str | None = None,
    side: str | None = None,
    min_score: float = 0.0,
    min_premium: float = 0.0,
    is_sweep: bool | None = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conditions = []
    if ticker:
        conditions.append(OptionsFlow.ticker == ticker.upper())
    if side:
        conditions.append(OptionsFlow.side == side)
    if min_score > 0:
        conditions.append(OptionsFlow.score >= min_score)
    if min_premium > 0:
        conditions.append(OptionsFlow.premium >= min_premium)
    if is_sweep is not None:
        conditions.append(OptionsFlow.is_sweep == is_sweep)

    q = select(OptionsFlow).order_by(desc(OptionsFlow.detected_at)).limit(min(limit, 200))
    if conditions:
        q = q.where(and_(*conditions))

    result = await db.execute(q)
    flows = result.scalars().all()
    return page_out([_serialize(f) for f in flows])


@router.get("/{flow_id}")
async def get_flow(
    flow_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(OptionsFlow).where(OptionsFlow.id == flow_id))
    flow = result.scalar_one_or_none()
    if not flow:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Flow not found")
    serialized = _serialize(flow)
    # Attach live causal downstream
    serialized["causal_downstream"] = causal_engine.get_downstream(flow.ticker)
    return serialized


@router.get("/{flow_id}/predict")
async def predict_flow(
    flow_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(OptionsFlow).where(OptionsFlow.id == flow_id))
    flow = result.scalar_one_or_none()
    if not flow:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Flow not found")
    direction, confidence = await flow_predictor.predict_async(_serialize(flow))
    return {
        "flow_id": flow_id,
        "ticker": flow.ticker,
        "ml_prediction": direction,
        "ml_confidence": confidence,
        "model_version": flow_predictor.model_version,
    }


def _serialize(f: OptionsFlow) -> dict:
    detected_at = f.detected_at.replace(tzinfo=timezone.utc) if f.detected_at.tzinfo is None else f.detected_at
    return {
        "id": f.id, "ticker": f.ticker, "strike": f.strike,
        # iOS's OptionsFlowEntry decodes these under different names/types than
        # the raw column: optionType (not side), expiration as a full Date (not
        # a bare "YYYY-MM-DD" string), timestamp (not detectedAt), plus isUnusual.
        "option_type": f.side.value,
        "expiration": f"{f.expiry}T00:00:00Z",
        "expiry": f.expiry, "dte": f.dte, "side": f.side.value,
        "premium": f.premium, "volume": f.volume, "openInterest": f.open_interest,
        "impliedVolatility": f.implied_vol,
        "impliedVol": f.implied_vol, "ivPercentile": f.iv_percentile, "ivRank": f.iv_rank,
        "delta": f.delta, "gamma": f.gamma, "theta": f.theta, "vega": f.vega,
        "isSweep": f.is_sweep, "isBlock": f.is_block,
        "is_unusual": f.is_sweep or f.is_block,
        "sentiment": f.sentiment.value, "score": f.score,
        "spotPrice": f.spot_price, "source": f.source,
        "mlPrediction": f.ml_prediction, "mlConfidence": f.ml_confidence,
        "institutionalMatch": f.institutional_match,
        "institutionalConfidence": f.institutional_confidence,
        "marketRegime": f.market_regime.value if f.market_regime else None,
        "vixAtDetection": f.vix_at_detection,
        "detectedAt": f.detected_at.isoformat(),
        "timestamp": detected_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
