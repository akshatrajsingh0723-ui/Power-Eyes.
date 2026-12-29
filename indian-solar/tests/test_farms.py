"""Solar farm screening for India: pipeline units (always run, synthetic grids), the screening model, and the built files
(app/data/farm_patches.* and farm_meta.json; skipped until src/build_farm_data.py has run).

The synthetic grids below are test fixtures only: they check that the memory-lean India implementation of the patch table
gives exactly what the Odisha implementation (git edd05b6, src/process_farm_sites.py) gave on the same grid.
"""
import re
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import farms  # noqa: E402
import farm_common as fc  # noqa: E402
import farm_sources  # noqa: E402
import process_farm_sites as P  # noqa: E402
from india_common import STATE_CODES, STATE_NAME, state_aea  # noqa: E402

APP_DATA = ROOT / "app" / "data"
HAVE_DATA = farms.patches_path(APP_DATA).exists() and (APP_DATA / "farm_meta.json").exists()
needs_data = pytest.mark.skipif(not HAVE_DATA, reason="app/data/farm_patches not built yet (src/build_farm_data.py)")


# ================================================================ pipeline units (synthetic fixtures)
def _odisha_patch_table(basis, counts, slope, didx, T, ctx, dnames, districts_ll, crs):
    """The Odisha implementation (edd05b6 src/process_farm_sites.py patch_table), kept verbatim apart from the projection
    argument and one tie-break (cells at the same nearest-substation distance are ordered by substation row, where the
    Odisha code's unstable sort left the choice arbitrary), as the reference the India implementation must reproduce."""
    import geopandas as gpd
    from pyproj import Transformer
    CELL_M, TH = P.CELL_M, P.THRESHOLDS

    def band(i):
        return counts[..., i].astype(np.int32)
    valid = counts.sum(axis=2, dtype=np.int32)
    elig_px = band(0) + band(1) + band(3) + (band(2) if basis == "open+crop" else 0)
    excl = band(4)
    ok_slope = np.nan_to_num(slope, nan=np.inf) <= TH["cell_max_slope_pct"]
    mask = ((valid > 0) & (didx > 0) & (elig_px * 100 >= TH["open_min_share_pct"] * valid)
            & (excl * 100 < TH["excluded_max_share_pct"] * valid))
    mask &= ~ctx["water_mask"]
    mask &= ok_slope
    lab, _, _ = P.label_and_split(mask)
    cell = np.flatnonzero(mask)
    _, p = np.unique(lab.ravel()[cell], return_inverse=True)
    w = (elig_px.ravel()[cell] / valid.ravel()[cell]) * (CELL_M ** 2 / 1e4)
    area = np.bincount(p, weights=w)
    keep_patch = area >= TH["min_patch_ha"]
    sel = keep_patch[p]
    cell, p, w = cell[sel], p[sel], w[sel]
    _, p = np.unique(p, return_inverse=True)
    n_p = int(p.max()) + 1
    area = np.bincount(p, weights=w, minlength=n_p)
    n_cells = np.bincount(p, minlength=n_p)
    iy, ix = np.divmod(cell, mask.shape[1])
    x = T.c + (ix + 0.5) * CELL_M
    y = T.f - (iy + 0.5) * CELL_M
    cxy = np.c_[x, y]
    out = pd.DataFrame({"land_basis": basis, "area_ha": area, "footprint_ha": n_cells * CELL_M ** 2 / 1e4})
    vsum = np.bincount(p, weights=valid.ravel()[cell], minlength=n_p)
    for gi, name in [(0, "shrub"), (1, "grass"), (3, "bare"), (2, "crop"), (4, "excluded")]:
        out[f"share_{name}_pct"] = 100 * np.bincount(p, weights=counts[..., gi].ravel()[cell], minlength=n_p) / vsum
    s = slope.ravel()[cell]
    out["slope_mean_pct"] = np.bincount(p, weights=s, minlength=n_p) / n_cells
    order = np.lexsort((s, p))
    start = np.r_[0, np.cumsum(n_cells)[:-1]]
    out["slope_p90_pct"] = s[order][start + np.ceil(0.9 * n_cells).astype(np.int64) - 1]
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    cx = np.bincount(p, weights=w * x, minlength=n_p) / area
    cy = np.bincount(p, weights=w * y, minlength=n_p) / area
    out["lon"], out["lat"] = inv.transform(cx, cy)
    half = CELL_M / 2
    corners = [inv.transform(x + dx, y + dy) for dx in (-half, half) for dy in (-half, half)]
    lon_c = np.column_stack([cc[0] for cc in corners])
    lat_c = np.column_stack([cc[1] for cc in corners])
    g = pd.DataFrame({"p": p, "lo_min": lon_c.min(1), "lo_max": lon_c.max(1), "la_min": lat_c.min(1), "la_max": lat_c.max(1)})
    bb = g.groupby("p").agg(xmin=("lo_min", "min"), xmax=("lo_max", "max"), ymin=("la_min", "min"), ymax=("la_max", "max"))
    out = out.join(bb.reset_index(drop=True))
    d, j = ctx["sub_tree"].query(cxy)
    nd = pd.DataFrame({"p": p, "d": d, "j": j}).sort_values(["d", "j"]).drop_duplicates("p").set_index("p").sort_index()
    out["dist_substation_km"] = nd["d"].to_numpy() / 1000
    out["substation_kv"] = ctx["subs"].iloc[nd["j"].to_numpy()]["kv"].to_numpy()
    d, _ = ctx["line_tree"].query(cxy)
    out["dist_line_km"] = pd.Series(d).groupby(p).min().to_numpy() / 1000
    out["in_protected"] = np.bincount(p, weights=ctx["prot_mask"].ravel()[cell], minlength=n_p) > 0
    d, _ = ctx["plant_tree"].query(cxy)
    out["dist_solar_plant_km"] = pd.Series(d).groupby(p).min().to_numpy() / 1000
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(out["lon"], out["lat"]), crs=4326)
    hit = gpd.sjoin(pts, districts_ll[["district", "geometry"]], predicate="within", how="left")
    hit = hit[~hit.index.duplicated()]
    out["district"] = hit["district"].to_numpy()
    di = didx.ravel()[cell]
    maj = pd.DataFrame({"p": p, "d": di}).value_counts().reset_index().drop_duplicates("p").set_index("p")["d"].sort_index()
    fallback = out["district"].isna()
    out.loc[fallback, "district"] = [dnames[k - 1] for k in maj.to_numpy()[fallback.to_numpy()]]
    return out


