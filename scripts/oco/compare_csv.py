#!/usr/bin/env python3
"""Compare two oco_trades.csv files, ignoring the broker ticket column.

Exit code 0 = identical, 1 = different. Used by verify_determinism.sh.
"""
from __future__ import annotations

import csv
import sys

IGNORE = {"ticket"}


def load(path: str) -> tuple[list[str], list[tuple[str, ...]]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        keep = [i for i, name in enumerate(header) if name not in IGNORE]
        rows = [tuple(row[i] for i in keep) for row in reader if row]
    return [header[i] for i in keep], rows


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: compare_csv.py a.csv b.csv")
    h1, r1 = load(sys.argv[1])
    h2, r2 = load(sys.argv[2])

    if h1 != h2:
        print(f"FAIL header mismatch\n  {h1}\n  {h2}")
        raise SystemExit(1)

    if r1 == r2:
        print(f"PASS identical ({len(r1)} trades, ticket column ignored)")
        return

    print(f"FAIL different ({len(r1)} vs {len(r2)} trades)")
    for i, (a, b) in enumerate(zip(r1, r2)):
        if a != b:
            print(f"  first diff at row {i + 1}:\n    A={a}\n    B={b}")
            break
    if len(r1) != len(r2):
        print(f"  length differs: {len(r1)} vs {len(r2)}")
    raise SystemExit(1)


if __name__ == "__main__":
    main()
