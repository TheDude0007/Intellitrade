from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel

from app.core.deps import get_current_user
from app.db.database import get_db
from app.db.models import Alert, TradeStatus, User

router = APIRouter(prefix="/users", tags=["users"])


class ProfileUpdate(BaseModel):
    full_name: str | None = None
    trader_avatar: str | None = None
    push_token: str | None = None
    notifications_enabled: bool | None = None


@router.get("/me")
async def get_me(current_user: User = Depends(get_current_user)):
    return _serialize(current_user)


@router.patch("/me")
async def update_me(
    req: ProfileUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if req.full_name is not None:
        current_user.full_name = req.full_name
    if req.trader_avatar is not None:
        current_user.trader_avatar = req.trader_avatar
    if req.push_token is not None:
        current_user.push_token = req.push_token
    if req.notifications_enabled is not None:
        current_user.notifications_enabled = req.notifications_enabled
    await db.commit()
    return _serialize(current_user)


@router.get("/me/alpha")
async def get_alpha_profile(current_user: User = Depends(get_current_user)):
    """Alpha score — Elo-style rating based on alert accuracy."""
    level = _xp_to_level(current_user.xp)
    rank = _level_to_rank(level)
    return {
        "userId": current_user.id,
        "alphaScore": current_user.alpha_score,
        "xp": current_user.xp,
        "level": level,
        "rank": rank,
        "paperBalance": current_user.paper_balance,
    }


@router.get("/{user_id}/alert-stats")
async def get_alert_stats(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Shape matches iOS AlertStats. Scoped to alerts attributed to (created_by)
    the caller. `user_id` is intentionally unvalidated against current_user:
    the iOS ViewModels pass the user's *email* here (not a UUID — same as
    /compete/xp/me and /watchlist), and the app has no concept of viewing
    another user's stats today, so we just always answer for current_user.
    """
    alerts = (await db.execute(
        select(Alert).where(Alert.created_by == current_user.id)
    )).scalars().all()
    total = len(alerts)
    open_count = sum(1 for a in alerts if a.trade_status == TradeStatus.open)
    closed = [a for a in alerts if a.trade_status == TradeStatus.closed]
    closed_pnls = [a.pnl_percentage for a in closed if a.pnl_percentage is not None]
    wins = sum(1 for p in closed_pnls if p > 0)
    losses = sum(1 for p in closed_pnls if p <= 0)
    avg_pnl = (sum(closed_pnls) / len(closed_pnls)) if closed_pnls else 0.0

    return {
        "total_alerts": total,
        "open_alerts": open_count,
        "closed_alerts": len(closed),
        "win_count": wins,
        "loss_count": losses,
        # camelCase on purpose — convertFromSnakeCase can't produce the
        # capital-L "PnL" casing these Swift properties use.
        "averagePnLPercent": avg_pnl,
        "bestTradePnL": max(closed_pnls, default=0.0),
        "worstTradePnL": min(closed_pnls, default=0.0),
    }


def _xp_to_level(xp: int) -> int:
    level = 0
    while xp >= int(100 * (level + 1) ** 1.3):
        level += 1
    return level


def _level_to_rank(level: int) -> str:
    if level < 5:
        return "Novice Trader"
    elif level < 10:
        return "Apprentice"
    elif level < 20:
        return "Journeyman"
    elif level < 35:
        return "Expert Trader"
    elif level < 50:
        return "Master Trader"
    return "Market Legend"


def _serialize(u: User) -> dict:
    return {
        "id": u.id, "email": u.email, "fullName": u.full_name,
        "avatarUrl": u.avatar_url, "traderAvatar": u.trader_avatar,
        "subscriptionTier": u.subscription_tier.value,
        "xp": u.xp, "alphaScore": u.alpha_score,
        "guildId": u.guild_id, "paperBalance": u.paper_balance,
        "notificationsEnabled": u.notifications_enabled,
        "createdAt": u.created_at.isoformat(),
        "lastSeen": u.last_seen.isoformat(),
    }
