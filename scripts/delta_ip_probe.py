"""Show the full whitelist rejection so we know what Delta expects."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings

s = load_settings()
c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
print("clock offset:", c.sync_clock())

try:
    c.balances()
    print("balances OK - whitelist fine")
except DeltaError as exc:
    print(f"status  = {exc.status}")
    print(f"payload = {exc.payload}")
    print(f"text    = {exc}")
