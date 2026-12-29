# India Solar Map

An interactive map of solar in India today and where more could go, for all 788 districts of the 36 States and Union
Territories: rooftop potential from building outlines, candidate land for solar farms, solar already mapped in
OpenStreetMap, and PM Surya Ghar rooftop-solar adoption by state (official) and district (third-party tracker).

It extends the [Odisha Solar Map](https://github.com/akshatrajsingh0723-ui/Odisha-Solar-) (Odisha Energy Innovathon
2027) from one state to the whole country with the same method. The website is static: it reads only `site/data/`.

## What the map shows

- **Districts and states**: hover for the district's rank and numbers; double-click for all of its rooftop and solar-farm
  possibilities. The India panel (chart button) has national totals, official against tracker figures, a sortable table
  of the 36 States/UTs, and each state's districts ranked.
- **Rooftop solar**: click a point (or search a place) and analyse a circle of up to 25 km: candidate roofs, roof area,
  potential MW and GWh per year, the typical home system, and the list of large roofs (at least 500 m²). Built from
  52.7 crore building outlines on a 0.01° grid (about 1.1 km).
- **Solar farms**: candidate open land from satellite land cover, slope and distances to the grid, with a screening
  verdict and the reason for each patch, the exact outline of every site that passes, and any OpenStreetMap ownership
  tags. A custom-area tool measures land you draw.
- **Mapped solar**: the 25,704 solar plants and panel arrays in OpenStreetMap, with outlines and links, plus substations,
  cities and towns.
- **Adoption and priority**: installations, applications and capacity from the third-party tracker, a priority score and
  tier, a national rank and a rank within the state. Districts the tracker counts together are ranked together as one
  unit; districts the tracker does not list say so (unknown, not zero).
- **Review mode**: a person corrects solar positions and labels the validation samples on satellite imagery; from the
  rooftop panel, on the satellite view, a person can also hide a large roof that is a greenhouse or shed. The page
  downloads CSVs in the project's formats and sends nothing.

Rooftop and solar-farm potential are separate metrics and are never added together.

## Key national numbers

Build of 2026-12-17 (`site/data/meta.json` → `india`), default assumptions. Counts of installations use Indian digit
grouping.

| | |
|---|---|
| Districts | 788 in 36 States/UTs (OpenStreetMap districts) |
| Building outlines counted | 526,764,041 |
| Candidate rooftops (≥ 40 m², confidence ≥ 0.70) | 248,887,809 |
| Rooftop technical potential (upper bound) | 1,051,550 MW; 1,462,823 GWh/year |
| Large roofs listed (≥ 500 m², top 300 per district, shed rule applied) | 188,082 |
| PM Surya Ghar installations, official (Lok Sabha USQ 1698, as on 27-07-2026) | 40,45,298 |
| PM Surya Ghar installations, tracker (third-party, read 16-12-2026) | 62,44,933 (21,445 MW); 92,34,119 applications |
| Installed share of rooftop potential (tracker, third-party) | 2.04 % |
| Ranking units | 725 (707 districts alone, 18 groups of 51 districts); 30 districts not on the tracker |
| Solar-farm sites passing the default screening | 7,827 sites, 2,574,253 ha, 1,589,045 MW (screening candidates, not surveyed sites) |
| Solar mapped in OpenStreetMap | 25,704 features (22,310 panel arrays, 3,394 plants); 16,677 substations used |

## Run the site locally

    python -m http.server --directory site 8000

Then open http://localhost:8000/. On Windows, double-clicking `open-map.bat` does both (`open-map.bat 8001` for another
port). Opening `site/index.html` directly as a file does not work: browsers block its scripts and data on `file://`
addresses, and the page says so. No build step; Leaflet 1.9.4 is bundled in `site/vendor/`. Base-map tiles (OpenStreetMap,
and Esri for the satellite view) come from the internet. `render.yaml` deploys `site/` as a Render static site.

## Rebuild the data

    python -m venv .venv && .venv/bin/pip install -r requirements-pipeline.txt
    .venv/bin/python src/fetch_data.py                 # all 36 States/UTs, every step in order
    .venv/bin/python src/fetch_data.py --list          # print the plan only
    .venv/bin/python src/fetch_data.py --states OD,GA,DL,LA        # a pilot (ISO 3166-2:IN codes)
    .venv/bin/python src/fetch_data.py --from build_app_data       # resume at a step
    .venv/bin/python src/fetch_data.py --only build_site           # run one step

`requirements-pipeline.txt` pins the pipeline and test packages as installed for this build (pyosmium is `osmium`) and
includes `requirements.txt`, the model's runtime (what `app/` imports); the website itself needs no Python. Other flags:
`--refresh-tracker` (save today's tracker pages as a new snapshot first), `--update-crosswalk` (add rows for new tracker
district names, marked UNVERIFIED for review), `--skip-farms` (no WorldCover, DEM, farm layer or farm sample; also skips
the website step). Every step runs as its own process, prints what it does, stops the chain on failure, and is
idempotent: saved downloads are reused when their size and hash match, and the long steps resume from their parts.

