"""Research: tighter SL, quick-reversal exit, spread filter, break-even stop."""
import pandas as pd
import numpy as np

epoch = pd.Timestamp("1970-01-01", tz="UTC")

def to_unix(series):
    return ((series - epoch).dt.total_seconds()).astype(np.int64)

PIP = 0.10
LOTS = 0.05
LOT_OZ = 100.0
USD_PER_PIP = PIP * LOTS * LOT_OZ   # $0.50 per pip

# ── load ───────────────────────────────────────────────────────────────────
trades = pd.read_csv(r"E:\PROJECTS\MT5\analysis\ticks\live_trades_1203.csv")
for col, dst in [("opened_at","opened_t"),("closed_at","closed_t")]:
    dt = pd.to_datetime(trades[col], format="mixed", utc=True) - pd.Timedelta(hours=2)
    trades[dst] = to_unix(dt)

ticks = pd.read_csv(r"E:\PROJECTS\MT5\analysis\ticks\XAUUSD_2026-12-03.csv")
ticks["ts_dt"] = pd.to_datetime(ticks["ts"], format="mixed", utc=True)
t_arr   = to_unix(ticks["ts_dt"]).to_numpy()
bid_arr = ticks["bid"].to_numpy()
ask_arr = ticks["ask"].to_numpy()

# ── per-trade tick metrics (adverse & spread at fill) ──────────────────────
rows = []
for _, row in trades.iterrows():
    ot  = int(row["opened_t"])
    ct  = int(row["closed_t"])
    is_buy = row["direction"] == "BUY"
    entry  = float(row["entry"])
    profit = float(row["profit"])
    is_loss = profit < 0
    held = ct - ot

    ei = np.searchsorted(t_arr, ot, side="left")
    # spread at or just after fill
    spread_at_entry = (ask_arr[ei] - bid_arr[ei]) / PIP if ei < len(t_arr) else np.nan

    # measure adverse excursion at 1s, 2s, 3s, 5s snapshots
    snaps = {}
    for secs in [1, 2, 3, 5, 10]:
        idx = np.searchsorted(t_arr, ot + secs, side="left")
        if idx >= len(t_arr) or t_arr[idx] > ct:
            # trade already closed before this snapshot
            snaps[secs] = None
            continue
        if is_buy:
            pp = (bid_arr[idx] - entry) / PIP
        else:
            pp = (entry - ask_arr[idx]) / PIP
        snaps[secs] = pp

    # max adverse in first 5s window
    ei5 = np.searchsorted(t_arr, min(ct, ot + 5), side="right")
    if ei5 > ei:
        pos_b = bid_arr[ei:ei5]
        pos_a = ask_arr[ei:ei5]
        if is_buy:
            max_adv_5s = max(0.0, (entry - pos_b.min()) / PIP)
        else:
            max_adv_5s = max(0.0, (pos_a.max() - entry) / PIP)
    else:
        max_adv_5s = np.nan

    rows.append(dict(
        direction=row["direction"], entry=entry, profit=profit,
        is_loss=is_loss, held=held, spread_pips=spread_at_entry,
        max_adv_5s=max_adv_5s,
        snap_1s=snaps[1], snap_2s=snaps[2], snap_3s=snaps[3],
        snap_5s=snaps[5], snap_10s=snaps[10],
    ))

df = pd.DataFrame(rows)
wins  = df[~df["is_loss"]]
losses = df[df["is_loss"]]

# ═══════════════════════════════════════════════════════════════════════════
print("=" * 70)
print("B. TIGHTER INITIAL SL SIMULATION")
print("=" * 70)
print(f"Baseline: {len(losses)} losses x $5.00 = ${len(losses)*5:.2f} total loss paid")
print(f"         {len(wins)} winners, avg ${wins.profit.mean():.2f}, total ${wins.profit.sum():.2f}")
print()
print("Metric: max adverse excursion in first 5 seconds after fill.")
print("WARNING: 1-second trade timestamps mean entry-idx may include")
print("pre-fill ticks. Numbers are APPROXIMATE – treat as directional only.")
print()

w_adv = wins["max_adv_5s"].dropna()
l_adv = losses["max_adv_5s"].dropna()
print(f"{'Percentile':>12}  {'Winner 5s MAE':>14}  {'Loser 5s MAE':>13}")
for p in [10, 25, 50, 75, 90, 95]:
    print(f"  p{p:<9}  {w_adv.quantile(p/100):>14.1f}  {l_adv.quantile(p/100):>13.1f}")

