# Unified Architecture Plan

**Goal:** one platform, one rule, no stale code. OCO-only, built to scale to 5+
broker accounts without repeating the setup ritual each time.

**Status:** plan only. Nothing executed.

---

## 0. Verified current state

### Repo

```
658 tracked files

backtesting     265    analysis        80    scripts      63
dashboard        56    delta           37    services     33
archived         29    experiments     23    experts      21
agents           11    shared           8    deploy        5

19 root-level .md files
untracked but on disk: runs/ (179 MB), analysis/ (146 MB), archived/ (64 MB)
```

### services/ — 9 directories, only 2 in use

| Service | Used by OCO? | Container RAM |
|---|---|---:|
| `oco-control` | ✅ **core** | 64 MB native (not Docker) |
| `backtest-runner` | ✅ keep | — native |
| `mt5-bridge` | ⚠️ balance/candles only | 41 MB |
| `candle-feed` | ❌ | 28 MB |
| `strategy-ema-scalp` | ❌ | 50 MB |
| `strategy-liq-sweep` | ❌ | 50 MB |
| `strategy-ob-fvg` | ❌ | 50 MB |
| `executor` | ❌ | 30 MB |
| `shadow-tracker` | ❌ | 30 MB |

**~239 MB of containers doing nothing**, plus `redis` (4 MB) that only exists for
`candle-feed`.

### experts/ — 3 builds, 1 needed per account

```
experts/OCO_Strategy.mq5      vanilla  ← the Vantage build, proven
experts/OCO_Tester.mq5        vanilla tester
experts/oco/*.mqh             vanilla headers
experts/MT5Bridge.mq5         bridge  ← needed only for balance

experts/xm/                   XM-specific   (not deployed)
experts/skyriss/              Skyriss-specific (not deployed)
```

### VPS — 2 instances live

| | A | B |
|---|---|---|
| Prefix | `/root/.mt5` 4.1 GB | `/root/.mt5-b` 3.2 GB |
| Display / VNC | `:99` / 5900 | `:100` / 5901 |
| Account | 26396767 Vantage HEDGE | 30275694 Winprofx HEDGE |
| OCO EA | 8003 ACTIVE | 8013 DISARMED |
| Bridge | 8002 **DOWN** | 8012 ✅ |
| Control | 8090 ✅ | 8100 ✅ |

Memory: 1759 MB used / 1640 available of 3399. Disk 18/77 GB.

### Dashboard — 1526 lines, 7 pages, 8 components

Multi-account proxy **is deployed** (`/api/oco/accounts` returns 200 with both).

**But: no authentication whatsoever.** Only outbound service tokens
(`OCO_API_TOKEN`, `BACKTEST_API_TOKEN`). Anyone reaching
`https://mt5.qdeploy.online` can read state and **enable/disable trading**.

That is the single biggest production gap.

---

## 1. The architecture rule — made concrete

Your rule, stated as enforceable law:

> **All strategy decisions live in MQL5. All orchestration, persistence and UI live
> in Python. The bridge is optional infrastructure, never a decision-maker.**

Concretely, this means three layers with hard boundaries:

```
┌─────────────────────────────────────────────────────────────┐
│  MQL5  (strategy)            one .ex5 per broker build       │
│    entry, OCO cancel, trailing, partials, timeout            │
│    exposes: /state /config /orders /positions /trades        │
│    DECIDES. Cannot be reasoned about from outside.           │
└─────────────────────────────────────────────────────────────┘
              ▲ HTTP (tailscale only)
┌─────────────────────────────────────────────────────────────┐
│  Python control plane        one per instance                │
│    oco-control: poll, persist, categorise events             │
│    DECIDES NOTHING. Mirrors and records only.                │
└─────────────────────────────────────────────────────────────┘
              ▲ HTTP
┌─────────────────────────────────────────────────────────────┐
│  Dashboard (srv)             one, multi-account               │
│    auth, instance manager, config editor, trade history      │
│    ORCHESTRATES. Never computes a trade.                     │
└─────────────────────────────────────────────────────────────┘

MT5Bridge ──── side car ──── account/balance/candles only
                             nothing depends on it for strategy
```

