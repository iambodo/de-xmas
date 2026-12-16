# de-xmas — run notes

## Step 1 — Christmas market dataset (2026-12-09)

**Output:** `data/markets.geojson`, `data/markets.csv` (**343 markets**), `data/sources.csv`,
`data/markets_dropped.csv` (34 rows with reason). Build: `.venv/bin/python -I scripts/build_markets.py [--dry-run]`.
Python env: `uv venv .venv && uv pip install -r requirements.txt` (system python3 has no venv/ensurepip, and
`python3 -I` would load an old system shapely 1.8).

Decision (user, 2026-12-09): **breadth over precision** — when no exact address is available, place the market at
the town/city centre (`geocode_method=nominatim_city`). Checked official websites of the top-10 cities.

### Counts
| | n |
|---|---|
| Markets kept | **343** (unique ids) |
| Municipal open data | 218 |
| City websites (top-10 cities) | 54 |
| Wikidata gap-fill | 55 |
| OSM gap-fill | 16 |
| Coordinates from source | 239 |
| Geocoded (Nominatim, address/venue) | 62 |
| Geocoded (Nominatim, town centre only) | 42 ⚠ approximate |
| With 2026 dates | ~180 |

Per Bundesland: NRW 93 · Sachsen 69 · Berlin 48 · Bayern 38 · Brandenburg 30 · BW 18 · Hamburg 14 · Hessen 9 ·
Niedersachsen 7 · Sachsen-Anhalt 6 · RLP 4 · SH 3 · Bremen 1 · MV 1 · Saarland 1 · Thüringen 1.

### Top-10 cities (by population) — website check
| City | Source used | Markets |
|---|---|---|
| Berlin | open data (2026) | 48 (+9 Brandenburg) |
| Hamburg | hamburg-travel.com (hamburg.de pages 404) | 14 (13 listed + Osterstraße) |
| München | open data (2026) | 25 |
| Köln | cologne-tourism.com (stadt-koeln.de 410) — only 5 named, no dates | 5 |
| Frankfurt | visitfrankfurt.travel (frankfurt.de 403) | 6 |
| Stuttgart | stuttgarter-weihnachtsmarkt.de — no district list found | 1 |
| Düsseldorf | visitduesseldorf.de (2026 dates) + 2021 open data | 5 + stale |
| Leipzig | leipzig.de 2026 event list (+ 2022 open data) | 14 + stale |
| Dortmund | dortmund.de news article (2026) | 9 |
| Essen | open data (2026) | 19 |

City-website entries are in `data/raw/cityweb/cityweb.json` (hand-transcribed via web fetch). A few well-known
venue addresses were filled in where the page only named the market (Köln Dom → Roncalliplatz, Markt der Herzen →
Rudolfplatz, Stuttgart → Schillerplatz, Dortmund → Hansaplatz, Leipzig → Markt, Feinkost → Karl-Liebknecht-Str. 36).
Leipzig's list is a day-by-day event table; repeated days were collapsed and non-markets (Bergparade, open days) removed.
Dedupe now prefers current-season sources: 2026 open data > city website > stale open data > Wikidata > OSM.

### Sources and method
- GovData CKAN searched for weihnachtsmarkt / weihnachtsmärkte / adventsmarkt / christkindlmarkt / weihnacht;
  Hamburg Transparenzportal searched too (only building-permit PDFs, nothing usable).
  8 usable municipal datasets → see `data/sources.csv`.
- OSM (Overpass, Germany area, name regex) returned only 28 elements, ~17 real markets; temporary markets are
  rarely mapped. overpass-api.de and private.coffee were at capacity; maps.mail.ru mirror worked.
- Added **Wikidata** (instances of Q57607 "Christmas market", P17 Germany) as an extra gap-filler,
  `source_type=wikidata` (not in the original schema). Gives the large city markets (Dresden, Nürnberg, Stuttgart,
  Frankfurt, Hamburg …). Köln had no markets in any open source; 5 added from cologne-tourism.com.
- Gap-fill rows (Wikidata/OSM) are dropped inside the 15 Kreise that have ≥ 3 municipal markets (16 rows).
- Dedupe: same normalised name within 2 km or same Kreis, or contained name within 200 m; see ranking above (18 rows).
- Kreis/Bundesland by point-in-polygon on `data/geojson/kreise.geo.json` (copied from de-heat); Berlin and Hamburg
  are single Kreise in this file, so no special handling was needed.
