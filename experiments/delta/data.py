"""Paginated candle fetching with a local parquet cache.

Delta caps /history/candles at 4000 bars per request, so anything longer is
fetched in overlapping windows and de-duplicated by timestamp.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from .client import DeltaClient, DeltaError

CACHE_DIR = Path(__file__).resolve().parent / "data_cache"
MAX_PER_REQUEST = 4000


class CandleStore:
    def __init__(
        self,
        client: DeltaClient,
        cache_dir: Path | None = None,
        namespace: str = "",
    ) -> None:
        self.client = client
        self.cache_dir = cache_dir or CACHE_DIR
        self.namespace = namespace
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ── fetch ───────────────────────────────────────────────────────────────

    def fetch(
        self,
        symbol: str,
        resolution: str,
        start: int,
        end: int,
        verbose: bool = False,
    ) -> list[dict]:
        """Fetch [start, end] in windows of MAX_PER_REQUEST bars."""
        seconds_per_bar = _resolution_seconds(resolution)
        window = seconds_per_bar * MAX_PER_REQUEST
        rows: dict[int, dict] = {}

        cursor = start
        while cursor < end:
            chunk_end = min(cursor + window, end)
            try:
                batch = self.client.candles(symbol, resolution, cursor, chunk_end)
            except DeltaError as exc:
                if verbose:
                    print(f"  fetch {cursor}..{chunk_end} failed: {exc}")
                batch = []
            for row in batch or []:
                rows[int(row["time"])] = row
            if verbose:
                first = datetime.fromtimestamp(cursor, tz=timezone.utc)
                print(
                    f"  {first:%m-%d %H:%M} -> {len(batch or [])} bars "
                    f"(total {len(rows)})"
                )
            cursor = chunk_end
            time.sleep(0.15)  # be polite to the rate limiter

        return [rows[k] for k in sorted(rows)]

    def cached(self, symbol: str, resolution: str, start: int, end: int) -> list[dict]:
        path = self._path(symbol, resolution, start, end)
        if not path.exists():
            return []
        import json

        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload.get("candles", [])

    def save(self, symbol: str, resolution: str, start: int, end: int, rows: list[dict]) -> Path:
        import json

        path = self._path(symbol, resolution, start, end)
        path.write_text(
            json.dumps(
                {
                    "symbol": symbol,
                    "resolution": resolution,
                    "start": start,
                    "end": end,
                    "count": len(rows),
                    "fetched_at": datetime.now(tz=timezone.utc).isoformat(),
                    "candles": rows,
                }
            ),
            encoding="utf-8",
        )
        return path

    def get_or_fetch(
        self,
        symbol: str,
        resolution: str,
        start: int,
        end: int,
        refresh: bool = False,
        verbose: bool = False,
    ) -> list[dict]:
        if not refresh:
            rows = self.cached(symbol, resolution, start, end)
            if rows:
                if verbose:
                    print(f"  cache hit: {len(rows)} bars")
                return rows
        rows = self.fetch(symbol, resolution, start, end, verbose=verbose)
        if rows:
            self.save(symbol, resolution, start, end, rows)
        return rows

    def _path(self, symbol: str, resolution: str, start: int, end: int) -> Path:
        s = datetime.fromtimestamp(start, tz=timezone.utc).strftime("%Y%m%d")
        e = datetime.fromtimestamp(end, tz=timezone.utc).strftime("%Y%m%d")
        prefix = f"{self.namespace}_" if self.namespace else ""
        return self.cache_dir / f"{prefix}{symbol}_{resolution}_{s}_{e}.json"


def _resolution_seconds(resolution: str) -> int:
    unit = resolution[-1]
    try:
        value = int(resolution[:-1])
    except ValueError:
        return 60
    return value * {"m": 60, "h": 3600, "d": 86400, "w": 604800}.get(unit, 60)


def to_bar(row: dict) -> dict:
    """Normalise a Delta candle into the shape the strategy expects."""
    return {
        "ts": int(row["time"]),
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
        "volume": float(row.get("volume") or 0.0),
    }


def clean_bars(
    bars: list[dict],
    max_range_mult: float = 8.0,
    verbose: bool = False,
) -> list[dict]:
    """Drop bars whose range is implausibly large vs the local median.

    Delta's candle feed occasionally emits phantom wicks (e.g. a 355-point low
    on a bar whose neighbours are within 1 point). Left in, a single bad print
    can fabricate hundreds of dollars of profit in a simulator, so bars above
    `max_range_mult` x the median range are replaced with a neutral bar built
    from the previous close (flat OHLC, zero volume).

    This mirrors what a live system must do: never act on an outlier print.
    """
    if not bars:
        return bars

    import statistics

    ranges = [b["high"] - b["low"] for b in bars]
    median = statistics.median(ranges)
    if median <= 0:
        return bars

    threshold = median * max_range_mult
    cleaned: list[dict] = []
    dropped = 0
    prev_close = bars[0]["close"]

    for b in bars:
        rng = b["high"] - b["low"]
        if rng > threshold:
            dropped += 1
            cleaned.append({
                "ts": b["ts"],
                "open": prev_close,
                "high": prev_close,
                "low": prev_close,
                "close": prev_close,
                "volume": 0.0,
            })
        else:
            cleaned.append(b)
            prev_close = b["close"]

    if verbose and dropped:
        print(f"  data filter: neutralised {dropped} outlier bar(s) "
              f"(>{max_range_mult:.0f}x median range)")
    return cleaned
