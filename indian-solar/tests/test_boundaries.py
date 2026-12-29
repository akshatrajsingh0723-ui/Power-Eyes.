"""District and state boundaries (src/build_boundaries.py): ring repair, overlap rules and decisions on small synthetic
cases, then the schema and the tiling of the written data/processed/districts.parquet and states.parquet."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely
from shapely.geometry import Polygon, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import build_boundaries as bb  # noqa: E402
import india_common as ic  # noqa: E402

DISTRICTS = ROOT / ic.DISTRICTS
STATES = ROOT / bb.STATES_OUT
need_data = pytest.mark.skipif(not DISTRICTS.exists() or not STATES.exists(),
                               reason="run python src/build_boundaries.py first")


# ---------------------------------------------------------------- synthetic ways (about 1.1 km per 0.01 degree)
def _way(ids, xy, boundary="", level=""):
    return {"refs": np.array(ids, dtype=np.int64), "xy": np.array(xy, float), "boundary": boundary, "level": level}


def _square_without_east_side():
    """A 0.1-degree square district (relation level 5) whose east side is missing: two member ways, open at nodes 2, 3."""
    ways = {10: _way([3, 4, 1], [(80.1, 20.1), (80.0, 20.1), (80.0, 20.0)], "member", "5"),
            11: _way([1, 2], [(80.0, 20.0), (80.1, 20.0)], "member", "5")}
    members = [("w", 10, "outer"), ("w", 11, "outer")]
    return ways, members


def test_display_name_prefers_english_and_drops_district():
    assert bb.display_name({"name": "Leh district", "name:en": "Leh district"}) == "Leh"
    assert bb.display_name({"name": "Rajouri", "name:en": "Rajouri District"}) == "Rajouri"
    assert bb.display_name({"name": "Nubra"}) == "Nubra"
    assert bb.display_name({"name": "District Park Nagar"}) == "District Park Nagar"


def test_latin_allows_diacritics_but_not_other_scripts():
    assert bb.latin("Zünheboto") and bb.latin("Medchal–Malkajgiri") and bb.latin("Tseminyü")
    assert not bb.latin("लेह") and not bb.latin("ଖୋର୍ଦ୍ଧା")


def test_min_matching_finds_least_total_cost():
    pts = np.array([0.0, 1.0, 10.0, 11.5])
    cost = np.abs(pts[:, None] - pts[None, :])
    np.fill_diagonal(cost, np.inf)
    assert sorted(bb.min_matching(cost)) == [(0, 1), (2, 3)]


def test_open_ends_include_a_way_running_past_a_junction():
    ways = {1: _way([1, 2, 3, 4], [(0, 0), (1, 0), (2, 0), (3, 0)]), 2: _way([2, 5], [(1, 0), (1, 1)])}
    adj = bb.member_graph([("w", 1, "outer"), ("w", 2, "outer")], ways)
    assert bb.open_ends(adj) == [1, 4, 5]


def test_gap_closed_with_a_straight_segment_when_no_boundary_way_bridges_it():
    ways, members = _square_without_east_side()
    g, gaps = bb.repaired_polygon("5", members, ways)
    assert g.equals(box(80.0, 20.0, 80.1, 20.1).normalize()) or g.symmetric_difference(box(80.0, 20.0, 80.1, 20.1)).area < 1e-12
    assert [x["how"] for x in gaps] == ["straight segment"] and 10 < gaps[0]["straight_km"] < 12


def test_gap_closed_along_an_osm_boundary_way_when_one_bridges_it():
    ways, members = _square_without_east_side()
    # a national-border way bulging 0.02 degree east between the loose ends (path about 1.4 x the straight gap)
    ways[20] = _way([2, 7, 8, 3], [(80.1, 20.0), (80.12, 20.0), (80.12, 20.1), (80.1, 20.1)], "administrative", "2")
    g, gaps = bb.repaired_polygon("5", members, ways)
    assert gaps[0]["how"] == "along OSM boundary ways"
    assert abs(g.area - 0.1 * 0.12) < 1e-9


def test_boundary_ways_below_the_relation_level_are_not_used():
    ways, members = _square_without_east_side()
    ways[20] = _way([2, 7, 8, 3], [(80.1, 20.0), (80.12, 20.0), (80.12, 20.1), (80.1, 20.1)], "administrative", "6")
    _, gaps = bb.repaired_polygon("5", members, ways)
    assert gaps[0]["how"] == "straight segment"


def test_a_long_detour_is_not_taken():
    ways, members = _square_without_east_side()
    # path about 2 + 0.1 + ... = far more than PATH_MAX_RATIO times the 11 km gap
    ways[20] = _way([2, 7, 8, 3], [(80.1, 20.0), (80.6, 20.0), (80.6, 20.1), (80.1, 20.1)], "administrative", "2")
    g, gaps = bb.repaired_polygon("5", members, ways)
    assert gaps[0]["how"] == "straight segment" and abs(g.area - 0.01) < 1e-9


def test_odd_number_of_ends_leaves_one_tail_open():
    ways, members = _square_without_east_side()
    # three member ways meet at node 2: the south side, a stray tail going south (to 9), and half of the east side
    # (to 5); loose ends 3, 5, 9: the least closing length joins 5 to 3 and leaves the tail at 9 open
    ways[12] = _way([2, 9], [(80.1, 20.0), (80.1, 19.95)], "member", "5")
    ways[13] = _way([2, 5], [(80.1, 20.0), (80.1, 20.05)], "member", "5")
    members = members + [("w", 12, "outer"), ("w", 13, "outer")]
    g, gaps = bb.repaired_polygon("5", members, ways)
    assert sorted((x["how"], x["ends"]) for x in gaps) == [("loose tail left open", (9,)), ("straight segment", (3, 5))]
    assert abs(g.area - 0.01) < 1e-9


def test_overlaps_and_trim():
    import geopandas as gpd
    a = box(80.0, 20.0, 80.1, 20.1)
    b = box(80.09, 20.0, 80.2, 20.1)   # overlaps a by 10 % of a
    c = box(80.2, 20.0, 80.3, 20.1)    # touches b only
    gdf = gpd.GeoDataFrame({"osm_id": [1, 2, 3]}, geometry=[a, b, c], crs=4326)
    ov = bb.overlaps(gdf)
    assert ov["over_tol"].tolist() == [True] and (ov["i"].tolist(), ov["j"].tolist()) == ([0], [1])
    t = bb.trim(gdf, {2})
    assert not bb.overlaps(t)["over_tol"].any()
    assert t.geometry.iloc[0].equals(a) and abs(t.geometry.iloc[1].area - 0.1 * 0.1) < 1e-9


def _decisions(tmp_path, rows):
    p = tmp_path / "d.csv"
    pd.DataFrame(rows, columns=bb.DECISION_COLUMNS).to_csv(p, index=False)
    return p


def test_hand_decisions_are_read_and_checked(tmp_path):
    good = {"osm_id": "5", "name": "X", "state_code": "LA", "decision": "drop", "reason": "evidence"}
    auto = {"osm_id": "6", "name": "Y", "state_code": "", "decision": "drop_outside", "reason": "auto: ..."}
    df = bb.read_decisions(_decisions(tmp_path, [good, auto]))
    assert df["osm_id"].tolist() == [5] and df["decision"].tolist() == ["drop"]
    with pytest.raises(ValueError, match="reason"):
        bb.read_decisions(_decisions(tmp_path, [{**good, "reason": " "}]))
    with pytest.raises(ValueError, match="one hand decision"):
        bb.read_decisions(_decisions(tmp_path, [good, {**good, "decision": "keep"}]))
    p = tmp_path / "bad.csv"
    p.write_text("osm_id,decision\n1,drop\n")
    with pytest.raises(ValueError, match="columns"):
        bb.read_decisions(p)


def test_committed_decisions_file_is_valid():
    path = ROOT / bb.DECISIONS
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert list(df.columns) == bb.DECISION_COLUMNS
    bb.read_decisions(path)
    assert set(df["decision"]) <= {*bb.HAND_DECISIONS, "drop_outside", "drop_no_geometry", "drop_overlap_lgd", "repair"}
    assert df["reason"].str.strip().ne("").all()


def test_tracker_district_counts_read_the_saved_pages():
    counts = bb.tracker_district_counts(ROOT / bb.TRACKER_DIR)
    if not counts:
        pytest.skip("tracker pages not saved")
    assert counts.get("GA") == 2 and counts.get("OD") == 30


# ---------------------------------------------------------------- the written data
@need_data
def test_district_table_schema():
    import geopandas as gpd
    d = gpd.read_parquet(DISTRICTS)
    assert list(d.columns) == ic.DISTRICT_COLUMNS
    assert d.crs.to_epsg() == 4326
    assert d.geometry.is_valid.all() and not d.geometry.is_empty.any()
    assert set(d.geometry.geom_type) <= {"Polygon", "MultiPolygon"}
    assert d["osm_id"].dtype == np.int64 and d["osm_id"].is_unique
    assert (d["area_km2"] > 0).all()
    assert d["lgd"].map(type).eq(str).all()
    assert (d["state"] == d["state_code"].map(ic.STATE_NAME)).all()
    assert not d["name"].str.contains(r"\s[Dd]istrict$").any()
    assert list(d.sort_values(["state", "district"])["district"]) == list(d["district"])


@need_data
def test_district_keys_and_lgd_codes_are_unique():
    import geopandas as gpd
    d = gpd.read_parquet(DISTRICTS)
    assert d["district"].is_unique
    assert d["district"].tolist() == ic.unique_district_keys(d["name"], d["state"])
    lgd = d.loc[d["lgd"] != "", "lgd"]
    assert lgd.is_unique and lgd.str.fullmatch(r"\d+").all()


@need_data
def test_every_state_present_once_with_districts():
    import geopandas as gpd
    s = gpd.read_parquet(STATES)
    d = gpd.read_parquet(DISTRICTS)
    assert list(s.columns) == ["state", "state_code", "osm_id", "geometry"] and s.crs.to_epsg() == 4326
    assert sorted(s["state_code"]) == sorted(ic.STATE_CODES) and s["state_code"].is_unique
    assert s.geometry.is_valid.all()
    assert sorted(d["state_code"].unique()) == sorted(ic.STATE_CODES)


@need_data
def test_no_overlaps_above_tolerance():
    import geopandas as gpd
    d = gpd.read_parquet(DISTRICTS).reset_index(drop=True)
    ov = bb.overlaps(d)
    keep = set(pd.read_csv(ROOT / bb.DECISIONS, dtype=str).query("decision == 'keep'")["osm_id"].astype(int))
    bad = [(d["district"][r.i], d["district"][r.j], round(r.share, 3)) for r in ov[ov["over_tol"]].itertuples()
           if not {d["osm_id"][r.i], d["osm_id"][r.j]} & keep]
    assert bad == []


@need_data
def test_districts_cover_their_states():
    """Gaps above GAP_FLAG are only where they are known and explained: Lakshadweep's relation includes sea, and
    Gujarat's districts leave out the Gir Wildlife Sanctuary (OSM relation 9403363)."""
    import geopandas as gpd
    gaps = bb.gaps_by_state(gpd.read_parquet(STATES), gpd.read_parquet(DISTRICTS)).set_index("state_code")
    flagged = set(gaps.index[gaps["gap_pct"] > 100 * bb.GAP_FLAG])
    assert flagged <= {"LD", "GJ"}
    assert gaps.loc["GJ", "gap_pct"] < 1.0
    assert (gaps["outside_state_km2"] < 0.01 * gaps["state_km2"]).all()


@need_data
def test_odisha_regression_thirty_districts():
    import geopandas as gpd
    d = gpd.read_parquet(DISTRICTS)
    od = d[d["state_code"] == "OD"]
    assert len(od) == 30 and (od["lgd"] != "").all()
    assert abs(od["area_km2"].sum() - 155_518) / 155_518 < 0.01


@need_data
def test_india_outline_is_a_polygon():
    js = json.loads((ROOT / ic.INDIA_OUTLINE).read_text(encoding="utf-8"))
    g = shapely.geometry.shape(js["features"][0]["geometry"])
    assert g.geom_type in ("Polygon", "MultiPolygon") and g.is_valid
    assert 68 < g.bounds[0] < 69 and 37 < g.bounds[3] < 38   # west of Gujarat; north tip of the official depiction
