# Delta OCO Trading App — Build Plan

**Goal:** A self-contained, Coolify-deployable trading application for Delta Exchange XAUTUSD perpetuals.  
**Account size:** $10–15 starting balance. Target ₹100–200/day.  
**Strategy:** OCO dual-stop breakout with Donchian midpoint reference + trailing SL ratchet.  
**Stack:** Python trader · Python FastAPI api · React ui · SQLite · Docker Compose  

---

## Directory Layout (target)

```
delta/
├── PLAN.md                  ← this file
├── docker-compose.yml       ← all 3 services
│
├── trader/                  ← Phase 1
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py              ← entry point, asyncio event loop
│   ├── engine.py            ← OCO state machine
│   ├── delta_client.py      ← REST client (HMAC signing, adapted from experiments/delta/client.py)
│   ├── delta_ws.py          ← WebSocket tick feed (adapted from experiments/delta/ws.py)
│   ├── db.py                ← SQLite writes (WAL mode)
│   └── config.py            ← loads env vars + DB config row
│
├── api/                     ← Phase 2
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py              ← FastAPI app + WebSocket push
│   ├── db.py                ← SQLite reads (shared volume)
│   └── models.py            ← Pydantic response models
│
└── ui/                      ← Phase 3
    ├── Dockerfile            ← Vite build + Nginx serve
    ├── package.json
    ├── vite.config.ts
    └── src/
        ├── main.tsx
        ├── App.tsx
        ├── components/
        │   ├── LivePanel.tsx       ← current position + bid/ask
        │   ├── SummaryBar.tsx      ← balance, win rate, daily P&L
        │   ├── TradeLog.tsx        ← today's trades table
        │   ├── EquityCurve.tsx     ← Chart.js line chart
        │   └── ConfigPanel.tsx     ← contracts/params + save
        └── hooks/
            └── useLiveFeed.ts      ← WebSocket connection hook
```

---

## Shared SQLite Schema

File: `/data/oco.db` — mounted into both `trader` and `api`.

```sql
CREATE TABLE IF NOT EXISTS trades (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    direction    TEXT NOT NULL,
    contracts    INTEGER NOT NULL,
    entry        REAL NOT NULL,
    exit_price   REAL,
    initial_sl   REAL,
    peak         REAL,
    reason       TEXT,
    gross_pnl    REAL,
    fee          REAL,
    net_pnl      REAL,
    opened_at    TEXT NOT NULL,
    closed_at    TEXT
);

CREATE TABLE IF NOT EXISTS state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    status          TEXT NOT NULL DEFAULT 'STOPPED',
    bid             REAL,
    ask             REAL,
    buy_stop        REAL,
    sell_stop       REAL,
    direction       TEXT,
    entry           REAL,
    current_sl      REAL,
    peak            REAL,
    unrealised_pnl  REAL,
    bars_held       INTEGER DEFAULT 0,
    trailing        INTEGER DEFAULT 0,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS config (
    id                     INTEGER PRIMARY KEY CHECK (id = 1),
    contracts              INTEGER  NOT NULL DEFAULT 50,
    distance_pips          REAL     NOT NULL DEFAULT 10.0,
    initial_sl_pips        REAL     NOT NULL DEFAULT 10.0,
    trail_activation_pips  REAL     NOT NULL DEFAULT 2.0,
    trail_distance_pips    REAL     NOT NULL DEFAULT 2.0,
    trail_step_pips        REAL     NOT NULL DEFAULT 2.0,
    midpoint_bars          INTEGER  NOT NULL DEFAULT 20,
    max_holding_bars       INTEGER  NOT NULL DEFAULT 240,
    pending_expiry_bars    INTEGER  NOT NULL DEFAULT 2,
    max_daily_loss_usd     REAL     NOT NULL DEFAULT 3.0,
    updated_at             TEXT     NOT NULL
);

CREATE TABLE IF NOT EXISTS balance_snapshots (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT NOT NULL,
    balance  REAL NOT NULL,
    equity   REAL
);

CREATE INDEX IF NOT EXISTS idx_trades_opened ON trades(opened_at);
CREATE INDEX IF NOT EXISTS idx_snapshots_ts  ON balance_snapshots(ts);
```

---

## Environment Variables (set in Coolify, never in repo)

| Variable | Used by | Description |
|---|---|---|
| `DELTA_ENV` | trader | `testnet` or `prod` |
| `DELTA_API_KEY` | trader | API key from Delta Exchange |
| `DELTA_API_SECRET` | trader | API secret from Delta Exchange |
| `DELTA_SYMBOL` | trader | Default `XAUTUSD` |
| `DB_PATH` | trader + api | Default `/data/oco.db` |
| `API_PORT` | api | Default `8000` |

