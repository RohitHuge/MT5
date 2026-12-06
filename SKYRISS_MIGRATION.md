# Migrating the MT5 VPS from XM to Skyriss Securities

Status: **code deployed, account NOT yet switched.**
Written 2026-12-04, after verifying the Skyriss account from the local terminal.

---

## 0. TL;DR — the 9 things that must change

| # | What | From | To | Who |
|---|---|---|---|---|
| 1 | MT5 login | `391936089` @ `XMGlobal-MT5 14` | `37177` @ `SkyrissSecurities-Trade` | **you, via VNC** |
| 2 | `startup_test.ini` Expert | `xm\OCO_Strategy` | `skyriss\OCO_Strategy` | me |
| 3 | `startup_test.ini` Symbol | `GOLD.i#` | `XAUUSD.c` | me |
| 4 | MT5Bridge chart alias | `SymbolAliasTo=GOLD.i#` | `SymbolAliasTo=XAUUSD.c` | me |
| 5 | `oco_config.ini` trail_distance | `2` | `3` | me |
| 6 | `oco_config.ini` max_spread | `50` | `40` | me |
| 7 | Archive XM data | — | snapshot + fresh DB | me |
| 8 | Backtest/test symbol defaults | `XAUUSD` / `GOLD.i#` | `XAUUSD.c` | me |
| 9 | srv containers | — | **no change** (alias handles it) | nobody |

Code is already on the VPS at `MQL5/Experts/skyriss/` — compiled 0 errors, 0 warnings.

---

## 1. Why this is not a simple repeat of the XM switch

| | Vantage | XM | **Skyriss** |
|---|---:|---:|---:|
| symbol | `XAUUSD` | `GOLD.i#` | **`XAUUSD.c`** |
| contract size | 100 oz | 100 oz | **1 oz** |
| account currency | USD | USD | **CNT (cents)** |
| point | 0.01 | 0.01 | 0.01 ✅ |
| digits | 2 | 2 | 2 ✅ |
| `stops_level` | 0 | 0 | **5** ❗ |
| `filling_mode` | — | 2 (IOC) | **1 (FOK only)** ❗ |
| volume step | 0.01 | 0.001 | 0.01 |
| max lot | 100 | 50 | 20 |
| spread median | ~$0.15 | $0.26 | **$0.20** |
| spread max | — | $0.41 | **$0.23** |
| account type | demo | demo | **REAL MONEY** ❗ |
| balance | — | ~$0 | **221.60 CNT** |

**The price geometry carries over unchanged.** `point = 0.01` means `pip_points=10` still gives
`1 pip = $0.10 of price`, so `distance 10` = `$1.00` and `initial_sl 10` = `$1.00`.
Every price-level setting survives the move.

**The money values do not.** A 1-ounce contract means:

```
$1.00 gold move x 1.0 lot = 100 CNT
at 0.02 lots:  1 pip = 0.02 CNT      full 10-pip stop = 0.20 CNT
balance 221.60 CNT  ->  each stop is 0.09% of the account
```

That is 50x safer than the XM run, where 0.05 lots risked $5.00 of a $102 balance (4.9%).

---

## 2. Two new broker constraints — and how the code handles them

### 2.1 `stops_level = 5`

Both previous brokers had `stops_level = 0`, meaning you could put a stop 1 point from price.
Skyriss enforces a **minimum 5 points** between current price and any SL/TP.

The EA already handles this in three places:

```mql5
// OcoStrategy.mqh:1411  - reads the broker's own number
double MinStopDistance()
{
   long pts = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   return (double)pts * _Point;
}

// lines 812-813 - clamps the pending legs
buy_sl  = MathMin(buy_sl,  buy_stop  - minstop);
sell_sl = MathMax(sell_sl, sell_stop + minstop);

// ReanchorInitialStop - same clamp after the fill
```

`distance_pips = 10` (100 points) is 20x the required minimum, so no practical impact.
Only `initial_sl` **below 5 pips** would be unusable on this broker.

### 2.2 `filling_mode = 1` (FOK only)

XM was IOC. Skyriss is **FOK only** — an `ORDER_FILLING_RETURN` request is rejected with
`10030 INVALID_FILL`.

The old code tried RETURN first, then FOK, then IOC:

```mql5
ENUM_ORDER_TYPE_FILLING fills[3] = {ORDER_FILLING_RETURN, ORDER_FILLING_FOK, ORDER_FILLING_IOC};
```

That means **every first order attempt would fail** on Skyriss and burn a round-trip
(~250 ms) before succeeding on the second try. During a breakout that 250 ms matters.

**Fixed in the skyriss build** — the list is now built from what the symbol advertises:

