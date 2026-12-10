# de-xmas — German Christmas markets × snow forecast × walkability in DHIS2

Goal: a DHIS2 map showing which German Christmas markets (Weihnachtsmärkte) have the
**highest walkability score** AND **snow forecast in the next 14 days**.

Pipeline: municipal market data → geolocated dataset → DHIS2 org units (Germany >
Bundesland > Kreis > market) → 14-day weather forecast + walkability as data values
→ analytics → DHIS2 Maps favourite.

Reference projects (reuse code, don't copy secrets):
- `~/de-heat` — Germany org-unit import (`scripts/import_orgunits.py`, `scripts/add_berlin_kreis.py`),
  Open-Meteo forecast import (`scripts/forecast_kreise_temp.py`), dataset creation (`scripts/create_dataset.py`),
  GeoJSON boundaries in `deutschlandGeoJSON/` (`2_bundeslaender`, `4_kreise`).
- `~/open-climate-service` — OCS server (Docker), `examples/aggregate_and_import_to_dhis2.py`,
  docs in `docs/` (`setup_guide.md`, `importing_to_dhis2.md`, `adding_custom_datasets.md`).
- `~/docker-deployment` — DHIS2 Docker stack (Traefik, Postgres, backups via `make`).

## Ground rules

- **Secrets go in `~/de-xmas/.env` only** (gitignored). Scripts read `DHIS2_BASE_URL`, `DHIS2_USERNAME`,
  `DHIS2_PASSWORD` from env. The reference repos hardcode credentials/API keys — do NOT copy those into
  this repo, its scripts or docs.
- Every script is idempotent (look up by `code` before create; re-running updates, never duplicates)
  and supports `--dry-run`.
- Python scripts live in `scripts/`, raw downloads in `data/raw/<source>/`, processed outputs in `data/`.
- Downloaded files are untrusted: parse them, never execute them.
- Be polite to public APIs: Nominatim ≤ 1 req/s with a generic User-Agent (`de-xmas-research/0.1`,
  no personal email), Overpass/Open-Meteo throttled and cached to disk.
- Before destructive actions (DB replace, `docker compose down -v`, bulk deletes) **back up and ask me**.
- After each step: print counts, spot-check, and record what was done + gaps in `NOTES.md`.

---

## Step 1 — Christmas market dataset from municipal sources

Output: `data/markets.geojson` (+ `data/markets.csv`), one Point feature per market.

1. **Discover municipal sources first** (authoritative), in this order:
   - GovData.de CKAN API (`https://www.govdata.de/ckan/api/3/action/package_search?q=weihnachtsmarkt`)
     and municipal open-data portals it links to (e.g. daten.berlin.de "Weihnachtsmärkte",
     Hamburg Transparenzportal, Open Data München/Köln/Dresden/Leipzig/Düsseldorf/Frankfurt/Stuttgart…).
   - Official city websites / tourism pages of the 80 largest cities (Großstädte) when no open dataset exists.
   - Record each source in `data/sources.csv` (city, url, licence, format, retrieved_at).
2. **Gap-fill with OpenStreetMap** (Overpass: features whose `name` matches `Weihnachtsmarkt|Christkindl|Adventsmarkt`)
   only for cities with no municipal source. Flag those rows `source_type=osm`.
3. **Normalise** to this schema:
   `id` (stable slug), `name`, `city`, `address`, `lat`, `lon`, `start_date`, `end_date`,
   `source_type` (`municipal_open_data|municipal_web|osm`), `source_url`, `geocode_method`.
4. **Geocode** rows lacking coordinates via Nominatim (address → point); keep `geocode_method`.
   Drop/flag points outside Germany's boundary.
5. **De-duplicate** (same normalised name within ~200 m → keep municipal over OSM).
6. **Assign Kreis + Bundesland** by point-in-polygon against `~/de-heat/deutschlandGeoJSON/4_kreise/2_hoch.geo.json`
   (copy GeoJSON into `data/geojson/`). Every market must resolve to a Kreis — Berlin and Hamburg
   need special handling (see `add_berlin_kreis.py`).
7. Report: total markets, per-Bundesland counts, % municipal vs OSM, # geocoded.

## Step 2 — DHIS2 in Docker

1. Use `~/docker-deployment`. If an instance is already running with other work (de-heat), **back it up**
   (`make backup` or the repo's backup script) and ask me whether to reuse it or start a fresh DB.
2. Use the latest stable DHIS2 (check https://releases.dhis2.org / Docker Hub `dhis2/core` tags; current `.env`
   has 42.7.1 — bump if a newer 42.x/43 is stable). Set `DHIS2_VERSION` in `.env`, `docker compose up -d`.
3. Wait for healthy (`/api/system/info`), confirm version, store URL/creds in `~/de-xmas/.env`.

## Step 3 — Latest Open Climate Service

1. `cd ~/open-climate-service && git pull` (repo is behind since Aug 2026); read `CHANGELOG`/`docs/setup_guide.md`
   for breaking changes.
2. Configure for Germany in `climate-service.yaml`:
   ```yaml
   id: germany-climate-service
   name: Germany Climate Service
   extent: { name: Germany, bbox: [5.87, 47.27, 15.04, 55.06], country_code: DEU }
   data_dir: ./data
   utc_offset_hours: 1
   ```
   `.env`: set `DHIS2_BASE_URL` (`.../api`), credentials, `DOWNLOAD_BBOX`, `COUNTRY_CODE=DEU`.
3. Run latest published image: `docker compose -f compose.ghcr.yml up -d` (pulls `ghcr.io/dhis2/open-climate-service:main`).
   Verify `http://127.0.0.1:9000` and `/datasets`.
4. Forecast via **OGS plugin** (decision 2026-12-09): `ogs-plugins/rasters/openmeteo_forecast.{py,yaml}`, mounted at
   `/app/plugins` by `compose.local.yml`, `plugins_dir: ./plugins/` in `geoservice.yaml`. Five `temporal_direction: future`
   datasets (`openmeteo_{snowfall,snow_depth,tmax,tmin,precipitation}_forecast_daily`), Open-Meteo sampled on a
   0.25° grid over the instance bbox, 14 lead days. Refresh: `scripts/ogs_ingest_forecast.sh` (overwrite=true).
   Note: the project is now **Open Geo Service** (`geoservice.yaml`, `GEOSERVICE_CONFIG`, image `open-geo-service`).

## Step 4 — Org unit hierarchy

Levels: **1 Germany → 2 Bundesland (16) → 3 Kreis (~400) → 4 Weihnachtsmarkt (points)**.

1. Adapt `~/de-heat/scripts/import_orgunits.py` (read creds from env) to import levels 1–3 with polygon geometry
   from `deutschlandGeoJSON` (`2_hoch` resolution). Use codes: `DE`, `DE-BY`…, Kreis AGS/ID.
2. Name the levels via `/api/organisationUnitLevels` (Land, Bundesland, Kreis, Weihnachtsmarkt).
3. Import markets as level-4 org units with **Point** geometry, `code=XM-<id>`, `openingDate=start_date`
   (or 2026-11-01), parent = resolved Kreis.
4. Create org unit group set "Christmas market" if useful; assign all org units to admin's
   data capture + analytics roots. Verify counts per level match Step 1.

## Step 5 — 14-day weather forecast

1. Data elements (aggregation type noted), all in dataset **"XMAS – Weather forecast" (Daily)**:
   - `XM_SNOWFALL` snowfall sum, cm (SUM)
   - `XM_SNOW_DEPTH` snow depth, cm (AVERAGE) — if available
   - `XM_TMAX`, `XM_TMIN` °C (AVERAGE)
   - `XM_PRECIP` precipitation, mm (SUM)
   - `XM_SNOW_DAY` 1 if snowfall ≥ 0.1 cm that day else 0 (SUM → "snow days")
2. Source: the **OGS forecast datasets** from Step 3.4. Implemented in `scripts/import_forecast.py`: ad-hoc OGS graph
   `load_collection → aggregate_spatial_weighted → save_result DHIS2JSON` per dataset; each market point is sent as a
   ~10 m square (OGS zonal stats are area-weighted) so the value is that of the 0.25° cell. Data set code `XM_FORECAST`
   ("XMAS – Wetterprognose", Daily, openFuturePeriods 20). Refresh order: `scripts/ogs_ingest_forecast.sh` →
   `scripts/import_forecast.py`.
2b. **Kreis level via an OGS pipeline** (2026-12-10): feature collection `dhis2_kreise`
   (`ogs-plugins/vectors/dhis2_kreise.yaml`, DHIS2 level 3 via connection `local-dhis2`; fetch/refresh with
   `POST /features/dhis2_kreise/refresh` after the hierarchy changes) → pipeline `kreis-snowfall-forecast`
   (`aggregate_by_features`, mean, `openmeteo_snowfall_forecast_daily` → `XM_SNOWFALL_KREIS` in data set
   `XM_FORECAST_KREIS`, live, policy `on_update`: runs by itself after each forecast refresh).
   A pipeline's `geometries` only lists feature collections OGS holds — none until `dhis2_kreise` was declared.
   OGS sends no `dataSet` in the payload, so a data element must not sit in two daily data sets (E8002); hence the
   Kreis-only element. `import_forecast.py` names `dataSet` explicitly and only creates missing metadata.
3. Import as `dataValueSets` at market (level 4) for today … today+13. Store forecast run date in `NOTES.md`.
4. Optional: only count snow on days within the market's `start_date..end_date`.

## Step 6 — Walkability score per market

Source (decision 2026-12-09): **Walkably** (Zenodo 10.5281/zenodo.24889047, ODbL, 55 m street cells, 0–100:
60 % reach to 8 daily needs, 40 % street quality). See `docs/walkability.md`.

1. `scripts/walkability_walkably.py`: per market read only the zoom-14 tile of `europe.pmtiles` via HTTP range
   requests (cached, ~1 req/s — Zenodo returns 429 on bursts), take the `hex` cell containing the point (else nearest
   ≤ 150 m) → `data/walkability.csv` (s, r, q, minutes to each need).
2. `scripts/import_walkability.py`: data set **"XMAS – Walkability"** (Yearly, period `2026`, openFuturePeriods 1)
   with `XM_WALKABILITY` (s), `XM_WALK_REACH` (r), `XM_WALK_QUALITY` (q), AVERAGE.
3. Markets known only by their town are geocoded to its Marktplatz/Rathaus (build_markets.py `town_centre`), not
   the municipal centroid, which gave false low scores.

## Step 7 — Analytics & map

1. Indicators:
   - `XM_SNOW_DAYS_14` = `#{XM_SNOW_DAY}` (with period = next 14 days)
   - `XM_SNOWFALL_14` = `#{XM_SNOWFALL}`
2. Script (`scripts/flag_markets.py`) computes and stores org unit groups:
   - **"Snow forecast – next 14 days"**: markets with snowfall sum > 0 over the forecast window
   - **"Top walkability"**: top 10 % (or score ≥ 75 — report which) of markets
   - **"Walkable + snow"**: intersection of both
3. Legend set "Walkability" (0–40 low, 40–60, 60–75, 75–90, 90–100 high; cold→warm colours).
4. Run analytics: `POST /api/resourceTables/analytics?skipResourceTables=false`, poll `/api/system/tasks` until done.
5. Create a Maps favourite via `POST /api/maps` named **"Christmas markets – walkability & snow (next 14 days)"**:
   - Boundary layer: Bundesländer (level 2)
   - Thematic layer: `XM_WALKABILITY`, period 2026, org units = `OU_GROUP-<Snow forecast group>`,
     legend "Walkability", bubble/point style, labels on — this is the main answer layer
   - Thematic layer (toggleable): `XM_SNOWFALL_14` over relative/fixed 14-day period at level 4
   - Facility/org unit group layer: "Walkable + snow" highlighted
6. Verify by opening the map in the Maps app (screenshot via browser tools if available), and
   print a ranked table (name, city, Bundesland, walkability, 14-day snowfall cm, snow days) to `data/result.csv`.

## Step 8 — Refresh

`scripts/refresh.sh` (exists, 2026-12-10): OGS forecast ingest → market import (`import_forecast.py`) → wait for the
`kreis-snowfall-forecast` pipeline run → DHIS2 analytics. Always refresh through it: running the steps separately let
the Kreis and market layers come from different Open-Meteo runs (Leipzig 2.11 cm in the Kreis, 0 at its markets).
Forecasts change daily; the map is only valid for the run date recorded in `NOTES.md`. Don't set up scheduling
unless I ask.

## Done when

- `data/markets.geojson` exists with sources documented.
- DHIS2 (latest stable) + OCS (latest `main`) running in Docker.
- Hierarchy Germany > Bundesland > Kreis > market imported with geometry.
- 14-day forecast and walkability imported, analytics run.
- Saved map shows walkable markets with forecast snow; `data/result.csv` lists the top markets.
- `NOTES.md` summarises counts, data gaps, assumptions and run date.
