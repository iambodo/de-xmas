#!/usr/bin/env bash
# Refresh the whole forecast chain from ONE Open-Meteo run, in order:
#   1. OGS: re-ingest the 5 forecast datasets (today .. today+13)
#   2. DHIS2 markets: import_forecast.py reads that same OGS store
#   3. DHIS2 Kreise: the OGS pipeline kreis-snowfall-forecast runs by itself on step 1's update — wait for it
#   4. DHIS2 analytics tables
# Why: on 2026-12-10 the market layer came from an older run than the Kreis layer (markets were not re-imported
# after a later ingest), so Leipzig showed 2.11 cm in the Kreis and 0 cm at its markets.
# Usage: scripts/refresh.sh [--dry-run]
set -euo pipefail
cd "$(dirname "$0")/.."
OGS=${OGS_URL:-http://127.0.0.1:9000}
PIPELINE=kreis-snowfall-forecast
PY=.venv/bin/python

if [[ "${1:-}" == "--dry-run" ]]; then
  scripts/ogs_ingest_forecast.sh --dry-run
  $PY -I scripts/import_forecast.py --dry-run
  echo "would wait for pipeline $PIPELINE and rebuild DHIS2 analytics"
  exit 0
fi

before=$(curl -sf "$OGS/pipelines/$PIPELINE/runs" | python3 -I -c "import json,sys;d=json.load(sys.stdin);print(len(d.get('items',[])))")
echo "== 1/4 OGS forecast ingest"
scripts/ogs_ingest_forecast.sh
echo "== 2/4 DHIS2 market forecast"
$PY -I scripts/import_forecast.py | tail -3
echo "== 3/4 waiting for pipeline $PIPELINE (Kreis snowfall)"
for i in $(seq 1 120); do
  state=$(curl -sf "$OGS/pipelines/$PIPELINE/runs" | python3 -I -c "
import json,sys
items=json.load(sys.stdin).get('items',[])
new=items[:max(0,len(items)-$before)]
print('none' if not new else ' '.join(r.get('status','?') for r in new))")
  case "$state" in
    none|*queued*|*running*|*created*|*submitted*) sleep 5 ;;
    *failed*|*cancelled*) echo "pipeline run: $state" >&2; exit 1 ;;
    *) echo "pipeline run: $state"; break ;;
  esac
done
echo "== 4/4 DHIS2 analytics"
$PY -I - <<'EOF'
import sys, time
sys.path.insert(0, "scripts")
from import_forecast import Dhis2
d = Dhis2()
r = d.s.post(d.base + "/resourceTables/analytics", params={"skipResourceTables": "false", "lastYears": 1}, timeout=120)
job = r.json().get("response", {}).get("id")
for _ in range(240):
    t = d.get(f"/system/tasks/ANALYTICS_TABLE/{job}")
    if t and t[0].get("completed"):
        print(t[0].get("message")); break
    time.sleep(5)
EOF
echo "refreshed: $(date -Iseconds) — record the run date in NOTES.md"
