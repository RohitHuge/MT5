#!/usr/bin/env python3
"""Validate a shortlist of OCO parameter sets across multiple days.

Reads the top N rows from a sweep CSV, re-runs each on every requested day,
and reports cross-day stability (mean profit factor, worst day, total trades).

    python3 validate.py --from-csv /tmp/sw/day1.csv --top 12 \
        --dates 2026-11-16,2026-11-17,2026-11-18,2026-11-20
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

FIELDS = ["distance_pips", "trail_activation_pips", "trail_distance_pips",
          "initial_sl_pips", "trail_step_pips", "session_filter", "hard_tp_pips"]


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def pf_of(row: dict[str, Any], min_trades: int) -> float:
    m = row.get("metrics") or {}
    trades = m.get("total_trades") or 0
    if not row.get("ok") or trades < min_trades:
        return -1.0
    pf = m.get("profit_factor")
    if pf is None:
        return 1000.0 if (m.get("net_pnl") or 0) > 0 else 0.0
    return float(pf)


def run_one(base: str, token: str, day: str, params: dict[str, Any],
            timeout: float) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {"symbol": "XAUUSD", "timeframe": "M1",
            "from_date": day, "to_date": day, "params": params}
    started = time.time()
    try:
        resp = requests.post(f"{base}/backtest", json=body, headers=headers, timeout=timeout)
        payload = resp.json()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "day": day, "params": params}
    payload["day"] = day
    payload["params"] = params
    payload["elapsed"] = round(time.time() - started, 1)
    return payload


def load_shortlist(path: Path, top: int) -> list[dict[str, float]]:
    rows: list[dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(r)

    def key(r: dict[str, str]) -> float:
        try:
            return float(r.get("profit_factor") or 0)
        except ValueError:
            return 0.0

    rows.sort(key=key, reverse=True)
    out: list[dict[str, float]] = []
    for r in rows[:top]:
        out.append({k: float(r[k]) for k in FIELDS if r.get(k) not in ("", None)})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://100.97.125.90:8091")
    ap.add_argument("--token", default=os.getenv("RUNNER_TOKEN", ""))
    ap.add_argument("--from-csv", required=True)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--dates", required=True)
    ap.add_argument("--min-trades", type=int, default=20)
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--out", default="/tmp/sw/validation.csv")
    args = ap.parse_args()

    days = [d.strip() for d in args.dates.split(",") if d.strip()]
    shortlist = load_shortlist(Path(args.from_csv), args.top)
    log(f"validating {len(shortlist)} param sets over {len(days)} days "
        f"= {len(shortlist) * len(days)} runs")

    rows: list[dict[str, Any]] = []
    n = 0
    for params in shortlist:
        for day in days:
            n += 1
            row = run_one(args.base, args.token, day, params, args.timeout)
            rows.append(row)
            m = row.get("metrics") or {}
            log(f"{n} {day} act={params.get('trail_activation_pips')} "
                f"dist={params.get('trail_distance_pips')} sl={params.get('initial_sl_pips')} "
                f"-> pf={m.get('profit_factor')} trades={m.get('total_trades')} "
                f"net={m.get('net_pnl')}")

            with open(args.out, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["day"] + FIELDS + ["trades", "win_rate", "net_pnl",
                                               "profit_factor", "max_drawdown", "elapsed", "ok"])
                for r in rows:
                    p, m2 = r.get("params") or {}, r.get("metrics") or {}
                    w.writerow([r.get("day")] + [p.get(k, "") for k in FIELDS] +
                               [m2.get("total_trades"), m2.get("win_rate"),
                                m2.get("net_pnl"), m2.get("profit_factor"),
                                m2.get("max_drawdown"), r.get("elapsed"), r.get("ok")])

    # Aggregate per param set
    agg: dict[tuple, list[dict[str, Any]]] = {}
    for r in rows:
        p = r["params"]
        agg.setdefault(tuple(p[k] for k in FIELDS), []).append(r)

    table = []
    for key, rs in agg.items():
        pfs = [pf_of(r, args.min_trades) for r in rs]
        valid = [p for p in pfs if p > 0]
        trades = [(r.get("metrics") or {}).get("total_trades") or 0 for r in rs]
        net = sum((r.get("metrics") or {}).get("net_pnl") or 0 for r in rs)
        table.append({
            "act": key[1], "dist": key[2], "sl": key[3],
            "days": len(valid),
            "mean_pf": statistics.mean(valid) if valid else 0.0,
            "min_pf": min(valid) if valid else 0.0,
            "total_trades": sum(trades),
            "total_net": round(net, 2),
        })

    table.sort(key=lambda r: (r["days"], r["mean_pf"]), reverse=True)

    print(f"\n{'act':>5} {'dist':>5} {'sl':>5} {'days':>5} {'meanPF':>7} "
          f"{'minPF':>6} {'trades':>7} {'net':>9}")
    print("-" * 62)
    for r in table:
        print(f"{r['act']:>5.0f} {r['dist']:>5.0f} {r['sl']:>5.0f} {r['days']:>5} "
              f"{r['mean_pf']:>7.2f} {r['min_pf']:>6.2f} {r['total_trades']:>7} "
              f"{r['total_net']:>9.2f}")

    if table:
        best = table[0]
        payload = {
            "distance_pips": 10.0,
            "trail_activation_pips": best["act"],
            "trail_distance_pips": best["dist"],
            "initial_sl_pips": best["sl"],
            "trail_step_pips": 5.0,
            "session_filter": 1,
            "hard_tp_pips": 0.0,
            "lots": 0.01,
        }
        Path("sweep_best.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        log(f"best -> sweep_best.json: {payload}")

    log(f"wrote {args.out}")


if __name__ == "__main__":
    main()
