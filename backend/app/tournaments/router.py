"""
Tournaments router — Trader Realms tournament listing + registration.

Mounted at the bare `/tournaments` path (not under /compete) because that's
the path baked into the iOS client's ITEndpoint (getTournamentsV2/registerTournament).
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import Tournament, TournamentEntry, User

router = APIRouter(prefix="/tournaments", tags=["tournaments"])


@router.get("")
async def list_tournaments(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Tournament).order_by(Tournament.starts_at.desc()).limit(50))
    tournaments = result.scalars().all()
    return page_out([await _tournament_dict(t, db, current_user) for t in tournaments])


@router.post("/{tournament_id}/register")
async def register_for_tournament(
    tournament_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    tournament = (await db.execute(
        select(Tournament).where(Tournament.id == tournament_id)
    )).scalar_one_or_none()
    if not tournament:
        raise HTTPException(status_code=404, detail="Tournament not found")

    existing = (await db.execute(
        select(TournamentEntry).where(
            TournamentEntry.tournament_id == tournament_id,
            TournamentEntry.user_id == current_user.id,
        )
    )).scalar_one_or_none()
    if existing:
        return {}

    if tournament.entry_fee_xp and current_user.xp < tournament.entry_fee_xp:
        raise HTTPException(status_code=400, detail="Not enough XP to enter")

    import uuid
    db.add(TournamentEntry(
        id=str(uuid.uuid4()), tournament_id=tournament_id, user_id=current_user.id,
    ))
    if tournament.entry_fee_xp:
        current_user.xp -= tournament.entry_fee_xp
    await db.commit()
    return {}


async def _tournament_dict(t: Tournament, db: AsyncSession, current_user: User) -> dict:
    entry_count = (await db.execute(
        select(func.count()).select_from(TournamentEntry).where(TournamentEntry.tournament_id == t.id)
    )).scalar_one()
    is_registered = (await db.execute(
        select(TournamentEntry).where(
            TournamentEntry.tournament_id == t.id, TournamentEntry.user_id == current_user.id,
        )
    )).scalar_one_or_none() is not None

    starts_at = t.starts_at.replace(tzinfo=timezone.utc) if t.starts_at.tzinfo is None else t.starts_at
    ends_at = t.ends_at.replace(tzinfo=timezone.utc) if t.ends_at.tzinfo is None else t.ends_at

    return {
        "id": t.id,
        "name": t.name,
        "description": t.description or "",
        "prize": f"{t.prize_pool_xp:,} XP",
        "entry_count": entry_count,
        "starts_at": starts_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ends_at": ends_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "is_registered": is_registered,
    }
