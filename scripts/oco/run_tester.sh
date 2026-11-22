#!/usr/bin/env bash
# Run the MT5 Strategy Tester headlessly on the VPS.
#
# The tester cannot share the terminal instance with the live EA, so this
# script optionally stops the live terminal, runs the test, and restarts it.
#
# Usage:
#   ./run_tester.sh /root/ocosrc/tester_1d.ini [inputs.set]
#
# Env:
#   MT5_DIR, WINEPREFIX, DISPLAY, TIMEOUT, STOP_LIVE=1, RESTART_LIVE=1, CSV
set -euo pipefail

MT5_DIR="${MT5_DIR:-/root/.mt5/drive_c/Program Files/MetaTrader 5}"
WINEPREFIX="${WINEPREFIX:-/root/.mt5}"
DISPLAY="${DISPLAY:-:99}"
TIMEOUT="${TIMEOUT:-600}"
STOP_LIVE="${STOP_LIVE:-1}"
RESTART_LIVE="${RESTART_LIVE:-1}"
CSV="${CSV:-$WINEPREFIX/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv}"

# MT5_START_CONFIG must be a Windows path (Z:\...). If only MT5_START_INI
# (a Linux path) is provided, convert it here.
if [ -z "${MT5_START_CONFIG:-}" ] && [ -n "${MT5_START_INI:-}" ]; then
  MT5_START_CONFIG="Z:${MT5_START_INI//\//\\}"
fi

INI="${1:?usage: run_tester.sh <tester.ini> [inputs.set]}"
SET_FILE="${2:-}"

[ -f "$INI" ] || { echo "missing ini: $INI" >&2; exit 1; }
INI="$(cd "$(dirname "$INI")" && pwd)/$(basename "$INI")"

mkdir -p "$MT5_DIR/MQL5/Profiles/Tester"
AUTO_SET="${INI%.ini}.set"
if [ -z "$SET_FILE" ] && [ -f "$AUTO_SET" ]; then
  SET_FILE="$AUTO_SET"
fi
if [ -n "$SET_FILE" ] && [ -f "$SET_FILE" ]; then
  cp "$SET_FILE" "$MT5_DIR/MQL5/Profiles/Tester/$(basename "$SET_FILE")"
  echo "inputs: $(basename "$SET_FILE")"
fi

WAS_RUNNING=0
if pgrep -f 'terminal64\.exe' >/dev/null 2>&1; then WAS_RUNNING=1; fi

start_live() {
  echo "starting live terminal..."
  if [ -n "${MT5_START_CONFIG:-}" ]; then
    setsid -f env DISPLAY="$DISPLAY" WINEPREFIX="$WINEPREFIX" \
      wine "$MT5_DIR/terminal64.exe" "/config:$MT5_START_CONFIG" >/tmp/mt5.log 2>&1 </dev/null
  else
    setsid -f env DISPLAY="$DISPLAY" WINEPREFIX="$WINEPREFIX" \
      wine "$MT5_DIR/terminal64.exe" >/tmp/mt5.log 2>&1 </dev/null
  fi
  sleep 20
  echo "health: $(curl -sS -m 5 http://127.0.0.1:8002/health 2>/dev/null || echo 'no health')"
  echo "oco health: $(curl -sS -m 5 http://127.0.0.1:8003/health 2>/dev/null || echo 'no oco')"
}

cleanup() {
  pkill -f metatester64 >/dev/null 2>&1 || true
  if [ "$WAS_RUNNING" = "1" ] && [ "$RESTART_LIVE" = "1" ] && \
     ! pgrep -f 'terminal64\.exe' >/dev/null 2>&1; then
    start_live
  fi
}
trap cleanup EXIT

if [ "$STOP_LIVE" = "1" ] && [ "$WAS_RUNNING" = "1" ]; then
  echo "stopping live terminal..."
  DISPLAY="$DISPLAY" WINEPREFIX="$WINEPREFIX" wine taskkill /IM terminal64.exe >/dev/null 2>&1 || true
  for _ in $(seq 1 30); do
    pgrep -f 'terminal64\.exe' >/dev/null 2>&1 || break
    sleep 1
  done
fi

rm -f "$CSV"
rm -f "$MT5_DIR"/oco_report*

WIN_INI="Z:${INI//\//\\}"
echo "running: $WIN_INI"
cd "$MT5_DIR"
rc=0
DISPLAY="$DISPLAY" WINEPREFIX="$WINEPREFIX" timeout "$TIMEOUT" \
  wine terminal64.exe "/config:$WIN_INI" >/tmp/oco_tester.out 2>&1 || rc=$?
echo "tester exit=$rc (log: /tmp/oco_tester.out)"

# Drop the tester's wineserver so it cannot hold the calling session's pipes.
if [ "$WAS_RUNNING" = "1" ]; then
  WINEPREFIX="$WINEPREFIX" wineserver -k >/dev/null 2>&1 || true
fi

if [ -f "$CSV" ]; then
  echo "csv: $CSV ($(( $(wc -l < "$CSV") - 1 )) trades)"
else
  echo "WARNING: no CSV produced" >&2
fi