**The enforcement test** for any future change: *if you deleted the dashboard
entirely, would the strategy still trade correctly?* If yes, the boundary is
right. If no, a decision leaked out of MQL5.

Today OCO passes that test. Nothing else in the repo does.

### Why the bridge should become optional

The one thing the dashboard still needs from `MT5Bridge` is **balance and
account info**, and that is why A shows "offline" while its strategy works:

```
/api/health       → mt5-bridge:8000 → EA 8002  ❌  "bridge": false
/api/oco/state    → oco-control:8090 → EA 8003 ✅  ACTIVE
```

**Fix:** add `/account` to the OCO EA's own `BridgeServer.mqh` (~10 lines,
`AccountInfoDouble` calls it already has access to). Then `oco-control` serves
balance, the dashboard reads everything from ports 8003/8013, and `MT5Bridge`
becomes genuinely optional — used only by legacy candle consumers.

That removes a whole class of "offline but trading" confusion and kills the
`MT5_BRIDGE_URL` dependency.

---

## 2. Broker profiles — the thing that actually differs

You correctly identified that brokers need different scripts and constraints.
Today that knowledge lives in prose in three separate .md files. It should be data.

### Verified differences across the four brokers used so far

| | Vantage | Winprofx | Skyriss | XM |
|---|---|---|---|---|
| Symbol name | `XAUUSD` | `XAUUSD` | `XAUUSD.c` | `GOLD.i#` |
| Contract | 100 oz | 100 oz | **1 oz** | 100 oz |
| Account ccy | USD | USD | **CNT** | USD |
| `point` | 0.01 | 0.01 | 0.01 | 0.01 |
| `stops_level` | **70** | **70** | 5 | 0 |
| `filling_mode` | — | 2 IOC | **1 FOK** | 2 IOC |
| Spread median | ~29 pts | ~17 pts | 20 pts | 26 pts |
| Margin mode | HEDGE | HEDGE | HEDGE | HEDGE |
| Min trail | ≥7 pips | ≥7 pips | 0.5 pips | 0 |

### The rule this implies

```
trail_activation_pips  >=  max(stops_level_points / pip_points, 2*spread, 3)
trail_distance_pips    ==  trail_activation_pips     (first step lands at entry)
initial_sl_pips        >   trail_activation_pips
```

Vantage needs `act = dist = 7` because of `stops_level = 70`.
Skyriss works at `act = dist = 2`. **Same code, different profile.**

### Proposal: a broker profile file

```
config/brokers/
  vantage.yaml
  winprofx.yaml
  skyriss.yaml
  xm.yaml
```

```yaml
# config/brokers/vantage.yaml
name: Vantage Markets
server: VantageMarkets-Demo
symbol: XAUUSD
build: vanilla            # which experts/ tree to deploy
constraints:
  margin_mode: HEDGE
  stops_level_points: 70
  filling_mode: auto
  contract_size: 100
derived:
  pip_points: 10
  trail_activation_pips: 7
  trail_distance_pips: 7
  initial_sl_pips: 15
  max_spread_points: 40
```

`derived` is computed by a validator, not hand-typed — so a new broker gets
correct geometry automatically, and an impossible combination is rejected at
provision time rather than discovered as 1,100 `10016 Invalid stops` in the logs.

**This single file replaces the tribal knowledge in SKYRISS_MIGRATION.md,
VANTAGE_ANALYSIS.md and half of DUAL_INSTANCE_PLAN.md.**

---

## 3. Instance Manager — what it shows

One page, one row per instance. This is the deliverable you asked for.

### Per-instance card

