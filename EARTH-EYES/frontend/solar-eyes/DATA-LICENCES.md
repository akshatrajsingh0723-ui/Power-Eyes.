# Licences for the data files in `app/data/` and `site/data/`

Each file keeps the licence of the data it is derived from. Provenance, access dates and hashes of the sources:
`DATA.md`. Files derived from the building footprints, OpenStreetMap or the solar-farm layer are **derived databases
under ODbL v1.0** (https://opendatacommons.org/licenses/odbl/1-0/): whoever redistributes them, including CSV downloads
from the website, must keep this licence and the attribution. Our reading of the licences, not legal advice.

## `app/data/` (model inputs; `src/` writes them, `app/model.py` and `app/farms.py` read them)

| File | Derived from | Licence |
|---|---|---|
| `building_bins.csv`, `rooftop_grid.parquet`, `rooftop_cell_all.parquet` | Google-Microsoft Open Buildings, combined by VIDA (contains Google Open Buildings V3 and Microsoft Global ML Building Footprints): counts and roof areas per district and per 0.01° cell (`src/vida_stream.py`). 3,599 of the footprints come from VIDA's older v1.1 `country_iso=None` partition. | **ODbL v1.0** |
| `big_roofs.csv`, `big_roofs_listed.csv` (the rows the model lists with default settings) | Same footprints: the 300 largest roofs of at least 500 m² per district (`src/vida_stream.py`, `src/export_listed_roofs.py`) | **ODbL v1.0** |
| `roof_exclusions.csv` | Roofs hidden by hand after looking at imagery (team's own work; header only for now) | Team's own work, released with the footprints under **ODbL v1.0** |
| `districts.geojson`, `states.geojson`, `district_areas.csv` | OpenStreetMap districts and states (Geofabrik extract of 2026-12-15), simplified 0.01° and snap-rounded to 4 decimals; areas from the full-resolution polygons (`src/build_app_data.py`) | **ODbL v1.0**, © OpenStreetMap contributors |
| `india.geojson` | [Census-2011 district boundaries](https://github.com/datameet/maps) by the DataMeet India community. **Modified**: union of all districts, interior slivers removed, simplified 0.01°. Drawing only. | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| `osm_solar.csv`, `osm_solar_geom.geojson` | OpenStreetMap solar generators and plants (Geofabrik extract), points placed inside their outlines, plus hand corrections (`data/corrections/solar_corrections.csv`, team's own work, none yet) | **ODbL v1.0**, © OpenStreetMap contributors |
| `solar_resource.csv` | NASA Langley Research Center POWER Project, climatology API v2.10.2 | NASA POWER terms (no licence stated; acknowledgement requested, see notices) |
| `adoption.csv`, `tracker_daily.csv`, `adoption_units.csv` | Solentra PM Surya Ghar tracker (**third-party**; reads pmsuryaghar.gov.in; not affiliated with MNRE), snapshot read 16-12-2026, matched to OSM districts by `data/corrections/district_crosswalk.csv` | No licence stated; factual figures cited with source and labelled third-party |
| `farm_patches.parquet`, `farm_meta.json` | Candidate solar-farm patches: ESA WorldCover 10 m 2021 v200 land cover (adapted), Copernicus DEM GLO-90 slope (adapted), and OpenStreetMap districts, substations, power lines, water, protected areas and solar plants (`farm_meta.json` → `sources`, `licence`) | **ODbL v1.0**, containing adapted ESA WorldCover data (CC BY 4.0) and Copernicus DEM data (notice and disclaimer below) |
| `farm_outlines.json` | The 100 m cells of each site that passes the default screening (same inputs as `farm_patches`) | As `farm_patches` |
| `farm_ownership.csv`, `farm_ownership_meta.json` | OpenStreetMap ownership and `access=private` tags overlaid on the site outlines | **ODbL v1.0** |
| `meta.json` | Lok Sabha Unstarred Question 1698 annexure (MNRE), tracker headlines (third-party), and the provenance of the files above | Each fact keeps its source's terms: Parliament public record; tracker no licence stated (third-party); OSM and footprints ODbL v1.0 |
| `validation_summary.json` | Counts from the hand-check labels (`docs/validation/*.csv`; none yet: labelling not started on 2026-12-17); counts and dates only, no coordinates or imagery. The sample CSVs copy coordinates and areas from the footprint and farm files, so those columns stay ODbL. | Team's own work |

## `site/data/` (the website; written only by `src/build_site.py`)

The website publishes no new data: every file is derived from `app/data` at the default assumptions.

| File | Derived from | Licence |
|---|---|---|
| `tiles/<ty>_<tx>.json` (cells, large roofs, farm patches with verdict, outline and ownership) | `rooftop_grid.parquet`, `big_roofs.csv`, `farm_patches.parquet`, `farm_outlines.json`, `farm_ownership.csv` | **ODbL v1.0**, containing ESA WorldCover (CC BY 4.0) and Copernicus DEM data (notice and disclaimer below) |
| `tiles/solar/<ty>_<tx>.json`, `solar_points.json` | `osm_solar.csv`, `osm_solar_geom.geojson` | **ODbL v1.0** |
| `tiles/index.json` | Counts and byte sizes of the tile files | **ODbL v1.0** (counts of the databases above) |
| `subs.json` | OpenStreetMap substations used by the farm screening | **ODbL v1.0** |
| `cities.json`, `places/index.json`, `places/<n>.json` | OpenStreetMap place names (and district and state names), with the count of OSM solar features within 5 km of each city or town | **ODbL v1.0** |
| `districts.geojson`, `states.geojson` | Copies of the `app/data` files | **ODbL v1.0** |
| `india.geojson` | Copy of the `app/data` file (DataMeet, modified) | CC BY 4.0 |
| `districts.json`, `states.json`, `meta.json` | The model's district, state and national results: footprint counts and potential (ODbL), OSM counts (ODbL), farm results (ODbL with CC BY 4.0 and DEM content), NASA POWER irradiance, tracker figures (third-party) and the Lok Sabha figures | **ODbL v1.0** for the database; the tracker figures stay labelled third-party, the official figures are public record, and the attributions below apply |
| `review.json` | The validation samples' id columns, the label vocabularies, the corrections file's columns and the hidden-roof file (`src/validation_common.py`, `app/data/roof_exclusions.csv`) | Team's own work (the sample points and hidden roofs come from the ODbL footprint and farm files) |
| `../vendor/leaflet.*` | Leaflet 1.9.4 map library | BSD-2-Clause (`site/vendor/LEAFLET-LICENSE.txt`) |

## Notices (keep with the files that contain these data)

Building footprints: Google-Microsoft Open Buildings, combined by VIDA, ODbL v1.0
(https://opendatacommons.org/licenses/odbl/1-0/); contains Google Open Buildings and Microsoft Global ML Building
Footprints.

OpenStreetMap: © OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright). Data processed by
Geofabrik GmbH and created by OpenStreetMap Contributors.

National outline: Census-2011 district boundaries by the DataMeet India community, https://github.com/datameet/maps,
CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Modified: union of all districts, interior slivers removed,
simplified 0.01°. Used for drawing only; not an authoritative depiction of India's borders.

Land cover: © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover
consortium (CC BY 4.0, https://creativecommons.org/licenses/by/4.0/; modified: classes counted per 100 m cell). Zanaga, D. et al., 2022. ESA WorldCover 10 m 2021 v200. doi:10.5281/zenodo.7254221.

Slope: produced using Copernicus WorldDEM™-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided
under COPERNICUS by the European Union and ESA; all rights reserved. The organisations in charge of the Copernicus programme
by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM™-90.

Substations, power lines, water, protected areas, solar plants: © OpenStreetMap contributors, ODbL 1.0
(https://www.openstreetmap.org/copyright). Neither ESA nor the Copernicus programme endorses this tool.

Solar resource: The data was obtained from National Aeronautics and Space Administration (NASA) Langley Research
Center's Prediction Of Worldwide Energy Resources (POWER) project funded through the NASA Earth Science Division
(climatology API v2.10.2, accessed 2026-12-17).

District adoption: Solentra PM Surya Ghar tracker (third-party). Official adoption: Lok Sabha Unstarred Question 1698,
answered 29-07-2026, Annexure (MNRE).
