"""
Apple Push Notification service (APNs) HTTP/2 client — token-based auth.

Requires:  pip install h2  (for httpx HTTP/2 support)
Config:    APPLE_TEAM_ID, APPLE_KEY_ID, APPLE_PRIVATE_KEY (PEM ES256 key)
           APNS_USE_SANDBOX=true for development/TestFlight devices

JWT tokens are reused for up to 50 minutes (APNs limit is 60 min).
"""
import json
import logging
import time
from dataclasses import dataclass, field

import jwt
import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

APNS_PROD_HOST = "https://api.push.apple.com"
APNS_SANDBOX_HOST = "https://api.sandbox.push.apple.com"
_TOKEN_TTL = 3_000  # refresh after 50 min (APNs invalidates at 60 min)


@dataclass
class PushPayload:
    title: str
    body: str
    data: dict = field(default_factory=dict)
    badge: int = 1
    sound: str = "default"
    category: str = ""


class APNSClient:
    def __init__(self) -> None:
        s = get_settings()
        self._team_id = s.apple_team_id
        self._key_id = s.apple_key_id
        self._private_key = s.apple_private_key.replace("\\n", "\n")
        self._bundle_id = s.apple_bundle_id
        self._host = APNS_SANDBOX_HOST if s.apns_use_sandbox else APNS_PROD_HOST
        self._enabled = bool(self._team_id and self._key_id and self._private_key)
        self._token: str | None = None
        self._token_issued: float = 0.0

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _jwt(self) -> str:
        now = time.time()
        if self._token and now - self._token_issued < _TOKEN_TTL:
            return self._token
        self._token = jwt.encode(
            {"iss": self._team_id, "iat": int(now)},
            self._private_key,
            algorithm="ES256",
            headers={"kid": self._key_id},
        )
        self._token_issued = now
        return self._token

    async def send(self, device_token: str, push: PushPayload) -> bool:
        if not self._enabled:
            logger.debug("APNs not configured — skipping push to %s...", device_token[:8])
            return False

        url = f"{self._host}/3/device/{device_token}"
        aps: dict = {
            "alert": {"title": push.title, "body": push.body},
            "badge": push.badge,
            "sound": push.sound,
        }
        if push.category:
            aps["category"] = push.category

        body = json.dumps({"aps": aps, **push.data})
        headers = {
            "authorization": f"bearer {self._jwt()}",
            "apns-topic": self._bundle_id,
            "apns-push-type": "alert",
            "apns-priority": "10",
            "content-type": "application/json",
        }

        try:
            async with httpx.AsyncClient(http2=True, timeout=10) as client:
                resp = await client.post(url, content=body, headers=headers)
            if resp.status_code == 200:
                return True
            logger.warning("APNs %d for ...%s: %s", resp.status_code, device_token[-6:], resp.text[:200])
            return False
        except Exception as e:
            logger.error("APNs send error: %s", e)
            return False

    async def send_flow_alert(
        self,
        device_token: str,
        ticker: str,
        side: str,
        premium: float,
        sentiment: str,
        alert_id: str,
        confidence: float,
    ) -> bool:
        direction = "CALL" if side == "call" else "PUT"
        emoji = "🟢" if sentiment == "bullish" else "🔴" if sentiment == "bearish" else "🟡"
        push = PushPayload(
            title=f"{emoji} {ticker} {direction} — High Conviction",
            body=f"${premium / 1_000:.0f}K premium · {confidence * 100:.0f}% confidence",
            data={"alert_id": alert_id, "ticker": ticker, "type": "flow_alert"},
            category="FLOW_ALERT",
        )
        return await self.send(device_token, push)


apns_client = APNSClient()
