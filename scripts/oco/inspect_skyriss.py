"""Dump every field of XAUUSD.c and work out the real money maths."""
from __future__ import annotations

import MetaTrader5 as mt5

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
print(f"account {ai.login} @ {ai.server}   currency={ai.currency}  "
      f"balance={ai.balance}  leverage=1:{ai.leverage}")

SYM = "XAUUSD.c"
if not mt5.symbol_select(SYM, True):
    raise SystemExit(f"cannot select {SYM}: {mt5.last_error()}")

s = mt5.symbol_info(SYM)
t = mt5.symbol_info_tick(SYM)

print()
print("=" * 62)
print(f"SPEC  {SYM}")
print("=" * 62)
fields = [
    ("path",              s.path),
    ("description",       s.description),
    ("currency_base",     s.currency_base),
    ("currency_profit",   s.currency_profit),
    ("currency_margin",   s.currency_margin),
    ("point",             s.point),
    ("digits",            s.digits),
    ("spread (pts)",      s.spread),
    ("trade_tick_size",   s.trade_tick_size),
    ("trade_tick_value",  s.trade_tick_value),
    ("trade_contract_size", s.trade_contract_size),
    ("volume_min",        s.volume_min),
    ("volume_max",        s.volume_max),
    ("volume_step",       s.volume_step),
    ("trade_stops_level", s.trade_stops_level),
    ("trade_freeze_level", s.trade_freeze_level),
    ("trade_mode",        s.trade_mode),
    ("filling_mode",      s.filling_mode),
    ("expiration_mode",   s.expiration_mode),
    ("bid",               t.bid),
    ("ask",               t.ask),
]
for k, v in fields:
    print(f"  {k:<22} {v}")

print()
print("=" * 62)
print("REAL MONEY MATHS")
print("=" * 62)
spread_money = (t.ask - t.bid) if t else 0
print(f"  spread now            ${spread_money:.2f}  ({spread_money/s.point:.0f} pts)")

# tick_value is expressed in the ACCOUNT currency (CNT for a cent account)
print(f"  tick_value            {s.trade_tick_value} {ai.currency}"
      f"   (per 1.0 lot, per tick_size move)")
print(f"  tick_size             {s.trade_tick_size}")

# value of a $1.00 gold move on 1 lot, in account currency
per_dollar_1lot = s.trade_tick_value * (1.0 / s.trade_tick_size)
print(f"  $1.00 move, 1.0 lot   {per_dollar_1lot:.2f} {ai.currency}")
print(f"  $1.00 move, 0.01 lot  {per_dollar_1lot*0.01:.2f} {ai.currency}")

print()
print("  --- what the EA computes, pip_points=10 ---")
pip = 10 * s.point
print(f"  Pip()                 ${pip:.2f} of price")
print(f"  initial_sl 10 pips    ${10*pip:.2f} of price")

for lots in (0.01, 0.05, 0.10):
    usd_per_pip = per_dollar_1lot * lots * pip
    print(f"  at {lots:>4} lots: 1 pip = {usd_per_pip:>8.4f} {ai.currency}"
          f"   full 10-pip stop = {10*usd_per_pip:>8.2f} {ai.currency}")

print()
print("  --- is this a CENT account? ---")
print(f"  account currency      {ai.currency}")
print(f"  balance               {ai.balance} {ai.currency}")
if ai.currency == "CNT":
    print("  >>> YES. CNT = cents. 100 CNT = 1 USD unit of the broker")
    print(f"  >>> balance in 'real' terms: {ai.balance/100:.2f} USD-equivalent")

mt5.shutdown()