@pytest.fixture(scope="module")
def synth():
    import geopandas as gpd
    from pyproj import Transformer
    from rasterio.features import rasterize
    from rasterio.transform import Affine
    from scipy import ndimage
    from scipy.spatial import cKDTree
    from shapely.geometry import box
    rng = np.random.default_rng(7)
    ny, nx = 90, 120
    crs = state_aea((84.0, 20.0, 85.0, 21.0))
    T = Affine(100.0, 0, -6000.0, 0, -100.0, 4500.0)
    # clustered land cover: smooth random fields decide which group dominates each cell
    fields = [ndimage.gaussian_filter(rng.random((ny, nx)), 3) for _ in range(6)]
    dom = np.argmax(np.stack(fields), axis=0)
    counts = np.zeros((ny, nx, 6), np.uint8)
    for gi in range(6):
        counts[..., gi] = rng.integers(0, 15, (ny, nx))
        counts[..., gi][dom == gi] += rng.integers(60, 100, (ny, nx)).astype(np.uint8)[dom == gi]
    counts[5:9, 5:9] = 0  # no data
    slope = np.clip((ndimage.gaussian_filter(rng.random((ny, nx)), 2) - 0.5) * 250 + 8, 0, None).astype(np.float32)
    slope[0, :] = np.nan
    x0, y1 = T.c, T.f
    left = box(x0 + 300, y1 - 8700, x0 + 6000, y1 - 300)
    right = box(x0 + 6000, y1 - 8700, x0 + 11700, y1 - 300)
    da = gpd.GeoDataFrame({"district": ["Alpha", "Beta"]}, geometry=[left, right], crs=crs)
    didx = rasterize([(g_, i + 1) for i, g_ in enumerate(da.geometry)], out_shape=(ny, nx), transform=T, fill=0,
                     dtype="uint8")
    water = np.zeros((ny, nx), bool)
    water[40:44, :60] = True
    prot = np.zeros((ny, nx), bool)
    prot[60:75, 80:100] = True
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    subs_xy = np.array([[x0 + 2000, y1 - 2000], [x0 + 9000, y1 - 7000], [x0 + 15000, y1 - 4000]])
    lon, lat = inv.transform(subs_xy[:, 0], subs_xy[:, 1])
    subs = pd.DataFrame({"lon": lon, "lat": lat, "kv": [33.0, np.nan, 132.0], "substation": ["", "traction", ""],
                         "osm_type": "node", "osm_id": [1, 2, 3]})
    used = subs[~subs["substation"].isin(P.THRESHOLDS["substation_types_excluded"])].reset_index(drop=True)
    fwd = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    ux, uy = fwd.transform(used["lon"].to_numpy(), used["lat"].to_numpy())
    line = np.c_[np.linspace(x0, x0 + 12000, 241), np.full(241, y1 - 6000.0)]
    plants = np.array([[x0 + 4000, y1 - 3000], [x0 + 20000, y1 - 1000]])
    ctx = {"water_mask": water, "prot_mask": prot, "subs": used, "sub_tree": cKDTree(np.c_[ux, uy]),
           "line_tree": cKDTree(line), "plant_tree": cKDTree(plants), "kd_workers": 1}
    g = {"code": "OD", "districts": da.to_crs(4326), "crs": crs, "T": T, "nx": nx, "ny": ny, "didx": didx,
         "bounds": tuple(da.to_crs(4326).total_bounds)}
    return {"g": g, "counts": counts, "slope": slope, "ctx": ctx}