- Extra columns beyond the schema: `source_name`, `source_year`, `kreis`, `kreis_type`, `kreis_code` (`DE-K<ID_3>`),
  `bundesland`, `bundesland_code`. Personal contact data (organiser emails/phones) is not carried over.

### Gaps / caveats
1. **Coverage is still uneven.** Germany has ~2,500–3,000 Christmas markets; we have 343, concentrated in the
   top-10 cities and where cities publish open data. Other Großstädte (11–80) were not checked; most Bundesländer
   outside NRW/Sachsen/Berlin/Bayern only have their big-city markets via Wikidata.
2. **Stale sources:** Leipzig (2022 dates, 51), Düsseldorf (2021, 8), Kreis Wesel (2019, 37). Locations are
   likely still valid, dates are not; `start_date/end_date` are left as-is with `source_year` set.
3. **Kreis Wesel licence is `other-closed`** on GovData — fine for internal analysis, check before republishing.
4. 42 markets are placed at the **town centre** (`geocode_method=nominatim_city`), which affects walkability (Step 6).
5. **Kreis boundaries are outdated (GADM, pre-2008):** e.g. "Quedlinburg", "Mansfelder Land", "Freiberg" are old
   Sachsen-Anhalt/Sachsen Kreise; names include English/odd forms ("Munich Städte", "Nuremberg Städte",
   "Hanover"). 434 Kreise vs. 400 today. Consider switching to BKG VG250 (official, with AGS codes) before Step 4.
6. Wikidata "Santa Pauli" (Hamburg) and similar year-editions were merged by name; a few Wikidata items without
   coordinates may still be approximate.

## Step 2 — DHIS2 in Docker (2026-12-09)

- Stack: `~/docker-deployment` (Traefik + PostGIS 16 + DHIS2). URL: `https://dhis2-127-0-0-1.nip.io` (self-signed cert,
  `DHIS2_VERIFY_SSL=false`). Credentials in `~/de-xmas/.env` (mode 600, gitignored).
- **Backup first:** `make backup` → `~/docker-deployment/backups/2026-12-09_16-02-55_UTC.pgc` +
  `file-storage-2026-12-09_16-03-10_UTC/` (the de-heat instance on DHIS2 42.7.1, DB `dhis`).