```
┌──────────────────────────────────────────────────────────────────┐
│ 26396767 · Vantage Markets                        ● HEALTHY      │
│ ──────────────────────────────────────────────────────────────── │
│ Account      VantageMarkets-Demo · HEDGE · 1:500 · USD           │
│ Balance      1,340.82        Equity 1,340.82      Free 1,340.82  │
│ Strategy     ACTIVE · group g2839 · ATR 17.6 pips               │
│ Position     BUY 0.05 @ 3781.85  SL 3780.85  +0.00              │
│ Pending      —                                                   │
│ Config       lots 0.05 · sl 10 · act 2 · dist 2 · spread≤40     │
│ Build        OCO_Strategy (vanilla) · pip_points 10              │
│ Constraints  stops_level 70 · HEDGE · XAUUSD · 100 oz           │
│ Services     EA 8003 ✅   bridge 8002 ❌   control 8090 ✅       │
│ Uptime       3d 4h · last trade 41s ago · trades today 27       │
│                                                                  │
│  [Enable] [Disable] [Reset] [Edit config] [Logs] [Reprovision]  │
└──────────────────────────────────────────────────────────────────┘
```

### Health must be computed, not inferred from one port

**Today's bug in one line:** the dashboard shows "offline" because 8002 is down,
even though 8003 is trading. Health should be a **composite score**:

```
HEALTHY    EA responds + account connected + tick fresh (<300s)
           + state != ERROR
DEGRADED   EA responds but: tick stale, or bridge down, or state == ERROR
OFFLINE    EA does not respond
UNKNOWN    never polled yet
```

Show *why*, not just a colour:

```
● DEGRADED   EA ok · tick 812s stale · bridge 8002 down
```

That one line would have explained every confusing status this week.

### A per-cycle health payload

```json
{
  "login": "26396767",
  "label": "Vantage",
  "health": "DEGRADED",
  "reasons": ["bridge_down", "tick_stale"],
  "account": {"server": "...", "margin_mode": "HEDGE",
              "currency": "USD", "balance": 1340.82,
              "equity": 1340.82, "leverage": 500},
  "strategy": {"state": "ACTIVE", "enabled": true, "atr_pips": 17.59,
               "trade": {...}, "legs": [], "last_error": ""},
  "config": {...},
  "build": {"expert": "OCO_Strategy", "pip_points": 10, "variant": "vanilla"},
  "constraints": {"symbol": "XAUUSD", "stops_level": 70,
                  "filling_mode": 2, "contract_size": 100},
  "services": {"ea": true, "bridge": false, "control": true},
  "metrics": {"trades_today": 27, "net_today": 12.4,
              "last_trade_age_s": 41, "uptime_s": 273600}
}
```

---

## 4. Authentication and authorisation

Currently there is **none**. This is the production blocker.

### Recommended shape — minimal, not enterprise

| Layer | Choice | Why |
|---|---|---|
| User login | Single admin user, bcrypt hash in env | one operator today |
| Session | Signed HTTP-only cookie (itsdangerous) | no DB session table |
| API auth | Same cookie, CSRF token for mutations | no separate token scheme |
| Service-to-service | existing bearer tokens (keep) | already works |
| Transport | Coolify TLS (already) | no change |

**Two roles is enough:**

```
viewer    read everything, mutate nothing
operator  + enable/disable/reset/config
```

Even better: put `enable/disable` behind a **confirmation token** so an
accidental click cannot arm a live account. Given this trades real money, that
guardrail is worth more than a role system.

### What must be protected

```
POST /api/oco/{login}/control/enable     ← arms live trading
POST /api/oco/{login}/control/disable
POST /api/oco/{login}/config             ← changes risk parameters
POST /api/provision                      ← creates instances
GET  /api/oco/{login}/trades             ← financial data
```

Everything else can be viewer-accessible.

### Migration path with zero downtime

1. Add auth **in front of** existing routes; if no cookie → redirect to login
2. Add a `?token=` bypass for one week so scripts keep working, then remove
3. Verify `/api/health` stays public (Coolify healthcheck needs it)

