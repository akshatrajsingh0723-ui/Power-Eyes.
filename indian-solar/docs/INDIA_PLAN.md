# India Solar Map: decisions, file contracts and status

Started and built on 2026-12-17. Base: github.com/akshatrajsingh0723-ui/Odisha-Solar- at `da35545` (map website only).
The pipeline that built that website (`src/`, `app/model.py`, `app/farms.py`, `app/site_analysis.py`, `tests/`,
`tools/check_site.py`) was restored from commit `edd05b6` of the same repository (the last commit before the repository
was cut down to `site/`) and ported to India. Work is on branch `india` in `~/Desktop/claude/india-solar`; nothing is
committed or pushed yet.

Goal: the same website and the same method for every district of India instead of the 30 districts of Odisha. Everything
the Odisha site shows exists for India: district stats and priority list, rooftop grid and circle analysis, listed large
roofs (shed rule and hand-hiding), solar-farm patches with screening verdict, outlines and OSM ownership evidence,
OSM-mapped solar with outlines, substations, cities, place search, custom drawn areas, Review mode. Provenance and every
number: `DATA.md`. How to run and rebuild: `README.md`.

## Decisions, as built

**D1. Districts = OpenStreetMap districts (current), not Census 2011.** The tracker reports today's districts (766 rows);
the Census-2011 map has 641 and many were split or redrawn since, so it could take district adoption only by guessing.
`src/build_boundaries.py` reads the `boundary=administrative`, `admin_level=5` relations of the Geofabrik extract
`india-261215.osm.pbf` (D4), keeps those inside the 36 States/UTs (`india_common.STATES`; state = the `admin_level=4`
relation with that ISO 3166-2 code), resolves overlaps, checks gaps against the state polygons, and writes
`data/processed/districts.parquet`: **788 districts, 779 with `ref:LGD:district`** (all unique). Every non-trivial choice
is a row of `data/corrections/district_boundary_decisions.csv` (91 rows):
- 85 `drop_no_geometry`: foreign relations cut off by the extract.
- 5 `repair`: Arunachal Pradesh and 4 of its districts have broken rings in this snapshot; gaps closed with straight
  segments (0 to 6.33 km, one of 60.66 km in Kurung Kumey).
- 1 `trim`: Kurung Kumey minus the 752 km² loop it shares with Upper Subansiri (agent decision, to be reviewed by a person).
- Not repaired: OSM leaves the Gir Wildlife Sanctuary (1,141.9 km², 0.61 % of Gujarat) out of every district; nothing
  there is counted. Lakshadweep's state polygon is 99.96 % sea (harmless).
District key: `india_common.unique_district_keys` (the name, or "Name (State)" for names used in two states).
**The national outline** drawn on the map (and used to dim what is outside India) is the union of the DataMeet
Census-2011 districts (CC BY 4.0), which follow the official Survey of India / Census depiction. Drawing only: no number
comes from it, and land inside it but outside every OSM district shows "no data", never "outside India".

**D2. Building footprints = VIDA Google-Microsoft Open Buildings, read in place.** `src/vida_stream.py` reads the 198
GeoParquet files of `country_iso=IND` (67.7 GB, all Last-Modified 2024-09-03) with HTTP range requests, only the columns
`bf_source`, `confidence`, `area_in_meters`, `bbox` (26.1 GB fetched, 38.5 %); nothing is saved but per-file aggregates.
Every response is pinned to the listed ETag. One pass per file writes the district bins, the national rooftop grid, the
per-cell footprint counts and the large-roof candidates, with the Odisha bins, filters and point rule (bbox centre inside
a district, shapely `within`). A district is written only when every file meeting it is done
(`data/processed/rooftop/district_complete.csv`); all 788 are complete. Provenance per file:
`data/raw/buildings/vida_ind_files.json`.
*Later decision (2026-12-17): footprints filed under other partitions are included.* VIDA assigns a footprint to a
country by CGAZ borders, the districts follow OSM, so 25,491 footprints inside Indian districts sit in other partitions
(BGD 20,232, None 3,599, NPL 919, CHN 436, PAK 192, BTN 105, MMR 7, LKA 1). The 46 non-IND files whose S2 cell (grown
0.02°) meets a district are read, only their row groups whose bbox statistics meet a district (343 MB fetched; 23 files
gave a footer only), listed in `data/raw/buildings/vida_neighbour_files.json`. The `country_iso=None` files are VIDA
v1.1 (2023-10-09, no `bbox` column: centres from the WKB geometry) and are labelled as such. For these files the boxes
of the in-district rows are also kept (`parts/<ISO>-<s2>.rows.parquet`, about 1 MB) so the duplicate check can be
repeated; it found no duplicate with the IND files (`data/processed/rooftop/neighbour_crosscheck.json`). Total in the
outputs: 526,764,041 footprints.