- Decision (user): **new empty DB** `dhis_xmas` in the same Postgres; de-heat DB `dhis` left untouched.
- Version: latest stable **2.43.3** (Docker tag `43.3.0`, built 2026-12-04); `.env` changed
  `DHIS2_VERSION=42.7.1 → 43.3.0`, `POSTGRES_DB=dhis → dhis_xmas`. Previous file: `.env.bak-2026-12-09`.
  To go back to de-heat: restore those two values and `docker compose up -d` (don't start 43 on `dhis`, it would migrate it).
- Verified: `/api/system/info` → version 2.43.3, database `dhis_xmas`, spatial support true; 0 org units.
- ⚠ Postgres reports a **collation version mismatch** (DB created with glibc 2.31, image now 2.41) on `postgres`/
  `template1` and likely the old `dhis` DB. `dhis_xmas` was created from `template0` with en_US.utf8 to avoid it.
  The old DB may need `REINDEX` + `ALTER DATABASE ... REFRESH COLLATION VERSION` before it's used again.
- Other containers on the host: CHAP stack (`chaptracker-*`) and an old `d2-cluster-2424-db-1` — not touched.

## Step 3 — Open Geo Service (formerly Open Climate Service) (2026-12-09)

- `~/open-climate-service`: `git pull` 861 commits → `6c32a07` (2026-12-09). **Upstream renamed the project to
  Open Geo Service**: config is now `geoservice.yaml` / `GEOSERVICE_CONFIG`, package `open_geo_service`, image
  `ghcr.io/dhis2/open-geo-service:main`. Old `climate-service.yaml` left in place (unused).
- Your local edit to `examples/aggregate_and_import_to_dhis2.py` conflicted (upstream deleted the file): kept in
  `git stash` (`stash@{0}: local example edits before 2026-12-09 pull`); working tree matches upstream.
  Old `.env` saved as `.env.bak-2026-12-09-pre-ogs` (locally git-excluded).
- Config: `geoservice.yaml` (Germany, bbox [5.87, 47.27, 15.04, 55.06], DEU, `dhis2_connections: local-dhis2 →
  http://app:8080`, token from `DHIS2_IMPORT_TOKEN`). DHIS2 personal access token "open-geo-service de-xmas"
  (expires in 180 days) is in both `.env` files.
- OGS always verifies TLS, and Traefik's cert is self-signed, so `compose.local.yml` (untracked) attaches the OGS
  container to `docker-deployment_application` and OGS talks to DHIS2 over the internal network.
- Run: `cd ~/open-climate-service && docker compose -f compose.ghcr.yml -f compose.local.yml up -d`.
  Running image revision `6c32a07…` (built 2026-12-09T14:52Z) = pulled commit. UI `http://127.0.0.1:9000/app/`.
- Verified: `/` and `/app/` 200, 40 data sources listed, 0 datasets ingested; DHIS2 `/api/me` reachable from inside
  the OGS container with the token.
- **Forecast:** OGS supports forecast-type sources (`temporal_direction: future`) but ships **none**. → Step 5 uses
  Open-Meteo directly.
- **ERA5-Land snow context skipped:** built-in ERA5-Land datasets are temperature/precipitation only (no snow
  depth/snowfall), and they need a `CDS_API_KEY` in OGS `.env` (no longer read from `~/.cdsapirc`). CHIRPS covers
  only 50°S–50°N, so it misses most of Germany.

### Step 3 addendum — forecast as an OGS plugin (decision 2026-12-09: "use an OGS plugin for the forecast")
- Plugin: `ogs-plugins/rasters/openmeteo_forecast.py` + `.yaml` (kept in de-xmas, mounted read-only into the OGS
  container at `/app/plugins`; `geoservice.yaml` → `plugins_dir: ./plugins/`). OGS log: "Instance plugins loaded … rasters=1".
- Five datasets, all `temporal_direction: future`, `sync: temporal/rematerialize`, daily, 0.25° grid (39 × 33 cells
  over Germany): `openmeteo_snowfall_forecast_daily` (cm), `openmeteo_snow_depth_forecast_daily` (cm, from m × 100),
  `openmeteo_tmax_forecast_daily` / `openmeteo_tmin_forecast_daily` (°C), `openmeteo_precipitation_forecast_daily` (mm).
- One Open-Meteo download (9 requests of 150 points, all 5 variables, 14 days) is cached in-process for 1 h and shared,
  so the other four ingests take ~1 s. Weight ≈ 2–3 k of the 10 k/day free (non-commercial) API quota per refresh.
- **Ingested run 2026-12-09:** forecast 2026-12-09 → 2026-12-22. No empty cells. Snowfall up to 36 cm/day (Alps),
  snow depth up to 108 cm, Tmax −11.5…15.6 °C.
- **Verified:** stored cells (48.25, 11.5) and (52.5, 13.5) equal a direct Open-Meteo query for all 14 days for snowfall,
  snow depth and Tmax. Re-ingest with `overwrite=true` works (refresh: `scripts/ogs_ingest_forecast.sh`).
- Caveat: 0.25° (~20–28 km) cells; a market gets its cell's value, not a point forecast. Model = Open-Meteo `best_match`.

## Step 4 — Org unit hierarchy (2026-12-09)

- Script: `.venv/bin/python -I scripts/import_orgunits.py [--dry-run]` (new; not the de-heat script, which matched
  existing units **by name** and silently skipped Kreise sharing a name). Idempotent **by code**: deterministic UIDs
  from codes + `/api/metadata` CREATE_AND_UPDATE. Re-run verified: 0 created, all updated.
- Hierarchy in DHIS2 2.43.3 (`dhis_xmas`), all counts match Step 1:
  | Level | Name | Count | Geometry | Code |
  |---|---|---|---|---|
  | 1 | Land | 1 (Deutschland) | none | `DE` |
  | 2 | Bundesland | 16 | polygons (`2_hoch`) | `DE-BW` … |
  | 3 | Kreis | 434 (113 kreisfreie Städte, 321 Landkreise) | polygons (`2_hoch`) | `DE-K<GADM ID_3>` |
  | 4 | Weihnachtsmarkt | 343 | points | `XM-<market id>` |
- Kreis names cleaned from GADM to Destatis style: "Köln, Stadt", "München, Landkreis" (English GADM names
  Cologne/Munich/Nuremberg/Hanover etc. mapped to German; original in the description).
- Markets: 2 duplicate names got " (City)" appended. Description holds season dates, address, source and geocode
  method; `url` = source URL.
- **Deviation:** market `openingDate` is **2026-01-01**, not `start_date`. Yearly walkability (period 2026) and
  forecast days before a market's opening would otherwise sit before the org unit's opening date. Season dates are
  in the description, and the optional "snow only while open" filter (Step 5.4) can use `markets.csv`.
- Groups: "Weihnachtsmärkte" (343) + group set "Weihnachtsmarkt-Datenquelle" (data dimension) with groups per
  source type: municipal_open_data 218 · municipal_web 54 · wikidata 55 · osm 16.
- admin user: data capture, data view (analytics) and search roots = Deutschland.
- Still the outdated GADM Kreise (pre-2008 in Sachsen/Sachsen-Anhalt), as in the de-heat file; see Step 1 caveat 5.

## Cross-check vs bestchristmasmarketseurope.com/germany/ (2026-12-09)

- Page saved to `data/raw/bcme/germany.html`; its embedded map JSON lists **511** markets with coordinates, names and
  dates (mostly "last season" 2025, some confirmed 2026). Script: `scripts/crosscheck_sites.py bcme` → `data/crosscheck_bcme.csv`.
- Match = within 300 m, or within 2 km with similar names (token/prefix overlap). A few loose name matches are wrong
  (e.g. "Dresdner Augustusmarkt" ↔ Striezelmarkt, "Winter Bazaar …" ↔ Winter Pride); the site also splits big markets
  into sub-areas (Augsburg 9, Lübeck 8, Frankfurt 6, Düsseldorf 8), which all match our single entry.
- Result: 183 of 511 site markets (36 %) are in our list; 133 of our 343 (39 %) are on the site.
  **328 site-only**, **210 ours-only** (mostly small municipal-open-data markets in Berlin, Leipzig, Kreis Wesel, Brandenburg).
- Biggest gaps on our side: Baden-Württemberg (site 66 / matched 10), Rheinland-Pfalz (31/4), Hessen (47/12),
  Bayern outside München (85/42), Schleswig-Holstein, plus 48 more Berlin markets.
- **Decision (user): keep our list as is** — not merged.

## Cross-check vs besteuropeanchristmasmarkets.com/germany (2026-12-09)

- Germany page links only 60 city pages; sitemap lists 310 market pages. Fetched the 60 city pages (1 req/s) to
  `data/raw/becm/city/`; their Next.js payload holds every market with name, location and lat/lon →
  `data/raw/becm/markets.json` (310 = sitemap, 1:1). No dates on the city pages.
- `scripts/crosscheck_sites.py becm` → `data/crosscheck_becm.csv`; `… becm --against bcme` compares the two sites.
- Result: 173 of 310 (56 %) are in our list; 84 of our 343 are on this site. 137 site-only, but **14 of those are
  München markets with coordinates 0,0** (site data error; 13 of 14 are in our list by name) → 123 real gaps.
- The two sites overlap heavily: 259 of 310 becm markets are also on bcme (84 %); becm adds 51.
- Combined: **~375 markets on either site are missing from ours**; **200 of our 343 are on neither site**
  (small neighbourhood/church/municipal markets the aggregators don't list).
- ⚠ **Berlin official list is incomplete:** the Senate dataset (live count still 57 on 2026-12-09) has no
  Gendarmenmarkt (WeihnachtsZauber), Alexanderplatz, Potsdamer Platz (Winterwelt), Kulturbrauerei (Lucia),
  Spandau, KaDeWe, Tierpark … — Berlin's biggest markets are only on the aggregators.
- Decision (user): keep our list as is.

## Berlin's major markets added from aggregators (2026-12-09, user decision)

- 11 markets in `data/raw/aggregator/berlin_big.json`, `source_type=aggregator` (on both sites, or dated on bcme):
  Gendarmenmarkt (WeihnachtsZauber, 2026-11-23–12-31 confirmed), Alexanderplatz, Potsdamer Platz (Winterwelt),
  Kulturbrauerei (Lucia), Spandau Altstadt, Christmas Garden (Botanischer Garten), Tierpark, KaDeWe, Schloss Britz,
  RAW-Gelände, Alt-Rixdorf. Coordinates from the sites; dates empty unless confirmed for 2026.
- Build change: the "covered Kreis" gap-fill drop now applies only to wikidata/osm, not to aggregator rows.
- Dataset now **354** markets; all 343 previous ids unchanged (checked), DHIS2 re-import created 11, updated 343,
  plus group "Weihnachtsmarkt-Quelle: aggregator".

## Step 5 — 14-day forecast in DHIS2 (2026-12-09)

- Script: `.venv/bin/python -I scripts/import_forecast.py [--dry-run]` (reads OGS, writes DHIS2; idempotent metadata
  by code → deterministic UIDs). Values also saved to `data/forecast_datavalues.json`.
- DHIS2 metadata: data set **XMAS – Wetterprognose** (`XM_FORECAST`, Daily, openFuturePeriods 20, 354 markets) with
  data elements `XM_SNOWFALL` (cm, SUM), `XM_SNOW_DEPTH` (cm, AVERAGE), `XM_TMAX` / `XM_TMIN` (°C, AVERAGE),
  `XM_PRECIP` (mm, SUM), `XM_SNOW_DAY` (0/1, SUM; 1 if snowfall ≥ 0.1 cm).
- Source: the OGS plugin datasets (no direct Open-Meteo calls). Per dataset one ad-hoc graph via `POST /result`:
  load_collection → aggregate_spatial_weighted (mean) → save_result DHIS2JSON (period_type day). Markets sent as
  ~10 m squares because OGS zonal statistics are area-weighted and a bare point has no area.
- **Run 2026-12-09:** forecast window 2026-12-09 … 2026-12-22 (14 days). 29,736 values (354 × 14 × 6) imported;
  read back from DHIS2: 29,736 values, 354 org units, 14 periods. (DHIS2 2.43 reported them as "updated", not
  "imported"; the read-back confirms they are stored.)
- Verified: Marienplatz and Gendarmenmarkt snowfall in DHIS2 = OGS raster cell values for all checked days; snow-day
  flags consistent.
- First look: 291 of 354 markets have some snowfall in the window — "snow > 0" is too loose for Step 7; use a
  threshold (e.g. ≥ 1 cm total or ≥ 2 snow days). Most snow: Schwarzenberg (Erzgebirge) 26 cm / 8 days,
  Schwarzach 25 cm, Chemnitz 24 cm, München markets ~19 cm.
- Not done: Step 5.4 (count snow only within market dates) — only ~half the markets have 2026 dates.

## Step 6 — Walkability (2026-12-09/10)

- Source switched from the planned OSM/Overpass score to **Walkably** (user pointed to Zenodo 24889047):
  version 2026.12-m10, OSM 2026-11-24, ODbL, 55 m hex street cells, score 0–100 (reach 60 %, street quality 40 %).
  Method and caveats: `docs/walkability.md`. Docs downloaded to `data/raw/walkably/` (README, DICTIONARY, LICENSE, …;
  `cell_id.py` not executed).
- `scripts/walkability_walkably.py`: zoom-14 tile per market via HTTP range requests (16.6 GB file not downloaded;
  261 tiles). First run hit **Zenodo HTTP 429** → added per-range cache + 1.1 s pacing + Retry-After.
  Result: 354/354 scored (353 cell contains point, 1 nearest within 150 m).
- **Geocoding fix found via the scores:** town-only markets were at Nominatim's municipal centroid (Rothenburg ob der
  Tauber 1.5 km out in the fields → score 18.7). `build_markets.py` now tries "Marktplatz/Markt, town" then
  "Rathaus, town", accepted within 2.5 km of the town hit (5 km first tried: sent Regensburg and Moers 4.6 km to a
  suburban Marktplatz → tightened). 41 markets moved (all < 2.5 km, no Kreis change, ids unchanged):
  26 nominatim_marktplatz, 15 nominatim_rathaus, 1 still nominatim_city (Schwarzach). Rothenburg now 85.6.
  Org unit geometry re-imported (354 updated) and forecast re-sampled for the new points.
- Scores: min 21.4 · p25 70.5 · median 80.8 · p75 85.3 · p90 87.8 · max 91.1 (Kollwitzplatz, Berlin).
  Top: Kollwitzplatz, Göttingen, Halle, Aachen, Altona-Ottensen, Coburg, Dortmund. Bottom: rural venues (estates,
  forest markets, castles, farms) — plausible.
- DHIS2: data set **XMAS – Walkability** (`XM_WALKABILITY_DS`, Yearly, 354 markets) with `XM_WALKABILITY`,
  `XM_WALK_REACH`, `XM_WALK_QUALITY`; 1,062 values for 2026, read back 1,062. First import failed with E8030
  "untimely" (current year counts as a future period) → `openFuturePeriods: 1`.
- Preview for Step 7: 60 markets have walkability ≥ 85 and ≥ 1 cm forecast snowfall (e.g. Kollwitzplatz 91.1 / 7 cm,
  Göttingen 90.9 / 3.6 cm, Coburg 90.0 / 8.6 cm, Augsburg 89.7 / 11.1 cm).

## Tier-2 cities (ranks 11–40) + named cities (2026-12-10)

- User: Marburg, Cottbus, Stralsund, Bremerhaven, Wismar, Jena, Freiburg were missing; scan the commercial sites for
  cities ranked 11–40; use the Stralsund and Marburg city sites.
- City list: `data/raw/aggregator/tier2_cities.json` (Destatis ~2023 ranks 11–40 + the named cities).
- bcme list parsed by city (`data/raw/bcme/markets_by_city.json`, 511 rows, each with its official-website link);
  becm by city slug. Selection script `scripts/select_tier2.py` → `data/raw/aggregator/tier2.json`: records not
  already ours (cross-check re-run against current points), sections of a market we have or of one kept dropped,
  cross-site duplicates dropped (≤ 300 m or ≤ 3 km same base name), soft hyphens stripped (Kassel was doubled).
  61 candidates → **30 aggregator markets in 22 cities**. English names translated in `build_markets.py` (AGG_RENAME).
- City websites (municipal_web, 2026 dates): **Stralsund** Alter Markt (23.11.–31.12.), Neuer Markt (–22.12.),
  Johanniskloster medieval market (11.–13.12.); Rathauskeller (indoor section) skipped. **Marburg** Elisabethkirche
  and Rathaus/Marktplatz (27.11.–23.12.). **Jena** (not on either site) from jenakultur.de: Markt (25.11.–22.12.) and
  Historischer Weihnachtsmarkt at Johannistor (26.11.–13.12.). Aggregator records for these three cities skipped.
- Still nothing for **Wuppertal, Mönchengladbach, Krefeld** (on neither site, no municipal data).
- Dataset: **391 markets** (+37; all previous ids and geometries unchanged). DHIS2: 37 org units created.
  Walkability: 391/391 scored (33 new tile requests); 37/37 new markets in DHIS2. Range 21.4–92.4, median 81.0;
  new top: Mannheim Kapuzinerplanken 92.4, Bielefeld 92.3, Warnemünde 91.6.

## Forecast refresh bug fixed (2026-12-10)

- Next-day refresh failed: `POST /ingestions` without `start` → HTTP 409 "Source cannot materialize the requested
  temporal scope from 2026-12-09; first available is 2026-12-10" (OGS rematerializes from the first stored day).
- `scripts/ogs_ingest_forecast.sh` now sends `start=today`, `end=today+13` and fails loudly on non-200. Store after
  refresh: 2026-12-10 … 2026-12-23 (old day replaced, not kept).
- DHIS2 forecast re-imported for 391 markets × 14 days (32,844 values, 10–23 Dec). The 9 Dec values from yesterday's
  run remain in DHIS2 as a past day.

## Kreis-level daily snowfall via OGS pipeline (2026-12-10)

- User added data set **"XMAS – Wetterprognose - Landkreis"** (`XM_FORECAST_KREIS`, `ejaetlyQgX0`, Daily, 434 Kreise)
  with the XM_ forecast elements, set XM_SNOWFALL / XM_PRECIP / XM_SNOW_DAY to aggregation **NONE**, and renamed the
  market set to `XM_FORECAST_MKT` "XMAS – Wetterprognose - Markets" (same UID `oXmBbXytN8m`).
- **Why the pipeline form's "geometries" had no options:** it lists only feature collections held by OGS (declared in
  `plugins/vectors/`); the instance had none (`vectors=0`). Added `ogs-plugins/vectors/dhis2_kreise.yaml` (provider
  `dhis2`, connection `local-dhis2`, level 3). OGS refuses to start without `source_url` in a feature template (not in
  the docs example) — added. Fetched: 434 features (`POST /features/dhis2_kreise/refresh`).
