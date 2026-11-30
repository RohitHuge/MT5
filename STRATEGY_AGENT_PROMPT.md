# TASK — Run the OCO MQL5 parameter sweep locally (headless)

You are the strategy/testing agent for the OCO dual-stop breakout EA on XAUUSD M1.
Another agent has already fixed the blocking bugs and built the test harness below.
Your job: run parameter sweeps with this harness, and report which parameter sets
are robust. Do **not** redesign the strategy. Do **not** deploy to the VPS.

---

## 1. State of the code (what was changed and why)

Two entry points, kept **logically identical**:

- `experts/OCO_Strategy.mq5` — live. Includes `oco/BridgeServer.mqh` (HTTP server on :8002) and starts/stops it.
- `experts/OCO_Tester.mq5` — tester. No BridgeServer include, no server start/poll/stop.

Everything else is the same in both: the full input block, `ApplyInputs`, `OnInit`,
`OnDeinit`, `OnTick`, `OnTradeTransaction`, `OnTester`. All strategy logic lives in the
shared headers `experts/oco/*.mqh`. If you change one entry file's logic, change the other
identically — or better, change the shared header.

### Fixes already applied to `experts/oco/OcoStrategy.mqh`

1. **Transient rejections no longer latch a fault.**
   Added `m_last_retryable` + `IsRetryableRetcode()`. On a retryable retcode
   (requote 10004, reject 10006, timeout 10012, trade-disabled 10017,
   **market-closed 10018**, price-changed 10020, price-off 10021, connection 10031,
   too-many-requests 10033) with **both** legs unplaced, the EA resets to `OCO_WAITING`,
   skips the bar and retries. A *partial* placement still calls `Fault()` (needs an operator).

2. **Pending orders use GTC, not a 60-second SPECIFIED expiry.**
   `ORDER_TIME_SPECIFIED` with a 60 s expiry failed with `[Invalid expiration]` (10022).
   Now `req.type_time = ORDER_TIME_GTC; req.expiration = 0;`. The EA still cancels legs at
   `pending_expiry_bars`, so behaviour is unchanged but broker-independent. The pre-check
   now requires `SYMBOL_EXPIRATION_GTC` and soft-skips otherwise (no fault).

3. **Session-boundary guard.** Skips entry when `SYMBOL_TRADE_MODE` is `DISABLED`/`CLOSEONLY`.

Verified baseline (2026-11-17, params below): 84 trades, trailing engaged on **36/36 winners**.

---

## 2. Files and paths

```
Repo:            E:\PROJECTS\MT5
Sources:         E:\PROJECTS\MT5\experts\OCO_Strategy.mq5
                 E:\PROJECTS\MT5\experts\OCO_Tester.mq5
Headers:         E:\PROJECTS\MT5\experts\oco\{OcoTypes,OcoConfig,OcoStrategy,BridgeServer}.mqh

MT5 data folder: %APPDATA%\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075
Experts:         ...\MQL5\Experts
Terminal:        C:\Program Files\MetaTrader 5\terminal64.exe
MetaEditor:      C:\Program Files\MetaTrader 5\MetaEditor64.exe

Tester agent CSV: %APPDATA%\MetaQuotes\Tester\*\Agent-*\MQL5\Files\oco_trades.csv
Tester agent log: %APPDATA%\MetaQuotes\Tester\*\Agent-*\logs\<yyyymmdd>.log
Terminal log:     %APPDATA%\MetaQuotes\Terminal\D0E8...\logs\<yyyymmdd>.log
```

