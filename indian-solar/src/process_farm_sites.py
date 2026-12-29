"""Ground-mounted solar screening for India, state by state: WorldCover land cover + Copernicus DEM slope + OpenStreetMap
grid context -> candidate land patches (plan D3: the method and thresholds of the single-state version, unchanged).

Method (all thresholds are in THRESHOLDS below and are copied into app/data/farm_meta.json):
 1. Grid: each state or union territory on its own 100 m grid (1 ha cells) in its own Albers equal-area projection
    (india_common.state_aea of the bounds of its districts; farm_common.state_grid). A cell belongs to the state when its
    centre lies inside one of the state's districts (data/processed/districts.parquet, OpenStreetMap districts).
 2. Land cover: every 10 m WorldCover pixel is assigned to the cell that contains its centre (exact projection of each pixel
    centre, read in windows by a process pool so memory stays small). Per cell we count shrubland (20), grassland (30),
    cropland (40), bare/sparse (60), "excluded" = tree (10) + built-up (50) + water (80) + herbaceous wetland (90) +
    mangroves (95), and other valid classes (snow 70, moss 100). No-data pixels are ignored.
 3. Slope: Copernicus DEM GLO-90 tiles around the state, mosaicked on their own pixel lattice (a virtual mosaic, so no
    mosaic array is held) and reprojected to the grid (bilinear); slope in percent = 100 x |gradient|, central
    differences on the 100 m grid.
 4. Cells whose centre lies in an OSM water polygon (natural=water, landuse=reservoir) are dropped: WorldCover often shows
    dry riverbeds and reservoir drawdown zones as bare ground or grass.
    A cell is eligible for basis
      open       when shrub + grass + bare >= 50 % of its valid pixels and excluded < 50 %,
      open+crop  when shrub + grass + bare + crop >= 50 % and excluded < 50 % (cropland: agrivoltaic / stilt only),
    and its slope is at most THRESHOLDS["cell_max_slope_pct"] (a loose cap; app/farms.py does the real filtering).
 5. Eligible cells are joined 8-connected into patches. A component larger than split_component_ha is cut along a
    split_block_km grid so one row never stands for a whole plain of farmland. Patches end at the state border.
 6. Per patch: area_ha = sum over its cells of (eligible pixels / valid pixels) x 1 ha; land-cover shares over all valid
    pixels in its cells; mean and nearest-rank 90th-percentile cell slope; the shortest distance from any of its cell
    centres to an OSM substation (railway traction, industrial and zero-voltage ones excluded; a point mapped twice
    counts once, as its highest tagged voltage) and that substation's kv (osm_extract.parse_kv, missing when the tag
    gives no voltage above 0), an OSM power line
    (densified every 50 m) and an existing solar plant (app/data/osm_solar.csv, kind == plant), all taken from the
    NATIONAL layers so a patch near a state border sees its real nearest feature; whether any cell touches an OSM
    protected area; the district that contains its area-weighted centroid (if the centroid falls outside the state's
    districts, the district holding most of its cells).
 7. patch_id = state number (position in india_common.STATES, 1-36) x ID_BASE + rank within the state, ranked by land basis,
    district, area (largest first), lat, lon. Unique across India and stable for given inputs.
Patches under min_patch_ha (1 ha) are dropped here; src/build_farm_data.py applies the national floor for app/data.

Inputs:  data/raw/worldcover/*.tif, data/raw/dem/*.tif (src/fetch_worldcover.py, src/fetch_dem.py),
         data/processed/districts.parquet, data/processed/osm/{substations,lines,protected,water}.parquet (OSM step),
         app/data/osm_solar.csv (kind == "plant"; until it exists, data/processed/osm/solar.parquet, same OSM features)
Outputs: data/processed/farm/<STATE>/  grid.json (grid + raster inputs: the cache key of the next two),
             lc_counts.npz (per-cell pixel counts of the 6 groups, in-state cells only), slope_pct.npy (in-state cells),
             patches.parquet (both bases), cells_open.parquet (patch_id, cell = iy * nx + ix of every `open` patch cell,
             for the exact outlines), stats.json (counts, inputs, runtime, peak memory; `key` makes the step resumable)
         data/processed/farm/patches_all.parquet (all states done so far), process_stats.json, inputs.json
Usage:   python src/process_farm_sites.py [--states OD,GA,...] [--workers 4] [--recount] [--redo] [--grids-only]
         --recount ignores the cached land-cover and slope grids; --redo re-runs states whose stats.json is current;
         --grids-only computes and caches only the land-cover and slope grids (needs the districts and rasters, not OSM).
         Each state runs in its own subprocess (memory is returned between states); a failed state is reported and the
         others go on. Measured: a state of 15.6M cells about 1 min, peak 2.0 GB; Rajasthan (34.2M cells) about 3 min, peak
         3.4 GB; 4 counting workers of about 0.3 GB each.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import resource
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.transform import Affine
from rasterio.windows import Window
from scipy import ndimage
from scipy.spatial import cKDTree

# GDAL's block cache defaults to 5 % of RAM per process; the tiles are read once, so a small cache keeps memory bounded
GDAL_CACHE_MB = 128
sys.path.insert(0, str(Path(__file__).parent))
from farm_common import (CELL_M, DEM_BUFFER_DEG, DEM_DIR, PLANTS_CSV, PROC, STATE_NAME, WC_BUFFER_DEG,  # noqa: E402
                         WC_DIR, crs_name, dem_tiles_for, file_info, head_size, load_districts, load_manifest,
                         osm_path, parse_states, point_table, read_osm_layer, saved_hash, state_dir, state_grid,
                         state_no, wc_file, wc_tiles_for)
from farm_common import DEM_BUCKET, WC_TILE_URL  # noqa: E402
from osm_extract import is_zero_voltage, parse_kv  # noqa: E402,F401  (parse_kv: one voltage rule everywhere)

PIPELINE_VERSION = "india-1"  # bump when the method changes, so every state's cached result is recomputed
THRESHOLDS = {
    "open_min_share_pct": 50.0,      # shrub+grass+bare (+crop for open+crop) at least this share of a cell's valid pixels (loose; assumption)
    "excluded_max_share_pct": 50.0,  # tree+built-up+water+wetland+mangrove strictly below this share (loose; assumption)
    "cell_max_slope_pct": 20.0,      # loose cap on a cell's slope, above every cited screening limit; the app filters further
    "min_patch_ha": 1.0,             # floor here; build_farm_data.py applies the national floor for app/data
    "split_component_ha": 2500.0,    # connected components larger than this are cut along the block grid below
    "split_block_km": 5.0,
    "line_densify_m": 50.0,          # power lines are sampled every 50 m for the distance search (error <= 25 m)
    # Substations a plant cannot feed into the public grid at: railway traction and private industrial ones (OSM tag
    # substation=*). Most OSM substations carry no substation=* tag, so untagged ones are all kept.
    "substation_types_excluded": ["traction", "industrial"],
    # A power=substation whose voltage tag is 0 has no grid voltage a plant could feed into: in the India extract the one
    # such feature is an HVDC earth electrode station (way 413377364 "Chandrapur Electrode site", voltage=0, frequency=0).
    "substation_zero_voltage_excluded": "voltage tag with every value 0 (osm_extract.is_zero_voltage)",
    # Some places are mapped twice at the same point (an old and a new outline, a node and a way): they count once, as the
    # feature with the highest tagged voltage, so a patch's substation_kv never depends on the nearest-neighbour search's
    # arbitrary choice between equal distances.
    "substation_same_point": "one substation per point: highest tagged kv, then osm_type, osm_id",
    # Cells whose centre lies in an OSM water polygon (natural=water, landuse=reservoir) are never eligible: rivers are
    # mapped bank to bank and reservoirs at full level, so this removes dry-season sand bars and drawdown zones that
    # WorldCover (a 2021 composite) shows as bare ground or grass.
    "exclude_osm_water": "natural=water or landuse=reservoir, cell centre inside",
    "protected_areas": "boundary=protected_area or leisure=nature_reserve, any part of a cell (all_touched)",
    "distances_from": "national OSM layers (all of India), not only the state's own features",
}
GROUPS = ["shrub", "grass", "crop", "bare", "excluded", "other"]
WC_CLASS_GROUP = {20: 0, 30: 1, 40: 2, 60: 3, 10: 4, 50: 4, 80: 4, 90: 4, 95: 4, 70: 5, 100: 5}
LUT = np.full(256, 255, np.uint8)
for _k, _v in WC_CLASS_GROUP.items():
    LUT[_k] = _v
WIN = 1024            # WorldCover window edge in pixels (one 1024-px block of the tiles; about 0.085 degrees)
ROW_BLOCK = 256       # grid rows per block when building the eligibility mask (bounds temporary memory)
CHUNK_CELLS = 2_000_000  # cells per chunk for corner, distance and percentile reductions
ID_BASE = 10_000_000  # patch_id = state_no * ID_BASE + rank within the state
# Power lines are read within the state's bounds plus the first margin; patches farther from every line than that margin
# can be sure of get their distance again from the lines within their own box plus the next margin (None = all of India).
LINE_MARGINS_DEG = (0.5, 2.0, None)
INPUTS = PROC / "inputs.json"


def _peak_rss_mb(who=resource.RUSAGE_SELF) -> float:
    r = resource.getrusage(who).ru_maxrss
    return round(r / 1e6 if sys.platform == "darwin" else r / 1e3, 1)  # macOS reports bytes, Linux kilobytes


# ---------------------------------------------------------------- raster tiles of a state
def raster_tiles(outline) -> dict:
    """WorldCover and DEM tiles the state needs, each 'saved' (path + SHA-256) or 'absent' from the bucket. Raises when a
    tile exists in the bucket but is not saved yet (so a half-downloaded mosaic is never used)."""
    out = {"worldcover": {}, "dem": {}, "absent": {"worldcover": [], "dem": []}}
    wc_absent = set(load_manifest(WC_DIR).get("_not_in_bucket", {}).get("tiles", []))
    dem_absent = set(load_manifest(DEM_DIR).get("_not_in_bucket", {}).get("tiles", []))
    missing = []
    for t in wc_tiles_for(outline.buffer(WC_BUFFER_DEG)):
        p = WC_DIR / wc_file(t)
        if saved_hash(p):
            out["worldcover"][p.name] = saved_hash(p)
        elif t in wc_absent or head_size(WC_TILE_URL.format(tile=t)) is None:
            out["absent"]["worldcover"].append(t)
        else:
            missing.append(p.name)
    for t in dem_tiles_for(outline.buffer(DEM_BUFFER_DEG)):
        p = DEM_DIR / f"{t}.tif"
        if saved_hash(p):
            out["dem"][p.name] = saved_hash(p)
        elif t in dem_absent or head_size(f"{DEM_BUCKET}/{t}/{t}.tif") is None:
            out["absent"]["dem"].append(t)
        else:
            missing.append(p.name)
    if missing:
        raise SystemExit(f"{len(missing)} raster tiles are in the bucket but not saved yet (e.g. {missing[:3]}): "
                         "run python src/fetch_worldcover.py and src/fetch_dem.py (or wait for the running download)")
    return out


# ---------------------------------------------------------------- land cover counts (parallel, windowed)
_W: dict = {}


def _init(crs: str, T: tuple, nx: int, ny: int) -> None:
    from pyproj import Transformer
    from rasterio.env import set_gdal_config
    set_gdal_config("GDAL_CACHEMAX", GDAL_CACHE_MB)
    _W.update(tr=Transformer.from_crs("EPSG:4326", crs, always_xy=True), T=Affine(*T[:6]), nx=nx, ny=ny)


def _count(task):
    path, row, col, h, w = task
    with rasterio.open(path) as src:
        win = Window(col, row, w, h)
        a = src.read(1, window=win)
        t = src.window_transform(win)
    g = LUT[a]
    rr, cc = np.nonzero(g != 255)
    if rr.size == 0:
        return None
    lon = t.c + (cc + 0.5) * t.a
    lat = t.f + (rr + 0.5) * t.e
    x, y = _W["tr"].transform(lon, lat)
    T = _W["T"]
    ix = np.floor((x - T.c) / CELL_M).astype(np.int64)
    iy = np.floor((T.f - y) / CELL_M).astype(np.int64)
    ok = (ix >= 0) & (ix < _W["nx"]) & (iy >= 0) & (iy < _W["ny"])
    if not ok.any():
        return None
    ix, iy, gg = ix[ok], iy[ok], g[rr[ok], cc[ok]].astype(np.int64)
    x0, y0 = int(ix.min()), int(iy.min())
    wx, wy = int(ix.max()) - x0 + 1, int(iy.max()) - y0 + 1
    cnt = np.bincount(((iy - y0) * wx + (ix - x0)) * len(GROUPS) + gg, minlength=wy * wx * len(GROUPS))
    assert cnt.max() < 256
    return y0, x0, cnt.reshape(wy, wx, len(GROUPS)).astype(np.uint8)


def land_cover_counts(g: dict, outline, tiles: dict, workers: int) -> tuple[np.ndarray, dict]:
    import shapely
    from shapely.geometry import box
    shape = shapely.simplify(outline, 0.001).buffer(WC_BUFFER_DEG)
    shapely.prepare(shape)
    tasks, info = [], {}
    for name in sorted(tiles):
        p = str(WC_DIR / name)
        with rasterio.open(p) as src:
            info[name] = {"nodata": src.nodata, "dtype": src.dtypes[0], "crs": str(src.crs), "res": src.res}
            for row in range(0, src.height, WIN):
                for col in range(0, src.width, WIN):
                    win = Window(col, row, min(WIN, src.width - col), min(WIN, src.height - row))
                    if shape.intersects(box(*rasterio.windows.bounds(win, src.transform))):
                        tasks.append((p, row, col, int(win.height), int(win.width)))
    print(f"  land cover: {len(tiles)} tiles, {len(tasks)} windows of {WIN} px, {workers} workers", flush=True)
    nx, ny = g["nx"], g["ny"]
    counts = np.zeros((ny, nx, len(GROUPS)), np.uint8)
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(g["crs"], tuple(g["T"]), nx, ny)) as ex:
        for i, res in enumerate(ex.map(_count, tasks, chunksize=2), 1):
            if res is not None:
                y0, x0, c = res
                view = counts[y0:y0 + c.shape[0], x0:x0 + c.shape[1]]
                view += c  # a cell holds at most ~150 WorldCover pixels (37 N), so uint8 cannot overflow
            if i % 2000 == 0 or i == len(tasks):
                print(f"    {i}/{len(tasks)} windows, {time.time() - t0:.0f}s", flush=True)
    return counts, info


# ---------------------------------------------------------------- slope
def dem_vrt(paths: list[str], bounds) -> tuple[str, Affine, int, int]:
    """A virtual mosaic (GDAL VRT XML) of the DEM tiles on their own pixel lattice, covering bounds snapped outward to
    that lattice: the same pixels as rasterio.merge would paste into one array, without holding the array. Areas with no
    tile (sea) are no-data (-32768)."""
    from xml.sax.saxutils import escape
    metas = []
    for p in paths:
        with rasterio.open(p) as s_:
            metas.append((p, s_.transform, s_.width, s_.height, s_.dtypes[0]))
    xmin, ymin, xmax, ymax = bounds
    t0 = metas[0][1]
    step_x, step_y = t0.a, -t0.e
    left = t0.c + math.floor((xmin - t0.c) / step_x) * step_x
    right = t0.c + math.ceil((xmax - t0.c) / step_x) * step_x
    top = t0.f - math.floor((t0.f - ymax) / step_y) * step_y
    bottom = t0.f - math.ceil((t0.f - ymin) / step_y) * step_y
    W, H = int(round((right - left) / step_x)), int(round((top - bottom) / step_y))
    srcs = []
    for p, t, w, h, dt in metas:  # every tile must sit on the same lattice (checked, as for the merge)
        fx, fy = (t.c - left) / step_x, (top - t.f) / step_y
        assert abs(fx - round(fx)) < 1e-6 and abs(fy - round(fy)) < 1e-6, p
        assert abs(t.a - step_x) < 1e-12 and abs(-t.e - step_y) < 1e-12 and dt == "float32", p
        srcs.append(f'<SimpleSource><SourceFilename relativeToVRT="0">{escape(str(Path(p).resolve()))}</SourceFilename>'
                    f'<SourceBand>1</SourceBand><SrcRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/>'
                    f'<DstRect xOff="{int(round(fx))}" yOff="{int(round(fy))}" xSize="{w}" ySize="{h}"/></SimpleSource>')
    xml = (f'<VRTDataset rasterXSize="{W}" rasterYSize="{H}"><SRS>EPSG:4326</SRS>'
           f'<GeoTransform>{left!r}, {step_x!r}, 0.0, {top!r}, 0.0, {-step_y!r}</GeoTransform>'
           f'<VRTRasterBand dataType="Float32" band="1"><NoDataValue>-32768</NoDataValue>{"".join(srcs)}'
           f'</VRTRasterBand></VRTDataset>')
    return xml, Affine(step_x, 0, left, 0, -step_y, top), W, H


def slope_from_dem(dem: np.ndarray, rows: int = 512) -> np.ndarray:
    """Slope in percent = 100 x |gradient| (np.gradient, central differences on the 100 m grid), computed in row strips
    with a one-row halo: the same numbers as on the whole grid, without two more grid-sized float arrays."""
    ny = dem.shape[0]
    out = np.empty(dem.shape, np.float32)
    for r0 in range(0, ny, rows):
        r1 = min(ny, r0 + rows)
        h0, h1 = max(0, r0 - 1), min(ny, r1 + 1)
        blk = dem[h0:h1]
        if blk.shape[0] < 2:  # a one-row grid has no vertical gradient
            gx = np.gradient(blk, CELL_M, axis=1)
            gy = np.zeros_like(gx)
        else:
            gy, gx = np.gradient(blk, CELL_M)
        sl = 100.0 * np.hypot(gx, gy)
        out[r0:r1] = sl[r0 - h0:r0 - h0 + (r1 - r0)]
    return out


def slope_grid(g: dict, outline, tiles: dict) -> tuple[np.ndarray, dict]:
    from rasterio.warp import Resampling, reproject
    paths = [str(DEM_DIR / n) for n in sorted(tiles)]
    if not paths:
        raise SystemExit(f"{g['code']}: no DEM tiles")
    xml, tr, W, H = dem_vrt(paths, outline.buffer(0.1).bounds)
    dem = np.full((g["ny"], g["nx"]), np.nan, np.float32)
    with rasterio.Env(GDAL_CACHEMAX=GDAL_CACHE_MB), rasterio.open(xml) as src:
        info = {"tiles": len(paths), "nodata": None, "res_deg": src.res, "crs": "EPSG:4326", "mosaic": [W, H]}
        reproject(rasterio.band(src, 1), dem, src_nodata=-32768.0, dst_transform=g["T"], dst_crs=g["crs"],
                  dst_nodata=np.nan, resampling=Resampling.bilinear)
    inside = g["didx"] > 0
    info.update(elev_min=float(np.nanmin(dem[inside])) if inside.any() else None,
                elev_max=float(np.nanmax(dem[inside])) if inside.any() else None)
    del inside
    slope = slope_from_dem(dem)
    return slope, info


# ---------------------------------------------------------------- national context
def load_substations() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(all OSM substations of India, those used for distances: the types in THRESHOLDS["substation_types_excluded"]
    and the zero-voltage ones excluded, one per point (THRESHOLDS["substation_same_point"])). kv as in the OSM layer
    (osm_extract.parse_kv, NaN when not tagged)."""
    s = point_table("substations", ["osm_type", "osm_id", "lat", "lon", "kv", "voltage", "substation", "name",
                                    "operator", "power"])
    if "power" in s:
        s = s[s["power"].fillna("substation").astype(str).eq("substation")]
    if "kv" not in s:
        s["kv"] = s["voltage"].map(parse_kv) if "voltage" in s else np.nan
    s["kv"] = pd.to_numeric(s["kv"], errors="coerce")
    for c in ("substation", "name", "osm_type"):
        s[c] = s[c].fillna("").astype(str) if c in s else ""
    if "osm_id" not in s:
        s["osm_id"] = -1
    s = s.dropna(subset=["lat", "lon"]).reset_index(drop=True)
    zero = s["voltage"].map(is_zero_voltage) if "voltage" in s else pd.Series(False, index=s.index)
    used = s[~s["substation"].isin(THRESHOLDS["substation_types_excluded"]) & ~zero.astype(bool)]
    used = (used.sort_values(["kv", "osm_type", "osm_id"], ascending=[False, True, True], na_position="last", kind="mergesort")
            .drop_duplicates(["lat", "lon"]).sort_index().reset_index(drop=True))
    return s, used


