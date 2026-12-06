"""Counts requests per hour in memory and writes them to traffic_hourly once a
minute (one upsert per hour+kind), so counting never slows a request down."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime, timezone

from pymongo import UpdateOne

from src.database.mongo import collection

log = logging.getLogger("mingly.traffic")
_counts: Counter = Counter()  # (hour, kind) -> n


def _hour() -> datetime:
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)


def record(path: str, status: int) -> None:
    if path.startswith(("/static/", "/media/")) or path == "/api/health":
        return
    if status >= 500:
        kind = "error"
    elif path.startswith("/api/"):
        kind = "api"
    else:
        kind = "page"
    _counts[(_hour(), kind)] += 1


def record_ws() -> None:
    _counts[(_hour(), "ws")] += 1


async def flush() -> None:
    if not _counts:
        return
    rows = dict(_counts)
    _counts.clear()
    try:
        # _id matches the model's composite key ("<hour iso>|<kind>"), see database/orm.py
        await collection("traffic_hourly").bulk_write([
            UpdateOne({"_id": f"{h.isoformat()}|{k}"},
                      {"$inc": {"count": n}, "$setOnInsert": {"hour": h, "kind": k}}, upsert=True)
            for (h, k), n in rows.items()
        ], ordered=False)
    except Exception as exc:  # noqa: BLE001 - put back, retry next minute
        _counts.update(rows)
        log.warning("traffic flush failed: %s", type(exc).__name__)


async def flusher(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except asyncio.TimeoutError:
            pass
        await flush()