**Important:** in the Strategy Tester, `FILE_COMMON` resolves to the **agent sandbox**, not
`Terminal\Common\Files`. The trade CSV is under `MetaQuotes\Tester\...\Agent-*\MQL5\Files\`.
Always delete it before a run (it appends across runs).

---

## 3. Units — read this before choosing numbers

```mql5
double Pip() const { return (double)pip_points * _Point; }   // XAUUSD _Point = 0.01
```

With `InpPipPoints = 10`:

| Input | Value | Effect on gold |
|---|---|---|
| `InpDistancePips` | 10 | **$1.00** entry distance (keep this — user-fixed) |
| `InpInitialSlPips` | 80 | $8.00 stop |
| `InpTrailDistancePips` | 30 | $3.00 trail gap |
| `InpTrailActivationPips` | 20 | $2.00 profit before trailing starts |

Use `InpPipPoints = 10` for every run. Never set `pip_points = 1` (that makes a 10-pip
distance equal $0.10 — inside the spread, orders rejected).

Enums: `InpReferenceMethod` — LAST_CLOSE=0, MIDPOINT=1, VWAP=2, PREV_MID=3, CURRENT_OPEN=4.
`InpSessionFilter` — ALL=0, LONDON_NY=1, NY_ONLY=2, LONDON_ONLY=3, OFF=4.

---

## 4. Harness — copy this into PowerShell (one file, e.g. `E:\PROJECTS\MT5\oco-test.ps1`)

```powershell
$ROOT     = 'E:\PROJECTS\MT5'
$DATA     = Join-Path $env:APPDATA 'MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075'
$EXPERTS  = Join-Path $DATA 'MQL5\Experts'
$ME       = 'C:\Program Files\MetaTrader 5\MetaEditor64.exe'
$TERM     = 'C:\Program Files\MetaTrader 5\terminal64.exe'
$TESTER   = Join-Path $env:APPDATA 'MetaQuotes\Tester'

