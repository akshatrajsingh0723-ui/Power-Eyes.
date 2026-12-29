"""Shared constants and helpers for the India pipeline: paths, the national rooftop grid, the 36 states and union
territories, the district table, hashing and downloads.

Every pipeline script runs from the repository root and imports this module (sys.path.insert(0, "src")).
Raw downloads go to data/raw/<source>/ with a .sha256 file next to each saved file and a per-source manifest.json
(URL, bytes, SHA-256, access date). Intermediates go to data/processed/. The model inputs go to app/data/ and the
website files to site/data/ (src/build_site.py).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import unicodedata
from datetime import date
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = Path("data/raw")
PROC = Path("data/processed")
APP_DATA = Path("app/data")
SITE_DATA = Path("site/data")
UA = {"User-Agent": "india-solar-map/1.0 (open-data research script)"}

# ---------------------------------------------------------------- the national rooftop grid
# 0.01 degree cells (about 1.1 km). cell_id = iy * ID_STRIDE + ix, ix = floor((lon - LON0) / GRID_DEG),
# iy = floor((lat - LAT0) / GRID_DEG). India (with its islands) lies within 68-98 E and 6-38 N, so ix < 3000 and
# iy < 3200 and every id fits in int32.
GRID_DEG = 0.01
LON0 = 68.0
LAT0 = 6.0
ID_STRIDE = 10_000
# The website splits its heavy files into TILE_DEG x TILE_DEG squares on the same origin (site/data/tiles/).
TILE_DEG = 1.0


def cell_index(lon, lat) -> tuple[np.ndarray, np.ndarray]:
    """(ix, iy) of the grid cells holding the points (arrays)."""
    ix = np.floor((np.asarray(lon, float) - LON0) / GRID_DEG).astype(np.int64)
    iy = np.floor((np.asarray(lat, float) - LAT0) / GRID_DEG).astype(np.int64)
    return ix, iy


def cell_id(lon, lat) -> np.ndarray:
    ix, iy = cell_index(lon, lat)
    if (ix < 0).any() or (ix >= ID_STRIDE).any() or (iy < 0).any():
        raise ValueError("point outside the national grid")
    return iy * ID_STRIDE + ix


def cell_bounds(cid) -> tuple[np.ndarray, np.ndarray]:
    """Lower-left (lon, lat) of grid cells."""
    c = np.asarray(cid, dtype=np.int64)
    return LON0 + (c % ID_STRIDE) * GRID_DEG, LAT0 + (c // ID_STRIDE) * GRID_DEG


def tile_key(lon, lat) -> np.ndarray:
    """Website tile of each point: 'ty_tx' with tx = floor((lon - LON0) / TILE_DEG), ty = floor((lat - LAT0) / TILE_DEG)."""
    tx = np.floor((np.asarray(lon, float) - LON0) / TILE_DEG).astype(int)
    ty = np.floor((np.asarray(lat, float) - LAT0) / TILE_DEG).astype(int)
    return np.char.add(np.char.add(ty.astype(str), "_"), tx.astype(str))


# ---------------------------------------------------------------- states and union territories
# code: ISO 3166-2:IN suffix as tagged on the OpenStreetMap state relations (admin_level=4, snapshot 2026-12-15).
# name: the name used everywhere in this project. slug: the tracker page (https://solentra.in/pm-surya-ghar/<slug>.html).
# annexure: the State/UT name as printed in the Lok Sabha USQ 1698 annexure (MNRE, as on 27.07.2026), whitespace collapsed.
STATES = [
    ("AN", "Andaman and Nicobar Islands", "andaman-and-nicobar-islands", "ANDAMAN And NICOBAR ISLANDS"),
    ("AP", "Andhra Pradesh", "andhra-pradesh", "Andhra Pradesh"),
    ("AR", "Arunachal Pradesh", "arunachal-pradesh", "Arunachal Pradesh"),
    ("AS", "Assam", "assam", "Assam"),
    ("BR", "Bihar", "bihar", "Bihar"),
    ("CH", "Chandigarh", "chandigarh", "Chandigarh"),
    ("CG", "Chhattisgarh", "chhattisgarh", "Chhattisgarh"),
    ("DH", "Dadra and Nagar Haveli and Daman and Diu", "dadra-nagar-haveli-daman-diu",
     "The Dadra & Nagar Haveli and Daman & Diu"),
    ("DL", "Delhi", "delhi", "NCT of Delhi"),
    ("GA", "Goa", "goa", "Goa"),
    ("GJ", "Gujarat", "gujarat", "Gujarat"),
    ("HR", "Haryana", "haryana", "Haryana"),
    ("HP", "Himachal Pradesh", "himachal-pradesh", "Himachal Pradesh"),
    ("JK", "Jammu and Kashmir", "jammu-and-kashmir", "JAMMU And KASHMIR"),
    ("JH", "Jharkhand", "jharkhand", "Jharkhand"),
    ("KA", "Karnataka", "karnataka", "Karnataka"),
    ("KL", "Kerala", "kerala", "Kerala"),
    ("LA", "Ladakh", "ladakh", "Ladakh"),
    ("LD", "Lakshadweep", "lakshadweep", "Lakshadweep"),
    ("MP", "Madhya Pradesh", "madhya-pradesh", "Madhya Pradesh"),
    ("MH", "Maharashtra", "maharashtra", "Maharashtra"),
    ("MN", "Manipur", "manipur", "Manipur"),
    ("ML", "Meghalaya", "meghalaya", "Meghalaya"),
    ("MZ", "Mizoram", "mizoram", "Mizoram"),
    ("NL", "Nagaland", "nagaland", "Nagaland"),
    ("OD", "Odisha", "odisha", "Odisha"),
    ("PY", "Puducherry", "puducherry", "Puducherry"),
    ("PB", "Punjab", "punjab", "Punjab"),
    ("RJ", "Rajasthan", "rajasthan", "Rajasthan"),
    ("SK", "Sikkim", "sikkim", "Sikkim"),
    ("TN", "Tamil Nadu", "tamil-nadu", "Tamil Nadu"),
    ("TS", "Telangana", "telangana", "Telangana"),
    ("TR", "Tripura", "tripura", "Tripura"),
    ("UP", "Uttar Pradesh", "uttar-pradesh", "Uttar Pradesh"),
    ("UK", "Uttarakhand", "uttarakhand", "Uttarakhand"),
    ("WB", "West Bengal", "west-bengal", "West Bengal"),
]
STATE_CODES = [s[0] for s in STATES]
STATE_NAME = {s[0]: s[1] for s in STATES}
STATE_SLUG = {s[0]: s[2] for s in STATES}
STATE_ANNEXURE = {s[0]: s[3] for s in STATES}
CODE_OF_STATE = {s[1]: s[0] for s in STATES}

# ---------------------------------------------------------------- districts
# The analysis units are the districts in OpenStreetMap (boundary=administrative, admin_level=5, inside India), most of
# them tagged with their Local Government Directory code (ref:LGD:district). src/build_boundaries.py writes
# DISTRICTS (GeoParquet, EPSG:4326) with the columns below; every later step reads it through load_districts().
DISTRICTS = PROC / "districts.parquet"
DISTRICT_COLUMNS = ["district", "name", "state", "state_code", "lgd", "osm_id", "area_km2", "geometry"]
# The official outline of India (DataMeet Census-2011 districts, union; follows the Survey of India depiction used by the
# Census, including the areas the Census marks "Data Not Available"). Used only to draw and dim the map, never to count.
INDIA_OUTLINE = PROC / "india_outline.geojson"


def unique_district_keys(names, states) -> list[str]:
    """The `district` key used everywhere: the district's name, or 'Name (State)' when the same name is used by districts in
    more than one state (Aurangabad, Bilaspur, Hamirpur, Pratapgarh, ...). Two districts with the same name in one state
    are an error."""
    names, states = [str(n) for n in names], [str(s) for s in states]
    pairs = list(zip(names, states))
    if len(set(pairs)) != len(pairs):
        dup = sorted({p for p in pairs if pairs.count(p) > 1})
        raise ValueError(f"same district name twice in one state: {dup}")
    n_states = {}
    for n, s in pairs:
        n_states.setdefault(n, set()).add(s)
    return [n if len(n_states[n]) == 1 else f"{n} ({s})" for n, s in pairs]


def load_districts(columns: list[str] | None = None):
    """The district table (GeoDataFrame, EPSG:4326), sorted by state then district."""
    import geopandas as gpd
    if not DISTRICTS.exists():
        raise SystemExit(f"{DISTRICTS} not found: run python src/build_boundaries.py first")
    d = gpd.read_parquet(DISTRICTS)
    if columns:
        d = d[[c for c in columns if c != "geometry"] + (["geometry"] if "geometry" in columns else [])]
    return d.to_crs(4326) if "geometry" in d.columns else d


def norm_name(s: str) -> str:
    """Comparable form of a place name: ASCII-folded, lower case, punctuation and the words district / zila removed,
    spaces collapsed. Used to match the tracker's district names with OSM / LGD names (never to display)."""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    s = re.sub(r"\b(district|dist|zila|zilla|jilla)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- equal-area projection per state
