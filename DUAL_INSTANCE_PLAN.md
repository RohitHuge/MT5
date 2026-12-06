# Dual-Instance MT5 Setup — Phased Plan

**Target:** two MT5 instances on `ssh mt5`, two separate broker accounts, both
monitored from the single dashboard on `ssh srv`.

**Status:** Phase 1 ✅ complete (reboot-tested). Phase 2 ✅ complete.
Phases 3–7 pending.

### Progress tracker

| Phase | State | Notes |
|---|---|---|
| 1 — systemd units | ✅ **DONE** | reboot-tested, all services return unattended |
| 2 — instance B prefix | ✅ **DONE** | 3.2 GB prefix, identity purged, both instances running |
| 3 — VNC logins | ✅ **DONE** | A=26396767 Vantage (HEDGE), B=30275694 Winprofx (HEDGE), both pinned in `common.ini` |
| 4 — instance config | ✅ **DONE** | symbols `XAUUSD` on both, bridge ports 8002/8012 |
| 5 — verification | ✅ **8/8 PASS** | restarted and re-authenticated; see Phase 5 result below |
| 6 — dashboard code | ✅ **DONE** | committed `a56da10`, backend 1526 lines, frontend builds |
| 7 — deploy | ⬜ **NEXT** | needs Coolify env `OCO_ACCOUNTS` + deploy |

### Phase 5 — verified result (2026-12-06 15:38)

```
                       INSTANCE A              INSTANCE B
display / VNC          :99 / 5900              :100 / 5901
login                  26396767                30275694
broker                 Vantage Markets (Pty)   Winprofx Limited
server                 VantageMarkets-Demo     Winprofx-Live
access server          AS05                    —
account type           DEMO                    DEMO
margin mode            HEDGE ✅                HEDGE ✅
balance                1337.20 USD             10000.00 USD
symbol                 XAUUSD                  XAUUSD
build loaded           OCO_Strategy (vanilla)  OCO_Strategy (vanilla)
MT5Bridge              8002 ✅                 8012 ✅
OCO EA                 8003 ✅                 8013 ✅
oco-control            8090 ✅                 8100 ✅
strategy state         DISARMED                DISARMED
last_error             ""                      ""
```

Restart test on A passed — `15:38:11 '26396767': authorized on VantageMarkets-Demo
through AS05` after `systemctl restart mt5-a`, with the balance intact. The
`common.ini` pin works, so a reboot or service restart no longer drops the login.

Both agents healthy on 8090/8100 (`ea_ok: true`).

### Phase 5 — the netting scare and its resolution

First login attempt landed on a **netting** demo:

```
26396767 - VantageMarkets-Demo: Demo Account - Netting
```

`OcoStrategy.mqh:755` refuses netting, and on netting the second OCO leg becomes a
reversal of the first rather than a sibling. Re-login selected a **hedging** demo
and the title now reads `Hedge`. No code change was needed — the strategy was
always correct to refuse netting.

**Rule for any future account:** the title bar must say `Hedge`. Netting accounts
cannot run this strategy.

### Phase 3 — the login-loss root cause (worth remembering)

Two distinct failures happened here, and only one was a credentials problem:

1. **A reverted to Skyriss on every restart.** `common.ini` still held
   `Login=37177 / SkyrissSecurities-Trade` from the earlier migration.
2. **A then failed with `authorization … failed (Invalid account)`.** After
   pointing `common.ini` at `26396767` there was no matching saved credential —
   `accounts.dat` was still the 16,721-byte file copied from the Vantage archive
   and had never been rewritten. Result: `terminal_connected: false`,
   `balance 0.00`, and a `/tick` frozen three days in the past.

Fix was a **targeted auth reset**, not a prefix rebuild:

```bash
systemctl stop mt5-a
rm  ".../MetaTrader 5/Config/accounts.dat"     # back up first
# common.ini -> Login=0 / Server=   (stops the retry loop)
systemctl start mt5-a                          # neutral login screen
# then log in through VNC, which rewrites accounts.dat
# then pin common.ini so restarts re-use it
```

The prefix itself was always healthy — Wine, MT5 and both EAs loaded fine. Only
`accounts.dat` was stale.

### Accounts confirmed by the user (2026-12-06)

| | **Instance A** | **Instance B** |
|---|---|---|
| Broker | **Vantage** | **Winprofx** |
| Build | `skyriss\OCO_Strategy` (currently loaded) | **vanilla `OCO_Strategy`** ✅ |
| Symbol | `XAUUSD` (Vantage) / `XAUUSD.c` (Skyriss, currently) | `XAUUSD` |
| Notes | login to be switched to Vantage in Phase 3 | $10,000 demo |

---

## 0. Verified starting point

Measured on the box, not assumed.

### VPS (`ssh mt5`, 162.35.48.254 / tailscale 100.97.125.90)

```
RAM            3.32 GB usable   (4.00 GB ceiling, 32 blocks × 128 MB, all online)
CPU            1 vCPU           ← upgraded plan says 2; still reporting 1
Disk           77 GB total, 60 GB free
Swap           4 GB (1024 MB partition + 3 GB swapfile), unused
Kernel         Ubuntu 26.04.1 LTS, 7.0.0-43-generic
Virt           KVM
```

### Existing prefix and storage

```
/root/.mt5                                        4.0 GB total
  drive_c/windows                                 1.6 GB
  drive_c/Program Files/MetaTrader 5              1.2 GB
  drive_c/Program Files (x86)                      928 MB   (WebView2 / Edge)
  drive_c/users                                     171 MB
  drive_c/ProgramData                               125 MB
```

