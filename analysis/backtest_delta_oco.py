"""
OCO Breakout Backtest on Real Delta Prod Data
==============================================
Fetches real 5m candles from Delta prod public API (no auth needed).
Runs OCO strategy with:
  - Realistic taker fees (0.05% per side = 0.10% round trip)
  - Configurable entry + SL slippage in pips
  - Donchian channel breakout (arms once, stays armed until trigger)
  - Software-managed trailing SL ratchet
  - Cooldown after each trade (no immediate re-arm)

Dollar-per-pip formula (Delta linear perp):
  ETHUSD: 0.01 ETH/contract × $0.05/pip = $0.0005 per pip per contract
  BTCUSD: 0.001 BTC/contract × $0.50/pip = $0.0005 per pip per contract

Usage:
  python analysis/backtest_delta_oco.py [ETHUSD|BTCUSD]
"""
import datetime
import json
import os
import sys
import time

import requests

# ── Instrument specs ──────────────────────────────────────────────────────────
SPECS = {
    # (pip_usd, contract_base_size, base_pip_usd, fee_rate_per_side)
    # dollar_per_pip_per_contract = contract_base_size × pip_usd  BUT
    # for linear USD-settled perps it's simpler: price_move × contract_base_qty
    # so 1 pip (tick) × base_qty = dollar P&L per contract
    "ETHUSD": dict(pip=0.05,  base_qty=0.01,  fee_rate=0.0005, name="ETH"),
    "BTCUSD": dict(pip=0.50,  base_qty=0.001, fee_rate=0.0005, name="BTC"),
    "SOLUSD": dict(pip=0.001, base_qty=1.0,   fee_rate=0.0005, name="SOL"),
}
# dollar_per_pip_per_contract = pip × base_qty
# ETHUSD: 0.05 × 0.01  = $0.0005/pip/contract
# BTCUSD: 0.50 × 0.001 = $0.0005/pip/contract
# SOLUSD: 0.001 × 1.0  = $0.001/pip/contract

SYMBOL      = "ETHUSD"
BASE_URL    = "https://api.india.delta.exchange"
CACHE_DIR   = "analysis/cache"

# OCO strategy params
DONCHIAN_PERIOD  = 20     # bars to form channel
ENTRY_OFFSET_PIP = 10     # pips above/below midpoint to place OCO trigger
SL_PIP           = 50     # initial SL distance in pips from entry
TRAIL_ACTIVATE   = 12     # pips profit before trail activates
TRAIL_DIST       = 8      # trail sits this many pips behind peak
MIN_RANGE_PIP    = 20     # skip arming if Donchian range < this (too tight)
COOLDOWN_BARS    = 10     # bars to wait after trade close before re-arming (50 min)

# Cost model
ENTRY_SLIP_PIP   = 3      # extra pips slippage on market entry
SL_SLIP_PIP      = 4      # extra pips when market SL fires (latency gap)

# Position sizing
CONTRACTS        = 1      # start with 1 contract (minimum test)

# Date range
DAYS_BACK        = 30
END_DATE         = datetime.date(2026, 12, 7)
START_DATE       = END_DATE - datetime.timedelta(days=DAYS_BACK)

INR_PER_USD      = 86

# ── Fetch ─────────────────────────────────────────────────────────────────────

