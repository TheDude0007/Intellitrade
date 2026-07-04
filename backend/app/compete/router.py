"""
Compete router — Trader Realms 2.0: guilds, tournaments, paper trading, quests, leaderboard.
"""
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, desc, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import (
    Alert, Guild, PaperTrade, QuestNarrative, Tournament, TournamentEntry,
    TradeStatus, SecurityType, User,
)
from app.ws.hub import hub, WSEvent, WSEventType

router = APIRouter(prefix="/compete", tags=["compete"])


# ─── Guilds ─────────────────────────────────────────────────────────────────

class CreateGuildRequest(BaseModel):
    name: str
    description: str | None = None
    badge_emoji: str = "⚔️"
    strategy: str = "neutral"


@router.get("/guilds")
async def list_guilds(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Guild).order_by(desc(Guild.total_xp)).limit(50))
    guilds = result.scalars().all()
    return page_out([_guild_dict(g) for g in guilds])


@router.post("/guilds")
async def create_guild(
    req: CreateGuildRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    guild = Guild(
        id=str(uuid.uuid4()), name=req.name, description=req.description,
        badge_emoji=req.badge_emoji, strategy=req.strategy,
        leader_id=current_user.id,
    )
    db.add(guild)
    current_user.guild_id = guild.id
    await db.commit()
    return _guild_dict(guild)


@router.post("/guilds/{guild_id}/join")
async def join_guild(
    guild_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Guild).where(Guild.id == guild_id))
    guild = result.scalar_one_or_none()
    if not guild:
        raise HTTPException(status_code=404, detail="Guild not found")
    current_user.guild_id = guild_id
    await db.commit()
    return {"ok": True, "guild": _guild_dict(guild)}


# ─── Paper Trading ────────────────────────────────────────────────────────────

class OpenTradeRequest(BaseModel):
    ticker: str
    security_type: str = "stock"
    side: str = "long"
    quantity: float
    entry_price: float
    alert_id: str | None = None
    is_replay: bool = False
    replay_date: str | None = None


