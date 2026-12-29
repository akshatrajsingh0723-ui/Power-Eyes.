"""Tests for src/vida_stream.py: exact point-in-district, the bins of commit edd05b6, reading Parquet from byte ranges,
the per-file parts and the merge (completeness flags), the files of other partitions (border row groups, the older
schema without bbox, provenance, completeness, the cross-partition duplicate check), and - when the merged outputs
exist - their consistency."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import shapely
import shapely.affinity  # noqa: F401 (old_schema_table rotates footprints)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402
import vida_stream as vs  # noqa: E402

RNG = np.random.default_rng(20261217)


# ---------------------------------------------------------------- bins
@pytest.mark.parametrize("bins", [vs.AREA_BINS, vs.CONF_BINS, vs.GRID_AREA_BINS])
def test_cut_left_closed_equals_pandas_cut(bins):
    edges = np.array(bins[:-1] + [bins[-1]], float)
    v = np.r_[RNG.uniform(-20, 1200, 20000), RNG.uniform(-1, 1.2, 5000), edges, np.nextafter(edges, -np.inf),
              np.nextafter(edges, np.inf), [np.nan, -11, 1e13, 2e12]]
    ref = pd.cut(pd.Series(v), bins, right=False).cat.codes.to_numpy()
    assert (vs.cut_left_closed(v, bins) == ref).all()


# ---------------------------------------------------------------- exact point in district
def synthetic_districts():
    """Adjacent polygons sharing edges exactly (a Voronoi tessellation), one with a hole holding an enclave, and a
    two-part multipolygon - in a box of about 250 x 250 km."""
    seeds = shapely.multipoints(np.c_[RNG.uniform(84, 86.5, 25), RNG.uniform(19, 21.5, 25)])
    frame = shapely.box(84, 19, 86.5, 21.5)
    vor = shapely.get_parts(shapely.voronoi_polygons(seeds, extend_to=frame))
    cells = [shapely.intersection(g, frame) for g in vor]
    cells = [c for c in cells if not c.is_empty]
    # a round hole well inside the cell with the most room, filled exactly by an enclave district
    pts = [c.representative_point() for c in cells]
    room = [c.boundary.distance(p) for c, p in zip(cells, pts)]
    k = int(np.argmax(room))
    hole = pts[k].buffer(0.6 * room[k], quad_segs=32)
    cells[k] = cells[k].difference(hole)
    cells.append(hole)                                                    # enclave filling the hole exactly
    cells.append(shapely.MultiPolygon([shapely.box(86.6, 19.0, 86.7, 19.1), shapely.box(86.8, 19.0, 86.9, 19.105)]))
    return np.array(cells, dtype=object)


def boundary_points(geoms, n=20000):
    """Vertices (exactly on boundaries) and points along edges (on or a rounding error off them)."""
    xy = shapely.get_coordinates(shapely.boundary(geoms))
    take = RNG.choice(len(xy), min(n, len(xy)), replace=False)
    a = xy[take]
    b = xy[np.minimum(take + 1, len(xy) - 1)]
    t = RNG.uniform(0, 1, (len(a), 1))
    return np.r_[a, a + t * (b - a), (a + b) / 2]


def check_locator(geoms, x, y):
    ids = np.arange(len(geoms)) + 7                     # global ids differ from local positions
    loc = vs.DistrictLocator(geoms, ids)
    got = loc.locate(x, y)
    ref = vs.locate_plain(geoms, x, y)
    ref = np.where(ref >= 0, ref + 7, -1)
    assert (got == ref).all(), f"{(got != ref).sum()} points differ"
    assert loc.ambiguous == 0
    return loc


def test_locator_equals_plain_shapely_synthetic():
    g = synthetic_districts()
    n = 300_000
    x0, y0, x1, y1 = shapely.total_bounds(g)
    pts = np.r_[np.c_[RNG.uniform(x0 - 0.2, x1 + 0.2, n), RNG.uniform(y0 - 0.2, y1 + 0.2, n)], boundary_points(g)]
    # points exactly on grid-cell edges and corners
    gx = ic.LON0 + RNG.integers(1600, 1890, 5000) * ic.GRID_DEG
    gy = ic.LAT0 + RNG.integers(1300, 1550, 5000) * ic.GRID_DEG
    pts = np.r_[pts, np.c_[gx, RNG.uniform(y0, y1, 5000)], np.c_[RNG.uniform(x0, x1, 5000), gy], np.c_[gx, gy]]
    pts = np.r_[pts, [[np.nan, 20.0], [85.0, np.inf], [30.0, -40.0]]]
    loc = check_locator(g, pts[:, 0], pts[:, 1])
    assert 0 < loc.exact_points < len(pts) / 2       # the cell lookup did most of the work
    # a second call uses the cached cell classes and must give the same answer
    fresh = vs.DistrictLocator(g, np.arange(len(g)) + 7)
    assert (loc.locate(pts[:, 0], pts[:, 1]) == fresh.locate(pts[:, 0], pts[:, 1])).all()


def test_locator_overlap_takes_lowest_index_and_counts():
    g = np.array([shapely.box(85, 20, 85.5, 20.5), shapely.box(85.2, 20.2, 85.7, 20.7)], dtype=object)
    loc = vs.DistrictLocator(g, [0, 1])
    got = loc.locate(np.array([85.3, 85.1, 85.6]), np.array([20.3, 20.1, 20.6]))
    assert got.tolist() == [0, 0, 1] and loc.ambiguous == 1


@pytest.mark.skipif(not (ROOT / ic.DISTRICTS).exists(), reason="districts.parquet not built")
def test_locator_equals_plain_shapely_real_districts():
    dt = vs.read_districts_table(ROOT / ic.DISTRICTS)
    codes = np.array(dt.column("state_code").to_pylist())
    rows = np.flatnonzero(np.isin(codes, ["GA", "DL", "CH", "PY"])).tolist()
    if not rows:
        pytest.skip("no small pilot states in districts.parquet")
    g = vs.geoms_from_table(dt, rows)
    pts = boundary_points(g, 30000)
    for part in shapely.get_parts(shapely.union_all(g)):
        x0, y0, x1, y1 = part.bounds
        n = 40000
        pts = np.r_[pts, np.c_[RNG.uniform(x0 - 0.05, x1 + 0.05, n), RNG.uniform(y0 - 0.05, y1 + 0.05, n)]]
    check_locator(g, pts[:, 0], pts[:, 1])


# ---------------------------------------------------------------- S2 cells
def test_s2_cell_polygon_holds_its_cell():
    import s2sphere
    for lat, lon in [(20.3, 85.8), (34.2, 77.6), (15.4, 73.9), (8.1, 93.5)]:
        cid = s2sphere.CellId.from_lat_lng(s2sphere.LatLng.from_degrees(lat, lon)).parent(6)
        poly = vs.s2_cell_polygon(cid.id())
        assert poly.is_valid and poly.contains(shapely.Point(lon, lat))
        # points that S2 puts in this cell are inside the polygon (edges are great-circle arcs, densified)
        x0, y0, x1, y1 = poly.bounds
        px, py = RNG.uniform(x0, x1, 3000), RNG.uniform(y0, y1, 3000)
        inside = np.array([s2sphere.CellId.from_lat_lng(s2sphere.LatLng.from_degrees(b, a)).parent(6) == cid
                           for a, b in zip(px, py)])
        grown = poly.buffer(1e-4)
        assert shapely.contains_xy(grown, px[inside], py[inside]).all()


# ---------------------------------------------------------------- reading from byte ranges
def vida_like_table(n, lon0=85.0, lat0=20.0, span=0.5, seed=1):
    r = np.random.default_rng(seed)
    src = r.choice(["google", "microsoft"], n, p=[0.8, 0.2]).astype(object)
    src[r.random(n) < 0.002] = None
    conf = r.uniform(0.6, 1.0, n)
    conf[src != "google"] = np.nan
    conf[:12] = [0.65, 0.7, 0.75, 0.8, 0.9, 0.6499999, 0.69999, 0.9, 0.65, 0.7, 0.75, 0.8]
    area = r.lognormal(4, 1.1, n)
    area[12:30] = [20, 40, 60, 100, 200, 500, 19.9999, 39.999, 500, 500.0001, 1000, 2000, 5, 0, 499.999, 600, 700, 800]
    area[r.random(n) < 0.001] = np.nan
    cx, cy = lon0 + r.uniform(0, span, n), lat0 + r.uniform(0, span, n)
    hw = np.sqrt(np.nan_to_num(area, nan=50)) / 111320 / 2
    geom = [r.bytes(int(k)) for k in r.integers(150, 400, n)]       # stands in for the big WKB column
    bbox = pa.StructArray.from_arrays([pa.array(cx - hw), pa.array(cy - hw), pa.array(cx + hw), pa.array(cy + hw)],
                                      names=["xmin", "ymin", "xmax", "ymax"])
    return pa.table({"boundary_id": pa.array(np.full(n, 56)), "bf_source": pa.array(src, pa.string()),
                     "confidence": pa.array(conf, from_pandas=True), "area_in_meters": pa.array(area, from_pandas=True),
                     "s2_id": pa.array(np.full(n, 1)), "country_iso": pa.array(["IND"] * n),
                     "geometry": pa.array(geom, pa.binary()), "geohash": pa.array(["tdr1abcd"] * n),
                     "__index_level_0__": pa.array(np.arange(n)), "bbox": bbox})


class LocalObject:
    def __init__(self, path):
        self.data = Path(path).read_bytes()
        self.ranges = []

    def __call__(self, a, b):
        self.ranges.append((a, b))
        return self.data[a:b]


def test_range_reader_fetches_only_needed_column_chunks(tmp_path):
    p = tmp_path / "f.parquet"
    t = vida_like_table(6000)
    pq.write_table(t, p, row_group_size=500, compression="snappy")
    obj = LocalObject(p)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as pool:
        rp = vs.RemoteParquet(len(obj.data), obj, pool, batch_bytes=20_000)
        assert len(rp.batches()) > 2
        got = pa.concat_tables([tb for _, tb in rp.iter_tables()])
    assert got.equals(pq.read_table(p, columns=vs.COLUMNS))
    md = pq.read_metadata(p)
    geo = [vs.chunk_range(md.row_group(i).column(6), len(obj.data), md.created_by) for i in range(md.num_row_groups)]
    tail = len(obj.data) - vs.TAIL_BYTES                    # the footer read (last 64 KiB) may hold anything
    assert any(a == tail for a, _ in obj.ranges)
    for a, b in obj.ranges:                                   # otherwise the geometry column is never fetched
        if a < tail:
            assert all(b <= ga or a >= gb for ga, gb in geo)
    assert rp.bytes_fetched == sum(b - a for a, b in obj.ranges) < 0.5 * len(obj.data)
    src = vs.RangeSource(100)
    src.add(10, b"x" * 10)
    src.add(20, b"y" * 5)
    src.seek(15)
    assert src.read(8) == b"xxxxxyyy"
    with pytest.raises(IOError):
        src.seek(22)
        src.read(5)


def test_coalesce_and_split():
    assert vs.coalesce([(50, 60), (0, 10), (12, 20)], max_gap=2) == [(0, 20), (50, 60)]
    assert vs.split_pieces([(0, 10)], 4) == [(0, 4), (4, 8), (8, 10)]


# ---------------------------------------------------------------- one file -> parts, as the code of edd05b6
def odisha_reference(t, geoms, names):
    """process_vida.py and process_rooftop_grid.py of commit edd05b6, on a table (cell ids on the national grid)."""
    df = t.select(vs.COLUMNS).to_pandas()
    bb = pd.DataFrame(df.pop("bbox").tolist())
    x = ((bb.xmin + bb.xmax) / 2).values
    y = ((bb.ymin + bb.ymax) / 2).values
    pi, gi = shapely.STRtree(geoms).query(shapely.points(x, y), predicate="within")
    dname = np.full(len(df), None, object)
    dname[pi] = names[gi]
    keep = pd.notna(dname)
    df, bb, x, y = df[keep].reset_index(drop=True), bb[keep].reset_index(drop=True), x[keep], y[keep]
    df["district"] = dname[keep]
    df["area_bin"] = pd.cut(df.area_in_meters, vs.AREA_BINS, labels=vs.AREA_LAB, right=False)
    df["conf_bin"] = pd.cut(df.confidence.fillna(-1), vs.CONF_BINS, labels=vs.CONF_LAB, right=False)
    bins = df.groupby(["district", "area_bin", "conf_bin", "bf_source"], observed=True).agg(
        count=("area_in_meters", "size"), area_m2=("area_in_meters", "sum")).reset_index()
    df["cell_id"] = ic.cell_id(x, y)
    alls = df.groupby(["cell_id", "district"]).size().rename("all_footprints").reset_index()
    df["area_cls"] = pd.cut(df.area_in_meters, vs.GRID_AREA_BINS, labels=vs.GRID_AREA_LAB, right=False)
    df["conf_cls"] = pd.cut(df.confidence.fillna(-1), vs.CONF_BINS, labels=vs.CONF_LAB, right=False)
    ok = df.area_cls.notna() & (df.conf_cls != "<0.65")
    grid = df[ok].groupby(["cell_id", "district", "area_cls", "conf_cls"], observed=True).agg(
        count=("area_in_meters", "size"), area_m2=("area_in_meters", "sum")).reset_index()
    big = ok & (df.area_in_meters >= vs.BIG_MIN_M2)
    bd = df.loc[big, ["district", "area_in_meters", "confidence", "bf_source"]].copy()
    bd["lon"], bd["lat"] = x[big.values], y[big.values]
    for c in ["xmin", "ymin", "xmax", "ymax"]:
        bd[c] = bb.loc[big, c].values
    return {"bins": bins, "grid": grid, "all": alls, "big": bd}


def same_table(a, b, keys, vals):
    a = a.astype({k: str for k in keys if k != "cell_id"}).set_index(keys).sort_index()
    b = b.astype({k: str for k in keys if k != "cell_id"}).set_index(keys).sort_index()
    assert a.index.equals(b.index)
    for v in vals:
        np.testing.assert_allclose(a[v].to_numpy(float), b[v].to_numpy(float), rtol=1e-12)


def write_districts(path, geoms, names, states):
    import geopandas as gpd
    gpd.GeoDataFrame({"district": names, "name": names, "state": [ic.STATE_NAME[s] for s in states],
                      "state_code": states, "lgd": "", "osm_id": 0, "area_km2": 0.0},
                     geometry=list(geoms), crs=4326).to_parquet(path)


def s2_of(lat, lon, level=6):
    import s2sphere
    return str(s2sphere.CellId.from_lat_lng(s2sphere.LatLng.from_degrees(lat, lon)).parent(level).id())


def test_process_file_matches_odisha_code_and_merge_flags(tmp_path):
    # two neighbouring level-6 S2 cells near 85 E 20 N; districts: one inside the first cell, one straddling both
    s2a = s2_of(20.3, 84.6)
    pa_ = vs.s2_cell_polygon(s2a)
    x0, y0, x1, y1 = pa_.bounds
    xm = (x0 + x1) / 2
    import s2sphere
    nb = [c.id() for c in s2sphere.CellId(int(s2a)).get_edge_neighbors()]
    s2b = next(str(c) for c in nb if vs.s2_cell_polygon(c).centroid.x > pa_.centroid.x + 0.5)
    pb = vs.s2_cell_polygon(s2b)
    inner = shapely.box(xm - 0.3, 20.0, xm + 0.1, 20.4)
    straddle = shapely.box(pb.bounds[0] - 0.3, 20.0, pb.bounds[0] + 0.3, 20.4)
    geoms = np.array([inner, straddle], dtype=object)
    names = np.array(["Inner", "Straddle"], dtype=object)
    dpath = tmp_path / "districts.parquet"
    write_districts(dpath, geoms, names, ["OD", "OD"])
    # file A holds footprints over its own cell (both districts); file B is listed but never processed
    t = vida_like_table(8000, lon0=xm - 0.4, lat0=19.95, span=0.9, seed=3)
    fa = tmp_path / "a.parquet"
    pq.write_table(t, fa, row_group_size=700)
    obj = LocalObject(fa)
    listing = {"files": [{"key": "a", "s2": s2a, "bytes": len(obj.data), "etag": "e1", "last_modified": "x"},
                         {"key": "b", "s2": s2b, "bytes": 1, "etag": "e2", "last_modified": "x"}]}
    lpath = tmp_path / "listing.json"
    lpath.write_text(json.dumps(listing))
    dt = vs.read_districts_table(dpath)
    fmap = vs.file_district_map(listing["files"], dt)
    assert fmap[s2a] == [0, 1] and fmap[s2b] == [1]
    proc = tmp_path / "proc"
    digest = vs.districts_digest(dt)
    m = vs.process_file(listing["files"][0], fmap[s2a], str(dpath), digest, str(proc / "parts"),
                        conns=3, batch_bytes=30_000, fetch=obj)
    assert m["rows"] == 8000 and m["bytes_fetched"] < len(obj.data) and m["ambiguous_points"] == 0
    ref = odisha_reference(t, geoms, names)
    got = {k: pd.read_parquet(proc / "parts" / f"{s2a}.{k}.parquet") for k in ("bins", "grid", "all", "big")}
    same_table(got["bins"], ref["bins"], ["district", "area_bin", "conf_bin", "bf_source"], ["count", "area_m2"])
    same_table(got["grid"], ref["grid"], ["cell_id", "district", "area_cls", "conf_cls"], ["count", "area_m2"])
    same_table(got["all"], ref["all"], ["cell_id", "district"], ["all_footprints"])
    rb = ref["big"].sort_values(["district", "area_in_meters", "lat", "lon"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(got["big"].astype({"district": str, "bf_source": str}),
                                  rb.astype({"district": str, "bf_source": str}), check_dtype=False)
    assert m["rows_in_districts"] == ref["all"]["all_footprints"].sum()

    common = ["--districts", str(dpath), "--listing", str(lpath), "--proc-dir", str(proc)]
    app = tmp_path / "app"
    vs.main(["merge", *common, "--app-dir", str(app)])
    comp = pd.read_csv(proc / "district_complete.csv").set_index("district")
    assert comp.loc["Inner", "complete"] and not comp.loc["Straddle", "complete"]
    assert comp.loc["Straddle", "files_needed"] == 2 and comp.loc["Straddle", "files_done"] == 1
    bins = pd.read_csv(app / "building_bins.csv")
    assert set(bins["district"]) == {"Inner"}                                     # incomplete district left out
    assert bins["count"].sum() == ref["bins"].query("district == 'Inner'")["count"].sum()
    grid = pd.read_parquet(app / "rooftop_grid.parquet")
    assert str(grid["cell_id"].dtype) == "int64" and str(grid["count"].dtype) == "int32"
    assert str(grid["area_m2"].dtype) == "float32"
    big = pd.read_csv(app / "big_roofs.csv")
    assert list(big.columns) == vs.BIG_COLUMNS + ["state"] and (big["state"] == ic.STATE_NAME["OD"]).all()
    assert big["area_in_meters"].is_monotonic_decreasing and (big["area_in_meters"] >= vs.BIG_MIN_M2).all()
    meta = json.loads((proc / "rooftop_grid_meta.json").read_text())
    assert meta["totals"]["districts_complete"] == 1 and meta["id_stride"] == ic.ID_STRIDE

    vs.main(["merge", *common, "--app-dir", str(app), "--include-incomplete"])
    assert set(pd.read_csv(app / "building_bins.csv")["district"]) == {"Inner", "Straddle"}
    comp = pd.read_csv(proc / "district_complete.csv").set_index("district")
    assert not comp.loc["Straddle", "complete"] and comp.loc["Straddle", "in_outputs"]

    # a changed ETag makes the parts stale: nothing is complete any more except a district with no file left
    listing["files"][0]["etag"] = "e1-new"
    lpath.write_text(json.dumps(listing))
    vs.main(["merge", *common, "--app-dir", str(app)])
    comp = pd.read_csv(proc / "district_complete.csv").set_index("district")
    assert not comp["complete"].any()
    assert pd.read_csv(app / "building_bins.csv").empty


# ---------------------------------------------------------------- the real merged outputs (skipped until built)
APP = ROOT / "app" / "data"
GRID_AREA_LOW = {"20-40": 20, "40-60": 40, "60-100": 60, "100-200": 100, ">=200": 200}
AREA_BIN_LOW = {"<20": 0, "20-40": 20, "40-60": 40, "60-100": 60, "100-200": 100, "200-500": 200, ">=500": 500}
CONF_BIN_LOW = {"na": None, "<0.65": 0.0, "0.65-0.7": 0.65, "0.7-0.75": 0.70, "0.75-0.8": 0.75, "0.8-0.9": 0.80,
                ">=0.9": 0.90}
built = pytest.mark.skipif(not (APP / "rooftop_grid.parquet").exists() or not (APP / "building_bins.csv").exists(),
                           reason="merged rooftop outputs not built")


@pytest.fixture(scope="module")
def outputs():
    return {"bins": pd.read_csv(APP / "building_bins.csv"), "grid": pd.read_parquet(APP / "rooftop_grid.parquet"),
            "all": pd.read_parquet(APP / "rooftop_cell_all.parquet"), "big": pd.read_csv(APP / "big_roofs.csv")}


@built
@pytest.mark.parametrize("min_area,min_conf", [(40, 0.70), (100, 0.90), (20, 0.65)])
def test_grid_sums_equal_district_bins(outputs, min_area, min_conf):
    """Same footprints, same point rule: per district, the grid and the bins agree exactly for any filter
    (as tests/test_model.py of edd05b6 checked)."""
    b, g = outputs["bins"], outputs["grid"].astype({"district": str, "area_cls": str, "conf_cls": str})
    cl = b["conf_bin"].map(CONF_BIN_LOW)
    kb = b[(b["area_bin"].map(AREA_BIN_LOW) >= min_area) & (cl.isna() | (cl >= min_conf - 1e-9))]
    cg = g["conf_cls"].map(CONF_BIN_LOW)
    kg = g[(g["area_cls"].map(GRID_AREA_LOW) >= min_area) & (cg.isna() | (cg >= min_conf - 1e-9))]
    rb = kb.groupby("district")[["count", "area_m2"]].sum()
    rg = kg.groupby("district")[["count", "area_m2"]].sum()
    assert set(rb.index) == set(rg.index)
    assert (rb["count"] == rg.loc[rb.index, "count"]).all()
    np.testing.assert_allclose(rg.loc[rb.index, "area_m2"], rb["area_m2"], rtol=1e-4)


@built
def test_outputs_contract(outputs):
    b, g, a, big = outputs["bins"], outputs["grid"], outputs["all"], outputs["big"]
    assert list(b.columns) == ["district", "area_bin", "conf_bin", "bf_source", "count", "area_m2"]
    assert list(g.columns) == ["cell_id", "district", "area_cls", "conf_cls", "count", "area_m2"]
    assert [str(g[c].dtype) for c in ("cell_id", "count", "area_m2")] == ["int64", "int32", "float32"]
    assert list(a.columns) == ["cell_id", "district", "all_footprints"]
    assert list(big.columns) == vs.BIG_COLUMNS + ["state"]
    # every footprint in a district is in the bins (no NaN area or source was met) and in the per-cell counts
    fa = a.groupby(a["district"].astype(str), observed=True)["all_footprints"].sum()
    fb = b.groupby("district")["count"].sum()
    assert fa.astype("int64").to_dict() == fb.astype("int64").to_dict()
    assert set(g["district"].astype(str)) <= set(b["district"]) and set(big["district"]) <= set(b["district"])
    assert big.groupby("district").size().max() <= vs.TOP_N and (big["area_in_meters"] >= vs.BIG_MIN_M2).all()
    assert big["state"].notna().all()
    ix, iy = g["cell_id"] % ic.ID_STRIDE, g["cell_id"] // ic.ID_STRIDE
    assert ix.between(0, 3100).all() and iy.between(0, 3300).all()
    comp = pd.read_csv(ROOT / vs.ROOF_DIR / "district_complete.csv")
    meta = json.loads((ROOT / vs.ROOF_DIR / "rooftop_grid_meta.json").read_text())
    shown = set(comp.loc[comp["in_outputs"], "district"])
    assert set(b["district"]) <= shown
    if meta["complete_only"]:
        assert comp.loc[comp["in_outputs"], "complete"].all()


# ---------------------------------------------------------------- files of other partitions (border row groups)
def old_schema_table(n, lon0, lat0, span, seed=5):
    """A table in the older VIDA schema (country_iso=None, v1.1): WKB geometry, no bbox column. Footprints are
    rotated rectangles, so the bbox is not the rectangle itself; a few geometries are null or empty."""
    r = np.random.default_rng(seed)
    cx, cy = lon0 + r.uniform(0, span, n), lat0 + r.uniform(0, span, n)
    w, h = r.uniform(2e-5, 3e-4, n), r.uniform(2e-5, 3e-4, n)
    g = shapely.box(cx - w, cy - h, cx + w, cy + h)
    g = np.array([shapely.affinity.rotate(p, a, origin="centroid") for p, a in zip(g, r.uniform(0, 90, n))], object)
    wkb = list(shapely.to_wkb(g))
    wkb[3] = None
    wkb[4] = shapely.to_wkb(shapely.Polygon())
    src = r.choice(["google", "microsoft"], n).astype(object)
    conf = np.where(src == "google", r.uniform(0.6, 1.0, n), np.nan)
    area = r.lognormal(4.5, 1.0, n)
    return pa.table({"geometry": pa.array(wkb, pa.binary()), "boundary_id": pa.array(np.full(n, 0)),
                     "bf_source": pa.array(src, pa.string()), "confidence": pa.array(conf, from_pandas=True),
                     "area_in_meters": pa.array(area), "s2_id": pa.array(np.full(n, 1)),
                     "country_iso": pa.array([None] * n, pa.string())})


def with_bbox_from_geometry(t):
    """The same table with the bbox column VIDA's newer schema would have (the bounds of the geometry)."""
    b = shapely.bounds(shapely.from_wkb(t.column("geometry").to_numpy(zero_copy_only=False)))
    return t.append_column("bbox", pa.StructArray.from_arrays([pa.array(b[:, i]) for i in range(4)],
                                                              names=["xmin", "ymin", "xmax", "ymax"]))


