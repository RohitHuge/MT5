"""Diagnostic: is the OCO simulator producing plausible trades?"""
from __future__ import annotations
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST
from experiments.delta.data import CandleStore, clean_bars, to_bar
from experiments.delta.oco import OcoConfig, simulate_oco

client = DeltaClient(PROD_REST)
store = CandleStore(client, namespace="prod")
end = int(datetime.now(tz=timezone.utc).timestamp())
rows = store.fetch("XAUTUSD", "1m", end - 3 * 86400, end)
bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
bars = clean_bars(bars, max_range_mult=8.0)
print(f"bars={len(bars)} from {datetime.fromtimestamp(bars[0]['ts'], tz=timezone.utc)}")

cfg = OcoConfig(distance=10.0, initial_sl=10.0, trail_activation=5.0,
                trail_distance=25.0, trail_step=5.0, contracts=38,
                max_holding_bars=240, cooldown_bars=1, pending_expiry_bars=1)
print(f"pip={cfg.pip}  px(10)={cfg.px(10)}  px(25)={cfg.px(25)}")

res = simulate_oco(bars, cfg)
tr = [t for t in res.trades if t.exit_ts]
print(f"cycles={res.cycles} triggers={len(tr)}")

nets = [t.net_pnl for t in tr]
wins = [p for p in nets if p > 0]
losses = [p for p in nets if p <= 0]
print(f"\nnet={sum(nets):.3f} wins={len(wins)} losses={len(losses)}")
if wins:   print(f"avg win  = ${sum(wins)/len(wins):.4f}  max={max(wins):.4f}")
if losses: print(f"avg loss = ${sum(losses)/len(losses):.4f}  min={min(losses):.4f}")

print("\n--- 10 largest wins: is the price move physically possible? ---")
for t in sorted(tr, key=lambda x: -x.net_pnl)[:10]:
    move = abs(t.exit_price - t.entry)
    print(f"{t.direction:4} entry={t.entry:.2f} exit={t.exit_price:.2f} "
          f"move=${move:.2f} bars={t.bars_held} peak={t.peak:.2f} "
          f"{t.outcome:7} net=${t.net_pnl:.3f}")

print("\n--- bars_held distribution ---")
from collections import Counter
c = Counter(t.bars_held for t in tr)
for k in sorted(c)[:8]:
    print(f"  {k:>4} bars: {c[k]}")
