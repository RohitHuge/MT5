"""Dump raw cached candles around given indices to inspect feed integrity."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .data import CACHE_DIR


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        CACHE_DIR / "XAUTUSD_1m_20261116_20261121.json"
    lo = int(sys.argv[2]) if len(sys.argv) > 2 else 6025
    hi = int(sys.argv[3]) if len(sys.argv) > 3 else 6040

    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = sorted(payload["candles"], key=lambda r: int(r["time"]))

    print(f"file: {path.name}")
    print(f"rows: {len(rows)}  showing {lo}..{hi}\n")
    print(f"{'idx':>6} {'time':16} {'open':>10} {'high':>10} {'low':>10} {'close':>10} {'vol':>10}")
    for i in range(max(0, lo), min(hi, len(rows))):
        r = rows[i]
        ts = datetime.fromtimestamp(int(r["time"]), tz=timezone.utc)
        print(f"{i:>6} {ts:%m-%d %H:%M} {float(r['open']):>10.2f} {float(r['high']):>10.2f} "
              f"{float(r['low']):>10.2f} {float(r['close']):>10.2f} "
              f"{float(r.get('volume') or 0):>10.0f}")

    # Distribution of exact-flat bars and price levels
    flats = [r for r in rows
             if float(r["open"]) == float(r["high"]) == float(r["low"]) == float(r["close"])]
    print(f"\nexact flat bars (O=H=L=C): {len(flats)} / {len(rows)}")
    deviating = [r for r in flats if abs(float(r["close"]) - 3545) > 50]
    print(f"  of those, >50 away from 3545: {len(deviating)}")
    if deviating:
        print("  sample:")
        for r in deviating[:10]:
            ts = datetime.fromtimestamp(int(r["time"]), tz=timezone.utc)
            print(f"    {ts:%m-%d %H:%M} flat at {float(r['close']):.2f}")


if __name__ == "__main__":
    main()