def plants_source() -> Path:
    """app/data/osm_solar.csv (the model's OSM solar table, with any hand corrections) when it exists, else the same
    OSM features from data/processed/osm/solar.parquet."""
    return PLANTS_CSV if PLANTS_CSV.exists() else osm_path("solar")


def load_plants(src: Path) -> pd.DataFrame:
    """Existing solar plants (kind == "plant"), national: lat, lon (a point inside the plant's outline)."""
    cols = {"kind", "lat", "lon", "osm_type", "osm_id"}
    if Path(src).suffix == ".csv":
        p = pd.read_csv(src, usecols=lambda c: c in cols)
    else:
        import pyarrow.parquet as pq
        p = pq.read_table(src, columns=[c for c in pq.read_schema(src).names if c in cols]).to_pandas()
    return p[p["kind"] == "plant"].dropna(subset=["lat", "lon"]).reset_index(drop=True)


def _tag_filter(gdf, rules: dict[str, set[str]]):
    """Rows matching any tag rule, when the layer carries those tag columns (else all rows, as given)."""
    have = [k for k in rules if k in gdf.columns]
    if not have:
        return gdf, "all rows (no tag columns to filter on)"
    ok = np.zeros(len(gdf), bool)
    for k in have:
        ok |= gdf[k].fillna("").astype(str).isin(rules[k]).to_numpy()
    return gdf[ok], " or ".join(f"{k} in {sorted(rules[k])}" for k in have)


