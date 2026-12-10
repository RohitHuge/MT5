"""Delta Exchange REST client with HMAC-SHA256 request signing.

Adapted from experiments/delta/client.py.
Added: get_balance(), get_position(), update_stop_order().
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
PROD_REST    = "https://api.india.delta.exchange"


class DeltaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status  = status
        self.payload = payload


class DeltaClient:
    def __init__(
        self,
        api_key:    str   = "",
        api_secret: str   = "",
        base_url:   str   = TESTNET_REST,
        timeout:    float = 15.0,
    ) -> None:
        self.api_key    = api_key
        self.api_secret = api_secret
        self.base_url   = base_url.rstrip("/")
        self.timeout    = timeout
        self.clock_offset = 0.0

    # ── clock ────────────────────────────────────────────────────────────────

    def sync_clock(self, symbol: str = "XAUTUSD") -> float:
        try:
            t0   = time.time()
            resp = requests.get(f"{self.base_url}/v2/tickers/{symbol}", timeout=8)
            t1   = time.time()
            data = (resp.json() or {}).get("result") or {}
            srv  = int(data.get("timestamp") or 0)
            if srv > 10**15: srv //= 1_000_000
            elif srv > 10**12: srv //= 1_000
            if srv > 0:
                self.clock_offset = srv - (t0 + t1) / 2.0
        except Exception:
            pass
        return self.clock_offset

    # ── signing ──────────────────────────────────────────────────────────────

    def _signature(self, method: str, path: str, query: str, body: str, ts: str) -> str:
        payload = method + ts + path + query + body
        return hmac.new(
            self.api_secret.encode(),
            payload.encode(),
            hashlib.sha256,
        ).hexdigest()

    def _request(
        self,
        method:  str,
        path:    str,
        params:  dict[str, Any] | None = None,
        body:    dict[str, Any] | None = None,
        signed:  bool  = False,
        timeout: float | None = None,
    ) -> Any:
        query     = ""
        body_text = ""

        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            query = "?" + urlencode(clean, safe=",")
        if body is not None:
            body_text = json.dumps(body, separators=(",", ":"))

        headers = {"Accept": "application/json", "User-Agent": "delta-oco/1.0"}
        if body is not None:
            headers["Content-Type"] = "application/json"

        if signed:
            if not self.api_key or not self.api_secret:
                raise DeltaError("signed request requires DELTA_API_KEY and DELTA_API_SECRET")
            ts = str(int(time.time() + self.clock_offset))
            headers["api-key"]   = self.api_key
            headers["timestamp"] = ts
            headers["signature"] = self._signature(method, path, query, body_text, ts)

        url  = f"{self.base_url}{path}{query}"
        resp = None

        for attempt in (0, 1):
            try:
                resp = requests.request(
                    method, url,
                    data    = body_text if body is not None else None,
                    headers = headers,
                    timeout = timeout or self.timeout,
                )
            except requests.RequestException as exc:
                raise DeltaError(f"{method} {path} network error: {exc}") from exc

            # Retry once on expired_signature
            if signed and resp.status_code == 401 and attempt == 0:
                if "expired_signature" in resp.text.lower() or "signature" in resp.text.lower():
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
            msg = ""
            if isinstance(payload, dict):
                msg = str(payload.get("error") or payload.get("message") or "")
            raise DeltaError(
                f"{method} {path} -> HTTP {resp.status_code}: {msg or resp.text[:300]}",
                resp.status_code, payload,
            )

        if isinstance(payload, dict) and payload.get("success") is False:
            raise DeltaError(
                f"{method} {path} -> {payload.get('error') or 'request failed'}",
                resp.status_code, payload,
            )

        if isinstance(payload, dict) and "result" in payload:
            return payload["result"]
        return payload

    # ── public endpoints ─────────────────────────────────────────────────────

    def ticker(self, symbol: str) -> dict:
        return self._request("GET", f"/v2/tickers/{symbol}")

    def product(self, symbol: str) -> dict:
        return self._request("GET", f"/v2/products/{symbol}")

    def candles(
        self,
        symbol:     str,
        resolution: str = "5m",
        start:      int = 0,
        end:        int = 0,
    ) -> list[dict]:
        """Fetch OHLCV history bars. Public endpoint — no signing required.

        Returns a list of dicts with keys: time, open, high, low, close, volume.
        Sorted oldest→newest by the caller.
        """
        result = self._request("GET", "/v2/history/candles", params={
            "symbol": symbol, "resolution": resolution,
            "start":  start,  "end":        end,
        })
        return result if isinstance(result, list) else []

    # ── account ──────────────────────────────────────────────────────────────

    def get_balance(self) -> dict[str, float]:
        """Returns {"balance": float, "available": float} for USD wallet."""
        rows = self._request("GET", "/v2/wallet/balances", signed=True)
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict) and r.get("asset_symbol") == "USD":
                    return {
                        "balance":   float(r.get("balance",            0)),
                        "available": float(r.get("available_balance",  0)),
                    }
        return {"balance": 0.0, "available": 0.0}

    def get_position(self, product_id: int) -> dict | None:
        """Returns open position for product_id, or None if flat."""
        try:
            rows = self._request(
                "GET", "/v2/positions",
                params={"product_id": product_id},
                signed=True,
            )
        except DeltaError:
            return None
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict) and int(r.get("product_id", 0)) == product_id:
                    return r
        if isinstance(rows, dict) and rows.get("product_id"):
            return rows
        return None

    def position_size(self, product_id: int) -> int:
        """Returns signed contract count (0 = flat)."""
        pos = self.get_position(product_id)
        if pos is None:
            return 0
        size = int(float(pos.get("size") or 0))
        side = str(pos.get("entry_side") or "").lower()
        return -size if side == "sell" else size

    # ── order management ─────────────────────────────────────────────────────

    def place_order(self, order: dict[str, Any]) -> dict:
        return self._request("POST", "/v2/orders", body=order, signed=True)

    def cancel_order(self, order_id: int) -> dict:
        return self._request("DELETE", f"/v2/orders/{order_id}", signed=True)

    def cancel_all(self, product_id: int | None = None) -> dict:
        body = {"product_id": product_id} if product_id is not None else {}
        return self._request("DELETE", "/v2/orders/all", body=body, signed=True)

    def update_stop_order(self, stop_id: int, product_id: int, size: int, stop_price: float) -> bool:
        """Move a bracket stop to a new price. Returns True on success, False on API error."""
        import logging as _logging
        _log = _logging.getLogger("delta.client")
        try:
            self._request("PUT", "/v2/orders", body={
                "id":         stop_id,
                "product_id": product_id,
                "size":       size,
                "stop_price": f"{stop_price:.2f}",
            }, signed=True)
            return True
        except DeltaError as exc:
            _log.error("update_stop_order FAILED stop_id=%d price=%.2f: %s", stop_id, stop_price, exc)
            return False

    def open_orders(self, product_id: int | None = None) -> list[dict]:
        params = {"product_id": product_id} if product_id else None
        result = self._request("GET", "/v2/orders", params=params, signed=True)
        if isinstance(result, list):
            return result
        return []

    def fills(self, product_id: int | None = None) -> list[dict]:
        params = {"product_id": product_id} if product_id else None
        result = self._request("GET", "/v2/fills", params=params, signed=True)
        if isinstance(result, list):
            return result
        return []

    def find_stop_order(self, product_id: int) -> dict | None:
        for o in self.open_orders(product_id):
            if o.get("stop_price"):
                return o
        return None

    def flatten(self, product_id: int, contracts: int) -> None:
        """Emergency: close position and cancel all orders."""
        try:
            size = abs(self.position_size(product_id))
            if size > 0:
                self.place_order({
                    "product_id": product_id,
                    "size":       size,
                    "side":       "sell",
                    "order_type": "market_order",
                    "reduce_only": True,
                })
        except DeltaError:
            pass
        try:
            self.cancel_all(product_id=product_id)
        except DeltaError:
            pass
