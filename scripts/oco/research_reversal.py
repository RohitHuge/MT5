"""Quick reversal and held-time analysis."""
import pandas as pd
import numpy as np

epoch = pd.Timestamp("1970-01-01", tz="UTC")
PIP = 0.10
USD_PP = 0.05 * 100 * PIP  # $0.50

trades = pd.read_csv(r"E:\PROJECTS\MT5\analysis\ticks\live_trades_1203.csv")
for col, dst in [("opened_at","opened_t"),("closed_at","closed_t")]:
    dt = pd.to_datetime(trades[col], format="mixed", utc=True) - pd.Timedelta(hours=2)
    trades[dst] = ((dt - epoch).dt.total_seconds()).astype(np.int64)
trades["held"] = trades["closed_t"] - trades["opened_t"]

ticks = pd.read_csv(r"E:\PROJECTS\MT5\analysis\ticks\XAUUSD_2026-12-03.csv")
ticks["ts_dt"] = pd.to_datetime(ticks["ts"], format="mixed", utc=True)
t_arr   = ((ticks["ts_dt"] - epoch).dt.total_seconds()).astype(np.int64).to_numpy()
bid_arr = ticks["bid"].to_numpy()
ask_arr = ticks["ask"].to_numpy()

losses = trades[trades.profit < 0]
wins   = trades[trades.profit > 0]

print("=== HELD TIME: how many losses close before each horizon ===")
print(f"Losses held < 2s (un-saveable by any 2s exit): {(losses.held < 2).sum()} ({100*(losses.held<2).mean():.0f}%)")
print(f"Losses held < 3s: {(losses.held < 3).sum()} ({100*(losses.held<3).mean():.0f}%)")
print(f"Losses held < 5s: {(losses.held < 5).sum()} ({100*(losses.held<5).mean():.0f}%)")
print(f"Losses held >= 5s: {(losses.held >= 5).sum()} ({100*(losses.held>=5).mean():.0f}%)")

# ── for each loss lasting >= 2s: what is P&L at T=2s exactly? ─────────────
print()
print("=== QUICK REVERSAL EXIT at T=2s: P&L snapshot for losses ===")
pnl_loss_2s = []
for _, row in losses[losses.held >= 2].iterrows():
    ot  = int(row["opened_t"])
    ct  = int(row["closed_t"])
    is_buy = row["direction"] == "BUY"
    entry  = float(row["entry"])
    idx = np.searchsorted(t_arr, ot + 2, side="left")
    if idx >= len(t_arr) or t_arr[idx] > ct - 1:
        continue
    pp = ((bid_arr[idx] - entry) / PIP) if is_buy else ((entry - ask_arr[idx]) / PIP)
    pnl_loss_2s.append({"pp": pp, "final": row["profit"]})

df_l2 = pd.DataFrame(pnl_loss_2s)
print(f"Losses held>=2s with valid T=2s tick: {len(df_l2)}")
print(f"P&L at T=2s (pips): median={df_l2.pp.median():.1f}  mean={df_l2.pp.mean():.1f}  min={df_l2.pp.min():.1f}  max={df_l2.pp.max():.1f}")
print(f"  < 0 pips at T=2s: {(df_l2.pp < 0).sum()} ({100*(df_l2.pp < 0).mean():.0f}%)")
print(f"  < -3 pips:        {(df_l2.pp < -3).sum()} ({100*(df_l2.pp < -3).mean():.0f}%)")
print(f"  < -5 pips:        {(df_l2.pp < -5).sum()} ({100*(df_l2.pp < -5).mean():.0f}%)")
print(f"  > 0 pips (recovering!): {(df_l2.pp > 0).sum()} ({100*(df_l2.pp > 0).mean():.0f}%)")
print()
# For those in loss at T=2s, what saving if we exit there?
neg = df_l2[df_l2.pp < 0]
print(f"Losses at negative P&L at T=2s: {len(neg)}")
if len(neg):
    avg_save = 5.0 + neg.pp.mean() * USD_PP
    print(f"  avg P&L at T=2s: {neg.pp.mean():.1f} pips = ${neg.pp.mean()*USD_PP:.2f}")
    print(f"  avg saving vs full stop: ${avg_save:.2f} per trade")
    print(f"  total saving (all {len(neg)}): ${avg_save * len(neg):.2f}")

