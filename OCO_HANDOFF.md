# OCO Strategy — Full Handoff

**Last updated:** 2026-12-03
**Repo HEAD:** `c30118b` (branch `main`, GitHub `RohitHuge/MT5`)
**Status:** Bot live on demo, execution engine is correct, **strategy is not yet profitable**.
Next work is tick-level analysis, not more parameter guessing.

---

## 1. What this system is

An **OCO dual-stop breakout with trailing SL** on XAUUSD M1, written entirely in MQL5.

Per cycle:
1. Reference price (live bid/ask mid).
2. Place **BUY STOP** at `ref + distance` and **SELL STOP** at `ref − distance`.
3. Both carry an initial SL of `initial_sl`. Whichever fills first wins; the sibling is cancelled.
4. Once profit ≥ `trail_activation`, SL follows the extreme at `trail_distance`, ratcheting only
   in the profitable direction, minimum step `trail_step`.
5. Exit by trailed SL, hard TP, partial close, stall exit (v2, not built), or timeout.
6. Cooldown, then next cycle. In continuous mode the next pair goes up **immediately**.

**Architectural rule:** all strategy logic lives in MQL5. Python is control-plane only
(`oco-control` telemetry, `backtest-runner` orchestration). Do not add strategy decisions to Python.

---

## 2. Infrastructure

### Hosts

| Host | Alias | Address | Role |
|---|---|---|---|
| MT5 VPS | `ssh mt5` | 162.35.48.254 / tailscale `100.97.125.90` | MT5 terminal + EA + control services |
| App server | `ssh srv` | 100.71.32.20 | Coolify stack, dashboard, `https://mt5.qdeploy.online` |
| Local | — | Windows | MT5 build 6308, tick export, tester sweeps |

### Ports

| Port | Service | Binding |
|---:|---|---|
| 8002 | `MT5Bridge` EA (market orders, `/candles`, `/account`) | `0.0.0.0` + UFW (tailscale only) |
| 8003 | **OCO EA** HTTP control server | `0.0.0.0` + UFW (tailscale only) |
| 8090 | `oco-control` (FastAPI, SQLite) | `100.97.125.90` only |
| 8091 | `backtest-runner` (FastAPI) | `100.97.125.90` only |

### Paths — MT5 VPS (`ssh mt5`)

```
Wine prefix          /root/.mt5
Terminal             /root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe
EA sources+binary    .../MetaTrader 5/MQL5/Experts/{OCO_Strategy,OCO_Tester}.{mq5,ex5}
     headers         .../MetaTrader 5/MQL5/Experts/oco/*.mqh
Build staging        /root/ocosrc/           (compile here, then copy into Experts/)
Startup config       /root/ocosrc/startup_test.ini
EA inputs (.set)     /root/ocosrc/oco_test.set          ← read at startup
Persisted runtime    .../Terminal/Common/Files/oco_config.ini   ← written by dashboard, ALSO read at startup now
Live trade CSV       .../Terminal/Common/Files/oco_trades.csv
EA log               .../MetaTrader 5/MQL5/logs/YYYYMMDD.log
Terminal log         .../MetaTrader 5/logs/YYYYMMDD.log
Tick store           .../MetaTrader 5/Bases/VantageMarkets-Demo/ticks/XAUUSD/*.tkc
Services             /opt/oco-control/  env /etc/oco-control.env  unit oco-control.service
                     /opt/backtest-runner/ env /etc/backtest-runner.env unit backtest-runner.service
SQLite               /var/lib/oco-control/oco.db
```

### Paths — local Windows

```
Repo                 E:\PROJECTS\MT5
MT5 data folder      C:\Users\Rohit Huge\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075
Experts              ...\MQL5\Experts
MetaEditor           C:\Program Files\MetaTrader 5\MetaEditor64.exe
Terminal             C:\Program Files\MetaTrader 5\terminal64.exe
Tester agent log     ...\MetaQuotes\Tester\D0E8...\Agent-127.0.0.1-3000\logs\
Tester trade CSV     ...\MetaQuotes\Tester\D0E8...\Agent-127.0.0.1-3000\MQL5\Files\oco_trades.csv
Python               E:\Python\python.exe   (MetaTrader5 pkg 5.0.6231)
```

> Under the Strategy Tester, `FILE_COMMON` resolves to the **agent sandbox**, not
> `Terminal\Common\Files`. Always read the tester CSV from the agent path above.

