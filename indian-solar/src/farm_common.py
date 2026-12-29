"""Shared helpers for the ground-mounted solar farm screening of India (state by state): paths, the per-state 100 m
equal-area grid, the WorldCover / DEM tile names and coverage, and reading the national OpenStreetMap layers.

Run every farm script from the repository root. Raw downloads go to data/raw/<source>/ with a .sha256 file next to each
saved file and a per-source manifest.json (URL, bytes, SHA-256, access date); hashing, download and manifest helpers come
from src/india_common.py and are re-exported here. Intermediates go to data/processed/farm/<STATE>/ (one folder per
state or union territory, ISO 3166-2:IN suffix) and data/processed/farm/patches_all.parquet.

Per-state grid (plan D3): the state's districts (data/processed/districts.parquet, OpenStreetMap districts) are projected
to india_common.state_aea(bounds of the state's districts); the grid has 100 m cells (1 ha) with edges on multiples of
100 m in that projection, padded 2 km beyond the districts. A cell belongs to the state when its centre lies inside one
of the state's districts.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from india_common import (APP_DATA, CELL_M, INDIA_OUTLINE, RAW, STATE_CODES, STATE_NAME, STATES, UA,  # noqa: F401
                          download, head_size, load_districts, load_manifest, sha256, state_aea, today,
                          update_manifest, write_sha256)
from india_common import PROC as PROC_ROOT

PROC = PROC_ROOT / "farm"
OSM = PROC_ROOT / "osm"                      # national OSM layers written by the OSM step (plan D4)
STATES_FILE = PROC_ROOT / "states.parquet"
WC_DIR = RAW / "worldcover"
DEM_DIR = RAW / "dem"
WC_BUCKET = "https://esa-worldcover.s3.eu-central-1.amazonaws.com"
WC_TILE_URL = WC_BUCKET + "/v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif"
DEM_BUCKET = "https://copernicus-dem-90m.s3.eu-central-1.amazonaws.com"
WC_BUFFER_DEG = 0.02    # WorldCover tiles and windows: the state outline buffered by this much (unchanged from the single-state version)
DEM_BUFFER_DEG = 0.05   # DEM tiles: buffered by this much, so slopes at the border have neighbours (unchanged from the single-state version)
GRID_PAD_M = 2000.0     # grid padding beyond the districts' projected bounds (unchanged from the single-state version)
PLANTS_CSV = APP_DATA / "osm_solar.csv"


# ---------------------------------------------------------------- states
def parse_states(arg: str | None) -> list[str]:
    """ISO codes from a --states argument ("OD,GA,DL"); None or "all" means all 36 states and union territories."""
    if not arg or arg.strip().lower() == "all":
        return list(STATE_CODES)
    codes = [c.strip().upper() for c in arg.split(",") if c.strip()]
    bad = [c for c in codes if c not in STATE_CODES]
    if bad:
        raise SystemExit(f"unknown state codes {bad}; valid: {','.join(STATE_CODES)}")
    return list(dict.fromkeys(codes))


def state_no(code: str) -> int:
    """1-based position of the state in india_common.STATES (used for patch id ranges)."""
    return STATE_CODES.index(code) + 1


def state_dir(code: str) -> Path:
    return PROC / code


# ---------------------------------------------------------------- raster tiles
def wc_tile_name(lat0: int, lon0: int) -> str:
    """WorldCover 3x3 degree tile named by its south-west corner, e.g. N18E084."""
    return f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}"


def wc_file(tile: str) -> str:
    return f"ESA_WorldCover_10m_2021_v200_{tile}_Map.tif"


def dem_tile_id(lat0: int, lon0: int) -> str:
    """Copernicus DEM GLO-90 1x1 degree tile named by its south-west corner."""
    ns = f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}_00"
    ew = f"{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}_00"
    return f"Copernicus_DSM_COG_30_{ns}_{ew}_DEM"


def tiles_for(shape, step: int) -> list[tuple[int, int]]:
    """(lat0, lon0) of every step x step degree tile (corners on multiples of step) whose box intersects the shape."""
    import shapely
    from shapely.geometry import box
    xmin, ymin, xmax, ymax = shape.bounds
    shapely.prepare(shape)
    out = []
    for lat0 in range(step * math.floor(ymin / step), math.ceil(ymax), step):
        for lon0 in range(step * math.floor(xmin / step), math.ceil(xmax), step):
            if shape.intersects(box(lon0, lat0, lon0 + step, lat0 + step)):
                out.append((lat0, lon0))
    return out


def wc_tiles_for(shape) -> list[str]:
    return [wc_tile_name(a, o) for a, o in tiles_for(shape, 3)]


def dem_tiles_for(shape) -> list[str]:
    return [dem_tile_id(a, o) for a, o in tiles_for(shape, 1)]


def tile_box(name: str):
    """Lon/lat box of a WorldCover file / tile name or a DEM tile id."""
    import re
    from shapely.geometry import box
    m = re.search(r"([NS])(\d\d)(?:_00_)?([EW])(\d\d\d)", name)
    lat0 = int(m.group(2)) * (1 if m.group(1) == "N" else -1)
    lon0 = int(m.group(4)) * (1 if m.group(3) == "E" else -1)
    step = 1 if "Copernicus" in name else 3
    return box(lon0, lat0, lon0 + step, lat0 + step)


def saved_hash(path: Path) -> str | None:
    """SHA-256 from the .sha256 file written next to a saved download (None if the file or its hash is missing)."""
    h = Path(f"{path}.sha256")
    if not Path(path).exists() or not h.exists():
        return None
    return h.read_text().split()[0]


# ---------------------------------------------------------------- shapes
def coverage_shape(codes: list[str] | None = None):
    """Area the raster tiles must cover (lon/lat). All of India: the national outline (data/processed/india_outline.geojson)
    united with every state polygon (data/processed/states.parquet). A subset of states: those states' polygons."""
    import geopandas as gpd
    import shapely
    parts = []
    every = codes is None or set(codes) == set(STATE_CODES)
    if STATES_FILE.exists():
        st = gpd.read_parquet(STATES_FILE).to_crs(4326)
        if not every:
            st = st[st["state_code"].isin(codes)]
        parts += list(st.geometry)
    else:  # fall back to the districts (same OSM source)
        d = load_districts(["state_code", "geometry"])
        if not every:
            d = d[d["state_code"].isin(codes)]
        parts += list(d.geometry)
    if every:
        if not INDIA_OUTLINE.exists():
            raise SystemExit(f"{INDIA_OUTLINE} not found (written by src/build_boundaries.py)")
        parts += list(gpd.read_file(INDIA_OUTLINE).to_crs(4326).geometry)
    if not parts:
        raise SystemExit(f"no state polygons for {codes}")
    # simplify by 100 m (far less than the tile buffers) so the union stays fast
    return shapely.union_all([shapely.simplify(g, 0.001) for g in parts])


