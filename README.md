# de-xmas — German Christmas markets × snow forecast × walkability in DHIS2

A reproducible example of an end-to-end climate-and-place workflow with **DHIS2** and **Open Geo Service**
(formerly Open Climate Service). It answers one question on a DHIS2 map:

> **Which German Christmas markets are highly walkable *and* will get snow in the next 14 days?**

```mermaid
flowchart LR
  subgraph Sources
    M[Municipal open data<br/>city websites<br/>Wikidata · OSM · aggregators]
    OM[Open-Meteo<br/>14-day forecast]
    W[Walkably PMTiles<br/>Zenodo, 16.6 GB]
  end
  subgraph OGS[Open Geo Service]
    P[raster plugin<br/>openmeteo_*_forecast_daily]
    K[feature collection<br/>dhis2_kreise]
    PL[pipeline<br/>kreis-snowfall-forecast]
  end
  subgraph DHIS2
    OU[org units<br/>Land › Bundesland › Kreis › Markt]
    FM[XMAS – Wetterprognose<br/>Markets]
    FK[XMAS – Wetterprognose<br/>Landkreis]
    WA[XMAS – Walkability]
    MAP[Map: Germany Xmas Markets]
  end
  M -->|build_markets.py| OU
  OM --> P
  P -->|import_forecast.py<br/>cell at each market| FM
  OU --> K --> PL
  P --> PL -->|area mean per Kreis| FK
  W -->|walkability_walkably.py<br/>range requests| WA
  FM & FK & WA --> MAP
```