---

## 5. Production provisioning — removing the ritual

This is the piece that makes growth cheap. Detailed design already exists in
DUAL_INSTANCE_PLAN.md §7; here is the consolidated version.

### Golden prefix

```
/opt/mt5-golden/
  drive_c/Program Files/MetaTrader 5/      MT5 installed, WebView2 disabled
  MQL5/Experts/OCO_Strategy.ex5            vanilla build pre-installed
  MQL5/Profiles/Charts/Default/
     chart01.chr     OCO_Strategy on XAUUSD,M1   Port=8003
     chart02.chr     MT5Bridge  on XAUUSD,M1     Port=8002
  Config/common.ini    [Experts] Enabled=1, Login=0, Server=
  Common/Files/oco_config.ini   validated geometry
```

Frozen once, reused forever. **This is what guarantees the `.set` file is never
forgotten** — the single mistake that caused the `pip_points=1` cascade.

### Two commands per account

```bash
mt5-provision.sh <id> <symbol>       # stages 0-2, ends at a login screen
#   ... you log in once via VNC ...
mt5-finish.sh <id> <login>           # stages 3-5, pins login, verifies, disarms
```

### Stage gates (from the error analysis)

| Stage | Hard assertions |
|---|---|
| 0 Preflight | RAM ≥1200 MB, disk ≥8 GB, ports free, no stale prefix |
| 1 Prepare | copy golden, purge identity, write configs from `id` |
| 2 Start | PID exists (not just `systemctl is-active`) |
| 3 Login | `login != 0`, `margin == HEDGE`, symbol exists, tick age <300 s |
| 4 Attach | `pip_points == 10`, `entry_distance == 1.00`, `magic == 234999`, ports match |
| 5 Verify | `/health ok`, `state == DISARMED`, `atr_pips > 0` |
| 6 Watchdog | 60 s loop, auto-restart, alert on `state == ERROR` (never auto-clear) |

Each gate prints PASS/FAIL and **stops the pipeline at that point**. No
half-built instances.

### VNC inside the dashboard

```
VPS:   x11vnc -display :N -localhost -rfbport 5900+N
       websockify 6080+N 127.0.0.1:5900+N
srv:   dashboard route /vnc/{id} → proxy wss to 100.97.125.90:6080+N
       iframe with noVNC, autoconnect
```

Then provisioning is: click **New Instance** → VNC pane opens in the browser →
log in → **Finish** → healthy. No SSH tunnel, no separate client.

---

## 6. What to delete, what to keep

### Keep

```
experts/OCO_Strategy.mq5        + oco/*.mqh        vanilla build
experts/OCO_Tester.mq5                             tester
experts/MT5Bridge.mq5                              balance/candles only
services/oco-control/                              core
services/backtest-runner/                          validate new brokers
dashboard/                                          UI + API
shared/                                             db helpers, schema
deploy/mt5-vps/                                     units, env templates
scripts/oco/            keep: sweep, gen_tester_ini, run_tester, parse_csv,
                              compare_csv, verify_account
config/brokers/         NEW - broker profiles
DUAL_INSTANCE_PLAN.md   keep as the provisioning reference
STRATEGY.md             keep - the strategy spec
```

### Delete from `main` (preserved on the archive branch)

**Services (6 dirs, ~239 MB of running containers):**
```
services/candle-feed/
services/strategy-ema-scalp/
services/strategy-liq-sweep/
services/strategy-ob-fvg/
services/executor/
services/shadow-tracker/
```
Plus their blocks in `docker-compose.yml`, and `redis` (only candle-feed uses it).

**Broker builds not deployed:**
```
experts/xm/             preserved on branch, not needed on main
experts/skyriss/        preserved on branch (has the FOK fix worth keeping)
```
> Decision needed: keep `skyriss/` because it documents the FOK-only fix, or move
> it to `docs/builds/` as a record. I'd keep it — it is the only working example of
> a non-IOC build.