---

## Phase 1 — Trader Service

**What:** Standalone Python asyncio process. Connects to Delta WebSocket, runs OCO state machine, places/modifies/cancels orders via REST, writes all events to SQLite. No HTTP server.

**Source reuse:** Adapts `experiments/delta/client.py`, `experiments/delta/ws.py`, `scripts/delta_live_testnet.py`.

### Atomic Tasks

**P1-T1 — `trader/config.py`**
- Load `DELTA_ENV`, `DELTA_API_KEY`, `DELTA_API_SECRET`, `DELTA_SYMBOL`, `DB_PATH` from env
- `load_trading_config(db_path)` → reads config row from SQLite, returns `TradingConfig` dataclass
- `TradingConfig` fields mirror the config table columns
- Called once at startup and re-read every 60 seconds (hot reload support)

**P1-T2 — `trader/db.py`**
- `init_db(path)` → runs schema DDL, creates tables if not exist, sets WAL mode
- `upsert_state(conn, state_dict)` → INSERT OR REPLACE into state (id=1)
- `insert_trade(conn, trade_dict)` → INSERT into trades, returns rowid
- `insert_snapshot(conn, balance, equity)` → INSERT into balance_snapshots
- `get_config(conn)` → SELECT config row, returns dict
- Thread-safe: single writer (`trader`), WAL allows concurrent reads from `api`

**P1-T3 — `trader/delta_client.py`**
- Adapt `experiments/delta/client.py` verbatim
- Keep: HMAC signing, `sync_clock()`, one retry on `expired_signature`
- Add: `get_balance()` → `GET /v2/wallet/balances`, returns `{"balance": float, "available": float}`
- Add: `get_position()` → `GET /v2/positions`, returns open position for symbol or None
- Existing methods kept: `place_order()`, `cancel_order()`, `get_order()`, `update_order()`
- Constants: `TESTNET_REST`, `PROD_REST` — selected via `DELTA_ENV`

**P1-T4 — `trader/delta_ws.py`**
- Adapt `experiments/delta/ws.py`
- `async def stream_ticks(symbol, ws_url, on_tick)` — calls `on_tick(bid, ask, ts)` for every ticker message
- Auto-reconnect with 3s backoff (max 10 retries, then raises)
- Parses both compact (`msg["c"]`) and full (`msg["quotes"]`) ticker shapes
- Publishes to asyncio Queue so engine reads from queue, not callback

**P1-T5 — `trader/engine.py`**
- `OcoEngine` class, `async def run(tick_queue, db_conn, client, cfg)`
- State machine: `STOPPED → WAITING → PENDING → ACTIVE → WAITING`
- **`WAITING`:** On each M1 bar close, calculate Donchian mid of last N bars from tick buffer, set `buy_stop / sell_stop`, transition to `PENDING`
- **`PENDING`:** Watch tick queue; if `ask >= buy_stop` → BUY fill at `buy_stop`; if `bid <= sell_stop` → SELL fill. If `pending_expiry_bars` elapsed → back to `WAITING`. On fill → `place_order(market)` + `place_bracket_stop()`, transition to `ACTIVE`
- **`ACTIVE`:** Each tick: update peak, check trail activation, ratchet SL via `update_order()`, check SL hit or max holding bars. On close → record trade, upsert state, transition to `WAITING`
- **Max daily loss guard:** if `sum(net_pnl today) <= -max_daily_loss_usd` → transition to `STOPPED`, log reason
- **`upsert_state()`** called on every tick with current bid/ask/unrealised/status
- Tick buffer: rolling deque of last 240 ticks, used to build M1 bars in-process
- Config hot-reload: `get_config(db_conn)` polled every 60s, applied between trades

**P1-T6 — `trader/main.py`**
- `asyncio.run(main())` entry point
- Calls `init_db()`, opens DB connection
- Launches two coroutines: `stream_ticks(...)` feeding a Queue, `engine.run(queue, ...)`
- Graceful shutdown on `SIGTERM`/`SIGINT`: cancel open orders, upsert state=STOPPED, close DB
- Single-instance guard: bind to localhost:45999, fail fast if already running

**P1-T7 — `trader/Dockerfile`**
```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "-u", "main.py"]
```
- `requirements.txt`: `websockets`, `httpx`, `aiofiles`

**P1-T8 — Smoke test**
- Run trader locally pointing at testnet with `DELTA_ENV=testnet`
- Confirm: connects WS, subscribes XAUTUSD, writes state rows to SQLite every tick
- Confirm: M1 bar close triggers PENDING state with correct buy/sell stops in DB
- Do NOT place live orders yet — set a `DRY_RUN=true` env flag that skips `place_order()` calls

