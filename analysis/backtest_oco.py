"""
OCO Breakout Backtest on REAL gold futures data (GC=F, 5-min, 60 days)
Compares 4 strategy variants:
  1. Baseline    -- no filters
  2. Session     -- 13:00-17:00 UTC only (London-NY overlap)
  3. Min range   -- Donchian range >= 100 pips (10 USD) min
  4. Combined    -- session + min range

Data: analysis/xauusd_5m_real.csv  (Yahoo Finance GC=F, 5-min)

NOTE: Gap filter applied - consecutive bars more than 10 min apart are treated
as a session break. Active trades are closed at the gap bar's open price to
simulate realistic P&L (no overnight-gap windfall or catastrophic gap-down SL).
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional

# ---- Params (match live bot config) -----------------------------------------
PIP             = 0.10
CONTRACT_OZ     = 0.001
CONTRACTS       = 50
FEE             = 0.038706      # per round-trip ($0.039)

DISTANCE_PIPS   = 10            # OCO distance from midpoint
INITIAL_SL_PIPS = 18
TRAIL_ACT_PIPS  = 12
TRAIL_DIST_PIPS = 8
MIDPOINT_BARS   = 20            # Donchian lookback (M5 bars = 100 min)
PENDING_EXPIRY  = 2             # bars before OCO expires un-triggered
MAX_HOLD_BARS   = 48            # max hold = 48 x 5min = 4 hours

DISTANCE    = DISTANCE_PIPS  * PIP
INITIAL_SL  = INITIAL_SL_PIPS * PIP
TRAIL_ACT   = TRAIL_ACT_PIPS  * PIP
TRAIL_DIST  = TRAIL_DIST_PIPS * PIP

SESSION_START  = 13             # UTC hour (inclusive)
SESSION_END    = 17             # UTC hour (exclusive)
MIN_RANGE_USD  = 100 * PIP      # 100 pips = 10.0 USD — meaningful for real gold

MAX_BAR_GAP_MIN = 10            # consecutive bars > 10 min apart = session break

PNL_PER_USD = CONTRACTS * CONTRACT_OZ  # $ per 1 USD price move
STARTING_BALANCE = 100.0

# ---- Data loading ------------------------------------------------------------

def load_candles(path):
    candles = []
    with open(path, encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                ts_str = row.get('Datetime') or row.get('Price') or row.get('')
                o = float(row.get('Open') or row.get('Open GC=F') or 0)
                h = float(row.get('High') or row.get('High GC=F') or 0)
                l = float(row.get('Low')  or row.get('Low GC=F')  or 0)
                c = float(row.get('Close') or row.get('Close GC=F') or 0)

                for fmt in ('%Y-%m-%d %H:%M:%S%z', '%Y-%m-%d %H:%M:%S',
                            '%Y-%m-%dT%H:%M:%S%z'):
                    try:
                        dt = datetime.strptime(ts_str[:25], fmt)
                        break
                    except Exception:
                        continue
                else:
                    continue

                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                else:
                    dt = dt.astimezone(timezone.utc)

                if o <= 0 or h <= 0 or l <= 0 or c <= 0:
                    continue

                candles.append({'dt': dt, 'open': o, 'high': h, 'low': l, 'close': c})
            except Exception:
                pass

    candles.sort(key=lambda x: x['dt'])

    # Remove extreme single-bar spikes (data errors, not tradable)
    normal = [c for c in candles if c['high'] - c['low'] <= 10.0]
    removed = len(candles) - len(normal)
    if removed:
        print(f"  [data] Removed {removed} extreme bars (single-bar range > 10 USD)")

    # Mark session gaps (bar-to-bar time > MAX_BAR_GAP_MIN)
    gap_dt = timedelta(minutes=MAX_BAR_GAP_MIN)
    for i in range(len(normal)):
        if i == 0:
            normal[i]['gap'] = True
        else:
            diff = normal[i]['dt'] - normal[i-1]['dt']
            normal[i]['gap'] = diff > gap_dt

    gaps = sum(1 for c in normal if c['gap'])
    print(f"  [data] {gaps} session-break gaps detected (bars > {MAX_BAR_GAP_MIN} min apart)")
    return normal


# ---- Trade record ------------------------------------------------------------

@dataclass
class Trade:
    direction:  str
    entry:      float
    initial_sl: float
    current_sl: float
    peak:       float
    trailing:   bool  = False
    bars_held:  int   = 0
    exit_price: float = 0.0
    reason:     str   = ''
    gross_pnl:  float = 0.0
    net_pnl:    float = 0.0
    entry_bar:  int   = 0
    entry_dt:   str   = ''
    hour_utc:   int   = 0


# ---- State machine -----------------------------------------------------------

def simulate(candles, session_filter=False, min_range_filter=False, label=''):
    trades      = []
    state       = 'WAITING'
    trade: Optional[Trade] = None
    buy_stop    = 0.0
    sell_stop   = 0.0
    pending_bar = -999

    def donchian(i):
        lb = candles[max(0, i - MIDPOINT_BARS):i]
        if len(lb) < 2:
            return None, None
        hi = max(c['high'] for c in lb)
        lo = min(c['low']  for c in lb)
        return (hi + lo) / 2.0, hi - lo

    def close_trade(t, exit_p, reason):
        t.exit_price = exit_p
        t.reason     = reason
        sign         = 1.0 if t.direction == 'BUY' else -1.0
        t.gross_pnl  = (exit_p - t.entry) * sign * PNL_PER_USD
        t.net_pnl    = t.gross_pnl - FEE
        trades.append(t)

    for i, bar in enumerate(candles):
        if i < MIDPOINT_BARS:
            continue

        dt = bar['dt']
        o, h, l, c = bar['open'], bar['high'], bar['low'], bar['close']
        is_gap = bar.get('gap', False)

        # -- Session gap: close open trade at bar open (simulates overnight fill)
        if is_gap and state == 'ACTIVE' and trade:
            close_trade(trade, o, 'GAP')
            trade = None; state = 'WAITING'
        elif is_gap and state == 'PENDING':
            # OCO expired over the gap
            state = 'WAITING'
            buy_stop = sell_stop = 0.0

        # -- Manage active trade -----------------------------------------------
        if state == 'ACTIVE' and trade:
            trade.bars_held += 1

            if trade.direction == 'BUY':
                # Initial SL check
                if l <= trade.current_sl and not trade.trailing:
                    close_trade(trade, trade.current_sl, 'SL')
                    trade = None; state = 'WAITING'
                else:
                    # Update peak with bar high
                    if h > trade.peak:
                        trade.peak = h
                    # Ratchet trail SL
                    if trade.peak - trade.entry >= TRAIL_ACT:
                        cand = round(trade.peak - TRAIL_DIST, 2)
                        if cand > trade.current_sl:
                            trade.current_sl = cand
                            trade.trailing   = True
                    # Check trail SL
                    if trade.trailing and l <= trade.current_sl:
                        close_trade(trade, trade.current_sl, 'TRAIL')
                        trade = None; state = 'WAITING'
            else:  # SELL
                if h >= trade.current_sl and not trade.trailing:
                    close_trade(trade, trade.current_sl, 'SL')
                    trade = None; state = 'WAITING'
                else:
                    if l < trade.peak:
                        trade.peak = l
                    if trade.entry - trade.peak >= TRAIL_ACT:
                        cand = round(trade.peak + TRAIL_DIST, 2)
                        if cand < trade.current_sl:
                            trade.current_sl = cand
                            trade.trailing   = True
                    if trade.trailing and h >= trade.current_sl:
                        close_trade(trade, trade.current_sl, 'TRAIL')
                        trade = None; state = 'WAITING'

            if state == 'ACTIVE' and trade and trade.bars_held >= MAX_HOLD_BARS:
                close_trade(trade, c, 'TIMEOUT')
                trade = None; state = 'WAITING'

            if state == 'ACTIVE':
                continue

        # -- Check pending trigger (trigger before expiry) ---------------------
        if state == 'PENDING':
            triggered = None
            if h >= buy_stop and l > sell_stop:
                triggered = 'BUY'
            elif l <= sell_stop and h < buy_stop:
                triggered = 'SELL'
            elif h >= buy_stop and l <= sell_stop:
                triggered = 'BUY' if c >= (buy_stop + sell_stop) / 2 else 'SELL'

            if triggered:
                entry  = buy_stop if triggered == 'BUY' else sell_stop
                sl_p   = round(entry - INITIAL_SL, 2) if triggered == 'BUY' \
                         else round(entry + INITIAL_SL, 2)
                trade  = Trade(
                    direction  = triggered,
                    entry      = entry,
                    initial_sl = sl_p,
                    current_sl = sl_p,
                    peak       = entry,
                    entry_bar  = i,
                    entry_dt   = dt.strftime('%Y-%m-%d %H:%M'),
                    hour_utc   = dt.hour,
                )
                state     = 'ACTIVE'
                buy_stop  = sell_stop = 0.0
                continue

            if (i - pending_bar) >= PENDING_EXPIRY:
                state     = 'WAITING'
                buy_stop  = sell_stop = 0.0

        # -- Arm OCO -----------------------------------------------------------
        if state == 'WAITING':
            if session_filter and not (SESSION_START <= dt.hour < SESSION_END):
                continue

            mid, rng = donchian(i)
            if mid is None:
                continue

            if min_range_filter and rng < MIN_RANGE_USD:
                continue

            buy_stop    = round(mid + DISTANCE, 2)
            sell_stop   = round(mid - DISTANCE, 2)
            state       = 'PENDING'
            pending_bar = i

    if state == 'ACTIVE' and trade:
        close_trade(trade, candles[-1]['close'], 'EOD')

    # ---- Stats ---------------------------------------------------------------
    if not trades:
        return dict(label=label, trades=0, wins=0, losses=0, win_rate=0.0,
                    total_net=0.0, profit_factor=None, avg_net=0.0,
                    max_win=0.0, max_loss=0.0, by_reason={}, trade_list=[],
                    balance_curve=[STARTING_BALANCE], max_drawdown=0.0,
                    final_balance=STARTING_BALANCE)

    wins      = [t for t in trades if t.net_pnl > 0]
    losses    = [t for t in trades if t.net_pnl <= 0]
    gross_win = sum(t.gross_pnl for t in wins)
    gross_los = sum(abs(t.gross_pnl) for t in losses)
    by_reason = {}
    for t in trades:
        by_reason.setdefault(t.reason, []).append(t.net_pnl)

    # Running balance curve
    bal = STARTING_BALANCE
    curve = [bal]
    for t in trades:
        bal += t.net_pnl
        curve.append(round(bal, 4))

    # Drawdown
    peak_bal = STARTING_BALANCE
    max_dd   = 0.0
    for b in curve:
        if b > peak_bal:
            peak_bal = b
        dd = peak_bal - b
        if dd > max_dd:
            max_dd = dd

    return dict(
        label         = label,
        trades        = len(trades),
        wins          = len(wins),
        losses        = len(losses),
        win_rate      = round(len(wins) / len(trades) * 100, 1),
        total_net     = round(sum(t.net_pnl for t in trades), 4),
        profit_factor = round(gross_win / gross_los, 2) if gross_los else None,
        avg_net       = round(sum(t.net_pnl for t in trades) / len(trades), 4),
        max_win       = round(max(t.net_pnl for t in trades), 4),
        max_loss      = round(min(t.net_pnl for t in trades), 4),
        max_drawdown  = round(max_dd, 4),
        final_balance = round(curve[-1], 4),
        by_reason     = {k: (len(v), round(sum(v), 4)) for k, v in by_reason.items()},
        trade_list    = trades,
        balance_curve = curve,
    )


# ---- Report ------------------------------------------------------------------

def main():
    print("Loading real gold futures data (GC=F, 5-min, 60 days)...")
    candles = load_candles('analysis/xauusd_5m_real.csv')
    print(f"  {len(candles)} clean M5 bars")
    print(f"  {candles[0]['dt'].strftime('%Y-%m-%d')}  to  {candles[-1]['dt'].strftime('%Y-%m-%d')}")
    print(f"  Price range: ${min(c['low'] for c in candles):.2f}  --  ${max(c['high'] for c in candles):.2f}")
    print(f"  MIN_RANGE filter: {MIN_RANGE_USD/PIP:.0f} pips = ${MIN_RANGE_USD:.2f} USD")
    print()

    variants = [
        simulate(candles, False, False, '1. Baseline (no filter)'),
        simulate(candles, True,  False, '2. Session only (13-17 UTC)'),
        simulate(candles, False, True,  f'3. Min range only (>={MIN_RANGE_USD/PIP:.0f}pip)'),
        simulate(candles, True,  True,  '4. Combined (session+range)'),
    ]

    # ---- Summary table -------------------------------------------------------
    print("=" * 88)
    print(f"{'Strategy':<35} {'Trades':>6} {'WR%':>5} {'Net$':>8} {'PF':>6} {'Avg$':>8} {'MaxDD$':>7} {'Bal$':>8}")
    print("-" * 88)
    for r in variants:
        pf = f"{r['profit_factor']:.2f}" if r['profit_factor'] else '  N/A'
        print(f"{r['label']:<35} {r['trades']:>6} {r['win_rate']:>5.1f} "
              f"{r['total_net']:>+8.4f} {pf:>6} {r['avg_net']:>+8.4f} "
              f"{r['max_drawdown']:>7.4f} {r['final_balance']:>8.4f}")
    print("=" * 88)
    print()

    # ---- Detailed per variant ------------------------------------------------
    for r in variants:
        print(f"--- {r['label']} ---")
        print(f"  Trades: {r['trades']}  |  Wins: {r['wins']}  |  Losses: {r['losses']}  |  WR: {r['win_rate']}%")
        print(f"  Net P&L: ${r['total_net']:+.4f}  |  Final balance: ${r['final_balance']:.4f}")
        print(f"  Avg/trade: ${r['avg_net']:+.4f}  (need >{FEE/PNL_PER_USD:.1f} pips = ${FEE:.4f} fee to break even)")
        print(f"  Best: ${r['max_win']:+.4f}  |  Worst: ${r['max_loss']:+.4f}  |  Max drawdown: ${r['max_drawdown']:.4f}")
        if r['by_reason']:
            for reason, (cnt, net) in sorted(r['by_reason'].items()):
                avg = net / cnt
                print(f"    {reason:<8}: {cnt:>4} trades  net ${net:>+8.4f}  avg ${avg:>+7.4f}/trade")
        if r['trade_list']:
            print(f"  Best 5:")
            for t in sorted(r['trade_list'], key=lambda x: x.net_pnl, reverse=True)[:5]:
                move = abs(t.exit_price - t.entry) / PIP
                print(f"    {t.direction} {t.entry:.2f}->{t.exit_price:.2f} "
                      f"{move:5.1f}pip  {t.reason:<8}  ${t.net_pnl:+.4f}  ({t.bars_held}bars) {t.entry_dt}")
            print(f"  Worst 5:")
            for t in sorted(r['trade_list'], key=lambda x: x.net_pnl)[:5]:
                move = abs(t.exit_price - t.entry) / PIP
                print(f"    {t.direction} {t.entry:.2f}->{t.exit_price:.2f} "
                      f"{move:5.1f}pip  {t.reason:<8}  ${t.net_pnl:+.4f}  ({t.bars_held}bars) {t.entry_dt}")
        print()

    # ---- Hour breakdown on baseline ------------------------------------------
    print("--- Baseline P&L by UTC hour (all 60 days) ---")
    hour_data = {}
    for t in variants[0]['trade_list']:
        h = t.hour_utc
        hour_data.setdefault(h, []).append(t.net_pnl)

    total_session = 0.0
    total_outside = 0.0
    for h in sorted(hour_data):
        nets  = hour_data[h]
        total = sum(nets)
        win_c = sum(1 for n in nets if n > 0)
        sess  = '<-- SESSION' if SESSION_START <= h < SESSION_END else ''
        bar_w = min(int(abs(total) * 2), 25)
        bar   = '+' * bar_w if total > 0 else '-' * bar_w
        print(f"  {h:02d}:00  {len(nets):>4}tr  WR:{win_c*100//len(nets):>3}%  "
              f"net ${total:>+8.4f}  {bar:<25} {sess}")
        if SESSION_START <= h < SESSION_END:
            total_session += total
        else:
            total_outside += total

    print(f"\n  SESSION (13-17 UTC) net: ${total_session:+.4f}")
    print(f"  OUTSIDE session net:     ${total_outside:+.4f}")

    # ---- Direction breakdown -------------------------------------------------
    print("\n--- Baseline: BUY vs SELL ---")
    buy_trades  = [t for t in variants[0]['trade_list'] if t.direction == 'BUY']
    sell_trades = [t for t in variants[0]['trade_list'] if t.direction == 'SELL']
    for grp, name in [(buy_trades, 'BUY'), (sell_trades, 'SELL')]:
        if grp:
            w = sum(1 for t in grp if t.net_pnl > 0)
            net = sum(t.net_pnl for t in grp)
            print(f"  {name}: {len(grp)} trades  WR:{w*100//len(grp)}%  net ${net:+.4f}")

    # ---- GAP trade analysis -------------------------------------------------
    print("\n--- Gap trades in baseline (overnight/session fills) ---")
    gap_trades = [t for t in variants[0]['trade_list'] if t.reason == 'GAP']
    if gap_trades:
        gw = sum(1 for t in gap_trades if t.net_pnl > 0)
        gnet = sum(t.net_pnl for t in gap_trades)
        print(f"  Count: {len(gap_trades)}  WR: {gw*100//len(gap_trades)}%  Net: ${gnet:+.4f}")
        print(f"  These simulate bot still open when session break occurs (overnight / weekend)")
        non_gap_net = sum(t.net_pnl for t in variants[0]['trade_list'] if t.reason != 'GAP')
        print(f"  Non-gap trades net: ${non_gap_net:+.4f}  (intraday-only baseline)")
    else:
        print("  None")

    # ---- Final verdict -------------------------------------------------------
    print()
    print("=" * 60)
    print("VERDICT")
    print("=" * 60)
    b = variants[0]
    s = variants[1]
    r = variants[2]
    cb = variants[3]
    non_gap_net = sum(t.net_pnl for t in b['trade_list'] if t.reason != 'GAP')
    gap_net     = sum(t.net_pnl for t in b['trade_list'] if t.reason == 'GAP')
    gap_count   = sum(1 for t in b['trade_list'] if t.reason == 'GAP')
    print(f"  Break-even pips needed:  {FEE/PNL_PER_USD:.1f} pips per trade")
    print(f"  Baseline TOTAL net:      ${b['total_net']:+.4f}")
    print(f"    -- of which gap P&L:   ${gap_net:+.4f}  ({gap_count} gap trades)")
    print(f"    -- intraday-only net:   ${non_gap_net:+.4f}")
    print(f"  Session filter net:      ${s['total_net']:+.4f}")
    print(f"  Min range net:           ${r['total_net']:+.4f}")
    print(f"  Combined net:            ${cb['total_net']:+.4f}")
    print()
    print(f"  INTRADAY profitable?     {'YES' if non_gap_net > 0 else 'NO'}")
    print(f"  Session filter helps?    {'YES' if s['total_net'] > non_gap_net else 'NO'} "
          f"(session=${s['total_net']:+.4f} vs intraday=${non_gap_net:+.4f})")
    print(f"  Min range filter works?  {'YES (filtering)' if r['trades'] < b['trades'] else 'NO (never triggered)'}")
    print()
    print("  DATA CAVEATS:")
    print("  - GC=F from Yahoo Finance is continuous futures (contract rolls may cause gaps)")
    print("  - Sep-Dec 2026 gold had a large downtrend ($4350->$3470) = strategy-favourable")
    print("  - Slippage NOT modeled (live fills will be worse)")
    print("  - Trail SL is software-managed; overnight gaps are closed at bar open")
    print()


if __name__ == '__main__':
    main()
