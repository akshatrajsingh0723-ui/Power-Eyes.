"""Exact outlines of the solar farm candidate sites (for the map website), from the screening pipeline's own cells.

Why: farm_patches stores each patch as a bounding box only. Drawn on the map, that box covers the land around the patch,
often cropland. This script draws only the patch's own 100 m cells, so the map outlines exactly the land that was screened.

Method (nothing is re-read or re-derived, so no outline can be missing or differ from the pipeline):
 1. Targets: every patch that passes app/farms.py passes() with the default FarmParams (what the map website shows), in
    app/data/farm_patches; with --states, only the patches of those states.
 2. src/process_farm_sites.py saved the cells of every `open` patch of each state
    (data/processed/farm/<STATE>/cells_open.parquet: patch_id, cell = iy * nx + ix on the state's grid, whose projection,
    transform and size are in <STATE>/stats.json). A target's cells are united into polygons in the state's equal-area
    projection (cell edges; collinear corners along straight edges dropped with SIMPLIFY_M), converted to lon/lat and
    rounded to ROUND_DECIMALS decimals (about 1 m).
 3. Checks per outline, in the state's equal-area projection: every corner lies within the rounding shift
    (rounding_shift_m, under 1 m) of a node of the state's 100 m grid, and with each corner moved back to that node the
    area equals the patch's footprint_ha (number of cells) exactly, so even one missing or extra cell is caught in the
    largest patch; the area as drawn equals footprint_ha within area_tol_ha (the most that rounding the corners to
    ROUND_DECIMALS decimals can change it: it grows with the perimeter, about 1.5 ha for a 5 km x 5 km block of the
    split_block_km cut, whose drawn outline is typically off by about 0.5 ha); the corners lie inside the patch's
    bounding box within BBOX_TOL_DEG. A target that fails a check (none expected) or whose cells are missing gets no
    outline and is listed in "without_outline" with the reason; the map then shows a marker only, never a box.

Output:  app/data/farm_outlines.json  {"built", "built_by", "source", "method", "targets", "states", "farm_params", "checks",
         "without_outline", "outlines": {patch_id: [polygon, ...]}}
         polygon = [ring, ...] (first ring outer, others holes), ring = [[lat, lon], ...]
Usage:   python src/farm_outlines.py [--states OD,GA,...]   (default: every state in app/data/farm_patches)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.dataset as ds
import shapely
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import farms  # noqa: E402
from farm_common import CELL_M, STATE_CODES, parse_states, state_dir  # noqa: E402
from process_farm_sites import ID_BASE  # noqa: E402

OUT = ROOT / "app" / "data" / "farm_outlines.json"
SIMPLIFY_M = 0.01     # drops only the collinear corners along straight cell edges
ROUND_DECIMALS = 5    # lon/lat decimals in the file (about 1 m)
BBOX_TOL_DEG = 2e-5   # bounding-box check after rounding (2 x the 5-decimal rounding)
GRID_AREA_TOL_HA = 1e-6  # corners back on grid nodes: the area is a whole number of 1 ha cells up to float rounding


def code_of(patch_id: int) -> str:
    return STATE_CODES[int(patch_id) // ID_BASE - 1]


def polygons_from_cells(cells: np.ndarray, nx: int, T: list, inv: Transformer) -> list:
    """Polygons ([[outer ring], [hole], ...] with [lat, lon] points) of the union of grid cells (flat indices)."""
    iy, ix = np.divmod(np.asarray(cells, np.int64), nx)
    x0, y0 = T[2] + ix * CELL_M, T[5] - iy * CELL_M                    # top-left corner of each cell in metres
    shape = shapely.simplify(shapely.union_all(shapely.box(x0, y0 - CELL_M, x0 + CELL_M, y0)), SIMPLIFY_M)
    shape = shapely.transform(shape, lambda c: np.column_stack(inv.transform(c[:, 0], c[:, 1])))
    polys = list(shape.geoms) if shape.geom_type == "MultiPolygon" else [shape]
    ring = lambda r: [[round(la, ROUND_DECIMALS), round(lo, ROUND_DECIMALS)] for lo, la in r.coords]  # noqa: E731  (Leaflet order)
    return [[ring(p.exterior), *(ring(h) for h in p.interiors)] for p in polys]


def rounding_shift_m(fwd: Transformer, box: tuple[float, float, float, float]) -> float:
    """Farthest, in metres of fwd's projection, that a point in box = (lon_min, lat_min, lon_max, lat_max) can move when
    its lon and lat are rounded to ROUND_DECIMALS decimals: each moves by at most half a unit of the last decimal, so the
    point stays inside that half-unit box around it; the longest projected half-diagonal, at the four corners of box."""
    h = 0.5 * 10.0 ** -ROUND_DECIMALS
    lon = np.array([box[0], box[2], box[0], box[2]], float)
    lat = np.array([box[1], box[1], box[3], box[3]], float)
    x0, y0 = fwd.transform(lon, lat)
    return max(float(np.hypot(*(np.array(fwd.transform(lon + dx, lat + dy)) - (x0, y0))).max())
               for dx in (-h, h) for dy in (-h, h))


def area_tol_ha(geom, shift_m: float) -> float:
    """Most the area of geom (projected, m) can differ from the exact cells' when each corner is off by at most shift_m
    (rounding) plus SIMPLIFY_M (simplification). Moving corner i by d_i changes a ring's area by
    1/2 sum d_i x (p_i+1 - p_i-1) + 1/2 sum d_i x d_i+1, at most shift x perimeter + (corners / 2) x shift^2."""
    d = shift_m + SIMPLIFY_M
    return (geom.length * d + 0.5 * shapely.get_num_coordinates(geom) * d * d) / 1e4


def to_grid_nodes(xy: np.ndarray, T: list) -> np.ndarray:
    """Projected points (n x 2) moved to the nearest node of the grid with transform T (cell corners T[2] + i x CELL_M,
    T[5] - j x CELL_M)."""
    return np.column_stack([T[2] + np.round((xy[:, 0] - T[2]) / CELL_M) * CELL_M,
                            T[5] - np.round((T[5] - xy[:, 1]) / CELL_M) * CELL_M])


def check_outline(polys: list, row, fwd: Transformer, T: list) -> str | None:
    """None when the outline is the patch's own cells: every corner within the rounding shift of a node of the state's
    grid (transform T), the area with the corners on those nodes equal to the patch's cell count, the area as drawn equal
    to it within area_tol_ha, and every ring inside the patch's box; else the reason."""
    shapes = []
    for rings in polys:
        if any(len(r) < 4 or r[0] != r[-1] for r in rings):
            return "ring not closed"
        shapes.append(shapely.Polygon([fwd.transform(lo, la) for la, lo in rings[0]],
                                      [[fwd.transform(lo, la) for la, lo in h] for h in rings[1:]]))
        lat = [p[0] for p in rings[0]]
        lon = [p[1] for p in rings[0]]
        if (min(lon) < row.xmin - BBOX_TOL_DEG or max(lon) > row.xmax + BBOX_TOL_DEG
                or min(lat) < row.ymin - BBOX_TOL_DEG or max(lat) > row.ymax + BBOX_TOL_DEG):
            return "outside the bounding box"
    geom = shapely.union_all(shapes)
    if not geom.is_valid:
        return "invalid geometry"
    shift = rounding_shift_m(fwd, (row.xmin, row.ymin, row.xmax, row.ymax))
    xy = shapely.get_coordinates(shapes)
    moved = float(np.hypot(*(xy - to_grid_nodes(xy, T)).T).max())
    if moved > shift + SIMPLIFY_M:
        return f"a corner lies {moved:.2f} m from the grid (rounding moves a corner at most {shift:.2f} m)"
    on_grid = shapely.union_all([shapely.transform(s, lambda c: to_grid_nodes(c, T)) for s in shapes])
    if abs(on_grid.area / 1e4 - row.footprint_ha) > GRID_AREA_TOL_HA:
        return f"area on the grid {on_grid.area / 1e4:.4f} ha != footprint {row.footprint_ha} ha"
    tol = area_tol_ha(geom, shift)
    if abs(geom.area / 1e4 - row.footprint_ha) > tol:
        return f"area {geom.area / 1e4:.2f} ha != footprint {row.footprint_ha} ha (tolerance {tol:.2f} ha)"
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Exact outlines of the default farm candidates")
    ap.add_argument("--states", default=None, help="ISO codes, comma-separated (default: every state in farm_patches)")
    a = ap.parse_args()
    t0 = time.time()
    fp = farms.FarmParams()
    if fp.land_basis != "open":
        raise SystemExit("cells are saved for the `open` basis only (process_farm_sites.py cells_open.parquet)")
    patches = farms.load_farm_data()["patches"]
    present = sorted({code_of(i) for i in patches["patch_id"]}, key=STATE_CODES.index)
    codes = present if a.states is None else [c for c in parse_states(a.states) if c in present]
    targets = patches[farms.passes(patches, fp)].copy()
    targets["code"] = [code_of(i) for i in targets["patch_id"]]
    targets = targets[targets["code"].isin(codes)].sort_values("patch_id").reset_index(drop=True)
    print(f"{len(targets)} patches pass the default screening in {len(codes)} states", flush=True)
    outlines, failed, grids = {}, {}, {}
    for code, rows in targets.groupby("code", sort=False):
        st = json.loads((state_dir(code) / "stats.json").read_text())
        grid = st["grid"]
        grids[code] = {"crs": grid["crs"], "nx": grid["nx"], "transform": grid["transform"]}
        fwd = Transformer.from_crs("EPSG:4326", grid["crs"], always_xy=True)
        inv = Transformer.from_crs(grid["crs"], "EPSG:4326", always_xy=True)
        ids = rows["patch_id"].astype("int64").tolist()
        cells = ds.dataset(state_dir(code) / "cells_open.parquet").to_table(
            filter=ds.field("patch_id").isin(ids)).to_pandas()
        by = {k: v.to_numpy() for k, v in cells.groupby("patch_id")["cell"]}
        for r in rows.itertuples():
            pid = int(r.patch_id)
            if pid not in by:
                failed[str(pid)] = {"reason": "no saved cells (re-run src/process_farm_sites.py for this state)"}
                continue
            if len(by[pid]) != int(round(r.footprint_ha)):
                failed[str(pid)] = {"reason": f"{len(by[pid])} saved cells != footprint {r.footprint_ha}"}
                continue
            polys = polygons_from_cells(by[pid], grid["nx"], grid["transform"], inv)
            why = check_outline(polys, r, fwd, grid["transform"])
            if why:
                failed[str(pid)] = {"reason": why}
            else:
                outlines[str(pid)] = polys
        print(f"  {code}: {len(rows)} targets, {sum(1 for i in ids if str(i) in outlines)} outlined "
              f"({time.time() - t0:.0f}s)", flush=True)
    out = {
        "built": date.today().isoformat(),
        "built_by": "src/farm_outlines.py",
        "source": {"cells": "data/processed/farm/<STATE>/cells_open.parquet (src/process_farm_sites.py)",
                   "grids": grids, "data": "ESA WorldCover 10 m 2021 v200 (CC BY 4.0) via the screening pipeline; "
                                           "patch shapes also depend on the OpenStreetMap water layer (ODbL 1.0)"},
        "method": ("The patch's own cells on its state's 100 m equal-area grid, as saved by the screening pipeline, united "
                   "into polygons and converted to lon/lat. Checked: every corner within the coordinate rounding of a grid "
                   "node and, on those nodes, area = footprint_ha exactly; area as drawn = footprint_ha within what the "
                   "rounding can change; inside the patch's box."),
        "targets": "patches passing app/farms.py passes() with the default FarmParams",
        "states": codes,
        "farm_params": fp.as_dict(),
        "checks": {"targets": int(len(targets)), "outlined": len(outlines), "without_outline": len(failed),
                   "tolerances": {"simplify_m": SIMPLIFY_M, "round_decimals": ROUND_DECIMALS,
                                  "corner_to_grid": "largest corner shift from rounding (rounding_shift_m) + simplify_m",
                                  "area_on_grid_ha": GRID_AREA_TOL_HA,
                                  "area": "perimeter x (largest corner shift from rounding + simplify_m), area_tol_ha",
                                  "bbox_deg": BBOX_TOL_DEG}},
        "without_outline": dict(sorted(failed.items(), key=lambda kv: int(kv[0]))),
        "outlines": dict(sorted(outlines.items(), key=lambda kv: int(kv[0]))),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"{len(outlines)} of {len(targets)} outlined -> {OUT} ({OUT.stat().st_size / 1e6:.2f} MB) in {time.time() - t0:.0f}s")
    if failed:
        print("without outline:", pd.Series([d["reason"] for d in failed.values()]).value_counts().to_dict())


if __name__ == "__main__":
    main()
