"""Verify a Delta API key: which environment recognises it, and is the secret missing?

Distinguishing the failure modes is the useful part:
  * "invalid api-key"          -> key unknown to that environment
  * "signature"/"Unauthorized" -> key exists, secret is wrong/missing
"""
from __future__ import annotations
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request

KEY = "uf5pQlPpqqLnL26vOe20B9Iekgbeg7"   # key only; no secret supplied

ENVS = {
    "testnet": "https://cdn-ind.testnet.deltaex.org",
    "prod": "https://api.india.delta.exchange",
}


def call(base: str, path: str, key: str, secret: str) -> tuple[int, str]:
    ts = str(int(time.time()))
    payload = "GET" + ts + path
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        base + path,
        headers={"api-key": key, "timestamp": ts, "signature": sig,
                 "Accept": "application/json", "User-Agent": "probe/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode()[:300]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]
    except Exception as exc:
        return 0, f"{type(exc).__name__}: {exc}"


print(f"key length = {len(KEY)}")
print("(Delta API secrets are typically 64 chars; a 32-char value is the KEY)\n")

for name, base in ENVS.items():
    print(f"=== {name} ({base}) ===")

    # 1) public: proves reachability without any credential
    code, body = call(base, "/v2/ticker/XAUTUSD", "", "") if False else (0, "")
    try:
        with urllib.request.urlopen(base + "/v2/tickers/XAUTUSD", timeout=15) as r:
            d = json.loads(r.read().decode())["result"]
        print(f"  public ticker   OK   mark={d.get('mark_price')}")
    except Exception as exc:
        print(f"  public ticker   FAIL {type(exc).__name__}: {exc}")
        continue

    # 2) signed with this key and a deliberately wrong secret
    code, body = call(base, "/v2/wallet/balances", KEY, "wrong-secret-probe")
    print(f"  signed (bad secret) -> HTTP {code}: {body[:160]}")

    # 3) signed with key as secret too (some people paste combined creds)
    code, body = call(base, "/v2/wallet/balances", KEY, KEY)
    print(f"  signed (key as secret) -> HTTP {code}: {body[:160]}")
    print()
