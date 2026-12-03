"""Capture testnet ticker payloads and check price realism."""
from __future__ import annotations
import asyncio
import json
import websockets

URL = "wss://socket-ind.testnet.deltaex.org"
SYM = "XAUTUSD"


async def main():
    async with websockets.connect(URL, open_timeout=20) as ws:
        await ws.send(json.dumps({"type": "subscribe",
                                  "payload": {"channels": [{"name": "v2/ticker",
                                                            "symbols": [SYM]}]}}))
        n = 0
        while n < 12:
            raw = await asyncio.wait_for(ws.recv(), timeout=25)
            msg = json.loads(raw)
            if msg.get("type") == "subscriptions":
                print("subscribed:", raw[:150])
                continue
            n += 1
            d = msg.get("c") or msg
            print(f"{n:2} mark={d.get('mark_price')} spot={d.get('spot_price')} "
                  f"quotes={d.get('quotes')} ts={d.get('timestamp')}")


asyncio.run(main())