- Pipeline **`kreis-snowfall-forecast`**: workflow `aggregate_by_features` (dataset `openmeteo_snowfall_forecast_daily`,
  geometries `{from_features: dhis2_kreise}`, method mean = area-weighted) → destination dhis2 (connection
  `local-dhis2`, data set `ejaetlyQgX0`), delivery **live**, policy **on_update**. All validation checks passed.
- First dry run: DHIS2 **E8002 "Data set detection failed, found multiple sets"** — XM_SNOWFALL is in both daily
  data sets and the OGS DHIS2 destination uses `data_set` only for validation, it does not put `dataSet` in the payload.
  Fix without removing anything: new element **`XM_SNOWFALL_KREIS`** "XM Schneefall Kreis (cm)" (`umK6cumnIBl`,
  aggregation NONE) added to `XM_FORECAST_KREIS`; pipeline points to it. (`XM_SNOWFALL` is still in the Kreis set,
  unused there — remove it if you like.)
- Dry run 6,076 values, 0 conflicts → live → manual run for 2026-12-10…23: delivery job **success, 6,076 updated**
  (7 chunks). Read back from DHIS2: 6,076 values, 434 Kreise, 14 days. 14-day totals median 2.7 cm, max Oberallgäu
  37.6 cm, Berchtesgadener Land 35.5, Freyung-Grafenau 35.4.
