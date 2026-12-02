"""Step 1b: does ANY OCO geometry work on clean XAUT index data? Hourly too."""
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
rows = store.fetch(SYMBOL, "1m", end - 30 * 86400, end)
bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
print(f"{len(bars)} clean bars  {datetime.fromtimestamp(bars[0]['ts'], tz=timezone.utc):%Y-%m-%d} -> "
      f"{datetime.fromtimestamp(bars[-1]['ts'], tz=timezone.utc):%Y-%m-%d}")
span_days = (bars[-1]["ts"] - bars[0]["ts"]) / 86400

# distance, sl, activation, trail, step   (pips; 1 pip = $0.10)
COMBOS = [
    ("narrow",  10, 10,  5, 25,  5),
    ("wider-sl", 10, 30, 10, 40,  5),
    ("wide-both",20, 40, 20, 60, 10),
    ("loose",    30, 60, 30, 90, 10),
    ("tight-tr", 10, 20, 10, 15,  5),
    ("classic",  10, 70, 20, 55,  5),
]

print(f"\n{'label':11} {'d':>4} {'sl':>4} {'act':>4} {'tr':>4} | {'n':>5} {'win%':>6} "
      f"{'net$':>10} {'Rs/day':>9} {'PF':>6}")
print("-" * 78)
best = None
for label, d, sl, act, tr, st in COMBOS:
    cfg = OcoConfig(distance=d, initial_sl=sl, trail_activation=act,
                    trail_distance=tr, trail_step=st, contracts=38,
                    max_holding_bars=240, cooldown_bars=1, pending_expiry_bars=1)
    r = simulate_oco(bars, cfg)
    ts = [t for t in r.trades if t.exit_ts]
    if not ts:
        print(f"{label:11} {d:>4} {sl:>4} {act:>4} {tr:>4} |  no trades")
        continue
    nets = [t.net_pnl for t in ts]
    wins = [p for p in nets if p > 0]
    losses = [p for p in nets if p <= 0]
    net = sum(nets)
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) else float("inf")
    per_day = net * INR / span_days
    pfs = "   inf" if pf == float("inf") else f"{pf:6.2f}"
    print(f"{label:11} {d:>4} {sl:>4} {act:>4} {tr:>4} | {len(ts):>5} "
          f"{100*len(wins)/len(ts):>6.1f} {net:>10.2f} {per_day:>9.1f} {pfs}")
    if best is None or net > best[1]:
        best = (label, net, ts)

# hourly view of the least-bad combo
if best:
    label, net, ts = best
    print(f"\n=== hourly for best combo: {label} (net ${net:.2f}) ===")
    buckets = defaultdict(list)
    for t in ts:
        buckets[datetime.fromtimestamp(t.entry_ts, tz=timezone.utc).hour].append(t)
    print(f"{'UTC':>4} {'IST':>6} {'n':>4} {'win%':>6} {'net$':>9} {'Rs':>9}")
    for h in range(24):
        g = buckets.get(h)
        if not g:
            continue
        n2 = [x.net_pnl for x in g]
        ist = ((h * 60 + 330) % 1440)
        print(f"{h:>4} {ist//60:02d}:{ist%60:02d} {len(g):>4} "
              f"{100*sum(1 for p in n2 if p>0)/len(g):>6.1f} {sum(n2):>9.3f} {sum(n2)*INR:>9.1f}")

    # best/worst 3h windows
    rows3 = []
    for s in range(24):
        hrs = [(s + k) % 24 for k in range(3)]
        sel = [t for h in hrs for t in buckets.get(h, [])]
        if len(sel) < 5:
            continue
        rows3.append((sum(t.net_pnl for t in sel), hrs, len(sel)))
    rows3.sort(reverse=True)
    print("\nbest 3h windows:")
    for pnl, hrs, n2 in rows3[:3]:
        print(f"  UTC {hrs[0]:02d}-{(hrs[-1]+1)%24:02d}  n={n2}  net=${pnl:.2f} (Rs {pnl*INR:.0f} over {span_days:.0f}d)")
