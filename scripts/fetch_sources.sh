#!/usr/bin/env bash
# Download every raw source used by scripts/build_markets.py and the cross-checks into data/raw/<source>/.
# Downloaded files are data: they are parsed by the Python scripts, never executed.
# Hand-curated inputs are committed and NOT fetched here:
#   data/raw/cityweb/cityweb.json          (markets transcribed from official city websites)
#   data/raw/aggregator/berlin_big.json    (Berlin's major markets missing from the Senate list)
#   data/raw/aggregator/tier2_cities.json  (cities ranked 11–40 + named cities)
#   data/raw/aggregator/tier2.json         (output of scripts/select_tier2.py; re-create with it)
# Usage: scripts/fetch_sources.sh [--dry-run]
set -euo pipefail
cd "$(dirname "$0")/.."
UA="de-xmas-research/0.1"
DRY=${1:-}

get() {  # get <target> <url> [extra curl args]
  local out=$1 url=$2; shift 2
  if [[ "$DRY" == "--dry-run" ]]; then echo "would fetch $out <- $url"; return; fi
  mkdir -p "$(dirname "$out")"
  curl -sSL -A "$UA" --max-time 120 --retry 3 -o "$out" "$@" "$url"
  echo "$out  $(stat -c%s "$out") bytes"
}

# --- boundaries (deutschlandGeoJSON, data from DIVA-GIS/GADM; not redistributed here) ---------------------------
GJ=https://raw.githubusercontent.com/isellsoap/deutschlandGeoJSON/main
get data/geojson/kreise.geo.json        "$GJ/4_kreise/2_hoch.geo.json"
get data/geojson/bundeslaender.geo.json "$GJ/2_bundeslaender/2_hoch.geo.json"

# --- GovData CKAN search (discovery; the URLs below came from it on 2026-12-09) -----------------------------------
for q in weihnachtsmarkt weihnachtsm%C3%A4rkte adventsmarkt christkindlmarkt; do
  get "data/raw/govdata/search_${q//%/_}.json" "https://www.govdata.de/ckan/api/3/action/package_search?q=$q&rows=100"
done

# --- municipal open data -------------------------------------------------------------------------------------------
M=data/raw/municipal
get $M/berlin.geojson "https://www.berlin.de/sen/web/service/maerkte-feste/weihnachtsmaerkte/index.php/index/all.geojson?q="
get $M/berlin.json    "https://www.berlin.de/sen/web/service/maerkte-feste/weihnachtsmaerkte/index.php/index/all.json?q="
get $M/muenchen.csv   "https://opendata.muenchen.de/dataset/92515550-b236-4a08-9259-260513889548/resource/312260ca-7346-4b85-a357-3764bcadc6dd/download/weihnachtsmaerkte-muenchen-2025-241125.csv"
get $M/muenster.csv   "https://www.stadt-muenster.de/ows/mapserv706/poiserv?REQUEST=GetFeature&SERVICE=WFS&VERSION=1.0.0&TYPENAME=ms:weihnachtsmaerkte&OUTPUTFORMAT=CSV&EXCEPTIONS=XML&MAXFEATURES=1000"
get $M/potsdam.geojson "https://opendata.potsdam.de/api/explore/v2.1/catalog/datasets/weihnachtsmarkte-potsdam/exports/geojson"
get $M/duesseldorf2021.geojson "https://opendata.duesseldorf.de/sites/default/files/Weihnachtsm%C3%A4rkte%20in%20D%C3%BCsseldorf%202021.geojson"
get $M/leipzig.geojson "https://opendata.leipzig.de/dataset/1a595f9b-23e5-4afe-90fd-1543045cd8b0/resource/e3c4f820-beb8-4239-a952-8fe6bf15a6fe/download/markets.geojson"
get $M/essen2026.geojson "https://opendata.essen.de/sites/default/files/Weihnachtsmaerkte_2026_opendata.geojson"
get $M/wesel2019.csv  "https://www.offenesdatenportal.de/dataset/f3d21de3-d78f-496d-81ed-b0046a383e10/resource/b838faae-5f80-4467-af6c-b8ecf8b83227/download/advents-_u._weihnachtsmaerkte_im_kreis_wesel_2019.csv"

# --- OpenStreetMap (Overpass; public endpoints are often at capacity, so try mirrors) ------------------------------
if [[ "$DRY" != "--dry-run" ]]; then
  mkdir -p data/raw/osm
  for url in https://overpass-api.de/api/interpreter https://maps.mail.ru/osm/tools/overpass/api/interpreter https://overpass.private.coffee/api/interpreter; do
    for wait in 0 30 60; do
      sleep $wait
      curl -sS -A "$UA" --max-time 400 --data-urlencode "data@scripts/queries/christmas_markets.overpassql" "$url" -o data/raw/osm/overpass.json || true
      if head -c 20 data/raw/osm/overpass.json | grep -q '{'; then echo "data/raw/osm/overpass.json <- $url"; break 2; fi
    done
  done
else echo "would query Overpass with scripts/queries/christmas_markets.overpassql"; fi

# --- Wikidata (instances of Q57607 "Christmas market" in Germany) -------------------------------------------------
if [[ "$DRY" != "--dry-run" ]]; then
  mkdir -p data/raw/wikidata
  curl -sS -A "$UA" -H "Accept: application/sparql-results+json" --data-urlencode "query@scripts/queries/christmas_markets_wikidata.rq" \
       https://query.wikidata.org/sparql -o data/raw/wikidata/wd.json && echo "data/raw/wikidata/wd.json"
else echo "would query Wikidata with scripts/queries/christmas_markets_wikidata.rq"; fi

# --- aggregator sites (cross-check + Berlin / tier-2 gap fill; facts only: names, coordinates) --------------------
get data/raw/bcme/germany.html "https://bestchristmasmarketseurope.com/germany/" -A "Mozilla/5.0 (X11; Linux x86_64) $UA"
get data/raw/becm/sitemap.xml  "https://www.besteuropeanchristmasmarkets.com/sitemap.xml" -A "Mozilla/5.0 (X11; Linux x86_64) $UA"
if [[ "$DRY" != "--dry-run" ]]; then
  for c in $(grep -o '<loc>[^<]*/germany/[^/<]*</loc>' data/raw/becm/sitemap.xml | sed 's|.*/germany/||;s|</loc>||' | sort -u); do
    [ -s "data/raw/becm/city/$c.html" ] || { get "data/raw/becm/city/$c.html" "https://www.besteuropeanchristmasmarkets.com/germany/$c" -A "Mozilla/5.0 (X11; Linux x86_64) $UA" >/dev/null; sleep 1; }
  done
  echo "data/raw/becm/city/: $(ls data/raw/becm/city | wc -l) city pages"
fi

# --- Walkably documentation (the 16.6 GB map file is read by range requests, not downloaded) ----------------------
for f in README.md DICTIONARY.csv LICENSE CREDITS.md CITATION.cff cities.csv; do
  get "data/raw/walkably/$f" "https://zenodo.org/api/records/24889047/files/$f/content"
done

echo
echo "Next: .venv/bin/python -I scripts/parse_aggregators.py  (bcme/becm → JSON), then scripts/build_markets.py"
