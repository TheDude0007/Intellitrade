"""
WebSocket Hub — fan-out engine with extended event types for NEXUS.

New event types over v1:
  - AGENT_EVENT: glass-box AI deliberation events (mesh_started, worker_completed, etc.)
  - CAUSAL_UPDATE: causal market graph edge update
  - QUEST_ISSUED: new Trader Realms quest from AI Dungeon Master
  - PAPER_TRADE: paper trade opened/closed
"""
import asyncio
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class WSEventType(StrEnum):
    # Alerts
    ALERT_NEW       = "alert.new"
    ALERT_UPDATED   = "alert.updated"
    ALERT_CLOSED    = "alert.closed"
    # Options flow
    FLOW_DETECTED   = "flow.detected"
    FLOW_SIGNAL     = "flow.signal"
    # Market data
    MARKET_QUOTE    = "market.quote"
    MARKET_GREEKS   = "market.greeks"
    # Chat
    CHAT_MESSAGE    = "chat.message"
    CHAT_REACTION   = "chat.reaction"
    # Compete / Realms
    XP_UPDATED      = "xp.updated"
    LEADERBOARD     = "leaderboard.update"
    QUEST_ISSUED    = "quest.issued"       # NEW: AI DM quest
    GUILD_UPDATE    = "guild.update"
    PAPER_TRADE     = "paper.trade"        # NEW: paper trade event
    # Agent mesh (glass-box AI)
    AGENT_EVENT     = "agent.event"        # NEW: real-time deliberation stream
    CAUSAL_UPDATE   = "causal.update"      # NEW: causal graph edge update
    # System
    PING            = "ping"
    PONG            = "pong"
    ERROR           = "error"


@dataclass
class WSEvent:
    type: WSEventType
    payload: dict[str, Any]
    room: str | None = None

    def to_json(self) -> str:
        return json.dumps({"type": self.type, "payload": self.payload})


class ConnectionHub:
    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._channel_subs: dict[str, set[str]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket, user_id: str) -> None:
        await ws.accept()
        async with self._lock:
            self._connections[user_id].add(ws)
        logger.debug("WS connected: user=%s total=%d", user_id, self.total_connections)

    async def disconnect(self, ws: WebSocket, user_id: str) -> None:
        async with self._lock:
            self._connections[user_id].discard(ws)
            if not self._connections[user_id]:
                del self._connections[user_id]

    async def subscribe_channel(self, user_id: str, channel_id: str) -> None:
        async with self._lock:
            self._channel_subs[channel_id].add(user_id)

    async def unsubscribe_channel(self, user_id: str, channel_id: str) -> None:
        async with self._lock:
            self._channel_subs[channel_id].discard(user_id)

    @property
    def total_connections(self) -> int:
        return sum(len(s) for s in self._connections.values())

    @property
    def active_users(self) -> int:
        return len(self._connections)

    async def broadcast(self, event: WSEvent) -> None:
        message = event.to_json()
        dead: list[tuple[str, WebSocket]] = []
        async with self._lock:
            snapshot = {uid: set(sockets) for uid, sockets in self._connections.items()}
        for uid, sockets in snapshot.items():
            for ws in sockets:
                try:
                    await ws.send_text(message)
                except Exception:
                    dead.append((uid, ws))
        for uid, ws in dead:
            await self.disconnect(ws, uid)

    async def send_to_user(self, user_id: str, event: WSEvent) -> None:
        message = event.to_json()
        async with self._lock:
            sockets = set(self._connections.get(user_id, set()))
        dead = []
        for ws in sockets:
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            await self.disconnect(ws, user_id)

    async def send_to_channel(self, channel_id: str, event: WSEvent) -> None:
        async with self._lock:
            uids = set(self._channel_subs.get(channel_id, set()))
        for uid in uids:
            await self.send_to_user(uid, event)

    async def run_keepalive(self, interval: int = 30) -> None:
        while True:
            await asyncio.sleep(interval)
            if self._connections:
                await self.broadcast(WSEvent(type=WSEventType.PING, payload={}))


hub = ConnectionHub()