def test_bbox_arrays_from_wkb_geometry():
    t = old_schema_table(500, 85.0, 20.0, 0.2)
    x0, y0, x1, y1 = vs.bbox_arrays(t)
    ref = shapely.bounds(shapely.from_wkb(t.column("geometry").to_numpy(zero_copy_only=False)))
    np.testing.assert_array_equal(np.c_[x0, y0, x1, y1], ref)
    assert np.isnan([x0[3], x0[4]]).all() and np.isfinite(np.delete(x0, [3, 4])).all()
    # the newer schema: the bbox column itself
    tb = with_bbox_from_geometry(t)
    np.testing.assert_array_equal(np.column_stack(vs.bbox_arrays(tb.drop_columns(["geometry"]))), ref)


def sorted_table(t, by="x"):
    """Rows ordered along x (as VIDA orders by geohash), so row groups are compact boxes."""
    x0, y0, x1, y1 = vs.bbox_arrays(t)
    return t.take(pa.array(np.argsort((x0 + x1) / 2 if by == "x" else (y0 + y1) / 2, kind="stable")))


def test_border_row_groups_keep_every_row_group_with_a_centre_inside(tmp_path):
    g = np.array([shapely.box(85.1, 20.1, 85.3, 20.3), shapely.Polygon([(85.45, 20.0), (85.6, 20.2), (85.45, 20.4)])],
                 dtype=object)
    loc = vs.DistrictLocator(g.copy(), [0, 1])
    t = sorted_table(vida_like_table(6000, lon0=84.6, lat0=19.9, span=1.4, seed=9))
    p = tmp_path / "n.parquet"
    pq.write_table(t, p, row_group_size=250)
    md = pq.read_metadata(p)
    sel = vs.border_row_groups(md, loc)
    # brute force: the row groups that hold at least one bbox centre inside a district (shapely `within`)
    x0, y0, x1, y1 = vs.bbox_arrays(t)
    inside = vs.locate_plain(g, (x0 + x1) / 2, (y0 + y1) / 2) >= 0
    rg = np.repeat(np.arange(md.num_row_groups), [md.row_group(i).num_rows for i in range(md.num_row_groups)])
    need = sorted(set(rg[inside].tolist()))
    assert set(need) <= set(sel) and 0 < len(sel) < md.num_row_groups
    # kept = the row groups whose statistics box (the closed box of their bbox values) meets a district
    for r in range(md.num_row_groups):
        x0r, y0r, x1r, y1r = (a[rg == r] for a in (x0, y0, x1, y1))
        box = shapely.box(np.nanmin(x0r), np.nanmin(y0r), np.nanmax(x1r), np.nanmax(y1r))
        assert (r in sel) == bool(shapely.intersects(g, box).any())
    # a file without bbox columns: every row group
    po = tmp_path / "old.parquet"
    pq.write_table(old_schema_table(900, 85.0, 20.0, 0.5), po, row_group_size=200)
    assert vs.border_row_groups(pq.read_metadata(po), loc) == list(range(5))


