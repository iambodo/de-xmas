#!/usr/bin/env python3
"""Parse the two aggregator sites downloaded by scripts/fetch_sources.sh into JSON (parsing only, nothing executed).

  bcme  data/raw/bcme/germany.html   → data/raw/bcme/markets_by_city.json
        511 markets: city (from <div class="town">), name, dates, official-website link, lat/lon (from the
        embedded <script id="pts"> map JSON, joined by name)
  becm  data/raw/becm/city/*.html    → data/raw/becm/markets.json
        310 markets: name, slug, location, lat/lon, city slug (from each city page's Next.js payload)

Usage: .venv/bin/python -I scripts/parse_aggregators.py [--dry-run]
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"


def bcme() -> list[dict]:
    t = (RAW / "bcme" / "germany.html").read_text(encoding="utf-8", errors="ignore")
    pts = json.loads(re.search(r'<script type="application/json" id="pts">(.*?)</script>', t, re.S).group(1))
    by_name = defaultdict(list)
    for p in pts:
        by_name[p[2]].append(p)
    rows = []
    for m in re.finditer(r'<div class="town" data-town="([^"]+)"><h3>(.*?)</h3><ul>(.*?)</ul></div>', t, re.S):
        slug, city, body = m.group(1), re.sub(r"<[^>]+>", "", htmllib.unescape(m.group(2))).strip(), m.group(3)
        for li in re.finditer(r'<span class="t-name">(.*?)</span><span class="t-date">(.*?)</span>(?:<a href="([^"]+)")?', body):
            r = {"city": city, "town_slug": slug, "name": htmllib.unescape(li.group(1)),
                 "dates": htmllib.unescape(li.group(2)), "url": li.group(3) or ""}
            hit = by_name.get(r["name"])
            if hit:
                r["lat"], r["lon"] = hit[0][0], hit[0][1]
            rows.append(r)
    print(f"bcme: {len(rows)} list rows, {len(pts)} map points, {sum('lat' not in r for r in rows)} without coordinates")
    return rows


def becm() -> list[dict]:
    out = {}
    for f in sorted((RAW / "becm" / "city").glob("*.html")):
        t = f.read_text(encoding="utf-8", errors="ignore")
        s = "".join(re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', t, re.S)).replace('\\"', '"')
        for seg in s.split('{"id":"')[1:]:
            m = re.match(r'([0-9a-f-]{36})","name":"(.*?)","slug":"(.*?)"', seg)
            if not m:
                continue
            ll = re.search(r'"latitude":(-?[\d.]+),"longitude":(-?[\d.]+),"city_slug":"([^"]*)","country_slug":"germany"', seg)
            if not ll:
                continue
            loc = re.search(r'"location_name":"(.*?)"', seg[:600])
            out[m.group(1)] = {"name": m.group(2), "slug": m.group(3), "location": loc.group(1) if loc else "",
                               "lat": float(ll.group(1)), "lon": float(ll.group(2)), "city": ll.group(3)}
    sitemap = set(re.findall(r"/germany/[^/<]+/([^<]+)</loc>", (RAW / "becm" / "sitemap.xml").read_text()))
    print(f"becm: {len(out)} markets from city pages; sitemap lists {len(sitemap)}; "
          f"{len(sitemap & {v['slug'] for v in out.values()})} in both")
    return list(out.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    a, b = bcme(), becm()
    if args.dry_run:
        return
    (RAW / "bcme" / "markets_by_city.json").write_text(json.dumps(a, ensure_ascii=False, indent=0))
    (RAW / "becm" / "markets.json").write_text(json.dumps(b, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()
