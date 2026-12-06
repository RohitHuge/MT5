"""Per-day P&L breakdown of the OCO backtest on real GC=F data."""
import csv
from collections import defaultdict
from datetime import datetime, timezone, timedelta

PIP = 0.10; CONTRACT_OZ = 0.001; CONTRACTS = 50; FEE = 0.038706
DISTANCE_PIPS=10; INITIAL_SL_PIPS=18; TRAIL_ACT_PIPS=12; TRAIL_DIST_PIPS=8
MIDPOINT_BARS=20; PENDING_EXPIRY=2; MAX_HOLD_BARS=48
DISTANCE=DISTANCE_PIPS*PIP; INITIAL_SL=INITIAL_SL_PIPS*PIP
TRAIL_ACT=TRAIL_ACT_PIPS*PIP; TRAIL_DIST=TRAIL_DIST_PIPS*PIP
PNL_PER_USD=CONTRACTS*CONTRACT_OZ

candles = []
with open('analysis/xauusd_5m_real.csv') as f:
    # CSV has 3 header rows; row index 2 has real column names (Datetime, ...)
    rows = list(csv.reader(f))
# Find the row with 'Datetime' as first cell
header_idx = next(i for i, r in enumerate(rows) if r and r[0] == 'Datetime')
headers = rows[header_idx]  # ['Datetime', '', '', '', '', '']
# Actual columns by position: 0=Datetime, 1=Close, 2=High, 3=Low, 4=Open, 5=Volume
for row in rows[header_idx + 1:]:
    try:
        if len(row) < 5: continue
        ts = row[0]
        c = float(row[1]); h = float(row[2]); l = float(row[3]); o = float(row[4])
        for fmt in ('%Y-%m-%d %H:%M:%S%z', '%Y-%m-%d %H:%M:%S'):
            try: dt = datetime.strptime(ts[:25], fmt); break
            except: pass
        else:
            continue
        if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        else: dt = dt.astimezone(timezone.utc)
        if h-l <= 10 and o > 0 and h > 0 and l > 0 and c > 0:
            candles.append({'dt':dt,'open':o,'high':h,'low':l,'close':c})
    except:
        pass

candles.sort(key=lambda x: x['dt'])
gap_dt = timedelta(minutes=10)
for i in range(len(candles)):
    candles[i]['gap'] = i == 0 or (candles[i]['dt'] - candles[i-1]['dt']) > gap_dt

trades = []; state = 'WAITING'; trade = None; buy_stop = sell_stop = 0; pending_bar = -999

def donchian(i):
    lb = candles[max(0, i-MIDPOINT_BARS):i]
    if len(lb) < 2: return None, None
    hi = max(c['high'] for c in lb); lo = min(c['low'] for c in lb)
    return (hi+lo)/2, hi-lo

def close_t(t, exit_p, reason):
    sign = 1 if t['dir'] == 'BUY' else -1
    gross = (exit_p - t['entry']) * sign * PNL_PER_USD
    trades.append({**t, 'exit': exit_p, 'reason': reason,
                   'net': gross - FEE, 'date': t['entry_dt'][:10]})

