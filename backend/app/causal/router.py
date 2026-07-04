from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from app.core.deps import get_current_user
from app.db.database import get_db
from app.db.models import CausalEdge, User
from app.causal.engine import causal_engine

router = APIRouter(prefix="/causal", tags=["causal"])


@router.get("/graph")
async def get_causal_graph(
    min_strength: float = 0.30,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Full causal market graph — all edges above min_strength threshold."""
    # Serve from in-memory graph (live) + augment with DB for history
    live = causal_engine.get_graph()
    live_filtered = [e for e in live if e["strength"] >= min_strength]

    # Fallback to DB if engine hasn't run yet
    if not live_filtered:
        result = await db.execute(
            select(CausalEdge)
            .where(CausalEdge.causal_strength >= min_strength)
            .order_by(desc(CausalEdge.causal_strength))
        )
        edges = result.scalars().all()
        live_filtered = [
            {
                "source": e.source_ticker, "target": e.target_ticker,
                "strength": e.causal_strength, "lag_minutes": e.lag_minutes,
                "updated_at": e.last_updated.isoformat(),
            }
            for e in edges
        ]

    return {"edges": live_filtered, "count": len(live_filtered)}


@router.get("/downstream/{ticker}")
async def get_downstream(
    ticker: str,
    current_user: User = Depends(get_current_user),
):
    """Which tickers does {ticker} causally influence?"""
    downstream = causal_engine.get_downstream(ticker.upper())
    return {"ticker": ticker.upper(), "downstream": downstream}
