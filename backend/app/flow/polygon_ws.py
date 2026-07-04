"""
Polygon.io options WebSocket adapter.

Maintains a persistent wss://socket.polygon.io/options connection, buffers
incoming trade events into an asyncio.Queue, and exposes them via
fetch_unusual_trades() so FlowScanner's poll loop can drain them without
refactoring its interface.

Symbol format: O:AAPL240119C00185000
  AAPL   = underlying
  240119 = expiry YYMMDD
  C/P    = call/put
  0185000 → strike = 185000 / 1000 = 185.0
"""
import asyncio
import json
import logging
import re
from datetime import date, datetime
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)

POLYGON_OPTIONS_WS = "wss://socket.polygon.io/options"
_SYMBOL_RE = re.compile(r"^O:([A-Z]+)(\d{6})([CP])(\d{8})$")

# Polygon condition codes → execution type
_SWEEP_CONDITIONS = {14, 41}   # 14=sweep, 41=intermarket sweep order
_BLOCK_CONDITIONS = {48, 49}   # block trade codes

WATCHLIST = frozenset({
    "AAPL", "NVDA", "TSLA", "AMZN", "MSFT", "META", "AMD", "GOOGL",
    "NFLX", "PLTR", "MSTR", "ARM", "SMCI", "MU", "CRM", "COIN",
    "SPY", "QQQ", "IWM", "GLD", "TLT",
})


def _parse_option_symbol(sym: str) -> dict | None:
    m = _SYMBOL_RE.match(sym)
    if not m:
        return None
    ticker, date_str, cp, strike_str = m.groups()
    try:
        expiry = datetime.strptime(date_str, "%y%m%d").date()
        dte = (expiry - date.today()).days
        if dte < 0:
            return None
        return {
            "ticker": ticker,
            "expiry": expiry.isoformat(),
            "dte": dte,
            "side": "call" if cp == "C" else "put",
            "strike": int(strike_str) / 1000,
        }
    except ValueError:
        return None


class PolygonWebSocketAdapter:
    """Push-based options tape; exposes poll-compatible fetch_unusual_trades()."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=10_000)
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="polygon-ws")
            logger.info("PolygonWebSocketAdapter: background task launched")

    def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def fetch_unusual_trades(self, tickers: list[str] | None = None) -> list[dict[str, Any]]:
        """Drain buffered trades accumulated since the last call."""
        results: list[dict] = []
        try:
            while True:
                results.append(self._queue.get_nowait())
        except asyncio.QueueEmpty:
            pass
        return results

    async def _run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(POLYGON_OPTIONS_WS, ping_interval=20) as ws:
                    logger.info("Polygon WS: connected to %s", POLYGON_OPTIONS_WS)
                    backoff = 1.0

                    await ws.send(json.dumps({"action": "auth", "params": self.api_key}))
                    # Subscribe to all options trades (requires Starter+ plan)
                    await ws.send(json.dumps({"action": "subscribe", "params": "T.*"}))

                    async for raw in ws:
                        try:
                            for ev in json.loads(raw):
                                if ev.get("ev") == "T":
                                    trade = self._parse(ev)
                                    if trade:
                                        self._enqueue(trade)
                        except Exception as e:
                            logger.debug("Polygon WS parse: %s", e)

            except ConnectionClosed as e:
                logger.warning("Polygon WS closed (%s) — reconnect in %ds", e, backoff)
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.error("Polygon WS error: %s — reconnect in %ds", e, backoff)

            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    def _enqueue(self, trade: dict) -> None:
        if self._queue.full():
            try:
                self._queue.get_nowait()  # drop oldest to make room
            except asyncio.QueueEmpty:
                pass
        try:
            self._queue.put_nowait(trade)
        except asyncio.QueueFull:
            pass

    def _parse(self, ev: dict) -> dict | None:
        sym = str(ev.get("sym", ""))
        parsed = _parse_option_symbol(sym)
        if not parsed:
            return None

        ticker = parsed["ticker"]
        if ticker not in WATCHLIST:
            return None

        price = float(ev.get("p", 0) or 0)
        size = int(ev.get("s", 0) or 0)
        if price <= 0 or size <= 0:
            return None

        conds = set(ev.get("c", []) or [])
        is_sweep = bool(conds & _SWEEP_CONDITIONS)
        is_block = bool(conds & _BLOCK_CONDITIONS)

        return {
            "ticker": ticker,
            "strike": parsed["strike"],
            "expiry": parsed["expiry"],
            "dte": parsed["dte"],
            "side": parsed["side"],
            "last_price": price,
            "volume": size,
            "open_interest": size,  # WS trades have no OI; scanner handles gracefully
            "bid": 0.0,
            "ask": 0.0,
            "implied_volatility": None,
            "spot": 0.0,
            "is_sweep": is_sweep,
            "is_block": is_block,
            "source": "polygon_ws",
        }
