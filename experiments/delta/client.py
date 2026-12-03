"""Delta Exchange REST client with HMAC-SHA256 request signing.

Public endpoints (products, tickers, candles, orderbook) need no auth.
Private endpoints require three headers:

    api-key   : <public key>
    timestamp : <unix seconds>
    signature : hex( HMAC_SHA256( secret, method + timestamp + path + query + body ) )

The payload is built from the *exact* query string that is sent, so the client
always signs what it transmits.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode

import requests

TESTNET_REST = "https://cdn-ind.testnet.deltaex.org"
PROD_REST = "https://api.india.delta.exchange"


class DeltaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


class DeltaClient:
    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        base_url: str = TESTNET_REST,
        timeout: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # Seconds to add to the local clock when signing. Delta rejects a
        # timestamp more than a few seconds off as `expired_signature`, and a
        # slow link can push a request past that window even when the local
        # clock is roughly right.
        self.clock_offset = 0.0

    # ── clock ───────────────────────────────────────────────────────────────

    def sync_clock(self, symbol: str = "XAUTUSD") -> float:
        """Estimate the offset between local time and Delta's server clock."""
        try:
            t0 = time.time()
            resp = requests.get(f"{self.base_url}/v2/tickers/{symbol}", timeout=8)
            t1 = time.time()
            data = (resp.json() or {}).get("result") or {}
            srv = int(data.get("timestamp") or 0)
            if srv > 10**15:
                srv //= 1_000_000
            elif srv > 10**12:
                srv //= 1_000
            if srv > 0:
                # assume symmetric latency; midpoint of the round trip
                self.clock_offset = srv - (t0 + t1) / 2.0
        except Exception:
            pass
        return self.clock_offset

    # ── signing ─────────────────────────────────────────────────────────────

    def _signature(self, method: str, path: str, query: str, body: str, ts: str) -> str:
        payload = method + ts + path + query + body
        digest = hmac.new(
            self.api_secret.encode(),
            payload.encode(),
            hashlib.sha256,
        ).hexdigest()
        return digest

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        signed: bool = False,
        timeout: float | None = None,
    ) -> Any:
        query = ""
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            query = "?" + urlencode(clean, safe=",")

        body_text = ""
        if body is not None:
            body_text = json.dumps(body, separators=(",", ":"))

        headers = {"Accept": "application/json", "User-Agent": "mt5-delta/1.0"}

        if body is not None:
            headers["Content-Type"] = "application/json"

        if signed:
            if not self.api_key or not self.api_secret:
                raise DeltaError("signed request requires DELTA_API_KEY and DELTA_API_SECRET")
            ts = str(int(time.time() + self.clock_offset))
            headers["api-key"] = self.api_key
            headers["timestamp"] = ts
            headers["signature"] = self._signature(method, path, query, body_text, ts)

        url = f"{self.base_url}{path}{query}"
        resp = None
        for attempt in (0, 1):
            try:
                resp = requests.request(
                    method,
                    url,
                    data=body_text if body is not None else None,
                    headers=headers,
                    timeout=timeout or self.timeout,
                )
            except requests.RequestException as exc:
                raise DeltaError(f"{method} {path} failed: {exc}") from exc

            if signed and resp.status_code == 401 and attempt == 0:
                body_lower = resp.text.lower()
                if "expired_signature" in body_lower or "signature" in body_lower:
                    # resync against the server clock and retry once
                    self.sync_clock()
                    ts = str(int(time.time() + self.clock_offset))
                    headers["timestamp"] = ts
                    headers["signature"] = self._signature(method, path, query, body_text, ts)
                    continue
            break

        payload: Any = None
        if resp is not None and resp.content:
            try:
                payload = resp.json()
            except ValueError:
                payload = {"raw": resp.text[:500]}

        if resp.status_code >= 400:
            message = ""
            if isinstance(payload, dict):
                message = str(payload.get("error") or payload.get("message") or "")
            raise DeltaError(
                f"{method} {path} -> HTTP {resp.status_code}: {message or resp.text[:300]}",
                resp.status_code,
                payload,
            )

        if isinstance(payload, dict) and payload.get("success") is False:
            raise DeltaError(
                f"{method} {path} -> {payload.get('error') or 'request failed'}",
                resp.status_code,
                payload,
            )

        if isinstance(payload, dict) and "result" in payload:
            return payload["result"]
        return payload

    # ── public market data ──────────────────────────────────────────────────

    def products(self, **params: Any) -> list[dict]:
        return self._request("GET", "/v2/products", params=params or None)

    def product(self, symbol: str) -> dict:
        return self._request("GET", f"/v2/products/{symbol}")

    def ticker(self, symbol: str) -> dict:
        return self._request("GET", f"/v2/tickers/{symbol}")

    def tickers(self, **params: Any) -> list[dict]:
        return self._request("GET", "/v2/tickers", params=params or None)

    def candles(
        self,
        symbol: str,
        resolution: str,
        start: int,
        end: int,
    ) -> list[dict]:
        return self._request(
            "GET",
            "/v2/history/candles",
            params={"symbol": symbol, "resolution": resolution, "start": start, "end": end},
        )

    def orderbook(self, symbol: str) -> dict:
        return self._request("GET", f"/v2/l2orderbook/{symbol}")

    def recent_trades(self, symbol: str) -> list[dict]:
        return self._request("GET", f"/v2/trades/{symbol}")

    # ── private (signed) ────────────────────────────────────────────────────

    def balances(self) -> list[dict]:
        return self._request("GET", "/v2/wallet/balances", signed=True)

    def positions(self, product_id: int | None = None, underlying: str | None = None) -> list[dict]:
        """Open positions.

        Delta requires either `product_id` or `underlying_asset_symbol`; calling
        with neither returns HTTP 400 bad_schema.
        """
        params: dict[str, Any] = {}
        if product_id is not None:
            params["product_id"] = product_id
        elif underlying:
            params["underlying_asset_symbol"] = underlying
        else:
            raise DeltaError("positions() needs product_id or underlying symbol")
        return self._request("GET", "/v2/positions", params=params, signed=True)

    def all_positions(self, product_ids: list[int] | None = None) -> list[dict]:
        """Fetch positions across products by querying each id in turn."""
        if not product_ids:
            product_ids = [
                int(p["id"])
                for p in self.products(page_size=1500)
                if p.get("contract_type") in ("perpetual_futures", "spot")
                and p.get("state") == "live"
            ]
        found: list[dict] = []
        for pid in product_ids:
            try:
                rows = self.positions(product_id=pid)
            except DeltaError:
                continue
            if isinstance(rows, list):
                found.extend(rows)
            elif isinstance(rows, dict):
                found.append(rows)
        return found

    def margined_positions(self) -> list[dict]:
        return self._request("GET", "/v2/positions/margined", signed=True)

    def open_orders(self, **params: Any) -> list[dict]:
        return self._request("GET", "/v2/orders", params=params or None, signed=True)

    def order_history(self, **params: Any) -> list[dict]:
        return self._request("GET", "/v2/orders/history", params=params or None, signed=True)

    def fills(self, **params: Any) -> list[dict]:
        return self._request("GET", "/v2/fills", params=params or None, signed=True)

    def place_order(self, order: dict[str, Any]) -> dict:
        return self._request("POST", "/v2/orders", body=order, signed=True)

    def cancel_order(self, order_id: int) -> dict:
        return self._request("DELETE", f"/v2/orders/{order_id}", signed=True)

    def cancel_all(self, product_id: int | None = None) -> dict:
        body = {"product_id": product_id} if product_id is not None else {}
        return self._request("DELETE", "/v2/orders/all", body=body, signed=True)
