#!/usr/bin/env bash
# Run the same tester configuration twice and prove the trade log is identical.
#
# Usage: ./verify_determinism.sh <tester.ini> [inputs.set]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
INI="${1:?usage: verify_determinism.sh <tester.ini> [inputs.set]}"
SET="${2:-}"
CSV="${CSV:-/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ -n "$SET" ]; then
  "$HERE/run_tester.sh" "$INI" "$SET" >/dev/null
else
  "$HERE/run_tester.sh" "$INI" >/dev/null
fi
cp "$CSV" "$TMP/a.csv"

if [ -n "$SET" ]; then
  "$HERE/run_tester.sh" "$INI" "$SET" >/dev/null
else
  "$HERE/run_tester.sh" "$INI" >/dev/null
fi
cp "$CSV" "$TMP/b.csv"

python3 "$HERE/compare_csv.py" "$TMP/a.csv" "$TMP/b.csv"
