"""OCO backtest runner.

Wraps the MT5 Strategy Tester so the dashboard can run OCO backtests:

    POST /backtest {symbol, timeframe, from_date, to_date, params}
      -> {ok, trades[], metrics, candles_used, tester_tail}

The actual test is executed by `run_tester.sh` (wine + terminal64.exe). Only
one test runs at a time because the tester needs the terminal instance.
"""
from __future__ import annotations

import csv
import hmac
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

RUNNER_BIND       = os.getenv("RUNNER_BIND", "127.0.0.1")
RUNNER_PORT       = int(os.getenv("RUNNER_PORT", "8091"))
RUNNER_TOKEN      = os.getenv("RUNNER_TOKEN", "")
RUN_TESTER_SCRIPT = os.getenv("RUN_TESTER_SCRIPT", "/opt/backtest-runner/run_tester.sh")
MT5_DIR           = os.getenv("MT5_DIR", "/root/.mt5/drive_c/Program Files/MetaTrader 5")
CSV_PATH          = os.getenv("OCO_CSV_PATH",
                              "/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv")
WORK_DIR          = Path(os.getenv("OCO_WORK_DIR", "/tmp/oco-bt"))
STOP_LIVE         = os.getenv("STOP_LIVE", "1")
RESTART_LIVE      = os.getenv("RESTART_LIVE", "1")
TESTER_TIMEOUT    = int(os.getenv("TESTER_TIMEOUT", "600"))
TESTER_MODEL      = os.getenv("TESTER_MODEL", "4")
TESTER_EXPERT     = os.getenv("TESTER_EXPERT", "OCO_Tester")
WINESERVER_RESET  = os.getenv("WINESERVER_RESET", "1")
WINEPREFIX        = os.getenv("WINEPREFIX", "/root/.mt5")
DEFAULT_DEPOSIT   = os.getenv("DEFAULT_DEPOSIT", "1000")
DEFAULT_LEVERAGE  = os.getenv("DEFAULT_LEVERAGE", "1:100")
MT5_START_CONFIG  = os.getenv("MT5_START_CONFIG", "")
MT5_START_INI     = os.getenv("MT5_START_INI", "")
LOG_LEVEL         = os.getenv("LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("oco-backtest-runner")

_RUN_LOCK = threading.Lock()


# ─────────────────────────────────────────────────────────────────────────────
# Parameter mapping (API snake_case -> EA input names)
# ─────────────────────────────────────────────────────────────────────────────

PARAM_MAP: dict[str, str] = {
    "magic":                     "InpMagic",
    "lots":                      "InpLots",
    "pip_points":                "InpPipPoints",
    "reference_method":          "InpReferenceMethod",
    "midpoint_bars":             "InpMidpointBars",
    "distance_pips":             "InpDistancePips",
    "initial_sl_pips":           "InpInitialSlPips",
    "trail_activation_pips":     "InpTrailActivationPips",
    "trail_distance_pips":       "InpTrailDistancePips",
    "trail_step_pips":           "InpTrailStepPips",
    "use_atr_trail":             "InpUseAtrTrail",
    "trail_atr_multiplier":      "InpTrailAtrMultiplier",
    "atr_period":                "InpAtrPeriod",
    "trail_tighten_after_bars":  "InpTrailTightenAfterBars",
    "trail_tighten_step_pips":   "InpTrailTightenStepPips",
    "trail_min_distance_pips":   "InpTrailMinDistancePips",
    "hard_tp_pips":              "InpHardTpPips",
    "partial_tp_pips":           "InpPartialTpPips",
    "partial_close_pct":         "InpPartialClosePct",
    "max_holding_bars":          "InpMaxHoldingBars",
    "pending_expiry_bars":       "InpPendingExpiryBars",
    "cooldown_bars":             "InpCooldownBars",
    "session_filter":            "InpSessionFilter",
    "trend_filter":              "InpTrendFilter",
    "ema_fast":                  "InpEmaFast",
    "ema_slow":                  "InpEmaSlow",
    "min_atr_pips":              "InpMinAtrPips",
    "max_spread_points":         "InpMaxSpreadPoints",
}


def _norm_value(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return f"{value:.10g}"
    text = str(value).strip()
    if text.lower() in ("true", "false"):
        return "1" if text.lower() == "true" else "0"
    return text


def map_params(params: dict[str, Any]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for key, value in (params or {}).items():
        if key.startswith("Inp"):
            target = key
        elif key in PARAM_MAP:
            target = PARAM_MAP[key]
        else:
            log.warning("ignoring unknown backtest param %r", key)
            continue
        mapped[target] = _norm_value(value)

    # The tester must trade; the HTTP server is disabled automatically.
    mapped.setdefault("InpEnabled", "1")
    return mapped


def tester_date(value: str) -> str:
    text = str(value).strip()
    m = re.fullmatch(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", text)
    if not m:
        raise ValueError(f"invalid date {value!r}: expected YYYY.MM.DD or YYYY-MM-DD")
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"


def _as_date(value: str) -> date:
    text = str(value).strip()
    m = re.fullmatch(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", text)
    if not m:
        raise ValueError(f"invalid date {value!r}")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def tester_range(from_date: str, to_date: str) -> tuple[str, str, str | None]:
    """Return (FromDate, ToDate, keep_day).

    This MT5 build refuses to start the tester when FromDate == ToDate
    ("tester didn't start"), so a single-day request is widened to two days
    and trades are filtered back to the requested day afterwards.
    """
    lo = _as_date(from_date)
    hi = _as_date(to_date)

    if lo == hi:
        widened = hi + timedelta(days=1)
        return tester_date(from_date), tester_date(widened.isoformat()), from_date
    return tester_date(from_date), tester_date(to_date), None


# ─────────────────────────────────────────────────────────────────────────────
# Request model
# ─────────────────────────────────────────────────────────────────────────────

class BacktestRequest(BaseModel):
    symbol: str = "XAUUSD"
    timeframe: str = "M1"
    from_date: str
    to_date: str
    params: dict[str, Any] = Field(default_factory=dict)
    deposit: str | None = None
    leverage: str | None = None


# ─────────────────────────────────────────────────────────────────────────────
# Tester orchestration
# ─────────────────────────────────────────────────────────────────────────────

def _write_tester_files(run_id: str, req: BacktestRequest,
                        mapped: dict[str, str]) -> tuple[Path, Path, str, str | None]:
    work = WORK_DIR / run_id
    work.mkdir(parents=True, exist_ok=True)

    set_path = work / "inputs.set"
    set_path.write_text("\n".join(f"{k}={v}" for k, v in sorted(mapped.items())) + "\n", encoding="utf-8")

    report = f"oco_bt_{run_id}"
    from_s, to_s, keep_day = tester_range(req.from_date, req.to_date)

    # The tester resolves ExpertParameters relative to MQL5/Profiles/Tester.
    profiles = Path(MT5_DIR) / "MQL5" / "Profiles" / "Tester"
    try:
        profiles.mkdir(parents=True, exist_ok=True)
        (profiles / set_path.name).write_text(set_path.read_text(encoding="utf-8"),
                                              encoding="utf-8")
    except OSError as exc:
        log.warning("could not install %s into %s: %s", set_path.name, profiles, exc)

    ini = "\n".join([
        "[Tester]",
        "Expert=OCO_Tester",
        f"Symbol={req.symbol}",
        f"Period={req.timeframe.upper()}",
        f"Model={TESTER_MODEL}",
        f"FromDate={from_s}",
        f"ToDate={to_s}",
        f"Deposit={req.deposit or DEFAULT_DEPOSIT}",
        f"Leverage={req.leverage or DEFAULT_LEVERAGE}",
        "Optimization=0",
        "ShutdownTerminal=1",
        f"Report={report}",
        "ReplaceReport=1",
        f"ExpertParameters={set_path.name}",
        "",
    ])
    ini_path = work / "tester.ini"
    ini_path.write_text(ini, encoding="utf-8")
    return ini_path, set_path, report, keep_day


def _tail(path: str, lines: int = 40) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:])
    except OSError:
        return ""


def _run_tester(ini_path: Path, set_path: Path, report: str) -> tuple[int, str, str]:
    env = os.environ.copy()
    env.update({
        "MT5_DIR": MT5_DIR,
        "CSV": CSV_PATH,
        "REPORT": report,
        "TIMEOUT": str(TESTER_TIMEOUT),
        "STOP_LIVE": STOP_LIVE,
        "RESTART_LIVE": RESTART_LIVE,
    })
    if MT5_START_INI:
        env["MT5_START_INI"] = MT5_START_INI
    elif MT5_START_CONFIG:
        env["MT5_START_CONFIG"] = MT5_START_CONFIG

    # The tester wedges ("tester didn't start") if a previous run aborted,
    # so every pass starts from a clean Wine state.
    if WINESERVER_RESET != "0":
        subprocess.run(["wineserver", "-k"], env=env, capture_output=True, timeout=60)
        time.sleep(3)
        subprocess.run(["pkill", "-9", "-f", "metatester64"], capture_output=True)

    try:
        proc = subprocess.run(
            ["bash", RUN_TESTER_SCRIPT, str(ini_path), str(set_path)],
            env=env,
            capture_output=True,
            text=True,
            timeout=TESTER_TIMEOUT + 240,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.stdout or ""), "tester timed out"


def _parse_mt5_time(value: str | None) -> str | None:
    if not value:
        return value
    try:
        dt = datetime.strptime(value.strip(), "%Y.%m.%d %H:%M:%S")
        return dt.replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return value


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _read_trades(keep_day: str | None = None) -> list[dict[str, Any]]:
    path = Path(CSV_PATH)
    if not path.exists():
        return []

    keep = None
    if keep_day:
        keep = _as_date(keep_day).isoformat()

    trades: list[dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            opened = (row.get("opened_at") or "").strip()
            if keep and not opened.startswith(keep.replace("-", ".")):
                continue
            profit = _num(row.get("profit")) or 0.0
            trades.append({
                "ticket": int(_num(row.get("ticket")) or 0),
                "direction": row.get("direction"),
                "entry_price": _num(row.get("entry")),
                "sl_price": _num(row.get("initial_sl")),
                "final_sl": _num(row.get("final_sl")),
                "peak": _num(row.get("peak")),
                "tp_price": 0.0,
                "close_price": _num(row.get("exit_price")),
                "outcome": row.get("reason"),
                "lots": _num(row.get("lots")),
                "gross_pnl": profit,
                "commission": 0.0,
                "net_pnl": profit,
                "opened_at": _parse_mt5_time(row.get("opened_at")),
                "closed_at": _parse_mt5_time(row.get("closed_at")),
                "bars_held": int(_num(row.get("bars_held")) or 0),
            })
    return trades


def compute_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    pnls = [float(t.get("net_pnl") or 0.0) for t in trades]
    winners = [p for p in pnls if p > 0]
    losers = [p for p in pnls if p < 0]

    equity = peak = max_dd = 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    sharpe = None
    if len(pnls) > 1:
        mean = sum(pnls) / len(pnls)
        var = sum((p - mean) ** 2 for p in pnls) / (len(pnls) - 1)
        std = var ** 0.5
        if std > 0:
            sharpe = round(mean / std, 3)

    by_reason: dict[str, int] = {}
    for t in trades:
        reason = str(t.get("outcome") or "UNKNOWN")
        by_reason[reason] = by_reason.get(reason, 0) + 1

    return {
        "total_trades": len(pnls),
        "winners": len(winners),
        "losers": len(losers),
        "win_rate": round(len(winners) / len(pnls), 4) if pnls else 0.0,
        "net_pnl": round(sum(pnls), 2),
        "gross_win": round(sum(winners), 2),
        "gross_loss": round(abs(sum(losers)), 2),
        "profit_factor": round(sum(winners) / abs(sum(losers)), 3) if losers else None,
        "avg_win": round(sum(winners) / len(winners), 2) if winners else 0.0,
        "avg_loss": round(sum(losers) / len(losers), 2) if losers else 0.0,
        "max_drawdown": round(max_dd, 2),
        "sharpe": sharpe,
        "by_reason": by_reason,
    }


def _bars_generated() -> int | None:
    log_text = _tail("/tmp/oco_tester.out", lines=200)
    m = re.search(r"(\d+)\s+bars", log_text)
    return int(m.group(1)) if m else None


def run_backtest(req: BacktestRequest) -> dict[str, Any]:
    run_id = uuid.uuid4().hex[:10]
    started = time.time()

    try:
        mapped = map_params(req.params)
        ini_path, set_path, report, keep_day = _write_tester_files(run_id, req, mapped)
    except Exception as exc:
        return {"ok": False, "error": f"invalid request: {exc}", "trades": []}

    log.info("running backtest %s %s %s %s -> %s", run_id, req.symbol, req.timeframe,
             req.from_date, req.to_date)

    rc, stdout, stderr = _run_tester(ini_path, set_path, report)
    tail = _tail("/tmp/oco_tester.out")

    if not Path(CSV_PATH).exists():
        return {
            "ok": False,
            "run_id": run_id,
            "error": "tester produced no trade log",
            "tester_tail": tail,
            "stdout": stdout[-2000:],
            "stderr": stderr[-2000:],
            "trades": [],
        }

    trades = _read_trades(keep_day)
    metrics = compute_metrics(trades)

    return {
        "ok": True,
        "run_id": run_id,
        "symbol": req.symbol,
        "timeframe": req.timeframe.upper(),
        "from_date": req.from_date,
        "to_date": req.to_date,
        "trades": trades,
        "metrics": metrics,
        "candles_used": _bars_generated(),
        "elapsed_sec": round(time.time() - started, 2),
        "tester_rc": rc,
        "tester_tail": tail if rc != 0 else "",
    }


# ─────────────────────────────────────────────────────────────────────────────
# API
# ─────────────────────────────────────────────────────────────────────────────

app = FastAPI(title="OCO Backtest Runner", version="1.0.0")


@app.middleware("http")
async def require_token(request: Request, call_next):
    if RUNNER_TOKEN and request.url.path != "/health":
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer ") or not hmac.compare_digest(header[7:], RUNNER_TOKEN):
            return JSONResponse(status_code=401, content={"error": "unauthorized"})
    return await call_next(request)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "oco-backtest-runner",
        "busy": _RUN_LOCK.locked(),
        "script": RUN_TESTER_SCRIPT,
        "script_exists": Path(RUN_TESTER_SCRIPT).exists(),
        "csv_path": CSV_PATH,
        "mt5_dir": MT5_DIR,
        "stop_live": STOP_LIVE,
        "restart_live": RESTART_LIVE,
        "start_config": MT5_START_CONFIG or None,
        "start_ini": MT5_START_INI or None,
    }


@app.post("/backtest")
def backtest(req: BacktestRequest = Body(...)) -> Any:
    if not _RUN_LOCK.acquire(blocking=False):
        return JSONResponse(
            status_code=409,
            content={"ok": False, "error": "another backtest is running", "trades": []},
        )
    try:
        result = run_backtest(req)
    finally:
        _RUN_LOCK.release()

    return JSONResponse(status_code=200, content=result)


if __name__ == "__main__":
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    uvicorn.run(app, host=RUNNER_BIND, port=RUNNER_PORT, log_level=LOG_LEVEL.lower())