print()
print(f"  SL (pips)  SL ($)  Wins newly stopped  Saves/trade ($)  Net delta ($)")
for sl_pips in [5, 6, 7, 8, 9]:
    sl_usd = sl_pips * USD_PER_PIP
    saving_per_loss = (10.0 - sl_pips) * USD_PER_PIP
    wins_killed_mask = wins["max_adv_5s"].dropna() > sl_pips
    n_wk = wins_killed_mask.sum()
    killed_profit_lost = wins.dropna(subset=["max_adv_5s"]).loc[wins["max_adv_5s"].dropna().values > sl_pips, "profit"].sum()
    gross_savings = len(losses) * saving_per_loss
    # cost = profit we'd have made from killed winners + SL loss we now take on them
    gross_cost = killed_profit_lost + n_wk * sl_usd
    net = gross_savings - gross_cost
    print(f"  {sl_pips:>9}  ${sl_usd:.2f}   {n_wk:>18}  ${saving_per_loss:>14.2f}  ${net:>+10.2f}  ({n_wk} winners killed)")

# ═══════════════════════════════════════════════════════════════════════════
print()
print("=" * 70)
print("C. QUICK REVERSAL EXIT (snapshot at 1s / 2s / 3s after fill)")
print("=" * 70)
print("If profit_pips < -X at snapshot, exit at market instead of waiting for SL.")
print()

for snap_col, label in [("snap_1s","@1s"), ("snap_2s","@2s"), ("snap_3s","@3s")]:
    losses_snap = losses[snap_col].dropna()
    wins_snap   = wins[snap_col].dropna()
    print(f"  Snapshot {label} profit_pips distribution:")
    print(f"    Losses: n={len(losses_snap)}  median={losses_snap.median():.1f}  p25={losses_snap.quantile(.25):.1f}  p75={losses_snap.quantile(.75):.1f}")
    print(f"    Winners: n={len(wins_snap)} median={wins_snap.median():.1f}  p25={wins_snap.quantile(.25):.1f}  p75={wins_snap.quantile(.75):.1f}")
    print()

print("Quick-exit threshold test: exit if profit_pips < -X at T=2s")
print(f"  {'Thresh(pips)':>12}  {'Losses saved':>12}  {'$ saved':>8}  {'Wins killed':>11}  {'$ cost':>8}  {'Net':>10}")
for thresh in [1, 2, 3, 4, 5]:
    # losses where snap_2s < -thresh → would exit at ~snap_2s price
    l_exit = losses.dropna(subset=["snap_2s"])
    l_saved_mask = l_exit["snap_2s"] < -thresh
    n_l_saved = l_saved_mask.sum()
    # save = (5.00 - exit_loss) for each; exit_loss ≈ thresh * USD_PER_PIP (approximate)
    l_exit_pnl = l_exit.loc[l_saved_mask, "snap_2s"] * USD_PER_PIP  # negative
    dollar_saved = n_l_saved * 5.0 + l_exit_pnl.sum()  # 5.00 - |exit_pnl|

    w_exit = wins.dropna(subset=["snap_2s"])
    w_killed_mask = w_exit["snap_2s"] < -thresh
    n_w_killed = w_killed_mask.sum()
    w_exit_pnl = w_exit.loc[w_killed_mask, "snap_2s"] * USD_PER_PIP
    w_profit_lost = w_exit.loc[w_killed_mask, "profit"].sum()
    dollar_cost = w_profit_lost - w_exit_pnl.sum()  # profit lost + exit loss taken

    net = dollar_saved - dollar_cost
    print(f"  {thresh:>12}  {n_l_saved:>12}  ${dollar_saved:>7.2f}  {n_w_killed:>11}  ${dollar_cost:>7.2f}  ${net:>+9.2f}")

# ═══════════════════════════════════════════════════════════════════════════
print()
print("=" * 70)
print("D. BREAK-EVEN STOP ANALYSIS")
print("=" * 70)
print("Question: how many losses went > 0 profit before hitting the SL?")
print("(Trail activation already at 2 pips; this tests if any losses even touched +2)")
print()

# For each loss: scan ticks from entry to close, check max favorable
loss_mfe_rows = []
for _, row in trades[trades.profit < 0].iterrows():
    ot = int(row["opened_t"])
    ct = int(row["closed_t"])
    is_buy = row["direction"] == "BUY"
    entry = float(row["entry"])

    ei = np.searchsorted(t_arr, ot, side="left")
    ci = np.searchsorted(t_arr, ct, side="right")

    if ci <= ei:
        loss_mfe_rows.append({"max_fav": np.nan})
        continue

    pos_b = bid_arr[ei:ci]
    pos_a = ask_arr[ei:ci]

    if is_buy:
        mfe = max(0.0, (pos_b.max() - entry) / PIP)
    else:
        mfe = max(0.0, (entry - pos_a.min()) / PIP)

    loss_mfe_rows.append({"max_fav": mfe})

loss_mfe = pd.DataFrame(loss_mfe_rows)["max_fav"].dropna()
print(f"  Losses where MFE > 0 pips (went favorable at all):  {(loss_mfe > 0).sum()} / {len(loss_mfe)}")
print(f"  Losses where MFE > 1 pip:  {(loss_mfe > 1).sum()}")
print(f"  Losses where MFE > 2 pips (trail_activation threshold):  {(loss_mfe > 2).sum()}")
print(f"  Losses where MFE > 3 pips:  {(loss_mfe > 3).sum()}")
print()
print(f"  MFE distribution for losses:")
print(f"    median={loss_mfe.median():.1f}  mean={loss_mfe.mean():.1f}  p75={loss_mfe.quantile(.75):.1f}  p90={loss_mfe.quantile(.9):.1f}")
print()
print("NOTE: MFE values include pre-fill ticks (1s resolution). Treat as upper bound.")
print("If MFE > 2 pips, the trail should theoretically have armed. If that count is")
print("very low, it confirms losses never go favorable — no BE-stop opportunity.")

