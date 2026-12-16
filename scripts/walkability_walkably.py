#!/usr/bin/env python3
"""Step 6 — walkability per Christmas market from Walkably (Zenodo 10.5281/zenodo.24889047, ODbL).

Walkably scores 55 m hexagonal street cells 0–100 (Reach 60 % = walks to 8 daily needs, street quality 40 %).
The 16.6 GB europe.pmtiles is not downloaded: for each market we read only the zoom-14 vector tile that contains
it, via HTTP range requests, decode layer `hex`, and take the scored cell containing the market point — or, when
the point is on no scored cell (a square, a park), the nearest scored cell within 150 m.

Outputs data/walkability.csv (one row per market). Tiles are cached in data/raw/walkably/tiles/.
Usage:  .venv/bin/python -I scripts/walkability_walkably.py
"""

from __future__ import annotations

import csv
import gzip
import json
import math
import time
from pathlib import Path

import mapbox_vector_tile
import requests
from pmtiles.reader import Reader
from shapely.geometry import Point, shape

ROOT = Path(__file__).resolve().parent.parent
URL = "https://zenodo.org/records/24889047/files/europe.pmtiles?download=1"
CACHE = ROOT / "data" / "raw" / "walkably" / "tiles"
MARKETS = ROOT / "data" / "markets.geojson"
OUT = ROOT / "data" / "walkability.csv"
Z = 14
MAX_NEAREST_M = 150
NEEDS = ["groceries", "food_drink", "shops", "health", "school", "parks", "culture", "transit"]

session = requests.Session()
session.headers["User-Agent"] = "de-xmas-research/0.1"
_requests = 0


_ranges: dict[tuple[int, int], bytes] = {}   # header + directories are re-read for every tile: keep them
_last = 0.0
PACE_S = 1.1                                  # Zenodo rate-limits bursts (HTTP 429)
RANGE_CACHE = ROOT / "data" / "raw" / "walkably" / "ranges"


def get_bytes(offset: int, length: int) -> bytes:
    global _requests, _last
    key = (offset, length)
    if key in _ranges:
        return _ranges[key]
    disk = RANGE_CACHE / f"{offset}_{length}.bin"
    if disk.exists():
        _ranges[key] = disk.read_bytes()
        return _ranges[key]
    for attempt in range(8):
        wait = PACE_S - (time.time() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.time()
        r = session.get(URL, headers={"Range": f"bytes={offset}-{offset + length - 1}"}, timeout=120)
        if r.status_code == 206:
            _requests += 1
            _ranges[key] = r.content
            if length <= 2_000_000:  # directories are small: keep them across runs
                RANGE_CACHE.mkdir(parents=True, exist_ok=True)
                disk.write_bytes(r.content)
            return r.content
        retry = int(r.headers.get("Retry-After", "0") or 0)
        time.sleep(max(retry, 5 * 2 ** min(attempt, 4)))
    r.raise_for_status()
    raise RuntimeError(f"range request failed: HTTP {r.status_code}")


def tile_xy(lat: float, lon: float, z: int) -> tuple[int, int, float, float]:
    """Tile x, y and the point's fractional position inside the tile (0..1, y down)."""
    n = 2 ** z
    fx = (lon + 180.0) / 360.0 * n
    lr = math.radians(lat)
    fy = (1.0 - math.asinh(math.tan(lr)) / math.pi) / 2.0 * n
    return int(fx), int(fy), fx - int(fx), fy - int(fy)


def load_tile(reader: Reader, compressed: bool, x: int, y: int):
    p = CACHE / f"{Z}" / f"{x}" / f"{y}.mvt"
    if p.exists():
        data = p.read_bytes()
    else:
        data = reader.get(Z, x, y)
        if data is None:
            return None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    if compressed or data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return mapbox_vector_tile.decode(data, default_options={"y_coord_down": True})


def main():
    reader = Reader(get_bytes)
    header = reader.header()
    compressed = "GZIP" in str(header.get("tile_compression", "")).upper()
    meta = reader.metadata()
    print(f"PMTiles: zoom {header.get('min_zoom')}–{header.get('max_zoom')}, compression {header.get('tile_compression')}, "
          f"layers {[l.get('id') for l in meta.get('vector_layers', [])]}")

    markets = json.loads(MARKETS.read_text())["features"]
    rows, tiles = [], {}
    for i, f in enumerate(markets, 1):
        lon, lat = f["geometry"]["coordinates"]
        x, y, px, py = tile_xy(lat, lon, Z)
        if (x, y) not in tiles:
            tiles[(x, y)] = load_tile(reader, compressed, x, y)
        tile = tiles[(x, y)]
        row = {"market_id": f["id"], "name": f["properties"]["name"], "city": f["properties"]["city"],
               "bundesland": f["properties"]["bundesland"], "geocode_method": f["properties"]["geocode_method"],
               "lat": lat, "lon": lon, "match": "no_tile", "dist_m": "", "s": "", "r": "", "q": "", "est": "",
               **{f"min_{n}": "" for n in NEEDS}}
        if tile and "hex" in tile:
            layer = tile["hex"]
            ext = layer.get("extent", 4096)
            pt = Point(px * ext, py * ext)
            m_per_unit = 40075016.686 * math.cos(math.radians(lat)) / (2 ** Z) / ext
            best, best_d = None, None
            for feat in layer["features"]:
                props = feat["properties"]
                if props.get("s") is None:
                    continue
                d = shape(feat["geometry"]).distance(pt) * m_per_unit
                if best_d is None or d < best_d:
                    best, best_d = props, d
                    if d == 0:
                        break
            if best is not None and best_d <= MAX_NEAREST_M:
                row.update(match="contains" if best_d == 0 else "nearest", dist_m=round(best_d),
                           s=best.get("s"), r=best.get("r"), q=best.get("q"), est=best.get("est", ""),
                           **{f"min_{n}": best.get(f"m{k}", "") for k, n in enumerate(NEEDS)})
            else:
                row["match"] = f"none_within_{MAX_NEAREST_M}m"
        rows.append(row)
        if i % 50 == 0:
            print(f"  {i}/{len(markets)} markets, {len(tiles)} tiles, {_requests} range requests")

    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    from collections import Counter
    scored = [r for r in rows if r["s"] != ""]
    print(f"\nmarkets: {len(rows)}  scored: {len(scored)}  match: {dict(Counter(r['match'] for r in rows))}")
    print(f"tiles: {len(tiles)}  range requests: {_requests}")
    if scored:
        ss = sorted(float(r["s"]) for r in scored)
        q = lambda p: ss[min(len(ss) - 1, int(p * len(ss)))]
        print(f"score min {ss[0]}  p25 {q(.25)}  median {q(.5)}  p75 {q(.75)}  p90 {q(.9)}  max {ss[-1]}")
        print("top 10:")
        for r in sorted(scored, key=lambda r: -float(r["s"]))[:10]:
            print(f"  {float(r['s']):5.1f}  {r['name'][:50]} ({r['city']}, {r['match']})")
        print("bottom 10:")
        for r in sorted(scored, key=lambda r: float(r["s"]))[:10]:
            print(f"  {float(r['s']):5.1f}  {r['name'][:50]} ({r['city']}, {r['match']}, geocode {r['geocode_method']})")


if __name__ == "__main__":
    main()
