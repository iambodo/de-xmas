#!/usr/bin/env bash
# One-time Open Geo Service setup for de-xmas (after OGS is running with deploy/ogs/* and DHIS2 is populated):
#   1. check the de-xmas plugins are loaded (5 forecast rasters + dhis2_kreise feature collection)
#   2. ingest the 14-day forecast
#   3. fetch the DHIS2 Kreise (level 3) as feature collection `dhis2_kreise`
#   4. create pipeline kreis-snowfall-forecast (deploy/ogs/pipeline-kreis-snowfall-forecast.json), dry-run it,
#      switch it live; from then on it runs by itself after every forecast refresh
# Needs: DHIS2 metadata imported (scripts/dhis2_metadata.py import) so the pipeline's data set / element exist.
# Usage: scripts/setup_ogs.sh
set -euo pipefail
cd "$(dirname "$0")/.."
OGS=${OGS_URL:-http://127.0.0.1:9000}
P=kreis-snowfall-forecast

echo "== 1/4 plugins"
curl -sf "$OGS/data-sources" | python3 -I -c "
import json,sys;d=json.load(sys.stdin);items=d if isinstance(d,list) else d.get('items',[])
om=[x['id'] for x in items if x['id'].startswith('openmeteo_')]
print('forecast data sources:', len(om)); sys.exit(0 if len(om)==5 else 'plugins not loaded — check compose.local.yml / plugins_dir')"

echo "== 2/4 forecast ingest"
scripts/ogs_ingest_forecast.sh

echo "== 3/4 DHIS2 Kreise feature collection"
curl -sf -X POST "$OGS/features/dhis2_kreise/refresh" | python3 -I -c "import json,sys;d=json.load(sys.stdin);print('dhis2_kreise features:', d.get('feature_count'))"

echo "== 4/4 pipeline $P"
if curl -sf -o /dev/null "$OGS/pipelines/$P"; then
  echo "exists — leaving it as is"
else
  curl -sf -X POST "$OGS/pipelines" -H 'Content-Type: application/json' -d @deploy/ogs/pipeline-$P.json \
    | python3 -I -c "import json,sys;v=json.load(sys.stdin)['validation'];print('valid:',v['valid']);[print('  ',c['id'],c['status']) for c in v['checks']]"
  S=$(date +%F); E=$(date -d "+13 days" +%F)
  curl -sf -X POST "$OGS/pipelines/$P/dry-run" -H 'Content-Type: application/json' -d "{\"start\":\"$S\",\"end\":\"$E\"}" \
    | python3 -I -c "import json,sys;d=json.load(sys.stdin);r=d['report'];print('dry run:',d['values'],'values,',r['outcome'],'conflicts',len(r['conflicts']));sys.exit(1 if r['conflicts'] else 0)"
  curl -sf -X POST "$OGS/pipelines/$P/mode/live" -o /dev/null && echo "pipeline live (policy on_update)"
fi
echo "Next: scripts/refresh.sh"