**A second prefix is a 4 GB copy, not 396 MB.** With 60 GB free that is
comfortable, but it changes Phase 2 timing from seconds to minutes.

### What runs today

| Process | Managed by | Survives reboot |
|---|---|---|
| `terminal64.exe` (instance A) | **hand-launched `nohup`** | ❌ **no** |
| `Xvfb :99` | **hand-launched** | ❌ **no** |
| `x11vnc` (5900) | **hand-launched** | ❌ **no** |
| `oco-control` (8090) | systemd | ✅ yes |
| `backtest-runner` (8091) | systemd | ✅ yes |
| `tailscaled` | systemd | ✅ yes |

**Proven failure, twice this session:** after each reboot the three hand-launched
processes were gone while the three systemd services came back. This is the
single biggest structural gap and Phase 1 fixes it.

### Accounts in scope

| | **Account A** | **Account B** |
|---|---|---|
| Login | `37177` | `30275694` |
| Broker | Skyriss Securities (Mauritius) | Winprofx Limited |
| Server | `SkyrissSecurities-Trade` | `Winprofx-Live` |
| Type | **REAL** (cent account) | **DEMO** |
| Currency | `CNT` | `USD` |
| Balance | **1.30 CNT** (effectively dead) | **10,000.00 USD** |
| Leverage | 1:500 | 1:500 |
| Margin mode | HEDGING ✅ | HEDGING ✅ |
| Symbol | `XAUUSD.c` | `XAUUSD` |
| Contract | **1 oz** | **100 oz** |
| point / digits | 0.01 / 2 | 0.01 / 2 |
| `stops_level` | **5** points | **70** points |
| `filling_mode` | 1 (FOK) | 2 (IOC) |
| volume min/max/step | 0.01 / 20 / 0.01 | 0.01 / 20 / 0.01 |

**Recommendation:** Account B (Winprofx) is the viable test account — $10,000
demo, standard 100 oz contract, plain `XAUUSD`, closest match to the Vantage
setup that produced `+$394.90`. Account A is a real-money cent account with
1.30 CNT left; it cannot produce a meaningful result. Confirm which two accounts
are wanted before Phase 3.

### Symbols and stops levels that matter

| Broker | `stops_level` | Effect on the EA |
|---|---:|---|
| Vantage | 0 | none |
| XM | 0 | none |
| Skyriss | 5 pts ($0.05) | none — `distance 10` = $1.00 clears it |
| **Winprofx** | **70 pts ($0.70)** | **`trail_distance 2` = $0.20 is clamped to 7 pips** |

`OcoStrategy.mqh:1156` already clamps correctly:

```mql5
cand = m_trade.peak - dist * pip;
cand = MathMin(cand, bid - minstop);   // pushes the stop further out when too close
```

So on Winprofx the trail silently becomes 7 pips regardless of config. That is
safe but *different*, and it must be set deliberately (Phase 4.4).

---

## 1. Design principle — full isolation

Each account gets its own everything. Sharing anything between the two is how
multi-account setups corrupt each other.

| Resource | Instance A | Instance B | Shared? |
|---|---|---|---|
| Wine prefix | `/root/.mt5-a` | `/root/.mt5-b` | ❌ never |
| MT5 install | inside its prefix | inside its prefix | ❌ never |
| `Config/accounts.dat` | A only | B only | ❌ never |
| `Common/Files/oco_config.ini` | A only | B only | ❌ never |
| `Common/Files/oco_trades.csv` | A only | B only | ❌ never |
| SQLite | `oco-a.db` | `oco-b.db` | ❌ never |
| Xvfb display | `:99` | `:100` | ❌ separate |
| VNC port | 5900 | 5901 | ❌ separate |
| MT5Bridge port | 8002 | 8012 | ❌ never |
| OCO EA port | 8003 | 8013 | ❌ never |
| oco-control port | 8090 | 8100 | ❌ never |
| `Bases/` price history | — | — | ✅ symlink, per-broker data |

**Port formula:** `bridge = 8002 + 10n`, `ea = 8003 + 10n`,
`oco-control = 8090 + 10n`, `vnc = 5900 + n`, `display = 99 + n`.

`n = 0` is account A, `n = 1` is account B. This numbering makes instance C, D, E
a copy-paste later without inventing anything.

**Why separate prefixes and not one install with two terminals:** `FILE_COMMON`
resolves *inside* the prefix. Two terminals sharing a prefix would write to the
same `oco_config.ini` and the same `oco_trades.csv`, and `accounts.dat` would be
one file for both. Separate prefixes make per-account config, history and
credentials automatic — zero code change needed.

---

## Phase 1 — Make everything survive a reboot

**Rationale:** currently a reboot silently stops trading and nothing restarts it.
With two instances that becomes two silent failures. Nothing else is safe to
build on top of this.

### 1.1 `xvfb.service` (shared by both instances)

```ini
# /etc/systemd/system/xvfb.service
[Unit]
Description=Xvfb virtual display 0
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/Xvfb :99 -screen 0 1280x800x24
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

### 1.2 `xvfb-b.service` (second display for instance B)

Same file with `:100` and a different unit name. Two displays mean two separate
desktops — that is the anti-confusion mechanism in Phase 3.

### 1.3 `mt5@.service` (template — one file, N instances)

```ini
# /etc/systemd/system/mt5@.service
[Unit]
Description=MT5 terminal (instance %i)
After=network-online.target tailscaled.service xvfb.service
Wants=network-online.target

[Service]
Type=simple
User=root
Environment=WINEPREFIX=/root/.mt5-%i
Environment=DISPLAY=:99
Environment=WINEDEBUG=-all
WorkingDirectory=/root/.mt5-%i/drive_c/Program Files/MetaTrader 5
ExecStart=/usr/bin/wine terminal64.exe /config:Z:\root\ocosrc\startup_%i.ini
Restart=always
RestartSec=20
KillSignal=SIGTERM
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