- **Automation verified:** `scripts/ogs_ingest_forecast.sh` → snowfall dataset update → pipeline ran by itself
  (trigger update, succeeded). OGS quirk: the run record keeps showing delivery `submitted`; the linked delivery job
  (`/exports/kreis-snowfall-forecast/jobs/<id>`) has the real outcome.
- Same E8002 would have broken the market import: `import_forecast.py` now sends `"dataSet"` in the payload and only
  **creates missing** metadata (and assigns new markets to the data set) — user edits to names, codes and aggregation
  types are kept (verified: XM_FORECAST_MKT unchanged after a run). `import_walkability.py` still uses
  CREATE_AND_UPDATE (no user edits there yet).
- ⚠ For Step 7: with aggregation NONE, DHIS2 analytics will not sum XM_SNOWFALL / XM_SNOW_DAY over a 14-day period —
  the planned `XM_SNOWFALL_14` / `XM_SNOW_DAYS_14` indicators need SUM, or flags computed outside analytics.
- 2026-12-10 (user: remove XM_SNOWFALL from the Kreis set): first attempt used a JSON-Patch remove by list index,
  which DHIS2 applied to its own ordering and removed **XM_SNOW_DAY** instead. Fixed at once by PUT of the full
  data set with the intended element list. Kreis set now: XM_PRECIP, XM_SNOWFALL_KREIS, XM_SNOW_DAY, XM_SNOW_DEPTH,
  XM_TMAX, XM_TMIN (aggregation types, 434 Kreise, openFuturePeriods 20 unchanged). No data values were touched;
  XM_SNOWFALL values exist only at level 4 (5,865). Pipeline re-validated OK. Lesson: never patch DHIS2 collections
  by index.