**D3. Farm screening = the Odisha method, state by state.** Same thresholds, 100 m cells, patch rules and contract
columns (`src/process_farm_sites.py`, `src/build_farm_data.py`). Each state has its own grid in its own Albers
projection (`india_common.state_aea`), so memory stays bounded (peak 3.4 GB, Rajasthan); patches end at state borders.
WorldCover 2021 v200 (66 tiles) and Copernicus DEM GLO-90 (395 tiles) are saved with SHA-256. Distances to substations,
lines and plants use the national OSM layers. Substations used: `power=substation` minus `traction`, `industrial` and
zero-voltage features (the only one is the Chandrapur HVDC earth electrode); a point mapped twice counts once at its
highest voltage; 16,677 of 17,172. `patch_id` = state number × 10,000,000 + rank. **Floor: one national floor of 20 ha**
(an assumption set by the website data size; the floor table at 1 to 100 ha is in `farm_meta.json` → `floor.sizes`):
350,670 patches, written as Parquet because the CSV would be about 54 MB (estimate in `floor.sizes`; the limit is 50 MB). Outlines come from the cells the pipeline saves
(`cells_open.parquet`), so every passing site has an exact outline (7,827 of 7,827). Ownership evidence comes from the
extract's ownership layer, not Overpass. Evidence documents: `src/farm_sources.py` (16, hash-checked), including the NISE
2025 Table 5 rows for 35 States/UTs as a per-state area benchmark; the Odisha RE Policy is kept only as a marked
Odisha example.

**D4. OpenStreetMap = one dated extract, not Overpass.** Every OSM layer (districts, states, solar with outlines,
substations, power lines, protected areas, water, places, ownership-tagged areas) comes from
`data/raw/osm/india-261215.osm.pbf` (Geofabrik, OSM data to 2026-12-15T21:21:14Z, MD5 matched to Geofabrik's, SHA-256
recorded), read with pyosmium by `src/osm_extract.py`, which first cuts the extract into small per-group files (peak
2.6 GB). Overpass is not used for bulk data (its usage policy forbids mass downloads).

**D5. Adoption.** Official: the Lok Sabha USQ 1698 annexure (36 States/UTs, as on 27-07-2026, SHA-256 `618fcbe7…`).
Tracker (third-party): Solentra state pages saved 2026-12-17 (each "read 16 Dec 2026"); district tables for 34 States/UTs,
state-level only for Chandigarh and Lakshadweep; unrounded capacity and subsidy from the compare-districts page. Tracker
rows are matched to OSM districts of the same state through `data/corrections/district_crosswalk.csv` (766 rows:
same 657, spelling 63, renamed 7, merged_into 7, parent_of 32; evidence on every non-exact row; 1 UNVERIFIED).
`src/clean_adoption.py` groups tracker rows and OSM districts into **adoption units** (connected groups containing a
`parent_of` row): no district gets numbers twice and nothing is apportioned. 18 units hold 51 districts (Delhi as one,
Ladakh as two, four in Rajasthan, ...). Curation rule `LAG_SHARE` = 0.05 (an assumption): a new district with under 5 %
of the pair's installs and applications is taken as still recorded under its parent, and the pair becomes a unit (9
pairs, re-checked on every run). 30 OSM districts have neither a row nor a unit (Arunachal Pradesh 18, Nagaland 7,
Manipur 5): "not listed by the tracker", never zero.

