import json
import urllib.request

TOKEN = "ad7c64c70f985cc09178cffc0429beaec25f96b5c93f3806"
BASE = "http://100.97.125.90:8091"
DAYS = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"]


def run(day, params):
    body = json.dumps({"symbol": "XAUUSD", "timeframe": "M1",
                       "from_date": day, "to_date": day,
                       "params": params}).encode()
    req = urllib.request.Request(
        f"{BASE}/backtest", data=body,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


COMBOS = [
    ("A sl20 act20 trail40",  20, 20,  40,  0),
    ("B sl20 act20 trail60",  20, 20,  60,  0),
    ("C sl30 act25 trail60",  30, 25,  60,  0),
    ("D sl30 act25 trail80",  30, 25,  80,  0),
    ("E sl20 act20 tr40 tp80", 20, 20, 40, 80),
    ("F sl30 act25 tr60 tp120", 30, 25, 60, 120),
    ("G sl25 act20 trail50",  25, 20,  50,  0),
    ("H sl40 act30 trail100", 40, 30, 100,  0),
    ("X old sl80 act10 tr5",  80, 10,   5,  0),
]

print(f"{'label':<24} {'days+':>5} {'PF':>6} {'net':>9} {'trades':>6} "
      f"{'win%':>6} {'avg_w':>6} {'avg_l':>7}")
print("-" * 78)

for label, sl, act, dist, tp in COMBOS:
    nets, pfs, trades, wins = [], [], 0, 0
    aw = al = 0.0
    nd = 0
    for d in DAYS:
        params = {"distance_pips": 10, "initial_sl_pips": sl,
                  "trail_activation_pips": act, "trail_distance_pips": dist,
                  "trail_step_pips": 5, "lots": 0.01, "session_filter": 1,
                  "hard_tp_pips": tp}
        try:
            r = run(d, params)
        except Exception as exc:
            print(f"  {label} {d} FAILED: {exc}")
            continue
        m = r.get("metrics") or {}
        if not m.get("total_trades"):
            continue
        nd += 1
        trades += m["total_trades"]
        wins += m["winners"]
        nets.append(m["net_pnl"])
        aw += m["avg_win"]
        al += m["avg_loss"]
        if m.get("profit_factor"):
            pfs.append(m["profit_factor"])

    if not pfs:
        print(f"{label:<24}  no data")
        continue
    print(f"{label:<24} {sum(1 for n in nets if n>0):>2}/{nd:<2} "
          f"{sum(pfs)/len(pfs):>6.2f} {sum(nets):>9.2f} {trades:>6} "
          f"{100*wins/trades:>6.1f} {aw/nd:>6.2f} {al/nd:>7.2f}")
