# Delta Exchange — independent trading module

Completely separate from the MT5 stack. Nothing in `delta/` imports or
affects `experts/`, `services/`, or the dashboard.

## Status

| Phase | Scope | State |
|---|---|---|
| D1 | Connection (REST + WS, public endpoints) | done |
| D2 | Signed auth, account reads, order-path validation | done |
| D3 | EMA-scalp + RSI on live data, dry-run signals | next |
| D4 | Testnet demo orders with exchange brackets | pending |
| D5 | Production, hard caps + kill switch | pending |

## Setup

```bash
cd delta
copy .env.example .env      # Windows: copy  |  Linux: cp
# paste DELTA_API_KEY / DELTA_API_SECRET (testnet)
```

`.env` is gitignored. Never commit keys.

## Commands

```bash
python -m delta.cli check                 # everything in order
python -m delta.cli ping                  # public REST
python -m delta.cli auth                  # signed request + balances
python -m delta.cli products              # spot + perpetuals
python -m delta.cli ticker                # XAUTUSD snapshot
python -m delta.cli candles --days 1      # 1m candles + gap report
python -m delta.cli account               # positions / orders
python -m delta.cli ws --seconds 15       # websocket ticker

python -m delta.orders_check              # validates order path, places nothing
python -m pytest delta/tests -q
```

## Endpoints

| Purpose | URL |
|---|---|
| Testnet REST | `https://cdn-ind.testnet.deltaex.org` |
| Testnet WS | `wss://socket-ind.testnet.deltaex.org` |
| Production REST | `https://api.india.delta.exchange` |
| Production WS | `wss://socket.india.delta.exchange` |

Switch with `DELTA_ENV=prod` in `.env`.

## Auth

```
api-key   : <key>
timestamp : <unix seconds>
signature : hex(HMAC_SHA256(secret, method + timestamp + path + query + body))
```

## Instrument notes

- No XAUUSD **spot** on Delta. Gold = `XAUTUSD` perpetual futures
  (1 contract = 0.001 XAUT ≈ $3.55 notional, 0.01% taker fee).
- `GET /positions` requires `product_id` or `underlying_asset_symbol`;
  with neither it returns HTTP 400 `bad_schema`.
- Candle history is capped at **4000 bars per request**, so long backtests
  must page backwards and cache locally.
- Delta exposes `limit_order` / `market_order` plus **exit-side** stops
  (`stop_loss_order`, `take_profit_order`, `trail_amount`). There is **no
  buy-stop / sell-stop entry order**, so OCO breakout entries cannot be
  expressed broker-side here.
