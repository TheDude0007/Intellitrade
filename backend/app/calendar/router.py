import uuid
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import EconomicEvent, User

router = APIRouter(prefix="/calendar", tags=["calendar"])


@router.get("")
async def get_events(
    days_ahead: int = Query(7, le=30),
    impact: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=days_ahead)
    q = select(EconomicEvent).where(
        EconomicEvent.event_time >= now,
        EconomicEvent.event_time <= end,
    ).order_by(EconomicEvent.event_time)
    if impact:
        q = q.where(EconomicEvent.impact == impact)
    result = await db.execute(q)
    events = result.scalars().all()
    return page_out([_event_dict(e) for e in events])


@router.get("/earnings")
async def get_earnings_calendar(current_user: User = Depends(get_current_user)):
    """Fetch upcoming earnings from yfinance for the default watchlist."""
    import asyncio
    earnings = await asyncio.to_thread(_fetch_earnings)
    return page_out(earnings)


def _fetch_earnings() -> list[dict]:
    import yfinance as yf
    from datetime import date
    watchlist = ["AAPL", "NVDA", "TSLA", "AMZN", "MSFT", "META", "GOOGL", "AMD", "NFLX"]
    results = []
    for ticker in watchlist:
        try:
            t = yf.Ticker(ticker)
            info = t.get_info()
            earnings_date = info.get("earningsDate")
            if earnings_date:
                results.append({
                    "ticker": ticker,
                    "earningsDate": str(earnings_date),
                    "eps_estimate": info.get("epsCurrentYear"),
                    "revenue_estimate": info.get("revenueEstimate"),
                })
        except Exception:
            pass
    return results


def _event_dict(e: EconomicEvent) -> dict:
    return {
        "id": e.id, "title": e.title, "country": e.country, "impact": e.impact,
        "eventTime": e.event_time.isoformat(),
        "forecast": e.forecast, "previous": e.previous, "actual": e.actual,
    }