def _polygons(gdf):
    return gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]


def _expand(bounds, m):
    return (bounds[0] - m, bounds[1] - m, bounds[2] + m, bounds[3] + m)


def line_points(g: dict, margin, bounds=None) -> tuple[np.ndarray, int]:
    """OSM power lines (power=line) whose box meets `bounds` (default: the state's) plus margin degrees (None: all of
    India), densified every line_densify_m in the state's projection: (points, number of lines)."""
    import shapely
    b = g["bounds"] if bounds is None else bounds
    lines = read_osm_layer("lines", bounds=None if margin is None else _expand(b, margin), columns=["power", "voltage"])
    if "power" in lines:
        lines = lines[lines["power"].fillna("line").astype(str).eq("line")]
    lines = lines[lines.geometry.geom_type.isin(["LineString", "MultiLineString"])]
    if lines.empty:
        return np.zeros((0, 2)), 0
    la = lines.to_crs(g["crs"])
    pts = shapely.get_coordinates(shapely.segmentize(la.geometry.values, THRESHOLDS["line_densify_m"]))
    return pts, len(lines)


def context_layers(g: dict, subs_used: pd.DataFrame, plants: pd.DataFrame) -> dict:
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:4326", g["crs"], always_xy=True)
    nx, ny, T = g["nx"], g["ny"], g["T"]
    sx, sy = tr.transform(subs_used["lon"].to_numpy(), subs_used["lat"].to_numpy())
    px, py = tr.transform(plants["lon"].to_numpy(), plants["lat"].to_numpy())
    b = _expand(g["bounds"], 0.05)
    prot = _polygons(read_osm_layer("protected", bounds=b, columns=["boundary", "leisure", "name"]))
    prot, prot_rule = _tag_filter(prot, {"boundary": {"protected_area"}, "leisure": {"nature_reserve"}})
    prot = prot.to_crs(g["crs"])
    prot_mask = (rasterize([(gg, 1) for gg in prot.geometry], out_shape=(ny, nx), transform=T, fill=0, dtype="uint8",
                           all_touched=True).astype(bool) if len(prot) else np.zeros((ny, nx), bool))
    water = _polygons(read_osm_layer("water", bounds=b, columns=["natural", "landuse", "water"]))
    water, water_rule = _tag_filter(water, {"natural": {"water"}, "landuse": {"reservoir"}})
    water = water.to_crs(g["crs"])
    water_mask = (rasterize([(gg, 1) for gg in water.geometry], out_shape=(ny, nx), transform=T, fill=0, dtype="uint8",
                            all_touched=False).astype(bool) if len(water) else np.zeros((ny, nx), bool))
    return {"water_mask": water_mask, "n_water": int(len(water)), "water_rule": water_rule,
            "prot_mask": prot_mask, "n_protected": int(len(prot)), "protected_rule": prot_rule,
            "subs": subs_used, "sub_tree": cKDTree(np.c_[sx, sy]),
            "plant_tree": cKDTree(np.c_[px, py]) if len(plants) else None, "n_plants": int(len(plants))}


