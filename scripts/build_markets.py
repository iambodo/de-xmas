#!/usr/bin/env python3
"""Build data/markets.geojson + data/markets.csv from municipal open data,
gap-filled with Wikidata and OpenStreetMap.

Inputs (downloaded beforehand into data/raw/, see NOTES.md):
  municipal/  berlin.geojson, muenchen.csv, muenster.csv, potsdam.geojson,
              leipzig.geojson, essen2026.geojson, duesseldorf2021.geojson, wesel2019.csv
  wikidata/wd.json   SPARQL result (instances of Q57607 "Christmas market" in Germany)
  osm/overpass.json  Overpass result (name ~ Weihnachtsmarkt|Christkindl|Adventsmarkt...)

Run from repo root:
    python3 -I scripts/build_markets.py            # full run (geocodes, ~1 req/s)
    python3 -I scripts/build_markets.py --dry-run  # no geocoding calls, no output files
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
MUNI = RAW / "municipal"
OUT_GEOJSON = ROOT / "data" / "markets.geojson"
OUT_CSV = ROOT / "data" / "markets.csv"
GEOCODE_CACHE = RAW / "nominatim_cache.json"
KREISE = ROOT / "data" / "geojson" / "kreise.geo.json"
BUNDESLAENDER = ROOT / "data" / "geojson" / "bundeslaender.geo.json"

UA = "de-xmas-research/0.1"
PRIORITY = {"municipal_open_data": 0, "municipal_web": 1, "wikidata": 2, "osm": 3}
FIELDS = [
    "id", "name", "city", "address", "lat", "lon", "start_date", "end_date",
    "source_type", "source_url", "source_name", "source_year", "geocode_method",
    "kreis", "kreis_type", "kreis_code", "bundesland", "bundesland_code",
]

# ── helpers ──────────────────────────────────────────────────────────────────

def de_date(s: str | None, default_year: int | None = None) -> str:
    """'04.12.2026' / '04.12.22' / '04.12.' → ISO date string, else ''."""
    if not s:
        return ""
    s = s.strip()
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})?$", s)
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if y is None:
        if default_year is None:
            return ""
        yr = default_year
    else:
        yr = int(y) + (2000 if len(y) == 2 else 0)
    try:
        return date(yr, mo, d).isoformat()
    except ValueError:
        return ""


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.replace("ß", "ss")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


STOP = {"der", "die", "das", "am", "an", "im", "in", "auf", "dem", "den", "und", "zum", "zur", "von", "the"}


def norm_name(s: str) -> str:
    s = re.sub(r"\b(19|20)\d{2}\b", " ", s.lower())
    s = re.sub(r"\d+\.", " ", s)
    toks = [t for t in re.split(r"[^a-zäöüß]+", s) if t and t not in STOP]
    return " ".join(toks)


def haversine_m(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def rec(**kw) -> dict:
    r = {f: "" for f in FIELDS}
    r.update({k: ("" if v is None else v) for k, v in kw.items()})
    for k in ("name", "city", "address"):
        r[k] = re.sub(r"\s+", " ", str(r[k])).strip()
    return r


# ── geocoding (Nominatim, cached, ≤1 req/s) ─────────────────────────────────

class Geocoder:
    def __init__(self, dry_run: bool):
        self.dry = dry_run
        self.cache = json.loads(GEOCODE_CACHE.read_text()) if GEOCODE_CACHE.exists() else {}
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.calls = 0

    def __call__(self, q: str):
        if q in self.cache:
            return self.cache[q]
        if self.dry:
            return None
        for attempt in range(5):
            time.sleep(1.1 * 2 ** attempt)
            self.calls += 1
            try:
                r = self.s.get("https://nominatim.openstreetmap.org/search",
                               params={"q": q, "format": "jsonv2", "countrycodes": "de", "limit": 1}, timeout=30)
                if r.status_code in (429, 500, 502, 503, 504):
                    continue
                r.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 4:
                    raise
        else:
            print(f"  geocode gave up (server errors): {q}")
            return None
        res = r.json()
        hit = [float(res[0]["lat"]), float(res[0]["lon"])] if res else None
        self.cache[q] = hit
        GEOCODE_CACHE.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0))
        return hit

    def town_centre(self, town: str, hint: str = "Deutschland"):
        """Best guess for a market known only by its town. Nominatim's hit for a town is often the
        municipality's centroid (Rothenburg ob der Tauber: 1.5 km out in the fields), while Christmas
        markets sit on the market square or at the town hall. Try those first, accepting them only
        within 2.5 km of the town's own hit, else fall back to the town itself."""
        base = self(f"{town}, {hint}")
        for place, method in (("Marktplatz", "nominatim_marktplatz"), ("Markt", "nominatim_marktplatz"),
                              ("Rathaus", "nominatim_rathaus")):
            h = self(f"{place}, {town}")
            if h and base and haversine_m(h, base) < 2500:
                return h, method
        return base, "nominatim_city"


