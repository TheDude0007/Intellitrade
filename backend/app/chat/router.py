import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, desc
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
    return page_out([_chan_dict(c) for c in result.scalars().all()])


@router.post("/channels")
async def create_channel(
    name: str, description: str | None = None,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ch = Channel(id=str(uuid.uuid4()), name=name, description=description)
    db.add(ch)
    await db.commit()
    return _chan_dict(ch)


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
    return page_out([_msg_dict(m) for m in msgs])


class SendMessageRequest(BaseModel):
    content: str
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
        reply_to_id=req.reply_to_id,
    )
    db.add(msg)
    await db.commit()

    payload = _msg_dict(msg)
    await hub.send_to_channel(channel_id, WSEvent(type=WSEventType.CHAT_MESSAGE, payload=payload))
    return payload


def _chan_dict(c: Channel) -> dict:
    return {"id": c.id, "name": c.name, "description": c.description,
            "isDm": c.is_dm, "createdAt": c.created_at.isoformat()}


def _msg_dict(m: Message) -> dict:
    return {"id": m.id, "channelId": m.channel_id, "userId": m.user_id,
            "content": m.content, "replyToId": m.reply_to_id,
            "reactions": m.reactions, "createdAt": m.created_at.isoformat()}
