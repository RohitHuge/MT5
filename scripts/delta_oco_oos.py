"""Step 1c: out-of-sample check of the two positive geometries.

Train window: last 30 days (used to pick).
Test window : the 30 days before that (never used).
"""
from __future__ import annotations
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST
from experiments.delta.data import CandleStore, to_bar
from experiments.delta.oco import OcoConfig, simulate_oco

INR = 85.7
SYMBOL = ".DEXAUTUSD"
client = DeltaClient(PROD_REST)
store = CandleStore(client, namespace="prod")
end = int(datetime.now(tz=timezone.utc).timestamp())


def load(days_back_start, days_back_end):
    rows = store.fetch(SYMBOL, "1m", end - days_back_start * 86400, end - days_back_end * 86400)
    b = sorted((to_bar(r) for r in rows), key=lambda x: x["ts"])
    return b


def run(bars, d, sl, act, tr, st):
    cfg = OcoConfig(distance=d, initial_sl=sl, trail_activation=act,
                    trail_distance=tr, trail_step=st, contracts=38,
                    max_holding_bars=240, cooldown_bars=1, pending_expiry_bars=1)
    r = simulate_oco(bars, cfg)
    ts = [t for t in r.trades if t.exit_ts]
    if not ts:
        return None
    nets = [t.net_pnl for t in ts]
    wins = [p for p in nets if p > 0]
    losses = [p for p in nets if p <= 0]
    span = (bars[-1]["ts"] - bars[0]["ts"]) / 86400
    by_day = defaultdict(float)
    for t in ts:
        by_day[datetime.fromtimestamp(t.exit_ts, tz=timezone.utc).strftime("%Y-%m-%d")] += t.net_pnl
    dvals = list(by_day.values())
    return {
        "n": len(ts), "wr": 100*len(wins)/len(ts), "net": sum(nets),
        "pf": (sum(wins)/abs(sum(losses))) if losses and sum(losses) else float("inf"),
        "per_day_inr": sum(nets)*INR/span, "span": span,
        "pos_days": sum(1 for v in dvals if v > 0), "days": len(dvals),
        "worst_day": min(dvals) if dvals else 0,
    }


COMBOS = [
    ("tight-tr", 10, 20, 10, 15, 5),
    ("wider-sl", 10, 30, 10, 40, 5),
    ("loose",    30, 60, 30, 90, 10),
]

print("=== TRAIN: last 30 days (the window used to pick) ===")
train = load(30, 0)
print(f"{len(train)} bars  {datetime.fromtimestamp(train[0]['ts'], tz=timezone.utc):%Y-%m-%d} -> "
      f"{datetime.fromtimestamp(train[-1]['ts'], tz=timezone.utc):%Y-%m-%d}")
print(f"{'label':10} {'n':>5} {'win%':>6} {'net$':>9} {'PF':>6} {'Rs/day':>9} {'+days':>7}")
for label, d, sl, act, tr, st in COMBOS:
    s = run(train, d, sl, act, tr, st)
    if s:
        print(f"{label:10} {s['n']:>5} {s['wr']:>6.1f} {s['net']:>9.2f} {s['pf']:>6.2f} "
              f"{s['per_day_inr']:>9.1f} {s['pos_days']:>3}/{s['days']:<3}")

print("\n=== TEST: previous 30 days (never used) ===")
test = load(60, 30)
print(f"{len(test)} bars  {datetime.fromtimestamp(test[0]['ts'], tz=timezone.utc):%Y-%m-%d} -> "
      f"{datetime.fromtimestamp(test[-1]['ts'], tz=timezone.utc):%Y-%m-%d}")
print(f"{'label':10} {'n':>5} {'win%':>6} {'net$':>9} {'PF':>6} {'Rs/day':>9} {'+days':>7}")
for label, d, sl, act, tr, st in COMBOS:
    s = run(test, d, sl, act, tr, st)
    if s:
        print(f"{label:10} {s['n']:>5} {s['wr']:>6.1f} {s['net']:>9.2f} {s['pf']:>6.2f} "
              f"{s['per_day_inr']:>9.1f} {s['pos_days']:>3}/{s['days']:<3}")
