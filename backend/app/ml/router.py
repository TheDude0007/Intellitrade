"""
ML router — model status, on-demand prediction, model reload.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Any

from app.core.deps import get_current_user
from app.db.models import User
from app.ml.predictor import flow_predictor

router = APIRouter(prefix="/ml", tags=["ml"])


class PredictionRequest(BaseModel):
    ticker: str
    side: str
    strike: float
    expiry: str
    dte: int
    premium: float
    volume: int
    open_interest: int
    implied_vol: float | None = None
    is_sweep: bool = False
    is_block: bool = False
    spot_price: float = 0.0
    score: float = 0.0


@router.get("/status")
async def ml_status(current_user: User = Depends(get_current_user)):
    return {
        "model_loaded": flow_predictor.is_model_loaded,
        "model_version": flow_predictor.model_version,
        "prediction_enabled": True,
        "feature_count": 22,
        "classes": ["bearish", "neutral", "bullish"],
    }


@router.post("/predict")
async def predict(
    req: PredictionRequest,
    current_user: User = Depends(get_current_user),
):
    flow = req.model_dump()
    direction, confidence = await flow_predictor.predict_async(flow)
    return {
        "ticker": req.ticker,
        "direction": direction,
        "confidence": confidence,
        "model_version": flow_predictor.model_version,
    }


@router.post("/reload")
async def reload_model(current_user: User = Depends(get_current_user)):
    """Hot-reload the ONNX model after an OTA update."""
    flow_predictor.reload_model()
    return {"reloaded": True, "model_version": flow_predictor.model_version}