# ---------------------------------------------------------------- patches
def eligible_mask(basis: str, counts: np.ndarray, slope: np.ndarray, didx: np.ndarray, water: np.ndarray):
    """Eligible cells of a basis (row block by row block, so the int32 temporaries stay small) and the cell counts."""
    ny, nx = didx.shape
    mask = np.zeros((ny, nx), bool)
    st = {"cells_landcover_ok": 0, "cells_removed_by_osm_water": 0, "cells_removed_by_slope_cap": 0}
    for r0 in range(0, ny, ROW_BLOCK):
        c = counts[r0:r0 + ROW_BLOCK].astype(np.int32)
        valid = c.sum(axis=2)
        elig = c[..., 0] + c[..., 1] + c[..., 3] + (c[..., 2] if basis == "open+crop" else 0)
        m = ((valid > 0) & (didx[r0:r0 + ROW_BLOCK] > 0) & (elig * 100 >= THRESHOLDS["open_min_share_pct"] * valid)
             & (c[..., 4] * 100 < THRESHOLDS["excluded_max_share_pct"] * valid))
        st["cells_landcover_ok"] += int(m.sum())
        w = water[r0:r0 + ROW_BLOCK]
        st["cells_removed_by_osm_water"] += int((m & w).sum())
        m &= ~w
        ok_slope = np.nan_to_num(slope[r0:r0 + ROW_BLOCK], nan=np.inf) <= THRESHOLDS["cell_max_slope_pct"]
        st["cells_removed_by_slope_cap"] += int((m & ~ok_slope).sum())
        mask[r0:r0 + ROW_BLOCK] = m & ok_slope
    st["cells_eligible"] = int(mask.sum())
    return mask, st


