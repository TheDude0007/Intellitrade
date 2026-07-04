"""
WebSocket router — authenticated real-time connection.

Client sends: {"type": "subscribe", "channel": "flow"} etc.
Server sends: WSEvent JSON for every subscribed event type.

Glass-box AI stream: subscribing to channel "agents" delivers
real-time agent.event messages as the mesh deliberates.
"""
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token
from app.ws.hub import hub, WSEvent, WSEventType

router = APIRouter(tags=["websocket"])
logger = logging.getLogger(__name__)


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket, token: str = Query(...)):
    user_id = decode_access_token(token)
    if not user_id:
        await ws.close(code=4001, reason="Unauthorized")
        return

    await hub.connect(ws, user_id)
    try:
        while True:
            data = await ws.receive_json()
            msg_type = data.get("type", "")

            if msg_type == "ping":
                await ws.send_json({"type": "pong"})

            elif msg_type == "subscribe":
                channel = data.get("channel", "")
                if channel:
                    await hub.subscribe_channel(user_id, channel)
                    await ws.send_json({"type": "subscribed", "channel": channel})

            elif msg_type == "unsubscribe":
                channel = data.get("channel", "")
                if channel:
                    await hub.unsubscribe_channel(user_id, channel)

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error("WebSocket error user=%s: %s", user_id, e)
    finally:
        await hub.disconnect(ws, user_id)
