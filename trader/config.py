"""Environment and runtime config for the trader service.

Environment variables (set in Coolify / docker-compose env):
    DELTA_ENV            testnet | prod  (default: testnet)
    DELTA_API_KEY        public key
    DELTA_API_SECRET     private secret
    DELTA_SYMBOL         default XAUTUSD
    DB_PATH              default /data/oco.db
    DRY_RUN              true | false (default: false)
"""
from __future__ import annotations

import os
from dataclasses import dataclass

TESTNET_REST = "https://cdn-ind.testnet.deltaex.org"
PROD_REST    = "https://api.india.delta.exchange"
TESTNET_WS   = "wss://socket-ind.testnet.deltaex.org"
PROD_WS      = "wss://socket.india.delta.exchange"

INR_RATE  = 85.7
PIP       = 0.50     # BTCUSD min tick = $0.50
BASE_QTY  = 0.001    # 1 contract = 0.001 BTC
FEE_RATE  = 0.0005   # Delta taker fee = 0.05% of notional


@dataclass(frozen=True)
class EnvConfig:
    """Static config loaded once from environment variables."""
    env:        str
    rest_url:   str
    ws_url:     str
    api_key:    str
    api_secret: str
    symbol:     str
    db_path:    str
    dry_run:    bool
    auto_start: bool
    product_id: int   # 0 = auto-resolve via API; set DELTA_PRODUCT_ID to skip the REST call

    @property
    def is_testnet(self) -> bool:
        return self.env != "prod"


@dataclass
class TradingConfig:
    """Dynamic trading parameters — read from DB, hot-reloaded every 60 s."""
    contracts:              int   = 1
    distance_pips:          float = 10.0
    initial_sl_pips:        float = 20.0
    trail_activation_pips:  float = 12.0
    trail_distance_pips:    float = 8.0
    trail_step_pips:        float = 4.0
    midpoint_bars:          int   = 20
    max_holding_bars:       int   = 48
    pending_expiry_bars:    int   = 2
    max_daily_loss_usd:     float = 2.0
    bar_resolution_secs:    int   = 300    # 5-minute bars
    cooldown_bars:          int   = 10     # bars to wait between trades
    emergency_multiplier:   float = 4.0   # emergency guard = initial_sl_dist × this
    cooldown_enabled:       bool  = True  # if False, skip the dynamic cooldown check
    active_strategy:        str   = "V22-shad"  # shadow strategy the live engine follows

    # Convenience: convert pips to price units
    @property
    def distance(self) -> float:
        return self.distance_pips * PIP

    @property
    def initial_sl(self) -> float:
        return self.initial_sl_pips * PIP

    @property
    def trail_activation(self) -> float:
        return self.trail_activation_pips * PIP

    @property
    def trail_distance(self) -> float:
        return self.trail_distance_pips * PIP

    @property
    def trail_step(self) -> float:
        return self.trail_step_pips * PIP


def load_env_config() -> EnvConfig:
    env = (os.getenv("DELTA_ENV") or "testnet").strip().lower()
    if env in ("prod", "production", "live", "mainnet"):
        env = "prod"
        rest_url, ws_url = PROD_REST, PROD_WS
    else:
        env = "testnet"
        rest_url, ws_url = TESTNET_REST, TESTNET_WS

    return EnvConfig(
        env        = env,
        rest_url   = (os.getenv("DELTA_REST_URL") or rest_url).rstrip("/"),
        ws_url     = (os.getenv("DELTA_WS_URL")   or ws_url).rstrip("/"),
        api_key    = os.getenv("DELTA_API_KEY",    "").strip(),
        api_secret = os.getenv("DELTA_API_SECRET", "").strip(),
        symbol     = (os.getenv("DELTA_SYMBOL") or "BTCUSD").strip().upper(),
        db_path    = os.getenv("DB_PATH", "/data/oco.db").strip(),
        dry_run    = os.getenv("DRY_RUN",    "false").strip().lower() in ("1", "true", "yes"),
        auto_start = os.getenv("AUTO_START", "false").strip().lower() in ("1", "true", "yes"),
        product_id = int(os.getenv("DELTA_PRODUCT_ID", "0").strip() or "0"),
    )


def load_trading_config(row: dict) -> TradingConfig:
    """Build TradingConfig from a DB config row dict."""
    return TradingConfig(
        contracts             = int(row.get("contracts",             1)),
        distance_pips         = float(row.get("distance_pips",        10.0)),
        initial_sl_pips       = float(row.get("initial_sl_pips",      20.0)),
        trail_activation_pips = float(row.get("trail_activation_pips", 12.0)),
        trail_distance_pips   = float(row.get("trail_distance_pips",   8.0)),
        trail_step_pips       = float(row.get("trail_step_pips",       4.0)),
        midpoint_bars         = int(row.get("midpoint_bars",           20)),
        max_holding_bars      = int(row.get("max_holding_bars",        48)),
        pending_expiry_bars   = int(row.get("pending_expiry_bars",     2)),
        max_daily_loss_usd    = float(row.get("max_daily_loss_usd",    2.0)),
        bar_resolution_secs   = int(row.get("bar_resolution_secs",    300)),
        cooldown_bars         = int(row.get("cooldown_bars",          10)),
        emergency_multiplier  = float(row.get("emergency_multiplier", 4.0)),
        cooldown_enabled      = bool(int(row.get("cooldown_enabled", 1))),
        active_strategy       = str(row.get("active_strategy", "V22-shad")),
    )