# ── source parsers ───────────────────────────────────────────────────────────

def berlin_like(path: Path, source_url: str, source_name: str) -> list[dict]:
    """berlin.de Simple-Search geojson (Berlin + Brandenburg)."""
    out = []
    for f in json.loads(path.read_text())["features"]:
        d = f["properties"]["data"]
        lon, lat = f["geometry"]["coordinates"] if f.get("geometry") else (d.get("lng"), d.get("lat"))
        city = "Berlin" if d.get("bezirk") != "Brandenburg" else re.sub(r"^\d{5}\s*", "", d.get("plz_ort") or "")
        out.append(rec(name=d["name"], city=city or d.get("bezirk"), address=f"{d.get('strasse','')}, {d.get('plz_ort','')}".strip(", "),
                       lat=lat, lon=lon, start_date=de_date(d.get("von")), end_date=de_date(d.get("bis")),
                       source_type="municipal_open_data", source_url=source_url, source_name=source_name,
                       source_year=2026, geocode_method="source"))
    return out


def muenchen() -> list[dict]:
    text = (MUNI / "muenchen.csv").read_bytes().decode("utf-8-sig")
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        row = {k.strip(): (v or "").strip() for k, v in row.items()}
        out.append(rec(name=row["marktname"], city="München", address=f"{row['adresse']}, {row['plz']}",
                       lat=float(row["latitude"]), lon=float(row["longitude"]),
                       start_date=de_date(row["startdatum"]), end_date=de_date(row["enddatum"]),
                       source_type="municipal_open_data", source_name="Open Data München",
                       source_url="https://opendata.muenchen.de/dataset/weihnachtsmaerkte-muenchen",
                       source_year=2026, geocode_method="source"))
    return out


def muenster() -> list[dict]:
    tr = Transformer.from_crs("EPSG:25832", "EPSG:4326", always_xy=True)
    text = (MUNI / "muenster.csv").read_bytes().decode("utf-8-sig")
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        lon, lat = tr.transform(float(row["RECHTSWERT"]), float(row["HOCHWERT"]))
        out.append(rec(name=row["NAME"], city="Münster", lat=lat, lon=lon,
                       source_type="municipal_open_data", source_name="Open Data Münster (WFS)",
                       source_url="https://opendata.stadt-muenster.de/dataset/standorte-der-weihnachtsm%C3%A4rkte",
                       source_year=2026, geocode_method="source"))
    return out


def potsdam() -> list[dict]:
    out = []
    for f in json.loads((MUNI / "potsdam.geojson").read_text())["features"]:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        out.append(rec(name=p["name"], city="Potsdam", lat=lat, lon=lon,
                       start_date=(p.get("start") or "")[:10], end_date=(p.get("ende") or "")[:10],
                       source_type="municipal_open_data", source_name="Open Data Potsdam",
                       source_url="https://opendata.potsdam.de/explore/dataset/weihnachtsmarkte-potsdam/",
                       source_year=2026, geocode_method="source"))
    return out


