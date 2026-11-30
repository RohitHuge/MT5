"""Compare testnet vs production candle integrity for the same window."""
from __future__ import annotations

from datetime import datetime, timezone

from .client import DeltaClient, PROD_REST, TESTNET_REST
from .config import load_settings
from .data import clean_bars, to_bar
from .oco import _ts


def _report(label: str, client: DeltaClient, symbol: str, res: str,
            start: int, end: int) -> dict | None:
    from .data import CandleStore

    store = CandleStore(client)
    rows = store.fetch(symbol, res, start, end)
    if not rows:
        print(f"{label}: no data")
        return None
    bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])

    flats = [b for b in bars if b["open"] == b["high"] == b["low"] == b["close"]]
    ranges = sorted(b["high"] - b["low"] for b in bars)
    med = ranges[len(ranges) // 2]
    big = [b for b in bars if med > 0 and (b["high"] - b["low"]) > 8 * med]

    # largest single-bar jump between closes
    jumps = [(abs(b["close"] - a["close"]), a, b) for a, b in zip(bars, bars[1:])]
    jumps.sort(key=lambda x: x[0], reverse=True)
    worst = jumps[0] if jumps else (0, {}, {})

    print(f"\n{label}  {symbol} {res}  bars={len(bars)}")
    print(f"  first close     : {bars[0]['close']:.2f}  "
          f"({datetime.fromtimestamp(bars[0]['ts'], tz=timezone.utc):%m-%d %H:%M})")
    print(f"  last close      : {bars[-1]['close']:.2f}  "
          f"({datetime.fromtimestamp(bars[-1]['ts'], tz=timezone.utc):%m-%d %H:%M})")
    print(f"  change          : {bars[-1]['close'] - bars[0]['close']:+.2f}")
    print(f"  flat bars       : {len(flats)} ({len(flats) / len(bars) * 100:.1f}%)")
    print(f"  outlier bars    : {len(big)} >8x median ({len(big) / len(bars) * 100:.1f}%)")
    print(f"  median range    : {med:.4f}")
    print(f"  worst 1-bar jump: {worst[0]:.2f}")
    if worst[0]:
        t = datetime.fromtimestamp(worst[2]["ts"], tz=timezone.utc)
        print(f"      at {t:%m-%d %H:%M}: {worst[1]['close']:.2f} -> {worst[2]['close']:.2f}")

    cleaned = clean_bars(bars, max_range_mult=8.0)
    print(f"  after filter    : {bars[-1]['close']:.2f} close, "
          f"{len(cleaned)} bars")

    return {
        "bars": len(bars),
        "flats": len(flats),
        "big": len(big),
        "first": bars[0]["close"],
        "last": bars[-1]["close"],
        "worst_jump": worst[0],
        "med_range": med,
    }


def main() -> None:
    s = load_settings()
    start = _ts("2026-11-16")
    end = _ts("2026-11-20", end_of_day=True)

    tn = DeltaClient(base_url=TESTNET_REST)
    pr = DeltaClient(base_url=PROD_REST)

    for res in ("1m", "5m", "15m"):
        t = _report("TESTNET", tn, "XAUTUSD", res, start, end)
        p = _report("PROD   ", pr, "XAUTUSD", res, start, end)
        if t and p:
            print(f"\n  >> {res} comparison")
            print(f"     price change  testnet {t['last'] - t['first']:+.2f} | "
                  f"prod {p['last'] - p['first']:+.2f}")
            print(f"     flat bars     testnet {t['flats']:>5} | prod {p['flats']:>5}")
            print(f"     outliers      testnet {t['big']:>5} | prod {p['big']:>5}")
            print(f"     worst jump    testnet {t['worst_jump']:>7.2f} | prod {p['worst_jump']:>7.2f}")
        print("\n" + "=" * 70)


if __name__ == "__main__":
    main()