Steps, in order: `raw` (Geofabrik India extract and DataMeet outline, when missing), `build_boundaries`, `osm_extract`,
`solar_positions`, `vida_stream all`, `fetch_nasa_power`, `fetch_adoption`, `clean_adoption`, `fetch_worldcover`,
`fetch_dem`, `process_farm_sites`, `build_farm_data`, `farm_outlines`, `farm_ownership`, `build_app_data`,
`export_listed_roofs`, `sample_roofs` (`sample_validation.py roofs`), `sample_farms` (`sample_validation.py farms`),
`validation_report`, `build_site`. Each script's docstring has the details; the file contracts are in
`docs/INDIA_PLAN.md`.

The validation steps run after `export_listed_roofs` and before `build_site`, which copies the summary into the website.
Like `build_site` they take no `--states` and use `app/data` as it is. A sample file that already holds the seed-2026
draw is left as it is; a labelled sample that no longer matches the draw stops the chain without being overwritten (move
it away first). After labelling, run `.venv/bin/python src/validation_report.py`, then rebuild the website
(`--only build_site`). One thing is not in the chain: the 16 evidence documents behind the farm defaults are checked
(hashes and quotes) by `.venv/bin/python src/farm_sources.py`; add `--fetch` to download missing ones or `--from DIR` to
copy them from a local folder.

**Time and memory** (measured on the 2026-12-17 runs, 16 GB Mac, home broadband):

| Step | Time | Notes |
|---|---|---|
| OSM layers (`build_boundaries`, `osm_extract`, `solar_positions`) | about 3 min | the first cut of the extract about 2.5 min, later runs about 25 s; peak 2.6 GB |
| Building footprints (`vida_stream all`) | about 45 min | 168 files in 38.2 min at 9.48 MB/s, plus 27 pilot files in 4.7 min and 3 files of an interrupted first start (about 3 min); the 46 other-partition files add 343 MB; 26.4 GB of column chunks fetched in all, nothing saved |
| NASA POWER | about 15 to 30 min cold | 788 requests, at most one per second; reruns reuse the files |
| Solar-farm screening (`process_farm_sites`) | about 25 min | per-state times summed from `farm_meta.json`: land cover and slope 1,106 s, patches 381 s (run in several resumed parts, 4 workers); a patch-phase rerun of all 36 states on the cached land-cover and slope grids took 403 s; peak 3.4 GB (Rajasthan) |
| Model and website files | under 2 min | `build_farm_data` 7 s, `farm_outlines` 35 s, `build_app_data` 9 s, `build_site` 15 s (peak 5.6 GB) |

Downloads take as long as the connection needs: about 8.9 GB is saved (OSM extract 1.72 GB, WorldCover 66 tiles 5.24 GB,
Copernicus DEM 395 tiles 1.78 GB, 118 MB of evidence documents fetched by `farm_sources.py --fetch`, plus a few MB of
tracker pages, the annexure, NASA POWER JSON and the DataMeet shapefile). On disk after a full run: `data/raw` 8.9 GB,
`data/processed` 3.6 GB (2.75 GB of farm grids), `app/data` 0.31 GB, `site/data` 0.18 GB. Keep about 15 GB free.

## Tests

    .venv/bin/python -m pytest -q                      # 383 tests, about 5.5 min on the national data
    node tests/site_parity.mjs                         # the website's analysis module in Node; these three
    node tests/site_district.mjs                       # scripts also run inside pytest
    node tests/site_custom_area.mjs
    .venv/bin/python tools/check_site.py SHOT_DIR      # browser check with Playwright Chromium; screenshots in SHOT_DIR
    .venv/bin/python src/hash_inputs.py [--verify]     # list (and with --verify re-hash) the saved inputs

`tools/check_site.py` needs Playwright's Chromium once: `.venv/bin/python -m playwright install chromium`.
`src/hash_inputs.py` lists every saved input, plus the 244 footprint files read in place (198 IND, 46 of other
partitions; `DATA.md` section 1).

`tests/test_site_parity.py` compares the browser's circle and district analysis with `app/site_analysis.py` at a point
in every district. `tools/check_site.py` drives the whole page (123 checks; all passed on the final build of
2026-12-17) and prints the first-paint time, the bytes loaded before it, the bytes fetched to draw mapped solar at
zoom 11 in Delhi, Bengaluru and Jaipur, and the time of a 25 km circle in Delhi.

## Method in short

- **Rooftop potential** (`app/model.py`): candidate roofs are building outlines of at least 40 m² with model confidence
  at least 0.70 (Microsoft outlines have none and are kept). Potential = roof area × 40 % usable ÷ 10 m² per kWp; energy
  uses the district's NASA POWER horizontal irradiance × 365 × a performance ratio of 0.75. It is an upper bound: roof
  material, shading and strength are not in the data. Every value is a named parameter.