```mql5
long fmode = SymbolInfoInteger(_Symbol, SYMBOL_FILLING_MODE);
ENUM_ORDER_TYPE_FILLING fills[3];
int nfills = 0;
if((int)(fmode & SYMBOL_FILLING_FOK) != 0) fills[nfills++] = ORDER_FILLING_FOK;
if((int)(fmode & SYMBOL_FILLING_IOC) != 0) fills[nfills++] = ORDER_FILLING_IOC;
if(nfills == 0)                            fills[nfills++] = ORDER_FILLING_RETURN;
```

Applied to both `PlacePending()` and `CloseVolume()`. On XM this now picks IOC first; on
Skyriss it picks FOK first and never wastes the failed attempt.

> Note: MQL5 has **no** `SYMBOL_FILLING_RETURN` constant. That cost one compile iteration —
> `error 256: undeclared identifier`. RETURN is only a fallback when the broker advertises
> neither FOK nor IOC.

---

## 3. Verified from the live local terminal (real orders)

Two real 0.01-lot trades placed and closed on `XAUUSD.c`:

```
OPEN   retcode 10009 DONE  'Request executed'
       requested 3684.31  ->  filled 3684.37    entry slip +6 pts
       SL 3682.93  TP 3686.31  ->  BOTH held by broker   ✅
       latency 242 ms
CLOSE  retcode 10009 DONE
       requested 3684.00  ->  filled 3683.98    exit slip -2 pts
       latency 255 ms
```

Second run: entry slip **+8 pts**, exit slip **−5 pts**. Costs: −0.64 CNT, −0.39 CNT.

**This is the key difference from XM.** On XM, 91% of losing stops filled **8 points past**
their level. Here exits came back **2 and 5 points in favour**. That slippage difference is
what killed the XM run and what makes Skyriss look like Vantage instead.

---

## 4. Exact file changes

### 4.1 `/root/ocosrc/startup_test.ini`

```ini
[StartUp]
Expert=skyriss\OCO_Strategy      ; was xm\OCO_Strategy
ExpertParameters=oco_test.set
Symbol=XAUUSD.c                   ; was GOLD.i#
Period=M1
```

### 4.2 `Common/Files/oco_config.ini` — **this file overrides `oco_test.set`**

Current (XM):

```ini
lots=0.02
pip_points=10            ; unchanged - point is still 0.01
distance_pips=10.00      ; unchanged
initial_sl_pips=10.00    ; unchanged
trail_activation_pips=2.00
trail_distance_pips=2.00   -> 3.00
max_spread_points=50       -> 40
```

**Why `trail_distance 2 -> 3`:** trail $0.20 against spread $0.20 = **1.00x**. That is exactly
at the noise floor. On XM it was 0.77x and got destroyed. 3 pips = $0.30 = **1.5x spread**,
which clears the noise without needing the huge moves a wide trail would demand.

**Why `max_spread 50 -> 40`:** Skyriss spreads are 17–23 points, max observed $0.23 (23 pts).
A 40-point cap is generous but rejects the rare blow-out. 50 works too; 40 is tighter.

**Why `lots` stays 0.02:** on a 1-oz contract that is 0.09% risk per trade. Even 0.05 would
only be 0.23%. No reason to shrink further.

### 4.3 MT5Bridge chart (`MQL5/Profiles/Charts/Default/chart06.chr`)

```ini
<expert>
name=MT5Bridge
path=Experts\MT5Bridge.ex5
expertmode=5
<inputs>
Port=8002
PollMs=1000
Magic=234001
Deviation=50
SymbolAliasFrom=XAUUSD
SymbolAliasTo=XAUUSD.c        ; was GOLD.i#
</inputs>
</expert>
```

Skyriss's symbol **is** `XAUUSD.c`, so the alias becomes nearly a no-op — but the srv
containers still send `XAUUSD`, so the mapping is still required.

### 4.4 Test / backtest scripts

| File | Default | Change |
|---|---|---|
| `scripts/oco/gen_tester_ini.py` | `--symbol XAUUSD` | `XAUUSD.c` |
| `scripts/oco/sweep.py` | `--symbol XAUUSD` | `XAUUSD.c` |
| `scripts/oco/tester.ini.template` | `Symbol=XAUUSD` | `XAUUSD.c` |
| `scripts/oco/sweep_local.ps1` | `Symbol=XAUUSD` | `XAUUSD.c` |
| `scripts/oco/tick_export.py` | `SYMBOL = "XAUUSD"` | `XAUUSD.c` |

The Strategy Tester reads the symbol from its ini and needs the broker's exact name.

---

## 5. Steps — in order