def label_and_split(mask: np.ndarray) -> tuple[np.ndarray, int, int]:
    """8-connected labels; components above split_component_ha are re-labelled block by block."""
    st = np.ones((3, 3), bool)
    lab, n = ndimage.label(mask, structure=st)
    sizes = np.bincount(lab.ravel())
    giant = np.flatnonzero(sizes * CELL_M ** 2 / 1e4 > THRESHOLDS["split_component_ha"])
    giant = giant[giant > 0]
    if len(giant):
        is_giant = np.zeros(n + 1, bool)
        is_giant[giant] = True
        gmask = is_giant[lab]  # a lookup, not np.isin: no sort-sized temporaries on a state-sized grid
        B = int(round(THRESHOLDS["split_block_km"] * 1000 / CELL_M))
        nxt = n + 1
        for by in range(0, mask.shape[0], B):
            for bx in range(0, mask.shape[1], B):
                sub = gmask[by:by + B, bx:bx + B]
                if not sub.any():
                    continue
                l2, k = ndimage.label(sub, structure=st)
                blk = lab[by:by + B, bx:bx + B]
                blk[sub] = l2[sub] + (nxt - 1)
                nxt += k
    return lab, int(n), int(len(giant))


def patch_chunks(start: np.ndarray, max_cells: int):
    """(first, last + 1) patch ranges whose cells (contiguous, sorted by patch) total at most max_cells; a bigger single
    patch gets a chunk of its own."""
    n_p = len(start) - 1
    lo = 0
    while lo < n_p:
        hi = int(np.searchsorted(start, start[lo] + max_cells, side="right")) - 1
        hi = min(max(hi, lo + 1), n_p)
        yield lo, hi
        lo = hi


def _rank(v: np.ndarray) -> np.ndarray:
    """Rank of each value among the distinct values present (the inverse of np.unique), for non-negative integer labels,
    through a lookup table instead of a sort (int32 result)."""
    if len(v) == 0:
        return np.zeros(0, np.int32)
    present = np.zeros(int(v.max()) + 1, bool)
    present[v] = True
    rank = (np.cumsum(present, dtype=np.int64) - 1).astype(np.int32)  # small table; the result is int32 directly
    return rank[v]


def _eligible_ha(cc: np.ndarray, basis: str) -> np.ndarray:
    """Eligible hectares of each cell: (eligible pixels / valid pixels) x 1 ha."""
    valid = cc.sum(axis=1, dtype=np.int32)
    elig = cc[:, 0].astype(np.int32)
    elig += cc[:, 1]
    elig += cc[:, 3]
    if basis == "open+crop":
        elig += cc[:, 2]
    w = elig / valid
    del elig, valid
    w *= CELL_M ** 2 / 1e4  # in place: the same operations as (elig / valid) * 1 ha
    return w


PATCH_COLUMNS = ["land_basis", "area_ha", "footprint_ha", "share_shrub_pct", "share_grass_pct", "share_bare_pct",
                 "share_crop_pct", "share_excluded_pct", "slope_mean_pct", "slope_p90_pct", "lon", "lat", "xmin", "xmax",
                 "ymin", "ymax", "dist_substation_km", "substation_kv", "substation_osm", "dist_line_km", "in_protected",
                 "dist_solar_plant_km", "district"]


def patch_table(basis: str, counts: np.ndarray, slope: np.ndarray, g: dict, ctx: dict):
    """(patches, stats, (cell, p)): one row per patch of at least min_patch_ha, in label order; cell = flat grid index
    and p = row of its patch, both sorted by patch."""
    from pyproj import Transformer
    import geopandas as gpd
    didx, T, nx = g["didx"], g["T"], g["nx"]
    mask, stats = eligible_mask(basis, counts, slope, didx, ctx["water_mask"])
    lab, n_comp, n_giant = label_and_split(mask)
    print(f"    {basis}: {n_comp} components, {n_giant} split into blocks", flush=True)
    cell = np.flatnonzero(mask).astype(np.int32 if mask.size < 2 ** 31 else np.int64)
    del mask
    p = _rank(lab.ravel()[cell])  # patch row of each cell, in label order (as np.unique(..., return_inverse=True))
    del lab
    cc = counts.reshape(-1, len(GROUPS))[cell]
    w = _eligible_ha(cc, basis)
    area = np.bincount(p, weights=w) if len(p) else np.zeros(0)
    keep_patch = area >= THRESHOLDS["min_patch_ha"]
    stats.update(patches_before_floor=int(len(area)), patches_after_floor=int(keep_patch.sum()),
                 area_ha_before_floor=float(area.sum()))
    sel = keep_patch[p]
    del keep_patch, area
    cell = cell[sel]  # one array at a time, so at most one old and one new copy are alive
    p = p[sel]
    cc = cc[sel]
    w = w[sel]
    del sel
    if len(cell) == 0:
        stats.update(patches=0, district_by_majority=0, area_ha=0.0, in_protected=0)
        return pd.DataFrame(columns=PATCH_COLUMNS), stats, (np.zeros(0, np.int64), np.zeros(0, np.int64))
    p = _rank(p)
    order = np.argsort(p, kind="stable")  # cells grouped by patch, grid order kept within a patch
    cell = cell[order]
    cc = cc[order]
    w = w[order]
    p = p[order]
    del order
    n_p = int(p[-1]) + 1
    n_cells = np.bincount(p, minlength=n_p)
    start = np.r_[0, np.cumsum(n_cells)]
    seg = start[:-1]
    area = np.add.reduceat(w, seg)
    out = pd.DataFrame({"land_basis": basis, "area_ha": area, "footprint_ha": n_cells * CELL_M ** 2 / 1e4})
    # per chunk of whole patches: land-cover shares, slope mean and nearest-rank 90th percentile, centroid
    # (area-weighted), lon/lat bounding box of the cell corners, distances, protected flag
    inv = Transformer.from_crs(g["crs"], "EPSG:4326", always_xy=True)
    shares = np.empty((n_p, 5))
    s_mean, s_p90 = np.empty(n_p), np.empty(n_p)
    cx, cy = np.empty(n_p), np.empty(n_p)
    bb = np.empty((n_p, 4))
    d_sub, j_sub, d_line, d_plant = np.empty(n_p), np.empty(n_p, np.int64), np.empty(n_p), np.empty(n_p)
    in_prot = np.zeros(n_p, bool)
    half = CELL_M / 2
    for lo, hi in patch_chunks(start, CHUNK_CELLS):
        a, b = start[lo], start[hi]
        ls = seg[lo:hi] - a
        nc = n_cells[lo:hi]
        rep = np.repeat(np.arange(hi - lo), nc)
        c8 = cc[a:b]
        vsum = np.add.reduceat(c8.sum(axis=1, dtype=np.int32).astype(np.float64), ls)
        for k, gi in enumerate((0, 1, 3, 2, 4)):  # shrub, grass, bare, crop, excluded
            shares[lo:hi, k] = 100 * np.add.reduceat(c8[:, gi].astype(np.float64), ls) / vsum
        sv = slope.ravel()[cell[a:b]].astype(np.float64)
        s_mean[lo:hi] = np.add.reduceat(sv, ls) / nc
        s_p90[lo:hi] = sv[np.lexsort((sv, rep))][ls + np.ceil(0.9 * nc).astype(np.int64) - 1]
        iy, ix = np.divmod(cell[a:b].astype(np.int64), nx)
        x = T.c + (ix + 0.5) * CELL_M
        y = T.f - (iy + 0.5) * CELL_M
        ww = w[a:b]
        cx[lo:hi] = np.add.reduceat(ww * x, ls) / area[lo:hi]
        cy[lo:hi] = np.add.reduceat(ww * y, ls) / area[lo:hi]
        lo_min, lo_max = np.full(b - a, np.inf), np.full(b - a, -np.inf)
        la_min, la_max = np.full(b - a, np.inf), np.full(b - a, -np.inf)
        for dx in (-half, half):
            for dy in (-half, half):
                clon, clat = inv.transform(x + dx, y + dy)
                np.minimum(lo_min, clon, out=lo_min)
                np.maximum(lo_max, clon, out=lo_max)
                np.minimum(la_min, clat, out=la_min)
                np.maximum(la_max, clat, out=la_max)
        bb[lo:hi, 0] = np.minimum.reduceat(lo_min, ls)
        bb[lo:hi, 1] = np.maximum.reduceat(lo_max, ls)
        bb[lo:hi, 2] = np.minimum.reduceat(la_min, ls)
        bb[lo:hi, 3] = np.maximum.reduceat(la_max, ls)
        xy = np.c_[x, y]
        d, j = ctx["sub_tree"].query(xy, workers=ctx["kd_workers"])
        dmin = np.minimum.reduceat(d, ls)
        hit = np.flatnonzero(d == dmin[rep])
        first = hit[np.r_[True, np.diff(rep[hit]) > 0]]  # the first cell at the patch's minimum distance
        d_sub[lo:hi], j_sub[lo:hi] = dmin, j[first]
        d, _ = ctx["line_tree"].query(xy, workers=ctx["kd_workers"])
        d_line[lo:hi] = np.minimum.reduceat(d, ls)
        if ctx["plant_tree"] is not None:
            d, _ = ctx["plant_tree"].query(xy, workers=ctx["kd_workers"])
            d_plant[lo:hi] = np.minimum.reduceat(d, ls)
        else:
            d_plant[lo:hi] = np.inf
        in_prot[lo:hi] = np.logical_or.reduceat(ctx["prot_mask"].ravel()[cell[a:b]], ls)
    del cc
    for k, name in enumerate(("shrub", "grass", "bare", "crop", "excluded")):
        out[f"share_{name}_pct"] = shares[:, k]
    out["slope_mean_pct"], out["slope_p90_pct"] = s_mean, s_p90
    out["lon"], out["lat"] = inv.transform(cx, cy)
    out["xmin"], out["xmax"], out["ymin"], out["ymax"] = bb[:, 0], bb[:, 1], bb[:, 2], bb[:, 3]
    out["dist_substation_km"] = d_sub / 1000
    sub = ctx["subs"].iloc[j_sub]
    out["substation_kv"] = sub["kv"].to_numpy()
    out["substation_osm"] = (sub["osm_type"].astype(str) + "/" + sub["osm_id"].astype(str)).to_numpy()
    out["dist_line_km"] = d_line / 1000
    out["in_protected"] = in_prot
    out["dist_solar_plant_km"] = d_plant / 1000
    # district: centroid in one of the state's districts, else the district holding most of the patch's cells
    dist = g["districts"]
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(out["lon"], out["lat"]), crs=4326)
    hit = gpd.sjoin(pts, dist[["district", "geometry"]], predicate="within", how="left")
    hit = hit[~hit.index.duplicated()]
    out["district"] = hit["district"].to_numpy()
    fallback = np.flatnonzero(out["district"].isna().to_numpy())
    names = dist["district"].tolist()
    di = g["didx"].ravel()
    for k in fallback:
        votes = np.bincount(di[cell[start[k]:start[k + 1]]], minlength=len(names) + 1)
        votes[0] = 0
        out.iat[k, out.columns.get_loc("district")] = names[int(votes.argmax()) - 1]
    stats.update(patches=int(n_p), district_by_majority=int(len(fallback)), area_ha=float(area.sum()),
                 in_protected=int(in_prot.sum()))
    return out[PATCH_COLUMNS], stats, (cell, p)


