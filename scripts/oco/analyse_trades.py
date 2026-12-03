"""Per-trade tick analysis — measure v2 candidate features against 354 real Dec-3 trades.

Anchors on real entries (no simulation). For each trade slices the Dec-3 tick file and
measures whether a momentum entry filter or stall exit would have helped.

Outputs:
  analysis/oco-sweeps/analyse_trades_detail.csv  — per-trade metrics
  analysis/oco-sweeps/analyse_trades_report.txt  — human-readable summary
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import pandas as pd

REPO       = Path(__file__).resolve().parents[2]
TRADES_CSV = REPO / "analysis/ticks/live_trades_1203.csv"
TICKS_CSV  = REPO / "analysis/ticks/XAUUSD_2026-12-03.csv"
OUT_CSV    = REPO / "analysis/oco-sweeps/analyse_trades_detail.csv"
OUT_RPT    = REPO / "analysis/oco-sweeps/analyse_trades_report.txt"

PIP            = 0.10    # pip_points(10) * _Point(0.01)
INITIAL_SL     = 10.0    # pips
LOTS           = 0.05
LOT_OZ         = 100.0
USD_PER_PIP    = PIP * LOTS * LOT_OZ   # $0.50 per pip
BROKER_OFFSET  = 2       # broker is UTC+2; subtract to get UTC

MOM_WINDOW_S   = 30
MOM_MIN_GRID   = [3.0, 5.0, 8.0]
MOM_CHOP_GRID  = [15.0, 20.0, 30.0]
STALL_HORIZONS = [5, 10, 20, 30, 45, 60]
STALL_PCT_GRID = [40.0, 60.0, 80.0]


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

_EPOCH = pd.Timestamp("1970-01-01", tz="UTC")


def _to_unix_s(series: pd.Series) -> np.ndarray:
    """Convert any UTC datetime Series to integer unix seconds, resolution-safe."""
    return ((series - _EPOCH).dt.total_seconds()).astype(np.int64).to_numpy()


def load_ticks() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    df = pd.read_csv(TICKS_CSV)
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="mixed")
    df = df.sort_values("ts").reset_index(drop=True)
    t   = _to_unix_s(df["ts"])
    bid = df["bid"].to_numpy(dtype=np.float64)
    ask = df["ask"].to_numpy(dtype=np.float64)
    mid = (bid + ask) / 2.0
    return t, bid, ask, mid


def load_trades() -> pd.DataFrame:
    df = pd.read_csv(TRADES_CSV)
    # broker time (UTC+2) -> UTC: subtract 2 h, then unix seconds
    for src, dst in [("opened_at", "opened_t"), ("closed_at", "closed_t")]:
        dt = pd.to_datetime(df[src], format="mixed", utc=True) - pd.Timedelta(hours=BROKER_OFFSET)
        df[dst] = _to_unix_s(dt)
    return df


# ---------------------------------------------------------------------------
# Per-trade analysis
# ---------------------------------------------------------------------------

def analyse_trade(row: pd.Series,
                  t: np.ndarray, bid: np.ndarray,
                  ask: np.ndarray, mid: np.ndarray) -> dict:
    entry    = float(row["entry"])
    is_buy   = row["direction"] == "BUY"
    opened_t = int(row["opened_t"])
    closed_t = int(row["closed_t"])
    is_loss  = float(row["profit"]) < 0

    # ---- Momentum (30 s pre-entry) ----------------------------------------
    pre_start = np.searchsorted(t, opened_t - MOM_WINDOW_S, side="left")
    entry_idx = np.searchsorted(t, opened_t, side="left")
    close_idx = np.searchsorted(t, closed_t, side="right")

    if entry_idx - pre_start >= 5:
        pre_mid   = mid[pre_start:entry_idx]
        mom_net   = (mid[min(entry_idx, len(mid)-1)] - pre_mid[0]) / PIP  # + = price up
        mom_range = (pre_mid.max() - pre_mid.min()) / PIP
    else:
        mom_net   = np.nan
        mom_range = np.nan

    # ---- MAE / MFE during position ----------------------------------------
    if close_idx > entry_idx:
        pos_bid = bid[entry_idx:close_idx]
        pos_ask = ask[entry_idx:close_idx]
        pos_t   = t[entry_idx:close_idx]
        if is_buy:
            mae_pips = max(0.0, (entry - pos_bid.min()) / PIP)
            mfe_pips = max(0.0, (pos_bid.max() - entry) / PIP)
            mae_i    = int(np.argmin(pos_bid))
            mfe_i    = int(np.argmax(pos_bid))
        else:
            mae_pips = max(0.0, (pos_ask.max() - entry) / PIP)
            mfe_pips = max(0.0, (entry - pos_ask.min()) / PIP)
            mae_i    = int(np.argmax(pos_ask))
            mfe_i    = int(np.argmin(pos_ask))
        time_to_mae = int(pos_t[mae_i] - opened_t)
        time_to_mfe = int(pos_t[mfe_i] - opened_t)
    else:
        mae_pips = mfe_pips = np.nan
        time_to_mae = time_to_mfe = 0

    # ---- Stall exit evaluation (grid of horizons × pct thresholds) --------
    # Fires when: elapsed >= T, profit_pips < 0, profit_pips > -(SL * pct/100)
    stall: dict = {}
    for h in STALL_HORIZONS:
        t_h   = opened_t + h
        idx_h = np.searchsorted(t, t_h, side="left")
        if t_h >= closed_t or idx_h >= len(t):
            for pct in STALL_PCT_GRID:
                stall[(h, pct)] = dict(fires=False, save=False, kill=False,
                                       save_usd=0.0, kill_usd=0.0)
            continue
        if is_buy:
            price_h  = bid[idx_h]
            profit_p = (price_h - entry) / PIP
        else:
            price_h  = ask[idx_h]
            profit_p = (entry - price_h) / PIP

        for pct in STALL_PCT_GRID:
            threshold = -(INITIAL_SL * pct / 100.0)
            fires = (profit_p < 0) and (profit_p > threshold)
            if fires and is_loss:
                stall_pnl_usd = profit_p * USD_PER_PIP
                save_usd = abs(float(row["profit"])) + stall_pnl_usd
                stall[(h, pct)] = dict(fires=True, save=True, kill=False,
                                       save_usd=round(save_usd, 2), kill_usd=0.0)
            elif fires and not is_loss:
                stall_pnl_usd = profit_p * USD_PER_PIP
                kill_usd = float(row["profit"]) - stall_pnl_usd
                stall[(h, pct)] = dict(fires=True, save=False, kill=True,
                                       save_usd=0.0, kill_usd=round(kill_usd, 2))
            else:
                stall[(h, pct)] = dict(fires=False, save=False, kill=False,
                                       save_usd=0.0, kill_usd=0.0)

    # ---- Momentum filter grid ---------------------------------------------
    # Blocked if: |net| < min OR range > chop OR bias disagrees with actual direction
    mom: dict = {}
    for min_p in MOM_MIN_GRID:
        for chop_p in MOM_CHOP_GRID:
            if np.isnan(mom_net):
                blocked = False   # not enough pre-entry ticks — allow
            elif abs(mom_net) < min_p or mom_range > chop_p:
                blocked = True    # low momentum or choppy — skip cycle
            else:
                bias_buy = mom_net > 0
                blocked  = (bias_buy != is_buy)   # momentum disagrees with entry direction
            mom[(min_p, chop_p)] = blocked

    # ---- Assemble row -----------------------------------------------------
    result: dict = dict(
        ticket      = int(row["ticket"]),
        direction   = row["direction"],
        profit      = float(row["profit"]),
        is_loss     = is_loss,
        opened_t    = opened_t,
        held_s      = closed_t - opened_t,
        mom_net     = round(mom_net,   2) if not np.isnan(mom_net)   else np.nan,
        mom_range   = round(mom_range, 2) if not np.isnan(mom_range) else np.nan,
        mae_pips    = round(mae_pips,  2) if not np.isnan(mae_pips)  else np.nan,
        mfe_pips    = round(mfe_pips,  2) if not np.isnan(mfe_pips)  else np.nan,
        time_to_mae = time_to_mae,
        time_to_mfe = time_to_mfe,
    )
    for h in STALL_HORIZONS:
        for pct in STALL_PCT_GRID:
            s   = stall[(h, pct)]
            tag = f"{h}s_p{int(pct)}"
            result[f"stall_save_{tag}"]     = s["save"]
            result[f"stall_save_usd_{tag}"] = s["save_usd"]
            result[f"stall_kill_{tag}"]     = s["kill"]
            result[f"stall_kill_usd_{tag}"] = s["kill_usd"]
    for min_p in MOM_MIN_GRID:
        for chop_p in MOM_CHOP_GRID:
            result[f"mom_block_m{int(min_p)}_c{int(chop_p)}"] = mom[(min_p, chop_p)]
    return result


# ---------------------------------------------------------------------------
# Report builder
# ---------------------------------------------------------------------------

def build_report(trades: pd.DataFrame, detail: pd.DataFrame) -> str:
    wins       = detail[detail["profit"] > 0]
    losses     = detail[detail["is_loss"]]
    full_stops = detail[detail["profit"] <= -4.95]
    n_w, n_l, n_fs = len(wins), len(losses), len(full_stops)

    lines: list[str] = []
    def w(s: str = "") -> None: lines.append(s)

    w("=" * 72)
    w("OCO Dec-3  Per-Trade Tick Analysis")
    w("=" * 72)
    w(f"  Total trades : {len(detail)}")
    w(f"  Winners      : {n_w:>4}   avg profit  ${wins['profit'].mean():.2f}")
    w(f"  Losers       : {n_l:>4}   avg loss   ${losses['profit'].mean():.2f}")
    w(f"  Full stops   : {n_fs:>4}   (profit <= -$4.95)")
    w()

    # --- MAE / MFE ---
    w("-" * 72)
    w("MAE / MFE  (measured from real position ticks)")
    w("-" * 72)
    for label, mask in [("Full-stop losses", detail["is_loss"]),
                        ("Winners",          ~detail["is_loss"] & (detail["profit"] > 0))]:
        sub = detail[mask].dropna(subset=["mae_pips"])
        w(f"  {label} ({len(sub)}):")
        w(f"    MAE   median {sub['mae_pips'].median():.1f} pips  "
          f"mean {sub['mae_pips'].mean():.1f}  max {sub['mae_pips'].max():.1f}")
        w(f"    MFE   median {sub['mfe_pips'].median():.1f} pips  "
          f"mean {sub['mfe_pips'].mean():.1f}  max {sub['mfe_pips'].max():.1f}")
        w(f"    time_to_mae  median {sub['time_to_mae'].median():.0f}s  "
          f"time_to_mfe  median {sub['time_to_mfe'].median():.0f}s")
    w()

    # --- Momentum distribution ---
    w("-" * 72)
    w("MOMENTUM BEFORE ENTRY  (30s pre-entry net move in pips)")
    w("-" * 72)
    for label, mask in [("Full-stop losses", detail["is_loss"]),
                        ("Winners",          ~detail["is_loss"] & (detail["profit"] > 0))]:
        sub = detail[mask].dropna(subset=["mom_net"])
        w(f"  {label} ({len(sub)}):")
        an = sub["mom_net"].abs()
        w(f"    |net|  median {an.median():.1f}  mean {an.mean():.1f}  "
          f"<3 pips: {(an < 3).sum()}  <5 pips: {(an < 5).sum()}")
        cr = sub["mom_range"]
        w(f"    range  median {cr.median():.1f}  >15: {(cr > 15).sum()}  >20: {(cr > 20).sum()}")
        # directional agreement
        agree = ((sub["direction"] == "BUY") & (sub["mom_net"] > 0)) | \
                ((sub["direction"] == "SELL") & (sub["mom_net"] < 0))
        w(f"    momentum agrees with entry direction: {agree.sum()} / {len(sub)} ({100*agree.mean():.0f}%)")
    w()

    # --- Stall exit ---
    w("-" * 72)
    w("STALL EXIT  (fires: elapsed >= T, -SL*pct/100 < profit_pips < 0)")
    w("-" * 72)
    w(f"  {'pct':>4}  {'@T':>5}  {'Saves':>6}  {'$ saved':>9}  "
      f"{'Kills':>6}  {'$ cost':>9}  {'Net':>9}  {'Kill%':>6}")
    best_stall = dict(net=-9e9, h=None, pct=None)
    for pct in STALL_PCT_GRID:
        for h in STALL_HORIZONS:
            tag        = f"{h}s_p{int(pct)}"
            saved      = int(losses[f"stall_save_{tag}"].sum())
            saved_usd  = losses[f"stall_save_usd_{tag}"].sum()
            killed     = int(wins[f"stall_kill_{tag}"].sum())
            killed_usd = wins[f"stall_kill_usd_{tag}"].sum()
            net        = saved_usd - killed_usd
            kill_pct   = 100 * killed / max(1, n_w)
            w(f"  {pct:>4.0f}%  @{h:>3}s  {saved:>6}  ${saved_usd:>8.2f}  "
              f"{killed:>6}  ${killed_usd:>8.2f}  ${net:>8.2f}  {kill_pct:>5.1f}%")
            if net > best_stall["net"]:
                best_stall = dict(net=net, h=h, pct=pct, saved=saved,
                                  saved_usd=saved_usd, killed=killed,
                                  killed_usd=killed_usd, kill_pct=kill_pct)
        w()
    w()

    # --- Momentum filter ---
    w("-" * 72)
    w("MOMENTUM FILTER  (window=30s; skip if |net|<min OR range>chop OR disagrees with entry)")
    w("-" * 72)
    w(f"  {'min':>4}  {'chop':>5}  {'Loss blk':>8}  {'$ saved':>9}  "
      f"{'Win blk':>7}  {'$ cost':>9}  {'Net':>9}  {'Kill%':>6}")
    best_mom = dict(net=-9e9, key=None)
    for min_p in MOM_MIN_GRID:
        for chop_p in MOM_CHOP_GRID:
            col     = f"mom_block_m{int(min_p)}_c{int(chop_p)}"
            lb      = int(losses[col].sum())
            l_usd   = losses[losses[col]]["profit"].abs().sum()
            wb      = int(wins[col].sum())
            w_usd   = wins[wins[col]]["profit"].sum()
            net     = l_usd - w_usd
            kp      = 100 * wb / max(1, n_w)
            w(f"  {min_p:>4.0f}  {chop_p:>5.0f}  {lb:>8}  ${l_usd:>8.2f}  "
              f"{wb:>7}  ${w_usd:>8.2f}  ${net:>8.2f}  {kp:>5.1f}%")
            if net > best_mom["net"]:
                best_mom = dict(net=net, key=(min_p, chop_p),
                                lb=lb, l_usd=l_usd, wb=wb, w_usd=w_usd, kp=kp)
    w()

    # --- Acceptance criteria ---
    w("=" * 72)
    w("ACCEPTANCE CRITERIA  (need: saves stops, kill% < 15%, net > 0)")
    w("=" * 72)
    w()

    # Stall
    bs = best_stall
    stall_pass = (bs["saved"] > 0 and bs["kill_pct"] < 15.0 and bs["net"] > 0)
    w(f"  Best stall exit: @{bs['h']}s  pct={bs['pct']}%")
    w(f"    Full stops:  {n_fs} -> {n_fs - bs['saved']}  ({bs['saved']} saved  ${bs['saved_usd']:.2f})")
    w(f"    Winners cut: {bs['killed']} of {n_w}  ({bs['kill_pct']:.1f}%)  cost ${bs['killed_usd']:.2f}")
    w(f"    Net:         ${bs['net']:.2f}")
    w(f"    PASS: {'YES  <<< implement' if stall_pass else 'NO'}")
    w()

    # Momentum
    bm = best_mom
    mp, cp = bm["key"]
    mom_pass = (bm["lb"] > 0 and bm["kp"] < 15.0 and bm["net"] > 0)
    w(f"  Best momentum filter: min={mp} pips, chop={cp} pips")
    w(f"    Full stops:  {bm['lb']} of {n_fs} blocked  ${bm['l_usd']:.2f} saved")
    w(f"    Winners cut: {bm['wb']} of {n_w}  ({bm['kp']:.1f}%)  cost ${bm['w_usd']:.2f}")
    w(f"    Net:         ${bm['net']:.2f}")
    w(f"    PASS: {'YES  <<< implement' if mom_pass else 'NO'}")
    w()
    w("=" * 72)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("Loading ticks ...", flush=True)
    t, bid, ask, mid = load_ticks()
    print(f"  {len(t):,} ticks  "
          f"{pd.Timestamp(int(t[0]), unit='s', tz='UTC'):%H:%M} .. "
          f"{pd.Timestamp(int(t[-1]), unit='s', tz='UTC'):%H:%M} UTC")

    print("Loading trades ...", flush=True)
    trades = load_trades()
    print(f"  {len(trades)} trades")

    print("Analysing per-trade ...", flush=True)
    rows = [analyse_trade(row, t, bid, ask, mid)
            for _, row in trades.iterrows()]
    detail = pd.DataFrame(rows)
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    detail.to_csv(OUT_CSV, index=False)
    print(f"  Detail CSV -> {OUT_CSV.name}")

    report = build_report(trades, detail)
    OUT_RPT.write_text(report)
    print(f"\n{report}\n")
    print(f"Report -> {OUT_RPT.name}")


if __name__ == "__main__":
    main()