**Delta stack (separate project, 37 files + 3 containers = 71 MB):**
```
delta/
experiments/delta/
```
> Confirm it is retired before deleting.

**Stale docs (19 root .md files → 4):**
```
KEEP     DUAL_INSTANCE_PLAN.md   STRATEGY.md
         OCO_HANDOFF.md          UNIFIED_ARCHITECTURE_PLAN.md (this)
ARCHIVE  the other 15, especially:
         AGENT_HANDOFF.md  DASHBOARD_REVAMP_PLAN.md  DELTA_*.md
         PLATFORM_PLAN.md  MQL5_EA_MIGRATION_PLAN.md  OCO_MQL5_PLAN.md
         SKYRISS_MIGRATION.md  UBUNTU_MIGRATION.md
         VANTAGE_ANALYSIS.md  SERVERREQ.md  TODO.md
         STRATEGY_AGENT_PROMPT.md  OCO_HANDOFF.md (merge first)
```
Most contradict each other and are what confuses the next agent.

**Analysis and scratch data:**
```
DELETE from git    analysis/ (80 tracked files; 146 MB on disk)
                   backtesting/ (265 tracked files — superseded by services/backtest-runner)
                   experiments/ (23 tracked, non-Delta)
                   archived/ (29 tracked)
                   'Xm boot .mq5', prmpt.txt, details.json, VANTAGE_ANALYSIS.md
```
`analysis/broker-compare/*.py` is worth keeping — it produced the slippage and
trail analysis. Move the **scripts** to `tools/analysis/`, drop the CSV payloads.

### Net effect

```
tracked files   658 → ~120
root .md          19 → 4
services           9 → 3   (oco-control, backtest-runner, mt5-bridge)
containers     11+ → 3-4
srv RAM        239 MB freed
```

---

## 7. Git strategy — exactly as you described

```
1.  git checkout main
    git pull

2.  git checkout -b archive/pre-unification-2026-12-08
    git push -u origin archive/pre-unification-2026-12-08
    ↑ full working tree preserved here, pushed, before anything is removed

3.  git checkout main

4.  Remove in small commits, one concern each:
      4a  docs:   delete 15 stale .md, keep 4
      4b  svc:    delete 6 unused services + compose blocks + redis
      4c  exp:    move experts/xm + experts/skyriss to archive decision
      4d  delta:  delete delta/ and its containers
      4e  data:   delete analysis/ backtesting/ experiments/ archived/
      4f  tools:  promote analysis/broker-compare/*.py → tools/analysis/

5.  Verify after each commit:
      docker compose config      (compose still valid)
      npm run build              (frontend still builds)
      python -c "import app"     (dashboard imports)

6.  Tag the result:
      git tag v1-unified
      git push origin main --tags
```

**Why one commit per concern:** if step 4c turns out to be premature, you revert
one commit, not the whole cleanup.

**Before step 4b, drain the containers:**
```bash
docker compose stop candle-feed strategy-ema-scalp strategy-liq-sweep \
                    strategy-ob-fvg executor shadow-tracker redis
# observe 24 h on the running stack, then remove the service definitions
```
Removing definitions while containers run leaves Coolify in a confused state.

**Nothing is lost.** `archive/pre-unification-2026-12-08` keeps every file, and
`git log --all -- path/to/file` recovers anything afterwards.

---

## 8. Phased execution

| Phase | Work | Risk | Depends on |
|---|---|---|---|
| **P0** | Restore `MT5Bridge` on 8002 (A) | none | — |
| **P0** | Set B's geometry to `sl 15 / act 7 / dist 7` | none (disarmed) | — |
| **P1** | Archive branch pushed | none | — |
| **P2** | Docs prune on main (4a) | none | P1 |
| **P3** | Add `/account` to OCO EA → bridge optional | low, needs recompile | — |
| **P4** | Instance Manager page + composite health | none, additive | P3 |
| **P5** | Auth (cookie session, 2 roles, confirm-to-arm) | **medium — live route change** | P4 |
| **P6** | Broker profile YAML + validator | none | — |
| **P7** | Golden prefix + provision/finish scripts | none until used | P6 |
| **P8** | noVNC inside dashboard | none | P7 |
| **P9** | Container + service removal (4b–4e) | **medium — destructive** | P2, 24 h soak |
| **P10** | Scale to accounts 3–5 | — | P7 |