def leipzig() -> list[dict]:
    out = []
    for f in json.loads((MUNI / "leipzig.geojson").read_text())["features"]:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        sd, ed = de_date(p.get("von")), de_date(p.get("bis"))
        out.append(rec(name=p["name"], city=re.sub(r"^\d{5}\s*", "", p.get("plz_ort") or "Leipzig"),
                       address=f"{p.get('strasse') or ''}, {p.get('plz_ort') or ''}".strip(", "),
                       lat=lat, lon=lon, start_date=sd, end_date=ed,
                       source_type="municipal_open_data", source_name="Open Data Leipzig",
                       source_url="https://opendata.leipzig.de/dataset/weihnachtsmarkte-im-stadtgebiet-leipzig-und-umland",
                       source_year=int(sd[:4]) if sd else "", geocode_method="source"))
    return out


def essen() -> list[dict]:
    out = []
    for f in json.loads((MUNI / "essen2026.geojson").read_text())["features"]:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        ms = lambda v: datetime.fromtimestamp(v / 1000, tz=timezone.utc).date().isoformat() if v else ""
        out.append(rec(name=p["NAME"], city="Essen", address=p.get("STANDORT"), lat=lat, lon=lon,
                       start_date=ms(p.get("ZEITRAUM_S")), end_date=ms(p.get("ZEITRAUM_E")),
                       source_type="municipal_open_data", source_name="Open Data Essen",
                       source_url="https://opendata.essen.de/dataset/winter-und-weihnachtsm%C3%A4rkte-essen-2026",
                       source_year=2026, geocode_method="source"))
    return out


def duesseldorf() -> list[dict]:
    out = []
    for f in json.loads((MUNI / "duesseldorf2021.geojson").read_text())["features"]:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        out.append(rec(name=p["Name"], city="Düsseldorf", address=f"{p.get('Straße','')} {p.get('Hausnummer','')}, {p.get('Postleitzahl','')}",
                       lat=lat, lon=lon, source_type="municipal_open_data", source_name="Open Data Düsseldorf",
                       source_url="https://opendata.duesseldorf.de/dataset/weihnachtsm%C3%A4rkte-d%C3%BCsseldorf-2021",
                       source_year=2021, geocode_method="source"))
    return out


def wesel(geocode: Geocoder) -> list[dict]:
    """Kreis Wesel 2019 list: semicolon CSV, cp850, city carried forward, no coordinates."""
    text = (MUNI / "wesel2019.csv").read_bytes().decode("cp850")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))[2:]
    out, city = [], ""
    for r in rows:
        r += [""] * (12 - len(r))
        if r[0].strip().startswith("Stadt/") or r[4].strip() == "Beschreibung":
            continue  # header repeated on every exported PDF page
        if r[0].strip():
            city = re.sub(r"(\w)-\s+(\w)", r"\1\2", r[0].strip())
            if city in ("Kamp-", "Lintfort"):
                city = "Kamp-Lintfort"
        desc, venue = r[4].strip(), r[6].strip()
        if not desc and not venue:
            continue
        if not re.search(r"markt|märkte|basar|advent|weihnachtsdorf", desc, re.I):
            continue  # parades, balls, exhibitions — not markets
        desc = re.sub(r"(\w)- (\w)", r"\1\2", desc)  # undo hyphenation from PDF export
        venue = re.sub(r"(\w)- (\w)", r"\1\2", venue)
        name = desc if len(desc) <= 80 else desc[:77] + "…"
        dm = re.search(r"(\d{1,2}\.\d{1,2}\.)", r[1])
        hit, method = geocode(f"{venue}, {city}"), "nominatim_address"
        if not hit:
            hit, method = geocode.town_centre(city, "Kreis Wesel")
        out.append(rec(name=name or f"Weihnachtsmarkt {city}", city=city, address=venue,
                       lat=hit[0] if hit else "", lon=hit[1] if hit else "",
                       start_date=de_date(dm.group(1), 2019) if dm else "",
                       source_type="municipal_open_data", source_name="Kreis Wesel (Open.NRW)",
                       source_url="https://www.offenesdatenportal.de/dataset/weihnachts-und-adventsmarkte-im-kreis-wesel-2019",
                       source_year=2019, geocode_method=method if hit else "failed"))
    return out


