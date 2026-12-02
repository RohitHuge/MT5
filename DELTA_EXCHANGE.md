# Delta Exchange — API & WebSocket Research Notes

**Status:** connection, auth, market data and order-path validation are proven.
Strategy tuning is incomplete. Nothing here is connected to the MT5 stack.

**Purpose of this document:** everything learned about Delta Exchange while
building `experiments/delta/`, so a *separate* application can be built against
this exchange without repeating the discovery work.

**Code reference:** `experiments/delta/` (24 files). Reads: `client.py`,
`ws.py`, `data.py`, `oco.py`, `sim.py`, `sweep.py`, `funding.py`,
`compare_feeds.py`, `orders_check.py`, `strategy/ema_rsi.py`.

---

## 1. Environment endpoints

| Purpose | Testnet | Production |
|---|---|---|
| REST | `https://cdn-ind.testnet.deltaex.org` | `https://api.india.delta.exchange` |
| WebSocket | `wss://socket-ind.testnet.deltaex.org` | `wss://socket.india.delta.exchange` |

Switch with `DELTA_ENV=testnet|prod`. Public market data needs **no credentials**,
so production candles are readable without keys — that matters, because testnet
candles are corrupted (see §7).

---

## 2. REST authentication (HMAC-SHA256)

Public endpoints (`/v2/products`, `/v2/tickers/{sym}`, `/v2/history/candles`,
`/v2/l2orderbook/{sym}`, `/v2/trades/{sym}`) require nothing.

Private endpoints need exactly three headers:

```
api-key   : <public key>
timestamp : <unix seconds>
signature : hex( HMAC_SHA256( secret, method + timestamp + path + query + body ) )
```

Non-obvious details that cost real debugging time:

- The signed string is **path only** — `/v2/wallet/balances`, **not** the host.
- `query` includes the leading `?` and must be the **exact** string sent. Build the
  query once, sign it, and transmit that same string. Any re-encoding breaks the
  signature.
- `body` must be the exact JSON string transmitted (compact separators,
  `json.dumps(body, separators=(",", ":"))`). Do not let the HTTP library
  re-serialise it.
- GET requests sign with an **empty** body string, not `"null"`.
- `timestamp` must be **seconds**, not milliseconds.

Response envelope: `{"success": true, "result": ...}`. Always unwrap `result`.
A `success: false` can arrive with HTTP 200, so check the flag and not just the
status code.

---

## 3. WebSocket protocol

Connect, then **immediately send a subscribe frame**. Nothing streams until you do:

```json
{"type": "subscribe",
 "payload": {"channels": [{"name": "v2/ticker", "symbols": ["XAUTUSD"]}]}}
```

- Channel `v2/ticker` gives price updates.
- Receive loop must handle **ping/pong** frames; recommend sending a ping on a
  ~30 s timer and reconnecting if no pong arrives.
- Delta does **not** replay missed messages. After any disconnect, re-seed state
  from REST (`/tickers` or `/history/candles`) before trusting the stream again.
- Observed behaviour: REST and WS prices for the same symbol can disagree
  transiently. `compare_feeds.py` exists for exactly this check.

---

## 4. Instruments — the most important finding

**There is no XAUUSD spot on Delta.** Gold is exposed as a **perpetual future**
`XAUTUSD`.

| Field | XAUTUSD value |
|---|---|
| `contract_type` | `perpetual_futures` |
| `contract_value` | `0.001` XAUT per contract |
| Notional per contract | ≈ **$3.55** at time of research |
| `taker_commission_rate` | `0.0001` (0.01 %) |
| `tick_size` | `0.01` |

Any sizing model ported from MT5 **must** be converted. MT5 XAUUSD: 1 lot = 100 oz.
Delta: `contracts = oz / contract_value`. With contract_value 0.001, **1 lot
≈ 100 000 contracts**. A naive port over-sizes by four orders of magnitude.

Guard rails to apply before every order: `position_size_limit` and
`max_leverage_notional` from `/v2/products/{symbol}`. `oco.py` clamps to both.

---

## 5. Order model — the structural limitation

Delta supports:

| Order | Supported |
|---|---|
| `market_order` | ✅ |
| `limit_order` | ✅ |
| `stop_loss_order` (exit side) | ✅ |
| `take_profit_order` (exit side) | ✅ |
| `trail_amount` (trailing exit) | ✅ |
| **buy-stop / sell-stop entry** | ❌ |

**There is no stop-entry order.** The OCO dual-stop breakout **cannot be expressed
broker-side** on Delta. The strategy must therefore be implemented client-side:

1. Hold two logical stop levels in memory (not as exchange orders).
2. On each tick/bar, compare the price against both.
3. On breach, send a **market order** and immediately cancel the other logical leg.
4. Manage the trail client-side, updating the exchange `stop_loss_order` via modify.