# --- 1. sync sources into the terminal and compile both entries -----------------
function Sync-AndCompile {
    Copy-Item "$ROOT\experts\OCO_Strategy.mq5","$ROOT\experts\OCO_Tester.mq5" $EXPERTS -Force
    New-Item -ItemType Directory -Path (Join-Path $EXPERTS 'oco') -Force | Out-Null
    Copy-Item "$ROOT\experts\oco\*.mqh" (Join-Path $EXPERTS 'oco') -Force
    foreach ($n in 'OCO_Tester','OCO_Strategy') {
        Start-Process $ME -ArgumentList @("/compile:`"$EXPERTS\$n.mq5`"","/log") -Wait -NoNewWindow | Out-Null
        $r = Get-Content "$EXPERTS\$n.log" -Encoding Unicode | Select-String 'Result:' | Select-Object -Last 1
        Write-Host "$n -> $r"
    }
}

# --- 2. run one test and return metrics ----------------------------------------
function Invoke-OcoTest {
    param(
        [hashtable]$Params = @{},
        [string]$From = '2026.11.17',
        [string]$To   = '2026.11.18',
        [double]$Deposit = 1000
    )

    $base = [ordered]@{
        InpEnabled='true';              InpPort='8002'
        InpMagic='234100';              InpLots='0.01';              InpPipPoints='10'
        InpReferenceMethod='4';         InpMidpointBars='20'
        InpDistancePips='10.0';         InpInitialSlPips='80.0'
        InpTrailActivationPips='20.0';  InpTrailDistancePips='30.0'; InpTrailStepPips='5.0'
        InpUseAtrTrail='false';         InpTrailAtrMultiplier='1.5'; InpAtrPeriod='14'
        InpTrailTightenAfterBars='0';   InpTrailTightenStepPips='0.0'; InpTrailMinDistancePips='0.0'
        InpHardTpPips='0.0';            InpPartialTpPips='0.0';      InpPartialClosePct='50.0'
        InpMaxHoldingBars='0';          InpPendingExpiryBars='1';    InpCooldownBars='0'
        InpSessionFilter='0';           InpTrendFilter='false'
        InpEmaFast='8';                 InpEmaSlow='21'
        InpMinAtrPips='0.0';            InpMaxSpreadPoints='0'
        MinTradesPerPass='20'
    }
    foreach ($k in $Params.Keys) { $base[$k] = "$($Params[$k])" }

    $tag = ($Params.GetEnumerator() | Sort-Object Name | ForEach-Object { "$($_.Name)-$($_.Value)" }) -join '_'
    if (-not $tag) { $tag = 'base' }
    $ini = Join-Path $DATA ("t_$tag.ini")

    $L = New-Object System.Collections.Generic.List[string]
    $L.Add('[Tester]');          $L.Add('Expert=OCO_Tester'); $L.Add('Symbol=XAUUSD')
    $L.Add('Period=M1');         $L.Add('Model=4')
    $L.Add("FromDate=$From");    $L.Add("ToDate=$To")
    $L.Add("Deposit=$Deposit");  $L.Add('Leverage=100')
    $L.Add('Optimization=0');    $L.Add('Visual=0');          $L.Add('ShutdownTerminal=1')
    $L.Add('');                  $L.Add('[TesterInputs]')
    foreach ($k in $base.Keys) { $L.Add("$k=$($base[$k])") }
    Set-Content -Path $ini -Value $L -Encoding Unicode

    # single-instance: terminal must be closed; wipe old CSV (it appends)
    Get-Process metatester64,terminal64 -ErrorAction SilentlyContinue | Stop-Process -Force
    Get-ChildItem $TESTER -Recurse -Filter 'oco_trades.csv' -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue

    $p = Start-Process $TERM -ArgumentList @("/config:`"$ini`"") -PassThru
    if (-not $p.WaitForExit(600000)) { $p.Kill(); throw "tester timeout: $tag" }

    $csv = Get-ChildItem $TESTER -Recurse -Filter 'oco_trades.csv' -ErrorAction SilentlyContinue |
           Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $csv) { return [pscustomobject]@{ tag=$tag; from=$From; to=$To; trades=0; note='NO CSV' } }

    $t   = Import-Csv $csv.FullName
    $pr  = $t | ForEach-Object { [double]$_.profit }
    $win = @($pr | Where-Object { $_ -gt 0 }); $los = @($pr | Where-Object { $_ -le 0 })
    $sw  = ($win | Measure-Object -Sum).Sum;  $sl = ($los | Measure-Object -Sum).Sum
    $aw  = if($win.Count){ ($win|Measure-Object -Average).Average } else { 0 }
    $al  = if($los.Count){ ($los|Measure-Object -Average).Average } else { 0 }
    $pf  = if($sl -ne 0){ [math]::Round([math]::Abs($sw/$sl),2) } else { 999 }
    $be  = if(($aw + [math]::Abs($al)) -ne 0){ [math]::Round(100*[math]::Abs($al)/($aw+[math]::Abs($al)),1) } else { 0 }

    [pscustomobject]@{
        tag=$tag; from=$From; to=$To; trades=$t.Count
        net=[math]::Round(($pr|Measure-Object -Sum).Sum,2)
        pf=$pf
        win_pct=[math]::Round(100*$win.Count/[math]::Max(1,$t.Count),1)
        breakeven_pct=$be
        avg_win=[math]::Round($aw,2); avg_loss=[math]::Round($al,2)
        best=[math]::Round(($pr|Measure-Object -Maximum).Maximum,2)
        worst=[math]::Round(($pr|Measure-Object -Minimum).Minimum,2)
    }
}
```

### Run one test
```powershell
Sync-AndCompile
Invoke-OcoTest -Params @{ InpInitialSlPips=30; InpTrailActivationPips=25; InpTrailDistancePips=80 } |
    Format-List
```

### If a run returns 0 trades, read the agent log
```powershell
Get-ChildItem (Join-Path $env:APPDATA 'MetaQuotes\Tester') -Recurse -Filter '*.log' |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1 |
    Get-Content -Encoding Unicode | Select-String 'OCO ERROR|deferred|failed|setup candle|final balance' |
    Select-Object -Last 20
```
`entry deferred (retryable): pending 10018: Market closed` at 01:00 is **benign** — it now retries.
`OCO ERROR` means a genuine fault; investigate.

---

## 5. Sweep to run — geometry first

Keep `InpPipPoints=10`, `InpDistancePips=10`, `InpReferenceMethod=4`.

```
InpInitialSlPips        ∈ {30, 35, 40}
InpTrailActivationPips  ∈ {20, 25, 30}
InpTrailDistancePips    ∈ {60, 70, 80, 90, 100}
InpTrailStepPips        ∈ {5, 10}          (second pass only)
```
36 combos for the first pass. Run each over multiple days and keep per-day results.

```powershell
$rows = @()
$days = @(
  @('2026.11.16','2026.11.17'), @('2026.11.17','2026.11.18'),
  @('2026.11.18','2026.11.19'), @('2026.11.19','2026.11.20')
)
foreach ($d in $days) {
  foreach ($sl in 30,35,40) {
    foreach ($act in 20,25,30) {
      foreach ($tr in 60,70,80,90,100) {
        $r = Invoke-OcoTest -Params @{ InpInitialSlPips=$sl; InpTrailActivationPips=$act; InpTrailDistancePips=$tr } -From $d[0] -To $d[1]
        $rows += $r
        "{0} {1}->{2}  pf={3} net={4} n={5} win={6}%" -f $r.tag,$d[0],$d[1],$r.pf,$r.net,$r.trades,$r.win_pct | Write-Host
      }
    }
  }
}
$rows | Export-Csv "$ROOT\oco_sweep.csv" -NoTypeInformation
$rows | Group-Object tag | ForEach-Object {
    [pscustomobject]@{
      tag=$_.Name
      days=$_.Count
      positive=($_.Group | Where-Object { $_.net -gt 0 }).Count
      avg_pf=[math]::Round((($_.Group | Measure-Object pf -Average).Average),2)
      total_net=[math]::Round((($_.Group | Measure-Object net -Sum).Sum),2)
      avg_trades=[int](($_.Group | Measure-Object trades -Average).Average)
    }
} | Sort-Object avg_pf -Descending | Format-Table -AutoSize
```

Second pass once a region looks good: vary `InpCooldownBars` {0,5} and
`InpSessionFilter` {0,1,2}.

---

## 6. Rules and gotchas

1. **One test at a time.** The terminal is single-instance; the harness kills it each run.
   Ask the user before killing MT5 if they may have it open.
2. **`FromDate` and `ToDate` must differ by ≥ 1 day.** A single-day range silently fails.
3. **`Model=4` only** (real ticks). `Model=0` fabricates intrabar movement and is invalid for trailing-stop testing.
4. **The CSV appends across runs** — the harness deletes it every time. If you run manually, delete it first.
5. **No CSV ⇒ no closed trades** in that run (the EA writes a row per closed trade).
6. **`1000 + net` may not equal the reported final balance** — one position can still be open at the end of the range; its floating PnL isn't in the CSV.
7. **First run for a new date is slower** — the terminal downloads tick history (needs the demo account logged in).
8. **Do not deploy compiled `.ex5` to the VPS**, and do not copy experimental params into `oco_config.ini` on the server.
9. If you edit `OcoStrategy.mqh`, recompile **both** entry points and re-run the parity check:
   the two `.mq5` files must differ only in the BridgeServer include and server start/poll/stop.

---

## 7. Reference baseline (current defaults, 2026-11-17)

```
InpInitialSlPips=80  InpTrailActivationPips=20  InpTrailDistancePips=30
trades=84  net=-108.21  PF=0.50  win=42.9%  breakeven=60.1%
avg_win=+2.97  avg_loss=-4.48  best=+9.44  worst=-8.49
trailing engaged: 36/36 winners, 24/48 losers; 24 losers hit full -8.00 stop
```
This is the inverted geometry (stop $8 vs trail $3). Treat it as the "wrong" reference.

---

## 8. What "good" looks like

A parameter set is acceptable only if, across **≥ 20 days**:

- `pf > 1.2` on aggregate, and **positive on ≥ 60% of days**
- `win_pct > breakeven_pct` with a comfortable margin
- worst single-day net loss < 2% of deposit
- ≥ 20 trades/day (enough sample to trust)
- a **plateau** in the neighbourhood — not one lucky cell

Report: best set, its neighbourhood table, per-day breakdown, and the worst day.
Do not report a single-day optimum as a result.