@pytest.mark.parametrize("basis", ["open", "open+crop"])
def test_patch_table_reproduces_the_odisha_implementation(synth, basis, monkeypatch):
    s, g = synth, synth["g"]
    monkeypatch.setitem(P.THRESHOLDS, "split_component_ha", 300.0)  # force splitting of the larger components
    monkeypatch.setitem(P.THRESHOLDS, "split_block_km", 2.0)
    monkeypatch.setattr(P, "CHUNK_CELLS", 97)   # many chunks, patches across chunk boundaries
    monkeypatch.setattr(P, "ROW_BLOCK", 7)      # many row blocks for the eligibility mask
    mine, st, (cell, p) = P.patch_table(basis, s["counts"], s["slope"], g, s["ctx"])
    ref = _odisha_patch_table(basis, s["counts"], s["slope"], g["didx"], g["T"], s["ctx"], g["districts"]["district"].tolist(),
                              g["districts"], g["crs"])
    assert len(mine) == len(ref) > 5
    for c in ref.columns:
        if ref[c].dtype.kind in "fc":
            np.testing.assert_allclose(mine[c].to_numpy(float), ref[c].to_numpy(float), rtol=1e-12, atol=1e-9, err_msg=c)
        else:
            assert (mine[c].astype(str).to_numpy() == ref[c].astype(str).to_numpy()).all(), c
    assert st["patches"] == len(mine) and st["cells_eligible"] >= len(cell)
    assert (np.bincount(p) == mine["footprint_ha"].to_numpy()).all()  # saved cells = footprint of each patch
    assert not mine["district"].isna().any()


def test_patch_chunks_cover_every_patch_once():
    start = np.r_[0, np.cumsum([5, 1, 300, 2, 2, 2, 50])]
    for m in (1, 3, 10, 400):
        ch = list(P.patch_chunks(start, m))
        assert [lo for lo, _ in ch] == [0] + [hi for _, hi in ch[:-1]] and ch[-1][1] == len(start) - 1
        assert all(start[hi] - start[lo] <= m or hi - lo == 1 for lo, hi in ch)