---

## 3. Current live state (as of handoff)

```
account        26396767  VantageMarkets-Demo   balance ~593 USD  (was 905 on 1 Dec)
state          DISARMED / cycling           last_error ""
```

Current config (`GET /api/oco/config`):

```
lots 0.05            pip_points 10          reference_method 5 (LIVE_MID)
distance 10 ($1.00)  initial_sl 10 ($1.00)  trail_activation 2 ($0.20)
trail_distance 2 ($0.20)  trail_step 2  ($0.20)
cooldown 0           arm_on_close true      max_cycles_per_bar 10
pending_expiry 1     max_holding 240        session_filter 0 (all hours)
max_spread 40        magic 234999
```

**Units:** `1 pip = pip_points × _Point = 10 × 0.01 = $0.10`. So `10` = $1.00.

---

## 4. The central finding — why it loses

Analysed the bot's own trade history (2026-12-03, 354 trades):

```
net            +90.50
wins 236       avg +2.44
losses 118     avg -5.00     ← EVERY loss is exactly the full initial stop
win rate       66.7%
```

Across a 200-trade slice:

```
total net      +24.85
wins 135 (67.5%)   sum +329.85   avg +2.44
losses  61         sum -305.00   avg -5.00
full -5.00 stops: 61  (100% of all losses)
```

**There are no partial losses.** Every loser pays the entire stop.

Timing of the losers:

```
full-stop losses    median 8 s held, 54 of 61 closed inside the first minute
wins                median 7 s held
```

So the stop is not being hit by a trend — it is hit by the immediate spike after entry.
**The direction is being chosen by noise.** A 5-second wiggle fills one leg, price snaps back
through the $1.00 distance, and the $1.00 stop goes.

Conclusion: **fix the entry direction and the exit, not the stop size.**
Raising `initial_sl` would just make 61 losses × $8 instead of × $5.

---

## 5. What is already built and verified

### Execution engine (correct)

| Feature | Where | Verified |
|---|---|---|
| Tick-driven cycle engine `ServiceCycle()` | `OcoStrategy.mqh` | ✅ live: entries at non-bar timestamps |
| `OCO_REF_LIVE_MID` (5) — live bid/ask mid at arm time | `OcoTypes.mqh` | ✅ beat Last-close in tester (−86.44 vs −108.83) |
| `arm_on_close` — arm the next pair immediately | config | ✅ live, median close→entry 12 s |
| `max_cycles_per_bar` (default 10) | config | ✅ loop guard |
| 2 s retry backoff after a skipped arm | `m_next_arm_attempt` | ✅ |
| Transient retcodes do not latch a fault | `IsRetryableRetcode()` | ✅ 10004/06/12/15/16/17/18/20/21/31/33 |
| `RecoverVanishedPosition()` | `OcoStrategy.mqh` | ✅ manual close no longer deadlocks |
| `ResetFault()` + `POST /strategy/reset` | `BridgeServer.mqh` | ✅ refuses while exposure exists |
| `GET /strategy/sessions` | `BridgeServer.mqh` | ✅ drives dashboard session clock |
| GTC pendings (not 60 s SPECIFIED) | `PlacePending` | ✅ |
| Persisted config loaded at startup | `OnInit` | ✅ `oco_config.ini` wins over inputs |

### Deploy paths (two of them — easy to get wrong)

| Path | How it deploys |
|---|---|
| `dashboard/`, `services/backtest-runner`, `shared/`, `docker-compose.yml` | `git push` → Coolify auto-deploys to `srv` |
| `services/oco-control` | **manual** — `scp` to `/opt/oco-control/` then `systemctl restart oco-control` |
| `experts/*.mq5`, `experts/oco/*.mqh` | **manual** — see §6 |

### Scripts

| Script | Purpose |
|---|---|
| `scripts/oco/sweep_local.ps1` | headless parameter sweep against the installed terminal |
| `scripts/oco/tick_export.py` | download tick history via `copy_ticks_range` |
| `scripts/oco/replay_trades.py` | tick-level replay of the strategy (**UNVERIFIED — see §7**) |
| `scripts/oco/compare_replay.py` | replay vs live trade comparison |

---

## 6. Key commands

### Compile both EAs locally

