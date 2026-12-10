#!/usr/bin/env python3
"""Select aggregator markets for German cities ranked 11-40 plus user-named cities
(data/raw/aggregator/tier2_cities.json) that are not yet in data/markets.geojson.

Inputs (parsed only): data/raw/bcme/markets_by_city.json (+ germany.html for dates), data/raw/becm/markets.json,
data/crosscheck_bcme.csv / crosscheck_becm.csv (run scripts/crosscheck_sites.py first: 'matched' = already ours).

Rules: skip records already matched to ours; skip 0,0 coordinates; drop a section ("Market - Place") when its
main market is already ours or kept in the same city; dedupe across sites (≤ 300 m, or ≤ 2 km with the same base
name). Prefers bcme (it carries the official website link). Dates only when the site marks them confirmed for 2026.
Output: data/raw/aggregator/tier2.json
"""

from __future__ import annotations

import csv
import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
ALIAS = {"nurnberg": ["nuremberg"], "hannover": ["hanover"], "freiburgimbreisgau": ["freiburg"], "hallesaale": ["halle"]}
MONTHS = {"Nov": 11, "Dec": 12, "Jan": 1}


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("­", "").replace("​", "")).strip()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", clean(s).lower().replace("ß", "ss")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]+", "", re.sub(r"\(.*?\)", "", s))


def base(name: str) -> str:
    """Main-market part of 'Market - Place' / 'Market – Place', normalised; drop city-name suffixes."""
    return norm(re.split(r"\s[-–]\s", clean(name))[0])


def dist(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def main():
    cfg = json.loads((RAW / "aggregator" / "tier2_cities.json").read_text())
    targets = [c for c in cfg["tier2"] + cfg["named"] if c not in cfg.get("skip_aggregator_for", [])]

    def tcity(c):
        n = norm(c)
        for t in targets:
            if n == norm(t) or n in ALIAS.get(norm(t), []):
                return t
        return None

    bc = json.loads((RAW / "bcme" / "markets_by_city.json").read_text())
    be = json.loads((RAW / "becm" / "markets.json").read_text())
    html = (RAW / "bcme" / "germany.html").read_text(encoding="utf-8", errors="ignore")
    pts = {p[2]: p for p in json.loads(re.search(r'<script type="application/json" id="pts">(.*?)</script>', html, re.S).group(1))}
    mb = {r["site_name"]: r["matched"] == "True" for r in csv.DictReader((ROOT / "data" / "crosscheck_bcme.csv").open())}
    me = {r["site_name"]: r["matched"] == "True" for r in csv.DictReader((ROOT / "data" / "crosscheck_becm.csv").open())}
    ours = [f for f in json.loads((ROOT / "data" / "markets.geojson").read_text())["features"]]

    cand = []
    for r in bc:
        t = tcity(r["city"])
        if not t or mb.get(r["name"]):
            continue
        dates, s, e = pts[r["name"]][3], None, None
        m = re.match(r"(\d+) (\w{3}) – (\d+) (\w{3}) (2026)", dates)
        if m and "confirmed" in dates:
            s = f"2026-{MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}"
            e = f"2026-{MONTHS[m.group(4)]:02d}-{int(m.group(3)):02d}"
        cand.append({"city": t, "name": clean(r["name"]), "lat": r["lat"], "lon": r["lon"], "start_date": s, "end_date": e,
                     "site": "bcme", "source_url": r["url"] or "https://bestchristmasmarketseurope.com/germany/",
                     "dates_site": dates})
    for r in be:
        t = tcity(r["city"])
        if not t or me.get(r["name"]) or r["lat"] == 0:
            continue
        cand.append({"city": t, "name": clean(r["name"]), "lat": r["lat"], "lon": r["lon"], "start_date": None,
                     "end_date": None, "site": "becm",
                     "source_url": f"https://www.besteuropeanchristmasmarkets.com/germany/{r['city']}/{r['slug']}",
                     "dates_site": ""})
    print("candidates:", len(cand))

    our_bases = [(base(f["properties"]["name"]), f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0]) for f in ours]
    kept, dropped = [], Counter()
    for c in sorted(cand, key=lambda c: (c["site"] != "bcme", bool(re.search(r"\s[-–]\s", c["name"])))):
        b = base(c["name"])
        is_section = bool(re.search(r"\s[-–]\s", c["name"]))
        if is_section and any(dist((c["lat"], c["lon"]), (la, lo)) < 3000 and len(b) > 8 and (ob.startswith(b) or b.startswith(ob))
                              for ob, la, lo in our_bases if ob):
            dropped["section of a market we have"] += 1
            continue
        dup = None
        for k in kept:
            d = dist((c["lat"], c["lon"]), (k["lat"], k["lon"]))
            kb = base(k["name"])
            if d < 300 or (d < 3000 and (b == kb or (len(b) > 8 and (b.startswith(kb) or kb.startswith(b))))):
                dup = k
                break
        if dup:
            dropped["duplicate / section of kept"] += 1
            continue
        kept.append(c)
    print("kept:", len(kept), "dropped:", dict(dropped))
    print(Counter(k["city"] for k in kept).most_common())
    (RAW / "aggregator" / "tier2.json").write_text(json.dumps({
        "_note": "Markets in German cities ranked 11-40 plus Marburg, Cottbus, Stralsund, Bremerhaven, Wismar, Jena "
                 "(user request 2026-12-10) from the two aggregator sites, not already in our list. See scripts/select_tier2.py.",
        "markets": kept}, ensure_ascii=False, indent=1))
    covered = {k["city"] for k in kept}
    print("target cities with nothing new:", [t for t in targets if t not in covered])
    for k in kept:
        print(f"  {k['site']} {k['city']:20s} {k['name'][:70]}")


if __name__ == "__main__":
    main()