def fetch_candles_range(symbol: str, start: datetime.date, end: datetime.date) -> list[dict]:
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"{symbol}_5m_{start}_{end}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            data = json.load(f)
        print(f"  [cache] {len(data)} bars loaded")
        return data

    s = int(datetime.datetime(start.year, start.month, start.day,
                              tzinfo=datetime.timezone.utc).timestamp())
    e = int(datetime.datetime(end.year, end.month, end.day, 23, 59, 59,
                              tzinfo=datetime.timezone.utc).timestamp())

    all_candles: list[dict] = []
    chunk_end = e

    while chunk_end > s:
        chunk_start = max(s, chunk_end - 3600 * 48)
        resp = requests.get(
            f"{BASE_URL}/v2/history/candles",
            params={"symbol": symbol, "resolution": "5m",
                    "start": chunk_start, "end": chunk_end},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json().get("result") or []
        if not data:
            break
        all_candles.extend(data)
        chunk_end = chunk_start
        print(f"  fetched {len(all_candles)} bars...", end="\r")
        time.sleep(0.3)

    seen, unique = set(), []
    for c in sorted(all_candles, key=lambda x: x["time"]):
        if c["time"] not in seen:
            seen.add(c["time"])
            unique.append(c)

    filtered = [c for c in unique if s <= c["time"] <= e]
    print(f"\n  {len(filtered)} bars from API")

    if filtered:
        with open(cache, "w") as f:
            json.dump(filtered, f)
    return filtered


def parse_bars(raw: list[dict]) -> list[dict]:
    bars = []
    for c in raw:
        bars.append({
            "ts": c["time"],
            "dt": datetime.datetime.fromtimestamp(c["time"], tz=datetime.timezone.utc),
            "o": float(c["open"]), "h": float(c["high"]),
            "l": float(c["low"]),  "c": float(c["close"]),
        })
    for i in range(1, len(bars)):
        bars[i]["gap"] = (bars[i]["ts"] - bars[i-1]["ts"]) > 600
    if bars:
        bars[0]["gap"] = False
    return bars


# ── Trade object ──────────────────────────────────────────────────────────────

class Trade:
    __slots__ = ("direction", "entry", "current_sl", "peak",
                 "bar_idx", "bar_dt", "trail_on",
                 "exit", "exit_dt", "exit_reason")

    def __init__(self, direction, entry, sl, bar_idx, bar_dt):
        self.direction  = direction   # +1 BUY / -1 SELL
        self.entry      = entry
        self.current_sl = sl
        self.peak       = entry
        self.bar_idx    = bar_idx
        self.bar_dt     = bar_dt
        self.trail_on   = False
        self.exit       = None
        self.exit_dt    = None
        self.exit_reason= None


def calc_pnl(t: Trade, spec: dict) -> dict:
    pip      = spec["pip"]
    base_qty = spec["base_qty"]
    fee_rate = spec["fee_rate"]

    raw_pips = (t.exit - t.entry) * t.direction / pip
    # entry slippage always applies; SL slippage only on SL exits
    slip = ENTRY_SLIP_PIP + (SL_SLIP_PIP if t.exit_reason == "sl" else 0)
    net_pips = raw_pips - slip

    dollar_per_pip = pip * base_qty * CONTRACTS    # USD per pip
    gross_usd      = net_pips * dollar_per_pip

    # Fee: taker on both sides × contracts × notional_at_entry
    notional       = t.entry * base_qty * CONTRACTS
    fee_usd        = notional * fee_rate * 2

    return {
        "gross_usd": gross_usd,
        "fee_usd":   fee_usd,
        "net_usd":   gross_usd - fee_usd,
        "net_pips":  net_pips,
    }


# ── OCO Backtest ──────────────────────────────────────────────────────────────

def run_backtest(bars: list[dict], spec: dict) -> list[dict]:
    pip   = spec["pip"]
    results = []
    active: Trade | None = None
    bars_since_close     = COOLDOWN_BARS + 1   # allow entry from bar 0

    for i in range(DONCHIAN_PERIOD, len(bars)):
        bar = bars[i]

        # ── manage open trade ──────────────────────────────────────────────
        if active is not None:
            closed_this_bar = False

            if bar["gap"]:
                active.exit       = bar["o"]
                active.exit_dt    = bar["dt"]
                active.exit_reason= "gap"
                closed_this_bar   = True

            else:
                # Update peak + trail
                if active.direction == 1:
                    if bar["h"] > active.peak:
                        active.peak = bar["h"]
                    if not active.trail_on and (active.peak - active.entry) >= TRAIL_ACTIVATE * pip:
                        active.trail_on = True
                    if active.trail_on:
                        cand = active.peak - TRAIL_DIST * pip
                        if cand > active.current_sl:
                            active.current_sl = cand
                    if bar["l"] <= active.current_sl:
                        active.exit       = active.current_sl
                        active.exit_dt    = bar["dt"]
                        active.exit_reason= "sl"
                        closed_this_bar   = True
                else:
                    if bar["l"] < active.peak:
                        active.peak = bar["l"]
                    if not active.trail_on and (active.entry - active.peak) >= TRAIL_ACTIVATE * pip:
                        active.trail_on = True
                    if active.trail_on:
                        cand = active.peak + TRAIL_DIST * pip
                        if cand < active.current_sl:
                            active.current_sl = cand
                    if bar["h"] >= active.current_sl:
                        active.exit       = active.current_sl
                        active.exit_dt    = bar["dt"]
                        active.exit_reason= "sl"
                        closed_this_bar   = True

            if closed_this_bar:
                pnl = calc_pnl(active, spec)
                results.append({
                    "trade": active,
                    **pnl,
                    "dt": active.bar_dt,
                    "exit_dt": active.exit_dt,
                    "exit_reason": active.exit_reason,
                })
                active = None
                bars_since_close = 0
                continue   # ← key fix: no re-entry on the bar we just closed

            continue   # still in trade, skip entry logic

        # ── cooldown check ─────────────────────────────────────────────────
        bars_since_close += 1
        if bars_since_close < COOLDOWN_BARS:
            continue

        # ── OCO arm + entry check ──────────────────────────────────────────
        window_h = max(b["h"] for b in bars[i - DONCHIAN_PERIOD: i])
        window_l = min(b["l"] for b in bars[i - DONCHIAN_PERIOD: i])
        rng      = window_h - window_l

        if rng < MIN_RANGE_PIP * pip:
            continue

        mid      = (window_h + window_l) / 2.0
        buy_trig = mid + ENTRY_OFFSET_PIP * pip
        sel_trig = mid - ENTRY_OFFSET_PIP * pip

        if bar["h"] >= buy_trig and not bar["gap"]:
            entry  = buy_trig + ENTRY_SLIP_PIP * pip
            sl     = entry - SL_PIP * pip
            active = Trade(+1, entry, sl, i, bar["dt"])
            bars_since_close = 0

        elif bar["l"] <= sel_trig and not bar["gap"]:
            entry  = sel_trig - ENTRY_SLIP_PIP * pip
            sl     = entry + SL_PIP * pip
            active = Trade(-1, entry, sl, i, bar["dt"])
            bars_since_close = 0

    # Close any open trade at EOD
    if active is not None:
        active.exit       = bars[-1]["c"]
        active.exit_dt    = bars[-1]["dt"]
        active.exit_reason= "eod"
        pnl = calc_pnl(active, spec)
        results.append({"trade": active, **pnl,
                        "dt": active.bar_dt, "exit_dt": active.exit_dt,
                        "exit_reason": active.exit_reason})

    return results


# ── Report ────────────────────────────────────────────────────────────────────

def report(results: list[dict], bars: list[dict], symbol: str, spec: dict):
    if not results:
        print("No trades.")
        return

    wins   = [r for r in results if r["net_usd"] > 0]
    losses = [r for r in results if r["net_usd"] <= 0]
    total_net   = sum(r["net_usd"]   for r in results)
    total_gross = sum(r["gross_usd"] for r in results)
    total_fees  = sum(r["fee_usd"]   for r in results)

    days_traded = {r["dt"].date() for r in results}

    print(f"\n{'='*60}")
    print(f"  OCO Backtest: {symbol}  {START_DATE} → {END_DATE}")
    print(f"  Contracts: {CONTRACTS}  |  Cooldown: {COOLDOWN_BARS} bars ({COOLDOWN_BARS*5} min)")
    print(f"  SL: {SL_PIP}pip  Trail activate: {TRAIL_ACTIVATE}pip  Trail dist: {TRAIL_DIST}pip")
    print(f"  Slip: entry {ENTRY_SLIP_PIP}pip + SL {SL_SLIP_PIP}pip = {ENTRY_SLIP_PIP+SL_SLIP_PIP}pip/trade")
    print(f"{'='*60}")
    print(f"  Bars loaded     : {len(bars)}")
    print(f"  Total trades    : {len(results)}")
    if results:
        print(f"  Win rate        : {len(wins)/len(results)*100:.1f}%  ({len(wins)}W / {len(losses)}L)")
    print(f"  Gross P&L       : ${total_gross:+.4f}")
    print(f"  Total fees      : -${total_fees:.4f}")
    print(f"  Net P&L         : ${total_net:+.4f}")
    print(f"  Days with trades: {len(days_traded)}")
    if days_traded:
        print(f"  Net per day     : ${total_net/len(days_traded):+.4f}")

    # Pip value reference
    dpip = spec["pip"] * spec["base_qty"] * CONTRACTS
    print(f"\n  $ per pip (1 contract): ${dpip:.6f}")
    print(f"  SL cost (gross)       : ${SL_PIP * dpip:.4f}  (SL_PIP={SL_PIP})")
    print(f"  Trail win (gross)     : ${TRAIL_DIST * dpip:.4f}  (trail_dist={TRAIL_DIST}pip)")
    print(f"  Fee per round-trip    : ${results[0]['fee_usd']:.6f}" if results else "")

    # Realistic multiple contracts for Rs 1500 capital
    cap_usd  = 1700 / INR_PER_USD          # Rs 1700 = ~$19.77
    # max leverage 20x on Delta, so max notional = $19.77 × 20 = $395
    notional_per_contract = bars[-1]["c"] * spec["base_qty"]   # approx
    max_contracts = int(cap_usd * 20 / notional_per_contract)
    max_contracts = max(1, min(max_contracts, 100))

    scaled_net = total_net * max_contracts
    print(f"\n  --- Rs 1700 account projection ---")
    print(f"  Price now         : ${bars[-1]['c']:.2f}")
    print(f"  Notional/contract : ${notional_per_contract:.2f}")
    print(f"  Max contracts (20x leverage): {max_contracts}")
    print(f"  Scaled Net P&L ({max_contracts}c): ${scaled_net:+.4f}  = Rs {scaled_net*INR_PER_USD:+.0f}")
    if days_traded:
        print(f"  Scaled per day    : Rs {scaled_net*INR_PER_USD/len(days_traded):+.1f}")

    # Slippage sensitivity
    print(f"\n  --- Slippage sensitivity (net P&L, 1 contract) ---")
    for slip in [0, 3, 5, 7, 10, 15, 20]:
        adj = 0
        for r in results:
            t = r["trade"]
            sl_part = SL_SLIP_PIP if r["exit_reason"] == "sl" else 0
            raw_pips = (r["trade"].exit - r["trade"].entry) * r["trade"].direction / spec["pip"]
            adj_pips = raw_pips - (ENTRY_SLIP_PIP + sl_part) + (ENTRY_SLIP_PIP + sl_part) - slip
            adj += adj_pips * dpip - r["fee_usd"]
        label = " ← current" if slip == ENTRY_SLIP_PIP + SL_SLIP_PIP else ""
        print(f"    {slip:>2} pip: ${adj:+.4f}{label}")

    # Exit reason breakdown
    reasons = {}
    for r in results:
        reasons[r["exit_reason"]] = reasons.get(r["exit_reason"], 0) + 1
    print(f"\n  Exit reasons: {reasons}")

    # Daily breakdown
    day_pnl: dict = {}
    for r in results:
        d = r["dt"].date()
        day_pnl[d] = day_pnl.get(d, 0) + r["net_usd"]

    print(f"\n  --- Daily P&L (1 contract) ---")
    for d in sorted(day_pnl):
        v   = day_pnl[d]
        bar = ("+" if v >= 0 else "") + f"{v:.5f}"
        print(f"    {d}  ${bar}")

    # Summary
    print(f"\n  {'='*50}")
    print(f"  VERDICT (1 contract, {ENTRY_SLIP_PIP+SL_SLIP_PIP} pip slip, 0.1% fee):")
    if total_net > 0:
        daily = total_net / max(1, len(days_traded))
        print(f"  Profitable: ${total_net:+.4f} over {DAYS_BACK}d")
        print(f"  At {max_contracts} contracts: Rs {scaled_net*INR_PER_USD:+.0f} total")
        print(f"  At {max_contracts} contracts: Rs {scaled_net*INR_PER_USD/DAYS_BACK:+.1f}/day")
    else:
        print(f"  NOT profitable at this scale: ${total_net:+.4f}")
        print(f"  Break-even needs slip < X pips — check sensitivity table above")


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    sym  = sys.argv[1].upper() if len(sys.argv) > 1 else SYMBOL
    spec = SPECS.get(sym)
    if not spec:
        print(f"Unknown symbol '{sym}'. Options: {list(SPECS)}")
        sys.exit(1)

    print(f"Fetching {sym} 5m candles  {START_DATE} → {END_DATE} ...")
    raw   = fetch_candles_range(sym, START_DATE, END_DATE)
    if not raw:
        print("No data returned.")
        sys.exit(1)

    bars    = parse_bars(raw)
    results = run_backtest(bars, spec)
    report(results, bars, sym, spec)
