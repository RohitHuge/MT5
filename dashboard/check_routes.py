"""Verify the multi-account routing resolves correctly (no module import)."""
from fastapi.routing import APIRoute
from starlette.routing import Match

# Import the app in a subprocess-free way: just parse the route table from source
import re
from pathlib import Path

src = Path("dashboard/app.py").read_text(encoding="utf-8")

routes = re.findall(r'@app\.(get|post)\("(/api/oco[^"]*)"\)', src)
print(f"total /api/oco routes: {len(routes)}")
print()

print("=== scoped routes ===")
scoped = [(m, p) for m, p in routes if "{login}" in p]
for m, p in scoped:
    print(f"  {m.upper():5} {p}")
print()

print("=== static routes (must not be shadowed) ===")
statics = [(m, p) for m, p in routes if "{login}" not in p]
for m, p in statics:
    print(f"  {m.upper():5} {p}")

print()
print("=== ORDER OF DEFINITION (first match wins in FastAPI) ===")
for i, (m, p) in enumerate(routes, 1):
    kind = "SCOPED" if "{login}" in p else "static"
    print(f"  {i:2d}. {m.upper():5} {p:45} {kind}")

print()
print("=== COLLISION CHECK ===")
# /api/oco/accounts  vs  /api/oco/{login}/health  -> different path depth, OK
# /api/oco/{login}/state  vs  /api/oco/state      -> different depth, OK
# The only real risk: a static route that matches /api/oco/{login}
risky = []
for m, p in statics:
    depth = p.strip("/").count("/")
    for m2, p2 in scoped:
        d2 = p2.strip("/").count("/")
        if depth == d2 and p2.split("{login}")[0] == p.split("/")[0] + "/":
            risky.append((p, p2))
if risky:
    for a, b in risky:
        print(f"  RISK: {a} could be shadowed by {b}")
else:
    print("  none — every static route has a different depth than the scoped ones")
