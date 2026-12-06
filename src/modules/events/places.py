"""Place search + static maps through Geoapify. The API key stays on the server."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from src.config import get_settings
from src.core.exceptions import AppError

settings = get_settings()
log = logging.getLogger("mingly.places")
_cache: dict[str, tuple[float, object]] = {}


def configured() -> bool:
    return bool(settings.geoapify_api_key)


def _get(url: str, binary: bool = False):
    req = urllib.request.Request(url, headers={"Accept": "image/png" if binary else "application/json", "User-Agent": "mingly-server"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = resp.read()
    return data if binary else json.loads(data.decode())


async def search(text: str, near: tuple[float, float] | None = None, limit: int = 5) -> list[dict]:
    """Top places for what the host is typing: name, full address, lat, lon."""
    text = (text or "").strip()
    if len(text) < 3:
        return []
    if not configured():
        raise AppError(503, "PLACES_UNAVAILABLE", "Location search isn't set up yet. Type the venue name instead.")
    params = {"text": text, "limit": str(limit), "format": "json", "apiKey": settings.geoapify_api_key}
    if near:
        params["bias"] = f"proximity:{near[1]},{near[0]}"
    key = f"s:{text.lower()}:{near and (round(near[0], 1), round(near[1], 1))}"
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < 3600:
        return hit[1]  # type: ignore[return-value]
    try:
        data = await asyncio.to_thread(_get, "https://api.geoapify.com/v1/geocode/autocomplete?" + urllib.parse.urlencode(params))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        log.warning("place search failed: %s", type(exc).__name__)
        raise AppError(503, "PLACES_UNAVAILABLE", "Location search is busy. Please try again in a moment.") from exc
    out = []
    for r in data.get("results", [])[:limit]:
        if r.get("lat") is None or r.get("lon") is None:
            continue
        name = r.get("name") or r.get("address_line1") or r.get("formatted") or ""
        out.append({
            "name": str(name)[:150],
            "address": str(r.get("formatted") or r.get("address_line2") or "")[:300],
            "lat": float(r["lat"]), "lon": float(r["lon"]),
        })
    if len(_cache) > 2000:
        _cache.clear()
    _cache[key] = (time.monotonic(), out)
    return out


async def static_map(lat: float, lon: float, width: int = 640, height: int = 320) -> bytes:
    key = f"m:{lat:.5f}:{lon:.5f}:{width}x{height}"
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < 86400:
        return hit[1]  # type: ignore[return-value]
    if not configured():
        raise AppError(503, "MAPS_UNAVAILABLE", "Maps aren't set up yet.")
    params = {
        "style": "osm-bright", "width": str(width), "height": str(height), "scaleFactor": "2",
        "center": f"lonlat:{lon},{lat}", "zoom": "15",
        "marker": f"lonlat:{lon},{lat};type:awesome;color:#ff3d7f;size:x-large;icon:heart",
        "apiKey": settings.geoapify_api_key,
    }
    try:
        png = await asyncio.to_thread(_get, "https://maps.geoapify.com/v1/staticmap?" + urllib.parse.urlencode(params), True)
    except (urllib.error.URLError, TimeoutError) as exc:
        log.warning("static map failed: %s", type(exc).__name__)
        raise AppError(503, "MAPS_UNAVAILABLE", "The map couldn't load. Please try again.") from exc
    _cache[key] = (time.monotonic(), png)
    return png