def margin_limit_km(bounds, margin: float) -> float:
    """Distance up to which a nearest feature found among those within bounds + margin degrees is exact for any point
    inside bounds: the margin in km at the highest latitude it reaches, less 2 % for the projection."""
    lat = min(89.0, max(abs(bounds[1]), abs(bounds[3])) + margin)
    return 0.98 * margin * 111.0 * math.cos(math.radians(lat))


def patch_min_dist(rows: np.ndarray, cell: np.ndarray, p: np.ndarray, g: dict, tree) -> np.ndarray:
    """Shortest distance (m) from any cell centre of each patch row in `rows` to the points of a KD-tree."""
    T, nx = g["T"], g["nx"]
    start = np.searchsorted(p, np.arange(int(p[-1]) + 2))
    out = np.empty(len(rows))
    for i, k in enumerate(rows):
        iy, ix = np.divmod(cell[start[k]:start[k + 1]].astype(np.int64), nx)
        d, _ = tree.query(np.c_[T.c + (ix + 0.5) * CELL_M, T.f - (iy + 0.5) * CELL_M])
        out[i] = d.min()
    return out


def assign_ids(allp: pd.DataFrame, code: str) -> pd.DataFrame:
    """patch_id = state_no * ID_BASE + rank (land basis, district, largest first, lat, lon), unique across India."""
    if len(allp) >= ID_BASE:
        raise ValueError(f"{code}: {len(allp)} patches do not fit the id range")
    order = allp.sort_values(["land_basis", "district", "area_ha", "lat", "lon"],
                             ascending=[True, True, False, True, True], kind="mergesort").index
    ids = np.empty(len(allp), np.int64)
    ids[order.to_numpy()] = state_no(code) * ID_BASE + np.arange(1, len(allp) + 1)
    allp = allp.copy()
    allp.insert(0, "patch_id", ids)
    allp.insert(1, "state", STATE_NAME[code])
    return allp


# ---------------------------------------------------------------- one state
def _save_counts(d: Path, inside: np.ndarray, counts: np.ndarray) -> None:
    np.savez_compressed(d / "lc_counts.npz", counts=counts.reshape(-1, len(GROUPS))[inside])


def _save_slope(d: Path, inside: np.ndarray, slope: np.ndarray) -> None:
    np.save(d / "slope_pct.npy", slope.ravel()[inside])


def _save_cache(d: Path, inside: np.ndarray, counts: np.ndarray, slope: np.ndarray) -> None:
    _save_counts(d, inside, counts)
    _save_slope(d, inside, slope)


def _load_cache(d: Path, inside: np.ndarray, ny: int, nx: int) -> tuple[np.ndarray, np.ndarray]:
    counts = np.zeros((ny * nx, len(GROUPS)), np.uint8)
    counts[inside] = np.load(d / "lc_counts.npz")["counts"]
    slope = np.full(ny * nx, np.nan, np.float32)
    slope[inside] = np.load(d / "slope_pct.npy")
    return counts.reshape(ny, nx, len(GROUPS)), slope.reshape(ny, nx)