def cityweb(geocode: Geocoder) -> list[dict]:
    """Markets transcribed from official city / city-tourism websites (data/raw/cityweb/cityweb.json).
    Breadth over precision: address → Nominatim; fall back to the town centre."""
    out = []
    for m in json.loads((RAW / "cityweb" / "cityweb.json").read_text())["markets"]:
        hit, method = (geocode(f"{m['address']}, {m['city']}"), "nominatim_address") if m.get("address") else (None, "")
        if not hit:
            hit, method = geocode.town_centre(m["city"])
        out.append(rec(name=m["name"], city=m["city"], address=m.get("address"),
                       lat=hit[0] if hit else "", lon=hit[1] if hit else "",
                       start_date=m.get("start_date"), end_date=m.get("end_date"),
                       source_type="municipal_web", source_name=f"City website ({m['city']})",
                       source_url=m["source_url"], source_year=2026, geocode_method=method if hit else "failed"))
    return out


AGG_RENAME = {  # English names on the aggregator sites → German
    "Christmas market on the Kapuzinerplanken": "Weihnachtsmarkt auf den Kapuzinerplanken",
    "Castle Courtyard Christmas Market (Schloss Mannheim)": "Weihnachtsmarkt im Schlosshof (Schloss Mannheim)",
    "Harbor Glow at the Swing Bridge Square (Drehbrückenplatz)": "Harbor Glow am Drehbrückenplatz",
    "Krämerbrücke Christmas Market": "Weihnachtsmarkt an der Krämerbrücke",
    "Dresden Winter Lights - The Christmas market on Prager Straße": "Dresdner Winterlichter – Weihnachtsmarkt Prager Straße",
}


def agg_name(name: str) -> str:
    name = AGG_RENAME.get(name, name)
    return re.sub(r"\s*\([^)]*\b(Christmas|Market)\b[^)]*\)", "", name).strip()  # drop "(Bonn Christmas Market …)"


def aggregator() -> list[dict]:
    """Markets taken from aggregator sites on the user's instruction: Berlin's major markets missing from the
    official Senate list (berlin_big.json, 2026-12-09) and markets in cities ranked 11-40 plus named cities
    (tier2.json from scripts/select_tier2.py, 2026-12-10)."""
    names = {"becm": "besteuropeanchristmasmarkets.com", "bcme": "bestchristmasmarketseurope.com"}
    out = []
    recs = (json.loads((RAW / "aggregator" / "berlin_big.json").read_text())["markets"]
            + json.loads((RAW / "aggregator" / "tier2.json").read_text())["markets"])
    for m in recs:
        m = {**m, "name": agg_name(m["name"])}
        out.append(rec(name=m["name"], city=m["city"], address=m.get("address"), lat=m["lat"], lon=m["lon"],
                       start_date=m.get("start_date"), end_date=m.get("end_date"),
                       source_type="aggregator", source_name=f"Aggregator ({names[m['site']]})",
                       source_url=m["source_url"], source_year=2026 if m.get("start_date") else "",
                       geocode_method="source"))
    return out


WD_EXCLUDE = re.compile(r"anschlag|beenden", re.I)


