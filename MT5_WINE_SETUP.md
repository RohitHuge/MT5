# MT5 on Ubuntu — Complete Setup Record
## Wine, Headless Display, MQL5 EA, and Docker Integration

**Last updated:** 2026-11-21  
**Server:** `srv` — Ubuntu 22.04.5 LTS, 4 vCPU, 7.8 GB RAM  
**Status:** Decommissioned (platform removed from server 2026-11-21). This document is the full institutional record of how the setup worked end-to-end.

---

## Table of Contents

1. [Why MT5 Needs Wine on Linux](#1-why-mt5-needs-wine-on-linux)
2. [What We Tried First (and Why It Failed)](#2-what-we-tried-first-and-why-it-failed)
3. [The Solution — Official MetaQuotes Linux Package](#3-the-solution--official-metaquotes-linux-package)
4. [Full Installation Steps](#4-full-installation-steps)
5. [One-Time Broker Login via VNC](#5-one-time-broker-login-via-vnc)
6. [Systemd Services (Auto-Start on Boot)](#6-systemd-services-auto-start-on-boot)
7. [MQL5 EA — MT5Bridge.mq5 (Detailed)](#7-mql5-ea--mt5bridgemq5-detailed)
8. [Docker Stack Integration](#8-docker-stack-integration)
9. [Verifying the Full Chain](#9-verifying-the-full-chain)
10. [All Errors Encountered and Fixed](#10-all-errors-encountered-and-fixed)
11. [Operations Quick Reference](#11-operations-quick-reference)

---

## 1. Why MT5 Needs Wine on Linux

MetaTrader 5 terminal (`terminal64.exe`) is a Windows GUI application. There is no native Linux binary released by MetaQuotes.

The `MetaTrader5` Python package — commonly used to interact with MT5 programmatically — communicates with the terminal via **Windows named pipes (IPC)**. Named pipes are a Windows-only kernel feature. They cannot be used from native Linux Python regardless of which compatibility layer is running.

**Our solution:** Run `terminal64.exe` inside Wine on the Ubuntu host. Expose the terminal's data and trading API over a plain **TCP HTTP server** running inside the terminal itself via a custom MQL5 Expert Advisor (EA). Docker containers call this HTTP server over the Docker bridge network.

```
Ubuntu host
│
├── Xvfb :99          ← virtual framebuffer (display driver for headless GUI)
│
└── Wine → terminal64.exe
              └── MT5Bridge.mq5 EA
                    └── TCP HTTP server :8002
                          ↑
                    Docker containers
                    (mt5-bridge calls http://host.docker.internal:8002)
```

No Windows named pipes. No RPyC. No Windows-only Python packages. Just HTTP.

---

## 2. What We Tried First (and Why It Failed)

### Attempt 1 — Community Docker Image (`gmag11/metatrader5_vnc`)

The image `gmag11/metatrader5_vnc:latest` ships Wine + a pre-installed MT5 terminal + a Windows Python 3.9 inside Wine + the `mt5linux` RPyC bridge library. The RPyC server listens on port 8001; the Linux `mt5-bridge` service connects to it.

This approach was tested and reached the point of `mt5.initialize()` returning `False` with `No IPC connection`. Four separate bugs were found and manually fixed inside the running container:

| Bug | Root Cause | Fix |
|---|---|---|
| `SyntaxError: unterminated string literal` | `mt5linux 1.1.1` uses Python 3.12 f-string syntax; container has Python 3.11 | Pin `mt5linux==0.1.9` in `start.sh` |
| Old logic still loads after downgrade | `__pycache__` bytecode from 1.1.1 takes priority over source | Delete stale `.pyc` files |
| `wine: '/config/.wine' is not owned by you` | Wine prefix owned by user `abc` (uid 911); startup script ran as root | Launch RPyC server as `su abc` |
| `ValueError: invalid message type: 18` | `rpyc 6.0.2` (client) incompatible with `rpyc 5.0.1` (server in Wine) | Pin `rpyc==5.0.1` on Linux client side |

Even after all fixes, MT5 builds from 2025+ began failing with an anti-tamper crash inside this image. The image had not been rebuilt since 2021 and was using an old Wine build that did not handle the newer terminal's `IsDebuggerPresent` calls correctly.

**Decision:** Abandoned `gmag11/metatrader5_vnc`. The image is unmaintained and incompatible with modern MT5 builds.

### Attempt 2 — Manual WineHQ Stable on the Host

Steps tried:
1. Installed `winehq-stable 11.0` from the WineHQ APT repository
2. Created a 64-bit Wine prefix at `/opt/mt5`
3. Ran `mt5setup.exe` inside Wine to install the terminal

**Result:**
```
A debugger has been found running in your system.
Please unload it from memory and restart your program.
```

**Root cause:** MT5's installer calls `IsDebuggerPresent()` (and `NtQueryInformationProcess`) at startup. Standard WineHQ stable's kernel stub returns `TRUE` for `IsDebuggerPresent` because Wine's internal architecture appears as a debugger from the Windows program's perspective. No environment variable (`WINEDEBUG=-all`, etc.) suppresses this — it is a kernel-level behavior.

**Cleanup:** WineHQ packages were purged, `/opt/mt5` was deleted.

---

## 3. The Solution — Official MetaQuotes Linux Package

MetaQuotes publishes an official Linux installer at:
```
https://download.terminal.free/cdn/web/metaquotes.software.corp/mt5/mt5linux.sh
```

This shell script does the following:
- Adds the WineHQ APT repository and installs **winehq-staging** (not stable)
- Configures Wine for a **Windows 11** registry mode
- Installs **WebView2** runtime (required by MT5's internal browser component)
- Downloads and installs `terminal64.exe` inside a Wine prefix

**Why this works:** WineHQ staging is patched differently from stable. The MetaQuotes package specifically uses patches that make `IsDebuggerPresent` return `FALSE` inside the MT5 process. This is the same patch set that makes MT5's self-protection mechanisms pass. The community image did not have these patches; standard stable WineHQ does not either.

---

## 4. Full Installation Steps

All commands run as root on `srv`.

### 4.1 Install Xvfb (virtual display)

MT5 terminal is a GUI application. Even in headless mode it requires a display driver to initialise its rendering stack. Xvfb provides a fake framebuffer — the terminal thinks it has a screen but no pixels are ever rendered to physical hardware.

```bash
apt-get update
apt-get install -y xvfb x11vnc
```

Start Xvfb on display `:99` for the installation session:
```bash
Xvfb :99 -screen 0 1280x800x24 &
export DISPLAY=:99
```

The screen spec `1280x800x24` means 1280×800 resolution at 24-bit colour depth. MT5 never actually renders to this display in production, but the terminal's startup sequence checks that the display is valid.

### 4.2 Download and run the official MetaQuotes installer

```bash
wget https://download.terminal.free/cdn/web/metaquotes.software.corp/mt5/mt5linux.sh
chmod +x mt5linux.sh
DISPLAY=:99 ./mt5linux.sh
```

The installer runs interactively. When asked for the installation directory, the default (`~/.mt5`) is correct. Accept all defaults.

**What is installed after this step:**

| Component | Path |
|---|---|
| Wine binary | `/opt/wine-staging/bin/wine` or `/usr/bin/wine` (symlinked) |
| Wine prefix | `/root/.mt5/` |
| MT5 terminal | `/root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe` |
| MQL5 Experts dir | `/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts/` |
| Wine version | winehq-staging (patched for MT5 anti-debug) |

### 4.3 Verify the terminal launches

```bash
DISPLAY=:99 WINEPREFIX=/root/.mt5 wine \
  "/root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe" &
sleep 20

# Check Wine processes are running
ps aux | grep -E 'wine|terminal64'
```

You should see `wineserver`, one or two `winedevice.exe` processes, and `terminal64.exe` all in the process list.

### 4.4 Install the MQL5 EA

Copy the EA source from the repo to the Wine-managed Experts directory:
```bash
cp experts/MT5Bridge.mq5 \
  "/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts/MT5Bridge.mq5"
```

Compilation requires the MT5 terminal GUI — see [Section 5](#5-one-time-broker-login-via-vnc) for VNC setup. After logging in, compile via MetaEditor (F4 → open file → F7).

### 4.5 Create the wrapper script

`systemd`'s `ExecStart` does not interpret shell quoting. The path `Program Files` contains a space. If you write `ExecStart=wine "C:\Program Files\..."` in the unit file, systemd splits on the space and passes `C:\Program` as the Wine executable path, which fails with exit code 53.

The fix is a wrapper script that lets the shell handle the quoting:

```bash
cat > /usr/local/bin/mt5-start.sh << 'EOF'
#!/bin/bash
exec /usr/bin/wine "/root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe"
EOF

chmod +x /usr/local/bin/mt5-start.sh
```

---

## 5. One-Time Broker Login via VNC

The terminal needs to authenticate with the broker server once. After the first successful login with **Save password** ticked, Wine stores the credentials in the prefix on disk. All future `terminal64.exe` starts auto-reconnect with no GUI interaction.

This step was done exactly once and does not need to be repeated unless the broker resets the password or the Wine prefix is wiped.

### Starting the VNC session

**On `srv`:**
```bash
# Make sure Xvfb is running
Xvfb :99 -screen 0 1280x800x24 &
sleep 2

# Start terminal
DISPLAY=:99 WINEPREFIX=/root/.mt5 \
  wine "/root/.mt5/drive_c/Program Files/MetaTrader 5/terminal64.exe" &
sleep 20

# Start VNC server (localhost-only, no password, persistent)
x11vnc -display :99 -localhost -nopw -forever &
```

**On your local machine:**
```bash
# SSH tunnel — forwards your local port 5900 to the server's x11vnc
ssh -L 5900:127.0.0.1:5900 srv
```

Keep the SSH tunnel terminal open. Open **TigerVNC Viewer** (or any VNC client), connect to `localhost:5900`. You will see the MT5 terminal GUI.

### Logging in

Inside MT5:
1. `File` → `Login to Trade Account`
2. Enter: Login = `26396767`, Password = (Vantage Markets password), Server = `Vantage-Live` (or whichever server appears)
3. Tick **Save password**
4. Click OK — wait for the green connection indicator in the bottom bar

### Compiling the EA

Still inside MT5 via VNC:
1. Press **F4** to open MetaEditor
2. `File` → `Open` → navigate to `MQL5/Experts/MT5Bridge.mq5`
3. Press **F7** to compile — should report **0 errors, 0 warnings**
4. Close MetaEditor
5. Open any chart (e.g., XAUUSD M1)
6. From the Navigator panel, drag `MT5Bridge` onto the chart
7. In the EA properties dialog:
   - **Inputs tab:** Port = `8002`, PollMs = `1000`, Magic = `234001`, Deviation = `50`
   - **Common tab:** tick **Allow DLL imports** (required for `ws2_32.dll` socket API)
   - Click OK
8. The EA smiley face in the top-right of the chart should be **yellow** (running). Logs tab will show `MT5Bridge: listening on port 8002`

### Verify the EA is responding

From `srv` shell:
```bash
curl http://localhost:8002/health
# → {"status":"ok","terminal_connected":true,"terminal_build":6327,"server_time_utc":"2026-11-20T07:31:00Z"}

curl http://localhost:8002/account
# → {"login":26396767,"balance":907.10,"equity":907.10,"margin":0.0,...}
```

---

## 6. Systemd Services (Auto-Start on Boot)

Both Xvfb and the MT5 terminal are managed as systemd services so they auto-start on boot and auto-restart after crashes.

### `/etc/systemd/system/xvfb.service`

```ini
[Unit]
Description=Xvfb virtual framebuffer
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/Xvfb :99 -screen 0 1280x800x24
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

`Type=simple` means systemd considers the service started as soon as the process is forked — appropriate because Xvfb never forks or daemonizes. `Restart=always` with `RestartSec=5` means if Xvfb crashes it is restarted after 5 seconds with no limit on retry count.

### `/etc/systemd/system/mt5.service`

```ini
[Unit]
Description=MetaTrader 5 terminal
After=xvfb.service network.target
Requires=xvfb.service

[Service]
Type=simple
User=root
Environment=DISPLAY=:99
Environment=WINEPREFIX=/root/.mt5
ExecStart=/usr/local/bin/mt5-start.sh
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
```

Key decisions:
- `Requires=xvfb.service` — if Xvfb stops, MT5 also stops (the terminal would crash immediately without a display anyway)
- `After=xvfb.service` — startup ordering: Xvfb must be ready before Wine launches
- `RestartSec=15` — Wine needs several seconds to clean up its socket files after a crash before it can restart cleanly; 15 seconds is a safe margin
- `DISPLAY=:99` and `WINEPREFIX=/root/.mt5` — environment variables that tell Wine which display to use and where the Windows prefix lives

### Enabling and starting

```bash
systemctl daemon-reload
systemctl enable xvfb mt5
systemctl start xvfb
sleep 5
systemctl start mt5

# Check status
systemctl status xvfb mt5
```

### Day-to-day commands

```bash
# Status
systemctl status xvfb mt5

# Stop terminal only (Xvfb stays up)
systemctl stop mt5

# Restart terminal (after EA recompile, etc.)
systemctl restart mt5

# Stop everything (complete shutdown)
systemctl stop mt5 xvfb

# Start everything from cold
systemctl start xvfb && sleep 5 && systemctl start mt5

# View live logs
journalctl -u mt5 -f
journalctl -u xvfb -f
```

---

## 7. MQL5 EA — MT5Bridge.mq5 (Detailed)

The EA is located at `experts/MT5Bridge.mq5` in the repo root. It is the bridge between the MT5 terminal and the Docker stack. It runs a minimal TCP HTTP server inside the terminal process and handles 8 endpoints.

### Why an EA and not the Python `MetaTrader5` package

The standard approach is to use the `MetaTrader5` Python package. This package communicates with the terminal via **Windows named pipes** — a kernel IPC mechanism. Named pipes only exist on Windows. Even inside Wine, a Linux Python process cannot open a Windows named pipe because the pipe endpoint exists in the Wine kernel space, not the Linux kernel space.

The EA approach bypasses this entirely. The EA runs MQL5 code **inside** the terminal process. It opens a real TCP socket using the Windows Sockets 2 API (`ws2_32.dll`). Linux Docker containers connect to this socket over the network exactly as they would connect to any other HTTP server.

### Input parameters

```mql5
input int Port      = 8002;   // TCP port to listen on
input int PollMs    = 1000;   // EA's OnTimer interval in milliseconds
input int Magic     = 234001; // Magic number stamped on all orders placed by the EA
input int Deviation = 50;     // Max slippage in points (1 point = 0.01 for XAUUSD)
```

`Port` and `PollMs` are the most important. `PollMs = 1000` means the EA checks for incoming HTTP connections every 1 second. This sets the worst-case latency for any API call: a request arriving 1 ms after a poll cycle will wait up to 999 ms for the next poll. For the candle-feed use case (5-minute candle checks), 1-second latency is irrelevant.

### Socket layer — why `ws2_32.dll`

MQL5 provides built-in socket functions (`SocketCreate`, `SocketConnect`, etc.) but these are **client-only**. There is no `SocketListen` or `SocketAccept` in MQL5's built-in API — the designers only intended MQL5 to initiate outbound connections, not accept inbound ones.

The EA imports the Windows Sockets 2 DLL directly:

```mql5
#import "ws2_32.dll"
   int socket(int af, int type, int protocol);
   int closesocket(int s);
   int bind(int s, uchar &addr[], int namelen);
   int listen(int s, int backlog);
   int accept(int s, uchar &addr[], int &addrlen);
   int recv(int s, uchar &buf[], int len, int flags);
   int send(int s, uchar &buf[], int len, int flags);
   int WSAStartup(ushort ver, uchar &data[]);
   int WSACleanup();
   int ioctlsocket(int s, uint cmd, uint &argp);
   int setsockopt(int s, int level, int optname, uchar &optval[], int optlen);
   int WSAGetLastError();
#import
```

This requires **Allow DLL imports** to be ticked in the EA's Common properties. Without it, MQL5 blocks all `#import` calls to external DLLs.

### Lifecycle — `OnInit` and `OnDeinit`

`OnInit` runs once when the EA is attached to a chart (or when the terminal starts and auto-loads it):

```mql5
int OnInit()
{
    uchar wsaData[408];
    WSAStartup(0x0202, wsaData);        // Initialize WinSock 2.2

    _server = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);  // Create TCP socket

    uint nb = 1;
    ioctlsocket(_server, FIONBIO, nb);  // Set non-blocking mode

    // sockaddr_in: family=AF_INET, port=Port, addr=0.0.0.0 (all interfaces)
    uchar addr[16];
    ArrayInitialize(addr, 0);
    addr[0] = 2;                        // sin_family = AF_INET (little-endian 2)
    addr[2] = (uchar)(Port >> 8);       // Port high byte
    addr[3] = (uchar)(Port & 0xFF);     // Port low byte

    bind(_server, addr, 16);
    listen(_server, 10);                // Up to 10 queued connections

    EventSetMillisecondTimer(PollMs);   // Schedule OnTimer every PollMs ms
    return INIT_SUCCEEDED;
}
```

**Non-blocking mode is critical.** Without `FIONBIO`, `accept()` blocks until a client connects. `OnTimer` would hang for the entire interval, stalling the terminal's event loop. With non-blocking mode, `accept()` returns immediately with `WSAEWOULDBLOCK` (10035) when no client is waiting — the timer function returns in microseconds.

`OnDeinit` cleans up when the EA is removed:
```mql5
void OnDeinit(const int reason)
{
    EventKillTimer();
    closesocket(_server);
    WSACleanup();
}
```

### Request handling — `OnTimer`

Every `PollMs` milliseconds:

```mql5
void OnTimer()
{
    uchar addrBuf[16];
    int   addrLen = 16;
    int   client  = accept(_server, addrBuf, addrLen);
    if(client == INVALID_SOCK) return;   // No connection waiting — return immediately

    // Set 2-second receive timeout on client socket
    uchar tv[4] = {0xD0, 0x07, 0x00, 0x00};   // 2000 in little-endian uint32
    setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, tv, 4);

    string raw = ReadRequest(client);
    if(raw != "")
    {
        string method, path, body;
        ParseRequest(raw, method, path, body);
        string response = RouteRequest(method, path, body);
        uchar buf[];
        StringToCharArray(response, buf, 0, StringLen(response));
        send(client, buf, ArraySize(buf), 0);
    }
    closesocket(client);
}
```

One client per timer tick. The 2-second `SO_RCVTIMEO` prevents a slow or stalled client from blocking the timer indefinitely.

### Request reading — handling Content-Length for POST

`ReadRequest` reads in 4096-byte chunks and checks for completion:

```mql5
bool IsRequestComplete(string raw)
{
    int headerEnd = StringFind(raw, "\r\n\r\n");
    if(headerEnd < 0) return false;             // Headers not fully received yet

    // GET requests end at the double CRLF
    int clPos = StringFind(lower, "content-length:");
    if(clPos < 0) return true;

    // POST: wait until we have Content-Length bytes of body too
    int cl = (int)StringToInteger(/* extract header value */);
    int bodyStart = headerEnd + 4;
    return StringLen(raw) - bodyStart >= cl;
}
```

This handles both GET (headers only) and POST (headers + body) correctly without over-reading or under-reading.

### Router

```mql5
string RouteRequest(string method, string path, string body)
{
    // Split path from query string
    if(pathOnly == "/health"   && method == "GET")  return HttpResponse(200, HandleHealth());
    if(pathOnly == "/account"  && method == "GET")  return HttpResponse(200, HandleAccount());
    if(pathOnly == "/candles"  && method == "GET")  return HttpResponse(200, HandleCandles(query));
    if(pathOnly == "/tick"     && method == "GET")  return HttpResponse(200, HandleTick(query));
    if(pathOnly == "/positions"&& method == "GET")  return HttpResponse(200, HandlePositions());
    if(pathOnly starts "/symbol/" && method == "GET") return HttpResponse(200, HandleSymbol(...));
    if(pathOnly starts "/close/"  && method == "POST") return HttpResponse(200, HandleClose(...));
    if(pathOnly == "/order"    && method == "POST") return HttpResponse(200, HandleOrder(body));
    return HttpResponse(404, "{\"error\":\"not found\"}");
}
```

### Endpoint reference

#### `GET /health`

Returns terminal connection state. Used by the Docker `mt5-bridge` container as a liveness check.

```json
{
  "status": "ok",
  "terminal_connected": true,
  "terminal_build": 6327,
  "server_time_utc": "2026-11-20T07:31:00Z"
}
```

`terminal_connected` reflects `TerminalInfoInteger(TERMINAL_CONNECTED)` — whether the terminal has an active connection to the broker server. If `false`, trading calls will fail.

#### `GET /account`

Returns account financial state. Used by the dashboard and risk management components.

```json
{
  "login": 26396767,
  "balance": 907.10,
  "equity": 907.10,
  "margin": 0.0,
  "free_margin": 907.10,
  "margin_level_pct": 0.0,
  "currency": "USD"
}
```

#### `GET /tick?symbol=XAUUSD`

Returns the current best bid/ask. Used by the executor before placing a market order to confirm the current price.

```json
{
  "symbol": "XAUUSD",
  "bid": 2634.50,
  "ask": 2634.72,
  "time": "2026-11-20T07:31:00Z"
}
```

#### `GET /symbol/XAUUSD`

Returns contract specifications. Used during strategy initialisation to get `tick_value`, `point`, `volume_min`, etc. for position sizing calculations.

```json
{
  "symbol": "XAUUSD",
  "point": 0.01,
  "spread": 21,
  "volume_min": 0.01,
  "volume_max": 500.0,
  "volume_step": 0.01,
  "tick_value": 1.0,
  "tick_size": 0.01,
  "contract_size": 100.0,
  "digits": 2,
  "trade_allowed": true
}
```

#### `GET /candles?symbol=XAUUSD&timeframe=M5&count=500`

Returns historical OHLCV candles. This is the primary data feed endpoint. The `candle-feed` service calls this every N seconds and publishes the result to Redis.

```json
[
  {
    "symbol": "XAUUSD",
    "timeframe": "M5",
    "timestamp": "2026-11-20T06:00:00Z",
    "open": 2630.12,
    "high": 2632.45,
    "low": 2628.90,
    "close": 2631.80,
    "volume": 1842,
    "spread": 21
  }
]
```

`count` is capped at 5000. `start=1` skips the current open (incomplete) bar — only closed bars are returned. Supported timeframes: `M1`, `M5`, `M15`, `M30`, `H1`, `H4`, `D1`.

The `/backtest/run` endpoint in the dashboard calls this endpoint via `mt5-bridge` to fetch historical candles for a date range, then passes them to the strategy service.

#### `GET /positions`

Returns all currently open positions. Used by the shadow-tracker and dashboard to display live P&L.

```json
[
  {
    "ticket": 123456789,
    "symbol": "XAUUSD",
    "direction": "BUY",
    "lots": 0.01,
    "open_price": 2630.50,
    "current_price": 2634.72,
    "sl": 2620.00,
    "tp": 2645.00,
    "profit": 4.22,
    "swap": -0.12,
    "commission": 0.0,
    "opened_at": "2026-11-20T06:12:00Z",
    "comment": "ema-scalp",
    "magic": 234001
  }
]
```

`POSITION_COMMISSION` was removed from MT5 in a newer terminal build (the field returns 0 always in builds 6000+). The EA hardcodes `commission = 0` to avoid a deprecated field access error.

#### `POST /order`

Places a market order. Request body:

```json
{
  "symbol": "XAUUSD",
  "direction": "BUY",
  "lots": 0.01,
  "sl": 2620.00,
  "tp": 2645.00,
  "comment": "ema-scalp"
}
```

The EA fetches the current ask (for BUY) or bid (for SELL) tick at the moment the request is processed, then calls `OrderSend` with `TRADE_ACTION_DEAL` and `ORDER_FILLING_IOC`. `Deviation = 50` points allows up to 0.50 price slippage before the broker rejects the fill.

Success response:
```json
{
  "ticket": 123456789,
  "symbol": "XAUUSD",
  "direction": "BUY",
  "lots": 0.01,
  "fill_price": 2634.72,
  "sl_price": 2620.00,
  "tp_price": 2645.00,
  "filled_at": "2026-11-20T06:12:00Z",
  "comment": "ema-scalp",
  "error": null
}
```

Failure response (retcode != TRADE_RETCODE_DONE):
```json
{
  "ticket": -1,
  "error": "RETCODE_10006: Market closed"
}
```

#### `POST /close/{ticket}`

Closes an open position by ticket number. The EA looks up the position, determines the close direction (opposite of open), fetches the current price, and calls `OrderSend` with `position = ticket`.

```json
{ "ticket": 123456789, "closed": true, "close_price": 2638.00, "profit": 7.00, "error": null }
```

### HTTP response format

All responses follow HTTP/1.1 with `Connection: close` (the socket is closed after each response — no keep-alive). `Content-Type` is always `application/json`.

```
HTTP/1.1 200 OK\r\n
Content-Type: application/json\r\n
Content-Length: 42\r\n
Connection: close\r\n
\r\n
{"status":"ok","terminal_connected":true}
```

### JSON helpers

MQL5 has no JSON library. The EA builds JSON by string concatenation using four helper functions:

```mql5
string JStr(string key, string val)   // "key":"val"  (escapes \ and ")
string JDbl(string key, double val, int prec)  // "key":3.14
string JInt(string key, long val)     // "key":42
string JBool(string key, bool val)    // "key":true
string JArray(string &items[])        // [item1,item2,...]
```

**Critical signature detail:** All helper functions take `string key` and `string val` by **value** (not `const string &`). MQL5 forbids passing a temporary string expression (like a string literal or the result of `+` concatenation) as a `const string &` parameter. This produced 15 compile errors in an earlier version. Passing by value silently copies the string and avoids the restriction.

### Minimal JSON field extractor (`JsonField`)

For parsing incoming POST bodies (order placement), the EA has a minimal `JsonField` function that finds `"key":"value"` or `"key":123` patterns:

```mql5
string JsonField(string json, string key)
{
    // Find "key" in json
    // Find the colon after it
    // If next non-whitespace char is '"' → extract string value (handle escape chars)
    // Otherwise → extract numeric value (read until , } or whitespace)
}
```

This covers the two field types used in `/order` requests (string fields like `symbol`, `direction`, `comment`; and numeric fields like `lots`, `sl`, `tp`). It does not handle nested objects or arrays — the request format is flat JSON.

---

## 8. Docker Stack Integration

### How containers reach the EA

The Docker Compose file adds this to every service:

```yaml
extra_hosts:
  - "host.docker.internal:host-gateway"
```

`host-gateway` is a special Docker Compose keyword that resolves to the host machine's IP address on the Docker bridge network. This makes the hostname `host.docker.internal` resolvable from inside any container, pointing to the Ubuntu host where Wine and the EA are running.

The `mt5-bridge` service calls the EA at:
```
EA_URL=http://host.docker.internal:8002
```

Traffic flow:
```
mt5-bridge container
  → http://host.docker.internal:8002/candles?...
  → Docker bridge network
  → Ubuntu host kernel (iptables DOCKER-USER chain)
  → Wine process, port 8002
  → ws2_32.dll accept()
  → MT5Bridge.mq5 OnTimer()
  → CopyRates() [MT5 internal API]
  → broker server
```

### mt5-bridge service

`services/mt5-bridge/` is a FastAPI application that acts as a typed Python wrapper around the EA's HTTP API. All other containers talk to `mt5-bridge` over the internal Docker network; none of them know about `host.docker.internal` or port 8002.

```python
# services/mt5-bridge/main.py (simplified)
EA_URL = os.getenv("EA_URL", "http://host.docker.internal:8002")

async def get_candles(symbol, timeframe, count):
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{EA_URL}/candles",
                                params={"symbol": symbol, "timeframe": timeframe, "count": count},
                                timeout=30)
    return resp.json()
```

`mt5-bridge` is the only container with knowledge of the EA. If the EA endpoint ever changes (port, protocol, authentication), only `mt5-bridge` needs updating.

### Port 8002 — not exposed in Docker Compose

The MT5 terminal listens on `0.0.0.0:8002` (all interfaces on the host). This port is **not** listed in `docker-compose.yml` under `ports`. It is host-local only. `mt5-bridge` reaches it via `host.docker.internal` through Docker's routing. No firewall rule or NAT is needed. No external access is possible through port 8002 (the UFW default-deny rule blocks it from the internet).

---

## 9. Verifying the Full Chain

```bash
# 1. EA is alive and terminal is connected
curl http://localhost:8002/health
# → {"status":"ok","terminal_connected":true,...}

# 2. Account data is accessible
curl http://localhost:8002/account
# → {"login":26396767,"balance":907.10,...}

# 3. Candles are coming through (from inside mt5-bridge container)
curl "http://localhost:8002/candles?symbol=XAUUSD&timeframe=M5&count=5"
# → [{...},{...},{...},{...},{...}]

# 4. mt5-bridge can reach the EA through Docker bridge
docker exec mt5-bridge curl -s http://host.docker.internal:8002/health
# → {"status":"ok",...}

# 5. Systemd services are healthy
systemctl status xvfb mt5
# → Active: active (running)
```

---

## 10. All Errors Encountered and Fixed

### During MT5 / Wine installation

| Error | Cause | Fix |
|---|---|---|
| `A debugger has been found running in your system` | Standard WineHQ stable returns `TRUE` for `IsDebuggerPresent` | Switch to official MetaQuotes installer which uses winehq-staging with MT5-specific patches |
| MT5 installer crash with community Docker image | MT5 2025+ builds added stricter anti-tamper; the `gmag11/metatrader5_vnc` image was not updated | Abandoned community image entirely |

### During EA development and compilation

| Error | Cause | Fix |
|---|---|---|
| 15× `parameter passed as reference` | Early version used `const string &` params; MQL5 rejects temporaries as const ref args | Changed all function signatures from `const string &key` → `string key` |
| 10× `SocketListen undeclared`, `SocketAccept undeclared` | MQL5 built-in socket functions are client-only — no server socket support | Rewrote entire socket layer using `#import "ws2_32.dll"` |
| `0x8004667EU — invalid numeric constant` | MQL5 does not support the `U` unsigned suffix on hex literals | Removed `U` suffix: `0x8004667EU` → `0x8004667E` |
| `POSITION_COMMISSION — deprecated` | Removed from MT5 terminal builds 6000+ | Replaced with `double comm = 0` |

### During systemd service setup

| Error | Cause | Fix |
|---|---|---|
| `wine: cannot find '/root/.mt5/drive_c/Program'` (exit code 53) | systemd `ExecStart` does not parse shell quoting; the space in `Program Files` split the argument | Created `/usr/local/bin/mt5-start.sh` wrapper; shell handles quoting correctly |

### During Docker stack deployment

| Error | Cause | Fix |
|---|---|---|
| `IndexError: list index out of range` in strategy containers | `Path(__file__).resolve().parents[2]` — only `parents[0]` and `parents[1]` exist inside Docker | Changed `parents[2]` → `parents[0]` in all three strategy `main.py` files |
| `virtual_trades table does not exist` in shadow-tracker | Docker volume mount `./shared/schema.sql:/docker-entrypoint-initdb.d/init.sql` created a directory not a file; init script never ran | Applied schema manually: `docker exec -i postgres psql -U trader -d mt5 < schema.sql` |
| `TypeError: unhashable type: 'dict'` in dashboard | Starlette `0.46+` changed `TemplateResponse` API internals, breaking Jinja2 | Pinned `starlette>=0.27,<0.46` in `dashboard/requirements.txt` |
| Port 8000 conflict on host | `mt5-bridge` originally published port 8000; already claimed by another Coolify app | Removed `ports:` block from `mt5-bridge` service (internal-only container needs no host port) |
| `NameError: name '_lifespan' is not defined` | `app = FastAPI(..., lifespan=_lifespan)` appeared before `_lifespan` function definition in `dashboard/app.py` | Moved `_lifespan` function definition above the `app = FastAPI(...)` line |
| OCO strategy not visible in dashboard | DNS race condition: OCO container tried to register with dashboard at startup before dashboard was up | Dashboard seeds all strategies directly into DB via its own `_lifespan` function; no HTTP call needed |

---

## 11. Operations Quick Reference

### On `srv`

```bash
# MT5 terminal status
systemctl status mt5

# EA liveness check
curl http://localhost:8002/health

# Full restart sequence (after MT5 crash / broker disconnect)
systemctl restart mt5

# VNC into MT5 (e.g. to recompile EA, change inputs, check charts)
# On srv:
x11vnc -display :99 -localhost -nopw -forever &
# On local machine:
ssh -L 5900:127.0.0.1:5900 srv
# Then connect TigerVNC Viewer to localhost:5900

# View MT5 / Wine crash logs
journalctl -u mt5 -n 100 --no-pager

# Kill all Wine processes (emergency)
pkill -9 wineserver; pkill -9 terminal64.exe

# Start from cold after kill
systemctl start xvfb && sleep 5 && systemctl start mt5
```

### Docker stack

```bash
# View all running containers
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'

# Follow live logs for a container
docker logs -f mt5-bridge

# Postgres shell
docker exec -it mt5-postgres psql -U trader -d mt5

# Restart a single container
docker restart mt5-dashboard

# Full redeploy: push to main branch — Coolify auto-builds and redeploys
git push origin main
```

### EA recompile procedure

Required after any change to `MT5Bridge.mq5`:

1. Copy updated file to server:
   ```bash
   scp experts/MT5Bridge.mq5 \
     srv:"/root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts/MT5Bridge.mq5"
   ```
2. Start VNC: `x11vnc -display :99 -localhost -nopw -forever &` on srv, `ssh -L 5900:127.0.0.1:5900 srv` on local
3. Connect TigerVNC to `localhost:5900`
4. Inside MT5: press F4 → open `MT5Bridge.mq5` → press F7 → verify **0 errors**
5. Remove EA from chart → drag fresh EA onto chart → enable DLL imports → OK
6. Verify: `curl http://localhost:8002/health`