# ── winners at T=2s ──────────────────────────────────────────────────────
print()
print("=== QUICK REVERSAL EXIT at T=2s: impact on winners ===")
pnl_win_2s = []
for _, row in wins[wins.held >= 2].iterrows():
    ot  = int(row["opened_t"])
    ct  = int(row["closed_t"])
    is_buy = row["direction"] == "BUY"
    entry  = float(row["entry"])
    idx = np.searchsorted(t_arr, ot + 2, side="left")
    if idx >= len(t_arr) or t_arr[idx] >= ct:
        continue
    pp = ((bid_arr[idx] - entry) / PIP) if is_buy else ((entry - ask_arr[idx]) / PIP)
    pnl_win_2s.append({"pp": pp, "final": row["profit"]})

df_w2 = pd.DataFrame(pnl_win_2s)
print(f"Winners held>=2s with valid T=2s tick: {len(df_w2)}")
print(f"P&L at T=2s (pips): median={df_w2.pp.median():.1f}  mean={df_w2.pp.mean():.1f}  min={df_w2.pp.min():.1f}  max={df_w2.pp.max():.1f}")
print(f"  < 0 pips (temporarily losing): {(df_w2.pp < 0).sum()} ({100*(df_w2.pp < 0).mean():.0f}%)")
print(f"  < -3 pips:                     {(df_w2.pp < -3).sum()} ({100*(df_w2.pp < -3).mean():.0f}%)")
neg_w = df_w2[df_w2.pp < 0]
if len(neg_w):
    print(f"  Among winners neg at T=2s: avg final profit = ${neg_w.final.mean():.2f}")
print()
# Net impact of "exit if pp < -3 at T=2s"
for thresh_pips in [2, 3, 5, 7]:
    l_saves = df_l2[df_l2.pp < -thresh_pips]
    w_kills = df_w2[df_w2.pp < -thresh_pips]
    if len(l_saves) == 0 and len(w_kills) == 0:
        continue
    l_save_usd = sum(5.0 + row.pp * USD_PP for _, row in l_saves.iterrows())
    w_kill_usd = sum(row.final + abs(row.pp) * USD_PP for _, row in w_kills.iterrows())
    net = l_save_usd - w_kill_usd
    print(f"  Thresh -{ thresh_pips} pips @ T=2s: save {len(l_saves)} losses (${l_save_usd:.2f}), kill {len(w_kills)} winners (${w_kill_usd:.2f}), net=${net:+.2f}")

# ── additional: wider distance analysis (theoretical) ─────────────────────
print()
print("=== WIDER DISTANCE: theoretical impact ===")
print("If distance = 20 pips ($2.00), a noise spike must move $2 to fill.")
print("Assumption: fills scale linearly with distance (fewer but bigger moves fill).")
print("No tick data to simulate this directly — would need replay with new distance.")
print()
print("From the data: tick rate ~6/sec, spread ~$0.22.")
print("At distance=10 ($1.00): any $1 move fills. Very common.")
print("At distance=20 ($2.00): needs $2 move in one direction. Much rarer.")
print("At distance=30 ($3.00): needs $3 move. Even rarer.")
print()
print("Nov sweep context (from handoff): sl70-act20-tr55 had 50 trades in 1 day vs 715")
print("at sl10-act2-tr20. That is 14x fewer trades — consistent with wider distance")
print("requiring larger moves to fill. Fewer fills = fewer noise spike losses.")
print()
print("Key tradeoff: wider distance = fewer trades = statistical variance increases.")
print("Need more days of data to judge whether win rate holds at wider distance.")

# ── 05:00 UTC deep-dive: why is it the worst hour? ────────────────────────
print()
print("=== 05:00 UTC HOUR ANALYSIS (worst hour: 59.4% WR, net -$32.40) ===")
trades["hour"] = pd.to_datetime(trades["opened_t"], unit="s", utc=True).dt.hour
h05 = trades[trades.hour == 5]
h05_loss = h05[h05.profit < 0]
h05_win  = h05[h05.profit > 0]
print(f"Trades: {len(h05)}  WR: {100*len(h05_win)/len(h05):.1f}%  net: ${h05.profit.sum():+.2f}")
print(f"Win avg: ${h05_win.profit.mean():.2f}  Loss avg: ${h05_loss.profit.mean():.2f}")
print(f"Break-even WR for this hour: {abs(h05_loss.profit.mean())/(abs(h05_loss.profit.mean())+h05_win.profit.mean())*100:.1f}%")
print(f"=> At 59.4% WR vs 69.7% break-even: consistently unprofitable this hour")
print()
print("05:00 UTC = 07:00 broker = between London open (08:00 broker) and pre-open chop.")
print("This is a known low-liquidity / directionless period on XAUUSD.")
