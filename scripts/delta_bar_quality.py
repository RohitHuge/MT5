"""Verify clean_bars actually neutralises outliers, then re-check trades."""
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
raw = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])

import statistics
med = statistics.median(b["high"] - b["low"] for b in raw)
print(f"raw bars={len(raw)} median_range=${med:.2f} threshold(8x)=${med*8:.2f}")
over = sum(1 for b in raw if (b["high"] - b["low"]) > med * 8)
print(f"bars over threshold BEFORE clean: {over}")

bars = clean_bars(raw, max_range_mult=8.0, verbose=True)
after = sum(1 for b in bars if (b["high"] - b["low"]) > med * 8)
print(f"bars over threshold AFTER clean:  {after}")
print(f"price range after clean: {min(b['low'] for b in bars):.2f} .. {max(b['high'] for b in bars):.2f}")

# largest single-bar close-to-close move after cleaning
moves = [(abs(bars[i]["close"] - bars[i-1]["close"]), i) for i in range(1, len(bars))]
moves.sort(reverse=True)
print("\n--- 8 largest close-to-close moves AFTER cleaning ---")
for mv, i in moves[:8]:
    t = datetime.fromtimestamp(bars[i]["ts"], tz=timezone.utc)
    print(f"{t:%Y-%m-%d %H:%M} {bars[i-1]['close']:.2f} -> {bars[i]['close']:.2f}  ${mv:.2f}")

cfg = OcoConfig(distance=10.0, initial_sl=10.0, trail_activation=5.0,
                trail_distance=25.0, trail_step=5.0, contracts=38,
                max_holding_bars=240, cooldown_bars=1, pending_expiry_bars=1)
res = simulate_oco(bars, cfg)
tr = [t for t in res.trades if t.exit_ts]
nets = [t.net_pnl for t in tr]
wins = [p for p in nets if p > 0]
losses = [p for p in nets if p <= 0]
print(f"\ntriggers={len(tr)} net=${sum(nets):.2f} "
      f"avgW=${sum(wins)/len(wins) if wins else 0:.3f} "
      f"avgL=${sum(losses)/len(losses) if losses else 0:.3f}")

print("\n--- 6 largest wins, checking the move is plausible over bars_held ---")
for t in sorted(tr, key=lambda x: -x.net_pnl)[:6]:
    mv = abs(t.exit_price - t.entry)
    per_bar = mv / max(1, t.bars_held)
    print(f"{t.direction:4} entry={t.entry:.2f} exit={t.exit_price:.2f} "
          f"move=${mv:.2f} bars={t.bars_held} ${per_bar:.2f}/bar  net=${t.net_pnl:.3f}")