def nb_setup(tmp_path):
    """One IND file and two files of other partitions on the same S2 cell: BGD (newer schema, rows ordered along x,
    many row groups far from every district) and None (older schema, WKB only)."""
    s2 = s2_of(20.3, 84.6)
    x0, y0, _, _ = vs.s2_cell_polygon(s2).bounds
    cell = vs.s2_cell_polygon(s2)
    d1 = shapely.box(x0 + 0.30, y0 + 0.30, x0 + 0.60, y0 + 0.60)
    d2 = shapely.box(x0 + 0.60, y0 + 0.30, x0 + 0.80, y0 + 0.50)
    assert cell.contains(d1) and cell.contains(d2)
    geoms = np.array([d1, d2], dtype=object)
    names = np.array(["Alpha", "Beta"], dtype=object)
    dpath = tmp_path / "districts.parquet"
    write_districts(dpath, geoms, names, ["WB", "WB"])
    tables = {
        "ind": vida_like_table(5000, lon0=x0 + 0.25, lat0=y0 + 0.25, span=0.6, seed=11),
        "bgd": sorted_table(vida_like_table(6000, lon0=x0 + 0.25, lat0=y0 + 0.25, span=1.1, seed=12)),
        "none": old_schema_table(700, x0 + 0.5, y0 + 0.35, 0.2, seed=13),
    }
    objs, files = {}, {}
    for k, t in tables.items():
        p = tmp_path / f"{k}.parquet"
        pq.write_table(t, p, row_group_size=250)
        objs[k] = LocalObject(p)
    files["ind"] = {"key": "vida/x/country_iso=IND/" + s2 + ".parquet", "s2": s2, "bytes": len(objs["ind"].data),
                    "etag": "e-ind", "last_modified": "2024-09-03T00:00:00.000Z"}
    for k, part in (("bgd", "BGD"), ("none", "None")):
        files[k] = {"id": f"{part}-{s2}", "partition": part, "key": f"vida/x/country_iso={part}/{s2}.parquet",
                    "s2": s2, "bytes": len(objs[k].data), "etag": f"e-{k}", "last_modified": "2024-09-03T00:00:00.000Z"}
    lpath = tmp_path / "raw" / "vida_ind_files.json"
    lpath.parent.mkdir()
    lpath.write_text(json.dumps({"files": [files["ind"]]}))
    dt = vs.read_districts_table(dpath)
    nbl = {"districts_digest": vs.districts_digest(dt), "files": [files["bgd"], files["none"]]}
    vs.nb_listing_path(lpath).write_text(json.dumps(nbl))
    refs = {k: odisha_reference(t if k != "none" else with_bbox_from_geometry(t), geoms, names)
            for k, t in tables.items()}
    return dict(s2=s2, dpath=dpath, lpath=lpath, dt=dt, geoms=geoms, names=names, tables=tables, objs=objs,
                files=files, refs=refs, proc=tmp_path / "proc", app=tmp_path / "app")


