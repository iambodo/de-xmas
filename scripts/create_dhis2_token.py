#!/usr/bin/env python3
"""Create a DHIS2 personal access token for Open Geo Service's `local-dhis2` connection and store it in .env
(DHIS2_IMPORT_TOKEN). Idempotent: does nothing if .env already holds a working token.
Copy the value into the open-geo-service .env afterwards (deploy/ogs/env.example).
Usage: .venv/bin/python -I scripts/create_dhis2_token.py [--days 180] [--dry-run]
"""
import argparse, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_forecast import Dhis2  # noqa: E402

ENV = Path(__file__).resolve().parent.parent / ".env"
ap = argparse.ArgumentParser(); ap.add_argument("--days", type=int, default=180); ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()
d = Dhis2()
tok = os.environ.get("DHIS2_IMPORT_TOKEN", "").strip()
if tok and d.s.get(d.base + "/me", headers={"Authorization": f"ApiToken {tok}"}, auth=None, timeout=30).status_code == 200:
    print("DHIS2_IMPORT_TOKEN in .env already works — nothing to do"); sys.exit(0)
if a.dry_run:
    print(f"would create a {a.days}-day token and write DHIS2_IMPORT_TOKEN to {ENV}"); sys.exit(0)
code, body = d.post("/apiToken", {"name": "open-geo-service de-xmas", "expire": int((time.time() + a.days * 86400) * 1000), "attributes": []})
key = body["response"]["key"]
lines = [l for l in ENV.read_text().splitlines() if not l.startswith("DHIS2_IMPORT_TOKEN=")] + [f"DHIS2_IMPORT_TOKEN={key}"]
ENV.write_text("\n".join(lines) + "\n"); os.chmod(ENV, 0o600)
print(f"token created (expires in {a.days} days) and written to .env — copy DHIS2_IMPORT_TOKEN into the open-geo-service .env")
