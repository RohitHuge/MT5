# OCO backtest runner

Runs OCO backtests through the MT5 Strategy Tester and returns the same
trade/metric shape the dashboard expects.

It must run on a host that has:
- Wine + the MT5 terminal installed
- the OCO EA compiled at `MQL5/Experts/OCO_Strategy.ex5`
- the `run_tester.sh` script

On the MT5 VPS this is `/opt/backtest-runner/` under systemd.

## API

```
POST /backtest
{
  "symbol": "XAUUSD",
  "timeframe": "M1",
  "from_date": "2026-11-19",
  "to_date": "2026-11-20",
  "params": { "distance_pips": 30, "initial_sl_pips": 80, ... }
}
```

Response:

```
{
  "ok": true,
  "run_id": "...",
  "trades": [ ... ],
  "metrics": { "total_trades": 38, "net_pnl": -58.71, ... },
  "candles_used": 1378,
  "elapsed_sec": 42.1
}
```

`params` uses the snake_case names the dashboard UI sends; they are mapped to
the EA's `Inp...` input names. Unknown keys are ignored.

Only one backtest runs at a time (the tester needs the terminal instance).
The runner stops the live terminal, runs the test, then restarts it using
`MT5_START_CONFIG` so the OCO 8003 instance comes back too.

## Environment

```
RUNNER_BIND=100.x.y.z
RUNNER_PORT=8091
RUNNER_TOKEN=change-me
RUN_TESTER_SCRIPT=/opt/backtest-runner/run_tester.sh
MT5_DIR=/root/.mt5/drive_c/Program Files/MetaTrader 5
OCO_CSV_PATH=/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv
OCO_WORK_DIR=/tmp/oco-bt
STOP_LIVE=1
TESTER_TIMEOUT=600
MT5_START_CONFIG=Z:\root\ocosrc\startup_test.ini
```

**Warning:** with `STOP_LIVE=1`, each backtest briefly stops the live MT5
terminal. For production, run this runner on a separate host or a dedicated
portable MT5 instance.