def test_neighbour_files_parts_completeness_provenance_and_merge(tmp_path):
    S = nb_setup(tmp_path)
    dt, files, objs, refs, proc = S["dt"], S["files"], S["objs"], S["refs"], S["proc"]
    digest = vs.districts_digest(dt)
    allf = [files["ind"], files["bgd"], files["none"]]
    fmap = vs.file_district_map(allf, dt)
    assert list(fmap) == [S["s2"], f"BGD-{S['s2']}", f"None-{S['s2']}"] and all(v == [0, 1] for v in fmap.values())
    parts = str(proc / "parts")
    m = {}
    for k in ("ind", "bgd"):
        m[k] = vs.process_file(files[k], fmap[vs.fid(files[k])], str(S["dpath"]), digest, parts, conns=3,
                               batch_bytes=40_000, fetch=objs[k])
    # the BGD file: only its border row groups were read, every footprint inside a district was found
    mb = m["bgd"]
    md = pq.read_metadata(tmp_path / "bgd.parquet")
    assert mb["rows_file"] == 6000 and 0 < mb["row_groups_read"] < mb["row_groups"] == md.num_row_groups
    assert mb["rows"] == sum(md.row_group(i).num_rows for i in vs.border_row_groups(md, vs.DistrictLocator(
        S["geoms"].copy(), [0, 1])))
    assert mb["rows"] < 6000 and mb["bytes_fetched"] < 0.5 * len(objs["bgd"].data)
    assert mb["partition"] == "BGD" and mb["id"] == f"BGD-{S['s2']}" and mb["centres_from"] == "bbox"
    assert mb["rows_in_districts"] == refs["bgd"]["all"]["all_footprints"].sum() > 0
    for k in ("ind", "bgd"):
        got = {p: pd.read_parquet(Path(parts) / f"{vs.fid(files[k])}.{p}.parquet") for p in ("bins", "grid", "all")}
        same_table(got["bins"], refs[k]["bins"], ["district", "area_bin", "conf_bin", "bf_source"], ["count", "area_m2"])
        same_table(got["grid"], refs[k]["grid"], ["cell_id", "district", "area_cls", "conf_cls"], ["count", "area_m2"])
        same_table(got["all"], refs[k]["all"], ["cell_id", "district"], ["all_footprints"])
    rows = pd.read_parquet(Path(parts) / f"BGD-{S['s2']}.rows.parquet")
    assert list(rows.columns) == vs.ROWS_COLUMNS and len(rows) == mb["rows_in_districts"]
    assert not (Path(parts) / f"{S['s2']}.rows.parquet").exists()          # IND files keep no rows

    # merge with the None file not yet read: both districts touch it, so neither is complete
    common = ["--districts", str(S["dpath"]), "--listing", str(S["lpath"]), "--proc-dir", str(proc)]
    vs.main(["merge", *common, "--app-dir", str(S["app"])])
    comp = pd.read_csv(proc / "district_complete.csv").set_index("district")
    assert (comp["files_needed"] == 3).all() and (comp["files_done"] == 2).all() and not comp["complete"].any()
    assert (comp["other_files_needed"] == 2).all() and (comp["other_files_done"] == 1).all()
    assert pd.read_csv(S["app"] / "building_bins.csv").empty

    # the None file (older schema): centres from the WKB bounds, every row group, four columns only
    mn = vs.process_file(files["none"], fmap[vs.fid(files["none"])], str(S["dpath"]), digest, parts, conns=2,
                         fetch=objs["none"])
    assert mn["centres_from"] == "geometry" and mn["row_groups_read"] == mn["row_groups"] == 3
    assert mn["rows"] == mn["rows_file"] == 700 and mn["rows_in_districts"] == refs["none"]["all"]["all_footprints"].sum()
    got = pd.read_parquet(Path(parts) / f"None-{S['s2']}.bins.parquet")
    same_table(got, refs["none"]["bins"], ["district", "area_bin", "conf_bin", "bf_source"], ["count", "area_m2"])
    vs.main(["merge", *common, "--app-dir", str(S["app"])])
    comp = pd.read_csv(proc / "district_complete.csv").set_index("district")
    assert comp["complete"].all() and comp["in_outputs"].all() and (comp["other_files_done"] == 2).all()
    nb_fp = {k: refs[k]["all"].groupby("district")["all_footprints"].sum() for k in ("bgd", "none")}
    for d in ("Alpha", "Beta"):
        assert comp.loc[d, "footprints_other_partitions"] == nb_fp["bgd"].get(d, 0) + nb_fp["none"].get(d, 0)
    # the merged outputs are the sums over the three files (no footprint is in two files)
    bins = pd.read_csv(S["app"] / "building_bins.csv")
    want = pd.concat([refs[k]["bins"] for k in refs]).groupby("district")["count"].sum()
    assert bins.groupby("district")["count"].sum().to_dict() == want.to_dict()
    alls = pd.read_parquet(S["app"] / "rooftop_cell_all.parquet")
    assert alls["all_footprints"].sum() == sum(refs[k]["all"]["all_footprints"].sum() for k in refs)
    meta = json.loads((proc / "rooftop_grid_meta.json").read_text())
    assert meta["other_partition_files"] == sorted([f"BGD-{S['s2']}", f"None-{S['s2']}"])
    assert meta["totals"]["rows_in_districts_other_partitions"] == mb["rows_in_districts"] + mn["rows_in_districts"]
    # provenance of the extra files in the neighbour listing
    nbl = json.loads(vs.nb_listing_path(S["lpath"]).read_text())
    pv = {f["id"]: f for f in nbl["files"]}[f"BGD-{S['s2']}"]
    assert (pv["row_groups"], pv["row_groups_read"], pv["rows_read"], pv["rows_in_districts"]) == \
        (mb["row_groups"], mb["row_groups_read"], mb["rows"], mb["rows_in_districts"])
    assert pv["etag"] == "e-bgd" and pv["key"].endswith(f"country_iso=BGD/{S['s2']}.parquet")
    assert nbl["files_done"] == 2

    # the report from the parts
    vs.main(["neighbours", *common])
    nd = pd.read_csv(proc / "neighbour_districts.csv")
    assert nd["footprints"].sum() == mb["rows_in_districts"] + mn["rows_in_districts"]
    assert set(nd["partition"]) == {"country_iso=BGD", "country_iso=None"}

    # a changed row-group rule (NB_VERSION) makes the neighbour parts stale, and only them
    marker = json.loads((Path(parts) / f"BGD-{S['s2']}.done.json").read_text())
    assert vs.is_done(marker, files["bgd"], digest)
    assert not vs.is_done(marker | {"nb_version": vs.NB_VERSION + 1}, files["bgd"], digest)
    assert vs.is_done(json.loads((Path(parts) / f"{S['s2']}.done.json").read_text()), files["ind"], digest)
    # a neighbour listing made for other districts is refused
    nbl["districts_digest"] = "other"
    vs.nb_listing_path(S["lpath"]).write_text(json.dumps(nbl))
    with pytest.raises(SystemExit):
        vs.main(["merge", *common, "--app-dir", str(S["app"])])