**Parallelisable:** P3 / P6 can run alongside P4. P9 must be last and only after
24 hours of the lean stack running clean.

**P5 is the only phase that can break the running system.** It changes the auth
of live routes. Do it in isolation, with the bypass token, on a working day.

---

## 9. Decisions I need from you

1. **`experts/xm/` and `experts/skyriss/`** — delete from main, or move to
   `docs/builds/` as reference? I lean keep: skyriss holds the FOK-only fix.

2. **Delta stack** — retired? It is a separate product (37 files, 3 containers).
   Deleting it from main is the largest single reduction after `backtesting/`.

3. **`backtesting/`** — 265 tracked files, 27.8 MB. Superseded by
   `services/backtest-runner`. Confirm it is dead.

4. **Auth scope** — single admin user with a confirm-to-arm guard, or do you
   need real multi-user with roles from day one?

5. **Bridge fate** — once OCO exposes `/account`, do you still want
   `MT5Bridge` running for the candle chart, or drop it entirely?

6. **Broker profiles** — should `derived` values be auto-computed from
   `constraints` (my recommendation), or hand-set per broker with validation?

---

## 10. The one-sentence summary

Delete 80% of the repo behind a pushed archive branch, make the bridge optional by
adding `/account` to the OCO EA, add a composite-health Instance Manager with real
auth, then make provisioning a golden-prefix copy plus one VNC login — so a new
broker account goes from "an evening of poking" to two commands and a browser tab.

---

*Authored 2026-12-08 from live measurements on both servers. No changes made.*

---

## 11. Delta branch plan — added 2026-12-09

**Context:** The unified plan marks `delta/` and `experiments/delta/` for deletion from `main` (§6, P9/step 4d), but that deletion is blocked by the open question in §9 point 2: *"Delta stack — retired?"*. Rather than delete it, the right move is to give Delta its own branch so it can be developed independently, then removed from `main` cleanly once the branch confirms the code survives there.

### Why a separate branch, not deletion

- Delta Exchange bot is a **separate product** (different exchange, different language stack, its own docker-compose). It doesn't belong on the MT5/MQL5 main branch.
- The backtest analysis this session just completed (`analysis/backtest_delta_oco.py`, `analysis/btc_oco_analysis.py`) showed BTC OCO is worth pursuing — 78%+ WR on real Delta prod data with dynamic cooldown. The code is not dead; it just shouldn't live on `main`.
- Moving to a branch preserves full git history (no `--orphan`), all files are still accessible, and the branch can diverge from `main` freely.

### Branch name

```
feat/delta-exchange
```

### Exact steps

```bash
# 1. Make sure main is clean and pushed
git checkout main
git pull

# 2. Create the Delta branch from current main tip
#    (this preserves all history — delta/ code traces back through main's log)
git checkout -b feat/delta-exchange
git push -u origin feat/delta-exchange

# 3. On feat/delta-exchange: restructure delta/ to repo root
#    The delta/ subdirectory becomes the working root of the branch.
#    Move its contents up one level so the branch feels self-contained:

git mv delta/trader    trader
git mv delta/api       api
git mv delta/ui        ui
git mv delta/docker-compose.yml  docker-compose.delta.yml   # rename to avoid clash
git mv delta/.env.example  .env.example.delta
git mv delta/PLAN.md   DELTA_PLAN.md
rmdir delta   # now empty

#    Also keep the Delta scripts and analysis:
#    scripts/delta_*.py          → stay at scripts/ (unchanged)
#    analysis/backtest_delta_oco.py  → stays (unchanged)
#    analysis/btc_oco_analysis.py    → stays (unchanged)
#    experiments/delta/              → stays (unchanged)

git add -A
git commit -m "refactor(delta): promote delta/ to repo root on feat/delta-exchange branch"
git push

# 4. Back on main — delta/ still exists, nothing deleted yet
git checkout main
# DO NOT delete delta/ on main until P9 is ready (§8) and
# feat/delta-exchange has been verified as self-contained and deployed
```

