#!/usr/bin/env bash
# (Re)ingest the 14-day Open-Meteo forecast into Open Geo Service via the de-xmas plugin
# (ogs-plugins/rasters/openmeteo_forecast.*). overwrite=true replaces the previous run.
#
# start/end are sent explicitly (today .. today+13): with an omitted start, OGS rematerializes from the
# first day already stored, which the forecast no longer has the next day → HTTP 409 "first available is …".
# Usage: scripts/ogs_ingest_forecast.sh [--dry-run]
set -euo pipefail
OGS=${OGS_URL:-http://127.0.0.1:9000}
START=$(date +%F)
END=$(date -d "+13 days" +%F)
DATASETS="openmeteo_snowfall_forecast_daily openmeteo_snow_depth_forecast_daily openmeteo_tmax_forecast_daily openmeteo_tmin_forecast_daily openmeteo_precipitation_forecast_daily"
for ds in $DATASETS; do
  if [[ "${1:-}" == "--dry-run" ]]; then echo "would ingest $ds $START..$END"; continue; fi
  body=$(curl -s -w '\n%{http_code}' -X POST "$OGS/ingestions" -H 'Content-Type: application/json' \
         -d "{\"dataset_id\":\"$ds\",\"overwrite\":true,\"start\":\"$START\",\"end\":\"$END\"}")
  code=${body##*$'\n'}; json=${body%$'\n'*}
  if [[ "$code" != "200" ]]; then echo "$ds: HTTP $code $json" >&2; exit 1; fi
  echo "$json" | python3 -I -c "import json,sys;d=json.load(sys.stdin);t=d.get('dataset',{}).get('extent',{}).get('temporal',{});print(f\"$ds: {d.get('status')} {t.get('start')}..{t.get('end')}\")"
done