**Problem to solve:** the `DISPLAY` is hardcoded to `:99`. Instance B needs
`:100`. Two options:

- **Option 1 (recommended):** one display `:99` for both, sized larger
  (`1920x1080x24`). Two terminals on one X display means two windows you must
  tell apart — weaker isolation but one less Xvfb.
- **Option 2 (chosen):** separate units `mt5-a.service` and `mt5-b.service`
  written out explicitly, each with its own `DISPLAY`. Only two instances, so the
  template's benefit is small and the explicit files are clearer.

**Decision: use two explicit units, not a template.** Rationale: `DISPLAY`
differs per instance and systemd cannot vary it in a template without an
`EnvironmentFile` per instance. With N=2, clarity beats cleverness.

### 1.4 `oco-control@.service`

Existing `/etc/systemd/system/oco-control.service` already uses
`EnvironmentFile=/etc/oco-control.env`. Clone it:

```ini
# /etc/systemd/system/oco-control-a.service
[Service]
WorkingDirectory=/opt/oco-control
EnvironmentFile=/etc/oco-control-a.env
ExecStart=/opt/oco-control/venv/bin/python main.py
Restart=always
RestartSec=5
User=root

# /etc/systemd/system/oco-control-b.service
[Service]
WorkingDirectory=/opt/oco-control
EnvironmentFile=/etc/oco-control-b.env
ExecStart=/opt/oco-control/venv/bin/python main.py
Restart=always
RestartSec=5
User=root
```

> **Caveat:** both processes share `WorkingDirectory=/opt/oco-control` and its
> `__pycache__`. That is read-only at runtime and safe, but if you ever change
> `main.py` both must be restarted together.

### 1.5 Disarm the old unit

Do **not** delete `oco-control.service`. Stop and disable it only after the new
`@-a` unit is verified, so rollback is one command.

### Atomic tasks — Phase 1

| # | Task | Verify | State |
|---|---|---|---|
| 1.1 | Write `xvfb.service` (`:99`), `enable --now` | `DISPLAY=:99 xdpyinfo` works | ✅ |
| 1.2 | Write `xvfb-b.service` (`:100`), `enable --now` | `DISPLAY=:100 xdpyinfo` works | ✅ |
| 1.3 | Write `mt5-a.service`, point `WINEPREFIX=/root/.mt5` | `systemctl start mt5-a`, 8002+8003 listen | ✅ |
| 1.4 | Write `oco-control-a.service` → `/etc/oco-control-a.env` (port 8090, db `oco-a.db`) | `/health` on 8090 | ✅ |
| 1.5 | `systemctl stop oco-control && disable` | 8090 served by `oco-control-a` | ✅ |
| 1.6 | `systemctl enable mt5-a oco-control-a xvfb` | | ✅ |
| 1.7 | **Reboot test** | `ss -ltn` shows 8002/8003/8090; `/account` returns 37177 | ✅ |
| 1.8 | Confirm `nohup`-launched processes are gone and not needed | `pgrep -af terminal64` shows exactly one | ✅ |

**Definition of done:** a reboot changes nothing. All three services return
without human action.

### Phase 1 — two problems found and solved (record them, they will recur)

