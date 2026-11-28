# SERVER REQUIREMENTS & PROBLEMS

**Hosts:** `ssh mt5` (MT5 VPS, 162.35.48.254 / Tailscale 100.97.125.90) · `ssh srv` (82.180.144.69 / Tailscale 100.71.32.20)
**Last verified:** 2026-11-24

Status legend: **P0** = blocking, **P1** = must fix before demo, **P2** = hygiene

---

## P0 — The terminal has no systemd unit (nothing survives a reboot)

### Problem
```
systemctl is-enabled xvfb  → not-found
systemctl is-enabled mt5   → not-found
```
Xvfb and `terminal64.exe` are running only because they were started by hand in an SSH session. A reboot, an OOM kill, or a dropped Wine process leaves the VPS **completely dead** with no alert. `oco-control` and `backtest-runner` will keep running and log `ea_error` forever.

Verified current state: `terminal64.exe` not running, ports 8002/8003 closed, while both services still report `active`.

### Fix
Two units, in this order.

**`/etc/systemd/system/xvfb.service`**
```ini
[Unit]
Description=Xvfb virtual framebuffer :99
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/Xvfb :99 -screen 0 1280x800x24
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

**`/usr/local/bin/mt5-start.sh`** (must be a wrapper: systemd splits on the space in `Program Files`)
```bash
#!/bin/bash
exec /usr/bin/wine "/root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe" \
  "/config:Z:\\root\\ocosrc\\startup_test.ini"
```

**`/etc/systemd/system/mt5.service`**
```ini
[Unit]
Description=MetaTrader 5 terminal
After=xvfb.service network-online.target tailscaled.service
Wants=network-online.target
Requires=xvfb.service

[Service]
Type=simple
User=root
Environment=DISPLAY=:99
Environment=WINEPREFIX=/root/.mt5
ExecStart=/usr/local/bin/mt5-start.sh
Restart=always
RestartSec=30
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

```bash
chmod +x /usr/local/bin/mt5-start.sh
systemctl daemon-reload
systemctl enable --now xvfb mt5
```

### Acceptance
Reboot, wait 90 s, then with **zero manual steps**:
```bash
ss -ltn | grep -E '8002|8003'
curl -s http://127.0.0.1:8002/health
curl -s http://127.0.0.1:8003/health
curl -s http://100.97.125.90:8090/health
curl -s http://100.97.125.90:8091/health
```
All four must answer. **This is the single blocking item for running on demo.**

---

## P0 — The tester stops the live terminal

### Problem
`/etc/backtest-runner.env` has `STOP_LIVE=1`. Every backtest kills 8002 **and** 8003 for ~40 s. `oco-control` records `ea_error` warnings each time. Current config also has `RESTART_LIVE=0`, so the terminal stays down after a sweep — that's why 8002/8003 are closed right now.

### Fix
Short term (acceptable while trading is off):
```bash
# in /etc/backtest-runner.env
RESTART_LIVE=1
```
Long term (required before demo trading): run `backtest-runner` on a **separate host**, or a second portable MT5 instance with its own prefix (`WINEPREFIX=/root/.mt5test`), so the live terminal is never touched. Then set `STOP_LIVE=0`.

### Acceptance
Live `/health` uptime does not reset during a backtest.

---

## P1 — `oco-control` points at 8003 while 8003 is dead

### Problem
```
EA_URL=http://127.0.0.1:8003
```
When the terminal is stopped, the service is `active` but `ea_ok:false` and `/state` returns a stale snapshot. The dashboard silently shows old data.

### Fix
1. Bring the terminal up (P0 above).
2. Decide the final topology. Recommended: **8002 = MT5Bridge** (existing strategies, `/candles`), **8003 = OCO EA** (currently `startup_test.ini` does exactly this).
3. Add a health dependency so the service restarts once the EA is up:
   ```ini
   # in oco-control.service [Unit]
   After=mt5.service
   ```
4. Make `/state` return HTTP 503 when `ea_ok:false` instead of stale data.

### Acceptance
`/state` either returns live data or an explicit error — never stale data presented as current.

---

## P1 — Startup config is not persisted per-chart

### Problem
`/root/ocosrc/startup_test.ini` starts **two** EAs on startup:
```ini
[StartUp]
Expert=OCO_Strategy
ExpertParameters=oco_test.set
Symbol=XAUUSD
Period=M1
```
It relies on `oco_test.set` living in `MQL5/Profiles/Tester/`, and it re-applies inputs on every launch — so any runtime change made through `/config` (persisted to `oco_config.ini`) is **overwritten** by the `.set` values on restart.

### Fix
Pick one source of truth:
1. **Recommended:** remove `ExpertParameters` from the startup ini, let `OCO_Strategy` restore from `Common\Files\oco_config.ini`, and set `InpEnabled=false` in the ini so the EA starts disarmed.
2. Or keep the `.set` and stop using `/config` for anything permanent.