def state_districts(code: str, districts=None):
    """The state's districts (GeoDataFrame, EPSG:4326, sorted by district key) with columns district, state, geometry."""
    d = load_districts(["district", "state", "state_code", "geometry"]) if districts is None else districts
    d = d[d["state_code"] == code].sort_values("district").reset_index(drop=True)
    if d.empty:
        raise SystemExit(f"no districts for state {code} in data/processed/districts.parquet")
    if len(d) > 254:
        raise ValueError(f"{code}: {len(d)} districts do not fit the uint8 district index")
    return d


def state_grid(code: str, districts=None) -> dict:
    """The state's 100 m grid: districts (lon/lat and projected), CRS, affine transform, size and the district index of
    every cell (0 = outside the state, k = k-th district, by cell centre)."""
    from rasterio.features import rasterize
    from rasterio.transform import Affine
    d = state_districts(code, districts)
    bounds = tuple(float(v) for v in d.total_bounds)
    crs = state_aea(bounds)
    da = d.to_crs(crs)
    xmin, ymin, xmax, ymax = da.total_bounds
    x0 = math.floor((xmin - GRID_PAD_M) / CELL_M) * CELL_M
    y0 = math.floor((ymin - GRID_PAD_M) / CELL_M) * CELL_M
    x1 = math.ceil((xmax + GRID_PAD_M) / CELL_M) * CELL_M
    y1 = math.ceil((ymax + GRID_PAD_M) / CELL_M) * CELL_M
    nx, ny = int(round((x1 - x0) / CELL_M)), int(round((y1 - y0) / CELL_M))
    T = Affine(CELL_M, 0, x0, 0, -CELL_M, y1)
    didx = rasterize([(g, i + 1) for i, g in enumerate(da.geometry)], out_shape=(ny, nx), transform=T, fill=0,
                     dtype="uint8", all_touched=False)
    return {"code": code, "districts": d, "districts_aea": da, "bounds": bounds, "crs": crs, "T": T, "nx": nx, "ny": ny,
            "didx": didx}


def crs_name(crs: str) -> str:
    p = dict(kv.split("=", 1) for kv in crs.replace("+", "").split() if "=" in kv)
    return (f"Albers Equal Area Conic, WGS84, standard parallels {p['lat_1']}N and {p['lat_2']}N, origin {p['lat_0']}N "
            f"{p['lon_0']}E (per state, india_common.state_aea; metres)")