**D6. Model for India.** Same formulas (`app/model.py`). *Later decision: the model ranks ranking units, not districts.*
A ranking unit is one district the tracker lists alone, or one adoption unit with its member districts; its size is the
sum over its districts (GWh with each district's own GHI) and its adoption numbers are the unit's. The expected-installs
fit, the coverage check, the percentile ranks, the priority score, the national and state ranks and the tiers are all
over the **725 ranking units**; each member district keeps its own potential and carries the unit's adoption, score,
ranks, tier and advice. The fit (log installs against log candidate roofs) uses every unit not flagged for coverage
(n = 682; slope 1.68, R² 0.38). Tiers are thirds of the national ranking (`tier_high_pct`, `tier_medium_pct`). The
coverage flag uses the national median footprint density (`coverage_low_share` = 0.25). The "official" basis scales each
state's units by official / tracker state total. `reconciliation()` checks each state's official figure against the
tracker's rates and reports outliers (Bihar; `RECONCILE_*` assumptions); see `DATA.md` section 5.

**D7. Solar resource.** NASA POWER climatology (API v2.10.2, 2001-2025) at a representative point inside each of the 788
OSM districts (`src/fetch_nasa_power.py`; raw JSON per district, at most one request per second).

**D8. Website.** Same page, same features, scaled (`src/build_site.py`, `src/build_places.py`, `site/js/`). Light national
files load first; heavy layers come in 1° tiles on demand (circle, district, drawn shape, view); the place search is
sharded; dense layers are drawn only in view from given zoom levels (`ZOOM` in `site/js/app.js`).
*Later decision: solar-only tiles.* Each tile is split in two files: `tiles/<ty>_<tx>.json` (cells, roofs, farms) and
`tiles/solar/<ty>_<tx>.json` (solar rows and outlines). The map draws mapped solar in view from the solar files alone (at
zoom 11 in Delhi 529 kB instead of 2.87 MB: 529 kB measured by `tools/check_site.py`, 2.87 MB computed, run report); an analysis loads both files of each tile it needs.
*Later decision: start-file budget.* Before the first paint the page loads exactly `build_site.START_FILES` (meta.json,
districts.json, districts.geojson, tiles/index.json, states.json, india.geojson): 2.59 MB of JSON, about 0.74 MB
gzipped, kept under 3 MB by `tests/test_site_parity.py` and checked in a browser by `tools/check_site.py`.
`states.geojson` and `cities.json` load after the first paint.

**Pilot first, Odisha as regression.** Every data step accepts `--states OD,GA,DL,LA` (`build_site.py` and the
validation steps use whatever `app/data` holds); the chain ran on that pilot before all of India. The India build
restricted to Odisha reproduces the Odisha site closely, and with the Census-2011 polygons the footprint pass reproduces
it exactly; every difference is explained in `DATA.md` section 5.

## File contracts

### data/processed (pipeline intermediates, git-ignored except `osm/manifest.json`)
- `districts.parquet`: GeoParquet EPSG:4326, columns `district` (unique key), `name` (display name, from `name:en` or
  `name`, without a trailing "District"), `state`, `state_code` (ISO suffix), `lgd` (string, empty if none), `osm_id`,
  `area_km2` (equal-area, full resolution), `geometry` (full resolution, valid).
- `states.parquet` (`state`, `state_code`, `osm_id`, `geometry`); `india_outline.geojson` (D1).
- `osm/` (`src/osm_extract.py`; snapshot, counts and runtimes in `osm/manifest.json`; per-group cuts in `osm/work/`):
  - `solar.parquet`: osm_type, osm_id, lat, lon (inside the outline), pos (`outline` / `centre`), kind (`plant` /
    `rooftop` / `other`), power (`generator` / `plant`), location, output_power, name, area_m2, district, state,
    state_code, geometry (outline or empty).
  - `substations.parquet`: osm_type, osm_id, lat, lon, kv (highest voltage in kV; missing when no voltage above 0),
    voltage, substation, name, operator, district, state, state_code, geometry.
  - `lines.parquet`: osm_id, kv, voltage, minx, miny, maxx, maxy, geometry (ordered by 1° tile).
  - `protected.parquet`, `water.parquet`, `ownership.parquet`: polygons with their tags and minx/miny/maxx/maxy.
  - `places.parquet`: osm_id, name, name_en, alt_names (`;`-separated), place, lat, lon, district, state, state_code,
    geometry.
- `rooftop/` (`src/vida_stream.py`): `parts/<s2>.{bins,grid,all,big}.parquet` + `<s2>.done.json` per IND file;
  `parts/<ISO>-<s2>.*` (plus `.rows.parquet`) per other-partition file; `rooftop_grid_meta.json`;
  `district_complete.csv`; `file_districts.json` (cache); `neighbour_files.csv`, `neighbour_districts.csv`,
  `neighbour_crosscheck.json`; run logs.
- `farm/<STATE>/`: `grid.json`, `lc_counts.npz`, `slope_pct.npy` (cached land cover and slope), `patches.parquet`,
  `cells_open.parquet`, `stats.json`; `farm/patches_all.parquet` (every patch ≥ 1 ha), `process_stats.json`,
  `inputs.json`.
- Adoption: `adoption_official_states.csv`, `adoption_tracker_states.csv`, `adoption_units.csv`, `adoption_meta.json`;
  `nasa_power_districts.csv`.

### app/data (model inputs; large files git-ignored)
- `building_bins.csv`: district, area_bin, conf_bin, bf_source, count, area_m2.
- `rooftop_grid.parquet`: cell_id (int64, `iy*10000 + ix` from 68° E, 6° N, 0.01°), district, area_cls, conf_cls
  (dictionary-encoded), count (int32), area_m2 (float32).
- `rooftop_cell_all.parquet`: cell_id, district, all_footprints.
- `big_roofs.csv`, `big_roofs_listed.csv`: district, area_in_meters, confidence, bf_source, lon, lat, xmin, ymin, xmax,
  ymax, state. `roof_exclusions.csv`: district, lat, lon, area_in_meters, reason, checker, imagery, imagery_date, notes.
- `districts.geojson` (properties `district`, `state`), `states.geojson` (`state`, `code`), `india.geojson` (`name`,
  `use`): simplified 0.01°, snap-rounded to 4 decimals, rings counterclockwise.
- `district_areas.csv`: district, state, area_km2, state_code, name, lgd.
- `adoption.csv`: district, state, installs, applications, capacity_mw, avg_system_kw, subsidy_cr, added_7d, as_on,
  tracker_names, listed (False: no numbers on the row), unit (the adoption unit, if any).
- `adoption_units.csv`: unit, state, state_code, kind (`parent_of` / `unmatched`), tracker_names, districts
  (`;`-separated keys), installs, applications, capacity_mw, avg_system_kw, subsidy_cr, added_7d, as_on.
- `tracker_daily.csv`: state, date, applications, installs, change.
- `solar_resource.csv`: district, lon, lat, ghi_kwh_m2_day, ghi_monsoon_jul, t2m_c, source, api, range.
- `osm_solar.csv`: osm_type, osm_id, lat, lon, kind, power, location, output_power, name, pos_src, area_m2, site_id,
  district, state; `osm_solar_geom.geojson` (outlines).
- `farm_patches.parquet` (Parquet when the CSV would pass 50 MB; else `.csv`): patch_id, district, lat, lon, xmin, ymin,
  xmax, ymax, area_ha, land_basis, share_shrub_pct, share_grass_pct, share_bare_pct, share_crop_pct, slope_mean_pct,
  slope_p90_pct, dist_substation_km, substation_kv, dist_line_km, in_protected, dist_solar_plant_km, state,
  footprint_ha, share_excluded_pct. `farm_meta.json`: thresholds, floor and floor table, counts, default screening,
  per-state statistics (incl. NISE benchmark), licence, sources with hashes, evidence, national substations.
  `farm_outlines.json` (outline per passing site, checks), `farm_ownership.csv` (patch_id, basis, private_pct,
  public_pct, evidence), `farm_ownership_meta.json`.
- `meta.json`: built, built_by, states_selected, states (per-state completeness), states_complete, districts, official (annexure
  per state), tracker (third-party, per state, with the listed / unit split), adoption_method, reconciliation,
  ranking_units, buildings (footprint-pass totals), solar, boundaries, rooftop_grid (grid constants), osm (manifest).
- `validation_summary.json` (`src/validation_report.py`).

### site/data (the website; written only by `src/build_site.py`; full description in its docstring)
Indices: `d` = position in `meta.districts` (state name, then district key; needs Uint16), `s` = position in
`meta.states`.
- `meta.json`: built_from, params, farm_params, grid {grid_deg 0.01, lon0 68, lat0 6, id_stride 10000, tile_deg 1,
  big_min_m2, top_n}, tiles {dir, solar_dir, index, cols}, max_radius_km 25, city_radius_km 5, states_and_uts,
  states [{code, name}], districts [keys], district_state [s], ghi [per d], india (national BLOCK), as_on, sources,
  roof_filter, farm_ha_per_mw_source, farm_floor, farm_outlines, farm_ownership, validation, notes.
- `states.json`: {state name: BLOCK + code, index, bbox, top_unit, units [[unit, [d…], national rank, state rank, tier,
  score], …]}. BLOCK counts each ranking unit's adoption once.
- `districts.json`: columnar {cols, rows}, one row per d: district, name, state, lgd, listed, rank_unit, unit_districts,
  unit_shared, unit_candidates, unit_potential_mw, rank, state_rank, tier, score, installs, applications, pending,
  conversion_pct, capacity_mw, avg_kw, subsidy_cr, added_7d, untapped_mw, penetration_pct, gap_pct, expected_installs,
  installs_per_1k, coverage_flag, recs, candidates, footprints, potential_mw, potential_gwh, ghi, yield, area_km2,
  farm_patches, farm_patches_all, farm_ha, farm_mw, farm_gwh, osm_panels, osm_plants, large_roofs, large_roofs_free,
  tracker_names, as_on, tiles, bbox. `rank_unit` "" = no tracker numbers.
- `districts.geojson`, `states.geojson`, `india.geojson`: copies of the `app/data` files.
- `tiles/index.json`: {tile_deg, lon0, lat0, cols [cells, roofs, farms, solar, outlines, bytes, solar_bytes],
  tiles {"ty_tx": [counts…, bytes of the heavy file, bytes of the solar file]}} (0 bytes = no file).
- `tiles/<ty>_<tx>.json`: {tile, bounds, cells {cols, id, d, n, h, a, ha}, roofs {cols, rows}, farms {cols, rows}}.
- `tiles/solar/<ty>_<tx>.json`: {tile, bounds, solar {cols [lat, lon, kind, name, type, id, d, site, pos, m2], rows},
  solar_geom (FeatureCollection)}. A feature goes to the tile of its own point (cell centre, roof centre, patch
  centroid, solar point); nothing is in both files; a file is written only when it holds a row.
- `solar_points.json` {cols [lat, lon, plant], rows}: point overview for zoom 6 to 10. `subs.json` {cols [lat, lon, kv,
  name], rows}: the substations the farm screening uses. `cities.json` {cols [name, lat, lon, kind, d, osm_panels,
  osm_plants], rows}.
- `places/index.json` (states, districts, cities, towns; norm and shard rules) and `places/<nnn>.json` (512 shards of
  suburbs, villages, neighbourhoods and hamlets by FNV-1a hash of each word's first 3 characters).
- `review.json`: validation sample ids (R001-R100, F01-F60), label vocabularies, correction columns and range (lat 6-38,
  lon 68-98), hidden-roof columns, reasons and rows.

## Status (2026-12-17)

- **Built for all of India.** Every step ran nationally; `app/data` and `site/data` were last built at 19:54
  (788 districts, 36 States/UTs, all complete). `site/data` is 177 MB: 372 tiles (371 heavy files, 285 solar files),
  512 place shards.
- **Tests:** `.venv/bin/python -m pytest -q` → 383 passed (20:00, on the final build; `data/processed/final_pytest.log`).
  `tools/check_site.py` → 123 ok, 0 failed, 0 skipped (about 20:01, on the final build;
  `data/processed/final_check_site.log`).
- **Odisha regression:** footprints +0.007 %, same 326 solar features, 501 substations, 275 farm sites against 269,
  priority Spearman 0.857 against the Odisha site (0.96 on the pilot); details in `DATA.md` section 5.
- **After the build** (no data changed): `requirements.txt` is the model's runtime (`app/`) and
  `requirements-pipeline.txt` the pipeline and tests, pinned to the installed versions (with `osmium`); the small
  provenance files (manifests, `.sha256`/`.md5`, the VIDA file lists, `data/processed/osm/manifest.json`) are no longer
  git-ignored; `docs/input_sha256.txt` also lists the 46 other-partition footprint files, the WorldCover manual and the
  VIDA README; `src/fetch_data.py` runs the validation steps (`sample_roofs`, `sample_farms`, `validation_report`)
  between `export_listed_roofs` and `build_site`.
- **Open:** review the Kurung Kumey trim and the Arunachal repairs; label the validation samples; the Polavaram and
  Rajasthan crosswalk sources; Esri imagery terms; the rest in `DATA.md` section 8.
- Not committed or pushed.

## Conventions
- Run from the repo root with `.venv/bin/python`. Every script prints what it did and is idempotent (resumes from parts).
- Provenance for every new input in `DATA.md` (URL, licence read from the primary source, access date, SHA-256 or
  key/size/ETag/Last-Modified).
- No Odisha leftovers in code or text ("Odisha", "30 districts", Odisha bounds, IN-OD) except in history notes, the
  Odisha regression check, the Odisha-only example document and the source-code link.
- Tests: `.venv/bin/python -m pytest -q`; Node: `node tests/site_parity.mjs`, `tests/site_district.mjs`,
  `tests/site_custom_area.mjs`; browser: `.venv/bin/python tools/check_site.py SHOT_DIR`.
