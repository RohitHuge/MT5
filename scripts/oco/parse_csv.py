#!/usr/bin/env python3
"""Summarise an oco_trades.csv produced by the Strategy Tester.

Usage: python parse_csv.py path/to/oco_trades.csv [--json]
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path


def load(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def f(row: dict, key: str) -> float:
    try:
        return float(row.get(key) or 0.0)
    except ValueError:
        return 0.0


def summarise(rows: list[dict]) -> dict:
    pnl = [f(r, "profit") for r in rows]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    equity = peak = max_dd = 0.0
    for p in pnl:
        equity += p
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    reasons: dict[str, int] = {}
    for r in rows:
        key = r.get("reason") or "UNKNOWN"
        reasons[key] = reasons.get(key, 0) + 1

    return {
        "trades": len(rows),
        "winners": len(wins),
        "losers": len(losses),
        "win_rate": round(len(wins) / len(rows), 4) if rows else 0.0,
        "net_pnl": round(sum(pnl), 2),
        "gross_win": round(sum(wins), 2),
        "gross_loss": round(abs(sum(losses)), 2),
        "profit_factor": round(sum(wins) / abs(sum(losses)), 3) if losses else None,
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "max_drawdown": round(max_dd, 2),
        "by_reason": reasons,
        "first": rows[0].get("opened_at") if rows else None,
        "last": rows[-1].get("closed_at") if rows else None,
    }


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: parse_csv.py <oco_trades.csv> [--json]")
    path = sys.argv[1]
    if not Path(path).exists():
        raise SystemExit(f"file not found: {path}")
    summary = summarise(load(path))
    if "--json" in sys.argv:
        print(json.dumps(summary, indent=2))
    else:
        for key, value in summary.items():
            print(f"{key:16} {value}")


if __name__ == "__main__":
    main()
