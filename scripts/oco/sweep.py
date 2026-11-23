#!/usr/bin/env python3
"""OCO parameter sweep driver.

Runs combinations sequentially through the backtest-runner API and ranks them
by profit factor. Prints a ranked table and writes a CSV.

Example (on the MT5 VPS):

    python3 sweep.py --date 2026-11-19 --jobs 1 \
        --token "$RUNNER_TOKEN"

    python3 sweep.py --dates 2026-11-16,2026-11-17,2026-11-20 --top 10
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def run_one(base: str, token: str, symbol: str, tf: str,
            day: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {
        "symbol": symbol,
        "timeframe": tf,
        "from_date": day,
        "to_date": day,
        "params": params,
    }
    started = time.time()
    try:
        resp = requests.post(f"{base}/backtest", json=body, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        return {"ok": False, "error": str(exc), "params": params, "day": day,
                "elapsed": round(time.time() - started, 1)}

    if resp.status_code == 409:
        return {"ok": False, "error": "busy", "params": params, "day": day,
                "elapsed": round(time.time() - started, 1)}

    try:
        payload = resp.json()
    except ValueError:
        return {"ok": False, "error": f"bad json ({resp.status_code})",
                "params": params, "day": day, "elapsed": round(time.time() - started, 1)}

    payload["params"] = params
    payload["day"] = day
    payload["elapsed"] = round(time.time() - started, 1)
    return payload


def score(row: dict[str, Any], min_trades: int) -> float:
    """Rank by profit factor; reject thin samples and non-trading configs."""
    metrics = row.get("metrics") or {}
    trades = metrics.get("total_trades") or 0
    if not row.get("ok") or trades < min_trades:
        return -1.0
    pf = metrics.get("profit_factor")
    if pf is None:
        # no losing trades: excellent, but cap so a 1-trade fluke cannot dominate
        pf = 1000.0 if (metrics.get("net_pnl") or 0) > 0 else 0.0
    return float(pf)


FIELDS = ["distance_pips", "trail_activation_pips", "trail_distance_pips",
          "initial_sl_pips", "trail_step_pips", "session_filter", "hard_tp_pips"]


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["day"] + FIELDS + [
            "trades", "winners", "win_rate", "net_pnl", "profit_factor",
            "avg_win", "avg_loss", "max_drawdown", "elapsed_sec", "ok", "error",
        ])
        for r in rows:
            m = r.get("metrics") or {}
            p = r.get("params") or {}
            w.writerow(
                [r.get("day")]
                + [p.get(k, "") for k in FIELDS]
                + [m.get("total_trades"), m.get("winners"), m.get("win_rate"),
                   m.get("net_pnl"), m.get("profit_factor"), m.get("avg_win"),
                   m.get("avg_loss"), m.get("max_drawdown"), r.get("elapsed"),
                   r.get("ok"), r.get("error", "")]
            )


def print_table(rows: list[dict[str, Any]], min_trades: int, top: int) -> None:
    ranked = sorted(rows, key=lambda r: score(r, min_trades), reverse=True)[:top]
    header = (f"{'#':>2}  {'PF':>6}  {'trades':>6}  {'net':>8}  {'win%':>5}  "
              f"{'DD':>7}  {'act':>4}  {'dist':>4}  {'sl':>4}  {'sess':>4}  day")
    print("\n" + header)
    print("-" * len(header))
    for i, r in enumerate(ranked, 1):
        m = r.get("metrics") or {}
        p = r.get("params") or {}
        pf = m.get("profit_factor")
        print(f"{i:>2}  {(pf if pf is not None else 999):>6.2f}  "
              f"{(m.get('total_trades') or 0):>6}  "
              f"{(m.get('net_pnl') or 0):>8.2f}  "
              f"{100 * (m.get('win_rate') or 0):>5.1f}  "
              f"{(m.get('max_drawdown') or 0):>7.2f}  "
              f"{p.get('trail_activation_pips'):>4}  "
              f"{p.get('trail_distance_pips'):>4}  "
              f"{p.get('initial_sl_pips'):>4}  "
              f"{p.get('session_filter'):>4}  {r.get('day')}")
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://100.97.125.90:8091")
    ap.add_argument("--token", default=os.getenv("RUNNER_TOKEN", ""))
    ap.add_argument("--symbol", default="XAUUSD")
    ap.add_argument("--timeframe", default="M1")
    ap.add_argument("--date", default=None, help="single day YYYY-MM-DD")
    ap.add_argument("--dates", default=None, help="comma-separated days for multi-day ranking")
    ap.add_argument("--min-trades", type=int, default=20)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--resume", default=None, help="existing sweep CSV to skip finished combos")
    args = ap.parse_args()

    if args.dates:
        days = [d.strip() for d in args.dates.split(",") if d.strip()]
    elif args.date:
        days = [args.date]
    else:
        raise SystemExit("pass --date or --dates")

    # Grid: distance fixed at 10 as requested; trail always active.
    activations = [10.0, 15.0, 20.0, 25.0, 30.0]
    distances   = [5.0, 10.0, 15.0, 20.0, 25.0]
    stops       = [30.0, 50.0, 80.0]

    combos: list[dict[str, Any]] = []
    for act, dist, sl in itertools.product(activations, distances, stops):
        combos.append({
            "distance_pips": 10.0,
            "trail_activation_pips": act,
            "trail_distance_pips": dist,
            "initial_sl_pips": sl,
            "trail_step_pips": 5.0,
            "session_filter": 1,
            "hard_tp_pips": 0.0,
            "lots": 0.01,
        })

    done: set[tuple] = set()
    rows: list[dict[str, Any]] = []
    if args.resume and Path(args.resume).exists():
        with open(args.resume, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                key = (r["day"],) + tuple(r[k] for k in FIELDS)
                done.add(key)
        log(f"resuming: {len(done)} combos already done")

    total = len(combos) * len(days)
    n = 0
    started = time.time()

    for day in days:
        for params in combos:
            key = (day,) + tuple(str(params[k]) for k in FIELDS)
            n += 1
            if key in done:
                continue

            row = run_one(args.base, args.token, args.symbol, args.timeframe,
                          day, params, args.timeout)
            rows.append(row)

            m = row.get("metrics") or {}
            status = "OK " if row.get("ok") else "ERR"
            log(f"{n}/{total} {day} act={params['trail_activation_pips']:>4} "
                f"dist={params['trail_distance_pips']:>4} sl={params['initial_sl_pips']:>4} "
                f"-> {status} pf={m.get('profit_factor')} trades={m.get('total_trades')} "
                f"net={m.get('net_pnl')} ({row.get('elapsed')}s)")

            if args.out:
                write_csv(Path(args.out), rows)

    if args.out:
        write_csv(Path(args.out), rows)
        log(f"wrote {args.out} ({len(rows)} rows)")

    print_table(rows, args.min_trades, args.top)

    if len(days) > 1:
        # Aggregate per parameter set across days
        agg: dict[tuple, list[float]] = {}
        for r in rows:
            if not r.get("ok"):
                continue
            p = r["params"]
            key = tuple(p[k] for k in FIELDS)
            agg.setdefault(key, []).append(score(r, args.min_trades))

        print("Cross-day stability (mean PF over days, min 2 valid days):")
        ranked = sorted(
            ((k, v) for k, v in agg.items() if len(v) >= 2),
            key=lambda kv: statistics.mean(kv[1]),
            reverse=True,
        )[:args.top]
        for i, (key, vals) in enumerate(ranked, 1):
            print(f"{i:>2}  meanPF={statistics.mean(vals):.2f}  "
                  f"days={len(vals)}  act={key[1]} dist={key[2]} sl={key[3]}")
        print()

        best = ranked[0][0] if ranked else None
        if best:
            payload = {k: float(best[i]) if k != "session_filter" else int(float(best[i]))
                       for i, k in enumerate(FIELDS)}
            out = Path("sweep_best.json")
            out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            log(f"best params -> {out}: {payload}")

    log(f"done in {round(time.time() - started, 1)}s")


if __name__ == "__main__":
    main()
