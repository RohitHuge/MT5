"""Try other WS hosts/libraries to find a working live-tick path."""
from __future__ import annotations
import asyncio
import json
import socket
import ssl
import sys
import websockets

HOSTS = [
    ("prod", "wss://socket.india.delta.exchange"),
    ("prod2", "wss://socket.india.delta.exchange/v2"),
    ("testnet", "wss://socket-ind.testnet.deltaex.org"),
]


async def try_host(label, url):
    try:
        async with websockets.connect(url, open_timeout=20) as ws:
            await ws.send(json.dumps({
                "type": "subscribe",
                "payload": {"channels": [{"name": "v2/ticker", "symbols": ["XAUTUSD"]}]}}))
            raw = await asyncio.wait_for(ws.recv(), timeout=15)
            print(f"[{label}] OK {raw[:200]}")
            return True
    except Exception as exc:
        print(f"[{label}] FAIL {type(exc).__name__}: {exc}")
        return False


async def main():
    for label, url in HOSTS:
        if await try_host(label, url):
            break

    # raw TLS check: does the handshake even complete?
    print("\n--- raw TLS ---")
    for label, url in HOSTS:
        host = url.split("://")[1].split("/")[0]
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((host, 443), timeout=8) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as ss:
                    print(f"[{label}] TLS OK  {ss.version()}  {ss.cipher()[0]}")
        except Exception as exc:
            print(f"[{label}] TLS FAIL {type(exc).__name__}: {exc}")


asyncio.run(main())
