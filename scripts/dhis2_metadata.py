#!/usr/bin/env python3
"""Export / import the de-xmas DHIS2 analysis metadata (data sets, data elements, indicator, legend set, map).

Org units, org unit levels and groups are NOT in here: scripts/import_orgunits.py creates them with deterministic
UIDs, so the data set assignments and map references in dhis2/metadata.json resolve on a fresh instance as long as
import_orgunits.py runs first. Sharing and user references are stripped on export.

Usage:
    .venv/bin/python -I scripts/dhis2_metadata.py export            # DHIS2 → dhis2/metadata.json
    .venv/bin/python -I scripts/dhis2_metadata.py import [--dry-run]  # dhis2/metadata.json → DHIS2 (CREATE_AND_UPDATE)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_forecast import Dhis2  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dhis2" / "metadata.json"
TYPES = {  # type → filter (export only de-xmas objects)
    "dataElements": "code:$like:XM_",
    "dataSets": "code:$like:XM_",
    "indicators": "name:eq:Snowy walkable market",
    "indicatorTypes": "name:eq:Factor",
    "legendSets": "name:eq:Xmas market",
    "maps": "name:eq:Germany Xmas Markets",
}
DROP = {"createdBy", "lastUpdatedBy", "user", "sharing", "userAccesses", "userGroupAccesses", "publicAccess",
        "favorites", "subscribers", "interpretations", "href", "access", "created", "lastUpdated", "externalAccess"}


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in DROP}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def export(d: Dhis2):
    params = {"skipSharing": "true", "download": "false"}
    for t, flt in TYPES.items():
        params[f"{t}"] = "true"
        params[f"{t}:filter"] = flt
    meta = d.get("/metadata", **params)
    meta = {t: strip(meta.get(t, [])) for t in TYPES}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(meta, ensure_ascii=False, indent=1, sort_keys=True))
    print("exported:", {t: len(v) for t, v in meta.items()}, "→", OUT.relative_to(ROOT))


def do_import(d: Dhis2, dry: bool):
    meta = json.loads(OUT.read_text())
    code, body = d.post("/metadata", meta, importStrategy="CREATE_AND_UPDATE", atomicMode="ALL",
                        importMode="VALIDATE" if dry else "COMMIT")
    resp = body.get("response", body)
    print(f"import{' (validate only)' if dry else ''}: HTTP {code} {resp.get('status')} {resp.get('stats')}")
    for tr in resp.get("typeReports", []):
        for o in tr.get("objectReports", []):
            for e in o.get("errorReports", [])[:3]:
                print("   ", tr.get("klass", "").split(".")[-1], e.get("message"))
    if resp.get("status") not in ("OK", "WARNING"):
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["export", "import"])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    d = Dhis2()
    export(d) if a.action == "export" else do_import(d, a.dry_run)


if __name__ == "__main__":
    main()