def test_crosscheck_finds_a_footprint_in_two_partitions(tmp_path, monkeypatch):
    S = nb_setup(tmp_path)
    dt, files, objs = S["dt"], S["files"], S["objs"]
    digest = vs.districts_digest(dt)
    parts = str(S["proc"] / "parts")
    fmap = vs.file_district_map([files["ind"], files["bgd"], files["none"]], dt)
    for k in ("bgd", "none"):
        vs.process_file(files[k], fmap[vs.fid(files[k])], str(S["dpath"]), digest, parts, conns=2, fetch=objs[k])
    data = {vs.obj_url(files["ind"]["key"]): objs["ind"].data}
    monkeypatch.setattr(vs, "fetch_range", lambda url, a, b, etag=None, tries=1: data[url][a:b])
    common = ["--districts", str(S["dpath"]), "--listing", str(S["lpath"]), "--proc-dir", str(S["proc"])]
    vs.main(["crosscheck", *common, "--conns", "2"])
    res = json.loads((S["proc"] / "neighbour_crosscheck.json").read_text())
    n_in = sum(S["refs"][k]["all"]["all_footprints"].sum() for k in ("bgd", "none"))
    assert res["footprints"] == n_in and res["footprints_with_identical_bbox_in_ind"] == 0
    assert res["identical_bbox_within_other_partitions"] == 0 and res["ind_files_scanned"] == 1
    assert res["ind_rows_compared"] > 0
    # an IND file that also holds one of the BGD footprints inside a district: found
    rows = pd.read_parquet(Path(parts) / f"BGD-{S['s2']}.rows.parquet")
    t = S["tables"]["ind"]
    bb = t.column("bbox").combine_chunks()
    xs = {k: bb.field(k).to_numpy(zero_copy_only=False).copy() for k in ("xmin", "ymin", "xmax", "ymax")}
    for k in xs:
        xs[k][777] = rows[k].iloc[5]
    t2 = t.set_column(t.schema.get_field_index("bbox"), "bbox",
                      pa.StructArray.from_arrays([pa.array(xs[k]) for k in xs], names=list(xs)))
    p2 = tmp_path / "ind_dup.parquet"
    pq.write_table(t2, p2, row_group_size=250)
    data[vs.obj_url(files["ind"]["key"])] = p2.read_bytes()
    listing = json.loads(S["lpath"].read_text())
    listing["files"][0]["bytes"] = p2.stat().st_size
    S["lpath"].write_text(json.dumps(listing))
    with pytest.raises(SystemExit):
        vs.main(["crosscheck", *common, "--conns", "2"])
    res = json.loads((S["proc"] / "neighbour_crosscheck.json").read_text())
    assert res["footprints_with_identical_bbox_in_ind"] == 1