```
 1.  Confirm flat: positions []  orders []
 2.  Archive the XM run (oco.db, oco_trades.csv, configs, logs)
 3.  Move oco.db aside, restart oco-control -> fresh schema
 4.  Stop the terminal
 5.  YOU: log in via VNC -> 37177 / SkyrissSecurities-Trade
 6.  Verify the new login in common.ini
 7.  Apply startup_test.ini  (Expert + Symbol)
 8.  Apply oco_config.ini    (trail 3, max_spread 40)
 9.  Rewrite the chart06 <expert> block (SymbolAliasTo=XAUUSD.c)
10.  Restart with startup_test.ini
11.  Verify: /health, /symbol/XAUUSD.c, /account, /strategy/state
12.  Confirm InpEnabled=0 / DISARMED
13.  Arm at 0.02 lots, watch 5 cycles
```

### Rollback

```bash
cp /root/ocosrc/startup_test.ini.bak-<ts> /root/ocosrc/startup_test.ini
cp ".../oco_config.ini.bak-<ts>"   ".../oco_config.ini"
cp ".../chart06.chr.bak"           ".../chart06.chr"
```
A snapshot of each is made before it is touched.

---

## 6. Things to check that are easy to miss

**① The XM account is showing balance 0.00.**

```
{"login":391936089,"balance":0.00,"equity":0.00,"currency":"USD"}
```

Either the demo was reset/expired or the connection dropped. Not a blocker for the switch,
but it means the XM numbers in the dashboard are now meaningless — they should be archived
and the fresh DB started.

**② This is a REAL-MONEY account.**

`trade_mode = 2`. The XM and Vantage accounts were demos. `InpEnabled=0` plus
`state=DISARMED` must be confirmed **before** the terminal restarts, or the EA could begin
arming immediately at step 10.

**③ Only one MT5Bridge can run per terminal.**

Both `chart06.chr` (XM alias) and the skyriss build point at `Experts\MT5Bridge.ex5`. There is
one terminal, one port 8002. Rewriting the chart input covers both — do not add a second
instance.

**④ `oco-control` and `backtest-runner` need no change.**

`oco-control` polls `127.0.0.1:8003` regardless of account. `backtest-runner` reads
`MT5_START_INI=/root/ocosrc/startup_test.ini`, so it inherits the new symbol automatically.

**⑤ srv containers need no change.**

`candle-feed` and `executor` send `SYMBOL=XAUUSD`. The MT5Bridge alias maps that to
`XAUUSD.c`. Changing six containers and the Redis channel names
(`candles:XAUUSD:M5`) would be a much larger, riskier edit for zero benefit.

**⑥ Latency is ~3x XM (242–302 ms vs 77 ms).**

That is round-trip to a Mauritius-hosted server over Wine on a 1 vCPU VPS. It does not affect
price quality, but it does mean the pending order sits live for ~250 ms longer than on XM.
With `distance_pips = 10` ($1.00) that is not a problem.

**⑦ `oco_trades.csv` must be moved, not deleted.**

Tickets restart per account and the CSV has no account column. Leaving the XM file in place
would mix two accounts in one table and produce colliding ticket numbers.

---

## 7. What is already done

| Item | State |
|---|---|
| `experts/skyriss/` in the repo | ✅ created, mirrors `experts/xm/` |
| FOK-only fill-mode fix | ✅ in `OcoStrategy.mqh` (both call sites) |
| Local compile | ✅ 0 errors, 0 warnings × 3 |
| VPS staging `/root/skyrissrc/` | ✅ uploaded |
| VPS compile | ✅ 0 errors, 0 warnings × 3 |
| Installed to `MQL5/Experts/skyriss/` | ✅ 3 ex5 + 3 mq5 + 4 mqh |
| Live XM EA disturbed | ❌ no — still running `xm\OCO_Strategy` on `GOLD.i#` |
| Account switched | ❌ **not yet — needs your VNC login** |

Anything in §4.1–4.4 is a one-command change once the account is logged in.

---

## 8. The one decision left

`trail_distance_pips`:

| value | $ | multiple of spread | note |
|---|---:|---:|---|
| 2 | $0.20 | 1.0x | current. at the noise floor |
| **3** | **$0.30** | **1.5x** | **recommended** — clears noise, still tight |
| 5 | $0.50 | 2.5x | safer, needs bigger moves |
| 8 | $0.80 | 4.0x | only 25% of trades would reach it |

From the earlier simulation on 2,838 Vantage trades, trail 2 was the most profitable and
wider was monotonically worse — but that result is contaminated by XM's exit slippage and
small samples. On Skyriss, where exits fill at the stop, 3 is the reasonable compromise.
