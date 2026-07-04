"""
IntelliTrade NEXUS — Predictive Flow ML Engine

Two inference paths:
  1. ONNX model (server): loaded from disk, ~5ms per prediction
  2. Heuristic fallback: when model not yet trained

Feature vector (22 features) matches CoreML model exported for iOS.
When a new model is trained, it's exported to both ONNX (server) and
.mlpackage (iOS OTA update via S3/R2).

Self-improvement loop:
  Every 7 days a training job runs (Modal or local):
    1. Pull flow→outcome pairs from TimescaleDB
    2. Fine-tune on outcomes (closed alerts → realized P&L)
    3. Export new ONNX + CoreML
    4. Atomically swap model in memory + push .mlpackage to R2
"""
import asyncio
import logging
import numpy as np
from pathlib import Path
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


# ─── Feature Engineering ─────────────────────────────────────────────────────

def build_feature_vector(flow: dict[str, Any]) -> np.ndarray:
    """
    22-feature vector identical to the CoreML model's input.
    Any change here must be mirrored in ml/training/feature_schema.py
    and the Swift CoreML wrapper.
    """
    premium = float(flow.get("premium", 0))
    volume = int(flow.get("volume", 0))
    oi = max(int(flow.get("open_interest", 1)), 1)
    dte = int(flow.get("dte", 30))
    score = float(flow.get("score", 0))
    spot = float(flow.get("spot_price") or 0)
    strike = float(flow.get("strike", 0))
    iv = float(flow.get("implied_vol") or 0)
    is_sweep = float(bool(flow.get("is_sweep", False)))
    is_block = float(bool(flow.get("is_block", False)))
    side_call = float(flow.get("side", "call") == "call")
    delta = float(flow.get("delta") or 0)
    gamma = float(flow.get("gamma") or 0)
    theta = float(flow.get("theta") or 0)
    vega = float(flow.get("vega") or 0)
    vol_oi = volume / oi
    moneyness = (spot / strike) if strike > 0 else 1.0
    premium_log = np.log1p(premium)
    dte_norm = min(dte / 90.0, 1.0)
    iv_norm = min(iv, 2.0) / 2.0
    score_norm = score / 100.0
    vix = float(flow.get("vix_at_detection") or 20.0)
    vix_norm = min(vix / 50.0, 1.0)

    return np.array([
        premium_log, vol_oi, dte_norm, score_norm, side_call,
        is_sweep, is_block, moneyness, iv_norm, delta,
        gamma, theta, vega, vix_norm, 0.0,   # 14: placeholder sector
        0.0, 0.0, 0.0, 0.0, 0.0,             # 15-19: regime one-hot
        0.0, 0.0,                              # 20-21: hour-of-day sin/cos
    ], dtype=np.float32)


def enrich_feature_vector(vec: np.ndarray, flow: dict) -> np.ndarray:
    """Add time and regime features to the base vector."""
    from datetime import datetime, timezone
    import math

    detected = flow.get("detected_at", "")
    if detected:
        try:
            dt = datetime.fromisoformat(detected.replace("Z", "+00:00"))
            hour = dt.hour + dt.minute / 60.0
            vec[20] = math.sin(2 * math.pi * hour / 24)
            vec[21] = math.cos(2 * math.pi * hour / 24)
        except Exception:
            pass

    regime = flow.get("market_regime", "ranging")
    regime_map = {
        "bull_trending": 15, "bear_trending": 16,
        "ranging": 17, "high_volatility": 18, "low_volatility": 19,
    }
    if regime in regime_map:
        vec[regime_map[regime]] = 1.0

    return vec


# ─── ONNX Predictor ───────────────────────────────────────────────────────────

class FlowPredictor:
    """
    Wraps the ONNX flow prediction model.
    Falls back to heuristic if model is not available.
    """

    _CLASSES = ["bearish", "neutral", "bullish"]

    def __init__(self) -> None:
        self._session = None
        self._model_version = "none"
        self._load_model()

    def _load_model(self) -> None:
        model_path = Path(settings.ml_model_path)
        if not model_path.exists():
            logger.info("FlowPredictor: no ONNX model at %s — using heuristic", model_path)
            return
        try:
            import onnxruntime as ort
            self._session = ort.InferenceSession(
                str(model_path),
                providers=["CPUExecutionProvider"],
            )
            self._model_version = model_path.stem
            logger.info("FlowPredictor: loaded ONNX model %s", self._model_version)
        except Exception as e:
            logger.warning("FlowPredictor: ONNX load failed (%s) — using heuristic", e)

    def predict(self, flow: dict[str, Any]) -> tuple[str, float]:
        """
        Returns (direction, confidence) where direction is 'bullish'|'bearish'|'neutral'.
        """
        if not settings.ml_prediction_enabled:
            return "neutral", 0.0

        if self._session is None:
            return self._heuristic(flow)

        try:
            vec = build_feature_vector(flow)
            vec = enrich_feature_vector(vec, flow)
            inputs = {self._session.get_inputs()[0].name: vec.reshape(1, -1)}
            outputs = self._session.run(None, inputs)
            probs = outputs[1][0]  # shape: (3,) — bear, neutral, bull (outputs[0] is label int)
            idx = int(np.argmax(probs))
            confidence = float(probs[idx])
            if confidence < settings.ml_confidence_threshold:
                return "neutral", confidence
            return self._CLASSES[idx], confidence
        except Exception as e:
            logger.warning("FlowPredictor inference error: %s", e)
            return self._heuristic(flow)

    def _heuristic(self, flow: dict) -> tuple[str, float]:
        """Fast heuristic when model unavailable."""
        side = str(flow.get("side", "call"))
        score = float(flow.get("score", 0))
        is_sweep = bool(flow.get("is_sweep", False))

        confidence = min(score / 100.0 * 0.75, 0.75)
        if is_sweep:
            confidence = min(confidence + 0.10, 0.85)

        direction = "bullish" if side == "call" else "bearish"
        return direction, confidence

    async def predict_async(self, flow: dict[str, Any]) -> tuple[str, float]:
        """Async wrapper — runs ONNX in a thread pool to avoid blocking the event loop."""
        return await asyncio.to_thread(self.predict, flow)

    def reload_model(self) -> None:
        """Hot-reload model after OTA update."""
        self._session = None
        self._load_model()

    @property
    def model_version(self) -> str:
        return self._model_version

    @property
    def is_model_loaded(self) -> bool:
        return self._session is not None


# Singleton
flow_predictor = FlowPredictor()
