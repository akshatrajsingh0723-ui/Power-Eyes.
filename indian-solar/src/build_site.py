"""Static data for the India Solar Map website (site/), a static site with no server (GitHub Pages / Render).

    python src/build_site.py          # rewrites site/data/ from app/data/ (all of India, or the states of a pilot)

Every number the website shows comes from these files. They are written by the project's tested Python (app/model.py,
app/farms.py) with the DEFAULT assumptions (model.Params(), farms.FarmParams()). The browser only keeps what lies
inside a circle, district or drawn shape and adds up (site/js/analysis.js); tests/test_site_parity.py checks that its sums
equal app/site_analysis.analyse_area, and that its whole-district totals equal districts.json.
Rooftop and farm numbers are separate metrics everywhere: never added together.

Indices used across files: d = district index = position in meta.json "districts" (sorted by state name, then district
key; 788 districts for all of India, so typed arrays need Uint16), s = state index = position in meta.json "states"
(india_common.STATES order, states of the build only). A district key is the district's name, or "Name (State)" for the
names used in two states (india_common.unique_district_keys).

LOADED BEFORE THE FIRST PAINT (START_FILES, exactly what site/js/app.js waits for; sizes() measures them, as JSON and
gzip, tests/test_site_parity.py keeps them under 3 MB of JSON, and tools/check_site.py checks in a browser that the page
loads these and nothing else):
meta.json, districts.json, districts.geojson, tiles/index.json (analysis.js openStore), states.json, india.geojson.
LOADED AFTER THE FIRST PAINT (AFTER_FIRST_PAINT): states.geojson (state borders, drawn when the browser is idle) and
cities.json (from the zoom that shows cities).
  meta.json        built_from; params, farm_params (defaults); grid {grid_deg, lon0, lat0, id_stride, tile_deg,
                   big_min_m2, top_n}; tiles {dir, solar_dir, index, cols: column names of each tile section}; max_radius_km;
                   city_radius_km; states_and_uts (36); states [{code, name}]; districts [keys]; district_state [s per d];
                   ghi [kWh/m2/day per d, NASA POWER]; india {national block, see BLOCK below}; as_on {osm, tracker,
                   official, farms, buildings}; sources {...: name, licence, url, as_on, label}; roof_filter (outlines the
                   shed rule and the hand-hidden list take out); farm_ha_per_mw_source; farm_floor; farm_outlines;
                   farm_ownership; validation (app/data/validation_summary.json, or null); notes [text]
  states.json      {state name: BLOCK + code, index, bbox [x0, y0, x1, y1], top_unit, units}
                   units: the state's ranking units, best state rank first, unranked last:
                   [[unit name, [d...], national rank, state rank, tier, score], ...]
  districts.json   {cols: ["district", then the DISTRICT fields below], rows: one row per district in index order d}
                   (columnar: the field names would otherwise be half the bytes; site/js/analysis.js store.district(key)
                   gives one district as an object)
  districts.geojson, states.geojson, india.geojson   copied from app/data (src/build_app_data.py): OpenStreetMap
                   districts and states (ODbL), simplified; india = the official national outline (DataMeet Census-2011
                   union, CC BY 4.0), used only to draw and to dim the map, never to count
  cities.json      {cols: [name, lat, lon, kind, d, osm_panels, osm_plants], rows}: OSM cities and towns of the build,
                   with the number of OSM solar features of the build (any district) within city_radius_km of them
LOADED ON DEMAND:
  subs.json        {cols: [lat, lon, kv, name], rows}: every OSM substation the farm screening uses (all of India; the
                   circle analysis needs the nearest one anywhere)
  solar_points.json  {cols: [lat, lon, plant], rows}: every OSM solar feature of the build as a point (5 decimals, about
                   1 m; plant 1 = power=plant, 0 = a generator), in the order of the tiles: an overview for zoom levels
                   where loading the tiles would be too much (details, names and outlines are in tiles/solar/)
  review.json      Review mode: validation samples (id columns), label vocabularies and column orders
                   (src/validation_common.py), correction file columns, actions, kinds and coordinate range
                   (src/solar_positions.py), hidden-roof columns, reasons and rows (app/model.py, roof_exclusions.csv)
  tiles/index.json {tile_deg, lon0, lat0, cols: [cells, roofs, farms, solar, outlines, bytes, solar_bytes],
                   tiles: {key: [...]}}: row counts of each section, then the size of the tile's two files (0 = no file:
                   a file is written only when it holds a row)
  tiles/<ty>_<tx>.json  one 1-degree square (tx = floor((lon - lon0) / tile_deg), ty = floor((lat - lat0) / tile_deg),
                   india_common.tile_key) with {tile, bounds, cells, roofs, farms}: what the analyses add up
  tiles/solar/<ty>_<tx>.json  the same square's mapped solar, {tile, bounds, solar, solar_geom}, in a file of its own: the
                   map draws mapped solar (names, outlines, links) for the view from these small files alone, and an
                   analysis (circle, district) loads both files of each tile it needs. Nothing is in both files.
                   A feature is in the tile of its own point: cell centre, roof centre (bounding box centre), farm patch
                   centroid, solar point (inside its OSM outline). So the features within r km of a point are all in the
                   tiles its bounding box (r plus one grid cell) touches. Sections:
     cells   {cols, id, d, n, h, a, ha}: rooftop grid rows, one per (cell, district) (a cell cut by a district border
             has a row per district). id = iy * id_stride + ix (national 0.01 degree grid), n candidate roofs, h home-size
             roofs (< home_max_m2), a roof area m2 of the candidates, ha roof area m2 of the home-size ones (a and ha
             rounded to whole m2)
     roofs   {cols: [lat, lon, a, d, k, r, x0, y0, x1, y1, src], rows}: listed large roofs (the top_n largest >= big_min_m2
             per district after the default filters, the greenhouse / farm-shed shape rule and the hand-hidden list).
             a area m2, k 1 = OSM solar on or next to it, r rank in its district, x0..y1 bounding box, src footprint source
     farms   {cols: [id, lat, lon, x0, y0, x1, y1, ha, d, ok, why, slope, sub_km, kv, prot, plant_km, shrub, grass, bare,
             crop, shape, priv, pub, own_ev, own_at], rows}: every patch of the default land basis with the default
             verdict (ok 1 = passes; why = the first rule it fails: size, crop, slope, substation, protected, plant).
             For passing patches: shape = exact outline [[[[lat, lon], ...]]] (app/data/farm_outlines.json; null =
             marker only) and OSM ownership evidence priv / pub (% of the site), own_ev (tags), own_at (basis)
     solar   {cols: [lat, lon, kind, name, type, id, d, site, pos, m2], rows}: OSM solar features. kind plant | rooftop
             (generator on a roof) | panels (any other generator); type/id = OSM element; site = plant site number
             (plant polygons of one plant; a site can span tiles); pos o = point inside its own outline, b = bounding box
             centre (no outline), h = corrected by hand; m2 outline area
     solar_geom  FeatureCollection of the outlines of those features, properties {type, id}
     (cells, roofs and farms are in tiles/<ty>_<tx>.json; solar and solar_geom in tiles/solar/<ty>_<tx>.json)
  places/         place search (src/build_places.py): index.json (states, districts, cities, towns) + shards

BLOCK (meta.json "india" and each state in states.json). Adoption counts each ranking unit once, never the member rows
of a unit the tracker counts together:
  districts, districts_ranked (with adoption numbers, own or their unit's), districts_in_shared_units,
  districts_not_listed (no tracker numbers at all), ranking_units; candidates, all_footprints, potential_mw,
  potential_gwh (rooftop technical potential, every district); potential_mw_listed (districts with adoption numbers);
  installed_mw, installs, applications, pending, penetration_pct (tracker, third-party); tiers {High, Medium, Low}
  (ranking units); coverage_flagged [district keys]; farm_patches (pass), farm_patches_all, farm_ha, farm_mw, farm_gwh;
  large_roofs, large_roofs_free (no OSM solar); osm_panels, osm_plants; official {installs, households, subsidy_cr,
  as_on, ...} (Lok Sabha USQ 1698 annexure, MNRE); tracker {installs, applications, capacity_mw, households,
  subsidy_cr, as_on, url, label "third-party", ...} (the tracker's own state headline: it includes rows the tracker
  could not place on a district). National only: states, fit, spearman_buildings_vs_installs,
  spearman_score_vs_buildings, top10_overlap_with_naive, coverage_median_footprints_per_km2, adoption_basis.

DISTRICT (districts.json): name (display), state, lgd, listed (app/model.py `listed`), rank_unit (the ranking unit:
  the district key for a district the tracker lists on its own, the adoption unit's name for a district it counts with
  others, "" when not listed), unit_districts [keys], unit_shared, unit_candidates, unit_potential_mw; rank, state_rank,
  tier, score, installs, applications, pending, conversion_pct, capacity_mw, avg_kw, subsidy_cr, added_7d,
  untapped_mw, penetration_pct, gap_pct, expected_installs, installs_per_1k, coverage_flag, recs - for a member of a
  shared unit these are the UNIT's values (identical across its members); the adoption numbers, rank, tier and score
  are null where the tracker has no numbers (such a district keeps its own coverage_flag and the model's notes in recs);
  candidates, footprints, potential_mw, potential_gwh, ghi, yield, area_km2 (the district's own); farm_patches,
  farm_patches_all, farm_ha, farm_mw, farm_gwh; osm_panels, osm_plants; large_roofs, large_roofs_free;
  tracker_names, as_on; tiles [every tile holding any of its cells, roofs, farms or solar]; bbox [x0, y0, x1, y1].
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import farms  # noqa: E402
import model  # noqa: E402
import site_analysis as sa  # noqa: E402

sys.path.insert(0, str(ROOT / "src"))
import build_places  # noqa: E402
import india_common as ic  # noqa: E402
import solar_positions  # noqa: E402
import validation_common as vc  # noqa: E402

OUT = ROOT / "site" / "data"
APP_DATA = model.DATA          # app/data/ (or INDIA_SOLAR_APP_DATA, as app/model.py)
CITY_RADIUS_KM = 5.0
CITY_KINDS = ("city", "town")
# Files of the single-state site that the tiles and the place shards replaced: removed when found.
LEGACY = ("odisha.geojson", "cells.json", "roofs.json", "farms.json", "solar.json", "solar_geom.json", "places.json")
COPIED = ("districts.geojson", "states.geojson", "india.geojson")
# What site/js/app.js loads before its first paint (analysis.js openStore: the first four; app.js: states.json, india.geojson),
# and what it loads after it (state borders when the browser is idle, cities from the zoom that shows them).
START_FILES = ("meta.json", "districts.json", "districts.geojson", "tiles/index.json", "states.json", "india.geojson")
AFTER_FIRST_PAINT = ("states.geojson", "cities.json")
SOLAR_DIR = "solar"            # tiles/solar/<ty>_<tx>.json: the mapped solar of each tile, apart from its heavy sections
# gzip level for the reported transfer sizes: zlib's default, about what a static host (GitHub Pages, Render) sends for JSON;
# an estimate, the host chooses its own compression
GZIP_LEVEL = 6
CELL_COLS = ["id", "d", "n", "h", "a", "ha"]
ROOF_COLS = ["lat", "lon", "a", "d", "k", "r", "x0", "y0", "x1", "y1", "src"]
FARM_COLS = ["id", "lat", "lon", "x0", "y0", "x1", "y1", "ha", "d", "ok", "why", "slope", "sub_km", "kv", "prot",
             "plant_km", "shrub", "grass", "bare", "crop", "shape", "priv", "pub", "own_ev", "own_at"]
SOLAR_COLS = ["lat", "lon", "kind", "name", "type", "id", "d", "site", "pos", "m2"]
SUB_COLS = ["lat", "lon", "kv", "name"]
TIERS = ("High", "Medium", "Low")
# pos: where a solar point comes from (src/solar_positions.py pos_src)
POS = {"osm_outline": "o", "osm_bbox_centre": "b", "hand": "h"}
TRACKER_KEYS = ("installs", "applications", "capacity_mw", "households", "subsidy_cr", "as_on", "url",
                "installs_listed_districts", "installs_in_units", "state_level_only", "district_rows")
OFFICIAL_KEYS = ("installs", "households", "subsidy_cr", "as_on", "annexure_name")


def _dump(obj, path: Path) -> None:
    """Compact, deterministic UTF-8 JSON (NaN refused)."""
    ic.dump_json(obj, path)


def _r(x, nd):
    """Round for JSON; None for NaN / NA."""
    if x is None or x is pd.NA or (isinstance(x, (float, np.floating)) and not np.isfinite(x)):
        return None
    return round(float(x), nd)


def _i(x):
    return None if x is None or x is pd.NA or (isinstance(x, (float, np.floating)) and not np.isfinite(x)) else int(x)


def _lgd(v) -> str:
    """LGD district code as text ("" when the district has none; a CSV column with gaps reads as float)."""
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)) or str(v).strip() == "":
        return ""
    return str(int(v)) if isinstance(v, (float, np.floating)) and float(v).is_integer() else str(v).strip()


def _clean(x, nd: int = 4):
    """JSON-safe copy of a nested summary: numpy scalars to Python, floats rounded, NaN to None."""
    if isinstance(x, dict):
        return {str(k): _clean(v, nd) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [_clean(v, nd) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return _r(x, nd)
    if x is None or x is pd.NA:
        return None
    return x


def _tile_keys(lon, lat) -> np.ndarray:
    return np.asarray(ic.tile_key(np.asarray(lon, float), np.asarray(lat, float)), dtype=object)


def cell_tiles(cell_id, gm: dict) -> np.ndarray:
    """Tile of each grid cell, from its integer indices (a tile holds exactly tile_deg / grid_deg cells a side)."""
    cid = np.asarray(cell_id, dtype=np.int64)
    s, per = int(gm["id_stride"]), int(round(gm["tile_deg"] / gm["grid_deg"]))
    tx, ty = (cid % s) // per, (cid // s) // per
    return np.char.add(np.char.add(ty.astype(str), "_"), tx.astype(str)).astype(object)


def tile_sort_key(key: str) -> tuple[int, int]:
    ty, tx = key.split("_")
    return int(ty), int(tx)


def home_area_per_cell(data: dict, p: model.Params) -> pd.DataFrame:
    """Roof area of home-size candidate roofs per (cell, district): the part of rooftop_cells' roof_area_m2 that belongs to
    roofs under home_max_m2. Same filter as model.rooftop_cells (model._grid_mask), summed with numpy on one integer key
    (a pandas groupby with the categorical district would build every cell x district pair)."""
    g = data["grid"]
    keep, home = model._grid_mask(g, p)
    sel = keep & home
    if isinstance(g["district"].dtype, pd.CategoricalDtype):
        codes, names = g["district"].cat.codes.to_numpy()[sel], np.asarray(g["district"].cat.categories, dtype=object)
    else:
        codes, names = pd.factorize(g["district"].to_numpy()[sel], sort=True)
        names = np.asarray(names, dtype=object)
    nd = max(len(names), 1)
    key = g["cell_id"].to_numpy(dtype=np.int64)[sel] * nd + codes
    uk, inv = np.unique(key, return_inverse=True)
    area = np.bincount(inv, weights=g["area_m2"].to_numpy(dtype=float)[sel], minlength=len(uk))
    return pd.DataFrame({"cell_id": uk // nd, "district": names[uk % nd].astype(str), "home_area_m2": area})


def rooftop_table(data: dict, p: model.Params, didx: dict) -> pd.DataFrame:
    """The rooftop grid as the website stores it: one row per (cell, district), with tile and district index."""
    cells = model.rooftop_cells(data, p)[["cell_id", "district", "candidates", "home_roofs", "roof_area_m2"]]
    cells = cells.merge(home_area_per_cell(data, p), on=["cell_id", "district"], how="left")
    cells["home_area_m2"] = cells["home_area_m2"].fillna(0.0)
    cells["d"] = cells["district"].map(didx)
    if cells["d"].isna().any():
        raise ValueError(f"rooftop grid rows for districts outside the build: {sorted(set(cells.loc[cells['d'].isna(), 'district']))[:5]}")
    cells["d"] = cells["d"].astype(int)
    cells["tile"] = cell_tiles(cells["cell_id"], data["meta"]["rooftop_grid"])
    return cells.sort_values(["cell_id", "d"], kind="mergesort").reset_index(drop=True)


def farm_reason(patches: pd.DataFrame, fp: farms.FarmParams) -> np.ndarray:
    """The first default screening rule each patch fails ("" when it passes), in the order the website explains them."""
    rules = [("size", patches["area_ha"] < fp.min_area_ha),
             ("crop", (patches["share_crop_pct"] > fp.max_crop_share_pct) if fp.land_basis == "open" else False),
             ("slope", patches["slope_p90_pct"] > fp.max_slope_pct),
             ("substation", patches["dist_substation_km"] > fp.max_substation_km),
             ("protected", patches["in_protected"].astype(bool) if fp.exclude_protected else False),
             ("plant", patches["dist_solar_plant_km"] < fp.min_dist_solar_plant_km)]
    why = np.full(len(patches), "", dtype=object)
    for name, fail in reversed(rules):
        why = np.where(np.asarray(fail, dtype=bool) & np.ones(len(patches), bool), name, why)
    return why


def farm_rows(fd: dict, fp: farms.FarmParams, screened: pd.DataFrame, didx: dict) -> tuple[list, list, pd.DataFrame]:
    """Every patch of the default land basis with its verdict (rows, tiles) and the patches of the basis."""
    patches = fd["patches"]
    allp = patches[patches["land_basis"] == fp.land_basis].copy()
    passed = set(screened["patch_id"].astype(int))
    why = farm_reason(allp, fp)
    ok = allp["patch_id"].astype(int).isin(passed).to_numpy()
    bad = ok == (why != "")
    if bad.any():
        raise ValueError(f"patches {allp.loc[bad, 'patch_id'].tolist()[:5]}: screening verdict and reason disagree")
    outl = json.loads((APP_DATA / "farm_outlines.json").read_text(encoding="utf-8"))["outlines"]
    own = pd.read_csv(APP_DATA / "farm_ownership.csv", keep_default_na=False).set_index("patch_id")
    rows = []
    for r, k, w in zip(allp.itertuples(), ok, why):
        pid = int(r.patch_id)
        shape = outl.get(str(pid)) if k else None        # None: the map shows a marker only, never a box
        o = own.loc[pid] if k and pid in own.index else None
        rows.append([pid, _r(r.lat, 5), _r(r.lon, 5), _r(r.xmin, 5), _r(r.ymin, 5), _r(r.xmax, 5), _r(r.ymax, 5),
                     _r(r.area_ha, 2), didx[r.district], int(k), str(w), _r(r.slope_p90_pct, 1),
                     _r(r.dist_substation_km, 2), _r(r.substation_kv, 1), int(bool(r.in_protected)),
                     _r(r.dist_solar_plant_km, 2), _r(r.share_shrub_pct, 1), _r(r.share_grass_pct, 1),
                     _r(r.share_bare_pct, 1), _r(r.share_crop_pct, 1), shape,
                     None if o is None else _r(o["private_pct"], 1), None if o is None else _r(o["public_pct"], 1),
                     "" if o is None else str(o["evidence"]), "" if o is None else str(o["basis"])])
    return rows, list(_tile_keys(allp["lon"], allp["lat"])), allp


def solar_rows(osm: pd.DataFrame, didx: dict) -> tuple[list, list]:
    kind = {"plant": "plant", "rooftop": "rooftop"}
    rows = [[_r(o.lat, 7), _r(o.lon, 7), kind.get(o.kind, "panels"), "" if pd.isna(o.name) else str(o.name),
             str(o.osm_type), int(o.osm_id), didx[o.district], int(o.site_id) if pd.notna(o.site_id) else None,
             POS[o.pos_src], _r(o.area_m2, 0) if pd.notna(o.area_m2) else None]
            for o in osm.itertuples()]
    return rows, list(_tile_keys(osm["lon"], osm["lat"]))


def solar_outlines(osm: pd.DataFrame, tiles: list) -> dict[str, list]:
    """Outline features of the OSM solar rows (app/data/osm_solar_geom.geojson), grouped by the tile of their row."""
    geom = json.loads((APP_DATA / "osm_solar_geom.geojson").read_text(encoding="utf-8"))
    where = {(str(t), int(i)): k for t, i, k in zip(osm["osm_type"], osm["osm_id"], tiles)}
    out: dict[str, list] = {}
    for f in geom["features"]:
        k = (str(f["properties"]["osm_type"]), int(f["properties"]["osm_id"]))
        if k in where:
            out.setdefault(where[k], []).append({"type": "Feature", "properties": {"type": k[0], "id": k[1]},
                                                 "geometry": f["geometry"]})
    return out


def cities(places: pd.DataFrame, osm: pd.DataFrame) -> list[list]:
    """Cities and towns with the number of OSM-mapped solar features within CITY_RADIUS_KM.
    Row: [name, lat, lon, kind, district index, osm panels (any generator), osm plants]."""
    kinds = build_places.KINDS
    big = places[places["kind"].isin([kinds.index(k) for k in CITY_KINDS])]
    plant = osm["kind"].eq("plant").to_numpy()
    lat, lon = osm["lat"].to_numpy(float), osm["lon"].to_numpy(float)
    order = np.argsort(lat, kind="stable")
    slat = lat[order]
    dlat = CITY_RADIUS_KM / 110.0
    out = []
    for r in big.itertuples():
        lo, hi = np.searchsorted(slat, r.lat - dlat, "left"), np.searchsorted(slat, r.lat + dlat, "right")
        idx = order[lo:hi]
        near = sa.haversine_km(r.lat, r.lon, lat[idx], lon[idx]) <= CITY_RADIUS_KM
        out.append([r.name, float(r.lat), float(r.lon), kinds[r.kind], int(r.d),
                    int((near & ~plant[idx]).sum()), int((near & plant[idx]).sum())])
    return out


def _bbox(geometry: dict) -> list[float]:
    polys = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    xs = [x for p in polys for ring in p for x, _ in ring]
    ys = [y for p in polys for ring in p for _, y in ring]
    return [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]


def bboxes(path: Path, key: str) -> dict[str, list[float]]:
    gj = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, list[float]] = {}
    for f in gj["features"]:
        b, k = _bbox(f["geometry"]), f["properties"][key]
        o = out.get(k)
        out[k] = b if o is None else [min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])]
    return out


# ---------------------------------------------------------------- ranking units (app/model.py)
def unit_columns(df: pd.DataFrame) -> pd.DataFrame:
    """rank_unit, unit_districts, unit_shared, unit_candidates, unit_potential_mw as app/model.py writes them. A model
    without ranking units (every listed district is its own unit) gets the equivalent values; nothing is invented for a
    district the model leaves unlisted."""
    df = df.copy()
    listed = df["listed"].astype(bool)
    if "rank_unit" not in df.columns:
        df["rank_unit"] = np.where(listed, df["district"], "")
    df["rank_unit"] = df["rank_unit"].fillna("").astype(str)
    has = df["rank_unit"] != ""
    if "unit_districts" not in df.columns:
        df["unit_districts"] = [[d] if h else [] for d, h in zip(df["district"], has)]
    df["unit_districts"] = [list(u) if isinstance(u, (list, tuple, np.ndarray)) else [] for u in df["unit_districts"]]
    if "unit_shared" not in df.columns:
        df["unit_shared"] = [len(u) > 1 for u in df["unit_districts"]]
    if "unit_candidates" not in df.columns:
        df["unit_candidates"] = np.where(has, df["candidates"], np.nan)
    if "unit_potential_mw" not in df.columns:
        df["unit_potential_mw"] = np.where(has, df["potential_mw"], np.nan)
    return df


def adoption_block(df: pd.DataFrame) -> dict:
    """Adoption totals counting every ranking unit once (the first row of each unit carries the unit's values)."""
    u = df[df["rank_unit"] != ""].drop_duplicates("rank_unit")
    tiers = {t: int((u["priority_tier"] == t).sum()) for t in TIERS}
    if not len(u):        # no tracker numbers anywhere here: missing, not zero
        return {"ranking_units": 0, "potential_mw_listed": 0.0, "installed_mw": None, "installs": None,
                "applications": None, "pending": None, "penetration_pct": None, "tiers": tiers}
    pot = float(u["unit_potential_mw"].sum())
    cap = float(u["capacity_mw"].sum())
    return {"ranking_units": int(len(u)), "potential_mw_listed": pot, "installed_mw": cap,
            "installs": float(u["installs"].sum()), "applications": float(u["applications"].sum()),
            "pending": float(u["pending"].sum()), "penetration_pct": cap / pot * 100 if pot > 0 else None,
            "tiers": tiers}


def check_against_summary(block: dict, ref: dict | None, where: str) -> None:
    """The model's own totals (app/model.py summary) must equal the unit-once sums; a summary that adds the member rows
    of a shared unit, or a key the model does not give, is reported, not silently mixed."""
    if not ref:
        return
    pairs = [("installs", "installs"), ("applications", "applications"), ("installed_mw", "installed_mw")]
    for mine, theirs in pairs:
        if theirs in ref and ref[theirs] is not None and block[mine] is not None:
            a, b = float(block[mine]), float(ref[theirs])
            if np.isfinite(b) and abs(a - b) > 1e-6 * max(1.0, abs(b)):
                raise ValueError(f"{where}: {mine} counting each ranking unit once is {a}, app/model.py says {b}")


def build(out: Path = OUT) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name in LEGACY:
        (out / name).unlink(missing_ok=True)
    tiles_dir = out / "tiles"
    if tiles_dir.exists():
        shutil.rmtree(tiles_dir)
    tiles_dir.mkdir()

    data = model.load_data()
    p, fp = model.Params(), farms.FarmParams()
    fd = farms.load_farm_data()
    m, fmeta = data["meta"], fd["meta"]
    gm = dict(m["rooftop_grid"])
    for k, v in (("id_stride", ic.ID_STRIDE), ("tile_deg", ic.TILE_DEG)):
        if gm.get(k, v) != v:
            raise ValueError(f"app/data/meta.json rooftop_grid {k} = {gm.get(k)} differs from india_common ({v})")
        gm[k] = v
    areas = data["areas"]
    names = build_places.district_order(areas)
    didx = {d: i for i, d in enumerate(names)}
    states = build_places.state_order(areas["state"])
    sidx = {s: i for i, s in enumerate(states)}
    state_of = areas.set_index("district")["state"]
    info = areas.set_index("district")
    solar_res = data["solar"].set_index("district")
    if sorted(solar_res.index) != sorted(names):
        raise ValueError("districts differ between district_areas.csv and solar_resource.csv")

    # ---- the heavy layers, each row with its tile ----
    cells = rooftop_table(data, p, didx)
    big = model.big_roofs(data, p)
    roof_rows = [[_r(b.lat, 6), _r(b.lon, 6), _r(b.area_in_meters, 1), didx[b.district], int(bool(b.known_solar_osm)),
                  int(b.rank_in_district), _r(b.xmin, 6), _r(b.ymin, 6), _r(b.xmax, 6), _r(b.ymax, 6), str(b.bf_source)]
                 for b in big.itertuples()]
    roof_tiles = list(_tile_keys(big["lon"], big["lat"]))
    screened = farms.screen(fd["patches"], fp, data["solar"], p.performance_ratio)
    frows, ftiles, allp = farm_rows(fd, fp, screened, didx)
    osm = data["osm_solar"]
    srows, stiles = solar_rows(osm, didx)
    sgeom = solar_outlines(osm, stiles)

    # ---- tiles: per 1-degree square, the heavy sections in one file and the mapped solar in another (each written only
    # when it holds a row), so drawing mapped solar for the view never downloads the rooftop grid, roofs and farms ----
    by = {"roofs": {}, "farms": {}, "solar": {}}
    for sec, rows, keys in (("roofs", roof_rows, roof_tiles), ("farms", frows, ftiles), ("solar", srows, stiles)):
        for row, k in zip(rows, keys):
            by[sec].setdefault(k, []).append(row)
    cell_groups = {k: g for k, g in cells.groupby("tile", sort=False)}
    keys = sorted(set(cell_groups) | set(by["roofs"]) | set(by["farms"]) | set(by["solar"]) | set(sgeom),
                  key=tile_sort_key)
    solar_dir = tiles_dir / SOLAR_DIR
    solar_dir.mkdir()
    index = {}
    for k in keys:
        c = cell_groups.get(k, cells.iloc[:0])
        ty, tx = tile_sort_key(k)
        x0, y0 = gm["lon0"] + tx * gm["tile_deg"], gm["lat0"] + ty * gm["tile_deg"]
        bounds = [x0, y0, x0 + gm["tile_deg"], y0 + gm["tile_deg"]]
        heavy = {"tile": k, "bounds": bounds,
                 "cells": {"cols": CELL_COLS, "id": c["cell_id"].astype(int).tolist(), "d": c["d"].astype(int).tolist(),
                           "n": c["candidates"].astype(int).tolist(), "h": c["home_roofs"].astype(int).tolist(),
                           "a": c["roof_area_m2"].round().astype(int).tolist(),
                           "ha": c["home_area_m2"].round().astype(int).tolist()},
                 "roofs": {"cols": ROOF_COLS, "rows": by["roofs"].get(k, [])},
                 "farms": {"cols": FARM_COLS, "rows": by["farms"].get(k, [])}}
        solar = {"tile": k, "bounds": bounds,
                 "solar": {"cols": SOLAR_COLS, "rows": by["solar"].get(k, [])},
                 "solar_geom": {"type": "FeatureCollection", "features": sgeom.get(k, [])}}
        counts = [len(c), len(heavy["roofs"]["rows"]), len(heavy["farms"]["rows"]), len(solar["solar"]["rows"]),
                  len(solar["solar_geom"]["features"])]
        sizes_ = []
        for doc, path, has in ((heavy, tiles_dir / f"{k}.json", any(counts[:3])),
                               (solar, solar_dir / f"{k}.json", any(counts[3:]))):
            if has:
                _dump(doc, path)
            sizes_.append(path.stat().st_size if has else 0)
        index[k] = counts + sizes_
    _dump({"tile_deg": gm["tile_deg"], "lon0": gm["lon0"], "lat0": gm["lat0"],
           "cols": ["cells", "roofs", "farms", "solar", "outlines", "bytes", "solar_bytes"], "tiles": index},
          tiles_dir / "index.json")

    # tiles of each district: every tile holding any of its cells, roofs, farms or solar
    dtiles: dict[int, set] = {i: set() for i in range(len(names))}
    for d, k in zip(cells["d"].to_numpy(), cells["tile"].to_numpy()):
        dtiles[int(d)].add(k)
    for rows, tkeys, col in ((roof_rows, roof_tiles, 3), (frows, ftiles, 8), (srows, stiles, 6)):
        for row, k in zip(rows, tkeys):
            dtiles[row[col]].add(k)

    # ---- per-district stats (app/model.py at default settings) ----
    df, summary = model.compute(data, p)
    df = unit_columns(df)
    ft = farms.district_totals(screened, names).set_index("district")
    allp_n = allp.groupby("district")["patch_id"].count()
    osm_n = osm.groupby(["district", osm["kind"].eq("plant")]).size()
    big_n = big.groupby("district").size()
    big_free = big[~big["known_solar_osm"].astype(bool)].groupby("district").size()
    dbox = bboxes(APP_DATA / "districts.geojson", "district")
    sbox = bboxes(APP_DATA / "states.geojson", "state")
    dist = {}
    for r in df.set_index("district").reindex(names).reset_index().itertuples():
        k = r.district
        dist[k] = {
            "name": str(info.loc[k, "name"]) if "name" in info.columns and pd.notna(info.loc[k, "name"]) else k,
            "state": r.state, "lgd": _lgd(info.loc[k, "lgd"]) if "lgd" in info.columns else "",
            "listed": bool(r.listed), "rank_unit": r.rank_unit, "unit_districts": list(r.unit_districts),
            "unit_shared": bool(r.unit_shared), "unit_candidates": _i(r.unit_candidates),
            "unit_potential_mw": _r(r.unit_potential_mw, 1),
            "rank": _i(r.priority_rank), "state_rank": _i(r.state_rank),
            "tier": r.priority_tier if isinstance(r.priority_tier, str) else None, "score": _r(r.priority_score, 1),
            "installs": _r(r.installs, 0), "applications": _r(r.applications, 0), "pending": _r(r.pending, 0),
            "conversion_pct": _r(r.conversion_pct, 1), "capacity_mw": _r(r.capacity_mw, 1), "avg_kw": _r(r.avg_system_kw, 2),
            "subsidy_cr": _r(r.subsidy_cr, 2), "added_7d": _r(r.added_7d, 0), "untapped_mw": _r(r.untapped_mw, 1),
            "penetration_pct": _r(r.penetration_pct, 2), "gap_pct": _r(r.adoption_gap_pct, 1),
            "expected_installs": _r(r.expected_installs, 0), "installs_per_1k": _r(r.installs_per_1k_candidates, 2),
            "coverage_flag": None if pd.isna(r.coverage_flag) else bool(r.coverage_flag),
            "recs": list(r.recommendations) if isinstance(r.recommendations, (list, tuple)) else [],
            "candidates": int(r.candidates), "footprints": int(r.all_footprints),
            "potential_mw": _r(r.potential_mw, 1), "potential_gwh": _r(r.potential_gwh, 1),
            "ghi": _r(r.ghi_kwh_m2_day, 4), "yield": _r(r.yield_kwh_per_kwp, 0), "area_km2": _r(r.area_km2, 0),
            "farm_patches": int(ft.loc[k, "patches"]), "farm_patches_all": int(allp_n.get(k, 0)),
            "farm_ha": _r(ft.loc[k, "area_ha"], 0), "farm_mw": _r(ft.loc[k, "capacity_mw"], 1),
            "farm_gwh": _r(ft.loc[k, "generation_gwh"], 1),
            "osm_panels": int(osm_n.get((k, False), 0)), "osm_plants": int(osm_n.get((k, True), 0)),
            "large_roofs": int(big_n.get(k, 0)), "large_roofs_free": int(big_free.get(k, 0)),
            "tracker_names": "" if not isinstance(getattr(r, "tracker_names", None), str) else r.tracker_names,
            "as_on": getattr(r, "as_on", None) if isinstance(getattr(r, "as_on", None), str) else None,
            "tiles": sorted(dtiles[didx[k]], key=tile_sort_key), "bbox": dbox[k],
        }
    cols = ["district"] + list(dist[names[0]])
    _dump({"cols": cols, "rows": [[k] + list(dist[k].values()) for k in names]}, out / "districts.json")

    # ---- per-state and national blocks ----
    official, tracker = m["official"], m["tracker"]
    fst = farms.state_totals(screened, states).set_index("state")
    allp_s = allp.groupby("state")["patch_id"].count() if "state" in allp.columns else pd.Series(dtype=int)

    def block(g: pd.DataFrame) -> dict:
        b = {"districts": int(len(g)), "districts_ranked": int((g["rank_unit"] != "").sum()),
             "districts_in_shared_units": int(g["unit_shared"].astype(bool).sum()),
             "districts_not_listed": int((g["rank_unit"] == "").sum()),
             "candidates": int(g["candidates"].sum()), "all_footprints": int(g["all_footprints"].sum()),
             "potential_mw": float(g["potential_mw"].sum()), "potential_gwh": float(g["potential_gwh"].sum())}
        b.update(adoption_block(g))
        b["coverage_flagged"] = sorted(g.loc[g["coverage_flag"].fillna(False).astype(bool), "district"])
        ks = set(g["district"])
        b.update({"large_roofs": int(big["district"].isin(ks).sum()),
                  "large_roofs_free": int((big["district"].isin(ks) & ~big["known_solar_osm"].astype(bool)).sum()),
                  "osm_panels": int((osm["district"].isin(ks) & ~osm["kind"].eq("plant")).sum()),
                  "osm_plants": int((osm["district"].isin(ks) & osm["kind"].eq("plant")).sum())})
        return b

    by_state = summary.get("by_state", {}) if isinstance(summary, dict) else {}
    sjson = {}
    for s in states:
        g = df[df["state"] == s]
        b = block(g)
        check_against_summary(b, by_state.get(s), f"state {s}")
        b.update({"farm_patches": int(fst.loc[s, "patches"]), "farm_patches_all": int(allp_s.get(s, 0)),
                  "farm_ha": float(fst.loc[s, "area_ha"]), "farm_mw": float(fst.loc[s, "capacity_mw"]),
                  "farm_gwh": float(fst.loc[s, "generation_gwh"])})
        o, t = official["states"].get(s, {}), tracker["states"].get(s, {})
        b["official"] = {k: o.get(k) for k in OFFICIAL_KEYS if k in o}
        b["tracker"] = {**{k: t.get(k) for k in TRACKER_KEYS if k in t}, "label": "third-party"}
        u = g[g["rank_unit"] != ""].drop_duplicates("rank_unit")
        u = u.assign(_sr=u["state_rank"].astype("float64")).sort_values(["_sr", "rank_unit"], na_position="last")
        b["units"] = [[r.rank_unit, [didx[x] for x in r.unit_districts], _i(r.priority_rank), _i(r.state_rank),
                       r.priority_tier if isinstance(r.priority_tier, str) else None, _r(r.priority_score, 1)]
                      for r in u.itertuples()]
        b["top_unit"] = b["units"][0][0] if b["units"] and b["units"][0][3] is not None else None
        b.update({"code": ic.CODE_OF_STATE[s], "index": sidx[s], "bbox": sbox.get(s)})
        sjson[s] = _clean(b)
    _dump(sjson, out / "states.json")

    india = block(df)
    check_against_summary(india, summary, "India")
    india.update({"states": len(states), "farm_patches": int(len(screened)), "farm_patches_all": int(len(allp)),
                  "farm_ha": float(screened["area_ha"].sum()), "farm_mw": float(screened["capacity_mw"].sum()),
                  "farm_gwh": float(screened["generation_gwh"].sum())})
    for k in ("fit", "spearman_buildings_vs_installs", "spearman_score_vs_buildings", "top10_overlap_with_naive",
              "coverage_median_footprints_per_km2", "adoption_basis"):
        if k in summary:
            india[k] = summary[k]
    osum = lambda k: sum(float(official["states"][s][k]) for s in states if official["states"].get(s, {}).get(k) is not None)  # noqa: E731
    tsum = lambda k: sum(float(tracker["states"][s][k]) for s in states if tracker["states"].get(s, {}).get(k) is not None)  # noqa: E731
    india["official"] = {"installs": osum("installs"), "households": osum("households"), "subsidy_cr": osum("subsidy_cr"),
                         "as_on": official.get("as_on"), "source": official.get("source"), "url": official.get("url"),
                         "sha256": official.get("sha256"), "states": sum(1 for s in states if s in official["states"])}
    t_as_on = sorted({tracker["states"][s].get("as_on") for s in states if s in tracker["states"]} - {None})
    india["tracker"] = {"installs": tsum("installs"), "applications": tsum("applications"),
                        "capacity_mw": tsum("capacity_mw"), "households": tsum("households"),
                        "subsidy_cr": tsum("subsidy_cr"), "installs_in_units": tsum("installs_in_units"),
                        "as_on": t_as_on[-1] if t_as_on else None, "as_on_range": t_as_on[:1] + t_as_on[-1:],
                        "source": tracker.get("source"), "url": tracker.get("base_url"), "label": "third-party",
                        "note": tracker.get("note")}

    # ---- substations, cities, places ----
    subs = fd["substations"]
    _dump({"cols": SUB_COLS,
           "rows": [[_r(s.lat, 5), _r(s.lon, 5), _r(s.kv, 1) if pd.notna(s.kv) else None,
                     "" if pd.isna(s.name) else str(s.name)] for s in subs.itertuples()]}, out / "subs.json")
    _dump({"cols": ["lat", "lon", "plant"],
           "rows": [[_r(r[0], 5), _r(r[1], 5), int(r[2] == "plant")] for k in keys for r in by["solar"].get(k, [])]},
          out / "solar_points.json")
    places = build_places.load_places(names)
    pl = build_places.build(out, names, places, app_data=APP_DATA)
    _dump({"cols": ["name", "lat", "lon", "kind", "d", "osm_panels", "osm_plants"], "rows": cities(places, osm)},
          out / "cities.json")

    # ---- meta ----
    outl = json.loads((APP_DATA / "farm_outlines.json").read_text(encoding="utf-8"))
    own_meta = json.loads((APP_DATA / "farm_ownership_meta.json").read_text(encoding="utf-8"))
    val = json.loads(vc.SUMMARY_JSON.read_text(encoding="utf-8")) if vc.SUMMARY_JSON.exists() else None
    fsrc = fmeta.get("sources", {})
    osm_m = m.get("osm", {})
    _dump({"built_from": "src/build_site.py (app/model.py, app/farms.py, default assumptions)",
           "params": p.as_dict(), "farm_params": fp.as_dict(),
           "grid": {k: gm[k] for k in ("grid_deg", "lon0", "lat0", "id_stride", "tile_deg", "big_min_m2", "top_n")},
           "tiles": {"dir": "tiles/", "solar_dir": f"tiles/{SOLAR_DIR}/", "index": "tiles/index.json",
                     "cols": {"cells": CELL_COLS, "roofs": ROOF_COLS, "farms": FARM_COLS, "solar": SOLAR_COLS}},
           "max_radius_km": sa.MAX_RADIUS_KM, "city_radius_km": CITY_RADIUS_KM, "states_and_uts": sa.STATES_AND_UTS,
           "states": [{"code": ic.CODE_OF_STATE[s], "name": s} for s in states],
           "districts": names, "district_state": [sidx[state_of[d]] for d in names],
           "ghi": [_r(solar_res.loc[d, "ghi_kwh_m2_day"], 4) for d in names],
           "india": _clean(india),
           "as_on": {"osm": osm_m.get("snapshot"), "tracker": india["tracker"]["as_on"],
                     "official": official.get("as_on"), "farms": fmeta.get("built"),
                     "buildings": m.get("rooftop_grid", {}).get("built")},
           "sources": sources_block(m, fsrc, official, tracker, india["tracker"]["as_on"], pl_source(out)),
           "roof_filter": model.big_roof_removals(data, p),
           "farm_ha_per_mw_source": "MNRE Lok Sabha reply, PIB release 1941142 (20 Jul 2023): about four acres per MW",
           "farm_floor": {k: fmeta.get("floor", {}).get(k) for k in ("min_patch_ha", "rule")},
           "farm_outlines": {"built": outl.get("built"), **outl.get("checks", {})},
           "farm_ownership": {k: own_meta.get(k) for k in ("osm_base", "osm_areas_used", "sites", "sites_private",
                                                            "sites_public", "caveat")},
           "validation": val,
           "notes": ["Rooftop potential and farm potential are separate metrics and are never added together.",
                     "District adoption numbers are from a third-party tracker; the official anchor is the state-wise "
                     "Lok Sabha USQ 1698 annexure (MNRE).",
                     "Districts the tracker counts together are ranked as one unit: their adoption, score, rank, tier and "
                     "advice are the unit's, shown on each member district.",
                     "Land outside every OpenStreetMap district in this map has no data."]},
          out / "meta.json")

    # ---- boundaries (copied) ----
    for name in COPIED:
        shutil.copyfile(APP_DATA / name, out / name)

    # ---- Review mode: what to label and how (labels are made in the browser and downloaded as CSV) ----
    def sample(path, id_cols):
        if not Path(path).exists():
            return {"cols": id_cols, "rows": []}
        s = vc.read_sample(path)
        return {"cols": id_cols, "rows": s[id_cols].values.tolist()}

    _dump({"roof": {"sample": sample(vc.ROOF_CSV, vc.ROOF_ID_COLUMNS), "columns": vc.ROOF_COLUMNS,
                    "labels": {k: list(v) for k, v in vc.ROOF_LABELS.items()}},
           "farm": {"sample": sample(vc.FARM_CSV, vc.FARM_ID_COLUMNS), "columns": vc.FARM_COLUMNS,
                    "labels": {k: list(v) for k, v in vc.FARM_LABELS.items()}},
           "corrections": {"columns": solar_positions.CORR_COLUMNS, "actions": list(solar_positions.ACTIONS),
                           "kinds": list(solar_positions.KINDS), "lat_range": list(solar_positions.LAT_RANGE),
                           "lon_range": list(solar_positions.LON_RANGE),
                           "file": "data/corrections/solar_corrections.csv"},
           "roof_exclusions": {"columns": model.ROOF_EXCL_COLUMNS, "reasons": list(model.ROOF_EXCL_REASONS),
                               "file": f"app/data/{model.ROOF_EXCLUSIONS_FILE}",
                               "rows": [[_r(v, 6) if c in ("lat", "lon") else _r(v, 1) if c == "area_in_meters" else str(v)
                                         for c, v in zip(model.ROOF_EXCL_COLUMNS, r)]
                                        for r in data["roof_exclusions"][model.ROOF_EXCL_COLUMNS].itertuples(index=False)]}},
          out / "review.json")
    return {"districts": len(names), "states": len(states), "cells": int(len(cells)), "roofs": len(roof_rows),
            "farms": len(frows), "farms_pass": int(len(screened)), "solar": len(srows),
            "solar_outlines": sum(len(v) for v in sgeom.values()), "subs": int(len(subs)), "tiles": len(keys),
            "places_index": pl["index_rows"], "places_shards": pl["shard_files"]}


def sources_block(m: dict, fsrc: dict, official: dict, tracker: dict, tracker_as_on, places: str) -> dict:
    """Sources for the About panel: {key: {name, licence, url, as_on, label, attribution, ...}} from app/data/meta.json and
    farm_meta.json "sources" (the farm layer's entries add their fields where the same source is already listed)."""
    osm_m = m.get("osm", {})
    out = {
        "buildings": {"name": m["buildings"]["source"], "licence": m["buildings"]["licence"]},
        "boundaries": {"name": m["boundaries"]["source"], "licence": m["boundaries"]["licence"],
                       "outline": m["boundaries"].get("outline")},
        "osm": {"name": "OpenStreetMap, " + osm_m.get("extract", {}).get("file", ""),
                "url": osm_m.get("extract", {}).get("url"), "licence": osm_m.get("licence"), "as_on": osm_m.get("snapshot")},
        "solar_resource": {"name": "; ".join(m["solar"]["source"]), "api": "; ".join(m["solar"]["api"]),
                           "range": "; ".join(m["solar"]["range"])},
        "official": {"name": official.get("source"), "url": official.get("url"), "as_on": official.get("as_on")},
        "tracker": {"name": tracker.get("source"), "url": tracker.get("base_url"), "as_on": tracker_as_on,
                    "label": "third-party", "note": tracker.get("note")},
        "places": {"name": places},
    }
    for k, v in fsrc.items():
        if not isinstance(v, dict) or k == "osm_solar_plants":     # a file of this build, not a source of its own
            continue
        entry = out.setdefault(k, {})
        for f in ("name", "url", "licence", "licence_url", "attribution", "copyright_url", "notice", "disclaimer",
                  "trademarks", "accuracy", "note"):
            if entry.get(f) is None and isinstance(v.get(f), str):
                entry[f] = v[f]
    return out


def pl_source(out: Path) -> str:
    return json.loads((Path(out) / "places" / "index.json").read_text(encoding="utf-8"))["source"]


def gzip_size(path: Path) -> int:
    """Bytes of the file gzip-compressed at GZIP_LEVEL (mtime 0: the same bytes every time)."""
    return len(gzip.compress(Path(path).read_bytes(), compresslevel=GZIP_LEVEL, mtime=0))


def sizes(folder: Path = OUT) -> dict:
    """Bytes of every file under site/data, grouped as the website loads them. initial_bytes: exactly the files the page
    loads before its first paint (START_FILES; a missing one is an error), as JSON text (what the browser parses), and
    initial_gzip_bytes, the same compressed at GZIP_LEVEL (about what a static host sends)."""
    folder = Path(folder)
    stat = lambda paths: sorted(f.stat().st_size for f in paths)  # noqa: E731
    tiles = stat((folder / "tiles").glob("*_*.json"))
    solar = stat((folder / "tiles" / SOLAR_DIR).glob("*_*.json"))
    shards = stat(f for f in (folder / "places").glob("*.json") if f.name != "index.json")
    files = {f.relative_to(folder).as_posix(): f.stat().st_size for f in sorted(folder.rglob("*.json")) if f.is_file()}
    files.update({f.relative_to(folder).as_posix(): f.stat().st_size for f in sorted(folder.glob("*.geojson"))})
    missing = [f for f in START_FILES + AFTER_FIRST_PAINT if f not in files]
    if missing:
        raise FileNotFoundError(f"{folder}: no {missing}")
    gz = {f: gzip_size(folder / f) for f in START_FILES}
    med = lambda v: v[len(v) // 2] if v else 0  # noqa: E731
    group = lambda v: {"n": len(v), "total": sum(v), "max": v[-1] if v else 0, "median": med(v)}  # noqa: E731
    return {"initial_bytes": sum(files[f] for f in START_FILES), "initial_gzip_bytes": sum(gz.values()),
            "first": {f: files[f] for f in START_FILES}, "first_gzip": gz,
            "after_first_paint": {f: files[f] for f in AFTER_FIRST_PAINT},
            "total_bytes": sum(files.values()), "tiles": group(tiles), "solar_tiles": group(solar),
            "place_shards": group(shards), "largest": sorted(files.items(), key=lambda kv: -kv[1])[:8]}


if __name__ == "__main__":
    os.chdir(ROOT)
    print(build())
    s = sizes()
    print(f"before the first paint {s['initial_bytes'] / 1e6:.2f} MB of JSON ({s['initial_gzip_bytes'] / 1e6:.2f} MB gzip); "
          f"all of site/data {s['total_bytes'] / 1e6:.1f} MB")
    print("first:", {k: f"{v / 1e3:.0f} kB" for k, v in s["first"].items()})
    print("after the first paint:", {k: f"{v / 1e3:.0f} kB" for k, v in s["after_first_paint"].items()})
    for name, t in (("tiles", s["tiles"]), ("solar tiles", s["solar_tiles"])):
        print(f"{name}: {t['n']}, total {t['total'] / 1e6:.1f} MB, max {t['max'] / 1e3:.0f} kB, median {t['median'] / 1e3:.0f} kB")
    print(f"place shards: {s['place_shards']['n']}, total {s['place_shards']['total'] / 1e6:.1f} MB, "
          f"max {s['place_shards']['max'] / 1e3:.0f} kB, median {s['place_shards']['median'] / 1e3:.0f} kB")
    print("largest files:", [(k, f"{v / 1e3:.0f} kB") for k, v in s["largest"]])