- Snow days with aggregation COUNT: COUNT counts stored values, not 1s. XM_SNOW_DAY stores 0 and 1 for every day
  (zeroIsSignificant true); COUNT would only give snow days because `keyIncludeZeroValuesInAnalytics` is false
  (zeros left out of analytics tables) — turning that setting on would make every market show 14. SUM over 0/1 gives
  snow days regardless. Nothing writes XM_SNOW_DAY at Kreis level yet (the pipeline only delivers XM_SNOWFALL_KREIS).
- 2026-12-10 (user decision): **XM_SNOW_DAY aggregation → SUM** (was NONE). Element is in both XM_FORECAST_MKT and
  XM_FORECAST_KREIS; zeroIsSignificant stays true. Not yet checked in analytics — analytics tables have not been
  generated yet (Step 7). XM_SNOWFALL / XM_PRECIP stay NONE as set by the user.

## Map check: Kreis vs market snow disagreed (2026-12-10)

- User map "Germany Xmas Markets" (`JftkXGCbxd8`): thematic Kreis layer XM_SNOWFALL_KREIS (level 3, daily timeline
  2026-12-11…24) + market bubble layer indicator "Snowy walkable market" (`t7RWAIDkWKi`, level 4, legend "Xmas market"):
  `if(walk>=85 && snowfall>1, 2, if(walk>=85 && snowfall<1, 1, 0))`.
