#!/usr/bin/env python3
"""Waybar custom weather module for current location (via IP) and London."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "waybar-weather"
LOCATION_CACHE = CACHE_DIR / "location.json"
WEATHER_CACHE = CACHE_DIR / "weather.json"
LOCATION_TTL_SECONDS = 1800  # 30 minutes
HTTP_TIMEOUT = 6

LONDON_COORDS = ("London", 51.5072, -0.1276)

USER_AGENT = "waybar-weather/1.0"

# WMO weather interpretation codes -> (day_icon, night_icon, description)
WMO_CODES = {
    0: ("\U000f0599", "\U000f0594", "Clear sky"),
    1: ("\U000f0595", "\U000f0f31", "Mainly clear"),
    2: ("\U000f0595", "\U000f0f31", "Partly cloudy"),
    3: ("\U000f0590", "\U000f0590", "Overcast"),
    45: ("\U000f0591", "\U000f0591", "Fog"),
    48: ("\U000f0591", "\U000f0591", "Rime fog"),
    51: ("\U000f0597", "\U000f0597", "Light drizzle"),
    53: ("\U000f0597", "\U000f0597", "Drizzle"),
    55: ("\U000f0597", "\U000f0597", "Dense drizzle"),
    56: ("\U000f0597", "\U000f0597", "Freezing drizzle"),
    57: ("\U000f0597", "\U000f0597", "Dense freezing drizzle"),
    61: ("\U000f0597", "\U000f0597", "Light rain"),
    63: ("\U000f0596", "\U000f0596", "Rain"),
    65: ("\U000f0596", "\U000f0596", "Heavy rain"),
    66: ("\U000f0596", "\U000f0596", "Freezing rain"),
    67: ("\U000f0596", "\U000f0596", "Heavy freezing rain"),
    71: ("\U000f0598", "\U000f0598", "Light snow"),
    73: ("\U000f0598", "\U000f0598", "Snow"),
    75: ("\U000f0598", "\U000f0598", "Heavy snow"),
    77: ("\U000f0598", "\U000f0598", "Snow grains"),
    80: ("\U000f0597", "\U000f0597", "Light showers"),
    81: ("\U000f0596", "\U000f0596", "Showers"),
    82: ("\U000f0596", "\U000f0596", "Heavy showers"),
    85: ("\U000f0598", "\U000f0598", "Snow showers"),
    86: ("\U000f0598", "\U000f0598", "Heavy snow showers"),
    95: ("\U000f067e", "\U000f067e", "Thunderstorm"),
    96: ("\U000f067e", "\U000f067e", "Thunderstorm with hail"),
    99: ("\U000f067e", "\U000f067e", "Heavy thunderstorm with hail"),
}


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def read_json_file(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json_file(path: Path, data: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def get_current_location() -> tuple[str, float, float] | None:
    cached = read_json_file(LOCATION_CACHE)
    now = time.time()
    if cached and (now - cached.get("ts", 0)) < LOCATION_TTL_SECONDS:
        try:
            return cached["city"], float(cached["lat"]), float(cached["lon"])
        except (KeyError, TypeError, ValueError):
            pass

    providers = [
        ("https://ipwho.is/", lambda d: (d.get("city") or d.get("country") or "Local", d["latitude"], d["longitude"]) if d.get("success", True) else None),
        ("https://ipapi.co/json/", lambda d: (d.get("city") or d.get("country_name") or "Local", d["latitude"], d["longitude"]) if not d.get("error") else None),
        ("http://ip-api.com/json/?fields=status,city,lat,lon", lambda d: (d.get("city") or "Local", d["lat"], d["lon"]) if d.get("status") == "success" else None),
    ]

    for url, parser in providers:
        try:
            parsed = parser(fetch_json(url))
            if parsed:
                city, lat, lon = parsed[0], float(parsed[1]), float(parsed[2])
                write_json_file(LOCATION_CACHE, {"city": city, "lat": lat, "lon": lon, "ts": now})
                return city, lat, lon
        except (urllib.error.URLError, TimeoutError, KeyError, TypeError, ValueError):
            continue

    # Fall back to stale cached location if network lookup failed
    if cached:
        try:
            return cached["city"], float(cached["lat"]), float(cached["lon"])
        except (KeyError, TypeError, ValueError):
            pass

    return None


def fetch_weather(city: str, lat: float, lon: float) -> dict | None:
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat:.4f}&longitude={lon:.4f}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"
        "&timezone=auto"
    )
    try:
        data = fetch_json(url)
        cur = data["current"]
        code = int(cur.get("weather_code", 3))
        is_day = bool(cur.get("is_day", 1))
        day_icon, night_icon, desc = WMO_CODES.get(code, ("\U000f0590", "\U000f0590", "Unknown"))
        return {
            "city": city,
            "temp": round(float(cur["temperature_2m"])),
            "feels_like": round(float(cur["apparent_temperature"])),
            "humidity": int(round(float(cur["relative_humidity_2m"]))),
            "wind": round(float(cur["wind_speed_10m"])),
            "icon": day_icon if is_day else night_icon,
            "desc": desc,
        }
    except (urllib.error.URLError, TimeoutError, KeyError, TypeError, ValueError):
        return None


def format_tooltip_block(w: dict) -> str:
    return (
        f"{w['city']}: {w['icon']} {w['temp']}°C ({w['desc']})\n"
        f"  Feels like {w['feels_like']}°C · Humidity {w['humidity']}% · Wind {w['wind']} km/h"
    )


def build_output(local_w: dict | None, london_w: dict | None, stale: bool = False) -> dict:
    if not local_w and not london_w:
        return {
            "text": "\U000f0590 --°C · LDN --°C",
            "tooltip": "Weather unavailable\nClick to retry",
            "class": "offline",
        }

    parts = []
    tooltip_blocks = []

    if local_w:
        parts.append(f"{local_w['icon']} {local_w['temp']}°C")
        tooltip_blocks.append(format_tooltip_block(local_w))
    else:
        parts.append("\U000f0590 --°C")

    if london_w:
        parts.append(f"LDN {london_w['temp']}°C")
        tooltip_blocks.append(format_tooltip_block(london_w))
    else:
        parts.append("LDN --°C")

    footer = "Cached (offline) · Click to refresh" if stale else "Click to refresh"
    tooltip_blocks.append(footer)

    return {
        "text": " · ".join(parts),
        "tooltip": "\n\n".join(tooltip_blocks),
        "class": "stale" if stale else "ok",
    }


def main() -> int:
    if "--clear-cache" in sys.argv:
        try:
            LOCATION_CACHE.unlink(missing_ok=True)
        except OSError:
            pass
        return 0

    local_loc = get_current_location()

    with ThreadPoolExecutor(max_workers=2) as pool:
        local_fut = pool.submit(fetch_weather, *local_loc) if local_loc else None
        london_fut = pool.submit(fetch_weather, *LONDON_COORDS)
        local_w = local_fut.result() if local_fut else None
        london_w = london_fut.result()

    if local_w or london_w:
        write_json_file(
            WEATHER_CACHE,
            {"local": local_w, "london": london_w, "ts": time.time()},
        )
        output = build_output(local_w, london_w, stale=False)
    else:
        cached = read_json_file(WEATHER_CACHE)
        if cached:
            output = build_output(cached.get("local"), cached.get("london"), stale=True)
        else:
            output = build_output(None, None)

    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