def wikidata(geocode: Geocoder) -> list[dict]:
    out, seen = [], set()
    for b in json.loads((RAW / "wikidata" / "wd.json").read_text())["results"]["bindings"]:
        item = b["item"]["value"]
        label, place = b["itemLabel"]["value"], b.get("placeLabel", {}).get("value", "")
        if item in seen or WD_EXCLUDE.search(label) or re.fullmatch(r"Q\d+", label):
            continue
        seen.add(item)
        if "coord" in b:
            lon, lat = map(float, re.findall(r"-?\d+\.?\d*", b["coord"]["value"]))
            method = "source"
        else:
            hit, method = geocode.town_centre(place) if place else (None, "failed")
            lat, lon = (hit or ["", ""])
            method = method if hit else "failed"
        out.append(rec(name=re.sub(r"\s+(19|20)\d{2}\b", "", label), city=place, lat=lat, lon=lon,
                       source_type="wikidata", source_name="Wikidata", source_url=item,
                       geocode_method=method))
    return out


OSM_KEEP = re.compile(r"markt|märkte|dorf|zauber", re.I)
OSM_DROP_TAGS = {("shop", "gift"), ("tourism", "museum"), ("tourism", "viewpoint"),
                 ("tourism", "information"), ("amenity", "parking"), ("amenity", "fast_food")}


def osm() -> list[dict]:
    out = []
    for e in json.loads((RAW / "osm" / "overpass.json").read_text())["elements"]:
        t = e.get("tags", {})
        name = t.get("name", "")
        if not OSM_KEEP.search(name) or any((k, t.get(k)) in OSM_DROP_TAGS for k, _ in OSM_DROP_TAGS):
            continue
        c = e.get("center") or {"lat": e.get("lat"), "lon": e.get("lon")}
        out.append(rec(name=name, city=t.get("addr:city", ""), lat=c["lat"], lon=c["lon"],
                       address=" ".join(x for x in (t.get("addr:street"), t.get("addr:housenumber")) if x),
                       source_type="osm", source_name="OpenStreetMap (ODbL)",
                       source_url=f"https://www.openstreetmap.org/{e['type']}/{e['id']}", geocode_method="source"))
    return out


# ── spatial join ─────────────────────────────────────────────────────────────

class Admin:
    def __init__(self):
        kf = json.loads(KREISE.read_text())["features"]
        bf = json.loads(BUNDESLAENDER.read_text())["features"]
        self.kgeom = [shape(f["geometry"]) for f in kf]
        self.kprops = [f["properties"] for f in kf]
        self.ktree = STRtree(self.kgeom)
        self.bl_code = {f["properties"]["name"]: f["properties"]["id"] for f in bf}
        self.germany = None

    def locate(self, lat, lon):
        p = Point(lon, lat)
        for i in self.ktree.query(p, predicate="within"):
            return self.kprops[i], "within"
        i = self.ktree.nearest(p)
        # within ~2 km of a Kreis boundary (coastline/generalised polygons) → accept
        if self.kgeom[i].distance(p) < 0.03:
            return self.kprops[i], "nearest"
        return None, "outside"