```powershell
$repo='E:\PROJECTS\MT5\experts'
$exp='C:\Users\Rohit Huge\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075\MQL5\Experts'
$me='C:\Program Files\MetaTrader 5\MetaEditor64.exe'
Copy-Item "$repo\OCO_Strategy.mq5","$repo\OCO_Tester.mq5" $exp -Force
Copy-Item "$repo\oco\*.mqh" "$exp\oco" -Force
foreach ($n in 'OCO_Tester','OCO_Strategy') {
  Start-Process $me -ArgumentList @("/compile:`"$exp\$n.mq5`"","/log") -Wait -NoNewWindow
  Get-Content "$exp\$n.log" -Encoding Unicode | Select-String 'Result:' | Select-Object -Last 1
}
```

Expect `0 errors, 0 warnings`. MetaEditor exit code 1 is normal.

### Deploy the EA to the VPS

```bash
# 1. copy sources to staging
scp experts/OCO_Strategy.mq5 experts/OCO_Tester.mq5 mt5:/root/ocosrc/
scp experts/oco/*.mqh mt5:/root/ocosrc/oco/

# 2. compile on the VPS (path has spaces -> use the Z: drive form)
ssh mt5 "export DISPLAY=:99 WINEPREFIX=/root/.mt5; \
  cd '/root/.mt5/drive_c/Program Files/MetaTrader 5'; \
  wine MetaEditor64.exe '/compile:Z:\root\ocosrc\OCO_Strategy.mq5' /log; \
  wine MetaEditor64.exe '/compile:Z:\root\ocosrc\OCO_Tester.mq5' /log; \
  sleep 2; \
  iconv -f UTF-16LE -t UTF-8 /root/ocosrc/OCO_Strategy.log | tr -d '\r' | grep -E 'Result:|error'"

# 3. install into Experts/ (literal quoted paths — $VAR does not survive ssh quoting)
ssh mt5 "cp /root/ocosrc/OCO_Strategy.ex5 /root/ocosrc/OCO_Tester.ex5 \
         /root/ocosrc/OCO_Strategy.mq5 /root/ocosrc/OCO_Tester.mq5 \
         '/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts/' && \
         cp /root/ocosrc/oco/*.mqh \
         '/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts/oco/'"

# 4. restart the terminal — MUST use nohup, setsid does not survive a non-interactive ssh
ssh mt5 "pkill -f 'terminal64\.exe'; sleep 3; WINEPREFIX=/root/.mt5 wineserver -k; sleep 2"
ssh mt5 "export DISPLAY=:99 WINEPREFIX=/root/.mt5; \
  cd '/root/.mt5/drive_c/Program Files/MetaTrader 5'; \
  nohup wine terminal64.exe '/config:Z:\root\ocosrc\startup_test.ini' >/tmp/mt5.log 2>&1 < /dev/null & disown"
sleep 50
ssh mt5 "ss -ltn | grep -E ':(8002|8003)\b'"
```

### Control the strategy (through the dashboard proxy)

```bash
curl -sS https://mt5.qdeploy.online/api/oco/health
curl -sS https://mt5.qdeploy.online/api/oco/state
curl -sS https://mt5.qdeploy.online/api/oco/config
curl -sS https://mt5.qdeploy.online/api/oco/sessions

# change config (force=true required while a cycle is active)
curl -X POST https://mt5.qdeploy.online/api/oco/config \
  -H 'Content-Type: application/json' \
  -d '{"reference_method":5,"arm_on_close":true,"force":true}'

curl -X POST https://mt5.qdeploy.online/api/oco/control/enable
curl -X POST https://mt5.qdeploy.online/api/oco/control/disable
curl -X POST https://mt5.qdeploy.online/api/oco/control/reset    # clears a latched fault
```

### Nearby, unauthenticated (tailscale only)

```bash
curl -sS http://100.97.125.90:8003/config
curl -sS http://100.97.125.90:8003/strategy/state
curl -sS http://100.97.125.90:8003/strategy/sessions
curl -sS http://100.97.125.90:8002/account
curl -sS http://100.97.125.90:8002/positions
```

### Run a backtest sweep

```powershell
powershell -ExecutionPolicy Bypass -File scripts\oco\sweep_local.ps1 `
  -Days 2026.11.17 -SlList 20,30 -ActList 10 -TrailList 20,35 `
  -ReferenceMethod 5 -ArmOnClose false -Force `
  -OutFile analysis\oco-sweeps\myrun.csv
```

Closes MT5 first (single-instance). `-Force` is required if MT5 is open.

### Read the EA log (UTF-16LE!)

```bash
ssh mt5 "iconv -f UTF-16LE -t UTF-8 \
  '/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/logs/20261203.log' \
  | tr -d '\r' | grep -E 'OCO:|setup candle|skipped|ERROR' | tail -30"
```

### Export tick history (local terminal)

```powershell
E:\Python\python.exe scripts\oco\tick_export.py
```
Writes `analysis/ticks/XAUUSD_YYYY-MM-DD.csv`. `copy_ticks_range` pulls from the
broker's tick server, so **past days are available without any EA-side logging**.

---

## 7. Traps — every one of these cost real time

| Trap | Symptom | Fix |
|---|---|---|
| `FromDate == ToDate` in tester | "tester didn't start" | always ≥ 2-day range |
| `#import "ws2_32.dll"` at global init | "DLL loading is not allowed" | use `OCO_Tester` in the tester, or tick Allow DLL imports |
| CSV appends across runs | inflated trade counts | delete the agent CSV before each run |
| Tester wedges after a failure | repeated "didn't start" | `wineserver -k`, kill `metatester64` |
| Terminal is single-instance | `/config:` attaches to the open window | close MT5 first |
| `Optimization=1/2` headless | unsupported in this build | run sequentially |
| `setsid -f` over ssh | terminal never starts | use `nohup … & disown` |
| `ssh "VAR=x; cmd $VAR"` | `$VAR` arrives empty | use literal quoted paths |
| PowerShell 5.1 + em-dashes | parser errors in `.ps1` | keep scripts pure ASCII |
| `-File` comma lists | `-TrailList 5,10` arrives as one string | script splits on `,` |
| **`.ex5` hashes differ across machines** | false "code mismatch" | compare `.mq5`/`.mqh` sources, never binaries |
| **`oco_trades.csv` timestamps are BROKER time (UTC+2 here)** | analysis shifted 2 h | subtract 2 h to get UTC |
| **EA log timestamps are also broker time** | same | same |
| Test log has no `curl` | `docker exec` checks fail | curl from the host, not inside the container |
| Coolify deploy shows `in_progress` for minutes | looks stuck | poll `application_deployment_queues` |

### Verified hash-parity workflow

```bash
ssh mt5 "cd '/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts' && \
  sha256sum OCO_Strategy.mq5 oco/OcoStrategy.mqh oco/OcoConfig.mqh oco/OcoTypes.mqh"
# compare to
powershell -c "Get-FileHash experts\oco\OcoStrategy.mqh -Algorithm SHA256"
```

---

## 8. What has been tried and what it showed

All numbers are the MQL5 Strategy Tester, `Model=4` real ticks, unless stated.

### Geometry sweeps (2026-11-17, 45 combos)

| set | trades | net | PF |
|---|---:|---:|---:|
| sl40 act20 tr60 | 61 | +30.12 | 1.26 |
| sl70 act20 tr55 | 50 | +25.01 | 1.24 |
| sl40 act20 tr65 | 62 | −24.87 | 0.84 |
| default sl80 tr30 | 61 | −30.12 | 0.62 |

45 combos: **3 profitable, 42 losing.** Only `tr60` neighbourhood was positive.

### Out-of-sample (4 days: 16/17/18/19 Nov)

| set | days+ | net | PF |
|---|---:|---:|---:|
| **sl70-act20-tr55** | **3/4** | **+16.75** | 1.06 |
| sl40-act20-tr55 | 3/4 | −68.27 | 0.96 |
| sl40-act20-tr60 | 3/4 | −81.36 | 0.99 |
| sl70-act20-tr65 | 2/4 | −117.69 | 0.94 |

2026-11-18 lost on **every** configuration (−54 to −156). The day-17 "winner" did not hold.

### Fast geometry (4 days, sl15–30 / tr25–35)

Best was `sl30-act10-tr35` at **−159.62, positive on 0/4 days**, 715 trades.
Payoff was healthy (avg win 4.14 / avg loss 2.34) but win rate was **31%** vs a
**36%** break-even. Conclusion: **the entry signal does not clear the threshold at that
trade frequency**, not a parameter problem.

### Arming modes (2026-11-17, sl10/act5/tr20, live-mid ref)

| mode | trades | net | PF |
|---|---:|---:|---:|
| bar-armed, last-close ref | 494 | −108.83 | 0.64 |
| bar-armed, live-mid ref | 486 | −86.44 | 0.70 |
| arm-on-close, live-mid ref | 715 | −138.86 | 0.68 |

Live-mid reference helped. Arm-on-close added 47% more trades and −$52 more loss.
It was shipped **default-off** for that reason.

### Live demo (2026-12-03, first real run)

```
354 trades, net +90.50 on the day, but balance fell 905 -> 593 over the session
118 losses, every one exactly -$5.00, median 8 s held
```

The live result confirms the tester: high win rate, losses are always the full stop.

---

## 9. Data assets available

### Ticks (`analysis/ticks/`)

```
XAUUSD_2026-12-03.csv   146,105 ticks   01:00–07:52 UTC
XAUUSD_2026-12-02.csv   468,214 ticks   01:00–23:57 UTC
XAUUSD_2026-12-01.csv   488,525 ticks   01:00–23:57 UTC
XAUUSD_2026-11-17.csv   463,685 ticks   01:00–23:57 UTC
XAUUSD_2026-11-16.csv   480,207 ticks   01:00–23:57 UTC
total                 2,046,736 ticks
```

Columns: `ts` (UTC ISO), `bid`, `ask`, `last`, `volume`, `flags`. Median spread 22 points ($0.22).

### Live trades

- `analysis/ticks/live_trades_1203.csv` — 354 trades from 03 Dec, broker time
- SQLite on VPS: `/var/lib/oco-control/oco.db`, table `trades`
- Live CSV on VPS: `.../Common/Files/oco_trades.csv`

### Sweep results (`analysis/oco-sweeps/`)

`oco_sweep.csv` (45 combos), `oco_trail.csv`, `oco_sweet.csv`, `oco_winprobe.csv`,
`oco_oos.csv`, `oco_shape4d.csv`, `A_off/B_mid_off/C_mid_on.csv`, `replay_1203_base.csv`.

---

## 10. The replay problem (IMPORTANT — do not trust it yet)

`scripts/oco/replay_trades.py` is a faithful-in-intent tick model of the strategy.
Run on 03 Dec ticks with the live config it produced **707 trades / +356.70**, while the
bot produced **354 / +90.50**.

Entry-match verification: **35 of 354 (9.9%)** — coincidence, not fidelity.

Known modelling gaps:

1. **No order round-trip latency.** The EA takes ~200 ms per `OrderSend`; on a 2-second
   cycle that is a large share of the timing. The replay arms on the very next tick.
2. **No 2-second retry backoff** (`m_next_arm_attempt`) after a skipped/failed arm.
3. Order expiry / sibling-cancel timing differs.
4. Replay also armed during 01:00–02:02 when the bot was not yet running.

**Do not draw conclusions from `replay_trades.py` output until the match rate is ≥80%.**

---

## 11. Next task — per-trade tick analysis (option 2)

Chosen because it needs **no** simulation of the arming loop, so it cannot inherit the
replay's timing errors. It measures the two proposed features against the 354 **real** trades.

### What to build

`scripts/oco/analyse_trades.py`:

```
for each trade in live_trades_1203.csv (convert broker time -> UTC, subtract 2 h):
    ticks = XAUUSD_2026-12-03.csv sliced to [opened_at - 60 s, closed_at + 5 s]

    measure:
      momentum_before      net move over the 30 s before entry (pips, signed)
      momentum_range       max-min over that window (chop detector)
      would_filter_block   |momentum| < min_pips OR range > max_chop_pips
      mae                  max adverse excursion before exit (pips)
      mfe                  max favourable excursion before exit (pips)
      time_to_mae          seconds from entry to worst price
      time_to_mfe          seconds from entry to best price
      stall_would_save     at 20/30/45/60 s, was the trade negative and not yet at stop?
      stall_would_kill     at the same horizons, would a winning trade have been cut?
```

### The report it must produce

```
61 full-stop losses
  blocked by momentum filter (30s / 5 pips / chop 20):  NN   saving $NN
  convertible by stall exit @20 s:                      NN   saving $NN
  convertible by stall exit @30 s:                      NN   saving $NN
236 winners
  wrongly blocked by momentum filter:                   NN   costing $NN
  wrongly cut by stall exit @20 s:                      NN   costing $NN
```

That directly answers: *"can we keep those $5 losses smaller without hurting the winners?"*

### Acceptance before writing any v2 code

A candidate setting must show, on the real trades:

- reduces the count of −$5.00 full stops by a clear margin,
- reduces total loss dollars,
- blocks/cuts fewer than ~15% of winners,
- does not reduce net.

Only then implement in MQL5.

---

## 12. Proposed v2 features (design only, not built)

Both gated behind config fields, **default off**, so v1 behaviour is untouched.

### `TickBias()` — momentum entry filter

```
net   = mid_now − mid(lookback)
range = max(mid) − min(mid) over window

|net|  < momentum_min_pips        → 0  (no direction → skip)
range  > momentum_max_chop_pips  → 0  (chop → skip)
otherwise                        → sign(net)
```

`Arm()` then places **only** the agreeing leg. The single-leg path already exists
(the trend-filter code does this).

Config: `momentum_filter`, `momentum_window_s`, `momentum_min_pips`, `momentum_max_chop_pips`.

### `StallExit()` — cut a stuck loser

```
if elapsed > stall_exit_s
   and profit_pips < 0                             ← only losers
   and profit_pips > -initial_sl * stall_pct/100   ← not yet at the stop
then close at market, reason "STALL"
```

The `profit_pips < 0` guard is what protects winners — a winner never qualifies.

Config: `stall_exit_s`, `stall_exit_pct`.

### Suggested copy-not-edit structure

```
experts/OCO_Strategy.mq5          ← unchanged (live)
experts/oco/*.mqh                 ← unchanged
experts/OCO_Strategy_v2.mq5       ← new entry
experts/oco2/OcoStrategy2.mqh     ← copy + features
experts/oco2/OcoConfig2.mqh       ← copy + new fields
```
v1 keeps running the demo while v2 is developed and tested.

---

## 13. Remaining infrastructure debt

| Item | Risk | Fix |
|---|---|---|
| **No systemd units for Xvfb / MT5** | a reboot kills everything silently | `xvfb.service` + `mt5.service` (drafts in `SERVERREQ.md`) |
| **No alerting** | EA can die and nobody knows | cron every 5 min hitting the four health endpoints |
| `backtest-runner` has `stop_live:1`, `restart_live:0` | a dashboard backtest kills 8002+8003 and leaves them down | separate host or second Wine prefix |
| Tokens in shell history | `OCO_API_TOKEN`, `BACKTEST_API_TOKEN` | rotate, update `/etc/*.env` + Coolify env |
| SQLite has no backup | trade history lost on disk failure | nightly `.backup`, 30-day retention |
| `lots = 0.05` live | 5× the tested size | set 0.01 until a config survives 20 days |

---

## 14. Standing decisions (do not relitigate)

- Strategy logic lives **only** in MQL5. Python is control-plane.
- Ports are fixed: **8002 MT5Bridge, 8003 OCO EA, 8090 oco-control, 8091 runner.**
- `distance_pips` must exceed the spread ($0.28). Below ~4 ($0.40) it is rejected every bar.
- `trail_distance < initial_sl` is necessary but **not sufficient** — a trail near the
  spread guarantees small wins against full losses.
- Tester `Model=4` real ticks only. `Model=0` fabricates intrabar movement and is invalid
  for trailing-stop work.
- Two entry files (`OCO_Strategy` / `OCO_Tester`) must stay logically identical — same
  inputs, same `OnInit` body. Only the BridgeServer include and server start/poll/stop differ.
- Do not report a single-day optimum as a result. Minimum 4 days, ideally 20.

---

## 15. Quick start for a new agent

```bash
# 1. is anything running?
ssh mt5 "pgrep -af 'terminal64\.exe' | grep -v 'bash -c'; ss -ltn | grep -E ':(8002|8003)\b'"

# 2. what is the EA doing?
ssh mt5 "curl -sS http://127.0.0.1:8003/strategy/state; echo; curl -sS http://127.0.0.1:8003/config"

# 3. what is the account doing?
ssh mt5 "curl -sS http://127.0.0.1:8002/account; curl -sS http://127.0.0.1:8002/positions"

# 4. what happened recently?
ssh mt5 "iconv -f UTF-16LE -t UTF-8 \
  '/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/logs/$(date +%Y%m%d).log' \
  | tr -d '\r' | grep -E 'OCO:|setup candle|skipped|ERROR' | tail -20"

# 5. does the dashboard agree?
curl -sS https://mt5.qdeploy.online/api/oco/health
curl -sS https://mt5.qdeploy.online/api/oco/state
```

Then read §4 (why it loses) and §11 (next task) before changing anything.