---

## Phase 2 — API Service

**What:** FastAPI app that reads the shared SQLite, serves a REST API + WebSocket for the UI.

### Atomic Tasks

**P2-T1 — `api/db.py`**
- `get_state(conn)` → SELECT from state WHERE id=1, returns dict
- `get_trades_today(conn)` → SELECT trades WHERE date(opened_at) = date('now'), returns list
- `get_balance_history(conn, limit=100)` → SELECT balance_snapshots ORDER BY ts DESC
- `get_config(conn)` → SELECT config WHERE id=1
- `update_config(conn, patch_dict)` → UPDATE config set fields + updated_at
- Read-only connection with WAL + busy_timeout=5000

**P2-T2 — `api/models.py`**
- Pydantic models: `StateResponse`, `TradeResponse`, `ConfigResponse`, `BalancePoint`
- `ConfigPatch` — partial update model (all fields Optional)
- `ControlRequest` — `{"action": "start"|"stop"|"flatten"}`

**P2-T3 — `api/main.py` REST endpoints**
- `GET /health` → `{"ok": true}`
- `GET /api/state` → current state row
- `GET /api/trades` → today's trades + aggregated stats (count, wins, net_pnl, win_rate)
- `GET /api/balance` → last 100 balance snapshots
- `GET /api/config` → current config
- `PATCH /api/config` → update config fields in DB (trader picks up on next hot-reload cycle)
- `POST /api/control` → write action to a `control` table row (`start`/`stop`/`flatten`); trader polls this table

**P2-T4 — `api/main.py` WebSocket endpoint**
- `GET /ws/live` → WebSocket
- Server-side: poll SQLite `state` table every 500ms, diff against last sent value
- Push JSON message on change: `{"type": "state", "data": {...}}` or `{"type": "trade", "data": {...}}`
- Also push new trade rows as they appear in the trades table
- Handles multiple simultaneous browser connections (broadcast)

**P2-T5 — `api/Dockerfile`**
```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
```
- `requirements.txt`: `fastapi`, `uvicorn[standard]`, `pydantic`

**P2-T6 — Smoke test**
- Run api locally with trader's SQLite file as `DB_PATH`
- Confirm: `GET /api/state` returns live state from DB
- Confirm: WebSocket client receives a push within 1s of state row changing

---

## Phase 3 — UI Service

**What:** React SPA built with Vite, served by Nginx, connects to `api` WebSocket and REST.

### Atomic Tasks

**P3-T1 — Scaffold**
- `npm create vite@latest ui -- --template react-ts`
- Install: `chart.js`, `react-chartjs-2`, `lucide-react`
- Tailwind CSS for styling (utility-first, no component library dependency)
- `vite.config.ts`: proxy `/api` and `/ws` to `http://api:8000` in dev mode

**P3-T2 — `hooks/useLiveFeed.ts`**
- Opens WebSocket to `/ws/live`
- Reconnects on disconnect (3s backoff)
- Dispatches incoming messages into React state via `useReducer`
- Exports: `state`, `trades`, `isConnected`

**P3-T3 — `components/LivePanel.tsx`**
- Shows: `BID | ASK | SPREAD` (live from WS feed)
- Status badge: `WAITING` (grey) / `PENDING` (yellow) / `ACTIVE` (green) / `STOPPED` (red)
- If ACTIVE: Entry, Current SL, Unrealised P&L (colour-coded), Trailing: yes/no, Bars held

**P3-T4 — `components/SummaryBar.tsx`**
- Balance, Equity, Net P&L today (green/red), Trades today, Win rate today
- Values update from every WS state push

**P3-T5 — `components/TradeLog.tsx`**
- Sortable table: Time | Direction | Entry | Exit | Reason | Gross | Fee | Net
- Direction shown as coloured badge (BUY = green, SELL = red)
- Reason: SL (red), TRAIL (green), TIMEOUT (grey)
- Newest row highlighted for 3s on arrival

**P3-T6 — `components/EquityCurve.tsx`**
- Line chart (Chart.js) showing cumulative net P&L over time (from balance_snapshots)
- X-axis: time, Y-axis: cumulative P&L in USD
- Updates when new balance snapshot pushed via WS

**P3-T7 — `components/ConfigPanel.tsx`**
- Form with all config fields (contracts, pips, etc.)
- `Save` button → `PATCH /api/config`
- `Start` / `Stop` / `Flatten` buttons → `POST /api/control`
- Disabled while status is ACTIVE (prevent mid-trade param change)
- Shows "Config saved — takes effect between trades" confirmation toast