**Problem 1: `ExecStart` backslashes.** systemd consumes `\` in `ExecStart`, so
`/config:Z:\root\ocosrc\startup_test.ini` became `Z: oot\ocosrc tartup_test.ini`
(`\r`→CR, `\s`→space). Quote the argument and double the separators:

```ini
ExecStart=/usr/bin/wine terminal64.exe "/config:Z:\\root\\ocosrc\\startup_test.ini"
```

**Problem 2: wine returns before the terminal exits.** `wine terminal64.exe`
forks and returns, so with `Type=simple` systemd's main PID exits, the unit is
marked `active (exited)`, and the cgroup is reaped — killing the still-running
terminal. `Type=forking` then fails because wine keeps a parent alive, so
systemd waits for a child that never appears (`start operation timed out`).

**The fix that works:** a supervising wrapper that stays in the foreground.

```bash
# /usr/local/bin/mt5-run.sh <a|b>
# sets WINEPREFIX + DISPLAY per instance, then loops:
#   wine terminal64.exe "/config:$INI" &
#   wait ; sleep 10 ; retry
# and traps SIGTERM so systemctl stop is clean.
```

Unit becomes:

```ini
[Service]
Type=simple
ExecStart=/usr/local/bin/mt5-run.sh a
TimeoutStartSec=0
Restart=always
RestartSec=15
KillMode=control-group
```

**Also noted:** MT5 self-updated from build **6328 → 6380** during this work.
Early failures looked like "terminal exits immediately" — that was LiveUpdate
launching `terminal64.exe /update` and exiting. It settles after one cycle.

### Phase 1 — verified result (reboot at 14:34:44)

```
xvfb             active  enabled     :99
xvfb-b           active  enabled     :100
mt5-a            active  enabled     terminal64 running, 8002+8003 listening
oco-control-a    active  enabled     8090 ok, ea_ok true
backtest-runner  active  enabled     8091
tailscaled       active  enabled
old oco-control  disabled            ← superseded, kept for rollback
```

Zero human action after reboot. The gap that caused two silent outages earlier
in this project is closed.

---

## Phase 2 — Build instance B's prefix

### 2.1 Why a full copy

The 4 GB prefix contains the Wine Windows tree, the MT5 install, and the
registered DLLs. Rebuilding from scratch is slower and riskier than copying.

### Atomic tasks — Phase 2

| # | Task | Verify | State |
|---|---|---|---|
| 2.1 | Stop instance A's terminal so the copy is consistent | `pgrep terminal64` empty | ✅ |
| 2.2 | Copy the prefix | `cp -a /root/.mt5 /root/.mt5-b` — **11.5 s**, 4.0 GB | ✅ |
| 2.3 | **Clear copied account state** | deleted the GUID dir `D0E8209F77C8CF37AD8BF550E51FF075/`; kept `Common/` + `Community/` | ✅ |
| 2.4 | **Clear copied trade data** | removed `oco_trades.csv`, `oco_config.ini`, and all `.bak-*` / `*-archived` | ✅ |
| 2.4b | Reset `common.ini` | `Login=0`, `Server=` → forces a fresh login | ✅ |
| 2.5 | Symlink `Bases/` to A's | `Bases -> /root/.mt5/.../Bases` (776 MB saved) | ✅ |
| 2.6 | Disable Edge/WebView2 in B | `EdgeCore.disabled`, `EdgeUpdate.disabled` | ✅ |
| 2.7 | Write `/root/ocosrc/startup_b.ini` | `Expert=OCO_Strategy`, `Symbol=XAUUSD`, `oco_test_b.set` | ✅ |
| 2.7b | Write `/root/ocosrc/oco_test_b.set` | `InpPort=8013`, `InpEnabled=0`, `InpLots=0.01` | ✅ |
| 2.8 | Write `oco-control-b.service` + `/etc/oco-control-b.env` | `EA_URL=…:8013`, `OCO_CONTROL_PORT=8100`, `OCO_DB_PATH=oco-b.db` | ✅ |
| 2.8b | Write `mt5-b.service` | display `:100`, prefix `/root/.mt5-b` | ✅ |
| 2.9 | `systemctl start mt5-b` | 8013 listening, EA loaded | ✅ |

> **Risk:** step 2.3 matters. If `accounts.dat` is copied, instance B may
> auto-login as account A and both instances trade the same account. That is the
> worst possible outcome and must be verified explicitly in Phase 3.4.

> **Alternative to 2.2** if disk ever becomes tight: copy only
> `drive_c/Program Files/MetaTrader 5` (1.2 GB) plus a fresh `drive_c/windows`
> created by `wineboot`. Not recommended — the DLL registrations matter.

### Phase 2 — verified result

```
/root/.mt5     4.0 GB   instance A   WINEPREFIX for :99
/root/.mt5-b   3.2 GB   instance B   WINEPREFIX for :100
                       (-800 MB: Edge/WebView2 disabled, Bases symlinked)

disk   18G used / 57G free
memory 1209 MB used, 2189 MB available of 3399 MB
```

Both terminals running as distinct systemd services:

```
2477  terminal64.exe /config:Z:\root\ocosrc\startup_b.ini      ← B, :100
3001  terminal64.exe /config:Z:\root\ocosrc\startup_test.ini   ← A, :99
```

Ports:

```
8002  A MT5Bridge        8003  A OCO EA        8090  A oco-control
8012  B MT5Bridge        8013  B OCO EA        8100  B oco-control
        (pending login)
```

EA journal proof that the isolation worked — **different builds, different
symbols, per instance**:

```
A  31 inputs read from expert 'skyriss\OCO_Strategy' set file "…oco_test.set"
   expert OCO_Strategy (XAUUSD.c,M1) loaded successfully

B  31 inputs read from expert 'OCO_Strategy' set file "…oco_test_b.set"
   expert OCO_Strategy (XAUUSD,M1) loaded successfully     ← vanilla build
```

`/strategy/state` confirms it:

```
A 8003 : {"enabled":false,"state":"DISARMED","symbol":"XAUUSD.c", ...}
B 8013 : {"enabled":false,"state":"DISARMED","symbol":"XAUUSD",   ...}
```

**Both DISARMED, as required before Phase 3.**

> **Unfinished in Phase 2:** instance B has no MT5Bridge on 8012 because the
> prefix has no `Profiles/Charts` yet — MT5 creates them on first successful
> login. This resolves itself in Phase 3, then the chart's `Port=8012` input must
> be set in Phase 4.5.

### Logged gotcha — restarting A after the copy

Phase 2.1 stops `mt5-a` to make the copy consistent, and nothing restarts it.
This is expected; `systemctl start mt5-a` after Phase 2.9 brings it back in ~40 s.
Do not mistake it for a crash.

---

## Phase 3 — Log both accounts in via VNC

**Decision already made:** programmatic login is unreliable and must not be used
for a first login to a new broker.

### Why — the evidence

Attempting `mt5.login(30275694, ..., "Winprofx-Live")` from Python on the local
terminal produced:

```
servers.dat (361 KB binary)   → "Winprofx" NOT FOUND
mt5.login()                   → hangs, opens a modal dialog
                            → IPC timeout (-10005)
                            → terminal wedged
restart with common.ini       → terminal exits, 0 processes
```

MT5 has no API to add a broker's access server. Only the UI can look it up. Once
cached in `servers.dat`, `common.ini` works reliably (proven on the XM→Skyriss
switch).

### The anti-confusion design

| | Instance A | Instance B |
|---|---|---|
| X display | `:99` | `:100` |
| VNC port | **5900** | **5901** |
| Tunnel | `ssh -N -L 5900:127.0.0.1:5900 mt5` | `ssh -N -L 5901:127.0.0.1:5901 mt5` |
| VNC viewer URL | `127.0.0.1:5900` | `127.0.0.1:5901` |
| Window title proves | `37177 - Skyriss…` | `30275694 - Winprofx…` |

**Two separate desktops.** You cannot click the wrong account because you are
looking at a different screen. This is the whole mechanism — no window-switching,
no shared taskbar.

### Worked example (the one to follow)

```
STEP 1  Open a terminal on your PC:
        ssh -N -L 5900:127.0.0.1:5900 mt5
        (leave it running)