def test_label_and_split_cuts_giant_components(monkeypatch):
    monkeypatch.setitem(P.THRESHOLDS, "split_component_ha", 100.0)
    monkeypatch.setitem(P.THRESHOLDS, "split_block_km", 1.0)
    mask = np.zeros((40, 40), bool)
    mask[2:30, 2:30] = True      # 784 cells: giant, cut into 10 x 10 blocks
    mask[35:38, 35:38] = True    # 9 cells: kept whole
    lab, n, n_giant = P.label_and_split(mask)
    assert n == 2 and n_giant == 1
    assert len(np.unique(lab[mask])) == 9 + 1
    assert (lab[~mask] == 0).all()


def test_assign_ids_are_state_ranges_and_stable():
    df = pd.DataFrame({"land_basis": ["open+crop", "open", "open", "open"], "district": ["B", "B", "A", "A"],
                       "area_ha": [5.0, 3.0, 2.0, 9.0], "lat": [1, 2, 3, 4], "lon": [1, 2, 3, 4]})
    out = P.assign_ids(df, "GA")
    base = (STATE_CODES.index("GA") + 1) * P.ID_BASE
    # open before open+crop, district A before B, largest first
    assert out["patch_id"].tolist() == [base + 4, base + 3, base + 2, base + 1]
    assert (out["state"] == STATE_NAME["GA"]).all()
    assert P.assign_ids(df.iloc[::-1].reset_index(drop=True), "GA").set_index("area_ha")["patch_id"].to_dict() == \
        out.set_index("area_ha")["patch_id"].to_dict()
    assert max(fc.state_no(c) for c in STATE_CODES) * P.ID_BASE + P.ID_BASE < 2 ** 31


def test_parse_kv_and_states():
    assert P.parse_kv("220000;132000;33000") == 220.0 and P.parse_kv("33 kV") == 33.0 and P.parse_kv("") is None
    assert P.parse_kv("0") is None and P.parse_kv("11000;433") == 11.0  # the OSM layer's rule (osm_extract.parse_kv)
    assert fc.parse_states(None) == STATE_CODES and fc.parse_states("od, ga,OD") == ["OD", "GA"]
    with pytest.raises(SystemExit):
        fc.parse_states("XX")


def test_load_substations_drops_the_ones_a_plant_cannot_feed(monkeypatch):
    """Traction and industrial substations, and zero-voltage ones (an HVDC earth electrode), are not used for distances;
    kv stays as tagged (missing where the tag gives no voltage above 0)."""
    df = pd.DataFrame({"osm_type": "way", "osm_id": [1, 2, 3, 4, 5], "lat": 20.0, "lon": [80.0, 80.1, 80.2, 80.3, 80.4],
                       "kv": [132.0, np.nan, 33.0, np.nan, 11.0], "voltage": ["132000", "0", "33000", "", "11000;433"],
                       "substation": ["", "", "traction", "", "industrial"], "name": ["", "Electrode site", "", "", ""],
                       "operator": ""})
    monkeypatch.setattr(P, "point_table", lambda name, columns: df.copy())
    s, used = P.load_substations()
    assert s["osm_id"].tolist() == [1, 2, 3, 4, 5] and used["osm_id"].tolist() == [1, 4]
    assert "substation_zero_voltage_excluded" in P.THRESHOLDS
    # the same point mapped twice counts once, as the feature with the highest tagged voltage (way 288035732
    # "110/33/11 kV Jath (Old)" and way 1370244829 "Jath", untagged, share a point), whatever the row order
    twice = pd.DataFrame({"osm_type": "way", "osm_id": [1370244829, 288035732, 7], "lat": [17.0555, 17.0555, 17.1],
                          "lon": [75.1976, 75.1976, 75.2], "kv": [np.nan, 110.0, np.nan],
                          "voltage": ["", "110000;33000;11000", ""], "substation": "transmission", "name": "", "operator": ""})
    for df_ in (twice, twice.iloc[::-1]):
        monkeypatch.setattr(P, "point_table", lambda name, columns, d=df_: d.copy())
        _, used = P.load_substations()
        assert sorted(used["osm_id"]) == [7, 288035732] and used.loc[used["osm_id"] == 288035732, "kv"].item() == 110.0


