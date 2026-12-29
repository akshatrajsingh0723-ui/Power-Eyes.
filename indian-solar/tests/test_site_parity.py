"""The map website (site/) against the project's tested Python.

1. site/data/ is up to date and deterministic: rebuilding it with src/build_site.py gives byte-identical files, twice.
2. The tiles are complete and consistent: every feature is in the tile of its own point, nothing is lost or doubled, every
   district's tile list holds all its features, tiles/index.json matches the files, mapped solar is only in the tiles'
   solar files (tiles/solar/), no file is too large, and what the page loads before its first paint stays in budget.
3. The browser analysis (site/js/analysis.js, run in Node) gives the same numbers as app/site_analysis.analyse_area for a
   random point in every district (random radius), 25 km circles (also timed) and points outside every district.
4. The browser's whole-district view (analyseDistrictNamed) gives the totals of districts.json for every district.
5. Farm outlines in the tiles are exactly app/data/farm_outlines.json for the patches that pass.
6. Place search: Python (src/build_places.py) and JavaScript normalise and shard names identically, and every place is
   found by its own name.
7. The extra aggregates written only for the website (home-size roof area per cell, solar near cities) are consistent.
Set SITE_PARITY_PER_DISTRICT (default 1) to test more random points per district.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import build_places as bp  # noqa: E402
import build_site  # noqa: E402
import farms  # noqa: E402
import india_common as ic  # noqa: E402
import model  # noqa: E402
import site_analysis as sa  # noqa: E402

SITE_DATA = ROOT / "site" / "data"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
MAX_FILE_BYTES = 20_000_000
MAX_INITIAL_BYTES = 3_000_000


def _tree(folder: Path) -> dict[str, bytes]:
    return {str(f.relative_to(folder)): f.read_bytes() for f in sorted(folder.rglob("*")) if f.is_file()}


def _table(t: dict) -> list[dict]:
    return [dict(zip(t["cols"], r)) for r in t["rows"]]


@pytest.fixture(scope="module")
def data():
    return model.load_data()


@pytest.fixture(scope="module")
def site():
    """The published files, read once."""
    meta = json.loads((SITE_DATA / "meta.json").read_text(encoding="utf-8"))
    dj = json.loads((SITE_DATA / "districts.json").read_text(encoding="utf-8"))
    index = json.loads((SITE_DATA / "tiles" / "index.json").read_text(encoding="utf-8"))
    return {"meta": meta, "districts": {r[0]: dict(zip(dj["cols"], r)) for r in dj["rows"]}, "dcols": dj["cols"],
            "index": index}


HEAVY_KEYS = {"tile", "bounds", "cells", "roofs", "farms"}       # tiles/<key>.json
SOLAR_KEYS = {"tile", "bounds", "solar", "solar_geom"}            # tiles/solar/<key>.json


def _tile_files(index: dict, k: str) -> tuple[dict | None, dict | None]:
    """The two files of one tile as written (None where tiles/index.json lists no file: 0 bytes)."""
    c = {name: i for i, name in enumerate(index["cols"])}
    row = index["tiles"][k]
    read = lambda path: json.loads(path.read_text(encoding="utf-8"))  # noqa: E731
    heavy = read(SITE_DATA / "tiles" / f"{k}.json") if row[c["bytes"]] else None
    solar = read(SITE_DATA / "tiles" / build_site.SOLAR_DIR / f"{k}.json") if row[c["solar_bytes"]] else None
    return heavy, solar


def _tiles(index: dict):
    """(key, tile) for every tile, its two files read together (missing sections empty), one tile at a time (all of
    India holds hundreds of tiles)."""
    for k in index["tiles"]:
        heavy, solar = _tile_files(index, k)
        t = {"cells": {"id": [], "d": [], "n": [], "h": [], "a": [], "ha": []}, "roofs": {"rows": []}, "farms": {"rows": []},
             "solar": {"rows": []}, "solar_geom": {"features": []}}
        t.update(heavy or {})
        t.update({sec: solar[sec] for sec in ("solar", "solar_geom")} if solar else {})
        for sec, cols in (("roofs", build_site.ROOF_COLS), ("farms", build_site.FARM_COLS), ("solar", build_site.SOLAR_COLS)):
            t[sec].setdefault("cols", cols)
        yield k, t


@pytest.fixture(scope="module")
def farm():
    p, fp = model.Params(), farms.FarmParams()
    fd = farms.load_farm_data()
    fa = fd["patches"][fd["patches"]["land_basis"] == fp.land_basis]
    return {"fd": fd, "fa": fa, "fs": farms.screen(fd["patches"], fp, model.load_data()["solar"], p.performance_ratio)}


@pytest.fixture(scope="module")
def rebuilt(tmp_path_factory):
    out = tmp_path_factory.mktemp("site_data")
    build_site.build(out)
    return out


def test_site_data_is_fresh(rebuilt):
    built, published = _tree(rebuilt), _tree(SITE_DATA)
    assert sorted(built) == sorted(published), (
        f"site/data has extra {sorted(set(published) - set(built))[:5]} or missing {sorted(set(built) - set(published))[:5]} files")
    stale = [n for n in built if built[n] != published[n]]
    assert not stale, f"site/data is stale, run python src/build_site.py: {stale[:10]}"


def test_rebuild_is_deterministic(rebuilt, tmp_path):
    build_site.build(tmp_path)
    a, b = _tree(rebuilt), _tree(tmp_path)
    assert sorted(a) == sorted(b) and all(a[k] == b[k] for k in a), "two builds of site/data differ"


def test_no_single_state_leftovers():
    for name in build_site.LEGACY:
        assert not (SITE_DATA / name).exists(), f"site/data/{name} belongs to the single-state site"


def test_sizes():
    """What the page loads before its first paint (build_site.START_FILES: meta.json, districts.json, districts.geojson,
    tiles/index.json, states.json, india.geojson; tools/check_site.py checks in a browser that it is exactly these) stays
    under MAX_INITIAL_BYTES of JSON, what the browser has to parse; the gzip size (about what a static host sends) is
    reported with it. Files loaded after the first paint (states.geojson, cities.json) do not count. No file is too large."""
    s = build_site.sizes(SITE_DATA)
    assert list(s["first"]) == list(build_site.START_FILES)
    assert not set(build_site.AFTER_FIRST_PAINT) & set(build_site.START_FILES)
    assert 0 < s["initial_gzip_bytes"] < s["initial_bytes"]
    assert s["initial_bytes"] < MAX_INITIAL_BYTES, (f"{s['initial_bytes'] / 1e6:.2f} MB before the first paint "
                                                    f"({s['initial_gzip_bytes'] / 1e6:.2f} MB gzip)", s["first"])
    big = [(f, n) for f, n in s["largest"] if n > MAX_FILE_BYTES]
    assert not big, f"files over {MAX_FILE_BYTES / 1e6:.0f} MB: {big}"


# ---------------------------------------------------------------- tiles
def test_tile_files_split_heavy_and_solar(site):
    """Each tile is two files: tiles/<key>.json (cells, roofs, farms: what the analyses add up) and tiles/solar/<key>.json
    (mapped solar and its outlines: all the map loads to draw mapped solar in view). Nothing is in both; a file exists
    exactly when it holds a row, and tiles/index.json gives each file's size (0 = no file)."""
    meta, index = site["meta"], site["index"]
    assert index["cols"] == ["cells", "roofs", "farms", "solar", "outlines", "bytes", "solar_bytes"]
    assert meta["tiles"]["dir"] == "tiles/" and meta["tiles"]["solar_dir"] == f"tiles/{build_site.SOLAR_DIR}/"
    c = {name: i for i, name in enumerate(index["cols"])}
    heavy_files = sorted(p.stem for p in (SITE_DATA / "tiles").glob("*_*.json"))
    solar_files = sorted(p.stem for p in (SITE_DATA / "tiles" / build_site.SOLAR_DIR).glob("*_*.json"))
    assert heavy_files == sorted(k for k, r in index["tiles"].items() if r[c["bytes"]])
    assert solar_files == sorted(k for k, r in index["tiles"].items() if r[c["solar_bytes"]])
    for k, r in index["tiles"].items():
        assert bool(r[c["bytes"]]) == bool(r[c["cells"]] or r[c["roofs"]] or r[c["farms"]]), k
        assert bool(r[c["solar_bytes"]]) == bool(r[c["solar"]]) and r[c["outlines"]] <= r[c["solar"]], k
        heavy, solar = _tile_files(index, k)
        assert heavy is None or (set(heavy) == HEAVY_KEYS and heavy["tile"] == k), k
        assert solar is None or (set(solar) == SOLAR_KEYS and solar["tile"] == k), k
        if heavy is not None:
            assert r[c["bytes"]] == (SITE_DATA / "tiles" / f"{k}.json").stat().st_size, k
        if solar is not None:
            assert r[c["solar_bytes"]] == (SITE_DATA / "tiles" / build_site.SOLAR_DIR / f"{k}.json").stat().st_size, k


