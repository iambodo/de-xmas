#!/usr/bin/env python3
"""Build the data for the static map (site/, GitHub Pages): site/data/forecast.json.

Runs without DHIS2 or Open Geo Service, so a GitHub Action can refresh it daily. It reproduces their method:
  - Open-Meteo daily snowfall on the same 0.25° grid as the OGS plugin (ogs-plugins/rasters/openmeteo_forecast.py),
    today … today+13, Europe/Berlin
  - market value = the grid cell the market lies in (what scripts/import_forecast.py gets from OGS)
  - Kreis value  = area-weighted mean of the cells overlapping the Kreis (what OGS aggregate_by_features delivers)
  - market class = the DHIS2 indicator "Snowy walkable market":
        2 walkability ≥ 85 and snowfall ≥ 1 cm, 1 walkability ≥ 85, 0 otherwise

Inputs: data/markets.geojson, data/walkability.csv, data/geojson/kreise.geo.json (scripts/fetch_sources.sh).
Kreis boundaries are not written to site/: the page loads them from deutschlandGeoJSON at runtime.
Data: Open-Meteo.com (CC BY 4.0), Walkably (ODbL).
Usage: .venv/bin/python -I scripts/build_site.py [--dry-run]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from shapely.geometry import box, shape
from shapely.strtree import STRtree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_orgunits import kreis_name  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data" / "forecast.json"
API = "https://api.open-meteo.com/v1/forecast"
BBOX = (5.87, 47.27, 15.04, 55.06)
STEP = 0.25
DAYS = 14
BATCH = 150
WALK_MIN, SNOW_MIN = 85, 1.0


def grid_cells(kreise):
    """Grid points (cell centres) whose 0.25° cell overlaps any Kreis."""
    tree = STRtree(kreise)
    xmin, ymin, xmax, ymax = BBOX
    pts = []
    lat = math.floor(ymin / STEP) * STEP
    while lat <= ymax + STEP:
        lon = math.floor(xmin / STEP) * STEP
        while lon <= xmax + STEP:
            cell = box(lon - STEP / 2, lat - STEP / 2, lon + STEP / 2, lat + STEP / 2)
            if len(tree.query(cell, predicate="intersects")):
                pts.append((round(lat, 4), round(lon, 4)))
            lon += STEP
        lat += STEP
    return pts


def fetch(pts):
    s = requests.Session()
    s.headers["User-Agent"] = "de-xmas-research/0.1"
    snow, dates = {}, None
    for i in range(0, len(pts), BATCH):
        chunk = pts[i:i + BATCH]
        params = {"latitude": ",".join(str(p[0]) for p in chunk), "longitude": ",".join(str(p[1]) for p in chunk),
                  "daily": "snowfall_sum", "forecast_days": DAYS, "timezone": "Europe/Berlin", "models": "best_match"}
        for attempt in range(6):
            r = s.get(API, params=params, timeout=120)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(min(60, 5 * 2 ** attempt))
                continue
            r.raise_for_status()
            break
        res = r.json()
        res = res if isinstance(res, list) else [res]
        for p, d in zip(chunk, res):
            snow[p] = [None if v is None else float(v) for v in d["daily"]["snowfall_sum"]]
            dates = dates or d["daily"]["time"]
        time.sleep(1.0)
    return dates, snow


def cell_of(lat, lon):
    return (round(round(lat / STEP) * STEP, 4), round(round(lon / STEP) * STEP, 4))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="no API calls; report what would be fetched")
    args = ap.parse_args()

    kf = json.loads((ROOT / "data" / "geojson" / "kreise.geo.json").read_text())["features"]
    kgeom = [shape(f["geometry"]) for f in kf]
    pts = grid_cells(kgeom)
    markets = json.loads((ROOT / "data" / "markets.geojson").read_text())["features"]
    walk = {r["market_id"]: float(r["s"]) for r in csv.DictReader((ROOT / "data" / "walkability.csv").open(encoding="utf-8"))
            if r["s"]}
    print(f"grid cells over Germany: {len(pts)} · markets: {len(markets)} · Kreise: {len(kf)}")
    if args.dry_run:
        print(f"would fetch snowfall_sum for {len(pts)} points in {math.ceil(len(pts) / BATCH)} requests")
        return

    dates, snow = fetch(pts)
    cells = {p: box(p[1] - STEP / 2, p[0] - STEP / 2, p[1] + STEP / 2, p[0] + STEP / 2) for p in pts}
    ctree_keys = list(cells)
    ctree = STRtree([cells[p] for p in ctree_keys])

    kreise = {}
    for f, g in zip(kf, kgeom):
        w = []
        for idx in ctree.query(g, predicate="intersects"):
            p = ctree_keys[idx]
            a = cells[p].intersection(g).area
            if a > 0:
                w.append((p, a))
        vals = []
        for t in range(len(dates)):
            num = sum(a * snow[p][t] for p, a in w if snow[p][t] is not None)
            den = sum(a for p, a in w if snow[p][t] is not None)
            vals.append(round(num / den, 2) if den else None)
        pr = f["properties"]
        kreise[f"DE-K{pr['ID_3']}"] = {"n": kreis_name(pr), "bl": pr["NAME_1"], "v": vals}

    out_m, missing = [], 0
    for f in markets:
        pr = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        v = snow.get(cell_of(lat, lon))
        if v is None:
            missing += 1
            v = [None] * len(dates)
        w = walk.get(pr["id"])
        cls = [None if w is None else (2 if w >= WALK_MIN and (x or 0) >= SNOW_MIN else 1 if w >= WALK_MIN else 0) for x in v]
        out_m.append({"id": pr["id"], "n": pr["name"], "c": pr["city"],
                      "k": kreise.get(pr["kreis_code"], {}).get("n", pr["kreis"]), "kc": pr["kreis_code"],
                      "bl": pr["bundesland"], "lat": round(lat, 5), "lon": round(lon, 5), "w": w,
                      "sd": pr["start_date"] or None, "ed": pr["end_date"] or None, "src": pr["source_type"],
                      "url": pr["source_url"], "snow": [None if x is None else round(x, 2) for x in v], "cls": cls})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "run": datetime.now(timezone.utc).isoformat(timespec="minutes"), "dates": dates,
        "source": "Open-Meteo daily snowfall_sum, best_match, 0.25° grid, Europe/Berlin",
        "thresholds": {"walkability": WALK_MIN, "snowfall_cm": SNOW_MIN},
        "markets": out_m, "kreise": kreise}, ensure_ascii=False, separators=(",", ":")))
    snowy = sum(1 for m in out_m if 2 in m["cls"])
    print(f"forecast {dates[0]} … {dates[-1]} · markets without a grid cell: {missing} · "
          f"markets snowy & walkable on ≥1 day: {snowy} · wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
