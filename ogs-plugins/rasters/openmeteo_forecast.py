"""Open-Meteo 14-day daily weather forecast as an Open Geo Service raster plugin.

Open-Meteo serves forecasts per point, not as files, so this plugin samples the requested
bbox on a regular grid (default 0.25°, the native resolution of ECMWF IFS 0.25°) and asks
the API for many points per request. One download fetches every variable for every lead
day; it is cached in-process for an hour and shared by all templates that use this class,
so ingesting the five de-xmas forecast datasets costs one set of API calls, not five.

Template params:
    variable         Open-Meteo daily variable (snowfall_sum, snow_depth_max, temperature_2m_max,
                     temperature_2m_min, precipitation_sum)
    scale            multiply values by this (snow_depth_max is metres → 100 for cm)
    max_lead_days    forecast length, ≤ 16 (default 14)
    grid_step        grid spacing in degrees (default 0.25)
    model            Open-Meteo `models` value (default best_match)

Data: Open-Meteo.com, CC BY 4.0. The free API is for non-commercial use, ≤ 10 000 calls/day;
a 0.25° Germany grid (~1 200 points × 14 days × 5 variables) weighs roughly 2–3 000 calls.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
import requests
import xarray as xr

from open_geo_service.streaming import BaseDatasetPlugin, normalize_period

log = logging.getLogger(__name__)

API_URL = "https://api.open-meteo.com/v1/forecast"
DAILY_VARIABLES = ("snowfall_sum", "snow_depth_max", "temperature_2m_max", "temperature_2m_min", "precipitation_sum")
TIMEZONE = "Europe/Berlin"
BATCH = 150          # points per request (keeps the GET URL short)
PAUSE_S = 1.0        # between requests
CACHE_TTL_S = 3600

_cache: dict[tuple, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


def _grid(bbox: list[float], step: float) -> tuple[np.ndarray, np.ndarray]:
    xmin, ymin, xmax, ymax = bbox
    lons = np.round(np.arange(np.floor(xmin / step) * step, np.ceil(xmax / step) * step + step / 2, step), 4)
    lats = np.round(np.arange(np.ceil(ymax / step) * step, np.floor(ymin / step) * step - step / 2, -step), 4)
    return lats, lons  # lats descending (north-up)


def _get(session: requests.Session, params: dict[str, Any]) -> list[dict[str, Any]]:
    for attempt in range(6):
        r = session.get(API_URL, params=params, timeout=120)
        if r.status_code == 429 or r.status_code >= 500:
            wait = min(60, 2 ** attempt * 5)
            log.warning("Open-Meteo %s, retrying in %ss", r.status_code, wait)
            time.sleep(wait)
            continue
        if r.status_code == 400:
            raise ValueError(f"Open-Meteo rejected the request: {r.text[:300]}")
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else [data]
    r.raise_for_status()
    raise RuntimeError("Open-Meteo: retries exhausted")


def _download(bbox: list[float], step: float, days: int, model: str) -> dict[str, Any]:
    """Fetch all DAILY_VARIABLES on the grid → {'time': [...], 'lats', 'lons', var: ndarray(t, y, x)}."""
    lats, lons = _grid(bbox, step)
    yy, xx = np.meshgrid(lats, lons, indexing="ij")
    pts = list(zip(yy.ravel(), xx.ravel()))
    out = {v: np.full((days, len(lats), len(lons)), np.nan, dtype="float32") for v in DAILY_VARIABLES}
    times: list[str] | None = None
    session = requests.Session()
    session.headers["User-Agent"] = "open-geo-service-openmeteo-plugin/0.1"
    log.info("Open-Meteo: %d grid points (%d x %d) in %d requests", len(pts), len(lats), len(lons), -(-len(pts) // BATCH))
    for i in range(0, len(pts), BATCH):
        chunk = pts[i : i + BATCH]
        res = _get(session, {
            "latitude": ",".join(f"{p[0]:.4f}" for p in chunk),
            "longitude": ",".join(f"{p[1]:.4f}" for p in chunk),
            "daily": ",".join(DAILY_VARIABLES),
            "forecast_days": days,
            "timezone": TIMEZONE,
            "models": model,
        })
        for k, loc in enumerate(res):
            j = i + k
            iy, ix = divmod(j, len(lons))
            daily = loc["daily"]
            if times is None:
                times = daily["time"]
            for v in DAILY_VARIABLES:
                vals = daily.get(v)
                if vals is not None:
                    out[v][: len(vals), iy, ix] = np.array([np.nan if x is None else x for x in vals], dtype="float32")
        time.sleep(PAUSE_S)
    return {"time": times or [], "lats": lats, "lons": lons, **out}


def forecast_grid(bbox: list[float], step: float, days: int, model: str) -> dict[str, Any]:
    key = (tuple(round(b, 4) for b in bbox), step, days, model)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL_S:
            return hit[1]
        data = _download(list(bbox), step, days, model)
        _cache[key] = (time.time(), data)
        return data


class OpenMeteoForecastPlugin(BaseDatasetPlugin):
    max_concurrency = 1
    commit_batch_size = 16

    def __init__(self, variable: str = "snowfall_sum", scale: float = 1.0, max_lead_days: int = 14,
                 grid_step: float = 0.25, model: str = "best_match", **_: Any) -> None:
        if variable not in DAILY_VARIABLES:
            raise ValueError(f"variable must be one of {DAILY_VARIABLES}, got {variable!r}")
        if not 1 <= int(max_lead_days) <= 16:
            raise ValueError("max_lead_days must be between 1 and 16")
        self.variable = variable
        self.scale = float(scale)
        self.max_lead_days = int(max_lead_days)
        self.grid_step = float(grid_step)
        self.model = model

    async def periods(self, start: str, end: str) -> list[str]:
        """Lead days from today (Europe/Berlin ≈ UTC+1) for max_lead_days, clipped to [start, end]."""
        today = (datetime.now(timezone.utc) + timedelta(hours=1)).date()
        first = max(today, date.fromisoformat(start[:10]))
        days = [(today + timedelta(days=i)).isoformat() for i in range(self.max_lead_days)]
        return [d for d in days if first.isoformat() <= d <= end[:10]]

    def fetch_period(self, period_id: str, bbox: list[float], **params: Any) -> xr.Dataset:
        variable = params.get("variable", self.variable)
        scale = float(params.get("scale", self.scale))
        grid = forecast_grid(bbox, self.grid_step, self.max_lead_days, self.model)
        day = period_id[:10]
        if day not in grid["time"]:
            raise ValueError(f"{day} is not in the current Open-Meteo forecast ({grid['time'][:1]}…{grid['time'][-1:]})")
        values = grid[variable][grid["time"].index(day)] * scale
        da = xr.DataArray(values.astype("float32"), dims=("y", "x"),
                          coords={"y": grid["lats"], "x": grid["lons"]}, name=variable)
        return normalize_period(da, variable=params.get("store_variable", variable), period=day)