def run_state(code: str, recount: bool, workers: int, key: str, inputs: dict, grids_only: bool = False) -> dict | None:
    t0 = time.time()
    times = {}
    d = state_dir(code)
    d.mkdir(parents=True, exist_ok=True)
    g = state_grid(code)
    outline = g["districts"].geometry.union_all()
    nx, ny = g["nx"], g["ny"]
    inside = (g["didx"] > 0).ravel()
    print(f"{code} {STATE_NAME[code]}: grid {nx} x {ny} cells of {CELL_M:.0f} m, {int(inside.sum()):,} inside "
          f"{len(g['districts'])} districts (peak so far {_peak_rss_mb()} MB)", flush=True)
    tiles = raster_tiles(outline)
    gridinfo = {"crs": g["crs"], "transform": list(g["T"])[:6], "nx": nx, "ny": ny, "method": 2,
                "districts_sha256": inputs["districts"]["sha256"], "worldcover": tiles["worldcover"], "dem": tiles["dem"],
                "absent": tiles["absent"]}
    gpath = d / "grid.json"
    cached = (not recount and gpath.exists() and (d / "lc_counts.npz").exists() and (d / "slope_pct.npy").exists()
              and json.loads(gpath.read_text()).get("inputs") == gridinfo)
    if cached:
        counts = slope = None  # loaded below, after the vector context
        info = json.loads(gpath.read_text())["info"]
        print("  using cached land-cover and slope grids", flush=True)
    else:
        t = time.time()
        counts, wc_info = land_cover_counts(g, outline, tiles["worldcover"], workers)
        _save_counts(d, inside, counts)  # only in-state cells are ever used (and cached)
        del counts
        times["land_cover_s"] = round(time.time() - t)
        t = time.time()
        slope, dem_info = slope_grid(g, outline, tiles["dem"])
        _save_slope(d, inside, slope)
        del slope
        times["slope_s"] = round(time.time() - t)
        counts = slope = None
        info = {"worldcover": wc_info, "dem": dem_info}
        gpath.write_text(json.dumps({"inputs": gridinfo, "info": info, "times": times,
                                     "peak_rss_mb": {"main": _peak_rss_mb(),
                                                     "workers": _peak_rss_mb(resource.RUSAGE_CHILDREN)}}, indent=1))
    if grids_only:
        print(f"  {code}: grids cached in {time.time() - t0:.0f} s, peak {_peak_rss_mb()} MB", flush=True)
        return None
    grid_run = json.loads(gpath.read_text())  # the run that made the grids (this one, or an earlier cached one)
    # the vector context is built first, with the grids on disk, so the two memory peaks never stack
    t = time.time()
    subs_all, subs_used = load_substations()
    plants = load_plants(Path(inputs["plants"]["file"]))
    ctx = context_layers(g, subs_used, plants)
    ctx["kd_workers"] = workers
    lines_n = 0
    for margin in LINE_MARGINS_DEG:
        pts, lines_n = line_points(g, margin)
        if len(pts):
            break
    ctx["line_tree"], ctx["line_margin"] = cKDTree(pts), margin
    times["context_s"] = round(time.time() - t)
    print(f"  context: {len(subs_used)} substations used (national), {lines_n} lines ({len(pts)} points, margin "
          f"{margin} deg), {ctx['n_plants']} solar plants (national), {ctx['n_protected']} protected polygons, "
          f"{ctx['n_water']} water polygons ({int((ctx['water_mask'].ravel() & inside).sum()):,} cells); peak so far "
          f"{_peak_rss_mb()} MB", flush=True)
    counts, slope = _load_cache(d, inside, ny, nx)
    no_lc, slope_nan, tot = 0, 0, np.zeros(len(GROUPS))
    for r0 in range(0, ny, ROW_BLOCK):  # in-state statistics, row block by row block
        ins = inside.reshape(ny, nx)[r0:r0 + ROW_BLOCK]
        c = counts[r0:r0 + ROW_BLOCK][ins]
        no_lc += int((c.sum(axis=1, dtype=np.int32) == 0).sum())
        slope_nan += int(np.isnan(slope[r0:r0 + ROW_BLOCK][ins]).sum())
        tot += c.sum(axis=0, dtype=np.int64)
    print(f"  cells inside with land cover: {int(inside.sum()) - no_lc:,}; without: {no_lc:,}; slope NaN inside: "
          f"{slope_nan:,} (peak so far {_peak_rss_mb()} MB)", flush=True)
    t = time.time()
    tables, stats, cells_open = [], {}, None
    for basis in ["open", "open+crop"]:
        tab, st, (cell, p) = patch_table(basis, counts, slope, g, ctx)
        # Lines were read within the state's bounds plus a margin: a distance up to margin_limit_km is exact; for the
        # patches beyond it, read the lines within their own box plus the next, wider margin (None = all of India) and
        # recompute their distance only.
        bounds, margin, far_n = g["bounds"], ctx["line_margin"], 0
        while margin is not None and len(tab):
            far = np.flatnonzero(tab["dist_line_km"].to_numpy() > margin_limit_km(bounds, margin))
            if not len(far):
                break
            far_n = max(far_n, len(far))
            margin = LINE_MARGINS_DEG[LINE_MARGINS_DEG.index(margin) + 1]
            sub = tab.iloc[far]
            bounds = (float(sub["xmin"].min()), float(sub["ymin"].min()), float(sub["xmax"].max()), float(sub["ymax"].max()))
            print(f"    {len(far)} patches beyond the line margin: " + (f"lines within their box + {margin} deg" if margin
                  is not None else "all power lines of India"), flush=True)
            pts2, _ = line_points(g, margin, bounds)
            tab.iloc[far, tab.columns.get_loc("dist_line_km")] = patch_min_dist(far, cell, p, g, cKDTree(pts2)) / 1000
            del pts2
        st["line_margin_deg"] = {"state": ctx["line_margin"], "widest": margin, "patches_widened": int(far_n)}
        tables.append(tab)
        stats[basis] = st
        if basis == "open":
            cells_open = (cell, p)
        print(f"    {st} (peak so far {_peak_rss_mb()} MB)", flush=True)
    times["patches_s"] = round(time.time() - t)
    n_lines_pts = int(len(pts))
    del counts, slope, ctx["water_mask"], ctx["prot_mask"], ctx["line_tree"], pts
    allp = assign_ids(pd.concat([t_ for t_ in tables if len(t_)], ignore_index=True)
                      if any(len(t_) for t_ in tables) else pd.DataFrame(columns=PATCH_COLUMNS), code)
    n_open = len(tables[0])
    cell, p = cells_open
    pid_open = allp["patch_id"].to_numpy()[:n_open]
    pid = pid_open[p]
    order = np.lexsort((cell, pid))
    pd.DataFrame({"patch_id": pid[order], "cell": cell[order].astype(np.int64)}).to_parquet(d / "cells_open.parquet",
                                                                                           index=False)
    del pid, order
    allp.to_parquet(d / "patches.parquet", index=False)
    stats["landcover_share_pct"] = {gname: round(100 * v / tot.sum(), 2) if tot.sum() else None
                                    for gname, v in zip(GROUPS, tot)}
    stats["grid"] = {"crs": g["crs"], "crs_name": crs_name(g["crs"]), "cell_m": CELL_M, "nx": nx, "ny": ny,
                     "transform": list(g["T"])[:6], "cells_in_state": int(inside.sum()), "cells_without_landcover": no_lc,
                     "cells_slope_nan": slope_nan, "districts": len(g["districts"]), "bounds": g["bounds"]}
    stats["thresholds"] = THRESHOLDS
    stats["raster"] = {"worldcover_tiles": sorted(tiles["worldcover"]), "dem_tiles": len(tiles["dem"]),
                       "absent_from_bucket": tiles["absent"], "info": info}
    stats["context"] = {"n_substations_osm": int(len(subs_all)), "n_substations_used": int(len(subs_used)),
                        "n_lines": int(lines_n), "n_line_pts": n_lines_pts, "line_margin_deg": ctx["line_margin"],
                        "n_plants": ctx["n_plants"], "n_protected": ctx["n_protected"], "n_water": ctx["n_water"],
                        "protected_rule": ctx["protected_rule"], "water_rule": ctx["water_rule"]}
    stats["n_patches"] = {b: int((allp["land_basis"] == b).sum()) for b in ["open", "open+crop"]}
    stats["cells_open_rows"] = int(len(cell))
    stats["state"], stats["code"], stats["key"] = STATE_NAME[code], code, key
    stats["times"] = times | {"total_s": round(time.time() - t0)}
    stats["peak_rss_mb"] = {"main": _peak_rss_mb(), "workers": _peak_rss_mb(resource.RUSAGE_CHILDREN)}
    stats["grid_run"] = {"from_cache": bool(cached), "times": grid_run.get("times"), "peak_rss_mb": grid_run.get("peak_rss_mb")}
    (d / "stats.json").write_text(json.dumps(stats, indent=1, default=str))
    print(f"  {code}: {len(allp):,} patches ({stats['n_patches']}) in {stats['times']['total_s']} s, peak "
          f"{stats['peak_rss_mb']}", flush=True)
    return stats