- **Adoption and priority**: the priority score combines the adoption gap (installs against those expected from the
  building stock, fitted nationally), low penetration, low conversion of applications and untapped MW (weights 0.35,
  0.30, 0.15, 0.20). The tracker reports some groups of districts together (all 13 districts of Delhi, Ladakh's 7 as 2
  groups, Jaipur + Ajmer + Tonk and others: 18 groups of 51 districts); each group is ranked as one unit with its
  combined numbers, never split. Ranks are national and within the state; tiers are thirds of the national ranking.
  The "official" basis scales each state's districts to the state's Lok Sabha figure.
- **Solar-farm screening** (`src/process_farm_sites.py`, `app/farms.py`): ESA WorldCover land cover is counted on 100 m
  equal-area cells, state by state; cells at least half shrub, grass or bare land (or cropland too, for the agrivoltaic
  `open+crop` basis), not in OSM water and with a slope of at most 20 % join into patches. The default screening keeps
  `open` patches of at least 20 ha with a 90th-percentile slope of at most 5 %, within 5 km of an OSM substation, at most
  10 % cropland, outside OSM protected areas and at least 0.5 km from an existing solar plant, at 1.62 ha per MW. Each
  threshold is a named parameter in `app/farms.py` with its source, or labelled as an assumption.
- **OpenStreetMap solar**: each feature's point is put inside its own outline, and plant outlines less than 150 m apart
  form one site. Used as a map layer and a "solar mapped" flag, never as an adoption count.

## Limitations

- District installation numbers come from a third-party tracker of the PM Surya Ghar portal, not from MNRE; the
  official figures are state totals as on 27-07-2026. The national expected-installs fit is weak (R² 0.38), so the
  adoption gap is a rough signal. Bihar's tracker rate does not match a constant-rate reading of the official figure
  (its uptake accelerated after September; `DATA.md` section 5).
- 30 districts (Arunachal Pradesh 18, Nagaland 7, Manipur 5) are not on the tracker and have no adoption numbers or rank.
- Districts and states are OpenStreetMap boundaries; the national outline is the DataMeet Census-2011 union. They are
  used for analysis and are not an authoritative depiction of India's borders. Some Arunachal Pradesh rings were closed
  with straight segments and one district was trimmed (to be checked by a person). The Gir Wildlife Sanctuary is in no
  OSM district.
- Solar-farm sites are screening results from land cover, slope and distances, not surveyed or available land. States
  with large dry, open land dominate: Rajasthan holds 39 % of the screened MW, and with Tamil Nadu and Gujarat 74 %.
  Patches end at state borders, and land ownership is unknown for almost every site.
- OpenStreetMap maps 25,704 solar features against 62 lakh installations (third-party tracker): a roof without mapped
  solar may have panels.
- The large-roof list still contains greenhouses and sheds that the shape rule misses; the validation samples (100 roofs,
  60 farm sites) are drawn but not yet labelled.
- `DATA.md` section 8 lists every open item.

## Data and licences

Building footprints: Google-Microsoft Open Buildings by VIDA (ODbL 1.0). OpenStreetMap via the Geofabrik India extract
of 2026-12-15 (ODbL 1.0, © OpenStreetMap contributors). National outline: DataMeet Census-2011 districts (CC BY 4.0).
ESA WorldCover 2021 v200 (CC BY 4.0). Copernicus DEM GLO-90 (ESA licence; notice and disclaimer in `DATA.md`). NASA
POWER (NASA Langley Research Center). Lok Sabha USQ 1698 annexure (MNRE). Solentra PM Surya Ghar tracker (third-party;
its pages are not redistributed). Leaflet 1.9.4 (BSD-2-Clause).

- `DATA.md`: provenance, licence, access date and hash of every dataset, decisions, checks and open items.
- `DATA-LICENCES.md`: the licence of each file in `app/data` and `site/data`, with the required notices.
- `docs/input_sha256.txt`: SHA-256 and size of every saved input, and key, size, ETag and Last-Modified of the 244
  footprint files read in place (198 IND, 46 of other partitions). The small provenance files are not git-ignored: each
  `data/raw` folder's `manifest.json`, the `.sha256` and `.md5` files, the VIDA file lists
  `data/raw/buildings/vida_*_files.json` and `data/processed/osm/manifest.json`; the data they describe are.

Files derived from the footprints, OpenStreetMap or the farm layer are ODbL 1.0 databases: keep the licence and
attribution when you redistribute them.

## Credits

This project extends the Odisha Solar Map by its team, built for the Odisha Energy Innovathon 2027
(https://github.com/akshatrajsingh0723-ui/Odisha-Solar-). The method, the model and the website design are theirs;
the Odisha data log is in git (`git show edd05b6:DATA.md`). The data belong to the providers listed above.
