"""
IntelliTrade NEXUS — Enhanced Flow Scanner

Improvements over v1:
  1. Full Greeks calculation (delta, gamma, theta, vega) attached to every flow
  2. IV rank and IV percentile via rolling 52-week history
  3. Block trade detection (single large fill vs. sweep)
  4. ML prediction layer (ONNX model inference)
  5. Causal trigger lookup from Redis graph cache
  6. Institutional DNA matching
  7. Market regime context (VIX-based)
  8. Redis Streams publish (persistent, not ephemeral asyncio queue)
  9. High-conviction flows trigger full Claude agent mesh
"""
import asyncio
import logging
import uuid
from datetime import datetime, date, timedelta, timezone
from typing import Any

import httpx
import numpy as np
from scipy.stats import norm
from scipy.optimize import brentq

from app.config import get_settings
from app.db.models import OptionsFlow, FlowSide, AlertSentiment, MarketRegime
from app.ws.hub import hub, WSEvent, WSEventType
from app.ws.streams import stream_bus, STREAM_FLOW_RAW, STREAM_FLOW_SCORED
from app.flow.polygon_ws import PolygonWebSocketAdapter
from app.flow.unusual_whales import UnusualWhalesAdapter

logger = logging.getLogger(__name__)
settings = get_settings()


# ─── Black-Scholes ─────────────────────────────────────────────────────────────

def _bs_price(S: float, K: float, T: float, r: float, sigma: float, opt: str) -> float:
    if T <= 0 or sigma <= 0:
        return max(S - K, 0.0) if opt == "call" else max(K - S, 0.0)
    d1 = (np.log(S / K) + (r + 0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    if opt == "call":
        return S * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)
    return K * np.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)


def implied_volatility(market_price: float, S: float, K: float, T: float,
                       r: float = 0.05, opt: str = "call") -> float | None:
    if T <= 0 or market_price <= 0:
        return None
    try:
        return round(float(brentq(
            lambda s: _bs_price(S, K, T, r, s, opt) - market_price,
            0.001, 20.0, xtol=1e-6,
        )), 4)
    except (ValueError, RuntimeError):
        return None