CELL_M = 100.0  # farm screening grid: 100 m cells (1 ha)


def state_aea(bounds: tuple[float, float, float, float]) -> str:
    """Albers equal-area conic for one state: standard parallels at 1/6 and 5/6 of its latitude range, origin at its centre.
    Area is exact; within a state, distances and slopes are off by well under 1 %."""
    x0, y0, x1, y1 = bounds
    h = y1 - y0
    lat1, lat2 = y0 + h / 6, y1 - h / 6
    if abs(lat2 - lat1) < 0.2:  # a tiny territory: keep the cone well defined
        lat1, lat2 = (y0 + y1) / 2 - 0.1, (y0 + y1) / 2 + 0.1
    return (f"+proj=aea +lat_1={lat1:.4f} +lat_2={lat2:.4f} +lat_0={(y0 + y1) / 2:.4f} +lon_0={(x0 + x1) / 2:.4f} "
            "+x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs")


# ---------------------------------------------------------------- hashing, downloads, manifests
def sha256(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_sha256(path: str | os.PathLike) -> str:
    digest = sha256(path)
    Path(f"{path}.sha256").write_text(f"{digest}  {os.path.basename(path)}\n")
    return digest


def head_size(url: str, tries: int = 4) -> int | None:
    """Content-Length of a URL, or None when the object does not exist (404/403 on S3)."""
    for i in range(tries):
        try:
            r = requests.head(url, headers=UA, timeout=60, allow_redirects=True)
            if r.status_code in (403, 404):
                return None
            r.raise_for_status()
            return int(r.headers["Content-Length"])
        except requests.RequestException as e:
            print(f"  HEAD retry {i + 1}: {e}", flush=True)
            time.sleep(5 * 2 ** i)
    raise RuntimeError(f"HEAD failed for {url}")


def download(url: str, path: str | os.PathLike, expect_bytes: int | None = None, tries: int = 5) -> None:
    """Stream a file to disk (via a .part file), retrying with exponential backoff. Verifies the byte count when known."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    for i in range(tries):
        try:
            with requests.get(url, headers=UA, stream=True, timeout=120) as r:
                r.raise_for_status()
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            got = part.stat().st_size
            if expect_bytes is not None and got != expect_bytes:
                raise IOError(f"size mismatch: got {got}, expected {expect_bytes}")
            part.replace(path)
            return
        except (requests.RequestException, IOError) as e:
            wait = 10 * 2 ** i
            print(f"  download retry {i + 1}/{tries} in {wait}s: {e}", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"download failed: {url}")


def update_manifest(folder: Path, key: str, entry: dict) -> None:
    """Record one saved file in <folder>/manifest.json (URL, bytes, SHA-256, accessed)."""
    mf = Path(folder) / "manifest.json"
    m = json.loads(mf.read_text()) if mf.exists() else {}
    m[key] = entry
    mf.write_text(json.dumps(m, indent=1, sort_keys=True))


def load_manifest(folder: Path) -> dict:
    mf = Path(folder) / "manifest.json"
    return json.loads(mf.read_text()) if mf.exists() else {}


def today() -> str:
    return date.today().isoformat()


def dump_json(obj, path: str | os.PathLike, indent: int | None = None) -> None:
    """Compact, deterministic JSON (NaN refused)."""
    sep = (",", ":") if indent is None else (",", ": ")
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, separators=sep, allow_nan=False, indent=indent),
                          encoding="utf-8")


def haversine_km(lat0, lon0, lat, lon):
    """Great-circle distance (mean Earth radius 6371.0088 km, as app/site_analysis.py and site/js/analysis.js)."""
    r = math.pi / 180
    la0, la = np.asarray(lat0, float) * r, np.asarray(lat, float) * r
    a = np.sin((la - la0) / 2) ** 2 + np.cos(la0) * np.cos(la) * np.sin((np.asarray(lon, float) - np.asarray(lon0, float)) * r / 2) ** 2
    return 2 * 6371.0088 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))
