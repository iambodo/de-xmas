# Walkability per Christmas market

## Source

**Walkably** — "walkability scores for 31 European countries", version 2026.12-m10 (published 2026-12-06),
OpenStreetMap data of 2026-11-24. Zenodo record [10.5281/zenodo.24889047](https://doi.org/10.5281/zenodo.24889047),
licence **ODbL** (database). Attribution: Walkably (walkably.org) and OpenStreetMap contributors.

Score per street cell (grid g1: pointy-top hexagons on EPSG:3035 with 55 m sides, ~95 m across), 0–100:

- **Reach, 60 %** — walking along real streets and paths to eight daily needs (groceries, food & drink, shops,
  health, school, parks, culture, public transport); shorter walks score more, second and third options count.
- **Street quality, 40 %** — traffic, noise (where an official noise map exists), summer shade, main roads nearby, slope.

No personal or socio-economic data goes into a cell's score.

## How a market gets its score

`scripts/walkability_walkably.py`

1. Compute the zoom-14 web-mercator tile containing the market point.
2. Read only that tile from `europe.pmtiles` (16.6 GB) with HTTP range requests (pmtiles reader; directories and
   tiles cached under `data/raw/walkably/`, requests paced at ~1/s because Zenodo answers bursts with HTTP 429).
3. Decode layer `hex` (Mapbox vector tile) and take the scored cell (`s` present) that **contains** the point; if
   none does (point on a square or in a park), the **nearest** scored cell within 150 m.
4. Keep `s` (score), `r` (reach), `q` (street quality) and `m0…m7` (minutes to each need) → `data/walkability.csv`.

Run 2026-12-09/10: 354 markets, 353 `contains`, 1 `nearest`, 261 tiles.

## In DHIS2

`scripts/import_walkability.py` → data set **XMAS – Walkability** (`XM_WALKABILITY_DS`, Yearly, period 2026,
openFuturePeriods 1) with `XM_WALKABILITY` (s), `XM_WALK_REACH` (r), `XM_WALK_QUALITY` (q), aggregation AVERAGE.

## Caveats

- A market is one point; a large market spans many cells. The score is the cell at the point.
- Markets known only by their town are placed on the town's Marktplatz/Markt or Rathaus (Nominatim, within 2.5 km of
  the town's hit) — `geocode_method` `nominatim_marktplatz` / `nominatim_rathaus`. Before this, town centroids
  produced false lows (Rothenburg ob der Tauber 18.7 → 85.6 after the fix).
- Low scores are mostly genuinely rural venues (estates, forest markets, castles, farms) — correct for "walkability",
  even if the market itself is pleasant on foot.
- No open, nationwide German walkability index was found other than Walkably; the Walk Score API does not document
  German coverage. The OSM-based fallback in CLAUDE.md Step 6 was therefore not needed.
