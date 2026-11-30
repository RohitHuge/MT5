"""Delta Exchange CLI — connection and data checks.

    python -m delta.cli ping                 # public REST reachability
    python -m delta.cli auth                 # signed request (needs keys)
    python -m delta.cli products             # list spot + perps
    python -m delta.cli ticker               # XAUTUSD snapshot
    python -m delta.cli candles --days 1     # 1m candles + gap report
    python -m delta.cli account              # balances + positions
    python -m delta.cli ws --seconds 15      # websocket ticker
    python -m delta.cli check                # everything, in order
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone

from .client import DeltaClient, DeltaError
from .config import Settings, load_settings


def _safe_console() -> None:
    """Windows consoles default to cp1252; em dashes and arrows crash prints."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _fmt_ms(ms: float) -> str:
    return f"{ms:.0f} ms"


def _separator(title: str) -> None:
    print(f"\n{'=' * 66}\n{title}\n{'=' * 66}")


def cmd_ping(s: Settings) -> bool:
    _separator("1. Public REST")
    client = DeltaClient(base_url=s.rest_url)
    t0 = time.perf_counter()
    try:
        products = client.products(page_size=1)
    except DeltaError as exc:
        print(f"FAIL  {exc}")
        return False
    elapsed = (time.perf_counter() - t0) * 1000
    print(f"OK    {s.rest_url}  ({_fmt_ms(elapsed)}, {len(products)} product sampled)")
    return True


def cmd_auth(s: Settings) -> bool:
    _separator("2. Signed request (auth)")
    if not s.can_trade:
        print("SKIP  no DELTA_API_KEY / DELTA_API_SECRET in environment")
        return False

    print(f"env     : {s.env}")
    print(f"api key : {s.api_key[:4]}...{s.api_key[-4:]}  (len {len(s.api_key)})")

    client = DeltaClient(s.api_key, s.api_secret, s.rest_url)
    try:
        t0 = time.perf_counter()
        balances = client.balances()
        elapsed = (time.perf_counter() - t0) * 1000
    except DeltaError as exc:
        print(f"FAIL  {exc}")
        if exc.status == 401:
            print("      -> key/secret rejected, or key is for a different environment")
        elif exc.status == 403:
            print("      -> key valid but lacks permission for wallet read")
        return False

    print(f"OK    signature accepted ({_fmt_ms(elapsed)})")
    source = balances if isinstance(balances, list) else balances.get("balances", [])
    if not source:
        print("      wallets: (none / zero balance)")
    for row in source[:8]:
        print(
            "      "
            f"{row.get('asset_symbol', '?'):8} "
            f"balance={row.get('balance', '0')} "
            f"available={row.get('available_balance', '0')}"
        )
    return True


def cmd_products(s: Settings) -> bool:
    _separator("3. Products")
    client = DeltaClient(base_url=s.rest_url)
    try:
        rows = client.products(page_size=1500)
    except DeltaError as exc:
        print(f"FAIL  {exc}")
        return False

    by_type: dict[str, int] = {}
    for row in rows:
        key = row.get("contract_type") or "?"
        by_type[key] = by_type.get(key, 0) + 1
    print("contract types:", ", ".join(f"{k}={v}" for k, v in sorted(by_type.items())))

    interesting = [
        r for r in rows
        if r.get("contract_type") in ("spot", "perpetual_futures")
        and r.get("state") == "live"
    ]
    print(f"\nlive spot + perpetual ({len(interesting)}):")
    for r in sorted(interesting, key=lambda x: x.get("symbol", ""))[:25]:
        print(
            f"  {r.get('symbol', '?'):14} {r.get('contract_type', '?'):18} "
            f"status={r.get('trading_status', '?')}"
        )

    target = s.symbol
    found = next((r for r in rows if r.get("symbol") == target), None)
    print(f"\ntarget {target}: " + ("FOUND" if found else "NOT FOUND on this environment"))
    if found:
        print(f"  contract_value   : {found.get('contract_value')}")
        print(f"  tick_size        : {found.get('tick_size')}")
        print(f"  initial_margin   : {found.get('initial_margin')}")
        print(f"  max_leverage_notional: {found.get('max_leverage_notional')}")
        print(f"  taker fee rate   : {found.get('taker_commission_rate')}")
    return found is not None


def cmd_ticker(s: Settings) -> bool:
    _separator(f"4. Ticker — {s.symbol}")
    client = DeltaClient(base_url=s.rest_url)
    try:
        t = client.ticker(s.symbol)
    except DeltaError as exc:
        print(f"FAIL  {exc}")
        return False

    fields = [
        ("close", "last price"),
        ("mark_price", "mark"),
        ("spot_price", "spot index"),
        ("open", "open"),
        ("high", "24h high"),
        ("low", "24h low"),
        ("contract_type", "type"),
        ("funding_rate", "funding %"),
        ("tick_size", "tick size"),
    ]
    for key, label in fields:
        if key in t and t[key] is not None:
            print(f"  {label:14} {t[key]}")

    quotes = t.get("quotes") or {}
    if quotes:
        print(f"  {'best bid':14} {quotes.get('best_bid')}")
        print(f"  {'best ask':14} {quotes.get('best_ask')}")
        bid, ask = quotes.get("best_bid"), quotes.get("best_ask")
        try:
            spread_bps = (float(ask) - float(bid)) / float(bid) * 10_000
            print(f"  {'spread':14} {spread_bps:.2f} bps")
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    return True


