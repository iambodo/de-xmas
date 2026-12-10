#!/usr/bin/env python3
"""Step 5 — 14-day forecast per Christmas market: Open Geo Service → DHIS2.

1. DHIS2 metadata (idempotent, deterministic UIDs from codes): data elements XM_SNOWFALL, XM_SNOW_DEPTH,
   XM_TMAX, XM_TMIN, XM_PRECIP, XM_SNOW_DAY and the daily data set "XMAS – Wetterprognose" (code XM_FORECAST)
   assigned to every level-4 market, with openFuturePeriods so forecast days are accepted.
2. For each OGS forecast dataset (ogs-plugins/rasters/openmeteo_forecast.yaml) run an ad-hoc process graph
   (load_collection → aggregate_spatial_weighted → save_result DHIS2JSON) over the markets. OGS's zonal statistics
   are area-weighted, so each market point is sent as a ~10 m square: the result is the value of the 0.25° cell
   the market sits in.
3. XM_SNOW_DAY = 1 when that day's snowfall ≥ 0.1 cm, else 0 (computed here from the snowfall values).
4. POST everything to /api/dataValueSets (CREATE_AND_UPDATE).

Usage:  .venv/bin/python -I scripts/import_forecast.py [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
import urllib3

sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_orgunits import load_env, short, uid_for  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OGS = os.environ.get("OGS_URL", "http://127.0.0.1:9000")
HALF = 0.00005  # half side of the square sent for each market point (~5.5 m in lat)
SNOW_DAY_CM = 0.1

# code → (name, OGS dataset, aggregationType, valueType, unit)
ELEMENTS = {
    "XM_SNOWFALL":   ("XM Schneefall (cm)", "openmeteo_snowfall_forecast_daily", "SUM", "NUMBER", "cm"),
    "XM_SNOW_DEPTH": ("XM Schneehöhe max (cm)", "openmeteo_snow_depth_forecast_daily", "AVERAGE", "NUMBER", "cm"),
    "XM_TMAX":       ("XM Temperatur max (°C)", "openmeteo_tmax_forecast_daily", "AVERAGE", "NUMBER", "°C"),
    "XM_TMIN":       ("XM Temperatur min (°C)", "openmeteo_tmin_forecast_daily", "AVERAGE", "NUMBER", "°C"),
    "XM_PRECIP":     ("XM Niederschlag (mm)", "openmeteo_precipitation_forecast_daily", "SUM", "NUMBER", "mm"),
    "XM_SNOW_DAY":   ("XM Schneetag (0/1)", None, "SUM", "INTEGER_ZERO_OR_POSITIVE", "Tag"),
}
DATASET_CODE = "XM_FORECAST"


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

    def post(self, path, payload, **params):
        r = self.s.post(self.base + path, params=params, json=payload, timeout=900)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {"text": r.text[:500]}


def metadata(d: Dhis2, markets: list[dict]) -> dict:
    default_cc = d.get("/categoryCombos", filter="name:eq:default", fields="id")["categoryCombos"][0]["id"]
    des = []
    for code, (name, ogs_id, agg, vt, unit) in ELEMENTS.items():
        des.append({"id": uid_for(code), "code": code, "name": name, "shortName": short(name), "formName": name,
                    "domainType": "AGGREGATE", "valueType": vt, "aggregationType": agg, "zeroIsSignificant": True,
                    "categoryCombo": {"id": default_cc},
                    "description": (f"Open-Meteo 14-Tage-Prognose via Open Geo Service ({ogs_id}), Wert der 0,25°-Zelle "
                                    f"am Marktstandort. Einheit: {unit}." if ogs_id else
                                    f"1 wenn Schneefall am Tag ≥ {SNOW_DAY_CM} cm (aus XM_SNOWFALL), sonst 0.")})
    ds_uid = uid_for(DATASET_CODE)
    ds = {"id": ds_uid, "code": DATASET_CODE, "name": "XMAS – Wetterprognose",
          "shortName": "XMAS – Wetterprognose", "periodType": "Daily", "openFuturePeriods": 20,
          "categoryCombo": {"id": default_cc},
          "dataSetElements": [{"dataElement": {"id": de["id"]}} for de in des],
          "organisationUnits": [{"id": m["uid"]} for m in markets]}

    # Create-only: objects that already exist keep whatever was edited in DHIS2 (2026-12-10 the user renamed the
    # data set to XM_FORECAST_MKT and set some aggregation types to NONE; CREATE_AND_UPDATE would revert that).
    have_de = {x["id"] for x in d.get("/dataElements", filter=f"id:in:[{','.join(x['id'] for x in des)}]",
                                      fields="id", paging="false")["dataElements"]}
    have_ds = d.get("/dataSets", filter=f"id:eq:{ds_uid}", fields="id,organisationUnits[id]", paging="false")["dataSets"]
    new = {"dataElements": [x for x in des if x["id"] not in have_de], "dataSets": [] if have_ds else [ds]}
    if new["dataElements"] or new["dataSets"]:
        code, body = d.post("/metadata", new, importStrategy="CREATE", atomicMode="ALL")
        resp = body.get("response", body)
        print(f"  metadata (create missing): HTTP {code} {resp.get('status')} {resp.get('stats')}")
        if resp.get("status") not in ("OK", "WARNING"):
            print(json.dumps(body)[:1500])
            sys.exit("metadata import failed")
    else:
        print("  metadata: all present, left as edited in DHIS2")
    if have_ds:  # only assign markets added since, nothing else
        assigned = {o["id"] for o in have_ds[0]["organisationUnits"]}
        missing = [m["uid"] for m in markets if m["uid"] not in assigned]
        if missing:
            r = d.s.patch(f"{d.base}/dataSets/{ds_uid}", headers={"Content-Type": "application/json-patch+json"},
                          json=[{"op": "add", "path": "/organisationUnits/-", "value": {"id": u}} for u in missing], timeout=120)
            print(f"  data set: assigned {len(missing)} new markets (HTTP {r.status_code})")
    return {c: uid_for(c) for c in ELEMENTS}


def market_squares(markets: list[dict]) -> dict:
    feats = []
    for m in markets:
        x, y = m["lon"], m["lat"]
        ring = [[x - HALF, y - HALF], [x + HALF, y - HALF], [x + HALF, y + HALF], [x - HALF, y + HALF], [x - HALF, y - HALF]]
        feats.append({"type": "Feature", "id": m["uid"], "properties": {"code": m["code"]},
                      "geometry": {"type": "Polygon", "coordinates": [ring]}})
    return {"type": "FeatureCollection", "features": feats}


def ogs_values(dataset_id: str, de_uid: str, fc: dict, extent: list[str]) -> list[dict]:
    graph = {"process": {"process_graph": {
        "load": {"process_id": "load_collection", "arguments": {"id": dataset_id, "temporal_extent": extent}},
        "zonal": {"process_id": "aggregate_spatial_weighted",
                  "arguments": {"data": {"from_node": "load"}, "geometries": fc, "reducer": "mean"}},
        "save": {"process_id": "save_result", "result": True,
                 "arguments": {"data": {"from_node": "zonal"}, "format": "DHIS2JSON",
                               "options": {"data_element_id": de_uid, "org_unit_field": "feature_id", "period_type": "day"}}},
    }}}
    t = time.time()
    r = requests.post(f"{OGS}/result", json=graph, timeout=900)
    if r.status_code != 200:
        sys.exit(f"OGS {dataset_id}: HTTP {r.status_code} {r.text[:800]}")
    dvs = r.json()
    vals = dvs.get("dataValues", [])
    print(f"  OGS {dataset_id}: {len(vals)} values ({time.time() - t:.1f}s)")
    return vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="compute values, import nothing to DHIS2")
    args = ap.parse_args()

    d = Dhis2()
    ds_lvl4 = d.get("/organisationUnits", filter="level:eq:4", fields="id,code,geometry", paging="false")["organisationUnits"]
    markets = [{"uid": o["id"], "code": o["code"], "lon": o["geometry"]["coordinates"][0], "lat": o["geometry"]["coordinates"][1]}
               for o in ds_lvl4 if o.get("geometry", {}).get("type") == "Point"]
    print(f"markets (level 4 with point): {len(markets)}")

    # forecast window from OGS
    meta = requests.get(f"{OGS}/datasets/openmeteo_snowfall_forecast_daily", timeout=60).json()
    temporal = (meta.get("extent") or {}).get("temporal") or {}
    start, end = temporal.get("start"), temporal.get("end")
    if not start:  # fall back to today..+13
        start, end = date.today().isoformat(), (date.today() + timedelta(days=13)).isoformat()
    print(f"forecast window in OGS: {start} .. {end}")

    de = metadata(d, markets) if not args.dry_run else {c: uid_for(c) for c in ELEMENTS}
    fc = market_squares(markets)
    all_vals, snowfall = [], []
    for code, (_, ogs_id, *_rest) in ELEMENTS.items():
        if not ogs_id:
            continue
        vals = ogs_values(ogs_id, de[code], fc, [start, end])
        vals = [v for v in vals if v.get("value") not in (None, "", "NaN", "nan")]
        for v in vals:
            v["value"] = str(round(float(v["value"]), 2))
        all_vals += vals
        if code == "XM_SNOWFALL":
            snowfall = vals
    for v in snowfall:
        all_vals.append({"dataElement": de["XM_SNOW_DAY"], "orgUnit": v["orgUnit"], "period": v["period"],
                         "value": "1" if float(v["value"]) >= SNOW_DAY_CM else "0"})

    periods = sorted({v["period"] for v in all_vals})
    print(f"values: {len(all_vals)}  periods: {periods[0]}..{periods[-1]} ({len(periods)})  "
          f"markets with values: {len({v['orgUnit'] for v in all_vals})}")
    out = ROOT / "data" / "forecast_datavalues.json"
    out.write_text(json.dumps({"run": datetime.now().isoformat(timespec="seconds"), "window": [start, end],
                               "dataValues": all_vals}))
    if args.dry_run:
        print(f"dry-run: wrote {out.name}, nothing imported")
        return
    # dataSet is named explicitly: the XM_ elements are also in the Kreis data set, and without it DHIS2 refuses
    # the import (E8002 "Data set detection failed, found multiple sets").
    code, body = d.post("/dataValueSets", {"dataSet": uid_for(DATASET_CODE), "dataValues": all_vals},
                        importStrategy="CREATE_AND_UPDATE")
    resp = body.get("response", body)
    print(f"  dataValueSets: HTTP {code} {resp.get('status')} {resp.get('importCount')}")
    for c in (resp.get("conflicts") or [])[:10]:
        print("   conflict:", c)


if __name__ == "__main__":
    main()
