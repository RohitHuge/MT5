"""Minimal client for the OCO EA HTTP API (runs on the same VPS)."""
from __future__ import annotations

from typing import Any

import requests


class EaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class EaClient:
    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, body: Any = None,
                 timeout: float | None = None) -> Any:
        url = f"{self.base_url}{path}"
        try:
            resp = requests.request(method, url, json=body, timeout=timeout or self.timeout)
        except requests.RequestException as exc:
            raise EaError(f"EA unreachable: {exc}") from exc

        if resp.status_code >= 400:
            raise EaError(f"EA HTTP {resp.status_code}: {resp.text[:300]}", resp.status_code)

        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            raise EaError(f"EA returned invalid JSON: {resp.text[:200]}") from exc

    # --- strategy ---------------------------------------------------------
    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def state(self) -> dict[str, Any]:
        return self._request("GET", "/strategy/state")

    def account(self) -> dict[str, Any]:
        return self._request("GET", "/account")

    def config(self) -> dict[str, Any]:
        return self._request("GET", "/config")

    def set_config(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/config", body, timeout=10.0)

    def enable(self, on: bool) -> dict[str, Any]:
        return self._request("POST", "/strategy/enable" if on else "/strategy/disable", None, timeout=10.0)

    def reset(self) -> dict[str, Any]:
        """Clear a latched fault. The EA refuses while exposure exists."""
        return self._request("POST", "/strategy/reset", None, timeout=10.0)

    def sessions(self) -> dict[str, Any]:
        return self._request("GET", "/strategy/sessions", timeout=5.0)

    # --- market / history -------------------------------------------------
    def history(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/history", timeout=10.0)
        return data if isinstance(data, list) else []

    def orders(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/orders")
        return data if isinstance(data, list) else []

    def positions(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/positions")
        return data if isinstance(data, list) else []