**P3-T8 — `ui/Dockerfile`**
```dockerfile
FROM node:20-alpine AS build
WORKDIR /app
COPY package*.json .
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
```
- `nginx.conf`: proxy `/api` and `/ws` to `http://api:8000`, serve React SPA otherwise

---

## Phase 4 — Docker Compose + Coolify Deploy

**What:** Wire all 3 services, shared volume, secrets, deploy to Coolify.

### Atomic Tasks

**P4-T1 — `docker-compose.yml`**
```yaml
services:
  trader:
    build: ./trader
    restart: always
    environment:
      - DELTA_ENV=${DELTA_ENV}
      - DELTA_API_KEY=${DELTA_API_KEY}
      - DELTA_API_SECRET=${DELTA_API_SECRET}
      - DELTA_SYMBOL=${DELTA_SYMBOL:-XAUTUSD}
      - DB_PATH=/data/oco.db
      - DRY_RUN=${DRY_RUN:-false}
    volumes:
      - delta_data:/data
    networks:
      - internal

  api:
    build: ./api
    restart: always
    environment:
      - DB_PATH=/data/oco.db
      - API_PORT=8000
    volumes:
      - delta_data:/data
    networks:
      - internal
    depends_on:
      - trader

  ui:
    build: ./ui
    restart: always
    ports:
      - "3010:80"
    networks:
      - internal
    depends_on:
      - api

volumes:
  delta_data:

networks:
  internal:
```

**P4-T2 — `.env.example`** (committed to repo, actual `.env` gitignored)
```
DELTA_ENV=testnet
DELTA_API_KEY=your_key_here
DELTA_API_SECRET=your_secret_here
DELTA_SYMBOL=XAUTUSD
DRY_RUN=true
```

**P4-T3 — `.gitignore` additions**
- `delta/.env`
- `delta/trader/__pycache__/`
- `delta/api/__pycache__/`
- `delta/ui/node_modules/`
- `delta/ui/dist/`

**P4-T4 — Coolify deploy steps**
1. Push `delta/` directory to main branch
2. In Coolify: New Resource → Docker Compose → point to `delta/docker-compose.yml`
3. Set environment variables in Coolify UI (never in repo): `DELTA_API_KEY`, `DELTA_API_SECRET`
4. Set `DRY_RUN=true` for first deploy
5. Add domain `delta.rohithuge.online` → mapped to `ui` service port 80
6. Deploy and confirm UI loads, state shows `STOPPED`
7. Switch `DRY_RUN=false` only after confirming state machine works in dry-run for 30 min

**P4-T5 — End-to-end validation checklist**
- [ ] `docker compose up` builds all 3 services without errors
- [ ] UI loads at configured domain
- [ ] WebSocket status indicator shows "connected" (green dot)
- [ ] Trader connects to Delta testnet WS (confirmed in trader logs)
- [ ] `POST /api/control {"action":"start"}` → trader transitions WAITING → PENDING within 1 M1 bar
- [ ] After 1 bar, buy_stop and sell_stop appear in state panel
- [ ] Price crosses stop level → ACTIVE state appears in UI with entry price
- [ ] Trailing SL ratchet visible in UI as peak updates
- [ ] Trade close → appears in TradeLog, equity curve updates
- [ ] `POST /api/control {"action":"stop"}` → trader transitions to STOPPED cleanly
- [ ] Coolify redeploy (rolling) does not lose open position (graceful shutdown handles it)

---

## Phase Dependency Map

```
P1 (trader) ──► P2 (api) ──► P3 (ui) ──► P4 (compose + deploy)
                                          ▲
                               Can start P4-T1 and P4-T2
                               in parallel with P3
```

P1 must be complete before P2 (api reads trader's DB schema).  
P2 must be complete before P3 (UI connects to api endpoints).  
P4 can be partially started (Compose file, .env.example) during P3.

---

## Implementation Prompts (send these one at a time)

> **Phase 1:** "Implement Phase 1 of the Delta trading app as described in delta/PLAN.md. Build all tasks P1-T1 through P1-T8 in order. Reuse experiments/delta/client.py and experiments/delta/ws.py as the base. Start with DRY_RUN mode. Do not build Phase 2 or 3 yet."

> **Phase 2:** "Phase 1 is done. Now implement Phase 2 (api service) as described in delta/PLAN.md, tasks P2-T1 through P2-T6. Use the SQLite schema already created by trader/db.py."

> **Phase 3:** "Phase 2 is done. Now implement Phase 3 (ui service) as described in delta/PLAN.md, tasks P3-T1 through P3-T8. The api is running at http://localhost:8000."

> **Phase 4:** "Phases 1–3 are done. Now implement Phase 4 as described in delta/PLAN.md — docker-compose.yml, .env.example, .gitignore additions, and walk me through the Coolify deploy steps."
