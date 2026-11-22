# OCO tester tooling

Phase 3 scripts for running the OCO EA in the MT5 Strategy Tester.

| File | Purpose |
|---|---|
| `gen_tester_ini.py` | build a `tester.ini` + optional `.set` inputs file |
| `run_tester.sh` | run on the VPS; stops the live terminal, runs the tester, restarts it |
| `run_tester.ps1` | Windows wrapper: scp files, invoke `run_tester.sh`, fetch CSV |
| `verify_determinism.sh` | run twice, compare trade logs ignoring ticket ids |
| `parse_csv.py` | summary metrics from `oco_trades.csv` |
| `compare_csv.py` | row-level CSV diff (ticket column ignored) |

Example (on the VPS):

```bash
cd /root/ocosrc
python3 gen_tester_ini.py --from-date 2026.11.16 --to-date 2026.11.21 \
  --param InpSessionFilter=2 --param InpDistancePips=40 --out tester_ny.ini
bash run_tester.sh tester_ny.ini
python3 parse_csv.py "/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv"
```

The tester cannot share the terminal instance with the live EA, so `run_tester.sh`
stops the live terminal and restarts it afterwards. Set `STOP_LIVE=0` when
running on a dedicated test host.

Trade log is always written to the MQL5 common folder:

```
%APPDATA%\MetaQuotes\Terminal\Common\Files\oco_trades.csv
```

In the Wine prefix: `/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv`.