# ═══════════════════════════════════════════════════════════════════════════
print()
print("=" * 70)
print("E. SPREAD FILTER")
print("=" * 70)
print("Spread at fill time (ask - bid, in pips):")
print()

w_spread = wins["spread_pips"].dropna()
l_spread = losses["spread_pips"].dropna()
print(f"  {'Stat':>10}   Winners   Losses")
for stat, fn in [("min",lambda s:s.min()),("p25",lambda s:s.quantile(.25)),
                 ("median",lambda s:s.median()),("p75",lambda s:s.quantile(.75)),
                 ("p90",lambda s:s.quantile(.9)),("max",lambda s:s.max())]:
    print(f"  {stat:>10}   {fn(w_spread):>7.1f}   {fn(l_spread):>6.1f}")

print()
print("  Spread threshold filter (skip cycle if spread >= threshold):")
print(f"  {'Thresh':>8}  {'Losses blk':>10}  {'$ saved':>8}  {'Wins blk':>9}  {'$ cost':>8}  {'Net':>9}  {'Kill%':>7}")
for thresh_pips in [3, 4, 5, 6, 8, 10]:
    # Note: max_spread config is already 40 points = 4 pips in live config
    lb = (l_spread >= thresh_pips).sum()
    l_usd = lb * 5.0
    wb = (w_spread >= thresh_pips).sum()
    w_usd = wins.dropna(subset=["spread_pips"]).loc[wins["spread_pips"].dropna().values >= thresh_pips, "profit"].sum()
    net = l_usd - w_usd
    kp = 100 * wb / max(1, len(w_spread))
    print(f"  {thresh_pips:>8}  {lb:>10}  ${l_usd:>7.2f}  {wb:>9}  ${w_usd:>7.2f}  ${net:>+8.2f}  {kp:>6.1f}%")

# ═══════════════════════════════════════════════════════════════════════════
print()
print("=" * 70)
print("F. SWEEP DATA RECONSTRUCTION (sl70-act20-tr55 from Nov OOS)")
print("=" * 70)
# From handoff: sl70 act20 tr55 → sl70 pips, trail_activation 20 pips, trail_distance 55 pips
# Tester uses 0.01 lots
lots_test = 0.01
usd_pip_test = PIP * lots_test * LOT_OZ  # $0.10 per pip at 0.01 lots
sl_pips_test = 70
act_pips_test = 20
tr_pips_test = 55
loss_per_stop = sl_pips_test * usd_pip_test
min_win = act_pips_test * usd_pip_test  # minimum profit at trail activation
print(f"  Config: sl={sl_pips_test} pips, act={act_pips_test} pips, trail_dist={tr_pips_test} pips  (0.01 lots)")
print(f"  Max loss per stop:  ${loss_per_stop:.2f}")
print(f"  Min win at trail activation: ${min_win:.2f}")
print(f"  Payoff at min win: ${min_win:.2f} vs ${loss_per_stop:.2f} = {min_win/loss_per_stop:.2f}:1 — UNFAVORABLE at <50% WR")
print()
print("  OOS result (from handoff): 3/4 days positive, net +16.75 over 4 days at 0.01 lots")
print(f"  Scaling to 0.05 lots (5x): ~${16.75*5:.2f} net over 4 days = ${16.75*5/4:.2f}/day")
print()
print("  Break-even win rate at sl70-act20-tr55:")
print("  Minimum win = 20 pips activation -> SL = peak-55 -> worst case win ~ 20-55= -35 pips if trail reverses?")
print("  Actually min win = profit when trail first arms then immediately hits: +20 pips favorable, trail SL = peak-55 pips")
print("  = entry + 20 - 55 = entry - 35 pips... that's a LOSS of 35 pips")
print("  So trail_distance > trail_activation means the initial trail SL is BELOW entry = still a loss possible")
print()
# More careful: trail SL = max(peak - trail_dist, initial_sl_level)
# For BUY: initial SL = entry - 70 pips
#   trail arms at profit = 20 pips -> peak = entry + 20
#   trail SL = peak - 55 = entry + 20 - 55 = entry - 35 pips
#   still a loss of 35 pips = $3.50 at 0.01 lots
#   but better than initial SL of $7.00
sl_initial = 70 * usd_pip_test
sl_trail_armed = 35 * usd_pip_test
print(f"  Actual loss if trail arms then price drops: ${sl_trail_armed:.2f} (better than initial ${sl_initial:.2f})")
print(f"  Break-even needs avg_win > avg_loss / win_rate ; complex to compute without trade list")
