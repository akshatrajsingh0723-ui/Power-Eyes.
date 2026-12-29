# Data provenance and licence log

Rule: a dataset is used only if it has a row here with source, licence read from the primary source, access date,
and a size or SHA-256 check (for files read in place over HTTP: object key, byte size, ETag and Last-Modified). Free data
only. Nothing is simulated. Third-party data is labelled as such wherever it appears.

Last updated **2026-12-17**, for the India build of that day (`app/data` and `site/data` built 2026-12-17 19:54; tests
383 passed at 20:00; browser check 123 passed at about 20:01). Every number below was read from the build files
(`app/data/meta.json`, `app/data/farm_meta.json`, `app/data/farm_ownership_meta.json`, `site/data/meta.json`, `site/data/states.json`, `site/data/tiles/index.json`,
`data/processed/osm/manifest.json`, `data/raw/*/manifest.json`, `data/raw/buildings/vida_*_files.json`,
`data/corrections/*.csv`, `data/processed/adoption_meta.json`). Where a number comes from an agent's run report and
cannot be re-read from a file, it is marked "(run report)".

Inputs saved locally are too large for git. Their SHA-256, byte size and path are in `docs/input_sha256.txt`
(`python src/hash_inputs.py`; add `--verify` to re-hash about 9 GB). URL, bytes, SHA-256 and access date are in the
`manifest.json` of `data/raw/boundaries`, `nasa_power`, `adoption/solentra`, `worldcover`, `dem` and `buildings`; for the
OSM extract in `data/processed/osm/manifest.json` → `extract`; for the annexure in `meta.json` → `official` (plus its
`.sha256`); for the evidence documents in `src/farm_sources.py` and `farm_meta.json` → `evidence`. Building footprints are
not saved: each file read in place is listed with key, byte size, ETag and Last-Modified in
`data/raw/buildings/vida_ind_files.json` and `vida_neighbour_files.json` (and in `docs/input_sha256.txt`). These small
provenance files are not git-ignored (the manifests, the `.sha256` and `.md5` files, the two VIDA lists and
`data/processed/osm/manifest.json`: 1,305 files, 756,359 bytes); the data they describe are.

Rebuild everything with `python src/fetch_data.py` (see README; the evidence documents are checked by a separate
command, listed there). The method and the file contracts are in `docs/INDIA_PLAN.md`. Counts of
installations and applications use Indian digit grouping (62,44,933); other counts use international grouping.

**History.** This map extends the Odisha Solar Map (github.com/akshatrajsingh0723-ui/Odisha-Solar-, Odisha Energy
Innovathon 2027) from the 30 districts of Odisha to the 788 districts of India, with the same method. The Odisha log (its
Overpass snapshots, the 16 VIDA files downloaded whole, the DataMeet district boundaries, the home-solar pack, the Census
roof table, the OREDA PDF and device A/B/C checks) is kept in git: `git show edd05b6:DATA.md`. No Odisha-only data
file is used by this build (the Odisha RE Policy is kept only as a marked example document, section 1); the Odisha
regression check (below) compares against the Odisha site of commit `edd05b6`.

## 1. Inputs