@router.post("/paper/open")
async def open_paper_trade(
    req: OpenTradeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cost = req.quantity * req.entry_price
    if cost > current_user.paper_balance:
        raise HTTPException(status_code=400, detail="Insufficient paper balance")

    trade = PaperTrade(
        id=str(uuid.uuid4()), user_id=current_user.id,
        alert_id=req.alert_id, ticker=req.ticker.upper(),
        security_type=SecurityType(req.security_type),
        side=req.side, quantity=req.quantity, entry_price=req.entry_price,
        is_replay=req.is_replay, replay_date=req.replay_date,
    )
    db.add(trade)
    current_user.paper_balance -= cost
    await db.commit()

    await hub.broadcast(WSEvent(type=WSEventType.PAPER_TRADE, payload={
        "event": "opened", "userId": current_user.id,
        "ticker": req.ticker, "quantity": req.quantity, "side": req.side,
    }))
    return _trade_dict(trade)


@router.patch("/paper/{trade_id}/close")
async def close_paper_trade(
    trade_id: str,
    exit_price: float,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(PaperTrade).where(PaperTrade.id == trade_id, PaperTrade.user_id == current_user.id)
    )
    trade = result.scalar_one_or_none()
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    if trade.status != TradeStatus.open:
        raise HTTPException(status_code=400, detail="Trade already closed")

    trade.exit_price = exit_price
    trade.status = TradeStatus.closed
    trade.closed_at = datetime.now(timezone.utc)

    direction = 1 if trade.side == "long" else -1
    pnl = (exit_price - trade.entry_price) * trade.quantity * direction
    trade.pnl = pnl
    trade.pnl_percent = (exit_price - trade.entry_price) / trade.entry_price * 100 * direction
    current_user.paper_balance += exit_price * trade.quantity + pnl

    # Award XP for profitable trades
    if pnl > 0:
        current_user.xp += min(int(pnl / 10), 500)

    await db.commit()
    return _trade_dict(trade)


@router.get("/paper")
async def list_paper_trades(
    status: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = select(PaperTrade).where(PaperTrade.user_id == current_user.id).order_by(desc(PaperTrade.opened_at))
    if status:
        q = q.where(PaperTrade.status == status)
    result = await db.execute(q)
    return page_out([_trade_dict(t) for t in result.scalars().all()])


# ─── Quests ───────────────────────────────────────────────────────────────────

@router.get("/quests")
async def list_quests(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(QuestNarrative)
        .order_by(desc(QuestNarrative.created_at))
        .limit(20)
    )
    quests = result.scalars().all()
    return page_out([_quest_dict(q) for q in quests])


# ─── XP Profile ──────────────────────────────────────────────────────────────

_RANK_THRESHOLDS = [
    (0,     "ROOKIE"),
    (500,   "ANALYST"),
    (2000,  "STRATEGIST"),
    (5000,  "TRADER"),
    (10000, "SENIOR_TRADER"),
    (20000, "ELITE"),
    (50000, "LEGEND"),
]


def _rank_for_xp(xp: int) -> str:
    rank = _RANK_THRESHOLDS[0][1]
    for min_xp, name in _RANK_THRESHOLDS:
        if xp >= min_xp:
            rank = name
    return rank


@router.get("/xp/me")
async def get_my_xp_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(PaperTrade).where(
            PaperTrade.user_id == current_user.id,
            PaperTrade.status == TradeStatus.closed,
        )
    )
    closed_trades = result.scalars().all()
    total_trades = len(closed_trades)
    wins = sum(1 for t in closed_trades if (t.pnl or 0) > 0)
    win_rate = (wins / total_trades) if total_trades else 0.0
    total_pnl = sum((t.pnl or 0) for t in closed_trades)

    return {
        "id": current_user.id,
        "user_email": current_user.email,
        "xp": current_user.xp,
        "rank": _rank_for_xp(current_user.xp),
        "win_rate": win_rate,
        "total_trades": total_trades,
        "streak": 0,  # not tracked yet — honest 0 rather than fabricated
        # camelCase on purpose: convertFromSnakeCase would turn "total_pnl" into
        # "totalPnl", but the Swift property is "totalPnL" (capital L, matching
        # the "PnL" domain abbreviation) — send the exact key instead.
        "totalPnL": total_pnl,
        # created_at is naive (SQLite drops tzinfo on read); iOS decodes this
        # field strictly as ISO8601 and requires an explicit zone designator.
        "joined_date": current_user.created_at.replace(tzinfo=timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


# ─── Leaderboard ─────────────────────────────────────────────────────────────

@router.get("/leaderboard")
async def get_leaderboard(
    by: str = "xp",  # "xp" | "alpha" | "paper_pnl"
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Shape matches iOS LeaderboardEntry (rank/displayName/initials/traderRank/xp/winRate/weeklyPnL/totalAlerts)."""
    order = User.xp.desc() if by == "xp" else (
        User.alpha_score.desc() if by == "alpha" else User.paper_balance.desc()
    )
    result = await db.execute(select(User).order_by(order).limit(50))
    users = result.scalars().all()

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    entries = []
    for i, u in enumerate(users):
        closed_trades = (await db.execute(
            select(PaperTrade).where(
                PaperTrade.user_id == u.id, PaperTrade.status == TradeStatus.closed,
            )
        )).scalars().all()
        wins = sum(1 for t in closed_trades if (t.pnl or 0) > 0)
        win_rate = (wins / len(closed_trades)) if closed_trades else 0.0
        weekly_pnl = sum(
            (t.pnl or 0) for t in closed_trades
            if t.closed_at and (
                t.closed_at.replace(tzinfo=timezone.utc) if t.closed_at.tzinfo is None else t.closed_at
            ) >= week_ago
        )
        total_alerts = (await db.execute(
            select(func.count()).select_from(Alert).where(Alert.created_by == u.id)
        )).scalar_one()

        name = u.full_name or u.email.split("@")[0]
        parts = name.split()
        initials = (parts[0][0] + parts[1][0]).upper() if len(parts) >= 2 else name[:2].upper()

        entries.append({
            "id": u.id, "rank": i + 1, "display_name": name, "initials": initials,
            "trader_rank": _rank_for_xp(u.xp), "xp": u.xp,
            "win_rate": win_rate,
            # camelCase on purpose — convertFromSnakeCase would turn "weekly_pnl"
            # into "weeklyPnl", but the Swift property is "weeklyPnL".
            "weeklyPnL": weekly_pnl,
            "total_alerts": total_alerts,
        })
    return page_out(entries)


# ─── Serializers ─────────────────────────────────────────────────────────────

def _guild_dict(g: Guild) -> dict:
    return {
        "id": g.id, "name": g.name, "description": g.description,
        "badgeEmoji": g.badge_emoji, "strategy": g.strategy,
        "totalXp": g.total_xp, "paperPnl": g.paper_pnl,
        "leaderId": g.leader_id, "createdAt": g.created_at.isoformat(),
    }


def _trade_dict(t: PaperTrade) -> dict:
    return {
        "id": t.id, "ticker": t.ticker, "side": t.side,
        "quantity": t.quantity, "entryPrice": t.entry_price,
        "exitPrice": t.exit_price, "pnl": t.pnl, "pnlPercent": t.pnl_percent,
        "status": t.status.value, "isReplay": t.is_replay, "replayDate": t.replay_date,
        "openedAt": t.opened_at.isoformat(),
        "closedAt": t.closed_at.isoformat() if t.closed_at else None,
    }


def _quest_dict(q: QuestNarrative) -> dict:
    return {
        "id": q.id, "title": q.title, "narrative": q.narrative,
        "marketTrigger": q.market_trigger, "questType": q.quest_type,
        "xpReward": q.xp_reward, "createdAt": q.created_at.isoformat(),
    }
