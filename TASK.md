# TASK.md — REPO-WIDE FREEZE NOTICE

**Status: 🛑 FREEZE IN EFFECT — READ BEFORE COMMITTING ANYTHING**

**Issued:** 2026-12-09
**Applies to:** every agent, worktree, and branch operating on this repository.
**Issued by:** the coordinating agent performing the repo unification.

---

## If you are an agent working on this repo, stop now

1. **Finish nothing half-written.** If you have uncommitted work, commit it to
   *your own branch* and push it. Do not leave a dirty tree.
2. **Do not commit to `main`.** It is being restructured right now.
3. **Do not delete, move, or rename any file.** Especially not under
   `experts/`, `services/`, `dashboard/`, `shared/`, `deploy/`, `scripts/oco/`.
4. **Do not start new work.** Wait for the resume notice.
5. **Confirm you have seen this file** to the human operator, with:
   - your branch / worktree name
   - whether your working tree is clean
   - any file you were mid-way through changing

Then wait. The human will tell you when to resume.

---

## What is happening

The repository is being **unified into a single product: the OCO strategy
platform**. It has accumulated several abandoned strategies, a separate
exchange product (Delta), and a large amount of analysis/scratch data.

The goal is that a fresh agent can open this repo and immediately understand
what is live, what is code, and what is dead weight — without reading 19
contradictory markdown files.

**The governing architecture rule** (this is now the law for this repo):

> All **strategy decisions** live in **MQL5**.
> All **orchestration, persistence and UI** live in **Python**.
> The bridge is **optional infrastructure, never a decision-maker**.

The enforcement test for any future change:

> *If you deleted the dashboard entirely, would the strategy still trade
> correctly?* If yes, the boundary is right. If no, a decision leaked out of MQL5.

OCO passes this test. Nothing else in the repo does.

Read `UNIFIED_ARCHITECTURE_PLAN.md` for the full reasoning.

---

## Safety nets — already pushed, verified on origin

These exist **before** any deletion happens. Nothing removed from `main` can be
lost; it is recoverable from all of the following:

| Ref | SHA | Contains |
|---|---|---|
| `archive/pre-unification-2026-12-09` | `649be66` | **full frozen snapshot** of the repo |
| tag `pre-unification-2026-12-09` | `09c2cd4` → `649be66` | same snapshot, permanent |
| `feat/delta-exchange` | `c556f62` | Delta product, promoted to repo root |

Recover any deleted file with:

```bash
git log --all --oneline -- path/to/thing     # find where it lived
git show archive/pre-unification-2026-12-09:path/to/thing
git checkout archive/pre-unification-2026-12-09 -- path/to/thing
```

---

## Branch policy from here

| Branch | Owner | Rule |
|---|---|---|
| `main` | coordinating agent | OCO-only. Do not push during the freeze. |
| `archive/pre-unification-2026-12-09` | nobody | **Read-only museum.** Never commit to it. |
| `feat/delta-exchange` | Delta agent | Active. Delta work continues here, independently. |

**Delta is not part of this cleanup.** It has its own branch and its own agent.
Leave it alone.

**Other agents:** if your work is unrelated to OCO and unrelated to Delta, put
it on your own named branch and stop touching `main`.

---

## What will be removed from `main`

Every item below exists on `archive/pre-unification-2026-12-09` and the tag.
Counts are tracked files.

### Services — 6 of 9 directories (only 2 are live)

| Service | Status | Container RAM |
|---|---|---|
| `services/oco-control/` | ✅ **KEEP — core** | 64 MB |
| `services/backtest-runner/` | ✅ **KEEP** | — |
| `services/mt5-bridge/` | ⚠️ keep for now (balance/candles) | 41 MB |
| `services/candle-feed/` | ❌ remove | 28 MB |
| `services/strategy-ema-scalp/` | ❌ remove | 50 MB |
| `services/strategy-liq-sweep/` | ❌ remove | 50 MB |
| `services/strategy-ob-fvg/` | ❌ remove | 50 MB |
| `services/executor/` | ❌ remove | 30 MB |
| `services/shadow-tracker/` | ❌ remove | 30 MB |

Also removes `redis` from `docker-compose.yml` — only `candle-feed` used it.

### Source trees — 6 directories

| Path | Tracked | Why |
|---|---:|---|
| `backtesting/` | **265** | superseded by `services/backtest-runner/` |
| `analysis/` | **96** | scratch diagnostics; the useful script moves to `tools/analysis/` |
| `scripts/delta_*.py` | 27 | Delta-specific; lives on `feat/delta-exchange` |
| `experiments/` | 23 | abandoned experiments |
| `archived/` | 29 | dead POCs |
| `delta/` | 37 | lives on `feat/delta-exchange` |

