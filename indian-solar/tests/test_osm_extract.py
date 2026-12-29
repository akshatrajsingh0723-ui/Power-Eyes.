"""OpenStreetMap layers (src/osm_extract.py): the tag filters of the replaced Overpass queries, voltage and name parsing, a
small synthetic OSM file through the cut and the polygon / power scans, then the schema of the written layers."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely
from shapely.geometry import Point

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402
import osm_extract as ox  # noqa: E402

OSM = ROOT / ox.OSM_DIR


@pytest.mark.parametrize("ty, tags, want", [
    ("n", {"power": "generator", "generator:source": "solar"}, True),
    ("w", {"power": "plant", "plant:source": "solar"}, True),
    ("w", {"power": "plant", "plant:source": "coal"}, False),
    ("w", {"power": "generator", "generator:source": "wind"}, False),
    ("w", {"power": "generator", "plant:source": "solar"}, False),
])
def test_solar_filter(ty, tags, want):
    assert ox.is_solar(ty, tags) is want


def test_power_filters():
    assert ox.is_substation("n", {"power": "substation"}) and ox.is_substation("r", {"power": "substation"})
    assert ox.is_line("w", {"power": "line"}) and not ox.is_line("r", {"power": "line"})
    assert not ox.is_line("w", {"power": "minor_line"})


def test_polygon_filters():
    assert ox.is_protected("w", {"boundary": "protected_area"}) and ox.is_protected("r", {"leisure": "nature_reserve"})
    assert not ox.is_protected("w", {"boundary": "administrative"})
    assert ox.is_water("w", {"natural": "water"}) and ox.is_water("r", {"landuse": "reservoir"})
    assert not ox.is_water("w", {"waterway": "river"})


@pytest.mark.parametrize("ty, tags, want", [
    ("w", {"ownership": "private"}, True), ("r", {"ownership": "national"}, True), ("n", {"ownership": "private"}, False),
    ("w", {"access": "private", "landuse": "industrial"}, True), ("r", {"access": "private", "landuse": "farmland"}, True),
    ("w", {"access": "private", "leisure": "park"}, True), ("r", {"access": "private", "leisure": "park"}, False),
    ("w", {"access": "private", "amenity": "school"}, True), ("w", {"access": "private", "man_made": "works"}, True),
    ("w", {"access": "private", "highway": "service"}, False), ("w", {"access": "yes", "landuse": "farmland"}, False),
])
def test_ownership_filter_is_the_farm_ownership_query(ty, tags, want):
    assert ox.is_ownership(ty, tags) is want


def test_admin_and_place_filters():
    assert ox.is_admin("r", {"boundary": "administrative", "admin_level": "5"})
    assert not ox.is_admin("r", {"boundary": "administrative", "admin_level": "6"})
    assert not ox.is_admin("w", {"boundary": "administrative", "admin_level": "4"})
    assert ox.is_boundary_way("w", {"boundary": "disputed"}) and not ox.is_boundary_way("w", {"boundary": "administrative",
                                                                                               "admin_level": "8"})
    assert ox.is_place("n", {"place": "village", "name": "X"}) and not ox.is_place("n", {"place": "village"})
    assert not ox.is_place("n", {"place": "locality", "name": "X"}) and not ox.is_place("w", {"place": "town", "name": "X"})


@pytest.mark.parametrize("voltage, kv", [("220000;132000;33000", 220.0), ("33 kV", 33.0), ("33", 33.0), ("11000", 11.0),
                                         ("", None), ("unknown", None), ("400000/220000", 400.0), (None, None),
                                         # no voltage above 0 is missing, never 0 kV (the HVDC earth electrode way 413377364)
                                         ("0", None), ("0;0", None), ("0;132000", 132.0),
                                         # a small value next to volts is the low-voltage side in volts, not kV
                                         # (ways 359554864 "22kV/433V Substation", 1567498051 "Sub Station 11KV/433V")
                                         ("22000;433", 22.0), ("11000;433", 11.0), ("11000;430", 11.0), ("11000;440", 11.0),
                                         ("220", 220.0), ("33kv", 33.0), ("11 kV;0.433 kV", 11.0), ("433V", 0.433),
                                         # separators mappers use besides ";"
                                         ("765000:400000", 765.0), ("33000-11000", 33.0), ("220000,33000", 220.0)])
def test_parse_kv(voltage, kv):
    assert ox.parse_kv(voltage) == kv


def test_voltages_and_zero_voltage():
    assert ox.voltages_v("11000;433") == [11000.0, 433.0] and ox.voltages_v("33;11") == [33000.0, 11000.0]
    assert ox.voltages_v("") == [] and ox.voltages_v("unknown") == []
    assert ox.is_zero_voltage("0") and ox.is_zero_voltage("0;0")
    assert not ox.is_zero_voltage("") and not ox.is_zero_voltage("unknown") and not ox.is_zero_voltage("0;132000")


def test_kind_rule():
    assert ox.kind_of({"power": "plant"}) == "plant"
    assert ox.kind_of({"power": "generator", "location": "Rooftop"}) == "rooftop"
    assert ox.kind_of({"power": "generator", "location": "roof"}) == "rooftop"
    assert ox.kind_of({"power": "generator"}) == "other"


def test_alt_names():
    t = {"name": "Bhubaneswar", "name:en": "Bhubaneswar", "name:or": "ଭୁବନେଶ୍ୱର", "name:hi": "भुवनेश्वर",
         "alt_name": "Bhubaneshwar;Ekamra", "old_name": "Ekamra", "name:fr": "Bhubaneswar-fr"}
    assert ox.alt_names(t) == "भुवनेश्वर;ଭୁବନେଶ୍ୱର;Bhubaneshwar;Ekamra"
    assert ox.alt_names({"name": "X"}) == ""


# ---------------------------------------------------------------- a synthetic extract
def _node(i, lon, lat, tags=None):
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in (tags or {}).items())
    return f'<node id="{i}" version="1" lat="{lat}" lon="{lon}">{t}</node>'


def _way(i, refs, tags=None):
    nd = "".join(f'<nd ref="{r}"/>' for r in refs)
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in (tags or {}).items())
    return f'<way id="{i}" version="1">{nd}{t}</way>'


def _rel(i, members, tags):
    m = "".join(f'<member type="{ty}" ref="{r}" role="{role}"/>' for ty, r, role in members)
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
    return f'<relation id="{i}" version="1">{m}{t}</relation>'


@pytest.fixture()
def extract(tmp_path, monkeypatch):
    sq = [(85.0, 20.0), (85.01, 20.0), (85.01, 20.01), (85.0, 20.01)]      # about 1 km square
    nodes = [_node(i + 1, *p) for i, p in enumerate(sq)]
    nodes += [_node(5, 85.1, 20.1, {"power": "generator", "generator:source": "solar", "location": "roof"}),
              _node(6, 85.2, 20.2), _node(7, 85.3, 20.2),
              _node(8, 85.5, 20.5), _node(9, 85.52, 20.5), _node(10, 85.52, 20.52), _node(11, 85.5, 20.52),
              _node(12, 85.6, 20.6), _node(13, 85.62, 20.6), _node(14, 85.62, 20.62)]
    ways = [_way(100, [1, 2, 3, 4, 1], {"power": "plant", "plant:source": "solar", "name": "Square plant"}),
            _way(101, [6, 7], {"power": "line", "voltage": "132000"}),
            _way(102, [8, 9, 10, 11, 8]), _way(103, [12, 13, 14]),
            _way(104, [12, 14], {}),
            _way(105, [6, 7, 6], {"power": "substation"})]
    rels = [_rel(200, [("w", 102, "outer")], {"type": "multipolygon", "boundary": "protected_area", "name": "Reserve"}),
            _rel(201, [("w", 103, "outer"), ("w", 104, "outer")], {"type": "site", "leisure": "nature_reserve"})]
    path = tmp_path / "mini.osm"
    path.write_text('<?xml version="1.0" encoding="UTF-8"?><osm version="0.6" generator="test">'
                    + "".join(nodes + ways + rels) + "</osm>", encoding="utf-8")
    monkeypatch.setattr(ox, "WORK", tmp_path / "work")
    return path


def test_cut_and_power_scan(extract):
    ox.cut(["power"], src=extract, src_sha256="x")
    assert (ox.WORK / "power.osm.pbf").exists() and json.loads((ox.WORK / "power.json").read_text())["matched"]["way"] == 3
    stats = {}
    sol, subs, lines = ox.scan_power(ox.cut_path("power"), stats)
    assert sorted(zip(sol["osm_type"], sol["osm_id"])) == [("node", 5), ("way", 100)]
    plant = sol[sol["osm_id"] == 100].iloc[0]
    assert plant["wkb"] is not None and abs(plant["c_lat"] - 20.005) < 1e-9 and abs(plant["c_lon"] - 85.005) < 1e-9
    assert shapely.from_wkb(plant["wkb"]).area == pytest.approx(1e-4)
    assert sol[sol["osm_id"] == 5].iloc[0]["wkb"] is None
    assert len(subs) == 1 and abs(subs.iloc[0]["lon"] - 85.25) < 1e-9
    assert len(lines) == 1 and lines.iloc[0]["voltage"] == "132000"


def test_cut_is_reused_while_the_source_is_the_same(extract):
    ox.cut(["power"], src=extract, src_sha256="x")
    before = (ox.WORK / "power.osm.pbf").stat().st_mtime_ns
    ox.cut(["power"], src=extract, src_sha256="x")
    assert (ox.WORK / "power.osm.pbf").stat().st_mtime_ns == before
    ox.cut(["power"], src=extract, src_sha256="y")
    assert json.loads((ox.WORK / "power.json").read_text())["source_sha256"] == "y"


def test_polygons_from_multipolygons_and_from_other_relation_types(extract):
    ox.cut(["protected"], src=extract, src_sha256="x")
    stats = {}
    recs = list(ox.iter_polygons(ox.cut_path("protected"), ox.is_protected, ox.PROTECTED_TAGS, stats))
    by_id = {r["osm_id"]: r for r in recs}
    assert by_id[200]["assembly"] == "libosmium" and by_id[200]["name"] == "Reserve"
    assert by_id[201]["assembly"] == "member_rings"      # type=site: rebuilt from its member rings
    assert shapely.from_wkb(by_id[201]["wkb"]).area == pytest.approx(0.5 * 0.02 * 0.02)
    assert stats["relation_polygons"] == 1 and stats["relation_fallback"] == 1


def test_ring_polygons_merge_pieces():
    pieces = [[(0, 0), (1, 0), (1, 1)], [(1, 1), (0, 1), (0, 0)]]
    polys = ox.ring_polygons(pieces)
    assert len(polys) == 1 and polys[0].area == 1


def test_polygonal_drops_stray_lines():
    g = shapely.GeometryCollection([shapely.box(0, 0, 1, 1), shapely.LineString([(2, 2), (3, 3)])])
    assert ox.polygonal(g).equals(shapely.box(0, 0, 1, 1))
    assert ox.polygonal(None) is None


# ---------------------------------------------------------------- the written layers
def _layer(name):
    p = OSM / f"{name}.parquet"
    if not p.exists():
        pytest.skip(f"{p} not written yet: run python src/osm_extract.py")
    import geopandas as gpd
    g = gpd.read_parquet(p)
    assert g.crs.to_epsg() == 4326
    return g


def test_manifest_records_the_extract():
    p = OSM / "manifest.json"
    if not p.exists():
        pytest.skip("no manifest yet")
    m = json.loads(p.read_text())
    e = m["extract"]
    assert e["file"] == ox.PBF_NAME and e["md5_matches_published"] and len(e["sha256"]) == 64 and len(e["md5"]) == 32
    assert m["snapshot"] == e["snapshot"] and m["snapshot"].endswith("Z")
    for name, rec in m["layers"].items():
        assert rec["rows"] > 0 and rec["run_date"], name


@pytest.mark.parametrize("name, cols", [
    ("solar", ["osm_type", "osm_id", "lat", "lon", "pos", "kind", "power", "location", "output_power", "name", "area_m2",
               "district", "state", "state_code", "geometry"]),
    ("substations", ["osm_type", "osm_id", "lat", "lon", "kv", "voltage", "substation", "name", "operator", "district",
                     "state", "state_code", "geometry"]),
    ("lines", ["osm_id", "kv", "voltage", "minx", "miny", "maxx", "maxy", "geometry"]),
    ("protected", ["osm_type", "osm_id", *ox.PROTECTED_TAGS, "minx", "miny", "maxx", "maxy", "geometry"]),
    ("water", ["osm_type", "osm_id", *ox.WATER_TAGS, "minx", "miny", "maxx", "maxy", "geometry"]),
    ("ownership", ["osm_type", "osm_id", *ox.OWNERSHIP_TAGS, "minx", "miny", "maxx", "maxy", "geometry"]),
    ("places", ["osm_id", "name", "name_en", "alt_names", "place", "lat", "lon", "district", "state", "state_code",
                "geometry"]),
])
def test_layer_schema(name, cols):
    g = _layer(name)
    assert list(g.columns) == cols
    assert len(g) > 0 and g["osm_id"].dtype == np.int64
    key = ["osm_type", "osm_id"] if "osm_type" in g else ["osm_id"]
    assert not g.duplicated(key).any()
    if "state_code" in g:
        assert g["state_code"].isin(ic.STATE_CODES).all()
        assert (g["state"] == g["state_code"].map(ic.STATE_NAME)).all()
        d = g["district"].dropna()
        districts = pd.read_parquet(ROOT / ic.DISTRICTS, columns=["district", "state_code"])
        assert d.isin(districts["district"]).all()
    if "minx" in g:
        b = g.geometry.bounds
        assert np.allclose(b["minx"], g["minx"]) and np.allclose(b["maxy"], g["maxy"])
        if name != "lines":
            assert set(g.geometry.geom_type) <= {"Polygon", "MultiPolygon"} and g.geometry.is_valid.all()


def test_substation_kv_is_the_parsed_tag():
    """kv is parse_kv of the voltage tag: above 0 or missing (a 0 V tag is missing, never 0 kV)."""
    g = _layer("substations")
    want = pd.Series([ox.parse_kv(v) for v in g["voltage"]], index=g.index, dtype=float)
    assert g["kv"].dropna().gt(0).all()
    assert (g["kv"].isna() == want.isna()).all() and np.allclose(g["kv"].dropna(), want.dropna())


def test_solar_points_inside_outlines_and_kinds():
    g = _layer("solar")
    assert set(g["kind"]) <= {"plant", "rooftop", "other"} and set(g["power"]) <= {"generator", "plant"}
    out = g[g["pos"] == "outline"]
    assert len(out) and out.geometry.notna().all() and (out["area_m2"] > 0).all()
    s = out.sample(min(len(out), 2000), random_state=0)
    assert all(geom.buffer(1e-7).contains(Point(lon, lat)) for geom, lon, lat in zip(s.geometry, s["lon"], s["lat"]))
    assert g.loc[g["pos"] == "centre", "geometry"].isna().all()


def test_places_have_names_and_kinds():
    g = _layer("places")
    assert set(g["place"]) <= set(ox.PLACE_KINDS) and (g["name"].str.strip() != "").all()


def test_water_can_be_read_by_box():
    p = OSM / "water.parquet"
    if not p.exists():
        pytest.skip("no water layer yet")
    box = (85.7, 20.2, 85.9, 20.4)
    part = ox.read_box(p, box)
    full = _layer("water")
    want = full[(full["maxx"] >= box[0]) & (full["minx"] <= box[2]) & (full["maxy"] >= box[1]) & (full["miny"] <= box[3])]
    assert sorted(zip(part["osm_type"], part["osm_id"])) == sorted(zip(want["osm_type"], want["osm_id"]))
    assert len(part) > 0


def test_odisha_regression_counts():
    """The Odisha site (OSM snapshots of early December 2026) had 501 substations, 326 solar features and 13,030
    places; the India extract (2026-12-15) restricted to Odisha should be close."""
    subs, sol, pl = _layer("substations"), _layer("solar"), _layer("places")
    assert abs((subs["state_code"] == "OD").sum() - 501) <= 25
    assert abs((sol["state_code"] == "OD").sum() - 326) <= 33
    assert abs((pl["state_code"] == "OD").sum() - 13030) <= 650
