"""
Watchlist router — per-user tracked tickers with live price enrichment.
"""
import asyncio
import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import User, WatchlistItem
from app.market.router import _yf_quotes

router = APIRouter(prefix="/watchlist", tags=["watchlist"])


class AddWatchlistRequest(BaseModel):
    ticker: str
    company_name: str | None = None
    current_price: float = 0.0


class UpdateWatchlistRequest(BaseModel):
    alert_threshold_high: float | None = None
    alert_threshold_low: float | None = None
    notes: str | None = None
    is_favorite: bool = False
    tags: list[str] = []


@router.get("")
async def list_watchlist(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(WatchlistItem).where(WatchlistItem.user_id == current_user.id)
    )
    items = result.scalars().all()
    quotes_by_symbol = {}
    if items:
        symbols = sorted({item.ticker for item in items})
        quotes = await asyncio.to_thread(_yf_quotes, symbols)
        quotes_by_symbol = {q["symbol"]: q for q in quotes}
    return page_out([_item_dict(i, current_user.email, quotes_by_symbol) for i in items])


@router.post("")
async def add_watchlist_item(
    req: AddWatchlistRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = WatchlistItem(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        ticker=req.ticker.upper(),
        company_name=req.company_name,
        added_price=req.current_price,
    )
    db.add(item)
    await db.commit()
    quotes = await asyncio.to_thread(_yf_quotes, [item.ticker])
    return _item_dict(item, current_user.email, {q["symbol"]: q for q in quotes})


@router.put("/{item_id}")
async def update_watchlist_item(
    item_id: str,
    req: UpdateWatchlistRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(WatchlistItem).where(
            WatchlistItem.id == item_id, WatchlistItem.user_id == current_user.id
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Watchlist item not found")

    item.alert_threshold_high = req.alert_threshold_high
    item.alert_threshold_low = req.alert_threshold_low
    item.notes = req.notes
    item.is_favorite = req.is_favorite
    item.tags = json.dumps(req.tags)
    await db.commit()

    quotes = await asyncio.to_thread(_yf_quotes, [item.ticker])
    return _item_dict(item, current_user.email, {q["symbol"]: q for q in quotes})


@router.delete("/{item_id}")
async def remove_watchlist_item(
    item_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(WatchlistItem).where(
            WatchlistItem.id == item_id, WatchlistItem.user_id == current_user.id
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Watchlist item not found")
    await db.delete(item)
    await db.commit()
    return {}


def _item_dict(item: WatchlistItem, user_email: str, quotes_by_symbol: dict) -> dict:
    quote = quotes_by_symbol.get(item.ticker, {})
    current_price = quote.get("price")
    price_change = quote.get("change")
    price_change_percent = quote.get("changePercent")
    added_at = item.added_at
    if added_at.tzinfo is None:
        added_at = added_at.replace(tzinfo=timezone.utc)  # SQLite drops tzinfo on read

    return {
        "id": item.id,
        "user_email": user_email,
        "ticker": item.ticker,
        "company_name": item.company_name,
        "added_price": item.added_price,
        "current_price": current_price,
        "price_change": price_change,
        "price_change_percent": price_change_percent,
        "alert_threshold_high": item.alert_threshold_high,
        "alert_threshold_low": item.alert_threshold_low,
        "notes": item.notes,
        "tags": json.loads(item.tags) if item.tags else [],
        "is_favorite": item.is_favorite,
        "created_date": added_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