for i, bar in enumerate(candles):
    if i < MIDPOINT_BARS: continue
    dt = bar['dt']; o,h,l,c = bar['open'],bar['high'],bar['low'],bar['close']

    if bar['gap'] and state == 'ACTIVE' and trade:
        close_t(trade, o, 'GAP'); trade = None; state = 'WAITING'
    elif bar['gap'] and state == 'PENDING':
        state = 'WAITING'; buy_stop = sell_stop = 0

    if state == 'ACTIVE' and trade:
        trade['bars'] += 1
        d = trade['dir']
        if d == 'BUY':
            if l <= trade['sl'] and not trade['trailing']:
                close_t(trade, trade['sl'], 'SL'); trade = None; state = 'WAITING'
            else:
                if h > trade['peak']: trade['peak'] = h
                if trade['peak'] - trade['entry'] >= TRAIL_ACT:
                    cand = round(trade['peak'] - TRAIL_DIST, 2)
                    if cand > trade['sl']: trade['sl'] = cand; trade['trailing'] = True
                if trade['trailing'] and l <= trade['sl']:
                    close_t(trade, trade['sl'], 'TRAIL'); trade = None; state = 'WAITING'
        else:
            if h >= trade['sl'] and not trade['trailing']:
                close_t(trade, trade['sl'], 'SL'); trade = None; state = 'WAITING'
            else:
                if l < trade['peak']: trade['peak'] = l
                if trade['entry'] - trade['peak'] >= TRAIL_ACT:
                    cand = round(trade['peak'] + TRAIL_DIST, 2)
                    if cand < trade['sl']: trade['sl'] = cand; trade['trailing'] = True
                if trade['trailing'] and h >= trade['sl']:
                    close_t(trade, trade['sl'], 'TRAIL'); trade = None; state = 'WAITING'
        if state == 'ACTIVE' and trade and trade['bars'] >= MAX_HOLD_BARS:
            close_t(trade, c, 'TIMEOUT'); trade = None; state = 'WAITING'
        if state == 'ACTIVE': continue

    if state == 'PENDING':
        trig = None
        if h >= buy_stop and l > sell_stop: trig = 'BUY'
        elif l <= sell_stop and h < buy_stop: trig = 'SELL'
        elif h >= buy_stop and l <= sell_stop:
            trig = 'BUY' if c >= (buy_stop+sell_stop)/2 else 'SELL'
        if trig:
            entry = buy_stop if trig == 'BUY' else sell_stop
            sl = round(entry - INITIAL_SL, 2) if trig == 'BUY' else round(entry + INITIAL_SL, 2)
            trade = {'dir':trig,'entry':entry,'sl':sl,'peak':entry,
                     'trailing':False,'bars':0,'entry_dt':dt.strftime('%Y-%m-%d %H:%M')}
            state = 'ACTIVE'; buy_stop = sell_stop = 0; continue
        if (i - pending_bar) >= PENDING_EXPIRY: state = 'WAITING'; buy_stop = sell_stop = 0

    if state == 'WAITING':
        mid, rng = donchian(i)
        if mid is None: continue
        buy_stop = round(mid + DISTANCE, 2); sell_stop = round(mid - DISTANCE, 2)
        state = 'PENDING'; pending_bar = i

# Per-day report
days = defaultdict(list)
for t in trades:
    days[t['date']].append(t['net'])

print(f"{'Date':<12} {'Trades':>6} {'Wins':>5} {'WR%':>4} {'Net$':>8}  {'CumBal':>8}  Chart")
print('-' * 65)
bal = 100.0
for d in sorted(days):
    nets = days[d]
    wins = sum(1 for n in nets if n > 0)
    net  = sum(nets)
    bal += net
    wr   = wins * 100 // len(nets) if nets else 0
    bar  = '+' * min(int(net * 6), 20) if net > 0 else '-' * min(int(abs(net) * 6), 20)
    print(f"{d}  {len(nets):>6}  {wins:>5}  {wr:>3}%  {net:>+8.3f}  {bal:>8.3f}  {bar}")

all_net = [t['net'] for t in trades]
winning_days = sum(1 for d in days if sum(days[d]) > 0)
print()
print(f"Total trading days:  {len(days)}")
print(f"Winning days:        {winning_days}/{len(days)}  ({winning_days*100//len(days)}%)")
print(f"Avg trades/day:      {len(trades)/len(days):.1f}")
print(f"Avg P&L/day:         ${sum(all_net)/len(days):+.3f}")
print(f"Best day:            ${max(sum(days[d]) for d in days):+.3f}")
print(f"Worst day:           ${min(sum(days[d]) for d in days):+.3f}")
print(f"Days with >$1 profit:{sum(1 for d in days if sum(days[d])>1)}")
print(f"Days with >$0 profit:{sum(1 for d in days if sum(days[d])>0)}")
print(f"Days with loss:      {sum(1 for d in days if sum(days[d])<0)}")