def test_write_neighbour_listing_keeps_files_meeting_districts(tmp_path, monkeypatch):
    s2 = s2_of(20.3, 84.6)
    far = s2_of(40.0, -100.0)
    x0, y0, _, _ = vs.s2_cell_polygon(s2).bounds
    dpath = tmp_path / "d.parquet"
    write_districts(dpath, [shapely.box(x0 + 0.3, y0 + 0.3, x0 + 0.6, y0 + 0.6)], np.array(["Alpha"], object), ["WB"])
    dt = vs.read_districts_table(dpath)

    def obj(part, cell):
        return {"key": f"{vs.S2_ROOT}country_iso={part}/{cell}.parquet", "s2": cell, "bytes": 10, "etag": part,
                "last_modified": "2024-09-03T00:00:00.000Z"}
    monkeypatch.setattr(vs, "list_objects", lambda prefix: [obj("IND", s2), obj("BGD", s2), obj("None", s2),
                                                           obj("USA", far)])
    out = tmp_path / vs.NB_LISTING_NAME
    doc = vs.write_neighbour_listing(out, dt, vs.districts_digest(dt))
    assert [f["id"] for f in doc["files"]] == [f"BGD-{s2}", f"None-{s2}"]
    assert doc["non_ind_objects_scanned"] == 3 and doc["districts_digest"] == vs.districts_digest(dt)
    # measured fields survive a relisting of the same object version
    doc["files"][0].update(rows_read=5, rows_in_districts=2)
    out.write_text(json.dumps(doc))
    doc2 = vs.write_neighbour_listing(out, dt, vs.districts_digest(dt))
    assert doc2["files"][0]["rows_in_districts"] == 2 and "rows_read" not in doc2["files"][1]


