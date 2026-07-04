"""
Alert outcome tracker — runs every 15 minutes.

For each open alert older than 15 minutes:
  1. Fetches current spot price via yfinance
  2. Computes directional P&L against fill_price
  3. Closes the alert if target/stop hit or max horizon age exceeded
  4. Publishes outcome to Redis stream → seeds the self-improvement ML loop
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.db.database import AsyncSessionLocal
from app.db.models import Alert, TradeStatus, TimeHorizon
from app.ws.streams import stream_bus

logger = logging.getLogger(__name__)
settings = get_settings()

OUTCOME_MIN_AGE = timedelta(minutes=15)
STREAM_OUTCOMES = "intellitrade:alerts:outcomes"

_HORIZON_MAX_AGE: dict[str, timedelta] = {
    TimeHorizon.scalp.value:          timedelta(hours=2),
    TimeHorizon.day_trade.value:      timedelta(hours=8),
    TimeHorizon.short_squeeze.value:  timedelta(hours=24),
    TimeHorizon.quick_swing.value:    timedelta(days=3),
    TimeHorizon.cyclical_swing.value: timedelta(days=14),
    TimeHorizon.long_hold.value:      timedelta(days=30),
}


async def _fetch_spot(ticker: str) -> float | None:
    try:
        import yfinance as yf
        info = await asyncio.to_thread(lambda: yf.Ticker(ticker).fast_info)
        val = float(info.get("lastPrice") or 0)
        return val if val > 0 else None
    except Exception:
        return None


def _pnl(fill: float, current: float, side: str) -> float:
    if fill <= 0:
        return 0.0
    return ((current - fill) / fill * 100) if side == "call" else ((fill - current) / fill * 100)


def _target_hit(alert: Alert, spot: float) -> bool:
    if alert.target_price is None:
        return False
    if alert.option_side == "put":
        return spot <= alert.target_price
    return spot >= alert.target_price


def _stop_hit(alert: Alert, spot: float) -> bool:
    if alert.stop_price is None:
        return False
    if alert.option_side == "put":
        return spot >= alert.stop_price
    return spot <= alert.stop_price


class OutcomeTracker:
    def __init__(self) -> None:
        self._running = False

    async def run(self) -> None:
        self._running = True
        logger.info("OutcomeTracker started (interval=15 min)")
        while self._running:
            try:
                await self._evaluate()
            except Exception as e:
                logger.exception("OutcomeTracker error: %s", e)
            await asyncio.sleep(900)

    def stop(self) -> None:
        self._running = False

    async def _evaluate(self) -> None:
        now = datetime.now(timezone.utc)
        cutoff = now - OUTCOME_MIN_AGE

        async with AsyncSessionLocal() as session:
            rows = await session.execute(
                select(Alert).where(
                    Alert.trade_status == TradeStatus.open,
                    Alert.created_at <= cutoff,
                )
            )
            alerts: list[Alert] = list(rows.scalars().all())

        if not alerts:
            return

        logger.info("OutcomeTracker: evaluating %d open alerts", len(alerts))

        # Batch unique tickers
        tickers = list({a.ticker for a in alerts})
        spots: dict[str, float] = {}
        for ticker in tickers:
            spot = await _fetch_spot(ticker)
            if spot:
                spots[ticker] = spot

        outcomes: list[dict[str, Any]] = []

        async with AsyncSessionLocal() as session:
            for alert in alerts:
                spot = spots.get(alert.ticker)
                if spot is None:
                    continue

                side = alert.option_side or "call"
                pnl = _pnl(alert.fill_price, spot, side)
                age = now - alert.created_at.replace(tzinfo=timezone.utc)
                max_age = _HORIZON_MAX_AGE.get(alert.time_horizon.value, timedelta(days=3))

                close = _target_hit(alert, spot) or _stop_hit(alert, spot) or age >= max_age
                if not close:
                    continue

                alert.pnl_percentage = round(pnl, 2)
                alert.trade_status = TradeStatus.closed
                alert.closed_at = now
                session.add(alert)

                outcomes.append({
                    "alert_id": alert.id,
                    "ticker": alert.ticker,
                    "side": side,
                    "fill_price": alert.fill_price,
                    "outcome_price": spot,
                    "pnl_pct": round(pnl, 2),
                    "flow_score": alert.flow_score,
                    "ml_confidence": alert.orchestrator_confidence,
                    "time_horizon": alert.time_horizon.value,
                    "closed_at": now.isoformat(),
                })

            if outcomes:
                await session.commit()
                logger.info("OutcomeTracker: closed %d alerts", len(outcomes))

        if outcomes and stream_bus.connected:
            for outcome in outcomes:
                await stream_bus.publish(STREAM_OUTCOMES, outcome)


outcome_tracker = OutcomeTracker()