def test_tile_names_and_coverage():
    from shapely.geometry import box
    assert fc.wc_tile_name(18, 84) == "N18E084" and fc.dem_tile_id(20, 85) == "Copernicus_DSM_COG_30_N20_00_E085_00_DEM"
    assert fc.wc_tiles_for(box(83.9, 19.5, 84.2, 21.1)) == ["N18E081", "N18E084", "N21E081", "N21E084"]
    assert fc.wc_tiles_for(box(84.1, 19.5, 84.2, 20.9)) == ["N18E084"]
    assert len(fc.dem_tiles_for(box(84.5, 20.5, 85.5, 21.5))) == 4
    assert fc.tile_box("ESA_WorldCover_10m_2021_v200_N18E084_Map.tif").bounds == (84, 18, 87, 21)
    assert fc.tile_box("Copernicus_DSM_COG_30_N20_00_E085_00_DEM.tif").bounds == (85, 20, 86, 21)


def test_land_cover_lut_matches_the_worldcover_classes():
    assert [P.LUT[c] for c in (20, 30, 40, 60)] == [0, 1, 2, 3]
    assert all(P.LUT[c] == 4 for c in (10, 50, 80, 90, 95)) and P.LUT[70] == P.LUT[100] == 5
    assert P.LUT[0] == 255  # no data is ignored


def test_read_osm_layer_filters_on_bbox_columns(tmp_path, monkeypatch):
    import geopandas as gpd
    from shapely.geometry import box
    g = gpd.GeoDataFrame({"osm_type": "way", "osm_id": [1, 2, 3], "natural": ["water", "water", "wood"]},
                         geometry=[box(80, 20, 80.1, 20.1), box(85, 25, 85.1, 25.1), box(80.05, 20.05, 80.2, 20.2)], crs=4326)
    b = g.geometry.bounds
    g["minx"], g["miny"], g["maxx"], g["maxy"] = b["minx"], b["miny"], b["maxx"], b["maxy"]
    g.to_parquet(tmp_path / "water.parquet")
    g.drop(columns=["minx", "miny", "maxx", "maxy"]).to_parquet(tmp_path / "lines.parquet")
    monkeypatch.setattr(fc, "OSM", tmp_path)
    got = fc.read_osm_layer("water", bounds=(79.9, 19.9, 80.15, 20.15), columns=["natural"])
    assert sorted(got["natural"]) == ["water", "wood"] and got.crs.to_epsg() == 4326
    got = fc.read_osm_layer("lines", bounds=(84.9, 24.9, 86, 26))  # no bbox columns: filtered on the geometries
    assert len(got) == 1
    flt, rule = P._tag_filter(fc.read_osm_layer("water", columns=["natural"]), {"natural": {"water"}, "landuse": {"reservoir"}})
    assert len(flt) == 2 and "natural" in rule


def test_cache_roundtrip_keeps_in_state_cells(tmp_path):
    rng = np.random.default_rng(1)
    counts = rng.integers(0, 50, (6, 7, 6)).astype(np.uint8)
    slope = rng.random((6, 7)).astype(np.float32)
    inside = rng.random(42) > 0.4
    P._save_cache(tmp_path, inside, counts, slope)
    c2, s2 = P._load_cache(tmp_path, inside, 6, 7)
    assert (c2.reshape(-1, 6)[inside] == counts.reshape(-1, 6)[inside]).all() and (c2.reshape(-1, 6)[~inside] == 0).all()
    assert np.array_equal(s2.ravel()[inside], slope.ravel()[inside]) and np.isnan(s2.ravel()[~inside]).all()