# ---------------------------------------------------------------- national OSM layers
def osm_path(name: str) -> Path:
    return OSM / f"{name}.parquet"


def _bbox_filter(schema, bounds):
    """pyarrow filter expression on a GeoParquet bbox covering (struct column `bbox` or flat xmin/ymin/xmax/ymax
    columns), or None when the file has no bbox columns."""
    import pyarrow.compute as pc
    x0, y0, x1, y1 = bounds
    names = schema.names
    if "bbox" in names:
        f = lambda k: pc.field("bbox", k)  # noqa: E731
    elif {"xmin", "ymin", "xmax", "ymax"} <= set(names):
        f = pc.field
    elif {"minx", "miny", "maxx", "maxy"} <= set(names):
        alias = {"xmin": "minx", "ymin": "miny", "xmax": "maxx", "ymax": "maxy"}
        f = lambda k: pc.field(alias[k])  # noqa: E731
    else:
        return None
    return (f("xmax") >= x0) & (f("xmin") <= x1) & (f("ymax") >= y0) & (f("ymin") <= y1)


def read_osm_layer(name: str, bounds=None, columns: list[str] | None = None):
    """A national OSM layer (GeoParquet in data/processed/osm/) as a GeoDataFrame in EPSG:4326, streamed in batches and
    restricted to features whose bounding box meets `bounds` (lon/lat) when given. Rows without geometry are dropped."""
    import geopandas as gpd
    import pyarrow as pa
    import pyarrow.dataset as ds
    import shapely
    pa.set_memory_pool(pa.system_memory_pool())  # freed Arrow buffers go back to the OS (bounded memory per state)
    path = osm_path(name)
    if not path.exists():
        raise FileNotFoundError(path)
    dset = ds.dataset(path, format="parquet")
    meta = json.loads((dset.schema.metadata or {}).get(b"geo", b"{}") or b"{}")
    gcol = meta.get("primary_column", "geometry")
    keep = [c for c in (columns or []) if c in dset.schema.names and c != gcol]
    flt = _bbox_filter(dset.schema, bounds) if bounds is not None else None
    geoms, frames = [], []
    for batch in dset.to_batches(columns=keep + [gcol], filter=flt, batch_size=65536):
        if batch.num_rows == 0:
            continue
        g = shapely.from_wkb(batch.column(gcol).to_numpy(zero_copy_only=False))
        df = batch.select(keep).to_pandas() if keep else None
        if bounds is not None and flt is None:  # no bbox columns: filter on the geometries themselves
            b = shapely.bounds(g)
            ok = (b[:, 2] >= bounds[0]) & (b[:, 0] <= bounds[2]) & (b[:, 3] >= bounds[1]) & (b[:, 1] <= bounds[3])
            g = g[ok]
            df = df[ok] if df is not None else None
        geoms.append(g)
        frames.append(df)
    import pandas as pd
    g = np.concatenate(geoms) if geoms else np.array([], dtype=object)
    df = pd.concat(frames, ignore_index=True) if keep and frames else pd.DataFrame(index=range(len(g)))
    # the OSM layers are EPSG:4326 by contract (docs/INDIA_PLAN.md); refuse anything else rather than guess
    crs = meta.get("columns", {}).get(gcol, {}).get("crs")
    if crs is not None and "4326" not in json.dumps(crs) and "CRS84" not in json.dumps(crs):
        raise ValueError(f"{path}: geometry CRS is not EPSG:4326 / OGC:CRS84")
    gdf = gpd.GeoDataFrame(df.reset_index(drop=True), geometry=gpd.GeoSeries(g, crs=4326))
    return gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)


def point_table(name: str, columns: list[str]):
    """A national OSM point-like layer (e.g. substations) as a DataFrame with lat and lon: from lat/lon columns when
    present, else a point inside each geometry (shapely point_on_surface)."""
    import pyarrow.parquet as pq
    import shapely
    path = osm_path(name)
    names = pq.read_schema(path).names
    want = [c for c in columns if c in names]
    if {"lat", "lon"} <= set(names):
        return pq.read_table(path, columns=list(dict.fromkeys(want + ["lat", "lon"]))).to_pandas()
    gdf = read_osm_layer(name, columns=want)
    pt = shapely.point_on_surface(gdf.geometry.values)
    out = gdf.drop(columns="geometry")
    out["lon"], out["lat"] = shapely.get_x(pt), shapely.get_y(pt)
    return out


def file_info(path: Path) -> dict:
    """Byte size and SHA-256 of an input file (for the per-state cache keys and farm_meta.json)."""
    path = Path(path)
    return {"file": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