def test_tiles_hold_every_feature_once_in_its_own_tile(data, site, farm):
    meta, index = site["meta"], site["index"]
    gm, names = meta["grid"], meta["districts"]
    assert (gm["id_stride"], gm["tile_deg"]) == (ic.ID_STRIDE, ic.TILE_DEG)
    p = model.Params()
    cells = model.rooftop_cells(data, p)
    seen_id, seen_d, n_roofs, n_farms, n_solar, n_geom = [], [], 0, 0, 0, 0
    for k, t in _tiles(site["index"]):
        c = t["cells"]
        assert len(c["id"]) == len(c["d"]) == len(c["n"]) == len(c["a"]) == len(c["ha"])
        ids = np.asarray(c["id"], dtype=np.int64)
        lon = gm["lon0"] + (ids % gm["id_stride"] + 0.5) * gm["grid_deg"]
        lat = gm["lat0"] + (ids // gm["id_stride"] + 0.5) * gm["grid_deg"]
        assert (ic.tile_key(lon, lat) == k).all(), k
        seen_id.append(ids)
        seen_d.append(np.asarray(c["d"], dtype=np.int64))
        for sec in ("roofs", "farms", "solar"):
            rows = _table(t[sec])
            if rows:
                assert set(ic.tile_key([r["lon"] for r in rows], [r["lat"] for r in rows])) == {k}, (k, sec)
        n_roofs, n_farms, n_solar = n_roofs + len(t["roofs"]["rows"]), n_farms + len(t["farms"]["rows"]), n_solar + len(t["solar"]["rows"])
        keys = {(r["type"], r["id"]) for r in _table(t["solar"])}
        assert all((f["properties"]["type"], f["properties"]["id"]) in keys for f in t["solar_geom"]["features"]), k
        n_geom += len(t["solar_geom"]["features"])
        assert index["tiles"][k][:5] == [len(c["id"]), len(t["roofs"]["rows"]), len(t["farms"]["rows"]),
                                         len(t["solar"]["rows"]), len(t["solar_geom"]["features"])]
    didx = {d: i for i, d in enumerate(names)}
    key = lambda i, d: np.sort(np.asarray(i, np.int64) * 4096 + np.asarray(d, np.int64))  # noqa: E731  (d < 4096)
    got = key(np.concatenate(seen_id), np.concatenate(seen_d))
    assert np.array_equal(got, key(cells["cell_id"], cells["district"].map(didx))), "rooftop grid rows lost or doubled in the tiles"
    assert n_roofs == len(model.big_roofs(data, p))
    assert n_farms == len(farm["fa"])
    assert n_solar == len(data["osm_solar"])
    geom = json.loads((ROOT / "app" / "data" / "osm_solar_geom.geojson").read_text(encoding="utf-8"))
    rows = set(zip(data["osm_solar"]["osm_type"], data["osm_solar"]["osm_id"]))
    assert n_geom == sum((f["properties"]["osm_type"], f["properties"]["osm_id"]) in rows for f in geom["features"])


def test_solar_overview_points_are_the_tile_rows(site):
    pts = json.loads((SITE_DATA / "solar_points.json").read_text(encoding="utf-8"))
    rows = [(round(r["lat"], 5), round(r["lon"], 5), int(r["kind"] == "plant")) for _, t in _tiles(site["index"])
            for r in _table(t["solar"])]
    assert [tuple(r) for r in pts["rows"]] == rows


def test_district_tile_lists_cover_their_features(site):
    names = site["meta"]["districts"]
    need = {i: set() for i in range(len(names))}
    for k, t in _tiles(site["index"]):
        for d in set(t["cells"]["d"]):
            need[d].add(k)
        for sec, col in (("roofs", "d"), ("farms", "d"), ("solar", "d")):
            for r in _table(t[sec]):
                need[r[col]].add(k)
    for i, name in enumerate(names):
        assert set(site["districts"][name]["tiles"]) == need[i], name


def test_farm_outlines_are_the_built_outlines(site, farm):
    """Passing patches carry exactly their outline from app/data/farm_outlines.json (None when it could not be built);
    other patches never carry one (the map draws a marker, never a box)."""
    outl = json.loads((ROOT / "app" / "data" / "farm_outlines.json").read_text(encoding="utf-8"))["outlines"]
    passed = set(farm["fs"]["patch_id"].astype(int))
    seen = 0
    for _, t in _tiles(site["index"]):
        for r in _table(t["farms"]):
            if r["ok"]:
                assert r["id"] in passed and r["shape"] == outl.get(str(r["id"])), r["id"]
                seen += 1
            else:
                assert r["id"] not in passed and r["shape"] is None and r["why"], r["id"]
    assert seen == len(passed)


# ---------------------------------------------------------------- browser vs Python
def _random_points(data, per_district: int, seed: int = 7) -> list[tuple[float, float, float]]:
    """per_district random points inside each district (random radius 0.5-25 km), a 25 km circle at one point of every
    tenth district, and points in no district of the data."""
    rng = np.random.default_rng(seed)
    pts = []
    names = bp.district_order(data["areas"])
    feats = {f["properties"]["district"]: f["geometry"] for f in data["geojson"]["features"]}
    for i, name in enumerate(names):
        x0, y0, x1, y1 = build_site._bbox(feats[name])
        got = 0
        for _ in range(400):
            lat, lon = round(float(rng.uniform(y0, y1)), 5), round(float(rng.uniform(x0, x1)), 5)
            if sa.locate_district(data["geojson"], lat, lon) == name:
                r = 25.0 if (i % 10 == 0 and got == 0) else round(float(rng.uniform(0.5, 25)), 1)
                pts.append((lat, lon, r))
                got += 1
                if got >= per_district:
                    break
    # in no district: the sea off Chennai, the Arabian Sea, Kathmandu, Lahore, the far south of the grid
    pts += [(13.0, 81.5, 5.0), (15.0, 70.0, 10.0), (27.7, 85.3, 5.0), (31.55, 74.35, 2.0), (6.5, 70.0, 1.0)]
    return list({p[:2]: p for p in reversed(pts)}.values())[::-1]       # one circle per centre


def _bound(n_cells: int, p: model.Params, ghi_max: float) -> dict:
    """Largest difference the whole-m2 rounding of the website's cell areas can make (0.5 m2 per cell), plus float noise."""
    area = 0.5 * n_cells + 1e-6
    mw = area * p.usable_fraction / p.m2_per_kwp / 1000
    return {"area": area, "mw": mw + 1e-9, "gwh": mw * ghi_max * 365 * p.performance_ratio / 1000 + 1e-9}


@needs_node
def test_browser_analysis_matches_python(data, farm, tmp_path):
    p = model.Params()
    per = int(os.environ.get("SITE_PARITY_PER_DISTRICT", "1"))
    pts = _random_points(data, per)
    f = tmp_path / "job.json"
    f.write_text(json.dumps({"points": pts}))
    js = json.loads(subprocess.run([NODE, str(ROOT / "tests" / "site_parity.mjs"), str(f)], check=True,
                                   capture_output=True, text=True, timeout=1800).stdout)
    assert len(js["points"]) == len(pts)
    close = lambda a, b: abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))  # noqa: E731
    ghi_max = float(data["solar"]["ghi_kwh_m2_day"].max())
    cells_home = build_site.home_area_per_cell(data, p)
    inside = 0
    for (lat, lon, r), j in zip(pts, js["points"]):
        py = sa.analyse_area(data, p, lat, lon, r, farm["fa"], farm["fs"], farm["fd"]["substations"])
        where = f"({lat}, {lon}, r={r})"
        assert j["ok"] == py["ok"], (where, j, py.get("reason"))
        if not py["ok"]:
            assert j["reason"] == py["reason"], where
            continue
        inside += 1
        assert (j["district"], j["state"]) == (py["district"], py["state"]), where
        assert j["districts_in_circle"] == py["districts_in_circle"], where
        assert j["n_cells"] == len(py["cells"]), where
        for k in ("candidates", "home", "larger"):
            assert j["roofs"][k] == py["roofs"][k], (where, k)
        b = _bound(len(py["cells"]), p, ghi_max)
        assert abs(j["roofs"]["roof_area_m2"] - py["roofs"]["roof_area_m2"]) <= b["area"], where
        assert abs(j["roofs"]["potential_mw"] - py["roofs"]["potential_mw"]) <= b["mw"], where
        assert abs(j["roofs"]["potential_gwh"] - py["roofs"]["potential_gwh"]) <= b["gwh"], where
        assert close(j["yield"], py["yield_kwh_per_kwp"]) and close(j["ghi"], py["ghi"]), where
        assert j["big"] == len(py["big"]) and j["big_free"] == int((~py["big"]["known_solar_osm"]).sum()), where
        assert abs(j["big_kwp"] - float(py["big"]["system_kwp"].sum())) <= 1e-6 * max(1.0, j["big_kwp"]), where
        assert j["osm"] == len(py["osm"]), where
        for k in ("patches_any", "patches"):
            assert j["farm"][k] == py["farm"][k], (where, k)
        for k in ("area_any_ha", "area_ha", "mw", "gwh"):
            assert abs(j["farm"][k] - py["farm"][k]) <= 1e-6 * max(1.0, py["farm"][k]), (where, k, j["farm"][k], py["farm"][k])
        assert abs(j["substation_km"] - py["substation"]["dist_km"]) < 1e-3, where
        # the typical home system shown on the website, from the same cells
        c = py["cells"].merge(cells_home, on=["cell_id", "district"], how="left")
        home_m2, home_n = float(c["home_area_m2"].fillna(0).sum()), int(c["home_roofs"].sum())
        if home_n:
            kw = home_m2 / home_n * p.usable_fraction / p.m2_per_kwp
            assert abs(j["home"]["system_kw"] - kw) <= (0.5 * len(c) + 1e-6) / home_n * p.usable_fraction / p.m2_per_kwp, where
        else:
            assert j["home"]["system_kw"] is None, where
    assert inside >= len(data["areas"]) * per * 0.9, "too few random points landed inside districts"
    assert 0 < js["max_ms_25km"] < 100, f"a 25 km circle took {js['max_ms_25km']:.1f} ms after its tiles loaded"
    ref = js["refused_without_tiles"]
    assert ref["ok"] is False and ref["need"]["tiles"], "an analysis without its tiles must refuse, not give a partial sum"
    # the solar files the map draws from are not enough for an analysis: it needs the heavy files too
    sol = js["refused_with_solar_only"]
    assert sol["ok"] is False and sol["need"]["tiles"] and sol["solar_loaded"], "an analysis with only the solar files must refuse"