def test_sources_evidence_and_nise_table():
    hexd = re.compile(r"^[0-9a-f]{64}$")
    for e in farm_sources.EVIDENCE:
        assert e["url"].startswith("http") and hexd.match(e["sha256"]) and e["quotes"]
        if "odisha" in e["key"]:
            assert "Odisha only" in e.get("scope", "")  # a state policy is an example, never an India rule
    assert set(farm_sources.NISE_TABLE5) == set(STATE_CODES) - {"LD"}
    b = farm_sources.nise_benchmark("RJ")
    assert b["total_wasteland_km2"] == 77207.01 and b["feasible_wasteland_km2"] == 7692.79
    assert farm_sources.nise_benchmark("LD") is None
    tot = sum(farm_sources.nise_benchmark(c)["feasible_wasteland_km2"] for c in farm_sources.NISE_TABLE5)
    assert tot == pytest.approx(27571.39, abs=0.05)  # the table's own total row
    assert "Overpass" not in farm_sources.SOURCES["osm"]["extract"]


def test_no_odisha_leftovers_in_pipeline_code():
    for f in ["src/farm_common.py", "src/fetch_worldcover.py", "src/fetch_dem.py", "src/process_farm_sites.py",
              "src/build_farm_data.py", "src/farm_outlines.py", "src/farm_ownership.py", "app/farms.py"]:
        text = (ROOT / f).read_text(encoding="utf-8")
        assert "IN-OD" not in text and "30 districts" not in text, f
        assert "odisha" not in text.lower() or f in ("app/farms.py", "src/build_farm_data.py"), f


# ================================================================ the screening model (synthetic patches)
@pytest.fixture(scope="module")
def toy():
    rng = np.random.default_rng(3)
    n = 400
    p = pd.DataFrame({
        "patch_id": np.arange(1, n + 1) + 26 * P.ID_BASE, "district": rng.choice(["A", "B", "C"], n),
        "land_basis": rng.choice(["open", "open+crop"], n), "area_ha": rng.uniform(20, 400, n),
        "slope_p90_pct": rng.uniform(0, 20, n), "dist_substation_km": rng.uniform(0, 30, n),
        "dist_solar_plant_km": rng.uniform(0, 10, n), "share_crop_pct": rng.uniform(0, 60, n),
        "in_protected": rng.random(n) < 0.1, "state": "Odisha"})
    solar = pd.DataFrame({"district": ["A", "B", "C"], "ghi_kwh_m2_day": [4.8, 5.1, 5.4]})
    return p, solar


@pytest.mark.parametrize("field,loose,tight", [
    ("min_area_ha", 20.0, 100.0), ("max_slope_pct", 20.0, 3.0), ("max_substation_km", 50.0, 2.0),
    ("exclude_protected", False, True), ("min_dist_solar_plant_km", 0.0, 5.0), ("max_crop_share_pct", 60.0, 5.0)])
def test_every_filter_is_monotonic(toy, field, loose, tight):
    p, _ = toy
    base = farms.FarmParams(min_area_ha=20.0, max_slope_pct=20.0, max_substation_km=50.0, exclude_protected=False,
                            min_dist_solar_plant_km=0.0, max_crop_share_pct=60.0)
    a = set(p.loc[farms.passes(p, replace(base, **{field: loose})), "patch_id"])
    b = set(p.loc[farms.passes(p, replace(base, **{field: tight})), "patch_id"])
    assert b <= a and len(b) < len(a)