### What the feat/delta-exchange branch looks like after step 3

```
feat/delta-exchange root:
  trader/           delta trader (engine, config, db, ws)
  api/              delta REST API
  ui/               delta frontend
  docker-compose.delta.yml
  .env.example.delta
  DELTA_PLAN.md
  scripts/delta_*.py          (unchanged)
  analysis/backtest_delta_oco.py
  analysis/btc_oco_analysis.py
  experiments/delta/
  UNIFIED_ARCHITECTURE_PLAN.md  (this file, for reference)
  — MT5/MQL5/services/dashboard code also present (inherited from main)
  — a future agent can delete the MT5 half from this branch if desired
```

### Code changes still needed on feat/delta-exchange before paper trading

The backtest analysis (§session context) identified three files that need changes before the live bot trades BTC at candle level:

| File | Change | Why |
|---|---|---|
| `trader/config.py` | `PIP=0.50`, `BASE_QTY=0.001`, `FEE_RATE=0.0005`, `bar_resolution_secs=300`, `cooldown_bars=10`, `trail_activation=12`, `trail_distance=8`, `SL=20` | XAUTUSD constants are wrong for BTC linear perp |
| `trader/engine.py` | Change `minute = ts // 60` → `ts // bar_resolution_secs`; fix P&L formula to `pips × pip × base_qty × contracts`; add 10-bar cooldown counter; add weekday filter (skip Sat/Sun) | Currently 1-minute bars, wrong P&L, no cooldown |
| `trader/db.py` | Add columns `bar_resolution_secs INTEGER DEFAULT 300` and `cooldown_bars INTEGER DEFAULT 10` | Schema doesn't have them yet |

No other files need changes. `delta_ws.py` and `main.py` are correct as-is (just change `DELTA_SYMBOL` default to `BTCUSD` in `main.py` and docker-compose).

### When to delete delta/ from main

Per §8 P9, deletion happens **last**, after:
- `feat/delta-exchange` is pushed and self-contained (this plan executed)
- 24-hour soak on the lean `main` stack (not applicable here, but keep the pattern)
- `experiments/delta/` confirmed not referenced by anything on main

Then on `main`:
```bash
git rm -r delta/ experiments/delta/
git commit -m "chore: remove delta stack from main (lives on feat/delta-exchange)"
```

### Verification checklist for the next agent

- [ ] `feat/delta-exchange` branch exists and is pushed
- [ ] `git log --oneline feat/delta-exchange | head -5` shows the restructure commit
- [ ] `trader/engine.py` exists at root (not `delta/trader/engine.py`)
- [ ] `docker-compose.delta.yml` exists at root with BTCUSD symbol
- [ ] `analysis/btc_oco_analysis.py` is present and runnable (`python analysis/btc_oco_analysis.py` fetches real Delta API candles)
- [ ] `main` branch still has `delta/` untouched (deletion deferred)
- [ ] The three code changes in the table above are applied on `feat/delta-exchange`
- [ ] `DRY_RUN=true` test passes: bot starts, subscribes to BTCUSD ticks, logs state transitions, places no real orders
- [ ] Security constraints are intact: `delta_live_testnet.py` hard-exits if `DELTA_ENV != testnet`; `.env` is gitignored; API keys only in Coolify env vars

*Branching plan authored 2026-12-09. No git commands executed yet.*
