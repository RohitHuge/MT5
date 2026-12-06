"""Verify a broker account is compatible with the VANILLA OCO script.

Reads the account the local terminal is currently logged into and checks every
assumption the vanilla script makes.

Usage:  python verify_account.py [expected_symbol]
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
import numpy as np

EXPECTED = sys.argv[1] if len(sys.argv) > 1 else "XAUUSD"

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
ti = mt5.terminal_info()

print("=" * 70)
print("ACCOUNT")
print("=" * 70)
if ai is None:
    raise SystemExit("  not logged in")
mode = {0: "DEMO", 1: "CONTEST", 2: "REAL"}.get(ai.trade_mode, ai.trade_mode)
mmode = {0: "RETAIL_NETTING", 1: "EXCHANGE", 2: "RETAIL_HEDGING"}.get(
    ai.margin_mode, ai.margin_mode)
print(f"  login        {ai.login}")
print(f"  server       {ai.server}")
print(f"  company      {ai.company}")
print(f"  type         {mode}")
print(f"  margin_mode  {mmode}")
print(f"  currency     {ai.currency}")
print(f"  balance      {ai.balance}")
print(f"  leverage     1:{ai.leverage}")
print(f"  trade_allowed        {ai.trade_allowed}")
print(f"  trade_expert_allowed {ai.trade_expert}")
print(f"  terminal trade_allowed {ti.trade_allowed}   dlls {ti.dlls_allowed}")

print()
print("=" * 70)
print("SYMBOL DISCOVERY")
print("=" * 70)
names = [s.name for s in (mt5.symbols_get() or [])]
hits = sorted(n for n in names
              if any(k in n.upper() for k in ("XAU", "GOLD")))
print(f"  total symbols   {len(names)}")
print(f"  gold matches    {hits}")

# prefer the expected name, else the first 100oz/1oz spot-gold CFD
candidates = []
for n in ([EXPECTED] if EXPECTED in hits else []) + hits:
    s = mt5.symbol_info(n)
    if not s or s.trade_mode == 0:
        continue
    if "CNH" in n or "EUR" in n.upper() and "XAU" in n.upper():
        continue
    if "JPY" in n.upper():
        continue
    candidates.append(n)

sym = candidates[0] if candidates else (hits[0] if hits else None)
print(f"  chosen          {sym!r}")
if not sym:
    raise SystemExit("  no gold symbol found")

mt5.symbol_select(sym, True)
s = mt5.symbol_info(sym)
t = mt5.symbol_info_tick(sym)

print()
print("=" * 70)
print(f"SPEC  {sym}")
print("=" * 70)
for k, v in [
    ("path", s.path), ("description", s.description),
    ("point", s.point), ("digits", s.digits),
    ("contract_size", s.trade_contract_size),
    ("tick_size", s.trade_tick_size), ("tick_value", s.trade_tick_value),
    ("volume_min", s.volume_min), ("volume_max", s.volume_max),
    ("volume_step", s.volume_step),
    ("stops_level", s.trade_stops_level), ("freeze_level", s.trade_freeze_level),
    ("trade_mode", s.trade_mode), ("filling_mode", s.filling_mode),
    ("expiration_mode", s.expiration_mode),
    ("bid", t.bid), ("ask", t.ask),
]:
    print(f"  {k:<18} {v}")

# ------------------------------------------------------------------
print()
print("=" * 70)
print("VANILLA SCRIPT COMPATIBILITY CHECKS")
print("=" * 70)

checks = []

def chk(name, ok, detail=""):
    checks.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name:<40} {detail}")

# 1. point == 0.01 : the whole pip_points=10 convention depends on it
chk("point == 0.01", abs(s.point - 0.01) < 1e-9, f"point={s.point}")

# 2. hedging account (script faults on netting)
chk("margin_mode == HEDGING", ai.margin_mode == 2, f"mode={mmode}")

# 3. symbol tradeable full
chk("trade_mode == FULL(4)", s.trade_mode == 4, f"mode={s.trade_mode}")

# 4. min lot <= 0.01
chk("volume_min <= 0.01", s.volume_min <= 0.0100001, f"min={s.volume_min}")

# 5. stops_level small enough for 10 pips
pip = 10 * s.point              # 0.10 when point 0.01
stop_pts = s.trade_stops_level * s.point
chk("stops_level < 10 pips", stop_pts < 10 * pip,
    f"{s.trade_stops_level} pts = ${stop_pts:.2f} vs distance ${10*pip:.2f}")

# 6. GTC expiration supported (script uses ORDER_TIME_GTC)
chk("GTC expiration supported", bool(s.expiration_mode & 1),
    f"expiration_mode={s.expiration_mode}")

# 7. spread vs trail_distance=2 pips
now = datetime.now(timezone.utc)
ticks = mt5.copy_ticks_range(sym, now - timedelta(hours=6), now,
                             mt5.COPY_TICKS_ALL)
if ticks is not None and len(ticks):
    sp = np.array([x["ask"] - x["bid"] for x in ticks])
    sp = sp[sp > 0]
    med = float(np.median(sp)) if len(sp) else 0.0
    trail = 2 * pip
    chk("trail 2 pips > median spread", trail > med,
        f"trail ${trail:.2f} vs spread ${med:.2f} ({(trail/med if med else 0):.2f}x)")
    chk("spread sane (< 5 pips)", med < 5 * pip, f"median ${med:.2f}")
    print(f"       spread min/med/p90/max: "
          f"${sp.min():.2f}/${med:.2f}/${np.percentile(sp,90):.2f}/${sp.max():.2f}")
    print(f"       ticks in 6h: {len(ticks):,}")
else:
    chk("tick history available", False, "no ticks - market closed or no history")
    med = 0.0

# 8. market open?
tick_age = (now.timestamp() - t.time) if t.time else 99999
chk("market live (tick < 5 min)", tick_age < 300, f"last tick {tick_age:.0f}s ago")

# money maths
print()
print("=" * 70)
print("MONEY MATHS with pip_points=10")
print("=" * 70)
print(f"  Pip()                 ${pip:.2f} of price")
print(f"  distance 10 pips      ${10*pip:.2f}")
print(f"  initial_sl 10 pips    ${10*pip:.2f}")
per_dollar_1lot = s.trade_tick_value / s.trade_tick_size
for lots in (0.01, 0.02, 0.05):
    per_pip = per_dollar_1lot * lots * pip
    print(f"  {lots:>4} lots: 1 pip = {per_pip:>8.4f} {ai.currency}"
          f"   10-pip stop = {10*per_pip:>7.2f} {ai.currency}")

print()
print("=" * 70)
passed = sum(1 for _, ok, _ in checks if ok)
print(f"RESULT: {passed}/{len(checks)} checks passed")
fails = [n for n, ok, _ in checks if not ok]
if fails:
    print("  FAILED:", ", ".join(fails))
print("=" * 70)

mt5.shutdown()