Also confirm `InpEnabled=false` on startup — nothing should arm itself after a reboot.

### Acceptance
After a reboot the EA logs `DISARMED`, and a `/config` change survives a restart.

---

## P1 — UFW is active but there is no rule documentation

### Problem
Current rules:
```
22/tcp                     ALLOW  Anywhere
41641/udp                  ALLOW  Anywhere
Anywhere on tailscale0     ALLOW  Anywhere
```
This is correct behaviour (8002/8003/8090/8091 are only reachable over Tailscale — verified blocked from the public internet), but nothing records *why*, so the next person may "fix" it by opening ports.

### Fix
```bash
ufw allow 22/tcp comment 'ssh'
ufw allow 41641/udp comment 'tailscale direct'
ufw allow in on tailscale0 comment 'tailscale: EA+services'
```
Add the rationale to `DEPLOYMENT.md`. **Never** publish 8002/8090/8091 on the public interface — they are unauthenticated (except 8090/8091 which use a bearer token).

### Acceptance
`ufw status verbose` shows comments; public `curl` to 8002/8090/8091 times out.

---

## P1 — Tokens are in shell history

### Problem
`OCO_API_TOKEN` and `BACKTEST_API_TOKEN` were passed on the command line and written to `/etc/*.env`. They appear in `~/.bash_history` on both hosts and in this session's transcript.

### Fix
```bash
# regenerate
openssl rand -hex 24
# update /etc/oco-control.env and /etc/backtest-runner.env
# update Coolify env on srv (OCO_API_TOKEN, BACKTEST_API_TOKEN)
systemctl restart oco-control backtest-runner
# rotate the Coolify API token too (/root/.coolify_token)
```
Then scrub history: `history -c` on each host, and delete `/root/.coolify_token` usage from scripts.

### Acceptance
Old tokens return 401; new ones work; no token in any tracked file.

---

## P2 — Disk and swap hygiene

### Problem
- 3 GB `/swapfile` added manually; confirmed in `/etc/fstab`.
- `*** System restart required ***` is set (kernel updated) — pending reboot.
- WebView2 was disabled by renaming `EdgeWebView` → `EdgeWebView.disabled` (694 MB on disk, not deleted).

### Fix
Reboot at a quiet moment (this also validates P0). Then optionally reclaim ~700 MB:
```bash
du -sh "/root/.mt5/drive_c/Program Files (x86)/Microsoft/EdgeWebView.disabled"
rm -rf "/root/.mt5/drive_c/Program Files (x86)/Microsoft/EdgeWebView.disabled"
```
Keep it if you ever need the MT5 embedded browser (Market/Community/calendar).

### Acceptance
`free -m` shows >1 GB available with the terminal running; `reboot-required` clear.

---

## P2 — No monitoring or alerting

### Problem
If the EA dies at 03:00, nothing tells you. You only find out by opening the dashboard.

### Fix
Minimal: a cron/systemd timer every 5 minutes that checks all four health endpoints and alerts on failure (email, Telegram, or a webhook). Cheapest version:
```bash
*/5 * * * * curl -fsS http://127.0.0.1:8002/health >/dev/null || echo "EA 8002 down" | mail -s alert root
```
Better: have `oco-control` expose `/health` with `ea_ok` and point Beszel (already installed on srv) at it.

### Acceptance
Kill the terminal, get an alert within 10 minutes.

---

## P2 — Backups

### Problem
The SQLite DB (`/var/lib/oco-control/oco.db`) holds the trade/event history. There is no backup, and no `VACUUM`/retention policy.

### Fix
```bash
# nightly
sqlite3 /var/lib/oco-control/oco.db ".backup /var/backups/oco-$(date +%F).db"
find /var/backups -name 'oco-*.db' -mtime +30 -delete
```

### Acceptance
A restore from yesterday's file yields the same trade count.

---

## Reference: verified paths

| Purpose | Path |
|---|---|
| Wine prefix | `/root/.mt5` |
| Terminal | `/root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe` |
| EA + headers | `.../MQL5/Experts/{OCO_Strategy,OCO_Tester}.{mq5,ex5}`, `.../MQL5/Experts/oco/*.mqh` |
| Build staging | `/root/ocosrc/` |
| Startup config | `/root/ocosrc/startup_test.ini` |
| Tester temp | `/tmp/oco-bt/<run_id>/` |
| Trade CSV | `/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv` |
| Live config | same dir / `oco_config.ini` |
| Runner | `/opt/backtest-runner/` · `/etc/backtest-runner.env` · `:8091` |
| Control | `/opt/oco-control/` · `/etc/oco-control.env` · `:8090` |
| Compile CLI | `wine "...\MetaEditor64.exe" '/compile:Z:\root\ocosrc\X.mq5' /log` |

## Reference: current services

```
oco-control.service      active   :8090  (Tailscale-bound)
backtest-runner.service  active   :8091  (Tailscale-bound)
xvfb / mt5               NOT INSTALLED
```
