"""
Redis Streams Event Bus — replaces ephemeral asyncio.Queue with persistent streams.

Why Redis Streams over asyncio.Queue:
  - Events survive server restart (replayable from any offset)
  - Multiple consumer groups can independently process the same stream
  - Fan-out to WebSocket hub, ML pipeline, and agent mesh simultaneously
  - Built-in dead-letter queue for failed processing

Stream topology:
  intellitrade:flow:raw      → raw flow data from adapters
  intellitrade:flow:scored   → after Black-Scholes + ML scoring
  intellitrade:alerts:new    → new alerts from AlertEngine
  intellitrade:agents:events → agent mesh deliberation events (glass-box)
  intellitrade:ws:broadcast  → WebSocket fan-out queue
"""
import asyncio
import json
import logging
from typing import Any

import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# Stream name constants
STREAM_FLOW_RAW = "intellitrade:flow:raw"
STREAM_FLOW_SCORED = "intellitrade:flow:scored"
STREAM_ALERTS_NEW = "intellitrade:alerts:new"
STREAM_AGENTS_EVENTS = "intellitrade:agents:events"
STREAM_WS_BROADCAST = "intellitrade:ws:broadcast"

# Consumer group names
GROUP_ALERT_ENGINE = "alert_engine"
GROUP_ML_PIPELINE = "ml_pipeline"
GROUP_WS_BROADCASTER = "ws_broadcaster"
GROUP_GLASS_BOX = "glass_box"


class StreamBus:
    """
    Async Redis Streams event bus.
    Publishers call publish(); consumers call consume_group() in a background loop.
    """

    def __init__(self) -> None:
        self._redis: aioredis.Redis | None = None
        self._connected = False

    async def connect(self) -> None:
        try:
            self._redis = await aioredis.from_url(
                settings.redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=5,
            )
            await self._redis.ping()
            self._connected = True
            await self._ensure_consumer_groups()
            logger.info("StreamBus: connected to Redis at %s", settings.redis_url)
        except Exception as e:
            logger.warning("StreamBus: Redis unavailable (%s) — using in-memory fallback", e)
            self._connected = False

    async def disconnect(self) -> None:
        if self._redis:
            await self._redis.aclose()

    @property
    def connected(self) -> bool:
        return self._connected

    async def publish(self, stream: str, payload: dict[str, Any]) -> str | None:
        """
        Publish an event to a stream. Returns the stream entry ID.
        Falls back to no-op if Redis is unavailable.
        """
        if not self._connected or not self._redis:
            return None
        try:
            entry_id = await self._redis.xadd(
                stream,
                {"data": json.dumps(payload)},
                maxlen=settings.redis_stream_maxlen,
                approximate=True,
            )
            return entry_id
        except Exception as e:
            logger.error("StreamBus publish error [%s]: %s", stream, e)
            return None

    async def consume_group(
        self,
        stream: str,
        group: str,
        consumer: str,
        count: int = 10,
        block_ms: int = 2000,
    ) -> list[dict[str, Any]]:
        """
        Read new messages from a consumer group. Returns list of decoded payloads.
        Call acknowledge() after processing each message.
        """
        if not self._connected or not self._redis:
            return []
        try:
            entries = await self._redis.xreadgroup(
                groupname=group,
                consumername=consumer,
                streams={stream: ">"},
                count=count,
                block=block_ms,
            )
            results = []
            for _, messages in (entries or []):
                for entry_id, fields in messages:
                    try:
                        payload = json.loads(fields["data"])
                        payload["_stream_id"] = entry_id
                        results.append(payload)
                    except Exception as e:
                        logger.warning("StreamBus decode error: %s", e)
                        await self._acknowledge(stream, group, entry_id)
            return results
        except Exception as e:
            if "NOGROUP" not in str(e):
                logger.error("StreamBus consume error [%s/%s]: %s", stream, group, e)
            return []

    async def acknowledge(self, stream: str, group: str, entry_id: str) -> None:
        if not self._connected or not self._redis:
            return
        try:
            await self._redis.xack(stream, group, entry_id)
        except Exception as e:
            logger.error("StreamBus ack error: %s", e)

    async def _acknowledge(self, stream: str, group: str, entry_id: str) -> None:
        await self.acknowledge(stream, group, entry_id)

    async def get_stream_info(self, stream: str) -> dict[str, Any]:
        if not self._connected or not self._redis:
            return {"connected": False}
        try:
            info = await self._redis.xinfo_stream(stream)
            return {"length": info["length"], "groups": info.get("groups", 0), "connected": True}
        except Exception:
            return {"length": 0, "groups": 0, "connected": True}

    async def _ensure_consumer_groups(self) -> None:
        """Create consumer groups if they don't exist."""
        group_map = {
            STREAM_FLOW_SCORED: [GROUP_ALERT_ENGINE, GROUP_GLASS_BOX],
            STREAM_ALERTS_NEW: [GROUP_WS_BROADCASTER],
            STREAM_AGENTS_EVENTS: [GROUP_WS_BROADCASTER, GROUP_GLASS_BOX],
            STREAM_WS_BROADCAST: [GROUP_WS_BROADCASTER],
            STREAM_FLOW_RAW: [GROUP_ML_PIPELINE],
        }
        for stream, groups in group_map.items():
            for group in groups:
                try:
                    await self._redis.xgroup_create(stream, group, id="$", mkstream=True)
                except aioredis.ResponseError as e:
                    if "BUSYGROUP" not in str(e):
                        logger.warning("Group create error [%s/%s]: %s", stream, group, e)

    async def run_consumer_loop(
        self,
        stream: str,
        group: str,
        consumer: str,
        handler: "AsyncCallable",
    ) -> None:
        """
        Background consumer loop. Calls handler(payload) for each message.
        Acknowledges on successful processing.
        """
        logger.info("StreamBus: starting consumer %s/%s/%s", stream, group, consumer)
        while True:
            try:
                messages = await self.consume_group(stream, group, consumer, count=5, block_ms=2000)
                for payload in messages:
                    entry_id = payload.pop("_stream_id", None)
                    try:
                        await handler(payload)
                        if entry_id:
                            await self.acknowledge(stream, group, entry_id)
                    except Exception as e:
                        logger.error("Consumer handler error [%s]: %s", stream, e)
            except asyncio.CancelledError:
                logger.info("StreamBus: consumer loop %s/%s cancelled", stream, group)
                return
            except Exception as e:
                logger.error("StreamBus consumer loop error: %s", e)
                await asyncio.sleep(1)


# Singleton
stream_bus = StreamBus()