STEP 2  Open a SECOND terminal:
        ssh -N -L 5901:127.0.0.1:5901 mt5
        (leave it running)

STEP 3  VNC viewer → 127.0.0.1:5900
        You are now looking at ACCOUNT A's desktop.
        File → Login to Trade Account
          Login:    37177
          Password: <Skyriss password>
          Server:   SkyrissSecurities-Trade
          ☑ Save account information
        Title bar must read:  37177 - SkyrissSecurities-Trade - Hedge

STEP 4  VNC viewer → 127.0.0.1:5901
        You are now looking at ACCOUNT B's desktop.
        File → Login to Trade Account
          Login:    30275694
          Password: Omka*428
          Server:   Winprofx-Live          ← type it; MT5 resolves the server
          ☑ Save account information
        Title bar must read:  30275694 - Winprofx-Live - Hedge
```

**Verify you are on the right screen:** your VNC client's own title bar shows the
port. `5900` = A, `5901` = B.

### Atomic tasks — Phase 3

| # | Task | Verify |
|---|---|---|
| 3.1 | Open both SSH tunnels | both stay connected |
| 3.2 | VNC → 5900, log in `37177` @ `SkyrissSecurities-Trade` | title bar confirms |
| 3.3 | VNC → 5901, log in `30275694` @ `Winprofx-Live` | title bar confirms |
| 3.4 | **Prove the logins are different** | see below |
| 3.5 | Confirm `XAUUSD.c` and `XAUUSD` both appear in their own Market Watch | each terminal shows only its own symbol |
| 3.6 | Save both via `File → Save Profile` so a restart keeps them | |

**3.4 is the safety check and must not be skipped:**

```bash
curl -s http://127.0.0.1:8002/account   # must return login 37177
curl -s http://127.0.0.1:8012/account   # must return login 30275694
```

If both return the same login, stop immediately — instance B inherited A's
`accounts.dat` (Phase 2.3 failure).

---

## Phase 4 — Instance configuration

### 4.1 `startup_a.ini` / `startup_b.ini`

```ini
# /root/ocosrc/startup_a.ini          # /root/ocosrc/startup_b.ini
[StartUp]                              [StartUp]
Expert=skyriss\OCO_Strategy            Expert=skyriss\OCO_Strategy
ExpertParameters=oco_test_a.set        ExpertParameters=oco_test_b.set
Symbol=XAUUSD.c                        Symbol=XAUUSD
Period=M1                              Period=M1
```

> **Symbol caveat:** the OCO EA itself is symbol-agnostic (uses `_Symbol`). Both
> instances can load the *same* `.ex5`. Only the `Symbol=` line differs.

### 4.2 Which `.ex5` per instance

| | Instance A (Skyriss) | Instance B (Winprofx) |
|---|---|---|
| OCO EA | `experts/skyriss/OCO_Strategy.ex5` | **`experts/OCO_Strategy.ex5` (vanilla)** |
| Why | FOK-only broker needs the fill-mode fix | standard IOC broker; vanilla is the build proven on Vantage |
| MT5Bridge | `experts/skyriss/MT5Bridge.ex5` | `experts/MT5Bridge.ex5` |

**Recommendation: run the vanilla build on Winprofx.** It is the closest to
Vantage and needs no broker-specific patches. Keep the skyriss build only for
Skyriss.

### 4.3 Ports inside each `.set`

```
oco_test_a.set   InpPort = 8003
oco_test_b.set   InpPort = 8013
```

MT5Bridge ports are set in the *chart* that hosts it, not the `.set` — see 4.5.

### 4.4 Per-account strategy parameters

| Setting | A (Skyriss) | B (Winprofx) | Reason |
|---|---:|---:|---|
| `lots` | 0.02 | **0.01** | B is $10k but start minimal |
| `pip_points` | 10 | 10 | `point = 0.01` on both |
| `distance_pips` | 10 | 10 | $1.00 both |
| `initial_sl_pips` | 10 | 10 | $1.00 both |
| `trail_activation_pips` | **7** | **7** | must exceed Winprofx `stops_level` (70 pts) |
| `trail_distance_pips` | **7** | **7** | equal to activation → first trail step lands at entry |
| `trail_lock_breakeven` | true (skyriss build only) | n/a | vanilla build has no such input |
| `max_spread_points` | 40 | **40** | reject wide-spread entries |

**This is the single most important tuning decision.** On Winprofx,
`stops_level = 70` means a 2-pip trail is clamped to 7 pips by the broker. Setting
`activation = distance = 7` makes that explicit rather than accidental, and keeps
the first trail action at breakeven.

> If you use the **skyriss** build on account B as well (it has
> `trail_lock_breakeven`), then `activation = distance = 7` gives you a proper
> breakeven lock. If you use the **vanilla** build, the first trail step goes to
> `peak − 7`, which at a 7-pip activation is exactly entry — same result. Either
> way the arithmetic works out.

### 4.5 MT5Bridge chart per instance

MT5Bridge has no `.set`; its inputs live in the chart that hosts it
(`MQL5/Profiles/Charts/Default/chartNN.chr`, `<expert><inputs>` block).

| | Instance A | Instance B |
|---|---|---|
| host chart symbol | `XAUUSD.c` | `XAUUSD` |
| `Port` | **8002** | **8012** |
| `SymbolAliasFrom` | `XAUUSD` | `XAUUSD` |
| `SymbolAliasTo` | `XAUUSD.c` | `XAUUSD` (or empty) |

**Critical:** if both instances leave `Port = 8002`, the second `bind()` fails and
the bridge never starts. This is the most likely failure in the whole plan.

### Atomic tasks — Phase 4

| # | Task | Verify |
|---|---|---|
| 4.1 | Write `startup_a.ini` + `startup_b.ini` | `cat` both |
| 4.2 | Write `oco_test_a.set` + `oco_test_b.set` with distinct `InpPort` | `grep InpPort` |
| 4.3 | Set `trail_activation = trail_distance = 7` in both `oco_config.ini` files | `/config` on 8003 and 8013 |
| 4.4 | Edit instance A's host chart: `Port=8002`, `SymbolAliasTo=XAUUSD.c` | `/health` on 8002 |
| 4.5 | Edit instance B's host chart: `Port=8012`, `SymbolAliasTo=XAUUSD` | `/health` on 8012 |
| 4.6 | Restart both via systemd | no port collision in `journalctl` |

---

## Phase 5 — Verification before any arming

All eight must pass before an instance is allowed to trade.

| # | Check | Command | Expected |
|---|---|---|---|
| 5.1 | Both terminals up | `pgrep -af terminal64` | exactly 2 processes |
| 5.2 | No port collisions | `ss -ltn \| grep -E '80(02\|03\|12\|13)'` | 4 ports, distinct |
| 5.3 | **Distinct logins** | `curl …:8002/account` / `…:8012/account` | `37177` / `30275694` |
| 5.4 | OCO alive on both | `/health` on 8003 and 8013 | `status: ok` |
| 5.5 | Symbols correct | `/strategy/state` on both | `XAUUSD.c` / `XAUUSD` |
| 5.6 | Config applied | `/config` on both | trail 7/7, ports as set |
| 5.7 | Both **DISARMED** | `/strategy/state` on both | `"enabled": false` |
| 5.8 | Memory headroom | `free -m` | > 1200 MB available |

### Measured resource expectation

```
per instance   terminal64 219 MB + wine 112 MB = 332 MB
two instances                                  = 664 MB
shared Xvfb ×2 + x11vnc                          ~80 MB
oco-control ×2                                  ~128 MB
                                              ─────────
                                              ~870 MB  of 3.3 GB