- Symptom: Leipzig Kreis 2.11 cm on 13 Dec, its walkable markets "no snow"; Mecklenburg the other way round.
- **Cause: the two layers came from different Open-Meteo runs.** Markets were imported from OGS at ~09:40; OGS was
  restarted at 09:47 (new vector template) which emptied the plugin's 1-h cache; the next refresh fetched a newer run
  and the Kreis pipeline delivered it automatically — markets were not re-imported. 187 of 574 market-days checked
  (Leipzig + MV) differed from the OGS store. Not a point-vs-area effect.
- Fix: re-imported markets from the current store, rebuilt analytics; then wrote **`scripts/refresh.sh`** (ingest →
  markets → wait for pipeline → analytics) and ran it end to end (13:15). After: Leipzig 13 Dec Kreis 2.69 / markets
  2.52–2.94; over 1,344 Kreis-days with markets, 0 cases of market snow with Kreis none, 3 of Kreis ≥ 1 cm with all
  markets < 0.1 cm (Esslingen, Erlangen-Höchstadt, Freiburg type: rural snow on higher cells, market in a town cell —
  the genuine point-vs-area difference).
- Analytics side notes: walkability (yearly, AVERAGE) is available at daily periods, so the indicator mix is fine.
  XM_SNOWFALL with aggregation NONE can't be queried over several periods/org units (E7115) — fine for a one-day
  timeline, not for 14-day totals. Indicator edges: snowfall exactly 1 cm falls in neither branch (→ 0, shown as
  "Walkability < 90"); legend/description say 90 while the formula uses 85.