def test_neighbour_file_with_no_row_group_near_a_district(tmp_path):
    """A file of another partition whose S2 cell meets a district but whose row groups all lie away from it (the
    usual case for the large low-level cells): only the footer is read, empty parts are written, merge takes it."""
    S = nb_setup(tmp_path)
    dt, files, objs = S["dt"], S["files"], S["objs"]
    x0, y0, _, _ = vs.s2_cell_polygon(S["s2"]).bounds
    p = tmp_path / "far.parquet"
    pq.write_table(vida_like_table(900, lon0=x0 + 0.9, lat0=y0 + 0.7, span=0.2, seed=21), p, row_group_size=300)
    obj = LocalObject(p)
    far = {"id": f"SAU-{S['s2']}", "partition": "SAU", "key": f"vida/x/country_iso=SAU/{S['s2']}.parquet",
           "s2": S["s2"], "bytes": len(obj.data), "etag": "e-far", "last_modified": "2024-09-03T00:00:00.000Z"}
    digest = vs.districts_digest(dt)
    parts = S["proc"] / "parts"
    m = vs.process_file(far, [0, 1], str(S["dpath"]), digest, str(parts), conns=2, fetch=obj)
    assert (m["row_groups"], m["row_groups_read"], m["rows"], m["rows_in_districts"], m["rows_file"]) == (3, 0, 0, 0, 900)
    assert all(a >= len(obj.data) - vs.TAIL_BYTES for a, _ in obj.ranges)          # the footer only
    assert pd.read_parquet(parts / f"SAU-{S['s2']}.rows.parquet").empty
    for k in ("ind", "bgd", "none"):
        vs.process_file(files[k], [0, 1], str(S["dpath"]), digest, str(parts), conns=2, fetch=objs[k])
    nbl = json.loads(vs.nb_listing_path(S["lpath"]).read_text())
    nbl["files"].append(far)
    vs.nb_listing_path(S["lpath"]).write_text(json.dumps(nbl))
    common = ["--districts", str(S["dpath"]), "--listing", str(S["lpath"]), "--proc-dir", str(S["proc"])]
    vs.main(["merge", *common, "--app-dir", str(S["app"])])
    comp = pd.read_csv(S["proc"] / "district_complete.csv").set_index("district")
    assert comp["complete"].all() and (comp["other_files_done"] == 3).all()
    pv = {f["id"]: f for f in json.loads(vs.nb_listing_path(S["lpath"]).read_text())["files"]}[far["id"]]
    assert (pv["row_groups_read"], pv["rows_read"], pv["rows_in_districts"]) == (0, 0, 0)
