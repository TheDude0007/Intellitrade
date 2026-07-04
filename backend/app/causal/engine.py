"""
Causal Market Graph Engine

Uses Granger causality tests on rolling options flow premium time-series
to identify causal dependencies between assets.

Example: After a large NVDA call sweep, AMD, INTC, SMCI often follow
within 15 minutes. This engine detects and quantifies those relationships,
building a live directed graph stored in Redis and PostgreSQL.

The graph is exposed via:
  - REST API: GET /causal/graph
  - WebSocket: causal.update events on each edge change
  - iOS: rendered as an interactive force-directed network graph
"""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from app.config import get_settings
from app.ws.hub import hub, WSEvent, WSEventType

logger = logging.getLogger(__name__)
settings = get_settings()


def granger_strength(x: np.ndarray, y: np.ndarray, max_lag: int = 3) -> float:
    """
    Simplified Granger causality: does x Granger-cause y?
    Returns normalized strength in [0, 1]. Uses OLS F-stat approximation.

    Full statsmodels grangercausalitytests is used in training jobs;
    this lightweight version runs in real-time during scan cycles.
    """
    n = len(x)
    if n < max_lag * 3:
        return 0.0
    try:
        # Restricted model: y ~ y_lags
        Y = y[max_lag:]
        Y_lags = np.column_stack([y[max_lag - i - 1: n - i - 1] for i in range(max_lag)])
        X_r = np.column_stack([np.ones(len(Y)), Y_lags])
        beta_r, *_ = np.linalg.lstsq(X_r, Y, rcond=None)
        rss_r = np.sum((Y - X_r @ beta_r) ** 2)

        # Unrestricted model: y ~ y_lags + x_lags
        X_lags = np.column_stack([x[max_lag - i - 1: n - i - 1] for i in range(max_lag)])
        X_u = np.column_stack([X_r, X_lags])
        beta_u, *_ = np.linalg.lstsq(X_u, Y, rcond=None)
        rss_u = np.sum((Y - X_u @ beta_u) ** 2)

        if rss_r <= 0 or rss_u <= 0:
            return 0.0

        # F-stat (normalized to [0,1])
        df1, df2 = max_lag, len(Y) - X_u.shape[1]
        if df2 <= 0:
            return 0.0
        f_stat = ((rss_r - rss_u) / df1) / (rss_u / df2)
        # Sigmoid-normalize F-stat → strength
        strength = float(1 / (1 + np.exp(-0.1 * (f_stat - 10))))
        return round(max(0.0, min(1.0, strength)), 3)
    except Exception:
        return 0.0


class CausalEngine:
    """
    Maintains and updates the live causal market graph.
    Runs as a periodic background task (every 5 minutes during market hours).
    """

    # Pairs to evaluate (source → potential targets)
    CAUSAL_PAIRS: list[tuple[str, list[str]]] = [
        ("SPY",  ["QQQ", "IWM", "DIA", "VIX"]),
        ("NVDA", ["AMD", "INTC", "SMCI", "MU", "ARM"]),
        ("AAPL", ["MSFT", "GOOG", "META", "AMZN"]),
        ("TSLA", ["RIVN", "NIO", "LCID", "F", "GM"]),
        ("QQQ",  ["SPY", "ARKK", "SQQQ"]),
        ("COIN", ["MSTR", "MARA", "RIOT", "HUT"]),
        ("PLTR", ["AI", "BBAI", "SOUN"]),
    ]

    def __init__(self) -> None:
        self._running = False
        # In-memory graph: (source, target) → {"strength": float, "lag_minutes": int}
        self._graph: dict[tuple[str, str], dict] = {}

    async def run(self) -> None:
        self._running = True
        logger.info("CausalEngine started")
        while self._running:
            try:
                await self._update_graph()
            except Exception as e:
                logger.exception("CausalEngine update error: %s", e)
            # Update every 5 minutes
            await asyncio.sleep(300)

    def stop(self) -> None:
        self._running = False

    async def _update_graph(self) -> None:
        from app.db.database import AsyncSessionLocal
        from app.db.models import OptionsFlow, CausalEdge
        from sqlalchemy import select, func

        window_start = datetime.now(timezone.utc) - timedelta(hours=4)

        async with AsyncSessionLocal() as session:
            for source, targets in self.CAUSAL_PAIRS:
                # Fetch recent flow premium time-series for source
                result = await session.execute(
                    select(
                        func.strftime("%Y-%m-%dT%H:%M", OptionsFlow.detected_at).label("minute"),
                        func.sum(OptionsFlow.premium).label("total_premium"),
                    )
                    .where(OptionsFlow.ticker == source)
                    .where(OptionsFlow.detected_at >= window_start)
                    .group_by("minute")
                    .order_by("minute")
                )
                source_series = np.array([row.total_premium for row in result.fetchall()], dtype=float)

                if len(source_series) < 10:
                    continue

                for target in targets:
                    result_t = await session.execute(
                        select(
                            func.strftime("%Y-%m-%dT%H:%M", OptionsFlow.detected_at).label("minute"),
                            func.sum(OptionsFlow.premium).label("total_premium"),
                        )
                        .where(OptionsFlow.ticker == target)
                        .where(OptionsFlow.detected_at >= window_start)
                        .group_by("minute")
                        .order_by("minute")
                    )
                    target_series = np.array([row.total_premium for row in result_t.fetchall()], dtype=float)

                    if len(target_series) < 10:
                        continue

                    # Align lengths
                    min_len = min(len(source_series), len(target_series))
                    x = source_series[-min_len:]
                    y = target_series[-min_len:]

                    strength = await asyncio.to_thread(granger_strength, x, y)

                    if strength < settings.causal_min_strength:
                        continue

                    edge_key = (source, target)
                    old_strength = self._graph.get(edge_key, {}).get("strength", 0)
                    self._graph[edge_key] = {
                        "strength": strength,
                        "lag_minutes": settings.causal_window_minutes,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }

                    # Persist to DB
                    existing = await session.execute(
                        select(CausalEdge)
                        .where(CausalEdge.source_ticker == source)
                        .where(CausalEdge.target_ticker == target)
                    )
                    edge = existing.scalar_one_or_none()
                    if edge:
                        edge.causal_strength = strength
                        edge.last_updated = datetime.now(timezone.utc)
                    else:
                        edge = CausalEdge(
                            id=str(uuid.uuid4()),
                            source_ticker=source, target_ticker=target,
                            causal_strength=strength,
                            lag_minutes=settings.causal_window_minutes,
                            sample_size=min_len,
                        )
                        session.add(edge)

                    # Broadcast update if significant change
                    if abs(strength - old_strength) > 0.05:
                        await hub.broadcast(WSEvent(
                            type=WSEventType.CAUSAL_UPDATE,
                            payload={
                                "source": source, "target": target,
                                "strength": strength,
                                "lag_minutes": settings.causal_window_minutes,
                            },
                        ))

            await session.commit()
        logger.debug("CausalEngine: graph updated with %d edges", len(self._graph))

    def get_graph(self) -> list[dict]:
        return [
            {"source": src, "target": tgt, **data}
            for (src, tgt), data in self._graph.items()
        ]

    def get_downstream(self, ticker: str) -> list[dict]:
        """Returns tickers that the given ticker causally influences."""
        return [
            {"target": tgt, **data}
            for (src, tgt), data in self._graph.items()
            if src == ticker
        ]


causal_engine = CausalEngine()
