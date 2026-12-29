"""Site analysis (app/site_analysis.py, the Python reference of the website's circle analysis) on app/data as built
(a pilot of a few states or all of India), and the website outlines written by src/build_app_data.py.
Points are taken from the data (district outlines, the busiest grid cell, the largest roof), never hard-coded districts."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402
import model  # noqa: E402
import site_analysis as sa  # noqa: E402


@pytest.fixture(scope="module")
def data():
    return model.load_data()


@pytest.fixture(scope="module")
def shapes(data):
    return {f["properties"]["district"]: shape(f["geometry"]) for f in data["geojson"]["features"]}


@pytest.fixture(scope="module")
def farm(data):
    try:
        import farms
        fd = farms.load_farm_data()
    except (ImportError, FileNotFoundError, OSError, KeyError) as e:
        pytest.skip(f"farm layer not available: {e}")
    return fd, farms.FarmParams()


@pytest.fixture(scope="module")
def cells(data):
    return model.rooftop_cells(data, model.Params())


@pytest.fixture(scope="module")
def busiest(cells):
    """Centre of the grid cell with the largest rooftop potential (the cell table is sorted by potential)."""
    c = cells.iloc[0]
    return float(c["lat"]), float(c["lon"])


def test_every_district_is_found_at_a_point_inside_it(data, shapes):
    """A point inside each simplified outline is located in that district. With the coverage simplification the outlines
    do not overlap, so this holds for every district."""
    wrong = []
    for name, g in shapes.items():
        pt = g.representative_point()
        got = sa.locate_district(data["geojson"], pt.y, pt.x)
        if got != name:
            wrong.append((name, got))
    method = data["meta"].get("boundaries", {}).get("method", "")
    if method.startswith("coverage"):
        assert not wrong, wrong[:10]
    else:
        assert len(wrong) <= 0.02 * len(shapes), wrong[:10]


@pytest.mark.parametrize("lat,lon", [(0.0, 0.0), (51.5, -0.12), (39.9, 116.4), (27.7172, 85.3240), (23.8103, 90.4125),
                                     (6.9271, 79.8612), (15.0, 88.0), (15.0, 65.0)])
def test_points_outside_the_data_are_refused(data, lat, lon):
    """Null Island, London, Beijing, Kathmandu, Dhaka, Colombo, the Bay of Bengal, the Arabian Sea."""
    a = sa.analyse_area(data, model.Params(), lat, lon, 5)
    assert not a["ok"] and "not inside any district" in a["reason"]
    assert f"{len(data['areas']):,} districts" in a["reason"]


@pytest.mark.parametrize("r", [0.1, 30, float("nan")])
def test_bad_radius_or_coordinates_are_refused(data, busiest, r):
    lat, lon = busiest
    assert not sa.analyse_area(data, model.Params(), lat, lon, r)["ok"]
    assert not sa.analyse_area(data, model.Params(), 95, lon, 5)["ok"]


def _national_gm():
    return {"grid_deg": ic.GRID_DEG, "lon0": ic.LON0, "lat0": ic.LAT0, "id_stride": ic.ID_STRIDE}


@pytest.mark.parametrize("lat,lon,r", [(20.3, 85.8, 3.0), (28.61, 77.21, 7.0), (34.16, 77.58, 2.0), (8.08, 77.55, 5.0),
                                       (27.5, 97.4, 4.0), (6.9, 93.9, 2.5)])
def test_cells_in_circle_are_the_cells_whose_centre_is_inside(lat, lon, r):
    gm = _national_gm()
    ids = sa.cells_in_circle(gm, lat, lon, r)
    clon, clat = model.cell_bounds(ids, gm)
    assert (sa.haversine_km(lat, lon, clat + 0.005, clon + 0.005) <= r + 1e-9).all()
    # national ids: the same cells as src/india_common.py
    x1, y1 = ic.cell_bounds(ids)
    assert np.allclose(clon, x1) and np.allclose(clat, y1)
    # brute force over a wider box finds no other cell
    ix0, iy0 = ic.cell_index(lon, lat)
    ix, iy = np.meshgrid(np.arange(ix0 - 120, ix0 + 121), np.arange(iy0 - 120, iy0 + 121))
    allid = (iy * ic.ID_STRIDE + ix).ravel()
    alon, alat = model.cell_bounds(allid, gm)
    inside = allid[sa.haversine_km(lat, lon, alat + 0.005, alon + 0.005) <= r]
    assert set(inside) == set(ids)
    assert abs(len(ids) * (0.01 * 111.32) ** 2 * np.cos(np.radians(lat)) - np.pi * r * r) / (np.pi * r * r) < 0.12


def test_more_than_255_districts():
    """Districts are named by key, never by an 8-bit index: 300 squares are all found, the last ones included."""
    feats = []
    for i in range(300):
        x, y = 70 + (i % 20) * 0.5, 10 + (i // 20) * 0.5
        feats.append({"type": "Feature", "properties": {"district": f"D{i:03d}", "state": "S"},
                      "geometry": {"type": "Polygon", "coordinates": [[[x, y], [x + 0.5, y], [x + 0.5, y + 0.5], [x, y + 0.5], [x, y]]]}})
    gj = {"type": "FeatureCollection", "features": feats}
    for i in (0, 254, 255, 256, 299):
        x, y = 70 + (i % 20) * 0.5 + 0.25, 10 + (i // 20) * 0.5 + 0.25
        assert sa.locate_district(gj, y, x) == f"D{i:03d}"
    assert sa.locate_district(gj, 5.0, 70.1) is None


def test_circle_with_no_roofs_does_not_crash(data, shapes, cells):
    """Regression: an empty circle once crashed in model.rooftop_cells (string dtype times a float)."""
    gm, p = data["meta"]["rooftop_grid"], model.Params()
    kept = set(cells["cell_id"])
    # the sparsest districts first: empty circles are easiest to find there
    dens = (data["bins"].groupby("district")["count"].sum() / data["areas"].set_index("district")["area_km2"]).sort_values()
    for name in dens.index[:20]:
        x0, y0, x1, y1 = shapes[name].bounds
        for lat in np.linspace(y0, y1, 25)[1:-1]:
            for lon in np.linspace(x0, x1, 25)[1:-1]:
                ids = sa.cells_in_circle(gm, lat, lon, 0.5)
                if not kept.intersection(ids.tolist()) and sa.locate_district(data["geojson"], lat, lon):
                    a = sa.analyse_area(data, p, lat, lon, 0.5)
                    assert a["ok"] and a["roofs"]["candidates"] == 0 and a["roofs"]["potential_mw"] == 0
                    return
    pytest.fail("no empty circle found to test")


def test_roof_totals_equal_grid_sums(data, busiest):
    p = model.Params()
    lat, lon = busiest
    r = 4.0
    a = sa.analyse_area(data, p, lat, lon, r)
    assert a["ok"] and a["state"] == data["areas"].set_index("district")["state"][a["district"]]
    ids = sa.cells_in_circle(data["meta"]["rooftop_grid"], lat, lon, r)
    g = model._grid_filter(data["grid"][data["grid"]["cell_id"].isin(ids)], p)
    assert a["roofs"]["candidates"] == int(g["count"].sum()) > 0
    assert a["roofs"]["home"] == int(g.loc[g["home"], "count"].sum())
    assert a["roofs"]["home"] + a["roofs"]["larger"] == a["roofs"]["candidates"]
    assert a["roofs"]["potential_mw"] == pytest.approx(g["area_m2"].sum() * p.usable_fraction / p.m2_per_kwp / 1000)


def test_results_never_shrink_as_the_radius_grows(data, busiest):
    p = model.Params()
    lat, lon = busiest
    prev = None
    for r in (1, 2.5, 5, 10, 20):
        a = sa.analyse_area(data, p, lat, lon, r)
        cur = (a["roofs"]["candidates"], len(a["big"]), len(a["osm"]))
        if prev:
            assert all(c >= q for c, q in zip(cur, prev))
        prev = cur


def test_big_roofs_and_osm_are_inside_the_circle(data, busiest):
    p = model.Params()
    top = model.big_roofs(data, p).iloc[0]
    a = sa.analyse_area(data, p, top["lat"], top["lon"], 6)
    if not a["ok"]:  # the roof's centre fell outside the simplified outline: step to the busiest cell instead
        a = sa.analyse_area(data, p, *busiest, 6)
    assert (a["big"]["dist_km"] <= 6).all() and (a["osm"]["dist_km"] <= 6).all()
    assert len(a["big"]) > 0
    # the same roofs as model.big_roofs over all of India, filtered to the circle
    full = model.big_roofs(data, p)
    near = full[sa.haversine_km(a["lat"], a["lon"], full["lat"], full["lon"]) <= 6]
    key = lambda b: set(model.roof_key(b["district"], b["lat"], b["lon"], b["area_in_meters"]))  # noqa: E731
    assert key(near) == key(a["big"])
    m = near.set_index(model.roof_key(near["district"], near["lat"], near["lon"], near["area_in_meters"]).to_numpy())
    b = a["big"].set_index(model.roof_key(a["big"]["district"], a["big"]["lat"], a["big"]["lon"], a["big"]["area_in_meters"]).to_numpy())
    assert (m.loc[b.index, "rank_in_district"].to_numpy() == b["rank_in_district"].to_numpy()).all()


def test_farm_numbers_match_the_screen_and_stay_separate(data, farm):
    import farms
    fd, fp = farm
    p = model.Params()
    fall = fd["patches"][fd["patches"]["land_basis"] == fp.land_basis]
    fs = farms.screen(fd["patches"], fp, data["solar"], p.performance_ratio)
    if not len(fs):
        pytest.skip("no screened farm patch in the data")
    top = fs.sort_values("area_ha", ascending=False).iloc[0]
    lat, lon, r = float(top["lat"]), float(top["lon"]), 10
    a = sa.analyse_area(data, p, lat, lon, r, fall, fs, fd["substations"])
    if not a["ok"]:
        pytest.skip("the largest patch's centre is outside the simplified district outlines")
    near = fs[sa.haversine_km(lat, lon, fs["lat"], fs["lon"]) <= r]
    assert a["farm"]["patches"] == len(near) and a["farm"]["mw"] == pytest.approx(near["capacity_mw"].sum())
    assert a["farm"]["patches"] <= a["farm"]["patches_any"]
    assert 0 <= a["substation"]["dist_km"] < 100
    # rooftop and farm MW are never summed into one figure
    rooftop_mw, farm_mw = a["roofs"]["potential_mw"], a["farm"]["mw"]
    total = f"{rooftop_mw + farm_mw:,.0f} MW"
    assert not any(total in text for _, text in a["verdict"])


def test_verdict_names_the_shipped_list_size(data, busiest):
    lat, lon = busiest
    a = sa.analyse_area(data, model.Params(), lat, lon, 0.5)
    a["big"] = a["big"].iloc[:0]
    text = " ".join(t for _, t in sa.verdict(a))
    assert f"the {data['meta']['rooftop_grid']['top_n']:,} largest" in text


# ---------------- the website outlines (src/build_app_data.py) ----------------
def test_outline_files(data):
    areas = data["areas"]
    props = [f["properties"] for f in data["geojson"]["features"]]
    assert [p["district"] for p in props] == list(areas["district"])
    assert all(set(p) == {"district", "state"} for p in props)
    assert [p["state"] for p in props] == list(areas["state"])
    states = json.loads((model.DATA / "states.geojson").read_text(encoding="utf-8"))
    assert sorted(f["properties"]["state"] for f in states["features"]) == sorted(areas["state"].unique())
    assert all(f["properties"]["code"] == ic.CODE_OF_STATE[f["properties"]["state"]] for f in states["features"])
    india = json.loads((model.DATA / "india.geojson").read_text(encoding="utf-8"))
    assert india["features"][0]["geometry"]["type"] in ("Polygon", "MultiPolygon")
    # as written (rounded coordinates): valid polygons, RFC 7946 rings (exterior counterclockwise), in all three files
    for name, fc in (("districts", data["geojson"]), ("states", states), ("india", india)):
        g = [shape(f["geometry"]) for f in fc["features"]]
        invalid = [(i, shapely.is_valid_reason(x)) for i, x in enumerate(g) if not x.is_valid]
        assert not invalid, (name, invalid[:5])
        cw = sum(not p.exterior.is_ccw for p in shapely.get_parts(g))
        assert cw == 0, f"{name}: {cw} clockwise exterior rings"
    # the simplified outlines keep each district's area within a few per cent (equal-area areas from the full polygons).
    # The geodesic area is signed by ring orientation: orient first, so this measures area only (orientation: above).
    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    simp = pd.Series({f["properties"]["district"]:
                      geod.geometry_area_perimeter(shapely.orient_polygons(shape(f["geometry"])))[0] / 1e6
                      for f in data["geojson"]["features"]})
    rel = (simp / areas.set_index("district")["area_km2"] - 1).abs()
    big = areas.set_index("district")["area_km2"] > 100
    assert rel[big].max() < 0.05, rel[big].nlargest(3).to_dict()


# Widest gap between neighbouring outlines that counts as a rounding sliver, in grid cells of the written files (a test
# tolerance, not a model input). Snap-rounding moves a vertex by at most about 0.7 of a grid cell, so a sliver it opened
# between neighbours would be narrower than two cells (2e-4 deg, about 22 m). Wider gaps are real: land or sea that no
# OpenStreetMap district covers (the narrowest in the build of 2026-12-17: Pithoragarh, between 2e-4 and 3e-4 deg, already
# in the unrounded simplified coverage).
SLIVER_GRID_CELLS = 2


def test_district_outlines_do_not_overlap(data, shapes):
    """The outlines as written are one exact polygon coverage: every polygon valid, no overlaps, shared borders with
    identical vertices, and no sliver gap between neighbours (src/build_app_data.py snap-rounds the coverage to the
    4-decimal grid before writing, so rounding neither breaks a polygon nor opens or closes a border). Wider gaps are
    allowed: the OpenStreetMap districts themselves leave some (land or sea no district covers)."""
    boundaries = data["meta"].get("boundaries", {})
    if not boundaries.get("method", "").startswith("coverage"):
        pytest.skip("outlines simplified one by one (not a coverage)")
    geoms = list(shapes.values())
    invalid = [(k, shapely.is_valid_reason(g)) for k, g in shapes.items() if not g.is_valid]
    assert not invalid, invalid[:5]
    assert bool(shapely.coverage_is_valid(geoms))
    edges = shapely.coverage_invalid_edges(geoms, gap_width=SLIVER_GRID_CELLS * boundaries["grid_deg"])
    slivers = [k for k, e in zip(shapes, edges) if not e.is_empty]
    assert not slivers, slivers[:10]
    tree = shapely.STRtree(geoms)
    i, j = tree.query(geoms, predicate="intersects")
    pairs = [(a, b) for a, b in zip(i, j) if a < b]
    worst = max((shapely.intersection(geoms[a], geoms[b]).area for a, b in pairs), default=0.0)
    assert worst < 1e-9, worst
