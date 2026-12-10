#!/usr/bin/env python3
"""Cross-check data/markets.geojson against aggregator sites (parsed only, never executed):

  bcme  bestchristmasmarketseurope.com/germany/   — data/raw/bcme/germany.html, embedded <script id="pts"> JSON
  becm  besteuropeanchristmasmarkets.com/germany  — data/raw/becm/markets.json (from the 60 city pages)

Usage: .venv/bin/python -I scripts/crosscheck_sites.py bcme|becm  [--against bcme|becm]

Match rule: same market if within 300 m, or within 2 km with similar names (token overlap ≥ 0.5
or one normalised name contained in the other).
Outputs: data/crosscheck_bcme.csv (one row per site market with best match) and a printed report.
"""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from pathlib import Path

from shapely.geometry import Point, shape
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "data" / "raw" / "bcme" / "germany.html"
OURS = ROOT / "data" / "markets.geojson"
KREISE = ROOT / "data" / "geojson" / "kreise.geo.json"

STOP = {"der", "die", "das", "am", "an", "im", "in", "auf", "dem", "den", "und", "zum", "zur", "von", "the", "christmas",
        "market", "weihnachtsmarkt", "weihnachtsmarkte", "christkindlmarkt", "christkindlesmarkt", "markt", "e", "v"}


def toks(s: str) -> set[str]:
    s = s.lower().replace("ä", "a").replace("ö", "o").replace("ü", "u").replace("ß", "ss")
    return {t for t in re.split(r"[^a-z]+", s) if len(t) > 2 and t not in STOP}


def dist_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def load_site(key: str) -> list[dict]:
    if key == "bcme":
        html = HTML.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'<script type="application/json" id="pts">(.*?)</script>', html, re.S)
        return [{"lat": p[0], "lon": p[1], "name": p[2], "dates": p[3]} for p in json.loads(m.group(1))]
    if key == "becm":
        return [{"lat": p["lat"], "lon": p["lon"], "name": p["name"], "dates": "", "source_type": "becm", "id": p["slug"],
                 "bundesland": ""} for p in json.loads((ROOT / "data" / "raw" / "becm" / "markets.json").read_text())]
    raise SystemExit(f"unknown site {key}")


def main():
    import sys
    key = sys.argv[1] if len(sys.argv) > 1 else "bcme"
    against = sys.argv[sys.argv.index("--against") + 1] if "--against" in sys.argv else None
    OUT = ROOT / "data" / (f"crosscheck_{key}.csv" if not against else f"crosscheck_{key}_vs_{against}.csv")
    site = load_site(key)
    if against:
        ours = load_site(against)
        for o in ours:
            o.setdefault("id", o["name"]); o.setdefault("source_type", against); o.setdefault("bundesland", "")
    else:
        ours = [{"lat": f["geometry"]["coordinates"][1], "lon": f["geometry"]["coordinates"][0], **f["properties"]}
                for f in json.loads(OURS.read_text())["features"]]

    kf = json.loads(KREISE.read_text())["features"]
    kg = [shape(f["geometry"]) for f in kf]
    tree = STRtree(kg)

    def bl(lat, lon):
        for i in tree.query(Point(lon, lat), predicate="within"):
            return kf[i]["properties"]["NAME_1"], kf[i]["properties"]["NAME_3"]
        return "?", "?"

    rows, matched_ours = [], set()
    for s in site:
        best, best_d, why = None, None, ""
        st = toks(s["name"])
        for j, o in enumerate(ours):
            d = dist_m((s["lat"], s["lon"]), (o["lat"], o["lon"]))
            if d > 2000:
                continue
            ot = toks(o["name"])
            # tokens match when equal or one is a ≥5-char prefix of the other (Aschaffenburg ~ Aschaffenburger)
            common = sum(1 for a in st if any(a == b or (min(len(a), len(b)) >= 5 and (a.startswith(b) or b.startswith(a))) for b in ot))
            sim = common / max(1, min(len(st), len(ot))) if st and ot else 0
            ok = d <= 300 or (sim >= 0.5) or (st and ot and (st <= ot or ot <= st))
            if ok and (best_d is None or d < best_d):
                best, best_d, why = j, d, f"{'≤300 m' if d <= 300 else 'name'}"
        s["bundesland"], s["kreis"] = bl(s["lat"], s["lon"])
        if best is not None:
            matched_ours.add(best)
        o = ours[best] if best is not None else {}
        rows.append({"site_name": s["name"], "site_dates": s["dates"], "lat": s["lat"], "lon": s["lon"],
                     "bundesland": s["bundesland"], "kreis": s["kreis"], "matched": best is not None,
                     "match_rule": why, "distance_m": round(best_d) if best_d is not None else "",
                     "our_id": o.get("id", ""), "our_name": o.get("name", ""), "our_source": o.get("source_type", "")})

    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    n_site, n_hit = len(site), sum(r["matched"] for r in rows)
    print(f"site markets: {n_site}   our markets: {len(ours)}")
    print(f"site markets also in ours: {n_hit} ({n_hit / n_site:.0%})   our markets matched by site: {len(matched_ours)} ({len(matched_ours) / len(ours):.0%})")
    print(f"site-only (missing from ours): {n_site - n_hit}   ours-only: {len(ours) - len(matched_ours)}")
    print("our matched markets by source:", dict(Counter(ours[j]["source_type"] for j in matched_ours)))
    print("ours-only by source:", dict(Counter(o["source_type"] for j, o in enumerate(ours) if j not in matched_ours)))
    print("\nper Bundesland   site | site∩ours | ours total")
    for o in ours:
        if not o.get("bundesland"):
            o["bundesland"] = bl(o["lat"], o["lon"])[0]
    ours_bl = Counter(o["bundesland"] for o in ours)
    site_bl = Counter(r["bundesland"] for r in rows)
    hit_bl = Counter(r["bundesland"] for r in rows if r["matched"])
    for b, n in site_bl.most_common():
        print(f"  {b:26s} {n:4d} | {hit_bl[b]:4d} | {ours_bl[b]:4d}")
    print("\nlargest site-only cities/Kreise:", Counter(r["kreis"] for r in rows if not r["matched"]).most_common(15))
    print("\nsample site-only markets:", [r["site_name"] for r in rows if not r["matched"]][:25])


if __name__ == "__main__":
    main()