```

CPU measured at **3% of one core per instance** — the strategy is event-driven
off pending fills, not per-tick. **Two instances will use ~6% of the single
core.** The 1-vCPU shortfall (paid for 2) is not a blocker at this load.

---

## Phase 6 — srv app changes for two accounts

This is the part that makes the dashboard show both.

### 6.1 Current state (verified)

`dashboard/app.py`, 1326 lines:

```python
OCO_CONTROL_URL = os.getenv("OCO_CONTROL_URL", "").rstrip("/")   # ONE url
OCO_API_TOKEN   = os.getenv("OCO_API_TOKEN", "")                 # ONE token
MT5_BRIDGE_URL  = os.getenv("MT5_BRIDGE_URL", "...")             # ONE url

def _oco_call(method, path, body=None, timeout=10.0)             # ONE target
```

Fifteen `/api/oco/*` routes, every one single-account:

```
/health /state /config(GET,POST) /control/{enable,disable,reset}
/sessions /trades /events /orders /positions
```

`dashboard/frontend/src/pages/OcoLive.tsx`, 769 lines:

```tsx
queryKey: ['oco-state']   → getJson('/api/oco/state')
```

No account dimension anywhere. `docker-compose.yml` passes a single
`MT5_BRIDGE_URL` and `EA_URL` to `mt5-bridge` and `candle-feed`.

### 6.2 New configuration format

```
OCO_ACCOUNTS=37177|http://100.97.125.90:8090|tok_a,30275694|http://100.97.125.90:8100|tok_b
```

Parsed as `login | base_url | token`. Keep the existing `OCO_CONTROL_URL` and
`OCO_API_TOKEN` as a **fallback** so the current deploy keeps working throughout
the rollout — one legacy env var, not a code branch.

**Tokens:** generate a distinct token per instance (`openssl rand -hex 24`).
Sharing one token across both is simpler but means a leaked token exposes both
accounts.

### 6.3 Backend changes — `dashboard/app.py`

| # | Change | Lines | Risk to current deploy |
|---|---|---|---|
| 6.3.1 | `_parse_accounts()` → `{login: {url, token, label}}` from `OCO_ACCOUNTS`, falling back to the single-account env | ~30 | none |
| 6.3.2 | `_oco_call(login, method, path, …)` — add a `login` first arg | ~15 edit | low |
| 6.3.3 | `_oco_proxy(login, …)` wraps it | ~5 | low |
| 6.3.4 | Existing 15 routes call `_oco_proxy(default_login, …)` — **unchanged behaviour** | 0 net | **zero** |
| 6.3.5 | **New** `GET /api/oco/accounts` → list + health per account | ~40 | none |
| 6.3.6 | **New** `GET /api/oco/{login}/state\|config\|trades\|events\|orders\|positions\|sessions` | ~70 | none |
| 6.3.7 | **New** `POST /api/oco/{login}/config`, `/control/{enable,disable,reset}` | ~35 | none |
| 6.3.8 | **New** `GET /api/oco/overview` → one JSON with all accounts aggregated | ~50 | none |
| 6.3.9 | Unknown `login` → 404 with the list of known logins | ~5 | none |

**Design decision: 6.3.4 keeps the old routes alive.** That means `OcoLive.tsx`
continues to render unchanged after the backend deploy. The frontend migration is
then a *separate, independent* deploy. Never do both at once on a live stack.

### 6.3 — IMPLEMENTED (2026-12-06)

`dashboard/app.py` grew 1326 → 1526 lines. Summary of what actually landed:

| Piece | Detail |
|---|---|
| `OcoAccount` | `__slots__` class: `login`, `url`, `token`, `label` |
| `_parse_accounts()` | splits `OCO_ACCOUNTS` on `,` then `\|`; falls back to `OCO_CONTROL_URL` + `OCO_API_TOKEN` so a deploy with no env change still works |
| `OCO_ACCOUNTS` / `OCO_DEFAULT_LOGIN` | module-level registry; default = first entry |
| `_oco_account(login)` | resolves + raises `KeyError` for unknown logins |
| `_oco_call(..., login=None)` | routes to the right base URL with that account's token |
| `_oco_proxy(..., login=None)` | maps `KeyError` → **404** with the known logins listed |
| `/api/oco/accounts` | every account + live health probe (`online`, `ea_ok`) |
| `/api/oco/overview` | health + state + config + sessions + orders + positions for all accounts in one call |
| `/api/oco/{login}/…` | 12 scoped routes mirroring the legacy set |
| Legacy `/api/oco/*` | **15 routes untouched**, now targeting `OCO_DEFAULT_LOGIN` |

**Route-collision check** (`dashboard/check_routes.py`): 26 total `/api/oco`
routes; the two static collections (`/accounts`, `/overview`) are declared
**before** the `{login}` patterns and every static route has a different path
depth from the scoped ones, so nothing is shadowed.

**Syntax verified:** `ast.parse` clean, 1526 lines.

### 6.4 SSE instead of N-way polling (recommended)

Today the page polls 5 endpoints every 5 s. With 2 accounts that becomes 10
requests per cycle, per browser tab.

```
GET /api/oco/stream     → text/event-stream
frame per account per second:
  {"login":"37177","state":{...},"config":{...},"health":"ok"}
```

`oco-control` already polls each EA every 2 s and writes SQLite, so the data is
centralised. One stream replaces 10 polls and scales to N accounts for free.

| # | Change | Lines |
|---|---|---|
| 6.4.1 | `GET /api/oco/stream` SSE endpoint | ~60 |
| 6.4.2 | Background refresher that pulls all accounts every 2 s | ~40 |

Optional — the polling approach works for N=2. Add SSE only if the poll load
becomes visible.

### 6.5 Frontend changes — `dashboard/frontend/src/`

| # | Change | File | Lines |
|---|---|---|---|
| 6.5.1 | Account context + selector state | new `contexts/OcoAccountContext.tsx` | ~45 |
| 6.5.2 | Scope every query key by account | `pages/OcoLive.tsx` | ~15 edits |
| 6.5.3 | Account dropdown in the page header | `pages/OcoLive.tsx` | ~35 |
| 6.5.4 | **New** all-accounts overview table | `pages/OcoAccounts.tsx` | ~180 |
| 6.5.5 | Route `/oco/accounts` | `App.tsx` | ~5 |
| 6.5.6 | Nav entry under Live Trading | `App.tsx` | ~5 |
| 6.5.7 | API client helpers take `login` | `lib/api.ts` | ~20 |

Query-key pattern so React Query caches per account:

```tsx
queryKey: ['oco', login, 'state']
queryFn:  () => getJson(`/api/oco/${login}/state`)
```

`OcoAccounts.tsx` should show, one row per account:

```
login · broker · label · state badge · balance · equity
open legs · open trade · today's trades · today's net · last error · last poll
```

with a colour-coded state chip (DISARMED grey, WAITING amber, PENDING blue,
ACTIVE green, ERROR red) and a per-row enable/disable button.

### 6.6 `docker-compose.yml` and Coolify env

| # | Change | Where |
|---|---|---|
| 6.6.1 | Add `OCO_ACCOUNTS` env var | Coolify dashboard service env |
| 6.6.2 | Keep `OCO_CONTROL_URL` + `OCO_API_TOKEN` for rollback | same |
| 6.6.3 | `mt5-bridge` container: it targets **one** `EA_URL` | see 6.6.4 |
| 6.6.4 | Decide bridge topology (below) | |

**`mt5-bridge` is the awkward one.** It has a single `EA_URL=http://100.97.125.90:8002`.
With two instances the srv-side bridge can only serve one of them.

Three options:

| Option | How | Cost |
|---|---|---|
| **A. One bridge per instance** — add `mt5-bridge-b` container with `EA_URL=…:8012` | compose edit + new container | +1 container, clean |
| **B. Dashboard talks direct** to `100.97.125.90:8002` and `:8012`, skip the container | env change only | loses the WS candle streaming |
| **C. Alias at bridge level** — bridge accepts `?account=` | code change in `services/mt5-bridge` | most work |

**Recommendation: Option A** for the OCO path is not even needed — `oco-control`
talks straight to 8003/8013 over Tailscale. `mt5-bridge` only matters for the
other three strategies (`ema-scalp`, `liq-sweep`, `ob-fvg`) and the candle chart.
Those currently run against account A only. So:

> **For the OCO dashboard, no `mt5-bridge` change is required at all.**
> The OCO page goes dashboard → `oco-control:8090/8100` → EA `8003/8013`.
> `mt5-bridge` stays on 8002 for the legacy strategies until you decide
> whether they should follow account B.

### 6.7 Storage

`oco-control` already writes SQLite per instance (`oco-a.db`, `oco-b.db`) because
each runs from its own env file with its own `OCO_DB_PATH`. **No migration.**

Add to the dashboard's Postgres, for the multi-account view:

| # | Change | Where |
|---|---|---|
| 6.7.1 | `accounts` table: `login PK, label, broker, server, currency, enabled` | `shared/schema.sql` |
| 6.7.2 | `backtest_runs.account_login` column | same |
| 6.7.3 | Seed the two accounts | migration |

### 6.8 MQTT (deferred, but design now)

You mentioned the Python agent will go on MQTT. Namespace by account so the same
agent binary runs on both instances unchanged:

```
oco/{login}/state     oco/{login}/trade     oco/{login}/event
oco/{login}/config    (retained)            oco/{login}/cmd   (srv → EA)
oco/bridge/health     (per-instance last-will)
```

| # | Task |
|---|---|
| 6.8.1 | `apt install mosquitto` on the VPS, bind to `100.97.125.90` only |
| 6.8.2 | `pip install paho-mqtt` into `/opt/oco-control/venv` (currently missing) |
| 6.8.3 | `MQTT_URL`, `MQTT_TOPIC_PREFIX` into each `oco-control-*.env` |
| 6.8.4 | Publish state/trade/event; subscribe to `cmd/` |
| 6.8.5 | Dashboard subscribes once and holds a live map of all accounts |

Since the topic carries `{login}`, one agent codebase serves every instance —
which is exactly the requirement.

---

## Phase 7 — Deploy and validate

### 7.1 Deploy order (never both at once)

| # | Deploy | Blast radius | Rollback |
|---|---|---|---|
| 7.1.1 | Backend with `OCO_ACCOUNTS` + new routes, old routes untouched | zero — old page still works | revert env var |
| 7.1.2 | Verify `/api/oco/state` still returns account A | | |
| 7.1.3 | Verify `/api/oco/accounts` lists both | | |
| 7.1.4 | Frontend with context + selector + `OcoAccounts.tsx` | UI only | revert commit |
| 7.1.5 | Verify both accounts render and controls act on the right one | | |

### 7.2 The control test that matters

The dangerous failure is *clicking "disable" and disabling the wrong account*.

```
1. Note both states:        A=DISARMED  B=DISARMED
2. Click enable on B only:  POST /api/oco/30275694/control/enable
3. Verify:                  A still DISARMED,  B becomes WAITING
4. Click disable on B:      A still DISARMED,  B back to DISARMED
```

If step 3 shows A moving, the `login` is not being threaded through the proxy —
stop and fix before arming anything for real.

### 7.3 Definition of done

- [ ] Both instances survive a reboot unattended
- [ ] `/account` on 8002 and 8012 return **different** logins
- [ ] Dashboard shows both accounts with correct balances
- [ ] Enable/disable on one account provably does not touch the other
- [ ] Trade history is separate (`oco_a_trades.csv` vs `oco_b_trades.csv`)
- [ ] Memory stable under 2.5 GB after 24 h
- [ ] Neither instance armed until the geometry is validated

---

## Sequencing and time-to-value

| Phase | Blocks | Safe to do now |
|---|---|---|
| 1 — systemd units | everything | ✅ yes, touches nothing live |
| 2 — prefix B | Phase 3 | ⚠️ needs a short stop of instance A |
| 3 — VNC logins | Phase 4 | ⚠️ needs you at the keyboard |
| 4 — configs | Phase 5 | ✅ yes |
| 5 — verification | Phase 6 | ✅ read-only |
| 6 — dashboard | Phase 7 | ✅ can be built in parallel |
| 7 — deploy | — | deploy-only |

**Phases 1 and 6 can run in parallel with Phases 2–5.** Phase 1 has no
prerequisites and closes the reboot-fragility hole. Phase 6 is pure code and can
be written while the VPS work happens.

---

## Open decisions before execution

1. **Which two accounts?** A (`37177`, Skyriss, REAL, 1.30 CNT) is effectively
   dead. B (`30275694`, Winprofx, DEMO, $10,000) is the viable one. If the second
   account is a different live one, I need its login and server.

2. **Winprofx spread is unmeasured.** The market was closed (last tick 40 h ago).
   Trail-vs-spread is what killed the XM run, so re-run
   `scripts/oco/verify_account.py` on a weekday before arming.

3. **1 vCPU or 2?** The upgrade applied RAM (1.6→3.3 GB) and disk (38→77 GB) but
   the VM still reports one core. Worth one more provider message — not a blocker
   at 3% CPU per instance.

4. **Vanilla or skyriss build on account B?** Recommendation: **vanilla**, because
   Winprofx is a standard IOC/100oz/plain-`XAUUSD` broker — the closest match to
   Vantage. The skyriss build exists for FOK-only 1-oz cent accounts.

5. **Do the three legacy strategies** (`ema-scalp`, `liq-sweep`, `ob-fvg`) need to
   follow account B, or stay on account A? This determines whether `mt5-bridge`
   needs a second container.

---

## Known traps, from this session's evidence

| Trap | Symptom | Fix |
|---|---|---|
| Copied `accounts.dat` | both instances show the same login | delete it in Phase 2.3 |
| Same bridge `Port` in both charts | second `bind()` fails silently | 8002 vs 8012 |
| `mt5.login()` on an unknown server | IPC timeout, terminal wedges | **VNC first** |
| `common.ini` login/Server stale | terminal exits at startup | update both keys |
| `stops_level = 70` (Winprofx) | trail silently becomes 7 pips | set `activation = distance = 7` explicitly |
| Hand-launched MT5 | dies at reboot, nothing restarts | systemd units |
| Tester run while live | `STOP_LIVE=1` kills both instances ~40 s | move backtests local |
| A deduplicated `Bases/` | missing history after copy | symlink, don't copy |

---

*Authored 2026-12-06. All measurements read from the live boxes; no write
operations performed.*
