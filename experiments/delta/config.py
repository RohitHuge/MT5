"""Environment/config loading for the Delta client."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .client import PROD_REST, TESTNET_REST

TESTNET_WS = "wss://socket-ind.testnet.deltaex.org"
PROD_WS = "wss://socket.india.delta.exchange"

_ENV_FILE = Path(__file__).resolve().parent / ".env"


def _load_env_file() -> None:
    """Minimal .env loader (KEY=VALUE, # comments). Never overrides real env."""
    if not _ENV_FILE.exists():
        return
    for raw in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    env: str
    rest_url: str
    ws_url: str
    api_key: str
    api_secret: str
    symbol: str

    @property
    def is_testnet(self) -> bool:
        return self.env != "prod"

    @property
    def can_trade(self) -> bool:
        return bool(self.api_key and self.api_secret)


def load_settings() -> Settings:
    _load_env_file()

    env = (os.getenv("DELTA_ENV") or "testnet").strip().lower()
    if env in ("prod", "production", "live", "mainnet"):
        env = "prod"
        default_rest, default_ws = PROD_REST, PROD_WS
    else:
        env = "testnet"
        default_rest, default_ws = TESTNET_REST, TESTNET_WS

    return Settings(
        env=env,
        rest_url=(os.getenv("DELTA_REST_URL") or default_rest).rstrip("/"),
        ws_url=(os.getenv("DELTA_WS_URL") or default_ws).rstrip("/"),
        api_key=os.getenv("DELTA_API_KEY", "").strip(),
        api_secret=os.getenv("DELTA_API_SECRET", "").strip(),
        symbol=(os.getenv("DELTA_SYMBOL") or "XAUTUSD").strip().upper(),
    )