def cmd_candles(s: Settings, days: int = 1) -> bool:
    _separator(f"5. Candles (1m, last {days}d) — {s.symbol}")
    client = DeltaClient(base_url=s.rest_url)
    now = int(time.time())
    start = now - 86400 * days

    try:
        rows = client.candles(s.symbol, "1m", start, now)
    except DeltaError as exc:
        print(f"FAIL  {exc}")
        return False

    print(f"candles received : {len(rows)}  (API caps at 4000 per request)")
    if not rows:
        return False

    rows.sort(key=lambda r: int(r["time"]))
    first = datetime.fromtimestamp(int(rows[0]["time"]), tz=timezone.utc)
    last = datetime.fromtimestamp(int(rows[-1]["time"]), tz=timezone.utc)
    print(f"range            : {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC")

    gaps = []
    for prev, cur in zip(rows, rows[1:]):
        delta = int(cur["time"]) - int(prev["time"])
        if delta != 60:
            gaps.append((prev["time"], delta))
    print(f"gaps             : {len(gaps)}" + (f" (first: +{gaps[0][1]}s)" if gaps else " - continuous"))

    highs = [float(r["high"]) for r in rows]
    lows = [float(r["low"]) for r in rows]
    print(f"price range      : {min(lows):.2f} - {max(highs):.2f}")

    rng = [float(r["high"]) - float(r["low"]) for r in rows]
    avg_range = sum(rng) / len(rng)
    print(f"avg bar range    : {avg_range:.3f} ({avg_range / float(rows[-1]['close']) * 10_000:.2f} bps)")

    print("\nlast 3 bars:")
    for r in rows[-3:]:
        ts = datetime.fromtimestamp(int(r["time"]), tz=timezone.utc)
        print(
            f"  {ts:%H:%M}  O={float(r['open']):.2f} H={float(r['high']):.2f} "
            f"L={float(r['low']):.2f} C={float(r['close']):.2f} V={r.get('volume')}"
        )
    return True


def cmd_account(s: Settings) -> bool:
    _separator("6. Account (positions / orders)")
    if not s.can_trade:
        print("SKIP  no credentials")
        return False

    client = DeltaClient(s.api_key, s.api_secret, s.rest_url)

    try:
        product = client.product(s.symbol)
    except DeltaError as exc:
        print(f"FAIL product lookup: {exc}")
        return False

    product_id = int(product["id"])
    print(f"product {s.symbol} id={product_id}")

    try:
        positions = client.positions(product_id=product_id)
    except DeltaError as exc:
        print(f"FAIL positions: {exc}")
        return False

    rows = positions if isinstance(positions, list) else [positions]
    open_rows = [p for p in rows if (p.get("size") or 0) != 0]
    print(f"open positions   : {len(open_rows)}")
    for p in open_rows[:10]:
        print(
            f"  {p.get('product_symbol', '?'):14} size={p.get('size')} "
            f"entry={p.get('entry_price')} unrealised={p.get('unrealized_pnl')}"
        )
    if not open_rows:
        print("  (flat)")

    try:
        orders = client.open_orders(product_id=product_id)
        order_rows = orders if isinstance(orders, list) else [orders]
        print(f"open orders      : {len(order_rows)} for {s.symbol}")
    except DeltaError as exc:
        print(f"FAIL open orders: {exc}")
        return False

    try:
        history = client.order_history(product_ids=str(product_id), page_size=5)
        hist_rows = history if isinstance(history, list) else []
        print(f"order history    : {len(hist_rows)} recent row(s)")
    except DeltaError as exc:
        print(f"note order history: {exc}")

    return True


def cmd_ws(s: Settings, seconds: float) -> bool:
    _separator(f"7. WebSocket {s.ws_url}")
    from .ws import stream  # local import keeps REST-only use fast

    import asyncio

    try:
        count = asyncio.run(stream(s.symbol, seconds, "v2/ticker", s.ws_url))
    except Exception as exc:  # noqa: BLE001 - CLI surface
        print(f"FAIL  {exc}")
        return False
    print(f"OK    {count} message(s) in {seconds:.0f}s")
    return count > 0


def main() -> None:
    _safe_console()
    settings = load_settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ping")
    sub.add_parser("auth")
    sub.add_parser("products")
    sub.add_parser("ticker")
    c = sub.add_parser("candles")
    c.add_argument("--days", type=int, default=1)
    sub.add_parser("account")
    w = sub.add_parser("ws")
    w.add_argument("--seconds", type=float, default=15.0)
    sub.add_parser("check")

    args = p.parse_args()
    print(f"environment : {settings.env}")
    print(f"rest url    : {settings.rest_url}")

    if args.cmd == "ping":
        cmd_ping(settings)
    elif args.cmd == "auth":
        cmd_auth(settings)
    elif args.cmd == "products":
        cmd_products(settings)
    elif args.cmd == "ticker":
        cmd_ticker(settings)
    elif args.cmd == "candles":
        cmd_candles(settings, args.days)
    elif args.cmd == "account":
        cmd_account(settings)
    elif args.cmd == "ws":
        cmd_ws(settings, args.seconds)
    elif args.cmd == "check":
        results = {
            "public REST": cmd_ping(settings),
            "signed auth": cmd_auth(settings),
            "products": cmd_products(settings),
            "ticker": cmd_ticker(settings),
            "candles": cmd_candles(settings),
            "account": cmd_account(settings),
            "websocket": cmd_ws(settings, 12.0),
        }
        _separator("SUMMARY")
        for name, ok in results.items():
            print(f"  {'PASS' if ok else 'FAIL/SKIP':10} {name}")


if __name__ == "__main__":
    main()
