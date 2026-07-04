import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, desc, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.pagination import page_out
from app.db.database import get_db
from app.db.models import Channel, Message, User
from app.ws.hub import hub, WSEvent, WSEventType

router = APIRouter(prefix="/chat", tags=["chat"])


@router.get("/channels")
async def list_channels(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Channel).where(Channel.is_dm == False).limit(50))
    channels = result.scalars().all()
    member_count = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    return page_out([await _chan_dict(c, db, member_count) for c in channels])


@router.post("/channels")
async def create_channel(
    name: str, description: str | None = None,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ch = Channel(id=str(uuid.uuid4()), name=name, description=description)
    db.add(ch)
    await db.commit()
    member_count = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    return await _chan_dict(ch, db, member_count)


@router.get("/channels/{channel_id}/messages")
async def get_messages(
    channel_id: str, limit: int = 50,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Message).where(Message.channel_id == channel_id)
        .order_by(desc(Message.created_at)).limit(limit)
    )
    msgs = list(reversed(result.scalars().all()))
    return page_out([await _msg_dict(m, db) for m in msgs])


class SendMessageRequest(BaseModel):
    content: str
    message_type: str = "text"
    stock_ticker: str | None = None
    sentiment: str | None = None
    reply_to_id: str | None = None


@router.post("/channels/{channel_id}/messages")
async def send_message(
    channel_id: str, req: SendMessageRequest,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Channel).where(Channel.id == channel_id))
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Channel not found")

    msg = Message(
        id=str(uuid.uuid4()), channel_id=channel_id,
        user_id=current_user.id, content=req.content,
        message_type=req.message_type, stock_ticker=req.stock_ticker,
        sentiment=req.sentiment, reply_to_id=req.reply_to_id,
    )
    db.add(msg)
    await db.commit()

    payload = await _msg_dict(msg, db)
    await hub.send_to_channel(channel_id, WSEvent(type=WSEventType.CHAT_MESSAGE, payload=payload))
    return payload


class AddReactionRequest(BaseModel):
    emoji: str


@router.post("/messages/{message_id}/reactions")
async def add_reaction(
    message_id: str, req: AddReactionRequest,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Message).where(Message.id == message_id))
    msg = result.scalar_one_or_none()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")

    reactions = dict(msg.reactions or {})
    reactions[req.emoji] = reactions.get(req.emoji, 0) + 1
    msg.reactions = reactions
    await db.commit()
    return {}


async def _chan_dict(c: Channel, db: AsyncSession, member_count: int) -> dict:
    last_msg = (await db.execute(
        select(Message.created_at).where(Message.channel_id == c.id)
        .order_by(desc(Message.created_at)).limit(1)
    )).scalar_one_or_none()
    last_activity = None
    if last_msg:
        la = last_msg.replace(tzinfo=timezone.utc) if last_msg.tzinfo is None else last_msg
        last_activity = la.strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "id": c.id, "name": c.name, "description": c.description or "",
        "room_type": c.room_type, "is_active": True, "member_count": member_count,
        "last_activity": last_activity, "allow_voice": c.allow_voice,
        "allow_reactions": c.allow_reactions, "auto_stock_data": c.auto_stock_data,
    }


async def _msg_dict(m: Message, db: AsyncSession) -> dict:
    sender = (await db.execute(select(User).where(User.id == m.user_id))).scalar_one_or_none()
    created_at = m.created_at.replace(tzinfo=timezone.utc) if m.created_at.tzinfo is None else m.created_at

    return {
        "id": m.id, "content": m.content, "message_type": m.message_type,
        "sender_email": sender.email if sender else "unknown@intellitrade.app",
        "sender_name": (sender.full_name or sender.email.split("@")[0]) if sender else "Unknown",
        "reply_to_id": m.reply_to_id, "reactions": m.reactions or {},
        "stock_ticker": m.stock_ticker, "stock_price": m.stock_price,
        "sentiment": m.sentiment,
        "voice_url": m.voice_url,
        "is_pinned": m.is_pinned,
        # No dedicated thread-root tracking yet — a reply inherits its parent's
        # id as thread anchor; a top-level message is the root of its own thread.
        "thread_id": m.reply_to_id or m.id,
        "created_date": created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
