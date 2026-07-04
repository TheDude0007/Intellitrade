"""
Unusual Whales options flow adapter.

Polls the UW flow-alerts endpoint on each scanner cycle and normalizes
results into the same dict shape expected by FlowScanner._enrich().
"""
import asyncio
import logging
from datetime import date
from typing import Any

import httpx

logger = logging.getLogger(__name__)

UW_FLOW_URL = "https://api.unusualwhales.com/api/option-trades/flow-alerts"


class UnusualWhalesAdapter:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._seen: set[str] = set()

    async def fetch_unusual_trades(self, tickers: list[str] | None = None) -> list[dict[str, Any]]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=15, headers=headers) as client:
                resp = await client.get(UW_FLOW_URL, params={"limit": 100})
                if resp.status_code != 200:
                    logger.warning("UnusualWhales %d: %s", resp.status_code, resp.text[:120])
                    return []
                data = resp.json()
                items = data if isinstance(data, list) else data.get("data", [])
        except Exception as e:
            logger.error("UnusualWhales fetch: %s", e)
            return []

        results: list[dict] = []
        for item in items:
            trade = self._normalize(item)
            if trade is None:
                continue
            key = f"{trade['ticker']}-{trade['strike']}-{trade['expiry']}-{trade['side']}-{trade['volume']}"
            if key in self._seen:
                continue
            self._seen.add(key)
            if len(self._seen) > 5_000:
                self._seen = set(list(self._seen)[-2_500:])
            results.append(trade)
        return results

    def _normalize(self, item: dict) -> dict | None:
        try:
            ticker = str(item.get("ticker") or item.get("symbol") or "").upper()
            raw_side = str(item.get("put_call") or item.get("type") or "").lower()
            side = "call" if "call" in raw_side else "put" if "put" in raw_side else ""
            if not ticker or not side:
                return None

            strike = float(item.get("strike") or item.get("strike_price") or 0)
            expiry = str(item.get("expiry") or item.get("expiration_date") or "")
            volume = int(item.get("volume") or item.get("size") or 0)
            oi = int(item.get("open_interest") or 1)
            last_price = float(item.get("ask") or item.get("price") or item.get("last") or 0)
            spot = float(item.get("underlying_price") or item.get("stock_price") or 0)
            premium = float(item.get("premium") or 0) or (last_price * volume * 100)

            if not ticker or strike <= 0 or volume <= 0:
                return None

            try:
                dte = (date.fromisoformat(expiry) - date.today()).days
            except (ValueError, TypeError):
                dte = 30

            exec_est = str(item.get("execution_estimate") or "").lower()
            is_sweep = exec_est in ("sweep", "sweeper", "multi_sweep")
            is_block = exec_est == "block"

            iv_raw = item.get("implied_volatility") or item.get("iv")
            iv = float(iv_raw) if iv_raw else None

            return {
                "ticker": ticker,
                "strike": strike,
                "expiry": expiry,
                "dte": dte,
                "side": side,
                "last_price": last_price,
                "volume": volume,
                "open_interest": oi,
                "bid": 0.0,
                "ask": last_price,
                "implied_volatility": iv,
                "spot": spot,
                "is_sweep": is_sweep,
                "is_block": is_block,
                "source": "unusual_whales",
            }
        except Exception as e:
            logger.debug("UnusualWhales normalize: %s", e)
            return None
