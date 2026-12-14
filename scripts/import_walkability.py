#!/usr/bin/env python3
"""Step 6 — import Walkably scores (data/walkability.csv, from walkability_walkably.py) into DHIS2.

Metadata (idempotent by code): data elements XM_WALKABILITY (Walkably score s), XM_WALK_REACH (r),
XM_WALK_QUALITY (q), all AVERAGE / NUMBER, in the yearly data set "XMAS – Walkability" (XM_WALKABILITY_DS)
assigned to every market; values for period 2026.

Usage:  .venv/bin/python -I scripts/import_walkability.py [--dry-run]
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_forecast import Dhis2  # noqa: E402
from import_orgunits import short, uid_for  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PERIOD = "2026"
SRC = "Walkably 2026.12-m10 (OSM 2026-11-24), Zenodo 10.5281/zenodo.24889047, ODbL"
ELEMENTS = {
    "XM_WALKABILITY":  ("s", "XM Walkability (0–100)", f"Walkably-Gesamtwert der 55-m-Straßenzelle am Marktstandort: 60 % Erreichbarkeit, 40 % Straßenqualität. {SRC}."),
    "XM_WALK_REACH":   ("r", "XM Walkability Erreichbarkeit (0–100)", f"Walkably Reach: Fußwege zu 8 Alltagszielen. {SRC}."),
    "XM_WALK_QUALITY": ("q", "XM Walkability Straßenqualität (0–100)", f"Walkably Street quality: Verkehr, Lärm, Schatten, Hauptstraßen, Steigung. {SRC}."),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    rows = list(csv.DictReader((ROOT / "data" / "walkability.csv").open(encoding="utf-8")))
    values = []
    for r in rows:
        ou = uid_for(f"XM-{r['market_id']}"[:50])
        for code, (field, *_rest) in ELEMENTS.items():
            if r.get(field) not in ("", None):
                values.append({"dataElement": uid_for(code), "orgUnit": ou, "period": PERIOD,
                               "value": str(round(float(r[field]), 1))})
    print(f"markets: {len(rows)}  values: {len(values)}")
    if args.dry_run:
        print("dry-run: nothing sent")
        return

    d = Dhis2()
    default_cc = d.get("/categoryCombos", filter="name:eq:default", fields="id")["categoryCombos"][0]["id"]
    markets = d.get("/organisationUnits", filter="level:eq:4", fields="id", paging="false")["organisationUnits"]
    des = [{"id": uid_for(c), "code": c, "name": n, "shortName": short(n), "formName": n, "description": desc,
            "domainType": "AGGREGATE", "valueType": "NUMBER", "aggregationType": "AVERAGE", "zeroIsSignificant": True,
            "categoryCombo": {"id": default_cc}} for c, (_, n, desc) in ELEMENTS.items()]
    ds = {"id": uid_for("XM_WALKABILITY_DS"), "code": "XM_WALKABILITY_DS", "name": "XMAS – Walkability",
          "shortName": "XMAS – Walkability", "periodType": "Yearly", "categoryCombo": {"id": default_cc},
          "openFuturePeriods": 1,  # 2026 has not ended yet: without this DHIS2 rejects it as untimely (E8030)
          "dataSetElements": [{"dataElement": {"id": de["id"]}} for de in des],
          "organisationUnits": [{"id": m["id"]} for m in markets]}
    code, body = d.post("/metadata", {"dataElements": des, "dataSets": [ds]},
                        importStrategy="CREATE_AND_UPDATE", atomicMode="ALL")
    resp = body.get("response", body)
    print(f"  metadata: HTTP {code} {resp.get('status')} {resp.get('stats')}")
    if resp.get("status") not in ("OK", "WARNING"):
        sys.exit(str(body)[:1500])
    code, body = d.post("/dataValueSets", {"dataValues": values}, importStrategy="CREATE_AND_UPDATE")
    resp = body.get("response", body)
    print(f"  dataValueSets: HTTP {code} {resp.get('status')} {resp.get('importCount')}")
    for c in (resp.get("conflicts") or [])[:10]:
        print("   conflict:", c)
    back = d.get("/dataValueSets", dataSet=uid_for("XM_WALKABILITY_DS"), period=PERIOD,
                 orgUnit=uid_for("DE"), children="true")
    print(f"  read back: {len(back.get('dataValues', []))} values")


if __name__ == "__main__":
    main()