def test_screen_formula_and_rules(toy):
    p, solar = toy
    fp = farms.FarmParams()
    s = farms.screen(p, fp, solar, 0.8)
    assert len(s) > 0 and (s["land_basis"] == "open").all() and (s["share_crop_pct"] <= fp.max_crop_share_pct).all()
    assert (s["area_ha"] >= fp.min_area_ha).all() and (~s["in_protected"]).all()
    assert (s["capacity_mw"] - s["area_ha"] / fp.ha_per_mw).abs().max() < 1e-9
    ghi = s["district"].map(solar.set_index("district")["ghi_kwh_m2_day"])
    assert (s["generation_gwh"] - s["capacity_mw"] * ghi * 365 * 0.8 / 1000).abs().max() < 1e-9
    crop = farms.screen(p, replace(fp, land_basis="open+crop", max_crop_share_pct=0.0), solar, 0.8)
    assert len(crop) == len(farms.screen(p, replace(fp, land_basis="open+crop"), solar, 0.8))  # cap ignored
    with pytest.raises(ValueError):
        farms.passes(p, replace(fp, land_basis="forest"))
    empty = farms.screen(p, replace(fp, min_area_ha=1e9), solar, 0.8)
    assert len(empty) == 0 and empty["generation_gwh"].dtype == float
    t = farms.state_totals(s, ["Odisha", "Goa"])
    assert t["patches"].tolist() == [len(s), 0]
    assert farms.district_totals(s, ["A", "B", "C"])["capacity_mw"].sum() == pytest.approx(s["capacity_mw"].sum())


def test_farm_params_fields():
    assert set(farms.FarmParams().as_dict()) == {"min_area_ha", "max_slope_pct", "max_substation_km", "land_basis",
                                                 "max_crop_share_pct", "exclude_protected", "min_dist_solar_plant_km",
                                                 "ha_per_mw"}