@needs_node
def test_browser_district_view_matches_districts_json(data, site):
    """Double-clicking a district shows all its rooftop and farm potential (analyseDistrictNamed). Its totals must equal
    the district's row in districts.json, which Python wrote (counts exactly; MW, GWh and ha up to the rounding of
    districts.json; roof area up to the whole-m2 rounding of the tiles)."""
    js = json.loads(subprocess.run([NODE, str(ROOT / "tests" / "site_district.mjs")], check=True,
                                   capture_output=True, text=True, timeout=1800).stdout)
    assert js.pop("__bad")["ok"] is False
    refused = js.pop("__refused")
    assert refused["ok"] is False and refused["need"]["tiles"]
    dd = site["districts"]
    assert set(js) == set(dd) == set(data["areas"]["district"])
    p = model.Params()
    listed = model.big_roofs(data, p)
    for name, d in dd.items():
        j = js[name]
        assert j["ok"], (name, j["reason"])
        for k in ("candidates", "farm_patches", "farm_patches_all", "osm_panels", "osm_plants"):
            assert j[k] == d[k], (name, k, j[k], d[k])
        rnd = 0.5 * j["n_cells"] * p.usable_fraction / p.m2_per_kwp / 1000
        assert abs(j["potential_mw"] - d["potential_mw"]) <= 0.05 + rnd + 1e-9, (name, j["potential_mw"], d["potential_mw"])
        assert abs(j["potential_gwh"] - d["potential_gwh"]) <= 0.05 + rnd * d["ghi"] * 365 * p.performance_ratio / 1000 + 1e-9, name
        for k in ("farm_mw", "farm_gwh"):
            assert abs(j[k] - d[k]) <= 0.05 + 1e-9, (name, k, j[k], d[k])
        assert abs(j["farm_ha"] - d["farm_ha"]) <= 0.5 + 1e-9, (name, j["farm_ha"], d["farm_ha"])
        b = listed[listed["district"] == name]
        assert j["big"] == len(b) == d["large_roofs"] and j["big_free"] == int((~b["known_solar_osm"]).sum()) == d["large_roofs_free"], name
        assert j["tiles"] == d["tiles"], name


