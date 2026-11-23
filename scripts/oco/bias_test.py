"""Prove the Python replay had intrabar look-ahead bias.

Optimistic (what I ran):  update trail from bar.high  ->  test bar.low against NEW sl
Conservative (reality):   test bar.low against OLD sl -> update trail from bar.high

MQL5's tester processes real ticks, so it cannot look ahead. If conservative
Python matches MQL5 and optimistic does not, the strategy code is fine and my
harness was the bug.
"""
import json
import sys
from datetime import datetime
sys.path.insert(0, '/root')

POINT, PIP, CONTRACT = 0.01, 0.10, 100.0


def in_session(ts, mode):
    h = ts.hour
    london, ny = 7 <= h < 16, 12 <= h < 21
    return {0: True, 1: london or ny, 2: ny, 3: london}.get(mode, False)


def simulate(bars, *, dist_pips=10.0, sl_pips=80.0, act=10.0, tdist=5.0,
             step=5.0, lots=0.01, conservative=True):
    trades = []
    i, cooldown = 5, 0
    n = len(bars)
    while i < n - 1:
        if i < cooldown or not in_session(bars[i]['time'], 1):
            i += 1
            continue

        ref = bars[i - 1]['close']
        spread = bars[i - 1]['spread'] * POINT
        buy_stop = ref + dist_pips * PIP + spread
        sell_stop = ref - dist_pips * PIP
        buy_sl = buy_stop - sl_pips * PIP
        sell_sl = sell_stop + sl_pips * PIP

        direction = entry = sl = 0.0
        entry_idx = -1
        for j in range(i, min(i + 60, n)):
            bar = bars[j]
            if bar['high'] >= buy_stop:
                direction, entry, entry_idx, sl = 'BUY', buy_stop, j, buy_sl
                if bar['open'] >= buy_stop:
                    entry = bar['open']
                break
            if bar['low'] <= sell_stop:
                direction, entry, entry_idx, sl = 'SELL', sell_stop, j, sell_sl
                if bar['open'] <= sell_stop:
                    entry = bar['open']
                break

        if direction == '':
            i = min(i + 60, n)
            cooldown = i
            continue

        peak = cur_sl = sl
        exit_px = None
        end = 0
        for k in range(entry_idx, min(entry_idx + 240, n)):
            bar = bars[k]
            # MT5 M1-OHLC tick order
            path = [('open', bar['open']), ('high', bar['high']),
                    ('low', bar['low']), ('close', bar['close'])]

            if not conservative:
                # optimistic: peak from the whole bar first, then test the low
                if direction == 'BUY':
                    peak = max(peak, bar['high'])
                else:
                    peak = min(peak, bar['low'])

            for _, px in path:
                if conservative:
                    if direction == 'BUY':
                        peak = max(peak, px)
                    else:
                        peak = min(peak, px)

                profit = (px - entry) / PIP if direction == 'BUY' else (entry - px) / PIP
                if profit >= act:
                    cand = (peak - tdist * PIP) if direction == 'BUY' else (peak + tdist * PIP)
                    if direction == 'BUY' and cand > cur_sl + step * PIP:
                        cur_sl = cand
                    if direction == 'SELL' and cand < cur_sl - step * PIP:
                        cur_sl = cand

                if direction == 'BUY' and px <= cur_sl:
                    exit_px, end = cur_sl, k
                    break
                if direction == 'SELL' and px >= cur_sl:
                    exit_px, end = cur_sl, k
                    break

            if exit_px is not None:
                break

        if exit_px is None:
            end = min(entry_idx + 239, n - 1)
            exit_px = bars[end]['close']

        sign = 1.0 if direction == 'BUY' else -1.0
        trades.append({'pnl': (exit_px - entry) * sign * CONTRACT * lots})
        cooldown = end + 5
        i = end + 1

    return trades


def stat(trades):
    p = [t['pnl'] for t in trades]
    w = [x for x in p if x > 0]
    l = [x for x in p if x < 0]
    return dict(n=len(p), net=round(sum(p), 2),
                wins=len(w), losses=len(l),
                avg_win=round(sum(w) / len(w), 2) if w else 0,
                avg_loss=round(sum(l) / len(l), 2) if l else 0,
                pf=round(sum(w) / abs(sum(l)), 2) if l else None)


raw = json.load(open('/tmp/verify/bars_cache.json'))
bars = [{'time': datetime.fromisoformat(x['t']), 'open': x['o'], 'high': x['h'],
         'low': x['l'], 'close': x['c'], 'spread': x['s']} for x in raw]
day = [b for b in bars if b['time'].strftime('%Y.%m.%d') == '2026.11.17']

print(f"bars for 2026-11-17: {len(day)}\n")
print(f"{'mode':<14} {'trades':>6} {'net':>9} {'wins':>5} {'loss':>5} "
      f"{'avg_win':>8} {'avg_loss':>9} {'PF':>6}")
print("-" * 66)
for label, cons in (('optimistic', False), ('conservative', True)):
    s = stat(simulate(day, conservative=cons))
    print(f"{label:<14} {s['n']:>6} {s['net']:>9.2f} {s['wins']:>5} {s['losses']:>5} "
          f"{s['avg_win']:>8.2f} {s['avg_loss']:>9.2f} {s['pf']:>6}")

print("\nMQL5 tester  : 62 trades  net=-31.26  wins=52  loss=10  "
      "avg_win=0.97  avg_loss=-8.19  PF=0.62")
