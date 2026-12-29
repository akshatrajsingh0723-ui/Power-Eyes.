"""Exact site outlines (src/farm_outlines.py) and OSM ownership evidence (src/farm_ownership.py).

Units (always run, synthetic cells): the cell-to-polygon conversion and its checks, and the ownership classes. Data checks
(after the build): the outlines cover exactly the sites the default screening passes in the states listed, every outline is
the patch's own cells (area = its cell count in hectares, inside its bounding box, in its state's projection), and the
ownership file holds evidence only.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely
from pyproj import Transformer
from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import farm_outlines as fo  # noqa: E402
import farm_ownership as fw  # noqa: E402
import farms  # noqa: E402
from india_common import STATE_CODES, state_aea  # noqa: E402
from process_farm_sites import ID_BASE  # noqa: E402

DATA = ROOT / "app" / "data"
HAVE = (DATA / "farm_outlines.json").exists() and farms.patches_path(DATA).exists()
needs_data = pytest.mark.skipif(not HAVE, reason="farm outlines not built yet (src/farm_outlines.py)")
HAVE_OWN = HAVE and (DATA / "farm_ownership.csv").exists()


# ---------------- units ----------------
def _grid():
    crs = state_aea((73.6, 14.8, 74.4, 15.9))
    return crs, [100.0, 0.0, -3000.0, 0.0, -100.0, 5000.0], 60


def test_polygons_from_cells_are_exact_cells():
    crs, T, nx = _grid()
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    fwd = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    ring = [(r, c) for r in range(10, 15) for c in range(20, 25) if not (r == 12 and c == 22)]  # 5x5 with a hole
    diag = [(16, 26)]                                                                             # touches only at a corner
    cells = np.array([r * nx + c for r, c in ring + diag])
    polys = fo.polygons_from_cells(cells, nx, T, inv)
    assert len(polys) == 2                                  # the diagonal cell is a separate polygon
    big = max(polys, key=lambda p: len(p[0]))
    assert len(big) == 2                                    # outer ring + the hole
    shapes = [Polygon([fwd.transform(lo, la) for la, lo in p[0]], [[fwd.transform(lo, la) for la, lo in h] for h in p[1:]])
              for p in polys]
    geom = shapely.union_all(shapes)
    assert geom.is_valid and geom.area / 1e4 == pytest.approx(len(cells), rel=1e-3)
    assert all(len(r) == 5 for r in big)                    # collinear corners dropped: 4 corners + closing point
    lon, lat = inv.transform(T[2] + 20 * 100, T[5] - 10 * 100)  # the top-left corner of the block is a vertex
    assert [round(lat, 5), round(lon, 5)] in big[0]


def test_check_outline_catches_wrong_area_and_box():
    crs, T, nx = _grid()
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    fwd = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    cells = np.array([r * nx + c for r in range(3, 8) for c in range(4, 10)])  # 30 cells
    polys = fo.polygons_from_cells(cells, nx, T, inv)
    lat = [p[0] for p in polys[0][0]]
    lon = [p[1] for p in polys[0][0]]
    row = pd.Series({"xmin": min(lon), "xmax": max(lon), "ymin": min(lat), "ymax": max(lat), "footprint_ha": 30})
    assert fo.check_outline(polys, row, fwd, T) is None
    assert "area" in fo.check_outline(polys, row.copy().replace({30: 40}), fwd, T)
    shrunk = row.copy()
    shrunk["xmax"] -= 0.001
    assert fo.check_outline(polys, shrunk, fwd, T) == "outside the bounding box"
    # a corner moved 5 m (far more than the rounding moves one) is not a cell corner
    lo, la = inv.transform(*np.add(fwd.transform(polys[0][0][1][1], polys[0][0][1][0]), (5.0, 0.0)))
    moved = [[[[la, lo] if k == 1 else pt for k, pt in enumerate(polys[0][0])]]]
    assert "from the grid" in fo.check_outline(moved, row, fwd, T)


def test_area_tolerance_is_the_rounding_bound():
    """A 5 km x 5 km block (2,500 cells, a block of the split_block_km cut): rounding its 4 corners to 5 decimals moves
    the area by up to about a hectare, more than a fixed 0.3 ha, but always within area_tol_ha. That bound exceeds one
    cell for such a block, so the check also puts the corners back on the grid's nodes, where the area is exact: a
    missing or extra cell is caught in the largest patch as in a small one."""
    crs = state_aea((68.0, 20.0, 74.5, 24.7))  # Gujarat-sized extent; the block lies away from the central meridian
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    fwd = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    nx = 100
    worst = 0.0
    for x0 in (-300_000.0, -123_456.0, 150_000.0):
        T = [100.0, 0.0, x0, 0.0, -100.0, 250_000.0]
        cells = np.array([r * nx + c for r in range(50) for c in range(50)])
        polys = fo.polygons_from_cells(cells, nx, T, inv)
        geom = shapely.Polygon([fwd.transform(lo, la) for la, lo in polys[0][0]])
        lat = [p[0] for p in polys[0][0]]
        lon = [p[1] for p in polys[0][0]]
        tol = fo.area_tol_ha(geom, fo.rounding_shift_m(fwd, (min(lon), min(lat), max(lon), max(lat))))
        assert abs(geom.area / 1e4 - 2500) <= tol and 0.3 < tol < 2.5
        worst = max(worst, abs(geom.area / 1e4 - 2500))
        row = pd.Series({"xmin": min(lon), "xmax": max(lon), "ymin": min(lat), "ymax": max(lat), "footprint_ha": 2500})
        assert fo.check_outline(polys, row, fwd, T) is None
        assert tol > 1 and "area on the grid" in fo.check_outline(polys, row.copy().replace({2500: 2499}), fwd, T)
    assert worst > 0.01  # rounding does move the area: the old fixed 0.3 ha was not derived from it
    T = [100.0, 0.0, -3000.0, 0.0, -100.0, 5000.0]
    small = fo.polygons_from_cells(np.array([r * nx + c for r in range(3, 8) for c in range(4, 10)]), nx, T, inv)
    lat = [p[0] for p in small[0][0]]
    lon = [p[1] for p in small[0][0]]
    row = pd.Series({"xmin": min(lon), "xmax": max(lon), "ymin": min(lat), "ymax": max(lat), "footprint_ha": 30})
    assert fo.check_outline(small, row, fwd, T) is None
    assert "area" in fo.check_outline(small, row.copy().replace({30: 29}), fwd, T)  # one cell off is caught


def test_code_of_patch_id():
    assert fo.code_of(26 * ID_BASE + 5) == STATE_CODES[25] and fo.code_of(1 * ID_BASE + 1) == STATE_CODES[0]


def test_ownership_classes():
    assert fw.classify({"ownership": "private"}) == "private"
    assert fw.classify({"ownership": "state"}) == "public"
    assert fw.classify({"access": "private", "landuse": "industrial"}) == "private"
    assert fw.classify({"ownership": "national", "access": "private"}) == "public"  # ownership tag wins
    assert fw.classify({"landuse": "farmland"}) is None and fw.classify({"ownership": "community"}) is None
    assert fw.classify({"ownership": None, "access": None}) is None  # empty tags as read from Parquet
    for null in (None, float("nan"), pd.NA):  # a null ownership cell is no ownership tag, not the text "nan"
        assert fw.classify({"ownership": null, "access": "private"}) == "private"
        assert fw.evidence_tag({"ownership": null, "access": "private"}) == "access=private"
    assert fw.classify({"ownership": "individual", "access": "private"}) is None  # outside the vocabulary: not labelled
    assert fw.evidence_tag({"ownership": "private"}) == "ownership=private" and fw.evidence_tag({"access": "private"}) == "access=private"
    assert "not known" in fw.CAVEAT


def test_share_out_never_writes_a_marked_site_as_zero():
    assert fw.share_out(0.0) == 0.0 and fw.share_out(-1e-9) == 0.0
    assert fw.share_out(0.0037) == 0.1 and fw.share_out(0.049) == 0.1  # a small area inside a large site
    assert fw.share_out(17.5105) == 17.5 and fw.share_out(100.0000001) == 100.0


def test_mark_site_counts_real_overlap_once_and_ignores_touches():
    from shapely.geometry import Point, box
    site = box(0, 0, 1000, 1000)                                     # 100 ha outline (projected metres)
    shift = 0.75                                                     # its corner rounding
    cands = [("private", box(100, 100, 130, 130), "way/1 access=private"),        # 900 m2 inside: 0.09 %
             ("private", box(100, 100, 130, 130), "way/2 access=private"),        # the same land mapped twice
             ("public", box(1000, 0, 1200, 500), "way/3 ownership=state"),        # touches the edge only
             ("public", box(-200, 200, 0.3, 400), "way/4 ownership=state"),       # overlaps by a 0.3 m sliver
             ("public", box(-50, 600, 10, 700), "way/5 ownership=national")]      # reaches 10 m into the site
    share, ev = fw.mark_site(site, "outline", cands, shift)
    assert share["private"] == pytest.approx(0.09) and share["public"] == pytest.approx(0.1)
    assert ev == ["way/1 access=private", "way/2 access=private", "way/5 ownership=national"]
    assert fw.share_out(share["private"]) == 0.1                     # written as the smallest step, not 0
    share, ev = fw.mark_site(Point(500, 500), "centre", [("private", box(400, 400, 600, 600), "way/6 access=private"),
                                                         ("public", box(0, 0, 10, 10), "way/7 ownership=state")], 0.0)
    assert share == {"private": 100.0, "public": 0.0} and ev == ["way/6 access=private"]
    assert fw.mark_site(site, "outline", [], shift) == ({"private": 0.0, "public": 0.0}, [])


# ---------------- the built files ----------------
@pytest.fixture(scope="module")
def outl():
    return json.loads((DATA / "farm_outlines.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fd():
    return farms.load_farm_data()


@pytest.fixture(scope="module")
def passing(fd, outl):
    p = fd["patches"]
    s = p[farms.passes(p, farms.FarmParams())]
    s = s[[fo.code_of(i) in outl["states"] for i in s["patch_id"]]]
    return s.set_index("patch_id")


@needs_data
def test_outlines_cover_exactly_the_default_candidates(outl, passing):
    """Stale after a change to the default FarmParams: run python src/farm_outlines.py and src/farm_ownership.py."""
    done = {int(k) for k in outl["outlines"]} | {int(k) for k in outl["without_outline"]}
    assert not set(outl["outlines"]) & set(outl["without_outline"])
    assert done == set(passing.index)
    assert outl["farm_params"] == farms.FarmParams().as_dict()
    c = outl["checks"]
    assert c["targets"] == len(passing) and c["outlined"] == len(outl["outlines"])
    assert c["without_outline"] == len(outl["without_outline"]) == 0  # built from the pipeline's own cells: none missing


@needs_data
def test_each_outline_is_the_patch_own_cells(outl, passing, fd):
    states = fd["meta"]["states_stats"]
    fwd = {c: Transformer.from_crs("EPSG:4326", states[c]["projection_proj4"], always_xy=True) for c in outl["states"]}
    grids = outl["source"]["grids"]
    assert all(grids[c]["crs"] == states[c]["projection_proj4"] and grids[c]["transform"][0] == 100.0 for c in grids)
    T = {c: (g["transform"][2], g["transform"][5]) for c, g in grids.items()}  # top-left corner of each state's grid
    for pid, polys in outl["outlines"].items():
        r = passing.loc[int(pid)]
        tr = fwd[fo.code_of(int(pid))]
        shapes = []
        for rings in polys:
            assert all(len(ring) >= 4 and ring[0] == ring[-1] for ring in rings), pid
            shapes.append(Polygon([tr.transform(lo, la) for la, lo in rings[0]],
                                  [[tr.transform(lo, la) for la, lo in h] for h in rings[1:]]))
            lat = [p[0] for p in rings[0]]
            lon = [p[1] for p in rings[0]]
            tol = 2e-5
            assert min(lon) >= r.xmin - tol and max(lon) <= r.xmax + tol, pid
            assert min(lat) >= r.ymin - tol and max(lat) <= r.ymax + tol, pid
        geom = shapely.union_all(shapes)
        assert geom.is_valid, pid
        # 100 m cells in an equal-area projection: area = number of cells in hectares, up to what rounding the corners to
        # 5 decimals (< 1 m) can change; that grows with the perimeter (0.5 ha off for a 5 km x 5 km block is expected)
        shift = fo.rounding_shift_m(tr, (r.xmin, r.ymin, r.xmax, r.ymax))
        tol = fo.area_tol_ha(geom, shift)
        assert abs(geom.area / 1e4 - r.footprint_ha) <= tol, pid
        assert geom.area / 1e4 >= r.area_ha - tol, pid  # eligible area never exceeds the cells it lies in
        # exact: each corner is a cell corner of the state's grid moved by the rounding only; back on those corners the
        # area is the cell count (so one missing cell is caught even where tol exceeds a cell)
        x0, y0 = T[fo.code_of(int(pid))]
        xy = shapely.get_coordinates(shapes)
        node = np.column_stack([x0 + np.round((xy[:, 0] - x0) / 100.0) * 100.0, y0 - np.round((y0 - xy[:, 1]) / 100.0) * 100.0])
        assert np.hypot(*(xy - node).T).max() <= shift + fo.SIMPLIFY_M, pid
        snapped = shapely.union_all([shapely.transform(s, lambda c: np.column_stack(
            [x0 + np.round((c[:, 0] - x0) / 100.0) * 100.0, y0 - np.round((y0 - c[:, 1]) / 100.0) * 100.0])) for s in shapes])
        assert snapped.area / 1e4 == pytest.approx(r.footprint_ha, abs=1e-6), pid


@pytest.mark.skipif(not HAVE_OWN, reason="farm ownership not built yet (src/farm_ownership.py)")
def test_ownership_is_evidence_only(outl):
    own = pd.read_csv(DATA / "farm_ownership.csv", keep_default_na=False)
    ids = {int(k) for k in outl["outlines"]} | {int(k) for k in outl["without_outline"]}
    assert set(own["patch_id"]) == ids and own["patch_id"].is_unique
    assert own["basis"].isin(["outline", "centre"]).all()
    assert (own["basis"] == "outline").sum() == len(outl["outlines"])
    for col in ("private_pct", "public_pct"):
        assert own[col].between(0, 100).all()
    tagged = (own["private_pct"] > 0) | (own["public_pct"] > 0)
    assert ((own["evidence"] != "") == tagged).all(), "evidence text iff an OSM area marks the site"
    if tagged.any():
        assert own.loc[tagged, "evidence"].str.contains(r"(?:way|relation)/\d+ (?:ownership=|access=private)").all()
    meta = json.loads((DATA / "farm_ownership_meta.json").read_text(encoding="utf-8"))
    assert meta["sites"] == len(own) and meta["caveat"] == fw.CAVEAT
    assert len(meta["layer"]["sha256"]) == 64 and meta["osm_base"]