def test_load_rejects_bad_in_protected(tmp_path, toy):
    p, _ = toy
    bad = p.head(5).astype({"in_protected": object}).assign(share_crop_pct=1.0)
    bad.loc[0, "in_protected"] = "yes"
    bad.to_csv(tmp_path / "farm_patches.csv", index=False)
    (tmp_path / "farm_meta.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        farms.load_farm_data(tmp_path)
    ok = p.head(5).assign(share_crop_pct=1.0)
    ok.to_parquet(tmp_path / "farm_patches.parquet")  # Parquet wins when both exist
    assert farms.patches_path(tmp_path).suffix == ".parquet" and len(farms.load_farm_data(tmp_path)["patches"]) == 5


# ================================================================ the built files (after src/build_farm_data.py)
@pytest.fixture(scope="module")
def fd():
    return farms.load_farm_data()


@needs_data
def test_required_columns_in_order(fd):
    cols = list(fd["patches"].columns)
    assert cols[:len(farms.REQUIRED_COLUMNS)] == farms.REQUIRED_COLUMNS
    assert cols[len(farms.REQUIRED_COLUMNS):] == farms.EXTRA_COLUMNS


@needs_data
def test_ids_states_and_districts(fd):
    p = fd["patches"]
    assert len(p) > 0 and p["patch_id"].is_unique
    assert set(p["land_basis"]) <= {"open", "open+crop"}
    code = (p["patch_id"] // P.ID_BASE - 1).map(lambda i: STATE_CODES[i])
    assert (code.map(STATE_NAME) == p["state"]).all()  # the id range names the state
    d = pd.read_parquet(ROOT / "data" / "processed" / "districts.parquet", columns=["district", "state"])
    assert set(p["district"]) <= set(d["district"])
    pair = set(zip(d["district"], d["state"]))
    assert all((a, b) in pair for a, b in set(zip(p["district"], p["state"])))  # each patch's district lies in its state
    assert set(fd["meta"]["states"]) == set(code)


@needs_data
def test_values_in_range(fd):
    p, meta = fd["patches"], fd["meta"]
    assert p["lat"].between(6, 38).all() and p["lon"].between(68, 98).all()
    assert ((p["xmin"] <= p["lon"]) & (p["lon"] <= p["xmax"]) & (p["ymin"] <= p["lat"]) & (p["lat"] <= p["ymax"])).all()
    assert (p["area_ha"] >= meta["floor"]["min_patch_ha"]).all()
    assert meta["pipeline_thresholds"]["min_patch_ha"] == meta["floor"]["min_patch_ha"]
    assert (p["area_ha"] <= p["footprint_ha"] + 0.01).all()
    shares = p[["share_shrub_pct", "share_grass_pct", "share_bare_pct", "share_crop_pct", "share_excluded_pct"]]
    assert shares.ge(0).all().all() and shares.le(100).all().all() and (shares.sum(axis=1) <= 100.5).all()
    assert (p["share_excluded_pct"] < meta["pipeline_thresholds"]["excluded_max_share_pct"]).all()
    cap = meta["pipeline_thresholds"]["cell_max_slope_pct"]
    assert p["slope_mean_pct"].between(0, cap).all() and p["slope_p90_pct"].between(0, cap).all()
    for c in ["dist_substation_km", "dist_line_km", "dist_solar_plant_km"]:
        assert (p[c] >= 0).all() and np.isfinite(p[c]).all()
    assert p["substation_kv"].dropna().between(0.1, 1200).all()
    assert p["in_protected"].dtype == bool


@needs_data
def test_meta_records_floor_sources_and_hashes(fd):
    meta = fd["meta"]
    p = fd["patches"]
    for key in ["built", "states", "cell_m", "pipeline_thresholds", "floor", "n_patches", "sources", "states_stats",
                "evidence", "substations", "default_screening"]:
        assert key in meta
    assert meta["n_patches"] == {b: int((p["land_basis"] == b).sum()) for b in ["open", "open+crop"]}
    assert meta["floor"]["file"] == farms.patches_path().name
    sizes = pd.DataFrame(meta["floor"]["sizes"])
    assert (sizes["patches"].diff().dropna() <= 0).all()  # a higher floor never lists more patches
    at = sizes[sizes["min_patch_ha"] == meta["floor"]["min_patch_ha"]]
    if len(at):  # the row of the chosen floor counts exactly the patches written
        assert at["patches"].item() == len(p) and at["open"].item() == meta["n_patches"]["open"]
    hexd = re.compile(r"^[0-9a-f]{64}$")
    src = meta["sources"]
    assert src["worldcover"]["tiles"] and all(hexd.match(h) for h in src["worldcover"]["tiles"].values())
    assert src["dem"]["tiles"] and all(hexd.match(h) for h in src["dem"]["tiles"].values())
    for k, v in src["osm"]["layers"].items():
        assert hexd.match(v["sha256"]) and v["bytes"] > 0, k
    assert "ODbL" in src["osm"]["licence"] and hexd.match(src["boundaries"]["file"]["sha256"])
    assert hexd.match(src["osm_solar_plants"]["sha256"])
    assert "CC BY 4.0" in src["worldcover"]["licence"] and src["dem"]["notice"] and src["dem"]["disclaimer"]
    d = meta["dropped_by_floor"]["open"]
    assert d["all_patches"] == d["patches"] + meta["n_patches"]["open"]
    fp = farms.FarmParams()
    s = p[farms.passes(p, fp)]
    assert meta["default_screening"]["patches"] == len(s)
    assert meta["default_screening"]["capacity_mw"] == pytest.approx(s["area_ha"].sum() / fp.ha_per_mw, abs=0.2)
    for c, st in meta["states_stats"].items():
        assert st["name"] == STATE_NAME[c] and "+proj=aea" in st["projection_proj4"]
        assert st["default_screening"]["patches"] == int((s["state"] == STATE_NAME[c]).sum())


@needs_data
def test_substations_for_the_map(fd):
    subs, meta = fd["substations"], fd["meta"]["substations"]
    assert len(subs) == meta["n_used"] > 0 and not subs["substation"].isin(meta["excluded_types"]).any()
    assert meta["n_used"] <= meta["n_osm"] - meta["excluded_zero_voltage"] and subs["kv"].dropna().gt(0).all()
    assert subs["lat"].between(6, 38).all() and subs["lon"].between(68, 98).all()


@needs_data
def test_real_filters_are_monotonic(fd):
    p = fd["patches"]
    prev = None
    for m in [20, 30, 50, 100, 200]:
        cur = set(p.loc[farms.passes(p, farms.FarmParams(min_area_ha=m, max_substation_km=50)), "patch_id"])
        assert prev is None or cur <= prev
        prev = cur
    assert len(prev) < len(set(p.loc[farms.passes(p, farms.FarmParams(max_substation_km=50)), "patch_id"]))
