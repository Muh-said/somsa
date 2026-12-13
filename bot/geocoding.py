import asyncio
import os
import time

import aiohttp

_nominatim_lock = asyncio.Lock()
_last_nominatim_request = 0.0


async def _google_reverse_geocode(lat: float, lng: float, api_key: str) -> str | None:
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={"latlng": f"{lat},{lng}", "key": api_key, "language": "uz"},
        ) as response:
            if response.status != 200:
                return None
            data = await response.json()
    if data.get("status") != "OK":
        return None
    results = data.get("results")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return None
    address = results[0].get("formatted_address")
    return address[:250] if isinstance(address, str) and address else None


async def _nominatim_reverse_geocode(lat: float, lng: float) -> str | None:
    global _last_nominatim_request
    async with _nominatim_lock:
        wait = 1.0 - (time.monotonic() - _last_nominatim_request)
        if wait > 0:
            await asyncio.sleep(wait)
        timeout = aiohttp.ClientTimeout(total=8)
        headers = {"User-Agent": "OrderBot/1.0 (reverse geocoding)"}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"lat": lat, "lon": lng, "format": "jsonv2", "zoom": 18},
            ) as response:
                _last_nominatim_request = time.monotonic()
                if response.status != 200:
                    return None
                data = await response.json()
    address = data.get("display_name")
    return address[:250] if isinstance(address, str) and address else None


async def reverse_geocode(lat: float, lng: float) -> str | None:
    api_key = os.getenv("GOOGLE_GEOCODING_API_KEY", "").strip()
    if api_key:
        try:
            address = await _google_reverse_geocode(lat, lng, api_key)
            if address:
                return address
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            pass
    try:
        return await _nominatim_reverse_geocode(lat, lng)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None