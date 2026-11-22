# OCO control/telemetry service

Poll-only companion to the OCO EA. No strategy logic.

What it does:
- polls `EA_URL/strategy/state` and `/history` into SQLite (WAL)
- exposes a token-protected API for the main backend
- proxies enable/disable/config to the EA

## API

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/health` | no | service/db/EA status |
| GET | `/state` | yes | latest strategy state |
| GET | `/config` | yes | live config, falls back to last stored |
| POST | `/config` | yes | proxies to EA `POST /config` |
| POST | `/control/enable` | yes | proxies to EA |
| POST | `/control/disable` | yes | proxies to EA |
| GET | `/trades?limit=&offset=` | yes | closed trades from SQLite |
| GET | `/events?limit=` | yes | state changes / errors |
| GET | `/orders` | yes | live pending orders |
| GET | `/positions` | yes | live positions |

Auth: `Authorization: Bearer $OCO_API_TOKEN` on everything except `/health`.
If `OCO_API_TOKEN` is empty, auth is disabled (not recommended).

## Environment

```
EA_URL=http://127.0.0.1:8002
OCO_DB_PATH=/var/lib/oco-control/oco.db
OCO_CONTROL_BIND=127.0.0.1
OCO_CONTROL_PORT=8090
OCO_API_TOKEN=change-me
POLL_INTERVAL=2.0
LOG_LEVEL=INFO
```

In production bind `OCO_CONTROL_BIND` to the Tailscale IP so it is never
reachable from the public interface.

## Docker

Build from the repo root:

```
docker build -f services/oco-control/Dockerfile -t rohithuge/mt5-oco-control:latest .
```

A compose file for the MT5 VPS is at `deploy/mt5-vps/docker-compose.yml`.