Consequence: **Delta's cancellation is not atomic.** Between trigger and
cancel-the-sibling there is a window where both sides could fill in a fast market.
Any client-side OCO needs a position check immediately after entry and a
reconciliation pass; do not assume exactly one fill.

---

## 6. Position and account endpoints — quirks

- `GET /v2/positions` **requires** either `product_id` or
  `underlying_asset_symbol`. With neither it returns HTTP 400 `bad_schema`.
  To enumerate everything, loop product ids (`all_positions()` in `client.py`).
- `GET /v2/positions/margined` returns margined positions only.
- `GET /v2/wallet/balances` returns `asset_symbol`, `balance`, `available_balance`.
- `GET /v2/orders` (live) and `/v2/orders/history` are separate.
- `DELETE /v2/orders/all` cancels everything — use with care.

**Order-path validation without risk** (`orders_check.py`): submit deliberately
invalid payloads and assert the exchange replies 400/422 rather than 401/403.
This proves signing and reachability *without ever creating an order*. Do this
before the first real order on any new deployment.

---

## 7. Candle data — quality problems you must handle

- `GET /v2/history/candles` is capped at **4000 bars per request**. Longer ranges
  must page backwards in overlapping windows and de-duplicate by `time`
  (`data.py::CandleStore`).
- **Testnet candles are corrupted.** `compare_feeds.py` compares testnet vs
  production for the same window; production was materially cleaner. Always take
  candles from production even when trading on testnet.
- **Phantom wicks exist in production too.** Observed a 355-point low on a bar
  whose neighbours were within 1 point. Left in, one bad print fabricates
  hundreds of dollars of simulated profit.
  `data.py::clean_bars()` neutralises any bar whose range exceeds `N × median
  range` (default 8×) by replacing it with a flat bar at the previous close.
  **Never backtest Delta data without this filter.**
- Rate limiting is real: `data.py` sleeps 0.15 s between paging requests.

---

## 8. Costs that change the answer

Two costs are easy to omit and both are material:

- **Taker fee on entry *and* exit** (`taker_commission_rate`, 0.01 %).
- **Funding, paid every 8 h on perpetuals.** `funding_rate` from `/v2/tickers` is
  expressed as a **percentage per 8 h** (e.g. `0.005` = 0.005 %). `funding.py`
  confirms the unit against Delta's own `FUNDING:XAUTUSD` candle series.
  Formula: `notional × (rate/100) × (bars_held / 480)`.

Both are implemented in `oco.py::_close` and `sim.py::_close`. A strategy that is
marginally profitable before funding is usually unprofitable after it.

---

## 9. Simulation harness (ported from the MQL5 EA)

`oco.py` mirrors `experts/oco/OcoStrategy.mqh` bar-for-bar, so MT5 results can be
reproduced on Delta data. Conservative intrabar rules, matching MQL5:

- Both stops crossed in one bar → **SELL assumed to have fired first**.
- On the trigger bar the adverse extreme may hit the initial SL.
- Trail ratchets only in the trade direction and only when improving by
  `trail_step`.

`sim.py` is the simpler fixed SL/TP simulator; `strategy/ema_rsi.py` ports the
MT5 EMA/RSI strategy with an optional ATR volatility gate.

---

## 10. Reusable design decisions

1. **Two independent strategies, one exchange adapter.** `client.py` has no
   strategy logic; strategies take `list[dict]` bars. Keep this split.
2. **Cache candles locally** as JSON keyed by symbol/resolution/date range.
   Delta will not give you a year of data in one call, and re-fetching is slow.
3. **Validate the order path with invalid payloads first.**
4. **Neutralise outlier bars before any backtest.**
5. **Clamp size to `position_size_limit` / `max_leverage_notional`.**
6. **Never trust a single price print.** `compare_feeds.py` exists because REST
   and WS disagreed.

---

## 11. Open questions / not yet proven

- Whether the trail can be maintained as an exchange `trail_amount` instead of a
  client-side loop (would reduce latency and remove a failure mode).
- Exact behaviour of `stop_loss_order` on a gap through the level.
- WS reconnect semantics under sustained disconnection.
- Testnet order fills versus production — no live order has been placed yet.
- Whether `pending_expiry_bars` semantics survive the absence of pending orders
  (the MT5 version cancels pending legs; Delta has none to cancel).

---

## 12. If building a separate app

Minimum viable interface, in the order to build it:

```
Auth        : HMAC signer (§2)                       ← get this byte-exact first
Public data : products, tickers, candles, orderbook   ← no keys needed
Stream      : WS subscribe + ping/pong + re-seed     (§3)
Account     : balances, positions (needs product_id) (§6)
Order path  : invalid-payload probe, then market order (§5, §6)
Costs       : taker fee x2, funding per 8h           (§8)
Data hygiene: outlier filter                         (§7)
```

The two things most likely to waste a day: the HMAC payload must be byte-exact
(§2), and the instrument is a perpetual with 0.001 contract value, not an ounce
(§4).