| Layer | What | Where it comes from |
|---|---|---|
| Markets | 391 Christmas markets as level-4 org units (points) under Deutschland → Bundesland → Kreis | municipal open data, official city websites, Wikidata, OSM, two aggregator sites |
| Forecast | daily snowfall, snow depth, Tmax, Tmin, precipitation, snow day (0/1), 14 days | Open-Meteo via an **Open Geo Service raster plugin** (0.25° grid) |
| Kreis forecast | daily snowfall per Kreis (area-weighted mean) | Open Geo Service **pipeline** → DHIS2, runs automatically after each forecast refresh |
| Walkability | 0–100 score of the 55 m street cell at each market | [Walkably](https://doi.org/10.5281/zenodo.24889047) (ODbL), read from a 16.6 GB PMTiles file by HTTP range requests |
| Map | "Germany Xmas Markets": Kreis snowfall + "Snowy walkable market" indicator per market, daily timeline | `dhis2/metadata.json` |

**Live map (no login):** https://iambodo.github.io/de-xmas/ — a static rendering of the DHIS2 Maps view
(layer cards, legends, daily timeline, popups, data table), rebuilt every morning by GitHub Actions
(`.github/workflows/pages.yml` → `scripts/build_site.py`). It recomputes the forecast with the same method as the
DHIS2 / Open Geo Service setup (Open-Meteo 0.25° grid, market = its grid cell, Kreis = area-weighted mean), so it
needs no server. Preview locally: `.venv/bin/python -I scripts/build_site.py && python3 -m http.server -d site`.

`NOTES.md` is the full run log (every decision, count, gap and bug found along the way). `CLAUDE.md` holds the
original step-by-step instructions as they evolved.

---

## Tested versions

| Component | Version |
|---|---|
| DHIS2 | 2.43.3 (`dhis2/core:43.3.0`) via [dhis2/docker-deployment](https://github.com/dhis2/docker-deployment) @ `639cbd5` |
| Open Geo Service | [dhis2/open-climate-service](https://github.com/dhis2/open-climate-service) @ `6c32a07` (image `ghcr.io/dhis2/open-geo-service:main`, 2026-12-09) |
| Python | 3.10+ with the packages in `requirements.txt` (uv recommended) |
| Run date of the committed outputs | markets/walkability 2026-12-10; forecast window 2026-12-10 … 2026-12-23 |

Linux/WSL2 with Docker, `git`, `curl`, `uv` (or `python3 -m venv`).

---

## Reproduce it

Run everything from the repository root unless noted. Every Python script is idempotent and has `--dry-run`.

### 0. Python environment and secrets

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env   # fill in DHIS2_PASSWORD after step 1
```

### 1. DHIS2 in Docker (empty database)

```bash
git clone https://github.com/dhis2/docker-deployment.git ../docker-deployment
cd ../docker-deployment && git checkout 639cbd5
# follow its README to create .env, then set:
#   DHIS2_VERSION=43.3.0
#   POSTGRES_DB=dhis_xmas
#   APP_HOSTNAME=dhis2-127-0-0-1.nip.io
docker compose up -d database
docker exec -e U=dhis docker-deployment-database-1 sh -c 'export PGPASSWORD="$POSTGRES_PASSWORD";
  psql -h 127.0.0.1 -U postgres -d postgres -c "CREATE DATABASE dhis_xmas OWNER $U TEMPLATE template0 ENCODING UTF8;"
  psql -h 127.0.0.1 -U postgres -d dhis_xmas -c "CREATE EXTENSION postgis; CREATE EXTENSION pg_trgm; CREATE EXTENSION btree_gin;
     GRANT ALL PRIVILEGES ON DATABASE dhis_xmas TO $U; GRANT USAGE, CREATE ON SCHEMA public TO $U;"'
docker compose up -d
cd -
```

Put the admin password from docker-deployment's `.env` into this repo's `.env` and check
`https://dhis2-127-0-0-1.nip.io/api/system/info`. (`template0` avoids a collation-version mismatch on
`template1` seen with the `postgis:16-master` image.)

### 2. Market dataset

```bash
scripts/fetch_sources.sh                          # boundaries, municipal data, OSM, Wikidata, aggregator pages, Walkably docs
.venv/bin/python -I scripts/parse_aggregators.py  # aggregator HTML → JSON
.venv/bin/python -I scripts/crosscheck_sites.py bcme
.venv/bin/python -I scripts/crosscheck_sites.py becm
.venv/bin/python -I scripts/select_tier2.py       # optional: re-derives the committed data/raw/aggregator/tier2.json
.venv/bin/python -I scripts/build_markets.py      # → data/markets.geojson / .csv (geocodes with Nominatim, ≤1 req/s, cached)
```

`data/raw/cityweb/cityweb.json` and `data/raw/aggregator/*.json` are hand-curated inputs and are committed.
Sources change (dates, new seasons), so a fresh run will not match the committed `data/markets.csv` exactly.

### 3. Org units and analysis metadata in DHIS2

```bash
.venv/bin/python -I scripts/import_orgunits.py           # 1 + 16 + 434 + 391 org units, levels, groups, admin roots
.venv/bin/python -I scripts/dhis2_metadata.py import     # data sets, data elements, indicator, legend set, map
.venv/bin/python -I scripts/create_dhis2_token.py        # API token for Open Geo Service → .env
```

Org units get deterministic UIDs derived from their codes, so the committed metadata (data set assignments, map)
resolves on a fresh instance.

### 4. Open Geo Service with the de-xmas plugins

```bash
git clone https://github.com/dhis2/open-climate-service.git ../open-climate-service
cd ../open-climate-service && git checkout 6c32a07
cp ../de-xmas/deploy/ogs/geoservice.yaml ../de-xmas/deploy/ogs/compose.local.yml .
cp ../de-xmas/deploy/ogs/env.example .env    # paste DHIS2_IMPORT_TOKEN from de-xmas/.env
DEXMAS_DIR=$(realpath ../de-xmas) docker compose -f compose.ghcr.yml -f compose.local.yml up -d
cd -
scripts/setup_ogs.sh     # forecast ingest, dhis2_kreise feature collection, pipeline dry-run → live
```

### 5. Walkability

```bash
.venv/bin/python -I scripts/walkability_walkably.py   # one zoom-14 tile per market via HTTP range requests (~1 req/s)
.venv/bin/python -I scripts/import_walkability.py
```

### 6. Forecast refresh (repeat whenever you want a new forecast)

```bash
scripts/refresh.sh   # OGS ingest → market values → wait for Kreis pipeline → DHIS2 analytics
```

Always refresh through this script: running the steps separately once left the Kreis and market layers on two
different Open-Meteo runs.

### 7. Look at the map

Open `https://dhis2-127-0-0-1.nip.io/apps/maps#/JftkXGCbxd8` ("Germany Xmas Markets") and step through the days.
Green = walkability ≥ 85 and ≥ 1 cm snowfall that day; blue = walkable, less snow; red = walkability < 85.

---

## Repository layout

```
scripts/            all steps (see above); queries/ holds the Overpass and Wikidata queries
ogs-plugins/        Open Geo Service plugins: rasters/openmeteo_forecast.* (forecast), vectors/dhis2_kreise.yaml
site/               static map for GitHub Pages (index.html; data/ is built, not committed)
.github/workflows/  pages.yml: daily forecast rebuild + Pages deploy
deploy/ogs/         geoservice.yaml, compose.local.yml, env.example, pipeline spec
dhis2/metadata.json data sets, data elements, indicator, legend set, map (exported with scripts/dhis2_metadata.py)
data/               outputs: markets, sources, walkability, cross-checks; raw/ = downloads (git-ignored) + curated JSON
docs/walkability.md how the walkability score is obtained
NOTES.md            run log: counts, decisions, gaps, bugs and fixes
CLAUDE.md           the working instructions the project was built from
```

## Data sources and licences

Code: MIT (see `LICENSE`). Data keeps the licence of its source — see `data/sources.csv` for every source with
URL, licence and record count.

- **Walkability** (`data/walkability.csv`, DHIS2 values): derived from Walkably 2026.12-m10, **ODbL**
  (© Walkably, © OpenStreetMap contributors). Derived databases must stay ODbL.
- **OpenStreetMap** rows: ODbL. **Wikidata**: CC0. **Open-Meteo** forecast: CC BY 4.0 (free API, non-commercial).
- **Municipal open data**: Berlin (CC BY), München, Münster, Potsdam, Leipzig, Essen (dl-de/by-2.0 / CC BY 4.0),
  Düsseldorf (CC BY-SA). **Kreis Wesel** is listed on GovData as `other-closed`.
- **City websites** (Hamburg, Köln, Frankfurt, Stuttgart, Dortmund, Düsseldorf, Leipzig, Stralsund, Marburg, Jena):
  facts (name, place, dates) transcribed into `data/raw/cityweb/cityweb.json`.
- **Aggregator sites** (bestchristmasmarketseurope.com, besteuropeanchristmasmarkets.com): used to cross-check and to
  add 41 markets (names, coordinates); see `data/raw/aggregator/`.
- **Boundaries**: [deutschlandGeoJSON](https://github.com/isellsoap/deutschlandGeoJSON) (data from DIVA-GIS/GADM) —
  downloaded by `fetch_sources.sh`, not redistributed here.

## Known limitations

- 391 markets is a fraction of Germany's ~2,500–3,000; coverage is best where cities publish open data. Wuppertal,
  Mönchengladbach and Krefeld have none. Stale sources: Leipzig 2022, Düsseldorf 2021, Kreis Wesel 2019.
- Kreis boundaries are pre-2008 GADM (old Kreise in Sachsen/Sachsen-Anhalt); 434 instead of ~400.
- A market takes the value of the 0.25° (~25 km) forecast cell it sits in; the Kreis layer is an area mean, so rural
  Kreise can show snow on higher ground while a town market shows none.
- Markets known only by their town are placed on its Marktplatz/Rathaus (`geocode_method`).
- `XM_SNOWFALL` and `XM_PRECIP` use aggregation type NONE (one-day timeline only); `XM_SNOW_DAY` uses SUM.