@needs_node
def test_browser_custom_solar_area(data, tmp_path):
    """The custom solar area tool: areas of drawn shapes (spherical) agree with pyproj's WGS84 geodesic area to 0.5 %,
    crossing and overlapping shapes are caught, and land -> MW -> kWh uses the farm screening's own assumptions."""
    from pyproj import Geod
    rect = [[20.30, 85.80], [20.30, 85.81], [20.31, 85.81], [20.31, 85.80]]            # ~1.04 km x 1.11 km
    small = [[21.5000, 84.0000], [21.5000, 84.0005], [21.5004, 84.0005], [21.5004, 84.0000]]  # ~52 m x 44 m
    free = [[19.80, 83.90], [19.80, 83.93], [19.82, 83.95], [19.84, 83.92], [19.83, 83.89]]   # pentagon
    bowtie = [[20.0, 85.0], [20.01, 85.01], [20.0, 85.01], [20.01, 85.0]]               # edges cross
    beside = [[20.30, 85.811], [20.30, 85.82], [20.31, 85.82], [20.31, 85.811]]         # next to rect, no shared land
    across = [[20.305, 85.805], [20.305, 85.815], [20.315, 85.815], [20.315, 85.805]]   # overlaps rect
    inside = [[20.302, 85.802], [20.302, 85.803], [20.303, 85.803], [20.303, 85.802]]   # fully inside rect
    north = [[34.15, 77.55], [34.15, 77.60], [34.20, 77.60], [34.20, 77.55]]            # at 34 N: longitude shrinks
    rings = [rect, small, free, bowtie, beside, across, inside, north]
    district = bp.district_order(data["areas"])[0]
    f = tmp_path / "cases.json"
    f.write_text(json.dumps({"rings": rings, "pairs": [[0, 4], [0, 5], [0, 6], [6, 0], [1, 2]], "district": district}))
    js = json.loads(subprocess.run([NODE, str(ROOT / "tests" / "site_custom_area.mjs"), str(f)], check=True,
                                   capture_output=True, text=True, timeout=120).stdout)
    geod = Geod(ellps="WGS84")
    for r, a in zip([rect, small, free, north], [js["areas"][i] for i in (0, 1, 2, 7)]):
        exact = abs(geod.polygon_area_perimeter([p[1] for p in r], [p[0] for p in r])[0])
        assert abs(a - exact) / exact < 0.005, (r[0], a, exact)
    assert js["selfx"] == [False, False, False, True, False, False, False, False]
    assert js["overlaps"] == [False, True, True, True, False]
    s, P = js["solar"], model.Params()
    fp = farms.FarmParams()
    ghi = float(data["solar"].set_index("district").loc[district, "ghi_kwh_m2_day"])
    assert s["ok"] and abs(s["mw"] - 10 / fp.ha_per_mw) < 1e-12                         # 100,000 m2 = 10 ha
    assert abs(s["kwh_year"] - s["kwp"] * ghi * 365 * P.performance_ratio) < 1e-6
    m = js["module"]
    assert s["modules"] == int(s["kwp"] * 1000 // m["wp"]) and abs(s["panel_m2"] - s["modules"] * m["length_m"] * m["width_m"]) < 1e-6
    assert js["outside"]["ok"] is False


# ---------------------------------------------------------------- place search
NAME_CASES = ["Bhubaneswar", "ଭୁବନେଶ୍ୱର", "मुंबई", "Mumbai (Bombay)", "Bengaluru", "ಬೆಂಗಳೂರು", "சென்னை", "కొత్త ఢిల్లీ",
              "Śrīnagar", "Leh-Ladakh", "Naya Gaon ।", "ਨਵੀਂ ਦਿੱਲੀ", "নতুন দিল্লী", "ന്യൂ ഡെൽഹി", "નવી દિલ્હી", "نئی دہلی",
              "क़ुतुब", "ＦＵＬＬ　ＷＩＤＴＨ", "İstanbul", "Ærø", "  spaced   out  ", "", "x", "12 Mile", "St. Thomas' Mount"]


@needs_node
def test_place_search_python_and_js_agree(tmp_path):
    index = json.loads((SITE_DATA / "places" / "index.json").read_text(encoding="utf-8"))
    sh = index["shards"]
    shard_rows = {}
    for b, n in enumerate(sh["rows"]):
        path = SITE_DATA / "places" / f"{b:0{sh['width']}d}.json"
        assert path.exists() == bool(n), path.name
        if n:
            rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
            assert len(rows) == n
            shard_rows[b] = rows
    rng = np.random.default_rng(11)
    sample_rows = [r for rows in shard_rows.values() for r in rows]
    picks = [sample_rows[i] for i in rng.choice(len(sample_rows), size=min(40, len(sample_rows)), replace=False)]
    picks += [index["rows"][i] for i in rng.choice(len(index["rows"]), size=min(20, len(index["rows"])), replace=False)]
    names = NAME_CASES + [n for r in picks for n in [r[0], *(r[1].split("|") if r[1] else [])]]
    queries = [r[0] for r in picks]
    f = tmp_path / "job.json"
    f.write_text(json.dumps({"names": names, "queries": queries}, ensure_ascii=False), encoding="utf-8")
    js = json.loads(subprocess.run([NODE, str(ROOT / "tests" / "site_parity.mjs"), str(f)], check=True,
                                   capture_output=True, text=True, timeout=300).stdout)
    assert js["norm"] == [bp.norm_place(n) for n in names]
    assert js["fnv"] == [bp.fnv1a32(n) for n in names]
    assert js["shards"] == sh["n"] and js["shard"] == [bp.query_shard(n, sh["n"]) for n in names]
    for q, row, res in zip(queries, picks, js["search"]):
        nq = bp.norm_place(q)
        if len(nq) < 2:
            continue
        # every place is found by its own name, as an exact match, unless 8 others of the same name and a higher kind
        # come first
        assert res and res[0]["score"] == 0, (q, res[:2])
        same = [x for x in res if (x["name"], x["lat"], x["lon"]) == (row[0], row[2], row[3])]
        assert same or (len(res) == 8 and all(x["score"] == 0 for x in res)), (q, res)


def test_place_shards_hold_every_word():
    """Each place is in the shard of every word of every one of its names, and in no other shard."""
    index = json.loads((SITE_DATA / "places" / "index.json").read_text(encoding="utf-8"))
    sh = index["shards"]
    where = {}
    for b, n in enumerate(sh["rows"]):
        if n:
            for r in json.loads((SITE_DATA / "places" / f"{b:0{sh['width']}d}.json").read_text(encoding="utf-8"))["rows"]:
                where.setdefault(json.dumps(r, ensure_ascii=False), set()).add(b)
    for key, got in where.items():
        r = json.loads(key)
        words = {w for n in [r[0], *(r[1].split("|") if r[1] else [])] for w in bp.norm_place(n).split(" ") if w}
        assert got == {bp.word_shard(w, sh["n"]) for w in words}, r
        assert index["kinds"][r[4]] in bp.SHARD_KINDS
    kinds = {index["kinds"][r[4]] for r in index["rows"]}
    assert kinds <= {"state", "district", *bp.INDEX_KINDS}
    meta = json.loads((SITE_DATA / "meta.json").read_text(encoding="utf-8"))
    dist = [r for r in index["rows"] if index["kinds"][r[4]] == "district"]
    assert [r[0] for r in dist] == meta["districts"] and [r[5] for r in dist] == list(range(len(meta["districts"])))


# ---------------------------------------------------------------- website-only aggregates
def test_home_area_is_part_of_roof_area(data):
    p = model.Params()
    cells = model.rooftop_cells(data, p).merge(build_site.home_area_per_cell(data, p), on=["cell_id", "district"], how="left")
    cells["home_area_m2"] = cells["home_area_m2"].fillna(0)
    assert (cells["home_area_m2"] <= cells["roof_area_m2"] + 1e-6).all()
    assert ((cells["home_roofs"] > 0) == (cells["home_area_m2"] > 0)).all()
    # every home-size roof is under home_max_m2 and at least min_area_m2 (by its grid area class)
    h = cells[cells["home_roofs"] > 0]
    assert (h["home_area_m2"] / h["home_roofs"] <= p.home_max_m2 + 1e-6).all()
    assert (h["home_area_m2"] / h["home_roofs"] >= p.min_area_m2 - 1e-6).all()
    # the same numbers the pandas filter of the model gives (model._grid_filter), on a sample of districts
    g = model._grid_filter(data["grid"], p)
    some = sorted(data["areas"]["district"])[:5]
    ref = (g[g["home"] & g["district"].isin(some)].groupby(["cell_id", "district"], observed=True)["area_m2"].sum()
           .rename("ref").reset_index())
    ref["district"] = ref["district"].astype(str)
    m = ref.merge(build_site.home_area_per_cell(data, p), on=["cell_id", "district"], how="left")
    assert np.allclose(m["ref"], m["home_area_m2"], rtol=1e-12, atol=1e-9)


def test_city_solar_counts(data, site):
    rows = _table(json.loads((SITE_DATA / "cities.json").read_text(encoding="utf-8")))
    assert rows and all(r["kind"] in build_site.CITY_KINDS for r in rows)
    osm = data["osm_solar"]
    names = site["meta"]["districts"]
    for r in rows[:: max(1, len(rows) // 60)]:
        d = sa.haversine_km(r["lat"], r["lon"], osm["lat"], osm["lon"])
        near = osm[d <= build_site.CITY_RADIUS_KM]
        assert r["osm_panels"] == int((near["kind"] != "plant").sum()) and r["osm_plants"] == int((near["kind"] == "plant").sum()), r
        assert 0 <= r["d"] < len(names)


def test_ranking_units_and_blocks(data, site):
    """districts.json carries the model's ranking units; states.json and meta.json count each unit's adoption once."""
    df, summary = model.compute(data, model.Params())
    df = build_site.unit_columns(df)
    dd = site["districts"]
    for r in df.itertuples():
        d = dd[r.district]
        assert d["rank_unit"] == r.rank_unit and d["unit_districts"] == list(r.unit_districts), r.district
        assert d["unit_shared"] == bool(r.unit_shared) == (len(d["unit_districts"]) > 1)
        assert (d["rank"] is None) == (r.rank_unit == "") == (d["installs"] is None), r.district
    for unit, g in df[df["rank_unit"] != ""].groupby("rank_unit"):
        vals = [json.dumps({k: dd[x][k] for k in ("rank", "state_rank", "tier", "score", "installs", "recs")}) for x in g["district"]]
        assert len(set(vals)) == 1, f"members of {unit} differ"
        assert sorted(dd[g["district"].iloc[0]]["unit_districts"]) == sorted(g["district"])
    states = json.loads((SITE_DATA / "states.json").read_text(encoding="utf-8"))
    india = site["meta"]["india"]
    units = df[df["rank_unit"] != ""].drop_duplicates("rank_unit")
    assert india["ranking_units"] == len(units) == sum(s["ranking_units"] for s in states.values())
    assert india["installs"] == pytest.approx(float(units["installs"].sum()))
    assert india["installs"] == pytest.approx(sum(s["installs"] or 0 for s in states.values()))
    assert india["districts"] == len(df) == sum(s["districts"] for s in states.values())
    for name, s in states.items():
        u = units[units["state"] == name]
        assert s["ranking_units"] == len(u) == len(s["units"]), name
        ranks = [x[3] for x in s["units"] if x[3] is not None]
        assert ranks == sorted(ranks) and (not ranks or ranks[0] == 1), name
        assert s["tracker"]["label"] == "third-party"
    assert site["meta"]["states"] == [{"code": ic.CODE_OF_STATE[s], "name": s} for s in states]
    assert [site["meta"]["states"][i]["name"] for i in site["meta"]["district_state"]] == [dd[n]["state"] for n in site["meta"]["districts"]]
