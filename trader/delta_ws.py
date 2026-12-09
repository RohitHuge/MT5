"""Async WebSocket tick feed for Delta Exchange.

Publishes (bid, ask, ts_unix) tuples into an asyncio.Queue.
Auto-reconnects with exponential backoff on disconnect.
Parses both compact (msg["c"]) and full (msg["quotes"]) ticker shapes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import websockets

log = logging.getLogger("delta.ws")

_RECONNECT_BASE = 2.0   # seconds before first reconnect
_RECONNECT_MAX  = 30.0  # cap backoff at 30 s


def _parse_tick(msg: dict[str, Any]) -> tuple[float, float, int] | None:
    """Return (bid, ask, ts_unix_seconds) or None if unparseable."""
    ts_raw = int(msg.get("timestamp") or msg.get("ts") or 0)
    if ts_raw > 10**15: ts_raw //= 1_000_000
    elif ts_raw > 10**12: ts_raw //= 1_000
    if ts_raw <= 0:
        ts_raw = int(time.time())

    compact = msg.get("c") or {}
    quotes  = msg.get("quotes") or compact

    def _f(v: Any) -> float | None:
        try:
            return float(v) if v not in (None, "", "null") else None
        except (ValueError, TypeError):
            return None

    bid = _f(quotes.get("best_bid") or compact.get("best_bid") or msg.get("best_bid"))
    ask = _f(quotes.get("best_ask") or compact.get("best_ask") or msg.get("best_ask"))

    if bid is None or ask is None or bid <= 0 or ask <= 0:
        return None
    return bid, ask, ts_raw


async def stream_ticks(
    symbol:   str,
    ws_url:   str,
    queue:    asyncio.Queue,
    stop_evt: asyncio.Event,
) -> None:
    """
    Continuously subscribe to v2/ticker and push (bid, ask, ts) into queue.
    Returns only when stop_evt is set.
    """
    subscribe = {
        "type": "subscribe",
        "payload": {"channels": [{"name": "v2/ticker", "symbols": [symbol]}]},
    }
    backoff = _RECONNECT_BASE
    session = 0

    while not stop_evt.is_set():
        session += 1
        log.info("WS connecting session=%d url=%s", session, ws_url)
        try:
            async with websockets.connect(
                ws_url,
                open_timeout  = 15,
                ping_interval = 20,
                ping_timeout  = 10,
            ) as ws:
                await ws.send(json.dumps(subscribe))
                log.info("WS subscribed symbol=%s", symbol)
                backoff = _RECONNECT_BASE  # reset on successful connect

                async for raw in ws:
                    if stop_evt.is_set():
                        return
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue

                    if msg.get("type") == "subscriptions":
                        continue

                    tick = _parse_tick(msg)
                    if tick is not None:
                        await queue.put(tick)

        except (websockets.ConnectionClosed, websockets.WebSocketException, OSError) as exc:
            log.warning("WS disconnected: %s  retry in %.1fs", exc, backoff)
        except Exception as exc:
            log.error("WS unexpected error: %s  retry in %.1fs", exc, backoff)

        if stop_evt.is_set():
            return

        await asyncio.sleep(backoff)
        backoff = min(backoff * 1.5, _RECONNECT_MAX)
