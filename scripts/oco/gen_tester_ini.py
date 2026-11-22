#!/usr/bin/env python3
"""Generate a MetaTrader 5 Strategy Tester .ini (and optional input .set file).

Examples
--------
python gen_tester_ini.py --from-date 2026.11.19 --to-date 2026.11.20 \
    --out /root/ocosrc/tester_1d.ini

python gen_tester_ini.py --from-date 2026.11.16 --to-date 2026.11.21 \
    --param InpSessionFilter=2 --param InpDistancePips=40 \
    --out /root/ocosrc/tester_ny.ini
"""
from __future__ import annotations

import argparse
from pathlib import Path


def parse_kv(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"bad --param {item!r}: expected Key=Value")
        key, value = item.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--expert", default="OCO_Strategy")
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--period", default="M1")
    p.add_argument("--model", default="4", help="4 = every tick based on real ticks")
    p.add_argument("--from-date", required=True, help="YYYY.MM.DD")
    p.add_argument("--to-date", required=True, help="YYYY.MM.DD")
    p.add_argument("--deposit", default="1000")
    p.add_argument("--leverage", default="1:100")
    p.add_argument("--report", default="oco_report")
    p.add_argument("--param", action="append", default=[], help="input override Key=Value")
    p.add_argument("--set-file", default=None)
    p.add_argument("--out", default="tester.ini")
    args = p.parse_args()

    params = parse_kv(args.param)

    lines = [
        "[Tester]",
        f"Expert={args.expert}",
        f"Symbol={args.symbol}",
        f"Period={args.period}",
        f"Model={args.model}",
        f"FromDate={args.from_date}",
        f"ToDate={args.to_date}",
        f"Deposit={args.deposit}",
        f"Leverage={args.leverage}",
        "Optimization=0",
        "ShutdownTerminal=1",
        f"Report={args.report}",
        "ReplaceReport=1",
    ]

    set_path: Path | None = None
    if params:
        set_path = Path(args.set_file) if args.set_file else Path(args.out).with_suffix(".set")
        set_path.write_text(
            "\n".join(f"{k}={v}" for k, v in params.items()) + "\n", encoding="utf-8"
        )
        lines.append(f"ExpertParameters={set_path.name}")

    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out}" + (f" and {set_path}" if set_path else ""))


if __name__ == "__main__":
    main()
