"""Download the ESA WorldCover 10 m 2021 v200 land-cover tiles that cover India (or the given states).  Licence: CC BY 4.0.

Attribution: "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover
consortium" (licence evidence: the hashed Product User Manual, src/farm_sources.py).

Tiles are 3 x 3 degrees, named by their lower-left corner (e.g. N18E084). The script lists every 3-degree tile whose box
intersects the coverage area buffered by WC_BUFFER_DEG (0.02 degrees): for all of India the national outline
(data/processed/india_outline.geojson) united with every state polygon (data/processed/states.parquet); with --states, those
states' polygons. It asks the bucket whether each tile exists (tiles of open sea do not), downloads the missing ones, checks
the byte count against the bucket and writes a .sha256 file and data/raw/worldcover/manifest.json. A tile already saved
with the bucket's byte count and a .sha256 file is kept (this includes tiles saved by an earlier bootstrap run in the same
format); if its manifest entry is missing, the entry is added from the .sha256 file and the file's date.

Usage: python src/fetch_worldcover.py [--states OD,GA,...] [--check] [--workers 4]
       --check: only report what is saved, missing or absent from the bucket (HEAD requests; writes nothing)
       All of India: 66 tiles, 5.1 GB (2 more tiles of the coverage are absent from the bucket: open sea).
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
from farm_common import (WC_BUCKET, WC_BUFFER_DEG, WC_DIR, WC_TILE_URL, coverage_shape, download, head_size,  # noqa: E402
                         load_manifest, parse_states, saved_hash, today, update_manifest, wc_file, wc_tiles_for,
                         write_sha256)

OUT = WC_DIR
DOCS = {"WorldCover_PUM_V2.0.pdf": WC_BUCKET + "/v200/2021/docs/WorldCover_PUM_V2.0.pdf"}
PART_FRESH_S = 900  # a .part file younger than this belongs to a download still running elsewhere: leave it alone
_lock = threading.Lock()


def fetch_one(name: str, url: str, check: bool) -> tuple[str, str]:
    """Status of one file: saved / absent / downloaded / missing / busy."""
    size = head_size(url)
    if size is None:
        return name, "absent"
    path = OUT / name
    if path.exists() and path.stat().st_size == size and saved_hash(path):
        if not check:
            with _lock:
                if name not in load_manifest(OUT):  # saved by another run that did not record it
                    update_manifest(OUT, name, {"url": url, "bytes": size, "sha256": saved_hash(path),
                                                "accessed": date.fromtimestamp(path.stat().st_mtime).isoformat(),
                                                "recorded_from": ".sha256 file next to the saved tile"})
        return name, "saved"
    part = path.with_suffix(path.suffix + ".part")
    if part.exists() and time.time() - part.stat().st_mtime < PART_FRESH_S:
        return name, "busy"  # being downloaded by another process
    if check:
        return name, "missing"
    print(f"{name}: downloading {size / 1e6:.0f} MB", flush=True)
    download(url, path, expect_bytes=size)
    digest = write_sha256(path)
    with _lock:
        update_manifest(OUT, name, {"url": url, "bytes": size, "sha256": digest, "accessed": today()})
    return name, "downloaded"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--states", default=None, help="ISO codes, comma-separated (default: all 36)")
    ap.add_argument("--check", action="store_true", help="report only; download and write nothing")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    codes = parse_states(a.states)
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = wc_tiles_for(coverage_shape(codes).buffer(WC_BUFFER_DEG))
    print(f"{len(wanted)} WorldCover tiles intersect the coverage of {len(codes)} states/UTs", flush=True)
    files = {**{wc_file(t): WC_TILE_URL.format(tile=t) for t in wanted}, **DOCS}
    status: dict[str, list[str]] = {}
    with cf.ThreadPoolExecutor(max(1, a.workers)) as ex:
        for name, st in ex.map(lambda kv: fetch_one(kv[0], kv[1], a.check), files.items()):
            status.setdefault(st, []).append(name)
            if st != "saved":
                print(f"  {name}: {st}", flush=True)
    absent = sorted(n.replace("ESA_WorldCover_10m_2021_v200_", "").replace("_Map.tif", "") for n in status.get("absent", []))
    if not a.check:
        with _lock:
            prev = load_manifest(OUT).get("_not_in_bucket", {}).get("tiles", [])
            update_manifest(OUT, "_not_in_bucket", {"tiles": sorted(set(prev) | set(absent)), "checked": today()})
    print({k: len(v) for k, v in sorted(status.items())}, flush=True)
    if status.get("missing") or status.get("busy"):
        sys.exit(1 if not a.check else 0)


if __name__ == "__main__":
    main()
