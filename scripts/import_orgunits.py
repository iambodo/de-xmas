#!/usr/bin/env python3
"""Import the de-xmas org unit hierarchy into DHIS2:

    1 Deutschland → 2 Bundesland (16) → 3 Kreis (434, GADM via deutschlandGeoJSON) → 4 Weihnachtsmarkt (points)

Idempotent by code: every org unit gets a deterministic UID derived from its code, and is sent
through /api/metadata with CREATE_AND_UPDATE, so re-running updates in place and never duplicates.

Codes: DE · DE-BY… (Bundesland ISO) · DE-K<GADM ID_3> (Kreis) · XM-<market id> (market, truncated to 50).

Usage (from repo root, credentials from .env):
    .venv/bin/python -I scripts/import_orgunits.py --dry-run
    .venv/bin/python -I scripts/import_orgunits.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

import requests
import urllib3

ROOT = Path(__file__).resolve().parent.parent
BL_FILE = ROOT / "data" / "geojson" / "bundeslaender.geo.json"
KREISE_FILE = ROOT / "data" / "geojson" / "kreise.geo.json"
MARKETS_FILE = ROOT / "data" / "markets.geojson"
OPENING_DATE = "2000-01-01"          # admin units
MARKET_OPENING_DATE = "2026-01-01"   # see NOTES.md: season dates go into the description instead
LEVEL_NAMES = {1: "Land", 2: "Bundesland", 3: "Kreis", 4: "Weihnachtsmarkt"}

# GADM English / odd names → German
NAME_FIX = {"Cologne": "Köln", "Munich": "München", "Nuremberg": "Nürnberg", "Hanover": "Hannover",
            "Heilbronn city": "Heilbronn", "Koblenz Coblenz": "Koblenz", "Frankfurt am Oder": "Frankfurt (Oder)",
            "Brunswick": "Braunschweig"}


def load_env():
    env = ROOT / ".env"
    for line in env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def uid_for(code: str) -> str:
    """Deterministic 11-char DHIS2 UID (letter first, alphanumeric) from a code."""
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    h = int(hashlib.sha256(f"de-xmas:{code}".encode()).hexdigest(), 16)
    chars = [alphabet[h % 52]]
    h //= 52
    for _ in range(10):
        chars.append(alphabet[h % 62])
        h //= 62
    return "".join(chars)


def kreis_name(p: dict) -> str:
    base = re.sub(r"\s+Städte$", "", p["NAME_3"]).strip()
    base = NAME_FIX.get(base, base)
    return f"{base}, Stadt" if p["TYPE_3"] == "Kreisfreie Städte" else f"{base}, Landkreis"


def short(name: str, n: int = 50) -> str:
    return name if len(name) <= n else name[: n - 1] + "…"


def build():
    bl_feats = json.loads(BL_FILE.read_text())["features"]
    k_feats = json.loads(KREISE_FILE.read_text())["features"]
    markets = json.loads(MARKETS_FILE.read_text())["features"]

    root = {"code": "DE", "name": "Deutschland", "shortName": "Deutschland", "openingDate": OPENING_DATE}
    root["id"] = uid_for("DE")
    level1 = [root]

    bl_uid = {}
    level2 = []
    for f in bl_feats:
        p = f["properties"]
        ou = {"id": uid_for(p["id"]), "code": p["id"], "name": p["name"], "shortName": short(p["name"]),
              "openingDate": OPENING_DATE, "parent": {"id": root["id"]}, "geometry": f["geometry"]}
        bl_uid[p["name"]] = ou["id"]
        level2.append(ou)

    level3 = []
    kreis_uid = {}
    for f in k_feats:
        p = f["properties"]
        code = f"DE-K{p['ID_3']}"
        name = kreis_name(p)
        ou = {"id": uid_for(code), "code": code, "name": name, "shortName": short(name),
              "openingDate": OPENING_DATE, "parent": {"id": bl_uid[p["NAME_1"]]},
              "description": f"{p['TYPE_3']} (GADM: {p['NAME_3']})", "geometry": f["geometry"]}
        kreis_uid[code] = ou["id"]
        level3.append(ou)

    # markets: make display names unique by appending the city where a name repeats
    dup = Counter(m["properties"]["name"] for m in markets)
    level4 = []
    for m in markets:
        p = m["properties"]
        code = f"XM-{m['id']}"[:50]
        name = p["name"] if dup[p["name"]] == 1 else f"{p['name']} ({p['city'] or p['kreis']})"
        season = f"{p['start_date'] or '?'} – {p['end_date'] or '?'}" if (p["start_date"] or p["end_date"]) else "unknown"
        desc = (f"Saison: {season} (Quelle {p['source_year'] or 'n/a'}). Adresse: {p['address'] or '–'}, {p['city']}. "
                f"Quelle: {p['source_name']} ({p['source_type']}). Geokodierung: {p['geocode_method']}.")
        ou = {"id": uid_for(code), "code": code, "name": name[:230], "shortName": short(name),
              "openingDate": MARKET_OPENING_DATE, "parent": {"id": kreis_uid[p["kreis_code"]]},
              "description": desc[:2000], "geometry": m["geometry"]}
        if p["source_url"].startswith("http"):
            ou["url"] = p["source_url"][:255]
        level4.append(ou)

    # groups: all markets + one per source type, in a group set
    def group(code, name, members):
        return {"id": uid_for(code), "code": code, "name": name, "shortName": short(name),
                "organisationUnits": [{"id": i} for i in members]}

    by_src: dict[str, list[str]] = {}
    for m, ou in zip(markets, level4):
        by_src.setdefault(m["properties"]["source_type"], []).append(ou["id"])
    g_all = group("XM_ALL", "Weihnachtsmärkte", [ou["id"] for ou in level4])
    g_src = [group(f"XM_SRC_{s.upper()}", f"Weihnachtsmarkt-Quelle: {s}", ids) for s, ids in sorted(by_src.items())]
    gs = {"id": uid_for("XM_SOURCE"), "code": "XM_SOURCE", "name": "Weihnachtsmarkt-Datenquelle",
          "shortName": "Weihnachtsmarkt-Datenquelle", "compulsory": False, "dataDimension": True,
          "includeSubhierarchyInAnalytics": False, "organisationUnitGroups": [{"id": g["id"]} for g in g_src]}
    return level1, level2, level3, level4, [g_all, *g_src], gs


class Dhis2:
    def __init__(self):
        load_env()
        self.base = os.environ["DHIS2_BASE_URL"].rstrip("/") + "/api"
        self.s = requests.Session()
        self.s.auth = (os.environ["DHIS2_USERNAME"], os.environ["DHIS2_PASSWORD"])
        self.s.verify = os.environ.get("DHIS2_VERIFY_SSL", "true").lower() == "true"
        if not self.s.verify:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def get(self, path, **params):
        r = self.s.get(self.base + path, params=params, timeout=120)
        r.raise_for_status()
        return r.json()

    def metadata(self, payload: dict, label: str):
        t = time.time()
        r = self.s.post(self.base + "/metadata", params={"importStrategy": "CREATE_AND_UPDATE", "atomicMode": "ALL"},
                        json=payload, timeout=900)
        try:
            body = r.json()
        except ValueError:
            r.raise_for_status()
            raise
        stats = body.get("response", body).get("stats", {})
        status = body.get("response", body).get("status", body.get("status"))
        print(f"  {label}: HTTP {r.status_code} {status} {stats} ({time.time() - t:.1f}s)")
        if status not in ("OK", "WARNING"):
            reports = body.get("response", body).get("typeReports", [])
            for tr in reports:
                for o in tr.get("objectReports", [])[:5]:
                    for e in o.get("errorReports", [])[:3]:
                        print("    ", e.get("message"))
            sys.exit(f"metadata import failed: {label}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    l1, l2, l3, l4, groups, gs = build()
    print(f"built: L1={len(l1)} L2={len(l2)} L3={len(l3)} L4={len(l4)} groups={len(groups)}")
    print("  sample Kreise:", [o["name"] for o in l3 if any(x in o["name"] for x in ("Köln", "München", "Hannover", "Heilbronn"))])
    print("  unique uids:", len({o["id"] for o in l1 + l2 + l3 + l4}) == len(l1 + l2 + l3 + l4),
          "| unique codes:", len({o["code"] for o in l1 + l2 + l3 + l4}) == len(l1 + l2 + l3 + l4))
    if args.dry_run:
        print("dry-run: nothing sent")
        return

    d = Dhis2()
    print("DHIS2", d.get("/system/info")["version"])
    d.metadata({"organisationUnits": l1}, "level 1")
    d.metadata({"organisationUnits": l2}, "level 2")
    for i in range(0, len(l3), 100):
        d.metadata({"organisationUnits": l3[i:i + 100]}, f"level 3 [{i}:{i + 100}]")
    d.metadata({"organisationUnits": l4}, "level 4")
    d.metadata({"organisationUnitLevels": [
        {"id": uid_for(f"LEVEL{lv}"), "level": lv, "name": nm} for lv, nm in LEVEL_NAMES.items()]}, "level names")
    d.metadata({"organisationUnitGroups": groups, "organisationUnitGroupSets": [gs]}, "groups + group set")

    # admin: data capture, analytics (data view) and search roots = Deutschland
    me = d.get("/me", fields="id")
    root = [{"id": l1[0]["id"]}]
    r = d.s.patch(f"{d.base}/users/{me['id']}", json=[
        {"op": "add", "path": "/organisationUnits", "value": root},
        {"op": "add", "path": "/dataViewOrganisationUnits", "value": root},
        {"op": "add", "path": "/teiSearchOrganisationUnits", "value": root}],
        headers={"Content-Type": "application/json-patch+json"}, timeout=60)
    print(f"  admin org unit roots: HTTP {r.status_code}")
    r.raise_for_status()

    print("\nverify (DHIS2 counts per level):")
    for lv, expected in [(1, len(l1)), (2, len(l2)), (3, len(l3)), (4, len(l4))]:
        n = d.get("/organisationUnits", filter=f"level:eq:{lv}", pageSize=1, fields="id")["pager"]["total"]
        geo = d.get("/organisationUnits", filter=[f"level:eq:{lv}", "geometry:!null"], pageSize=1, fields="id")["pager"]["total"]
        print(f"  level {lv} {LEVEL_NAMES[lv]:16s} {n:4d} (expected {expected}, with geometry {geo}) {'OK' if n == expected else 'MISMATCH'}")


if __name__ == "__main__":
    main()