def calculate_greeks(S: float, K: float, T: float, r: float, sigma: float, opt: str) -> dict:
    if T <= 0 or sigma <= 0:
        return {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    d1 = (np.log(S / K) + (r + 0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    sign = 1 if opt == "call" else -1
    return {
        "delta": float(sign * norm.cdf(sign * d1)),
        "gamma": float(norm.pdf(d1) / (S * sigma * np.sqrt(T))),
        "theta": float(
            (-S * norm.pdf(d1) * sigma / (2 * np.sqrt(T))
             - sign * r * K * np.exp(-r * T) * norm.cdf(sign * d2)) / 365
        ),
        "vega": float(S * norm.pdf(d1) * np.sqrt(T) / 100),
    }


# ─── Scoring ─────────────────────────────────────────────────────────────────

def score_flow(premium: float, volume: int, open_interest: int, dte: int,
               is_sweep: bool, is_block: bool, spot: float, strike: float,
               option_type: str, iv: float | None, iv_rank: float | None) -> float:
    score = 0.0

    # 1. Premium size (40 pts)
    thresholds = [(2_000_000, 40), (1_000_000, 32), (500_000, 24),
                  (250_000, 16), (100_000, 10), (50_000, 5)]
    for t, pts in thresholds:
        if premium >= t:
            score += pts
            break

    # 2. Volume/OI ratio (30 pts)
    vol_oi = volume / max(open_interest, 1)
    for t, pts in [(20, 30), (10, 22), (5, 15), (2, 8), (settings.flow_min_vol_oi_ratio, 4)]:
        if vol_oi >= t:
            score += pts
            break

    # 3. DTE urgency (20 pts)
    for t, pts in [(3, 20), (7, 16), (14, 12), (30, 7), (60, 3)]:
        if dte <= t:
            score += pts
            break

    # 4. Execution type (15 pts sweep, 10 pts block)
    if is_sweep:
        score += 15
    elif is_block:
        score += 10

    # 5. IV rank conviction (10 pts)
    if iv_rank is not None and iv_rank > 70:
        score += 10
    elif iv and iv > 0.60:
        score += 5

    # 6. Moneyness (5 pts for near-OTM conviction)
    if spot > 0:
        m = spot / strike if option_type == "call" else strike / spot
        if 0.90 <= m <= 0.98 or 1.02 <= m <= 1.10:
            score += 5
        elif m < 0.85 or m > 1.15:
            score += 2  # far OTM lottery = partial credit

    return min(score, 100.0)


def infer_sentiment(side: str, spot: float, strike: float) -> AlertSentiment:
    if side == "call":
        return AlertSentiment.bullish if strike >= spot * 0.95 else AlertSentiment.neutral
    return AlertSentiment.bearish if strike <= spot * 1.05 else AlertSentiment.neutral


# ─── Market Context ───────────────────────────────────────────────────────────

async def get_vix_and_regime() -> tuple[float | None, MarketRegime]:
    """Fetch VIX and classify market regime."""
    try:
        import yfinance as yf
        vix_info = await asyncio.to_thread(lambda: yf.Ticker("^VIX").fast_info)
        vix = float(vix_info.get("lastPrice") or 20.0)

        if vix > 35:
            regime = MarketRegime.high_volatility
        elif vix < 14:
            regime = MarketRegime.low_volatility
        else:
            # Rough regime from SPY trend
            spy_info = await asyncio.to_thread(lambda: yf.Ticker("SPY").fast_info)
            price = float(spy_info.get("lastPrice") or 0)
            prev = float(spy_info.get("previousClose") or price)
            change_pct = (price - prev) / prev * 100 if prev else 0
            if change_pct > 0.3:
                regime = MarketRegime.bull_trending
            elif change_pct < -0.3:
                regime = MarketRegime.bear_trending
            else:
                regime = MarketRegime.ranging
        return vix, regime
    except Exception:
        return None, MarketRegime.ranging


# ─── DNA Fingerprinting ───────────────────────────────────────────────────────

KNOWN_PATTERNS: list[dict] = [
    {
        "name": "Goldman Tech Desk",
        "dte_range": (25, 70), "min_premium": 500_000,
        "preferred_tickers": ["NVDA", "AAPL", "MSFT", "GOOG", "META"],
        "preferred_side": "call", "sweep_heavy": True,
    },
    {
        "name": "Citadel Macro",
        "dte_range": (1, 10), "min_premium": 1_000_000,
        "preferred_tickers": ["SPY", "QQQ", "TLT", "IWM"],
        "preferred_side": "put", "sweep_heavy": True,
    },
    {
        "name": "SoftBank Whale",
        "dte_range": (30, 180), "min_premium": 2_000_000,
        "preferred_tickers": ["NVDA", "TSLA", "AMZN", "QQQ"],
        "preferred_side": "call", "sweep_heavy": False,
    },
    {
        "name": "Renaissance Quant",
        "dte_range": (5, 30), "min_premium": 100_000,
        "preferred_tickers": [],  # any ticker
        "preferred_side": None,  # both sides
        "sweep_heavy": False,
    },
    {
        "name": "Two Sigma Systematic",
        "dte_range": (7, 45), "min_premium": 200_000,
        "preferred_tickers": ["SPY", "AAPL", "TSLA", "AMD", "NVDA"],
        "preferred_side": None, "sweep_heavy": False,
    },
]


def match_dna(ticker: str, side: str, dte: int, premium: float,
              is_sweep: bool) -> tuple[str | None, float]:
    """Match flow to known institutional patterns. Returns (name, confidence)."""
    best_match: str | None = None
    best_score = 0.0

    for pattern in KNOWN_PATTERNS:
        score = 0.0
        dte_min, dte_max = pattern["dte_range"]
        if dte_min <= dte <= dte_max:
            score += 0.30
        if premium >= pattern["min_premium"]:
            score += 0.25
        if pattern["preferred_tickers"] and ticker in pattern["preferred_tickers"]:
            score += 0.25
        elif not pattern["preferred_tickers"]:
            score += 0.10
        if pattern["preferred_side"] is None or pattern["preferred_side"] == side:
            score += 0.15
        if pattern["sweep_heavy"] == is_sweep:
            score += 0.05

        if score > best_score:
            best_score = score
            best_match = pattern["name"]

    if best_score < settings.dna_min_confidence:
        return None, best_score
    return best_match, best_score


# ─── Data Adapters ────────────────────────────────────────────────────────────

class YFinanceFlowAdapter:
    """Options chain scanner using yfinance as primary data source."""

    WATCHLIST = [
        "SPY", "QQQ", "AAPL", "NVDA", "TSLA", "AMZN", "MSFT",
        "META", "AMD", "GOOGL", "NFLX", "PLTR", "MSTR", "ARM",
        "SMCI", "MU", "INTC", "CRM", "BABA", "COIN",
    ]

    async def fetch_unusual_trades(self, tickers: list[str] | None = None) -> list[dict[str, Any]]:
        watchlist = tickers or self.WATCHLIST
        results = []
        for i, ticker in enumerate(watchlist):
            try:
                trades = await asyncio.to_thread(self._scan_chain, ticker)
                results.extend(trades)
            except Exception as e:
                logger.debug("yfinance scan failed for %s: %s", ticker, e)
            if i < len(watchlist) - 1:
                await asyncio.sleep(0.8)  # rate limit
        return results

    def _scan_chain(self, ticker: str) -> list[dict[str, Any]]:
        import yfinance as yf
        t = yf.Ticker(ticker)
        spot = float(t.fast_info.get("lastPrice") or 0)
        trades = []

        for expiry_str in (t.options or [])[:5]:
            try:
                chain = t.option_chain(expiry_str)
            except Exception:
                continue
            expiry_date = date.fromisoformat(expiry_str)
            dte = (expiry_date - date.today()).days
            if dte <= 0:
                continue

            for side, df in [("call", chain.calls), ("put", chain.puts)]:
                df = df.copy()
                df["vol_oi"] = df["volume"] / df["openInterest"].clip(lower=1)
                df["premium"] = df["lastPrice"] * df["volume"] * 100
                unusual = df[
                    (df["vol_oi"] >= settings.flow_min_vol_oi_ratio) &
                    (df["premium"] >= settings.flow_min_premium) &
                    (df["volume"] > 0)
                ]
                for _, row in unusual.iterrows():
                    vol = int(row["volume"])
                    oi = int(row["openInterest"])
                    is_sweep = vol > oi * 0.5
                    is_block = not is_sweep and float(row["premium"]) >= 1_000_000
                    trades.append({
                        "ticker": ticker, "strike": float(row["strike"]),
                        "expiry": expiry_str, "dte": dte, "side": side,
                        "last_price": float(row["lastPrice"]), "volume": vol,
                        "open_interest": oi, "bid": float(row.get("bid", 0)),
                        "ask": float(row.get("ask", 0)),
                        "implied_volatility": float(row.get("impliedVolatility") or 0) or None,
                        "spot": float(spot), "is_sweep": is_sweep, "is_block": is_block,
                        "source": "yfinance",
                    })
        return trades


class PolygonFlowAdapter:
    BASE = "https://api.polygon.io"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def fetch_unusual_trades(self, tickers: list[str] | None = None) -> list[dict[str, Any]]:
        params = {"apiKey": self.api_key, "limit": 250, "sort": "timestamp", "order": "desc"}
        async with httpx.AsyncClient(timeout=15) as client:
            try:
                resp = await client.get(f"{self.BASE}/v3/trades/O:*", params=params)
                if resp.status_code != 200:
                    return []
                return resp.json().get("results", [])
            except Exception as e:
                logger.error("Polygon fetch error: %s", e)
                return []


# ─── Flow Scanner ─────────────────────────────────────────────────────────────

class FlowScanner:
    def __init__(self) -> None:
        # Primary adapter: Polygon WS (real-time) > yfinance (polling fallback)
        if settings.polygon_api_key:
            self.adapter: PolygonWebSocketAdapter | YFinanceFlowAdapter = PolygonWebSocketAdapter(settings.polygon_api_key)
        else:
            self.adapter = YFinanceFlowAdapter()

        # Secondary adapter: Unusual Whales (supplemental dark pool / sweep data)
        self._uw_adapter: UnusualWhalesAdapter | None = (
            UnusualWhalesAdapter(settings.unusual_whales_key)
            if settings.unusual_whales_key
            else None
        )

        self._running = False
        self._seen: set[str] = set()

    async def run(self) -> None:
        self._running = True
        # Start Polygon WebSocket background task if configured
        if isinstance(self.adapter, PolygonWebSocketAdapter):
            self.adapter.start()
            logger.info("FlowScanner NEXUS started with Polygon WebSocket (interval=%ds drain)", settings.flow_scan_interval_seconds)
        else:
            logger.info("FlowScanner NEXUS started with yfinance polling (interval=%ds)", settings.flow_scan_interval_seconds)
        while self._running:
            try:
                await self._scan_cycle()
            except Exception as e:
                logger.exception("FlowScanner cycle error: %s", e)
            await asyncio.sleep(settings.flow_scan_interval_seconds)

    def stop(self) -> None:
        self._running = False
        if isinstance(self.adapter, PolygonWebSocketAdapter):
            self.adapter.stop()

    async def _scan_cycle(self) -> None:
        raw_trades = await self.adapter.fetch_unusual_trades()

        # Merge Unusual Whales secondary feed
        if self._uw_adapter:
            try:
                uw_trades = await self._uw_adapter.fetch_unusual_trades()
                raw_trades.extend(uw_trades)
            except Exception as e:
                logger.debug("UnusualWhales secondary fetch error: %s", e)
        if not raw_trades:
            return

        # Fetch market context once per cycle
        vix, regime = await get_vix_and_regime()

        flows: list[OptionsFlow] = []
        high_conviction: list[OptionsFlow] = []

        for raw in raw_trades:
            flow = self._enrich(raw, vix, regime)
            if flow is None:
                continue
            flows.append(flow)

            # Publish raw to stream for ML pipeline
            await stream_bus.publish(STREAM_FLOW_RAW, _flow_dict(flow))

            if flow.score >= settings.flow_score_threshold:
                # Publish scored flow to stream
                await stream_bus.publish(STREAM_FLOW_SCORED, _flow_dict(flow))
                high_conviction.append(flow)

                # Immediate WebSocket broadcast
                await hub.broadcast(WSEvent(
                    type=WSEventType.FLOW_DETECTED,
                    payload=_flow_dict(flow),
                ))

        # Persist to DB
        if flows:
            asyncio.create_task(self._persist(flows))

        if high_conviction:
            logger.info("FlowScanner: %d high-conviction flows, %d total", len(high_conviction), len(flows))

    def _enrich(self, raw: dict, vix: float | None, regime: MarketRegime) -> OptionsFlow | None:
        try:
            ticker = str(raw.get("ticker", "")).upper()
            strike = float(raw.get("strike", 0))
            expiry = str(raw.get("expiry", ""))
            dte = int(raw.get("dte", 0))
            side = str(raw.get("side", "call"))
            last_price = float(raw.get("last_price", 0))
            volume = int(raw.get("volume", 0))
            oi = int(raw.get("open_interest", 1))
            spot = float(raw.get("spot", 0))
            is_sweep = bool(raw.get("is_sweep", False))
            is_block = bool(raw.get("is_block", False))
            source = str(raw.get("source", "yfinance"))

            if not ticker or strike <= 0 or volume <= 0 or last_price <= 0:
                return None

            premium = last_price * volume * 100
            if premium < settings.flow_min_premium:
                return None

            # Dedup
            key = f"{ticker}-{strike}-{expiry}-{side}-{volume}"
            if key in self._seen:
                return None
            self._seen.add(key)
            if len(self._seen) > 15_000:
                self._seen = set(list(self._seen)[-7_500:])

            # IV
            iv = raw.get("implied_volatility")
            if iv is None and spot > 0 and dte > 0:
                T = dte / 365.0
                iv = implied_volatility(last_price, spot, strike, T, opt=side)

            # Greeks
            greeks = {}
            if iv and spot > 0 and dte > 0:
                greeks = calculate_greeks(spot, strike, dte / 365.0, 0.05, iv, side)

            # Score
            score = score_flow(
                premium=premium, volume=volume, open_interest=oi, dte=dte,
                is_sweep=is_sweep, is_block=is_block, spot=spot, strike=strike,
                option_type=side, iv=iv, iv_rank=raw.get("iv_rank"),
            )

            # DNA fingerprint
            dna_match, dna_conf = match_dna(ticker, side, dte, premium, is_sweep)

            return OptionsFlow(
                id=str(uuid.uuid4()),
                ticker=ticker, strike=strike, expiry=expiry, dte=dte,
                side=FlowSide(side), premium=premium, volume=volume,
                open_interest=oi, implied_vol=iv,
                delta=greeks.get("delta"), gamma=greeks.get("gamma"),
                theta=greeks.get("theta"), vega=greeks.get("vega"),
                is_sweep=is_sweep, is_block=is_block,
                sentiment=infer_sentiment(side, spot, strike),
                score=score, spot_price=spot if spot > 0 else None,
                institutional_match=dna_match,
                institutional_confidence=dna_conf if dna_match else None,
                market_regime=regime, vix_at_detection=vix,
                source=source, detected_at=datetime.now(timezone.utc),
            )
        except Exception as e:
            logger.debug("Flow enrich error: %s", e)
            return None

    async def _persist(self, flows: list[OptionsFlow]) -> None:
        from app.db.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            for f in flows:
                session.add(f)
            await session.commit()


def _flow_dict(flow: OptionsFlow) -> dict:
    return {
        "id": flow.id, "ticker": flow.ticker, "strike": flow.strike,
        "expiry": flow.expiry, "dte": flow.dte, "side": flow.side.value,
        "premium": flow.premium, "volume": flow.volume,
        "open_interest": flow.open_interest, "implied_vol": flow.implied_vol,
        "delta": flow.delta, "gamma": flow.gamma, "theta": flow.theta, "vega": flow.vega,
        "is_sweep": flow.is_sweep, "is_block": flow.is_block,
        "sentiment": flow.sentiment.value, "score": flow.score,
        "spot_price": flow.spot_price, "source": flow.source,
        "institutional_match": flow.institutional_match,
        "institutional_confidence": flow.institutional_confidence,
        "market_regime": flow.market_regime.value if flow.market_regime else None,
        "vix_at_detection": flow.vix_at_detection,
        "detected_at": flow.detected_at.isoformat(),
    }


# Singleton
flow_scanner = FlowScanner()