Plus root clutter: `Xm boot .mq5`, `prmpt.txt`, `details.json`,
`VANTAGE_ANALYSIS.md`, `DELTA_EXCHANGE.md`, `DELTA_HANDOFF.md`.

### Documentation — 19 root `.md` files down to 4

**Keep:**
```
TASK.md                          (this file)
UNIFIED_ARCHITECTURE_PLAN.md     (the plan + the architecture rule)
DUAL_INSTANCE_PLAN.md            (provisioning reference — still accurate)
STRATEGY.md                      (the strategy specification)
```

**Archive (move to `docs/archive/`, do not delete outright):**
```
AGENT_HANDOFF.md            DASHBOARD_REVAMP_PLAN.md
DELTA_EXCHANGE.md           DELTA_HANDOFF.md
MQL5_EA_MIGRATION_PLAN.md   OCO_HANDOFF.md
OCO_MQL5_PLAN.md            PLATFORM_PLAN.md
SERVERREQ.md                SKYRISS_MIGRATION.md
STRATEGY_AGENT_PROMPT.md    TODO.md
UBUNTU_MIGRATION.md         VANTAGE_ANALYSIS.md
VANTAGE_LOSS_DIAGNOSIS.md
```

These contradict each other and mislead new agents. They are historical
records, not instructions.

---

## What must NOT be touched

If your work depends on any of these, it survives:

```
experts/OCO_Strategy.mq5        experts/oco/*.mqh
experts/OCO_Tester.mq5          experts/MT5Bridge.mq5
services/oco-control/           services/backtest-runner/
dashboard/                      shared/
deploy/mt5-vps/                 scripts/oco/
config/brokers/                 (new — broker profiles, coming)
```

`experts/xm/` and `experts/skyriss/` are **under review** — do not delete them,
do not depend on them. Skyriss holds the only FOK-only broker fix.

---

## Live systems that this work must not disturb

These are **running in production right now**. Repository cleanup is a git
operation only; it must not restart, stop, or redeploy anything without
explicit human approval.

| System | Where | State |
|---|---|---|
| MT5 instance A (Vantage, 26396767) | mt5 VPS | **ACTIVE — trading** |
| MT5 instance B (Winprofx, 30275694) | mt5 VPS | DISARMED |
| `oco-control-a` :8090 | mt5 VPS | running |
| `oco-control-b` :8100 | mt5 VPS | running |
| `backtest-runner` :8091 | mt5 VPS | idle |
| dashboard | srv (Coolify) | deployed |

**Do not run `docker compose down`, do not redeploy Coolify, do not stop
containers.** Container removal is a separate, approved step performed after a
24-hour soak.

---

## Sequencing — what happens and in what order

```
DONE   commit + push all local changes            main @ 649be66
DONE   tag + archive branch pushed                verified on origin
DONE   Delta promoted to its own branch           feat/delta-exchange @ c556f62

FREEZE ← you are here

PENDING (blocked on human confirmation)
  1.  remove Delta + scripts/delta_*.py from main
  2.  remove 6 unused services + redis from compose
  3.  archive 15 stale .md files to docs/archive/
  4.  remove backtesting/ analysis/ experiments/ archived/
  5.  move analysis/broker-compare/*.py -> tools/analysis/
  6.  verify after each step: compose config, npm build, python import
  7.  tag v1-unified
```

**Nothing in the PENDING list runs until the human confirms.** This file is the
contract for that.

---

## For the agent that resumes this work

Read in this order:

1. `TASK.md` — this file
2. `UNIFIED_ARCHITECTURE_PLAN.md` §0 (current state), §1 (the rule), §6 (deletions)
3. `DUAL_INSTANCE_PLAN.md` — only if touching provisioning

Rules for the cleanup:

- **One commit per concern.** Six deletions = six commits. A wrong step reverts
  one commit, not the whole cleanup.
- **Verify after every commit**: `docker compose config --quiet`,
  `npm run build` (in `dashboard/frontend`), `python -c "import app"`.
- **Never delete the last copy of anything.** Check
  `git cat-file -e archive/pre-unification-2026-12-09:path` first.
- **Do not touch live containers** during the git cleanup.

---

*This notice is authoritative until superseded by a `TASK.md` update or a
resume instruction from the human operator.*