# ── main ─────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    geocode = Geocoder(args.dry_run)
    admin = Admin()

    muni = (berlin_like(MUNI / "berlin.geojson",
                        "https://www.berlin.de/sen/web/service/maerkte-feste/weihnachtsmaerkte/",
                        "Berlin Open Data (SenWEB)")
            + muenchen() + muenster() + potsdam() + leipzig() + essen() + duesseldorf() + wesel(geocode)
            + cityweb(geocode))
    gap = wikidata(geocode) + osm() + aggregator()
    print(f"parsed: municipal={len(muni)}  wikidata+osm={len(gap)}  (geocoding calls: {geocode.calls})")

    # spatial join
    dropped = []
    for r in muni + gap:
        if r["lat"] == "" or r["lon"] == "":
            dropped.append((r, "no coordinates"))
            continue
        r["lat"], r["lon"] = round(float(r["lat"]), 6), round(float(r["lon"]), 6)
        k, how = admin.locate(r["lat"], r["lon"])
        if not k:
            dropped.append((r, "outside Germany"))
            continue
        r["kreis"], r["kreis_type"], r["kreis_code"] = k["NAME_3"], k["TYPE_3"], f"DE-K{k['ID_3']}"
        r["bundesland"] = k["NAME_1"]
        r["bundesland_code"] = admin.bl_code.get(k["NAME_1"], "")
    ok = [r for r in muni + gap if r["kreis"]]

    # Kreise covered by a municipal source (≥3 municipal markets) → no gap-fill there
    from collections import Counter
    cnt = Counter(r["kreis_code"] for r in ok if r["source_type"].startswith("municipal"))
    covered = {k for k, n in cnt.items() if n >= 3}
    before = len(ok)
    for r in [r for r in ok if r["source_type"] in ("wikidata", "osm") and r["kreis_code"] in covered]:
        dropped.append((r, "gap-fill in municipally covered Kreis"))
    ok = [r for r in ok if r["source_type"] not in ("wikidata", "osm") or r["kreis_code"] not in covered]
    print(f"covered Kreise: {len(covered)}; dropped {before - len(ok)} gap-fill rows there")

    # de-duplicate: same normalised name within 200 m, or near-identical name within 2 km
    # current-season municipal data first, then city websites, then stale municipal data, then gap-fill
    def rank(r):
        if r["source_type"] == "municipal_open_data":
            return 0 if r["source_year"] == 2026 else 2
        return {"municipal_web": 1, "wikidata": 3, "aggregator": 4, "osm": 5}[r["source_type"]]
    ok.sort(key=rank)
    kept: list[dict] = []
    for r in ok:
        nn = norm_name(r["name"])
        dup = None
        for k in kept:
            d = haversine_m((r["lat"], r["lon"]), (k["lat"], k["lon"]))
            same = nn and nn == norm_name(k["name"])
            if (same and (d < 2000 or r["kreis_code"] == k["kreis_code"])) or (d < 200 and (same or nn in norm_name(k["name"]) or norm_name(k["name"]) in nn)):
                dup = k
                break
        if dup:
            dropped.append((r, f"duplicate of '{dup['name']}' ({dup['source_type']})"))
        else:
            kept.append(r)

    # stable ids
    used = set()
    for r in kept:
        base = slug(f"{r['name']} {r['city'] or r['kreis']}") or "markt"
        i, sid = 2, base
        while sid in used:
            sid, i = f"{base}-{i}", i + 1
        used.add(sid)
        r["id"] = sid
    kept.sort(key=lambda r: (r["bundesland"], r["kreis"], r["name"]))

    if args.dry_run:
        print(f"dry-run: would write {len(kept)} markets")
    else:
        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": r["id"], "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
             "properties": {k: r[k] for k in FIELDS if k not in ("lat", "lon")}} for r in kept]}
        OUT_GEOJSON.write_text(json.dumps(fc, ensure_ascii=False, indent=1))
        with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(kept)
        with (ROOT / "data" / "markets_dropped.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["reason", "name", "city", "source_type", "lat", "lon", "source_url"])
            for r, why in dropped:
                w.writerow([why, r["name"], r["city"], r["source_type"], r["lat"], r["lon"], r["source_url"]])

    # report
    print(f"\nmarkets kept: {len(kept)}   dropped: {len(dropped)}")
    print("by source:", dict(Counter(r["source_type"] for r in kept)))
    print("by geocode:", dict(Counter(r["geocode_method"] for r in kept)))
    print("by source_year:", dict(Counter(r["source_year"] for r in kept)))
    print("drop reasons:", dict(Counter(why.split(" of ")[0] for _, why in dropped)))
    print("\nper Bundesland:")
    for bl, n in sorted(Counter(r["bundesland"] for r in kept).items(), key=lambda x: -x[1]):
        print(f"  {bl:28s} {n}")
    print(f"Bundesländer with 0 markets: {sorted(set(admin.bl_code) - {r['bundesland'] for r in kept})}")


if __name__ == "__main__":
    main()