| Dataset | What we hold | Licence (primary source, when read) | Verification |
|---|---|---|---|
| **OpenStreetMap, Geofabrik India extract** `india-261215.osm.pbf`, `https://download.geofabrik.de/asia/india/india-261215.osm.pbf` (MD5 published at the same URL + `.md5`). OSM data up to **2026-12-15T21:21:14Z** (replication timestamp in the file header). Read with pyosmium by `src/build_boundaries.py` and `src/osm_extract.py`; Overpass is not used. | `data/raw/osm/india-261215.osm.pbf`, 1,723,878,705 bytes, downloaded 2026-12-17, with Geofabrik's `.md5` and our `.sha256`. Every OSM layer of the build comes from this one file (layer table below). | **ODbL 1.0**, © OpenStreetMap contributors. Geofabrik's India page says "Data processed by Geofabrik GmbH and created by OpenStreetMap Contributors \| License: ODbL 1.0" (read 2026-12-17). openstreetmap.org/copyright: saved copy of 2026-12-04 (SHA-256 `befaa25d123c858f…`), not re-read for India. | MD5 `f3ccb8e6682aa976afc92f272b285ee3` = Geofabrik's published `.md5`. SHA-256 `d3b9df87bda770e4c3e8b8555724fecd095e606406349785984fdc04dd079460`. HTTP ETag `"66c04d31-662b510b1627d"`, Last-Modified Wed, 16 Dec 2026 00:07:48 GMT (checked 2026-12-17). All in `data/processed/osm/manifest.json` → `extract`. |
| **National outline** (drawing and dimming only): DataMeet Census-2011 districts, `https://raw.githubusercontent.com/datameet/maps/master/Districts/Census_2011/2011_Dist.{shp,shx,dbf,prj}` (used by `src/fetch_data.py` step `raw` and `src/build_boundaries.py`) | `data/raw/boundaries/2011_Dist.*` (641 districts) with `.sha256` files and `manifest.json`. Derived: `data/processed/india_outline.geojson`, the union of the 641 districts with interior slivers removed: 618 polygons, 3,271,853 km² (geodesic). Also used as evidence (overlap shares) in the adoption crosswalk. Not used for any number. | **CC BY 4.0**: "Unless explicitly stated, all datasets in this repository is shared under CC BY 4.0" (README of github.com/datameet/maps, read 2026-12-17; the repository's MIT LICENSE covers code). | Accessed 2026-12-17. SHA-256: shp `3636e627a519f67b4615b6a97df48c2b279e8c7b2566d3bfbc3eda1d06e33206` (10,220,732 B), shx `12b6028dfac9e3f20686b3d0a44f9d3989acfdb3f3cda853881d1cf2d8579eab` (5,228 B), dbf `2c7b03578fdf41a4c4e29941a564fa90bf0b0e4f865f5e54481ef7ac8494eb7d` (54,678 B), prj `a02a27b1d1982c8516d83398e85a3c8b1aef1713c13ef4d84d7bde17430c07c4` (145 B). |
| **Building footprints, country partition**: Google-Microsoft Open Buildings, combined by VIDA (Google V3 + Microsoft GlobalMLBuildingFootprints 2024-05-28), GeoParquet partitioned by CGAZ country and S2 cell. Bucket `https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop`, prefix `vida/google-microsoft-open-buildings/geoparquet/by_country_s2/country_iso=IND/` (used by `src/vida_stream.py`) | **Nothing saved**: 198 files (67,688,082,957 bytes, all Last-Modified 2024-09-03) read in place with HTTP range requests, only the columns `bf_source`, `confidence`, `area_in_meters`, `bbox` (26,064,521,504 bytes fetched, 38.5 %). 526,778,989 rows read; **526,738,550** have their bbox centre inside an OSM district; the other 40,439 are not counted (for example those in the Gir Wildlife Sanctuary, which is in no OSM district). Listed 2026-12-17T06:23:51Z. | **ODbL v1.0**: VIDA README on source.coop, saved as `data/raw/buildings/vida_README.md` (7,780 B, ETag `0874b26ed193b33be421bb6ef1b8c22d`, Last-Modified Thu, 29 Jan 2026, SHA-256 `a898edb8d3117845cec05677a5011f0ead4f98d7979fe6efba387091190f68fe`, read 2026-12-17). | Key, byte size, ETag, Last-Modified, rows read, rows in districts and bytes fetched for every file in `data/raw/buildings/vida_ind_files.json` (also listed in `docs/input_sha256.txt`). Every range response is checked for HTTP 206, Content-Range and length, and pinned to the listed ETag (If-Match); each file's row count equals its footer. |
| **Building footprints filed under other partitions** (same dataset). Same bucket, prefixes `.../by_country_s2/country_iso=<ISO>/` (`src/vida_stream.py list-neighbours` / `run`) | Nothing saved except per-file aggregates and the in-district rows' boxes (`parts/*.rows.parquet`, for the duplicate check). The 46 non-IND files (31 partitions, 24,603,280,908 bytes whole) whose S2 cell, grown by 0.02°, meets an OSM district of India, chosen by the same rule as the IND files from a listing of 1,199 objects (2026-12-17T11:30:54Z). Only row groups whose bbox statistics meet a district were read (343,395,058 bytes fetched; 23 files gave a footer only). **25,491 footprints** have a bbox centre in an Indian district: BGD 20,232, None 3,599, NPL 919, CHN 436, PAK 192, BTN 105, MMR 7, LKA 1. They add footprints to 61 districts (largest: Murshidabad 15,863). **The 3,599 from `country_iso=None` are VIDA v1.1 data**: the 2 files of that partition are Last-Modified 2023-10-09, have the older schema without `bbox` (centres taken from the WKB geometry bounds), and hold 3,319 Google and 280 Microsoft footprints, the Microsoft ones from the release before 2024-05-28. All other files are Last-Modified 2024-09-03 (v2.0). | **ODbL v1.0** (same README) | Key, byte size, ETag, Last-Modified, row groups read, rows read and rows in districts per file in `data/raw/buildings/vida_neighbour_files.json`. `src/vida_stream.py crosscheck` (2026-12-17T11:36:13Z, `data/processed/rooftop/neighbour_crosscheck.json`): 0 identical boxes against 1,546,652 IND rows (44 IND files) in the same areas, none shared between partitions; 12 centres lie inside an IND footprint's box (overlap, not duplication). The v1.1 footprints' boxes were also checked against the 32 v2.0 files that could hold them: 0 identical, 0 overlapping (run report). Also listed in `docs/input_sha256.txt`. |
| **Solar resource**: NASA POWER climatology API v2.10.2, `https://power.larc.nasa.gov/api/temporal/climatology/point?parameters=ALLSKY_SFC_SW_DWN,T2M&community=RE&longitude=<lon>&latitude=<lat>&format=JSON` (used by `src/fetch_nasa_power.py`) | `data/raw/nasa_power/lgd_<code>.json` or `osm_<relation id>.json`: **788 points**, one representative point inside each OSM district, 886,394 bytes, with a `.sha256` per file and `manifest.json` (URL, bytes, SHA-256, API version, access date 2026-12-17). Annual and July GHI and annual T2M, climatology January 2001 to December 2025, in `data/processed/nasa_power_districts.csv` (SHA-256 `3b87f9e9d25c2a17…`). GHI 3.48 to 5.77 kWh/m²/day (median 5.00; lowest Shi Yomi, Siang and Upper Subansiri, which share one value; highest Jodhpur). | No licence statement on the POWER referencing page (https://power.larc.nasa.gov/docs/referencing/, read 2026-12-17). It asks for an acknowledgement (text in the attribution block), the service name, version and access date, a reference to publications, and "notification if POWER data is transmitted to other researchers" (open item). | Raw JSON saved as the API returned it; fill values (-999) refused; all 788 report API v2.10.2. |
| **Official adoption (state)**: Lok Sabha Unstarred Question 1698, answered 29-07-2026, Annexure (MNRE), `https://sansad.in/getFile/lsapps/loksabhaquestions/annex/188/AU1698_2rIKl9.pdf` (used by `src/fetch_adoption.py`) | `data/raw/adoption/LokSabha_AU1698_2026-07-29_annexure.pdf` (222,095 B, + `.sha256`), parsed to `data/processed/adoption_official_states.csv`: all **36 States/UTs, as on 27-07-2026**. Total **40,45,298 installations; 48,80,796 households; Rs 27,343.88 cr CFA**. Largest Gujarat 7,66,278; smallest Arunachal Pradesh 1. | Parliament public record | SHA-256 `618fcbe74a7b2ddcbd2190bca30eb02c84bcdfd19f5f932ce3959135da1551ce`, pinned since the Odisha map (file first committed 2026-12-03; download date not logged) and re-verified 2026-12-17. The 36 rows add up to the printed Total and to the totals in the answer text (script and `tests/test_adoption.py`). |
| **District adoption**: Solentra PM Surya Ghar tracker, **THIRD-PARTY** (states it reads the public dashboard of pmsuryaghar.gov.in every morning; not affiliated with MNRE). Pages `https://solentra.in/pm-surya-ghar/<slug>.html` for the 36 States/UTs, plus `compare-states.html` and `compare-districts.html` (used by `src/fetch_adoption.py`) | **38 pages saved 2026-12-17** (4,493,554 bytes). Every page says it was read from the portal on **16 Dec 2026**; "last updated" is 13 Dec for Arunachal Pradesh, 14 Dec for Sikkim, 16 Dec for the others. **The HTML is not redistributed** (git-ignored; no licence stated; publisher branding): only `.html.sha256` per page and `data/raw/adoption/solentra/manifest.json` (URL, bytes, SHA-256, access date; ETag and Last-Modified were not recorded because the pages were saved outside the script). Extracted and kept: `solentra_<slug>_districts_2026-12-17_raw.csv` (34 district tables; Chandigarh and Lakshadweep are one district each and have a state figure only), `solentra_<slug>_daily_2026-12-17_raw.csv` (36, 108 daily readings each, 30-08-2026 to 16-12-2026), `solentra_compare-districts_2026-12-17_raw.csv` (766 districts with **unrounded** kW and rupees, used for capacity and subsidy). `compare-states.html` is saved and hashed, not parsed. Headlines total **62,44,933 installs, 92,34,119 applications**, 21,457.4 MW (rounded headlines; 21,445.3 MW from the unrounded district values). | No licence stated (pages read 2026-12-17); used as a labelled third-party source, factual figures cited with source | SHA-256 of each page in its `.sha256` file (e.g. odisha `8a317861e8f39e39e776116f817ecc6cbcf2468b1ac1dc33ec3f0135ba4b6202`, compare-districts `59ebe07a23422ba46d487359c57fe606265b5cb83d77c882b0304129c7abb78a`). In all 34 district tables the rows add up exactly to the headline for installs and applications, and within display rounding for MW and crore; all 766 rows agree with compare-districts (0 mismatches). Status `ok` for all 36 in `data/processed/adoption_tracker_states.csv` (Chandigarh and Lakshadweep: "ok (single district: state level only)"). |
| **District crosswalk evidence** (tracker district → OSM district): Wikipedia "List of districts of <State>" and district pages cited by permanent revision link (`index.php?title=…&oldid=…`); news reports cited by URL (Hindustan Times Rajasthan 31-12-2024, read only through a search summary; The Pioneer 28-04-2026; newsonair.gov.in 27-04-2026; Free Press Journal 02-07-2025); DataMeet Census-2011 polygons for overlap shares | `data/corrections/district_crosswalk.csv`: 766 rows, one per tracker row: 657 `same`, 63 `spelling`, 7 `renamed`, 7 `merged_into`, 32 `parent_of`, 0 `unmatched`. Every non-exact row has its evidence. 1 row marked UNVERIFIED (Polavaram, below). No third-party text stored apart from short attributed quotations. | Wikipedia text CC BY-SA 4.0 (used only as cited facts); news articles are their publishers' copyright (cited, not copied); DataMeet CC BY 4.0 | Accessed 2026-12-17. SHA-256 of the file `e8fb382a0e9ca1b007719e29cd1bda89eb29c09ba9056e3a175cfad7bdcd5787`. `src/clean_adoption.py` validates it on every run: each tracker row once, every named district exists in the same state, `same` rows really equal under `norm_name`, evidence present, no district in two groups. |
| **Land cover**: ESA WorldCover 10 m 2021 v200 (doi:10.5281/zenodo.7254221), `https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/` (used by `src/fetch_worldcover.py`, `src/process_farm_sites.py`) | **66 tiles** of 3°×3° (`data/raw/worldcover/`, 5,244,177,451 bytes): every tile meeting the national outline united with the 36 OSM state polygons, buffered 0.02°. N09E069 and N12E069 are not in the bucket (sea). 65 tiles saved by a bootstrap download on 2026-12-17 in the fetch script's format, N06E090 by `src/fetch_worldcover.py` the same day (inside the OSM Andaman and Nicobar polygon, outside the Census outline). 63 of the 66 are used by some state's grid (`farm_meta.json` → `sources.worldcover.tiles`). Product User Manual v2.0 saved alongside. Used only as per-cell class counts on each state's 100 m equal-area grid. | **CC BY 4.0**. PUM v2.0 p.19 s.5.1: "The WorldCover product is provided free of charge, without restriction of use" (hashed PUM of 2026-12-04, quote machine-checked by `src/farm_sources.py`; the copy downloaded 2026-12-17 has the same SHA-256 `4301a3d95260d88b…`). Data products must cite the dataset. | Byte count of every tile matched S3 `Content-Length`; SHA-256 per tile in `.sha256` files, `manifest.json` (URL, bytes, access date 2026-12-17) and `farm_meta.json`. Accuracy (PUM s.6): 76.7 ± 0.5 % globally, 82.1 ± 1.0 % for Asia; no India figure. |
| **Elevation**: Copernicus DEM GLO-90, `COG_30` tiles, `https://copernicus-dem-90m.s3.eu-central-1.amazonaws.com/` (AWS Open Data, 2021 release; used by `src/fetch_dem.py`, `src/process_farm_sites.py`) | **395 tiles** of 1°×1° (`data/raw/dem/`, 1,781,568,957 bytes), every tile meeting the same area buffered 0.05°; 10 more tiles of that area are not in the bucket (sea; `manifest.json` → `_not_in_bucket`). All saved 2026-12-17. 379 are used by some state's grid. Used only for slope on each state's 100 m grid (virtual mosaic on the tiles' own lattice, bilinear). | **Licence for COP-DEM-GLO-90-F Global 90m Full, Free & Open** (ESA, in the CCM data access licence issued 21/02/2025, pp.19-21; hashed copy of 2026-12-04, `bb4a01dcd7f61ace…`, not re-read for India). Art. 4 allows reproduction, distribution, communication to the public and adaptation; Art. 5 free of charge; the Art. 6(b) notice and Art. 6(c) disclaimer are required (attribution block). The `INFO/eula_F.pdf` inside each AWS tile folder is the GLO-30-R / EEA-10-R licence, not the GLO-90 one (recorded mismatch). | Byte counts matched S3; SHA-256 per tile in `.sha256` files, `manifest.json` (access date 2026-12-17) and `farm_meta.json` → `sources.dem.tiles`. A Digital Surface Model: slope near tree lines and villages is the slope of canopy or roofs. |

### OpenStreetMap layers (all from the extract above)

Filters are those of the Overpass scripts the Odisha map used (`src/osm_extract.py` docstring). Counts are rows in
`data/processed/osm/manifest.json` after keeping only features in the 36 States/UTs. Licence of every layer: ODbL 1.0.

| Layer (file) | OSM filter | Rows | Used for |
|---|---|---:|---|
| Districts and states (`data/processed/districts.parquet`, `states.parquet`; `src/build_boundaries.py`) | `boundary=administrative`, `admin_level=5` (districts) inside the `admin_level=4` relation with the state's ISO 3166-2 code | 788 districts in 36 States/UTs (779 with `ref:LGD:district`, all unique); 36 states | Analysis units of the whole map. No LGD code: Kushavati (Goa), Gurgaon (Haryana) and the 7 districts of Ladakh. Decisions in `data/corrections/district_boundary_decisions.csv` (91 rows: 85 foreign relations cut off by the extract dropped, 5 ring repairs, 1 trim; section 4). |
| Solar (`osm/solar.parquet` → `app/data/osm_solar.csv`, `osm_solar_geom.geojson`; `src/solar_positions.py`) | `power=generator` + `generator:source=solar`; `power=plant` + `plant:source=solar` | 25,704 (22,310 generators, 3,394 plants; 24,766 with an outline). 2,165 tagged `location=roof` or `rooftop`. Plants grouped into 2,672 sites (outlines < 150 m apart). All inside a district (467 districts, 33 States/UTs). | Map layer; "solar mapped" flag on roofs; distance to existing plants in the farm screening. Points lie inside their outline (shapely `representative_point`); 938 node features keep their node position. Hand corrections: `data/corrections/solar_corrections.csv` (header only, no correction yet). |
| Substations (`osm/substations.parquet` → `site/data/subs.json`) | `power=substation` | 17,172 (9,492 with a voltage) | Farm distances and the map layer. **16,677 used**: 249 `substation=traction`, 241 `industrial` and 1 zero-voltage feature (the Chandrapur HVDC earth electrode, section 4) left out; a point mapped twice counts once at its highest voltage (4 such points). |
| Power lines (`osm/lines.parquet`) | `power=line` ways | 46,050 | Farm screening: distance to the nearest line (densified every 50 m). |
| Protected areas (`osm/protected.parquet`) | `boundary=protected_area`, `leisure=nature_reserve` | 910 | Farm screening flag (`in_protected`). WDPA is not used (its licence forbids this use). |
| Water (`osm/water.parquet`) | `natural=water`, `landuse=reservoir` | 329,123 | A farm cell whose centre lies in water is never eligible. |
| Places (`osm/places.parquet` → `site/data/places/`, `cities.json`) | `place` = city, town, suburb, village, hamlet, neighbourhood, with a `name` | 298,498 (501 cities, 4,137 towns, 7,082 suburbs, 177,860 villages, 96,749 hamlets, 12,169 neighbourhoods) | Place search and city hover only; no number comes from it. Names: `name`, `name:en`, names in the scheduled Indian languages, `alt_name`, `old_name`. 8 places, all in Gujarat (whose only gap is the Gir sanctuary), have no district and are left out of the search; near-duplicates (same normalised name, kind and district within about 100 m) are listed once (`src/build_places.py`), so the search holds 4,135 towns, 7,079 suburbs, 177,813 villages, 12,144 neighbourhoods and 96,707 hamlets. |
| Ownership tags (`osm/ownership.parquet` → `app/data/farm_ownership.csv`) | ways and relations with `ownership=*`; `access=private` + `landuse=*`; ways with `access=private` + `leisure`, `amenity` or `man_made` | 6,478 (6,407 classed private, 59 public) | Labels candidate farm sites; private land is never dropped, nothing is inferred from land cover. |

### Evidence documents behind defaults and benchmarks (not data; cited facts only; none redistributed)

Saved in `data/raw/docs/` on 2026-12-04 for the Odisha map's farm layer and copied into this build after their SHA-256
matched; not re-downloaded. Full hashes, URLs and machine-checked quotes: `src/farm_sources.py` and `farm_meta.json` →
`evidence`. The 16 files had no `.sha256` saved at download, so `src/hash_inputs.py` hashes them each time it writes
`docs/input_sha256.txt`; in the copy written 2026-12-17 15:35 UTC all 16 hashes match those in `farm_meta.json`.

| Document | Used for | SHA-256 (first 16) |
|---|---|---|
| MNRE, PM-KUSUM comprehensive guidelines, Order 17.01.2024 (apipmk.mnre.gov.in docid 115) | Component A "Decentralized Ground/ Stilt Mounted" plants "by farmers on their land", 0.5-2 MW; "preferably installed within five km radius of the sub-stations" (the 5 km default); "around 4-5 acres" per MW (s.6.4.2) | `0993f5b01b355958` |
| MNRE, PM-KUSUM guidelines, OM 22.07.2019 (pmkusum.mnre.gov.in) | agricultural land "in stilt fashion" only: the `open+crop` label | `bfb90a7e328bbba1` |
| MNRE OMs of 28.03.2026 and 25.11.2026 (scanned; docid 199, 215) | no PM-KUSUM completion beyond 31.03.2027; scheme to be subsumed under PM KUSUM 2.0 (a proposal) | `2fd3685d37a898f9`, `be0e13617840467e` |
| PIB release 1941142, 20 Jul 2023 (MNRE Lok Sabha reply) | "an average of four acres of land is required to set up 1 MW capacity": `ha_per_mw` = 1.62 | `453ce4e45df058fd` |
| MNRE Solar Park scheme, 12 Dec 2014 | "at least 5 Acres per MW" (parks of 500 MW and above): upper end of the `ha_per_mw` range, 2.02 ha/MW | `b92e9265cfaa0614` |
| NREL/TP-6A20-87843 (2024), Table 4 | slope exclusion > 5 % (Limited), > 10 % (Reference): `max_slope_pct` = 5 | `bbc635b3c6f1fb93` |
| NREL/TP-6A20-51946 (2012) | ≥ 3 % excluded for rural utility PV | `37c00312660e4b8a` |
| IRENA (2021), Mauritania zoning | PV slope "below 11%" | `b3ecfa7af2b57c7c` |
| NISE (2025), *Solar PV Potential of India (Ground Mounted)*, Table 5 (PDF pp.59-60) | slope ≤ 10° (17.6 %), < 5° ideal; substations within 10 km; total and feasible wasteland (km²) and GWp for 35 States/UTs (Lakshadweep not covered), each row a machine-checked quote (`farm_sources.NISE_TABLE5`), stored per state in `farm_meta.json` → `states_stats.<code>.nise_2025_benchmark`. In these rows feasible wasteland is at most about 10 % of a state's wasteland (largest 10.13 %, Chandigarh), and GWp use shadow-free row spacing (about 0.8 ha/MWp, derived), so compare areas, not MW. Sum of the 35 rows: 27,571 km² feasible; the default screening passes 25,743 km² (Rajasthan 9,960 km² against NISE's 7,693). All rights reserved: cite only. | `45dc6eeeeeccec07` |
| ESA WorldCover PUM v2.0 | licence, citation, accuracy, "grassland may contain uncultivated cropland", mines counted as bare | `4301a3d95260d88b` |
| Copernicus CCM licence (issued 21/02/2025) with GLO-90-F licence; DEM Product Handbook v6.1 | Art. 4-7 terms, notice, disclaimer; "Digital Surface Model" | `bb4a01dcd7f61ace`, `344f7fb07628a2f8` |
| OSM copyright page; FOSSGIS usage policy (overpass-api.de) | ODbL share-alike; "Mass downloading of data is prohibited": why every OSM layer comes from one dated Geofabrik extract | `befaa25d123c858f`, `3f5f1a11393289f5` |
| **Example (Odisha only):** Odisha RE Policy 2022, Gazette Extraordinary No. 3354 (30 Nov 2022) | kept only as an example of a state policy (government land-bank route, RE land deemed converted, parks ≥ 25 MW); **not an India rule** | `2ddcfdd1c4900a53` |

## 2. Derived files

Each derived file keeps the licence of what it is derived from. File-by-file licences for `app/data` and `site/data`:
`DATA-LICENCES.md`.

| File(s) | What it holds | Licence | Checks |
|---|---|---|---|
| **Rooftop inputs** (`src/vida_stream.py`): `app/data/building_bins.csv` (district × area bin × confidence bin × source → count, m²), `rooftop_grid.parquet` (0.01° national grid, `cell_id = iy*10000 + ix` from 68° E, 6° N; cell × district × area class × confidence class → count, m²), `rooftop_cell_all.parquet` (all footprints per cell and district), `big_roofs.csv` (the 300 largest roofs ≥ 500 m² per district, with `state`) | Point rule: bbox centre inside a district of `districts.parquet` (shapely `within`; a point exactly on a border is in no district). **526,764,041 footprints** in 788 districts (all complete: every file meeting a district done), 511,050,202 Google and 15,713,839 Microsoft. 32,337,102 grid rows in 2,232,926 cells; 2,410,014 cell-district rows; **213,626 large roofs** (208,146 Google, 5,480 Microsoft). Constants and totals in `app/data/meta.json` → `rooftop_grid`, `buildings.footprint_pass`; completeness in `data/processed/rooftop/district_complete.csv`. | **ODbL v1.0** (derived database) | `tests/test_vida_stream.py`: per district, grid sums equal the bins for three filter settings; per-cell counts equal the bins; the fast point-in-district test equals shapely `within` (also on 1,235,255 points incl. all 78,419 Odisha boundary vertices: 0 differences, run report). Given the Census-2011 Odisha polygons, the pipeline reproduces the Odisha app files of `edd05b6` exactly (16,705,304 footprints; 1,153 bin rows, 1,437,568 grid rows, 8,809 large roofs identical; run report). |
| **Listed large roofs**: `app/data/big_roofs_listed.csv` (`src/export_listed_roofs.py`) | The lines of `big_roofs.csv` the model lists with default settings, copied byte for byte: **188,082 of 213,626** (1,675 below the confidence threshold; 23,869 removed by the greenhouse / farm-shed shape rule; 0 hidden by hand). | **ODbL v1.0** | `tests/test_roof_filter.py` rebuilds it and compares bytes; every row's state matches its district. |
| **Hand-hidden roofs**: `app/data/roof_exclusions.csv` | Header only: no roof hidden for India yet. A person adds rows from the website after checking a roof on imagery (reason, checker, imagery, date). | Team's own work, released with the footprints under ODbL | `app/model.py::read_roof_exclusions`; stale rows caught by `tests/test_roof_filter.py`. |
| **Outlines** (`src/build_app_data.py`): `app/data/districts.geojson` (788, `district`, `state`), `states.geojson` (36, `state`, `code`), `india.geojson` (outline, drawing only); copied to `site/data` | Districts: `districts.parquet` (SHA-256 `f492aa383498b8b8…`) simplified as one polygon coverage (shapely `coverage_simplify`, 0.01°, after `coverage_clean`), all borders snap-rounded together to the 1e-4° grid, rings counterclockwise (RFC 7946). 101,711 vertices, 1,909,288 B. 23 islets smaller than the grid dropped; largest area change from snapping 0.09 %. States: union of each state's simplified districts (491,903 B). Outline: `india_outline.geojson` (SHA-256 `e2c46cfb575ee890…`), Douglas-Peucker 0.01° (131,340 B). | Districts and states **ODbL v1.0**; outline **CC BY 4.0** (DataMeet, modified) | `meta.json` → `boundaries`. `tests/test_site_analysis.py`: valid polygons, no overlaps, no sliver gaps narrower than 2e-4°, rings counterclockwise, area within 5 % of the full-resolution area for districts over 100 km² (largest error 2.9 %, Jiribam; run report). Every district is found at a point inside it. |
| **District areas, solar resource**: `app/data/district_areas.csv` (Albers equal-area of the full-resolution polygon), `solar_resource.csv` (copy of `nasa_power_districts.csv`) | 788 rows each | Areas ODbL v1.0; solar resource NASA POWER terms | Keys equal `india_common.unique_district_keys` (`tests/test_model.py`). |
| **Adoption**: `app/data/adoption.csv`, `tracker_daily.csv`, `adoption_units.csv` (`src/clean_adoption.py`; the units file is a byte copy of `data/processed/adoption_units.csv`) | **THIRD-PARTY** (tracker). `adoption.csv`: 788 rows; 707 districts listed alone, 51 in 18 adoption units (`unit` column, numbers empty on the district row), 30 not on the tracker. Listed districts hold 59,17,709 installs and the units 3,27,224: together exactly the 62,44,933 of the 36 headlines. `tracker_daily.csv`: 3,888 rows (36 × 108). `adoption_units.csv`: 18 units, SHA-256 `9ffe528918abc55cdb14c79bf50eedfbe980ad33dcd2a5d45f843560080813fe`. Capacity and subsidy are the unrounded compare-districts values. | No licence stated; labelled third-party everywhere | `tests/test_adoption.py` (sums preserved per state, no district twice, crosswalk validation, lag screen); `build_app_data.py` stops if `adoption.csv` and the units file disagree. |
| **Model metadata**: `app/data/meta.json` (`src/build_app_data.py`) | Official per state (annexure rows), tracker per state (third-party headline, URL, read date, snapshot SHA-256, listed / unit split), ranking units, reconciliation (section 5), grid constants, footprint-pass totals, OSM manifest, boundary method, input hashes and per-state completeness (all 36 complete). 102,504 B. | Each fact keeps its source's terms | `tests/test_model.py`: listed installs + units = tracker state total; official scaling per state. |
| **Solar farm screening**: `app/data/farm_patches.parquet` + `farm_meta.json` (`src/process_farm_sites.py`, `src/build_farm_data.py`) | Same method and thresholds as the Odisha map; each state on its own 100 m equal-area grid; 2,450,329 patches ≥ 1 ha in the pipeline table, **350,670 ≥ 20 ha** in the file (163,984 `open`, 186,686 `open+crop`, agrivoltaic, stilt only). Written as Parquet (25,531,893 B) because the CSV would pass the 50 MB limit. **7,827 sites pass the default screening: 2,574,252.6 ha, 1,589,044.8 MW** (a separate metric, never added to rooftop MW). `patch_id` = state number × 10,000,000 + rank. `farm_meta.json` (1,417,115 B) holds every threshold, the floor table (1-100 ha), per-state statistics (grid, land cover, runtime, memory, NISE benchmark), source hashes, the evidence and the 16,677 national substations. | **ODbL v1.0** for the file (patches shaped and flagged with OSM data), containing adapted ESA WorldCover data (CC BY 4.0, attribution kept) and Copernicus DEM slope (notice and disclaimer kept). Our reading, not legal advice: CC BY 4.0 s.3(a)(4) lets adapted material carry another licence that does not stop recipients complying with CC BY; OSMF has not ruled on this combination. | `tests/test_farms.py`: the India patch table equals the Odisha implementation of `edd05b6` on synthetic grids (a deliberate mutation made it fail, run report); contract columns; ids in state ranges; floor row = written file. On the original Odisha inputs the port reproduced the shipped 182,748 pipeline patches column for column (run report). |
| **Farm site outlines**: `app/data/farm_outlines.json` (`src/farm_outlines.py`) | The exact shape (the patch's own 100 m cells, from `data/processed/farm/<STATE>/cells_open.parquet`; nothing re-read) of every site passing the default screening: **7,827 targets, 7,827 outlined, 0 without** (the Odisha site had 48 of 269 without). 23,993,702 B. | As `farm_patches` | Every corner within the coordinate rounding of a grid node; on those nodes the area equals `footprint_ha` exactly; drawn area within the 5-decimal rounding (largest 0.585 ha, run report); inside the patch box (`tests/test_farm_outlines.py`). |
| **Land ownership evidence**: `app/data/farm_ownership.csv` + `farm_ownership_meta.json` (`src/farm_ownership.py`) | Share of each of the 7,827 sites under OSM private / public tags, with OSM ids. **12 sites touch private-tagged areas, 0 public**: "not known" is the normal case and does not mean unowned or government. A share above 0 that would round to 0 is written as 0.1 % (an upper bound). | **ODbL v1.0** | SHA-256 of the extract and of `ownership.parquet` (`dbcca28884c12a39…`) in the meta; `tests/test_farm_outlines.py`. |
| **Validation samples** (team's own work): `docs/validation/roof_sample.csv`, `farm_sample.csv`, `sample_meta.json`; summary `app/data/validation_summary.json` | Seed 2026 (numpy `RandomState`). **100 roofs** (R001-R100) from the 188,082 listed large roofs (before hand hides); **60 sites** (F01-F60) from the 7,827 that pass the default screening. Labelling status on 2026-12-17: **not started**. Imagery is only looked at; none is stored. | Team's own labels; the sample rows copy coordinates from ODbL files, so those columns stay ODbL | `tests/test_validation.py` redraws both samples from the seed and recomputes the summary. |
| **Website data**: `site/data/` (`src/build_site.py`, places by `src/build_places.py`) | Derived from `app/data` with the default assumptions; publishes no new data. 177,434,027 bytes in all: 372 one-degree tiles (371 heavy files, 125.1 MB: 2,117,153 cells, 188,082 roofs, 163,984 `open` patches; 285 solar files, 22.4 MB: 25,704 solar rows, 24,766 outlines), 512 place shards (25.0 MB), `subs.json` (16,677), `solar_points.json` (25,704), `cities.json` (501 cities, 4,135 towns, with OSM solar within 5 km), `districts.json`, `states.json`, `meta.json`, `review.json`, the three outlines. Before the first paint the page loads 2,585,673 B of JSON (about 0.74 MB gzipped). Coordinates: roofs 6 decimals, farms 5, solar 7, substations 5, places 4; cell roof areas rounded to whole m² (district totals come unrounded from the model). | As the sources (`DATA-LICENCES.md`) | `tests/test_site_parity.py` (17 tests): data fresh and rebuild byte-identical, every feature in the tile of its own point, nothing lost or doubled, browser analysis (Node) = Python analysis, start budget under 3 MB. |

## 3. Method decisions specific to India

**Districts are OpenStreetMap districts, not Census 2011.** The tracker reports today's districts (766 tracker rows);
the Census-2011 map has 641 districts and many were split or redrawn since (Telangana, Andhra Pradesh, Rajasthan,
Delhi, Ladakh, ...), so a 2011 map could take district adoption only by guessing. OSM has 788 current districts in the
36 States/UTs, 779 with the official LGD code. Using OSM lines moves some footprints between districts compared with the
Odisha map (Odisha regression below).

**The official outline is for drawing only.** The national outline drawn on the map, and used to dim what lies outside
India, is the union of the DataMeet Census-2011 districts, which follow the official Survey of India / Census depiction.
No number comes from it. Land inside it but outside every OSM district has no data, and the site says so; it is never
dimmed as "outside India". The About panel says the boundaries are used for analysis and are not an authoritative
depiction of India's borders.

**Ranking units.** The tracker counts some groups of OSM districts together. `src/clean_adoption.py` keeps each such group
as one adoption unit and never splits its numbers. The model ranks a unit as one: its size is the sum over its districts
(each district with its own GHI), its adoption numbers are the tracker's totals, and the fit, the coverage check, the
percentile ranks, the priority score, the national and state ranks and the tiers are all computed over **725 ranking
units** (707 districts on their own plus 18 units holding 51 districts). Each member district keeps its own potential and
shows the unit's adoption, score, ranks and tier with "counted together".

| Unit | OSM districts | Tracker rows | Installs (tracker, third-party) |
|---|---|---|---:|
| AP: Alluri Sitharama Raju | Alluri Sitharama Raju, Polavaram | Alluri Sitharama Raju | 15,020 |
| AS: Bajali + Barpeta | Bajali, Barpeta | Bajali, Barpeta | 20,563 |
| AS: Baksa + Tamulpur | Baksa, Tamulpur | Baksa, Tamulpur | 11,531 |
| DL: whole State/UT | Central Delhi, Central North Delhi, East Delhi, New Delhi, North Delhi, North East Delhi, North West Delhi, Old Delhi, Outer North Delhi, South Delhi, South East Delhi, South West Delhi, West Delhi | Central, Central North, East, New Delhi, North, North East, North West, Old Delhi, Outer North, Shahdara, South, South East, South West, West | 16,751 |
| GA: South Goa | Kushavati, South Goa | South Goa | 2,421 |
| GJ: Banas Kantha + Vav-Tharad | Banaskantha, Vav-Tharad | Banas Kantha, Vav-Tharad | 39,378 |
| LA: Kargil | Drass, Kargil, Sankoo, Zanskar | Kargil | 868 |
| LA: Leh Ladakh | Leh, Nubra, Sham | Leh Ladakh | 2,274 |
| MP: Chhindwara + Pandhurna | Chhindwara, Pandhurna | Chhindwara, Pandhurna | 3,066 |
| MP: Maihar + Satna | Maihar, Satna | Maihar, Satna | 3,049 |
| MP: Mauganj + Rewa | Mauganj, Rewa | Mauganj, Rewa | 4,294 |
| MN: Imphal East + Jiribam | Imphal East, Jiribam | Imphal East, Jiribam | 834 |
| MZ: Hnahthial + Lunglei | Hnahthial, Lunglei | Hnahthial, Lunglei | 117 |
| NL: Dimapur + Niuland | Dimapur, Niuland | Dimapur, Niuland | 473 |
| RJ: Ajmer + Dudu + Jaipur + Jaipur Gramin + Kekri + Tonk | Ajmer, Jaipur, Tonk | Ajmer, Dudu, Jaipur, Jaipur Gramin, Kekri, Tonk | 1,05,748 |
| RJ: Anoopgarh + Bikaner + Ganganagar | Bikaner, Sri Ganganagar | Anoopgarh, Bikaner, Ganganagar | 48,287 |
| RJ: Gangapurcity + Karauli + Sawai Madhopur | Karauli, Sawai Madhopur | Gangapurcity, Karauli, Sawai Madhopur | 4,495 |
| RJ: Jhunjhunu + Neem Ka Thana + Sikar | Jhunjhunu, Sikar | Jhunjhunu, Neem Ka Thana, Sikar | 48,055 |

**`LAG_SHARE` = 0.05 (an assumption, a curation rule).** The portal often keeps recording a newly carved district under
its parent. When the new district has less than 5 % of the pair's tracker installs **and** of its applications, the pair
becomes one unit. This applies to 9 pairs (third-party tracker of 16 Dec 2026; `lag_screen` re-checks them on every run and warns
when a pair no longer qualifies):

| State | Parent (tracker row) | New district | New district on the tracker (installs / applications) | Share of the pair (installs / applications) |
|---|---|---|---:|---:|
| AS | Barpeta | Bajali | 990 / 1,480 | 4.8 % / 4.9 % |
| AS | Baksa | Tamulpur | 298 / 526 | 2.6 % / 2.8 % |
| GJ | Banas Kantha | Vav-Tharad | 0 / 1 | 0.0 % / 0.0 % |
| MP | Rewa | Mauganj | 4 / 51 | 0.1 % / 0.9 % |
| MP | Chhindwara | Pandhurna | 82 / 197 | 2.7 % / 4.8 % |
| MP | Satna | Maihar | 90 / 161 | 3.0 % / 4.2 % |
| MN | Imphal East | Jiribam | 4 / 23 | 0.5 % / 1.7 % |
| MZ | Lunglei | Hnahthial | 1 / 1 | 0.9 % / 0.8 % |
| NL | Dimapur | Niuland | 1 / 2 | 0.2 % / 0.3 % |

| State | Parent | New district (kept separate) | Share of the pair (installs / applications) | Why kept |
|---|---|---|---:|---|
| MP | Tikamgarh | Niwari | 3.4 % / 5.4 % | applications at or above 5 % |
| AP | Prakasam | Markapuram | 6.4 % / 5.4 % | both at or above 5 % (borderline; the portal may not have re-coded older applications) |
| TS | Mahbubnagar | Narayanpet | 7.2 % / 8.1 % | both above 5 % |
| CG | Bilaspur | Gaurella Pendra Marwahi | 6.5 % / 11.3 % | both above 5 % |
| CG | Rajnandgaon | Mohla Manpur Ambagarh Chouki | 5.8 % / 17.1 % | both above 5 % |
| WB | Darjeeling | Kalimpong | 1.8 % / 23.8 % | applications far above 5 % |

Only pairs whose new district had under 10 % of its state's median were examined (run report), so other lagging
children may exist.

**Districts not on the tracker.** 30 OSM districts have no tracker row and no unit: **Arunachal Pradesh 18** (Anjaw,
Bichom, Dibang Valley, East Kameng, Kamle, Keyi Panyor, Kra Daadi, Kurung Kumey, Lepa Rada, Lohit, Longding, Lower
Subansiri, Pakke-Kessang, Shi Yomi, Siang, Tawang, Upper Siang, West Kameng), **Nagaland 7** (Longleng, Meluri, Noklak,
Phek, Shamator, Tseminyü, Zünheboto) and **Manipur 5** (Chandel, Kamjong, Noney, Pherzawl, Tamenglong). They keep their
rooftop and farm potential but have no adoption numbers, score or rank ("not listed by the tracker": unknown, not
zero). Whether the portal records their consumers under neighbouring districts cannot be checked.

**Farm patches end at state borders.** Each state is screened on its own grid in its own Albers projection, so memory
stays bounded; land that straddles a border becomes two patches. Distances to substations, lines and plants use the
national OSM layers, so a border patch sees its real nearest substation (in Odisha, 5,652 of 125,989 open patches take a
substation in another state; run report).

**One national patch floor of 20 ha** (an assumption, `farm_meta.json` → `floor`): the floor the Odisha site shipped,
chosen for the size of the website data, not from a siting rule. At 1 ha there would be 2,450,329 patches (379 MB of
CSV); at 20 ha 350,670. Patches below the floor hold 16.8 % of the `open` patch area. The pipeline table
(`data/processed/farm/patches_all.parquet`) keeps every patch ≥ 1 ha.

**National and within-state ranks.** The expected-installs baseline (log installs against log candidate roofs) is fitted
over every ranking unit not flagged for low footprint coverage: n = 682, slope 1.68, R² 0.38, leave-one-out median
error 198 %. Percentile ranks and the priority rank are national; each unit also gets its rank within its state.

**Tiers** are thirds of the national ranking (`tier_high_pct` = `tier_medium_pct` = 100/3, named assumptions, as the
Odisha map's thirds): 242 High, 241 Medium, 242 Low units. So a state's districts can all fall in one tier: all 23 West
Bengal units are High; Odisha has 0 High, 9 Medium, 21 Low.

**Coverage flag.** A unit whose footprints per km² are below 25 % of the national median over districts (166.97) is
flagged "verify coverage" and left out of the fit (`coverage_low_share`, an assumption). 74 districts are flagged; sparse
but real settlement (desert, high mountains, forest) is flagged too.

**"Official" adoption basis** scales each state's units by that state's official installs / tracker headline
(Arunachal Pradesh: 1 / 6). On that basis every state's total equals its annexure figure.

## 4. Data repairs and judgement calls

- **Arunachal Pradesh ring repairs (to be checked by a person).** The state relation and 4 districts (Tawang, Kurung
  Kumey, Upper Subansiri, Longding) have broken rings in this OSM snapshot along the northern and eastern borders, which
  were being re-mapped; member way 727377954 is not in the extract. `build_boundaries.py` closed the gaps with straight
  segments: 0 to 6.33 km, and one of **60.66 km in Kurung Kumey**. No path along real boundary ways existed in this
  snapshot (run report). Every repair, with node ids, is in `district_boundary_decisions.csv` (5 `repair` rows).
- **Kurung Kumey trim (agent decision, to be reviewed).** Kurung Kumey and Upper Subansiri both claim the newly mapped
  northern boundary ways; with the 60.66 km closure this made a thin loop of 752 km² inside Upper Subansiri. Kurung
  Kumey is trimmed to exclude it (`trim` row, labelled as decided by the India port, 2026-12-17, to be reviewed by a
  person on imagery). After this no district overlaps another by more than 1 % (run report). Kurung Kumey is not on the
  tracker, so the trim changes only its own area and potential, not any adoption figure.
- **Gir Wildlife Sanctuary gap.** OSM leaves the Gir Wildlife Sanctuary (relation 9403363) out of every district
  (Junagadh, Gir Somnath, Amreli): 1,141.9 km², 0.61 % of Gujarat. It was not split between them (that would be a
  guess). Footprints and places there have no district and are not counted (8 places; footprints are part of the
  40,439 IND rows outside every district).
- **Lakshadweep sea.** The OSM Union Territory polygon includes sea: 99.96 % of it is outside the one district. This is
  expected and harmless (only the district is used). Other states' gaps are 0 except Odisha 9.9 km² and Tamil Nadu
  1.6 km², almost all coast.
- **Chandrapur HVDC earth electrode excluded.** One OSM feature tagged `power=substation` with `voltage=0`, way
  413377364 "Chandrapur Electrode site" (Power Grid), is an HVDC earth electrode, not a point where a plant can connect.
  The Odisha-era parser read voltage 0 as 0 kV and used it as a substation. Now a tag with no voltage above 0 is missing,
  and zero-voltage substations are left out of distances (a named threshold). Two Maharashtra sites that passed only
  because of it dropped out (7,829 → 7,827 sites; run report). The same parse fix stops reading a low-voltage side in
  volts as kV (`11000;433` is 11 kV). Not changed: 32 power-line ways tagged `voltage=0` (the electrode lines) still count
  in `dist_line_km`, and `lines.parquet` still has `kv` 0 for them (nothing reads that column).
- **OSM voltage tag errors left as tagged** (no evidence-based rule to correct them): way 148851146 "DVC Burdwan SS"
  `voltage=220000;1132000` reads as 1,132 kV (8 listed patches, 0 passing sites); node 13447658223 (NDMC, New Delhi)
  `voltage=440`, probably 440 V, reads as 440 kV (no patch). Fix in OSM, or add a corrections file if wanted.
- **Delhi is one unit.** The tracker lists 14 Delhi rows (the 11 districts before the 1 Jan 2026 reorganisation, with
  Shahdara, plus Central North, Old Delhi and Outer North with 0 installs), while OSM has the 13 districts in force since
  1 Jan 2026. The old and new lines do not nest, so all of Delhi is one unit (16,751 installs).
- **Ladakh is two units.** OSM has 7 districts (Leh, Nubra, Sham, Kargil, Drass, Zanskar, Sankoo) and no Changthang; the
  tracker lists Leh Ladakh and Kargil. The units follow the notification of 27 Apr 2026 quoted in the crosswalk (Nubra,
  Sham, Changthang from Leh; Zanskar, Drass from Kargil), although 27 % of OSM Sham lies in Census-2011 Kargil (run
  report). OSM's "Sankoo" is placed with Kargil.
- **Rajasthan: 4 units, 9 of 41 districts.** Dudu, Kekri, Neem Ka Thana, Anupgarh and Gangapur City were abolished and
  divided between two parents; the unit takes every reported parent where sources disagree (Anupgarh, Dudu). The
  destinations come from a Hindustan Times report (31 Dec 2024) read only through a search summary, plus Wikipedia; the
  gazette was not read. Single-parent abolished districts (Jaipur Gramin, Jodhpur Gramin, Sanchor, Shahpura) are
  `merged_into` their parent. The 4 units hold 2,06,585 of Rajasthan's 4,00,528 installs.
- **Goa.** Kushavati (split from South Goa on 31 Dec 2025, no LGD tag in OSM) is not on the tracker: unit "GA: South
  Goa".
- **Mahe and Yanam.** OSM has no separate districts for them: points at 11.701 N 75.535 E and 16.733 N 82.215 E lie in
  the OSM Puducherry multipolygon (relation 5335580), so the tracker rows Mahe and Yanam are `merged_into` Puducherry.
  Hansi (Haryana, notified 22 Dec 2025 from Hisar) has no OSM district either; OSM Hisar still covers it, so the
  tracker's Hansi row is `merged_into` Hisar.
- **Polavaram: UNVERIFIED crosswalk row.** Polavaram (formed 31 Dec 2025) is not on the tracker. Its Rampachodavaram
  division came from Alluri Sitharama Raju (sourced), so the two are one unit. Where its Chinturu division came from is
  not stated by the cited pages (OSM Polavaram lies 65 % in Census-2011 East Godavari, 34 % in Khammam). If it came from
  East Godavari, that district should join the unit.
- **Jiribam.** Wikipedia says it was a subdivision of Imphal East; the DataMeet polygons put the area in Imphal West. The
  unit follows Wikipedia; the conflict is written in the evidence.
- **Markapuram** (formed 31 Dec 2025 from Prakasam) is kept separate (6.4 % / 5.4 %, above `LAG_SHARE`), but the portal
  may not have re-coded applications made before the split.
- **Zero 7-day change.** In a sum of several tracker rows, a 7-day change printed "n/a" counts as 0 only for a row with
  0 installs (6 rows nationally, all with 0 installs; run report).

## 5. Checks run

**Tests** (2026-12-17 20:00, on the final build): `.venv/bin/python -m pytest -q` → **383 passed** in 332 s
(`data/processed/final_pytest.log`). This includes `tests/test_site_parity.py`, which runs the website's analysis module
in Node (the three `tests/site_*.mjs` scripts) against `app/site_analysis.py`. The browser check
`tools/check_site.py` was run again on the final build (about 20:00-20:01, after pytest): **123 ok, 0 failed, 0 skipped**
(`data/processed/final_check_site.log`). On this machine with a local server it measured a first paint 105 ms after
navigation with 2.586 MB of data loaded before it (0.740 MB gzipped), mapped solar at zoom 11 drawn from 529 kB (Delhi),
901 kB (Bengaluru) and 37 kB (Jaipur) of solar tile files, and a Delhi 25 km rooftop circle painted 125 ms after the
click with its tiles not yet loaded.

**Odisha regression.** The India build restricted to Odisha against the Odisha site of commit `edd05b6`
(`site/data/districts.json` there, byte-identical to the copy compared):

| Measure | Odisha site (`edd05b6`) | India build, Odisha | Why they differ |
|---|---:|---:|---|
| Districts | 30 (DataMeet Census-2011) | 30 (OSM, all with LGD codes) | Spelling only: Anugul/Angul, Bauda/Boudh, Jajapur/Jajpur |
| Building footprints | 16,705,304 | 16,706,529 (+0.007 %) | District lines: Cuttack −84,464 (−7.8 %) / Khordha +78,639 (+9.7 %), Koraput −22,933 / Nabarangapur +20,665; median district change 0.27 %. With the Census-2011 polygons the result is identical. |
| Candidate roofs / rooftop potential | 8,116,849 / 31,316.9 MW | 8,117,373 / 31,318.9 MW | As footprints (+0.006 %) |
| OSM solar features | 326 (263 generators, 63 plants) | 326 (263, 63) | Same set; positions within 8 cm; 50 plant sites in both (run report) |
| OSM substations in Odisha | 501 (Overpass, 2026-12-03) | 501 | None |
| OSM places | 13,030 | 13,066 | Newer snapshot |
| Tracker installs (third-party) | 3,08,404 (3 Dec) | 3,18,691 (16 Dec) | Tracker date |
| GHI (NASA POWER) | | equal for 28 of 30 | Boudh +0.103, Jharsuguda +0.107 kWh/m²/day: the point inside the OSM polygon falls in the next POWER cell |
| Farm patches ≥ 20 ha (`open` / `open+crop`) | 8,292 / 12,636 | 8,303 / 12,535 | New 100 m cell lattice and OSM district lines |
| Sites passing the default screening | 269 (221 outlined) | 275 (all outlined) | as above |
| Their capacity | 16,541.6 MW | 17,401.6 MW | Lattice and district lines +704 MW; newer, national OSM layers +156 MW (run report) |
| Priority order | site rank | Spearman **0.857** with the India state rank (8 of the top 10 shared: Debagarh and Rayagada out, Kalahandi and Balangir in) | The national fit (682 units) replaces the Odisha-only fit. On the pilot build (fit over Odisha + North Goa) the Spearman was 0.96 (run report). |

**Other checks** (details in the rows above): footprint totals equal across bins, grid and cells per district; no
footprint counted twice across partitions; tracker district tables equal their headlines; crosswalk validated; listed +
unit installs = tracker total per state; outlines valid with no overlaps or slivers; every farm outline exact on its
grid; evidence hashes match; site data fresh and identical in Python and in the browser.

### Tracker (third-party) vs official: plausibility per state

`app/model.py::reconciliation` rolls each state's official cumulative count (27-07-2026) forward to the tracker's first
reading (30-08-2026) and compares the daily rate that needs with the tracker's own rate, over its first 28 days (early
ratio: the span nearest the official date) and over its whole series to 16-12-2026 (whole-series ratio: also assumes a
constant rate). States with at least 10,000 official installs are judged against the band 0.5 to 2 (`min_official`,
`early_days`, `ratio_band`: named assumptions, rules of thumb). Results are in `app/data/meta.json` → `reconciliation`.

| State/UT | Official (27-07-2026) | Tracker first reading (30-08-2026) | Implied rate/day | Tracker rate/day, first 28 days | Tracker rate/day, whole series | Early ratio | Whole-series ratio |
|---|---:|---:|---:|---:|---:|---:|---:|
| Gujarat | 7,66,278 | 8,21,932 | 1636.9 | 1481.3 | 1612.6 | 1.11 | 1.02 |
| Uttar Pradesh | 7,03,661 | 7,88,409 | 2492.6 | 2438.6 | 2267.9 | 1.02 | 1.10 |
| Maharashtra | 6,92,853 | 7,62,349 | 2044.0 | 2020.1 | 2133.1 | 1.01 | 0.96 |
| Kerala | 3,05,977 | 3,32,601 | 783.1 | 997.6 | 1204.6 | 0.78 | 0.65 |
| Rajasthan | 2,72,818 | 3,06,719 | 997.1 | 909.7 | 868.6 | 1.10 | 1.15 |
| Andhra Pradesh | 2,54,701 | 3,48,913 | 2770.9 | 2305.4 | 2588.1 | 1.20 | 1.07 |
| Assam | 1,60,077 | 1,78,639 | 545.9 | 430.7 | 379.8 | 1.27 | 1.44 |
| Madhya Pradesh | 1,56,128 | 1,72,486 | 481.1 | 429.1 | 436.1 | 1.12 | 1.10 |
| Odisha | 1,43,890 | 1,90,733 | 1377.7 | 1238.9 | 1184.8 | 1.11 | 1.16 |
| Haryana | 1,14,889 | 1,31,635 | 492.5 | 458.6 | 438.5 | 1.07 | 1.12 |
| Uttarakhand | 96,203 | 1,03,976 | 228.6 | 236.1 | 229.0 | 0.97 | 1.00 |
| Tamil Nadu | 85,742 | 93,687 | 233.7 | 224.8 | 350.3 | 1.04 | 0.67 |
| Chhattisgarh | 82,920 | 98,040 | 444.7 | 427.0 | 471.2 | 1.04 | 0.94 |
| Telangana | 54,668 | 61,091 | 188.9 | 170.7 | 208.5 | 1.11 | 0.91 |
| Jammu and Kashmir | 38,953 | 42,363 | 100.3 | 108.2 | 115.6 | 0.93 | 0.87 |
| Bihar **(outlier)** | 24,328 | 27,718 | 99.7 | 138.1 | 667.8 | 0.72 | 0.15 |
| Karnataka | 22,952 | 24,383 | 42.1 | 58.2 | 63.9 | 0.72 | 0.66 |
| Punjab | 17,296 | 18,780 | 43.6 | 44.0 | 38.8 | 0.99 | 1.13 |
| Himachal Pradesh | 11,835 | 13,068 | 36.3 | 41.0 | 45.4 | 0.89 | 0.80 |
| Delhi | 10,575 | 12,060 | 43.7 | 42.5 | 43.4 | 1.03 | 1.01 |
| Puducherry (not judged) | 4,751 | 5,490 | 21.7 | 19.1 | 19.3 | 1.14 | 1.13 |
| Tripura (not judged) | 4,447 | 5,035 | 17.3 | 14.0 | 10.9 | 1.24 | 1.59 |
| Goa (not judged) | 3,358 | 3,624 | 7.8 | 8.1 | 9.9 | 0.96 | 0.79 |
| Jharkhand (not judged) | 3,279 | 3,662 | 11.3 | 11.8 | 13.4 | 0.96 | 0.84 |
| West Bengal (not judged) | 3,132 | 5,292 | 63.5 | 90.4 | 119.9 | 0.70 | 0.53 |
| Ladakh (not judged) | 2,028 | 2,257 | 6.7 | 6.7 | 8.2 | 1.01 | 0.82 |
| Manipur (not judged) | 1,548 | 1,793 | 7.2 | 7.0 | 8.0 | 1.02 | 0.90 |
| Chandigarh (not judged) | 1,375 | 1,431 | 1.6 | 7.7 | 6.1 | 0.21 | 0.27 |
| Mizoram (not judged) | 1,347 | 1,471 | 3.6 | 3.5 | 3.4 | 1.05 | 1.07 |
| Lakshadweep (not judged) | 1,186 | 1,253 | 2.0 | 2.3 | 2.9 | 0.86 | 0.67 |
| Dadra and Nagar Haveli and Daman and Diu (not judged) | 1,138 | 1,579 | 13.0 | 9.9 | 12.2 | 1.31 | 1.06 |
| Nagaland (not judged) | 437 | 499 | 1.8 | 3.1 | 3.2 | 0.59 | 0.56 |
| Andaman and Nicobar Islands (not judged) | 407 | 470 | 1.9 | 2.7 | 2.5 | 0.69 | 0.74 |
| Meghalaya (not judged) | 61 | 63 | 0.1 | 0.1 | 0.2 | 0.55 | 0.26 |
| Sikkim (not judged) | 59 | 63 | 0.1 | 0.0 | 0.1 | 3.29 | 1.82 |
| Arunachal Pradesh (not judged) | 1 | 2 | 0.0 | 0.0 | 0.0 | n/a | 0.79 |

All 20 judged states have an early ratio between 0.72 and 1.27, so the tracker's levels are consistent with the official
figures. **Bihar is the documented outlier**: its official 24,328 installs and the tracker's 27,718 on 30-08-2026 imply
99.7 installs/day; the tracker's own rate was 138.1/day over its first 28 days (early ratio 0.72, the sources agree)
but 667.8/day over the whole series (ratio 0.15), because Bihar's uptake accelerated about five-fold after September.
This is a property of the data, not an error in either source; `reconciliation_outliers` lists it with a note. States
below 10,000 official installs are not judged: there a few installs a day make the ratios noise (Chandigarh 0.21, Sikkim
3.29). The check does **not** validate the district split, which no reachable official source publishes. The website's
"official" basis keeps the tracker's district shares and scales each state to its annexure total.

## 6. Map website (`site/`)

Base maps (loaded by the visitor's browser, not stored):
- **OpenStreetMap standard tiles** (tile.openstreetmap.org), darkened with a CSS filter in the dark theme. OSM tile usage
  policy: attribution, no bulk use.
- **Esri World Imagery** (optional "Satellite" view, also used by Review mode and roof hiding), attribution "Imagery ©
  Esri, Maxar, Earthstar Geographics and the GIS user community". **UNVERIFIED:** Esri's terms for keyless use of this
  tile service in a public web page were not read. Remove the Satellite option if they turn out not to allow it.

**Mapped solar is sparse.** OSM maps 25,704 solar features in India while the third-party tracker counts 62,44,933 PM Surya Ghar
installations, so "no solar mapped in OSM" must never be read as "roof without panels"; the site says so. With default
settings 560 of the 188,082 listed large roofs have an OSM solar feature within 15 m. Mapping is very uneven by state
(Rajasthan 7,066 features, Karnataka 2,630, Sikkim 1, Tripura 2, none in 3 States/UTs).

**City hover.** Installation counts are not published per city, so a city or town shows the OSM-mapped solar within 5 km
and its district's tracker figure, labelled as such. Nothing is split or estimated per city.

**Greenhouses and farm sheds on the large-roof list.** Many large outlines are polytunnels or poultry sheds whose roofs
cannot take panels, and no open dataset marks them. Two steps, neither a new dataset:
- Shape rule (`Params.shed_max_width_m` = 18 m, `shed_min_length_ratio` = 4): outlines at most 18 m wide and at least 4
  times longer than wide are left off the list. Nationally it removes 23,869 of 211,951 roofs. A rule of thumb, **not
  validated** (the 100-roof sample will measure what remains).
- Hidden by hand: on the satellite view a person hides a roof as a greenhouse, farm shed or not a building, with their
  name, the imagery and the reason; the page downloads `roof_exclusions.csv`. None hidden yet for India.

**Review mode** (pencil button): a person corrects OSM solar positions and labels the validation samples on the Esri
view. Human only, the work stays in the visitor's browser (keys `ism-*` in localStorage), nothing is sent, no imagery is
stored, and the CSVs it downloads are in the project formats (`data/corrections/solar_corrections.csv`, latitude 6-38,
longitude 68-98; `docs/validation/*_sample.csv`).

## 7. Considered and not used

| Dataset or route | Why not |
|---|---|
| Census-2011 district boundaries as analysis units | They cannot take today's district adoption without guessing (section 3); used only for the drawn outline and as crosswalk evidence. |
| Overpass API for bulk OSM layers | The FOSSGIS usage policy prohibits mass downloading; one dated Geofabrik extract is used instead. |
| WDPA / WDPCA protected areas | Licence forbids this use (commercial use and redistribution via interactive web maps); OSM protected areas are used. |
| `roof_lat`, `roof_lon`, `solar_share` columns of the Odisha 6 Dec pack | They need footprint geometry, which the in-place read does not fetch; the model does not use them. |
| NISE 2025 district table | All rights reserved; only per-state Table 5 rows are quoted as a benchmark, nothing republished. |
| pmsuryaghar.gov.in district dashboard | A JavaScript app (as found for the Odisha map; not re-tried): reached through the third-party tracker. |
| Global Energy Monitor solar tracker; Kruitwagen et al. 2021 inventory; Microsoft GlobalMLBuildingFootprints alone | Considered for the Odisha map (form with name and email not submitted; snapshot to 2018; superseded by VIDA, which contains it). Not re-checked for India. |
| PM KUSUM 2.0 terms; PIB reuse terms; Esri imagery terms | Not found or not read: UNVERIFIED. |

## 8. Open items (ranked)

1. **Kurung Kumey trim and the Arunachal repairs:** a person should check the 752 km² trim and the 60.66 km closure on
   imagery (`district_boundary_decisions.csv`); the area error of the straight-segment closures is not measured.
2. **Validation:** label the 100 sampled roofs and 60 sampled farm sites (`docs/validation/LABELLING_GUIDE.md`), then run
   `python src/validation_report.py`. Until then the precision of the large-roof list, the greenhouse rule and the farm
   screening is unmeasured.
3. **Polavaram UNVERIFIED row** and the **Rajasthan destinations** (search-summary source, gazette not read): read the
   notifications and fix the units if needed.
4. **NASA POWER asks for notification** if its data is transmitted to others; the website republishes one GHI value per
   district. Decide whether to notify the POWER project.
5. **Esri World Imagery terms** for a public page: read them, or drop the Satellite view (Review mode and roof hiding
   depend on it).
6. **OSM tag issues:** fix the two voltage tags in OSM (or add corrections); decide whether the 32 zero-voltage electrode
   lines should count as lines; rebuild `lines.parquet` (needs a full patch-phase re-run).
7. **Re-snapshot the tracker** closer to any deadline (`python src/fetch_adoption.py --refresh-tracker`, then
   `python src/clean_adoption.py --update-crosswalk`, review the rows it marks UNVERIFIED, then rebuild from
   `build_app_data`) and check for a newer parliamentary annexure; re-check the borderline pairs (Markapuram, Niwari)
   and Bihar's whole-series ratio (0.15, the test floor is 0.1).
8. **Census 2011 roof-material and household tables** per district would turn the upper-bound potential into a realistic
   one and give a footprint-completeness check (open since the Odisha map).

Resolved on 2026-12-17, after the build (no data changed): `docs/input_sha256.txt` now also lists the 46 other-partition
footprint files, the WorldCover Product User Manual and the VIDA README, and the small provenance files in `data/raw`
and `data/processed/osm` are no longer git-ignored (formerly item 6); `src/fetch_data.py` runs the validation steps
(`sample_validation.py roofs` and `farms`, `validation_report.py`) before `build_site`, and its docstring gives the
measured sizes and times (formerly item 10).

## 9. Attribution

Building footprints: Google-Microsoft Open Buildings, combined by VIDA (ODbL v1.0,
https://opendatacommons.org/licenses/odbl/1-0/), containing Google Open Buildings and Microsoft Global ML Building
Footprints. 3,599 footprints come from VIDA's older v1.1 `country_iso=None` partition.

© OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright): districts, states, solar, substations,
power lines, water, protected areas, places and ownership tags, from the Geofabrik extract of 2026-12-15
("Data processed by Geofabrik GmbH and created by OpenStreetMap Contributors").

National outline: Census-2011 district boundaries by the DataMeet India community (CC BY 4.0,
https://creativecommons.org/licenses/by/4.0/; source https://github.com/datameet/maps; modified: union of all districts,
interior slivers removed, simplified 0.01°). Used for drawing only; not an authoritative depiction of India's borders.

Solar resource: "The data was obtained from National Aeronautics and Space Administration (NASA) Langley Research
Center's Prediction Of Worldwide Energy Resources (POWER) project funded through the NASA Earth Science Division."
Climatology API v2.10.2, accessed 2026-12-17.

Official adoption: Parliament of India, Lok Sabha Unstarred Question 1698 (answered 29-07-2026), Annexure (MNRE).

District adoption: Solentra PM Surya Ghar tracker (**third-party**, not affiliated with MNRE; read from the portal
16-12-2026).

Solar farm screening:
Land cover: © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover
consortium (CC BY 4.0, https://creativecommons.org/licenses/by/4.0/; modified: classes counted per 100 m cell).
Zanaga, D. et al., 2022. ESA WorldCover 10 m 2021 v200. doi:10.5281/zenodo.7254221.
Slope: produced using Copernicus WorldDEM™-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided
under COPERNICUS by the European Union and ESA; all rights reserved. The organisations in charge of the Copernicus programme
by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM™-90.
Substations, power lines, water, protected areas, solar plants: © OpenStreetMap contributors, ODbL 1.0
(https://www.openstreetmap.org/copyright). Neither ESA nor the Copernicus programme endorses this tool.

Map: base tiles from tile.openstreetmap.org (© OpenStreetMap contributors, OSMF tile usage policy); satellite view
Imagery © Esri, Maxar, Earthstar Geographics and the GIS user community; map library Leaflet 1.9.4 (BSD-2-Clause),
bundled in `site/vendor/`.