- Forecast run in DHIS2 now: refreshed 2026-12-10 13:15, window 2026-12-10 … 2026-12-23.
- 2026-12-10 (user: fix the indicator): "Snowy walkable market" (`t7RWAIDkWKi`) numerator now
  `if(#{walk}>=85 && #{snowfall}>=1, 2, if(#{walk}>=85, 1, 0))` — snowy from 1.0 cm inclusive, no gap between the
  branches; description updated (≥ 85). Legend set "Xmas market": label "Walability < 90" → "Walkability < 85"
  (renamed by name, legend set saved whole; ranges/colours unchanged). Verified for 13, 14 and 20 Dec: analytics
  categories equal the raw-data calculation for all 391 markets (0 mismatches); e.g. 13 Dec: 23 snowy & walkable,
  93 walkable without snow, 275 walkability < 85.

## GitHub repo (2026-12-10)

- User: make a GitHub repo with procedures for a reproducible example — **public**, commit outputs but not raw downloads.
- Added for reproducibility: `README.md` (procedure + versions + licences), `scripts/fetch_sources.sh` (all downloads
  that were done ad hoc), `scripts/parse_aggregators.py` (bcme/becm parsing; verified identical to the JSON in use),
  `scripts/dhis2_metadata.py` + `dhis2/metadata.json` (data sets, elements, indicator, legend, map; validate-only
  re-import OK, no user/sharing refs), `deploy/ogs/` (geoservice.yaml, compose.local.yml with `DEXMAS_DIR`, env.example,
  pipeline spec), `scripts/setup_ogs.sh`, `scripts/create_dhis2_token.py`, `.env.example`, pinned `requirements.txt`,
  MIT `LICENSE` for code. Not committed: `.env`, `.venv`, `data/raw/*` except curated `cityweb.json` and
  `aggregator/*.json`, `data/geojson/` (DIVA-GIS/GADM-derived), per-run `forecast_datavalues.json`.
- Local commit `a87f900` (44 files, secret scan clean). `gh` 2.106.1 installed to `~/.local/bin` (checksum verified);
  waiting for the user to run `gh auth login` before `gh repo create de-xmas --public --source . --push`.

## Public static map on GitHub Pages (2026-12-16)

- User: share publicly for free, as easy as shinyapps.io, "as close to the DHIS2 map as possible".
- `site/index.html`: MapLibre GL page mimicking DHIS2 Maps (header, app bar, layer cards with legend/visibility/
  opacity/"Show data table"/"Zoom to layer", basemap card, map-name box, period timeline with play, DHIS2-style popups:
  Parent unit / Level / Period / value). Layers and styling from `dhis2/metadata.json`: Kreis colour scale
  #636363→#f0f0f0 (3 classes, equal counts, opacity 0.9), market bubbles with legend set "Xmas market" (radius 3–7,
  opacity 0.73). Deviation: Kreis classes are equal counts over snowy Kreis-days only, with 0 cm left uncoloured —
  over all values the breaks collapse to one class because most Kreis-days are 0. Date is kept in the URL hash.
- `scripts/build_site.py` → `site/data/forecast.json` (~220 KB): Open-Meteo snowfall on the OGS plugin's 0.25° grid
  (858 cells over Germany, 6 requests), market = its cell, Kreis = area-weighted mean (shapely), class = DHIS2
  indicator. Consistency like DHIS2: 0 Kreis-days where a market has snow and its Kreis none.
- Basemap: CARTO light tiles now answer "API KEY REQUIRED" → OpenFreeMap Positron (free, no key). Kreis boundaries are
  loaded by the browser from deutschlandGeoJSON (3_mittel; same ID_3 as 2_hoch, checked) — not redistributed.
- `.github/workflows/pages.yml`: daily 05:30 UTC + on push; builds and deploys `site/` with actions/deploy-pages.
- Checked with headless Chromium (Playwright, cached build 1228 + libasound extracted to the scratchpad): loads without
  errors; layers, legends, timeline, Kreis popup, sorted data table and phone width OK. Run 2026-12-16: forecast
  16–29 Dec, no snowy walkable market until 26 Dec, 71 on 27 Dec.
