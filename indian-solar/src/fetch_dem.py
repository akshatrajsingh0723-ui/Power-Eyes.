"""Download Copernicus DEM GLO-90 tiles (COG_30 on AWS: 3 arc-second, about 90 m) covering India (or the given states).

Licence: the Copernicus DEM GLO-90 licence (allows reproduction, distribution and derived products, with a required notice
and a liability disclaimer; text and the hashed licence document in src/farm_sources.py). Copernicus DEM is a surface
model (DSM): it includes trees and buildings.

Tiles are 1 x 1 degree, named by their lower-left corner (Copernicus_DSM_COG_30_N20_00_E085_00_DEM). The script lists every
tile whose box intersects the coverage area buffered by DEM_BUFFER_DEG (0.05 degrees, so slopes at the border have
neighbours): for all of India the national outline (data/processed/india_outline.geojson) united with every state polygon
(data/processed/states.parquet); with --states, those states' polygons. It asks the bucket whether each tile exists (sea
tiles do not), downloads the missing ones, checks the byte count and writes .sha256 files and manifest.json. A tile
already saved with the bucket's byte count and a .sha256 file is kept (including tiles saved by an earlier bootstrap run in
the same format); a missing manifest entry is added from the .sha256 file and the file's date.

Usage: python src/fetch_dem.py [--states OD,GA,...] [--check] [--workers 4]
       --check: only report what is saved, missing or absent from the bucket (HEAD requests; writes nothing)
       All of India: 395 tiles, 1.7 GB (10 more tiles of the coverage are absent from the bucket: open sea).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import sys
import threading
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from farm_common import (DEM_BUCKET, DEM_BUFFER_DEG, DEM_DIR, coverage_shape, dem_tiles_for, download,  # noqa: E402
                         head_size, load_manifest, parse_states, saved_hash, today, update_manifest, write_sha256)

OUT = DEM_DIR
PART_FRESH_S = 900  # a .part file younger than this belongs to a download still running elsewhere: leave it alone
_lock = threading.Lock()


def tile_url(t: str) -> str:
    return f"{DEM_BUCKET}/{t}/{t}.tif"


def fetch_one(t: str, check: bool) -> tuple[str, str]:
    url = tile_url(t)
    size = head_size(url)
    if size is None:
        return t, "absent"
    path = OUT / f"{t}.tif"
    if path.exists() and path.stat().st_size == size and saved_hash(path):
        if not check:
            with _lock:
                if path.name not in load_manifest(OUT):
                    update_manifest(OUT, path.name, {"url": url, "bytes": size, "sha256": saved_hash(path),
                                                     "accessed": date.fromtimestamp(path.stat().st_mtime).isoformat(),
                                                     "recorded_from": ".sha256 file next to the saved tile"})
        return t, "saved"
    part = path.with_suffix(path.suffix + ".part")
    if part.exists() and time.time() - part.stat().st_mtime < PART_FRESH_S:
        return t, "busy"
    if check:
        return t, "missing"
    print(f"{t}: downloading {size / 1e6:.1f} MB", flush=True)
    download(url, path, expect_bytes=size)
    digest = write_sha256(path)
    with _lock:
        update_manifest(OUT, path.name, {"url": url, "bytes": size, "sha256": digest, "accessed": today()})
    return t, "downloaded"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--states", default=None, help="ISO codes, comma-separated (default: all 36)")
    ap.add_argument("--check", action="store_true", help="report only; download and write nothing")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    codes = parse_states(a.states)
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = dem_tiles_for(coverage_shape(codes).buffer(DEM_BUFFER_DEG))
    print(f"{len(wanted)} DEM tiles intersect the coverage of {len(codes)} states/UTs", flush=True)
    status: dict[str, list[str]] = {}
    with cf.ThreadPoolExecutor(max(1, a.workers)) as ex:
        for t, st in ex.map(lambda t: fetch_one(t, a.check), wanted):
            status.setdefault(st, []).append(t)
            if st not in ("saved", "absent"):
                print(f"  {t}: {st}", flush=True)
    if not a.check:
        with _lock:
            prev = load_manifest(OUT).get("_not_in_bucket", {}).get("tiles", [])
            update_manifest(OUT, "_not_in_bucket", {"tiles": sorted(set(prev) | set(status.get("absent", []))),
                                                    "checked": today()})
    print({k: len(v) for k, v in sorted(status.items())}, flush=True)
    if status.get("missing") or status.get("busy"):
        sys.exit(1 if not a.check else 0)


if __name__ == "__main__":
    main()