# ---------------------------------------------------------------- driver
def collect_inputs() -> dict:
    """Byte size and SHA-256 of every vector input (hashed once per run, shared with the per-state subprocesses)."""
    files = {"districts": Path("data/processed/districts.parquet"), "plants": plants_source()}
    for n in ("substations", "lines", "protected", "water"):
        files[n] = osm_path(n)
    missing = [str(p) for p in files.values() if not p.exists()]
    if missing:
        raise SystemExit(f"inputs not found: {missing}")
    out = {k: file_info(p) for k, p in files.items()}
    mf = Path("data/processed/osm/manifest.json")
    out["osm_manifest"] = json.loads(mf.read_text()) if mf.exists() else None
    return out


def state_key(inputs: dict) -> str:
    blob = json.dumps({"version": PIPELINE_VERSION, "thresholds": THRESHOLDS, "groups": WC_CLASS_GROUP,
                       "inputs": {k: v["sha256"] for k, v in inputs.items() if isinstance(v, dict) and "sha256" in v}},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def state_done(code: str, key: str) -> bool:
    d = state_dir(code)
    f = d / "stats.json"
    return (f.exists() and (d / "patches.parquet").exists() and (d / "cells_open.parquet").exists()
            and json.loads(f.read_text()).get("key") == key)


def merge_states() -> None:
    """data/processed/farm/patches_all.parquet and process_stats.json from every state folder that is complete."""
    parts, stats = [], {}
    for d in sorted(p for p in PROC.iterdir() if p.is_dir() and (p / "stats.json").exists() and (p / "patches.parquet").exists()):
        parts.append(pd.read_parquet(d / "patches.parquet"))
        stats[d.name] = json.loads((d / "stats.json").read_text())
    if not parts:
        return
    allp = pd.concat(parts, ignore_index=True).sort_values("patch_id").reset_index(drop=True)
    assert allp["patch_id"].is_unique
    allp.to_parquet(PROC / "patches_all.parquet", index=False)
    (PROC / "process_stats.json").write_text(json.dumps(stats, indent=1, default=str))
    print(f"merged {len(stats)} states: {len(allp):,} patches -> {PROC / 'patches_all.parquet'}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Solar farm screening, state by state")
    ap.add_argument("--states", default=None, help="ISO codes, comma-separated (default: all 36)")
    ap.add_argument("--workers", type=int, default=4, help="processes for the WorldCover windows (default 4)")
    ap.add_argument("--recount", action="store_true", help="ignore cached land-cover and slope grids")
    ap.add_argument("--redo", action="store_true", help="re-run states whose result is current")
    ap.add_argument("--grids-only", action="store_true",
                    help="only compute and cache the land-cover and slope grids (needs districts and rasters, not OSM)")
    ap.add_argument("--one", default=None, help=argparse.SUPPRESS)  # internal: run one state in this process
    a = ap.parse_args()
    PROC.mkdir(parents=True, exist_ok=True)
    grids_inputs = PROC / "inputs_grids.json"
    if a.one:
        inputs = json.loads((grids_inputs if a.grids_only else INPUTS).read_text())
        run_state(a.one, a.recount, a.workers, state_key(inputs), inputs, grids_only=a.grids_only)
        return
    codes = parse_states(a.states)
    load_districts(["state_code"])  # fails early with a clear message when the boundaries are missing
    if a.grids_only:
        inputs = {"districts": file_info(Path("data/processed/districts.parquet"))}
        grids_inputs.write_text(json.dumps(inputs, indent=1))
        key = None
    else:
        inputs = collect_inputs()
        INPUTS.write_text(json.dumps(inputs, indent=1, default=str))
        key = state_key(inputs)
    failed, t0 = {}, time.time()
    for code in codes:
        if not a.grids_only and not a.redo and not a.recount and state_done(code, key):
            print(f"{code}: up to date (key {key})", flush=True)
            continue
        cmd = ([sys.executable, __file__, "--one", code, "--workers", str(a.workers)] + (["--recount"] if a.recount else [])
               + (["--grids-only"] if a.grids_only else []))
        # MallocLargeCache=0: macOS keeps freed large blocks in a cache that stays resident; without it, memory freed
        # between steps (grids, labels, per-cell arrays) goes back to the system and the state's peak stays bounded.
        r = subprocess.run(cmd, env={**os.environ, "PYTHONUNBUFFERED": "1", "MallocLargeCache": "0"})
        if r.returncode:
            failed[code] = r.returncode
            print(f"{code}: FAILED (exit {r.returncode})", flush=True)
    if not a.grids_only:
        merge_states()
    print(f"done in {time.time() - t0:.0f} s" + (f"; failed: {failed}" if failed else ""), flush=True)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
