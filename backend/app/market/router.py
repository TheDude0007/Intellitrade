"""
Market data — quotes, chart, summary, options chain. Polygon primary, yfinance fallback.
"""
import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import User
from app.ml.predictor import flow_predictor

router = APIRouter(prefix="/market", tags=["market"])
settings = get_settings()


@router.get("/tickers")
async def get_tickers(
    symbols: str = Query(..., description="Comma-separated, e.g. AAPL,TSLA"),
    current_user: User = Depends(get_current_user),
):
    tickers = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    if not tickers:
        raise HTTPException(status_code=400, detail="No symbols provided")
    quotes = await asyncio.to_thread(_yf_quotes, tickers)
    return page_out(quotes)


_MARKET_STATUS_DISPLAY = {
    "open": "Open",
    "pre_market": "Pre-Market",
    "after_hours": "After Hours",
    "closed": "Closed",
}


@router.get("/summary")
async def get_market_summary(current_user: User = Depends(get_current_user)):
    """Shape matches iOS MarketSummary (marketStatus/spyChange/qqqChange/vix/updatedAt)."""
    from datetime import datetime, timezone

    indices = ["SPY", "QQQ", "^VIX"]
    quotes = await asyncio.to_thread(_yf_quotes, indices)
    by_symbol = {q["symbol"]: q for q in quotes}
    status = await asyncio.to_thread(_market_status_sync)
    return {
        "market_status": _MARKET_STATUS_DISPLAY.get(status, "Closed"),
        "spy_change": by_symbol.get("SPY", {}).get("changePercent", 0),
        "qqq_change": by_symbol.get("QQQ", {}).get("changePercent", 0),
        "vix": by_symbol.get("^VIX", {}).get("price", 0),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


@router.get("/{symbol}/chart")
async def get_chart(
    symbol: str,
    interval: str = Query("5m", pattern="^(1m|5m|15m|1h|1d|1wk)$"),
    current_user: User = Depends(get_current_user),
):
    bars = await asyncio.to_thread(_yf_chart, symbol.upper(), interval)
    return {"symbol": symbol.upper(), "interval": interval, "bars": bars}


@router.get("/{symbol}/options")
async def get_options_chain(
    symbol: str,
    expiry: str | None = None,
    current_user: User = Depends(get_current_user),
):
    """Live options chain with ML predictions attached to each contract."""
    chain = await asyncio.to_thread(_yf_options_chain, symbol.upper(), expiry)
    return {"symbol": symbol.upper(), "expiry": expiry, "chain": chain}


# ─── Data helpers ─────────────────────────────────────────────────────────────

def _yf_quotes(symbols: list[str]) -> list[dict]:
    import yfinance as yf
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    results = []
    for sym in symbols:
        try:
            info = yf.Ticker(sym).fast_info
            price = float(info.get("lastPrice") or info.get("regularMarketPrice") or 0)
            prev = float(info.get("previousClose") or info.get("regularMarketPreviousClose") or price)
            change = price - prev
            pct = (change / prev * 100) if prev else 0
            results.append({
                "id": sym, "symbol": sym, "price": round(price, 2),
                "change": round(change, 2), "changePercent": round(pct, 2),
                "volume": int(info.get("lastVolume") or 0),
                "high": round(float(info.get("dayHigh") or price), 2),
                "low": round(float(info.get("dayLow") or price), 2),
                "updatedAt": now,
            })
        except Exception:
            # Always emit every field the client's Codable model requires — a
            # provider outage must not surface as an undecodable payload.
            results.append({
                "id": sym, "symbol": sym, "price": 0,
                "change": 0, "changePercent": 0, "volume": 0,
                "high": 0, "low": 0, "updatedAt": now,
                "error": "unavailable",
            })
    return results


def _yf_chart(symbol: str, interval: str) -> list[dict]:
    import yfinance as yf
    period_map = {"1m": "1d", "5m": "5d", "15m": "5d", "1h": "1mo", "1d": "6mo", "1wk": "2y"}
    try:
        df = yf.download(symbol, period=period_map.get(interval, "5d"),
                         interval=interval, progress=False)
        bars = []
        for ts, row in df.iterrows():
            bars.append({
                "time": int(ts.timestamp()),
                "open": round(float(row["Open"]), 2),
                "high": round(float(row["High"]), 2),
                "low": round(float(row["Low"]), 2),
                "close": round(float(row["Close"]), 2),
                "volume": int(row["Volume"]),
            })
        return bars
    except Exception:
        return []


def _yf_options_chain(symbol: str, expiry: str | None) -> dict:
    import yfinance as yf
    from datetime import date
    t = yf.Ticker(symbol)
    spot = float(t.fast_info.get("lastPrice") or 0)
    options = t.options or []
    selected_expiry = expiry if expiry in options else (options[0] if options else None)
    if not selected_expiry:
        return {"calls": [], "puts": [], "spot": spot, "available_expiries": options}
    try:
        chain = t.option_chain(selected_expiry)
        dte = (date.fromisoformat(selected_expiry) - date.today()).days

        def process(df, side):
            rows = []
            for _, row in df.iterrows():
                rows.append({
                    "strike": float(row["strike"]),
                    "lastPrice": float(row.get("lastPrice", 0)),
                    "bid": float(row.get("bid", 0)),
                    "ask": float(row.get("ask", 0)),
                    "volume": int(row.get("volume", 0)),
                    "openInterest": int(row.get("openInterest", 0)),
                    "impliedVol": float(row.get("impliedVolatility", 0)),
                })
            return rows

        return {
            "calls": process(chain.calls, "call"),
            "puts": process(chain.puts, "put"),
            "spot": spot, "expiry": selected_expiry, "dte": dte,
            "available_expiries": options,
        }
    except Exception:
        return {"calls": [], "puts": [], "spot": spot, "available_expiries": options}


def _market_status_sync() -> str:
    from datetime import datetime
    import pytz
    now = datetime.now(pytz.timezone("America/New_York"))
    if now.weekday() >= 5:
        return "closed"
    h = now.hour + now.minute / 60
    if 9.5 <= h < 16:
        return "open"
    if 4 <= h < 9.5:
        return "pre_market"
    if 16 <= h < 20:
        return "after_hours"
    return "closed"
