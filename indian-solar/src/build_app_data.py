"""Build the model's small inputs for India (app/data/): district, state and national outlines for the website, district
areas, the solar resource, the adoption units and meta.json (official and tracker adoption per state, their
reconciliation, ranking units, rooftop grid constants, OSM snapshot, sources, and which states have every input).

    python src/build_app_data.py                       # all 36 states and union territories
    python src/build_app_data.py --states OD,GA,DL,LA  # a pilot (ISO 3166-2:IN codes)
    python src/build_app_data.py --tolerance 0.006     # coverage simplification tolerance (degrees) for districts.geojson

Inputs (data/processed/, written by other pipeline steps; contracts in docs/INDIA_PLAN.md):
  districts.parquet, states.parquet, india_outline.geojson   src/build_boundaries.py (OpenStreetMap districts, ODbL;
                                                             outline: DataMeet Census-2011 union, CC BY 4.0)
  nasa_power_districts.csv                                   NASA POWER climatology at a point inside each district
  adoption_meta.json (+ adoption_official_states.csv,        official annexure (Lok Sabha USQ 1698) and tracker
  adoption_tracker_states.csv)                               (Solentra, third-party) per state
  adoption_units.csv                                         src/clean_adoption.py: the tracker's totals for groups of
                                                             OSM districts it counts together (with app/data/adoption.csv)
  rooftop/rooftop_grid_meta.json                             footprint pass: grid constants, files, footprints read
  osm/manifest.json                                          the OpenStreetMap extract: snapshot time, SHA-256, layers
  app/data/tracker_daily.csv                                 src/clean_adoption.py: the tracker's daily state totals
Only data/processed/districts.parquet is required. A missing input is reported and recorded in meta.json ("states":
which inputs each state has); the script writes everything it can, so a pilot can run before all of India is built.

Outputs (app/data/):
  districts.geojson   the districts, simplified for the website as one polygon coverage (shapely.coverage_simplify:
                      neighbours keep identical shared borders, no gaps or overlaps appear), then snap-rounded together
                      to the 4-decimal grid (about 11 m; snap_round_coverage), so every polygon stays valid and the
                      coverage stays exact as written; rings in RFC 7946 orientation; properties district, state
  states.geojson      each state's districts merged (coverage union of the simplified districts); properties state, code
  india.geojson       the national outline (drawing only), simplified with the same tolerance, snap-rounded to the grid
The three files are checked as written (rounded): valid polygons, counterclockwise exterior rings, and for districts and
states a valid coverage; otherwise the script stops.
  district_areas.csv  district, state, area_km2 (equal-area, full-resolution polygons), then state_code, name, lgd
  solar_resource.csv  district, lon, lat, ghi_kwh_m2_day, ghi_monsoon_jul, t2m_c, source, api, range
  adoption_units.csv  byte copy of data/processed/adoption_units.csv (all states; app/model.py keeps the rows of the
                      states it covers): unit, state, state_code, kind, tracker_names, districts, installs,
                      applications, capacity_mw, avg_system_kw, subsidy_cr, added_7d, as_on. Checked first against
                      app/data/adoption.csv: the districts naming a unit must be exactly the unit's `districts`.
  meta.json           see above; "reconciliation": the tracker against the official figure per state and the large
                      states that fail a check (app/model.py reconciliation_outliers; e.g. a state whose uptake rate
                      changed during the tracker's series), with app/data/tracker_daily.csv (src/clean_adoption.py);
                      "ranking_units" counts, per selected state and in all, the units the model ranks: a
                      district the tracker lists on its own, or one adoption unit (its districts ranked together)
  roof_exclusions.csv the hand-hidden large roofs: written with the header only when the file does not exist yet
                      (a person adds rows after checking roofs on imagery; an existing file is never touched)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import india_common as ic  # noqa: E402

OUT = ic.APP_DATA
NASA = ic.PROC / "nasa_power_districts.csv"
ADOPTION_META = ic.PROC / "adoption_meta.json"
OFFICIAL_STATES = ic.PROC / "adoption_official_states.csv"
TRACKER_STATES = ic.PROC / "adoption_tracker_states.csv"
UNITS = ic.PROC / "adoption_units.csv"
DAILY = OUT / "tracker_daily.csv"          # src/clean_adoption.py: the tracker's daily state totals
UNIT_COLUMNS = ["unit", "state", "state_code", "kind", "tracker_names", "districts", "installs", "applications",
                "capacity_mw", "avg_system_kw", "subsidy_cr", "added_7d", "as_on"]   # = clean_adoption.UNIT_COLUMNS
GRID_META = ic.PROC / "rooftop" / "rooftop_grid_meta.json"
OSM_MANIFEST = ic.PROC / "osm" / "manifest.json"
SOLAR_COLUMNS = ["district", "lon", "lat", "ghi_kwh_m2_day", "ghi_monsoon_jul", "t2m_c", "source", "api", "range"]
ROOF_EXCL_HEADER = "district,lat,lon,area_in_meters,reason,checker,imagery,imagery_date,notes\n"  # = model.ROOF_EXCL_COLUMNS
# Coverage simplification tolerance (Visvalingam-Whyatt: about the square root of the triangle areas removed), degrees.
# 0.01 keeps every district recognisable at state zoom; the 788 districts of India then take 1.91 MB of GeoJSON (0.005:
# 3.5 MB; build of 2026-12-17). A display choice, not an analysis input: areas come from the full polygons. Districts
# above 100 km2 keep their area within 3 % (largest 2.9 %, Jiribam; tests/test_site_analysis.py allows 5 %); small
# island groups lose more (Lakshadweep about 21 %: islets shrink to triangles, and islets thinner than the grid vanish).
DEFAULT_TOLERANCE = 0.01
DECIMALS = 4                  # coordinates written with 4 decimals (about 11 m)
GRID = 10.0 ** -DECIMALS      # the outlines are snap-rounded to this grid before writing, so rounding cannot break them


def parse_states(arg: str | None) -> list[str]:
    if not arg:
        return list(ic.STATE_CODES)
    codes = [c.strip().upper() for c in arg.split(",") if c.strip()]
    bad = [c for c in codes if c not in ic.STATE_CODES]
    if bad:
        raise SystemExit(f"unknown state codes {bad}; use ISO 3166-2:IN suffixes: {','.join(ic.STATE_CODES)}")
    return codes


# ---------------------------------------------------------------- geometry
def _round_coords(c):
    if len(c) and isinstance(c[0], (list, tuple)):
        return [_round_coords(x) for x in c]
    return [round(c[0], DECIMALS), round(c[1], DECIMALS)]


def feature_collection(geoms, props: list[dict]) -> dict:
    feats = []
    for g, pr in zip(geoms, props):
        gj = shapely.geometry.mapping(g)
        feats.append({"type": "Feature", "properties": pr,
                      "geometry": {"type": gj["type"], "coordinates": _round_coords(gj["coordinates"])}})
    return {"type": "FeatureCollection", "features": feats}


def write_geojson(fc: dict, path: Path) -> int:
    ic.dump_json(fc, path)
    return path.stat().st_size


def simplify_coverage(geoms: np.ndarray, tolerance: float) -> tuple[np.ndarray, dict]:
    """Simplify the districts as one polygonal coverage, so neighbours keep identical shared borders and no gap or
    overlap appears (shapely.coverage_simplify). If the full-resolution districts are not an exact coverage (a small
    overlap that src/build_boundaries.py tolerates, or borders whose vertices differ), the drawing copy is first made
    one with shapely.coverage_clean (an overlap goes to the neighbour with the longest shared border; no gap is filled).
    If even that fails, each polygon is simplified on its own (Douglas-Peucker, topology preserved), as the single-state
    map did. Returns the geometries and how they were made."""
    geoms = np.asarray(geoms, dtype=object)
    info = {"tolerance_deg": tolerance}
    if bool(shapely.coverage_is_valid(geoms)):
        info["method"] = "coverage"
    else:
        cleaned = shapely.coverage_clean(geoms)
        if bool(shapely.coverage_is_valid(cleaned)) and not shapely.is_empty(cleaned).any():
            change = np.abs(shapely.area(cleaned) / shapely.area(geoms) - 1)
            info.update(method="coverage (cleaned)", clean_max_area_change_pct=round(float(change.max() * 100), 4),
                        clean_polygons_changed=int((change > 1e-9).sum()))
            geoms = cleaned
        else:
            info["method"] = "per-polygon"
            return shapely.simplify(geoms, tolerance, preserve_topology=True), info
    return shapely.coverage_simplify(geoms, tolerance), info


def snap_round_coverage(geoms: np.ndarray, grid: float) -> tuple[np.ndarray, dict]:
    """Put a polygonal coverage on the coordinate grid of the written files (GRID) without breaking it. Rounding each
    vertex on its own, as writing DECIMALS decimals does, can turn a valid polygon invalid: a ring narrower than the grid
    collapses ("too few points"), two edges a fraction of a grid cell apart cross ("self-intersection"). Here all the
    edges of the coverage are snap-rounded together (shapely.union_all with grid_size: the GEOS snap-rounding noder puts
    every vertex and every crossing on the grid and nodes the lines fully), the noded lines are polygonized into faces,
    and each face goes to the polygon it overlaps most, unless most of it lies outside every polygon (a gap of the
    coverage, land no district covers, stays a gap). Each output polygon is the union of its faces: valid, on the grid
    (writing it rounded changes nothing), and edge-matched with its neighbours. Parts thinner than the grid vanish.
    Returns the geometries and a summary for meta.json."""
    geoms = np.asarray(geoms, dtype=object)
    edges = shapely.union_all(shapely.boundary(geoms), grid_size=grid)
    faces = shapely.get_parts(shapely.polygonize(shapely.get_parts(edges)))
    fi, gi = shapely.STRtree(geoms).query(faces, predicate="intersects")
    overlap = shapely.area(shapely.intersection(faces[fi], geoms[gi]))
    face_area = shapely.area(faces)
    order = np.lexsort((overlap, fi))                       # by face, then by overlap: the last of each face is its best
    last = order[np.r_[fi[order][1:] != fi[order][:-1], True]] if len(order) else order
    best, best_overlap = np.full(len(faces), -1), np.zeros(len(faces))
    best[fi[last]], best_overlap[fi[last]] = gi[last], overlap[last]
    outside = face_area - np.bincount(fi, weights=overlap, minlength=len(faces))
    owner = np.where(best_overlap > outside, best, -1)
    out = np.array([shapely.coverage_union_all(faces[owner == i]) if (owner == i).any() else shapely.Polygon()
                    for i in range(len(geoms))], dtype=object)
    change = np.abs(shapely.area(out) / shapely.area(geoms) - 1)
    return out, {"grid_deg": grid, "snap_rounding": "coverage edges snap-rounded together, faces given back by largest "
                                                    "overlap (src/build_app_data.py snap_round_coverage)",
                 "snap_faces": int(len(faces)), "snap_gap_faces": int((owner < 0).sum()),
                 "snap_parts_dropped": int(shapely.get_num_geometries(geoms).sum() - shapely.get_num_geometries(out).sum()),
                 "snap_max_area_change_pct": round(float(np.nanmax(change) * 100), 4)}


def _polygonal(g):
    """The polygonal parts of a geometry (a precision or validity fix can leave points or lines)."""
    return shapely.union_all([p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")])


def rfc7946(g):
    """RFC 7946 ring orientation (exterior rings counterclockwise, holes clockwise). Coverage cleaning and simplification
    keep whatever orientation their input rings had, mixed in the OSM data; a reader that sums signed ring areas (pyproj
    Geod.geometry_area_perimeter, some renderers) would subtract a clockwise part instead of adding it."""
    return shapely.orient_polygons(g, exterior_cw=False)


def check_written(fc: dict, name: str, coverage: bool = False) -> None:
    """The file as written (coordinates rounded to DECIMALS) must hold valid polygons with RFC 7946 orientation, and,
    for a coverage, no overlaps between them; otherwise SystemExit."""
    g = np.array([shapely.geometry.shape(f["geometry"]) for f in fc["features"]], dtype=object)
    bad = [(i, shapely.is_valid_reason(x)) for i, x in enumerate(g) if not shapely.is_valid(x)]
    if bad:
        raise SystemExit(f"{name}: {len(bad)} invalid polygons after rounding, e.g. {bad[:3]}")
    cw = sum(not p.exterior.is_ccw for p in shapely.get_parts(g))
    if cw:
        raise SystemExit(f"{name}: {cw} exterior rings clockwise (RFC 7946 wants counterclockwise)")
    if coverage and not bool(shapely.coverage_is_valid(g)):
        raise SystemExit(f"{name}: the rounded polygons are not a valid coverage (overlap or unmatched shared edge)")


def build_geometry(d, tolerance: float) -> dict:
    """districts.geojson, states.geojson, india.geojson. Returns their provenance for meta.json."""
    geoms = shapely.make_valid(d.geometry.to_numpy())
    geoms = np.array([shapely.union_all([p for p in shapely.get_parts(g) if p.geom_type == "Polygon"]) for g in geoms],
                     dtype=object)                     # polygonal parts only (coverage functions refuse lines)
    simp, info = simplify_coverage(geoms, tolerance)
    method = info["method"]
    if method.startswith("coverage"):
        simp, snap = snap_round_coverage(simp, GRID)
        info.update(snap)
    else:  # one by one: each polygon valid on the grid (neighbours can then differ by up to a grid cell)
        simp = np.array([_polygonal(shapely.set_precision(g, GRID)) for g in simp], dtype=object)
        info["grid_deg"] = GRID
    simp = rfc7946(simp)
    empty = shapely.is_empty(simp)
    if empty.any():
        raise SystemExit(f"simplification emptied {list(d.loc[empty, 'district'])}: lower --tolerance")
    sizes = {}
    fc = feature_collection(simp, [{"district": k, "state": s} for k, s in zip(d["district"], d["state"])])
    check_written(fc, "districts.geojson", coverage=method.startswith("coverage"))
    sizes["districts.geojson"] = write_geojson(fc, OUT / "districts.geojson")
    st_geoms, st_props = [], []
    for code in [c for c in ic.STATE_CODES if c in set(d["state_code"])]:
        parts = simp[(d["state_code"] == code).to_numpy()]
        u = shapely.coverage_union_all(parts) if method.startswith("coverage") else shapely.union_all(parts, grid_size=GRID)
        st_geoms.append(rfc7946(u))
        st_props.append({"state": ic.STATE_NAME[code], "code": code})
    fc = feature_collection(st_geoms, st_props)
    check_written(fc, "states.geojson", coverage=method.startswith("coverage"))
    sizes["states.geojson"] = write_geojson(fc, OUT / "states.geojson")
    out = {**info, "decimals": DECIMALS, "orientation": "RFC 7946 (exterior rings counterclockwise)",
           "vertices": int(shapely.get_num_coordinates(simp).sum())}
    if ic.INDIA_OUTLINE.exists():
        import geopandas as gpd
        o = gpd.read_file(ic.INDIA_OUTLINE).to_crs(4326)
        g = shapely.simplify(shapely.union_all(o.geometry.to_numpy()), tolerance, preserve_topology=True)
        g = rfc7946(_polygonal(shapely.set_precision(g, GRID)))   # snap-rounded: valid on the grid
        fc = feature_collection([g], [{"name": "India", "use": "drawing only (DataMeet Census-2011 districts, union; "
                                                               "CC BY 4.0); never used to count"}])
        check_written(fc, "india.geojson")
        sizes["india.geojson"] = write_geojson(fc, OUT / "india.geojson")
        out["india_outline"] = {"file": str(ic.INDIA_OUTLINE), "sha256": ic.sha256(ic.INDIA_OUTLINE)}
    else:
        print(f"  MISSING {ic.INDIA_OUTLINE}: india.geojson not written")
    out["bytes"] = sizes
    return out


# ---------------------------------------------------------------- adoption meta (official and tracker per state)
def _clean(v):
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return None if np.isnan(v) else float(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def adoption_meta(codes: list[str]) -> tuple[dict, dict, dict]:
    """(official, tracker, method) for meta.json, from the adoption step's data/processed/adoption_meta.json (per state:
    the annexure row, the tracker headline with its URL, read date and snapshot SHA-256, and how the state's tracker
    installs split into listed districts and adoption units). Before that file exists, the state tables
    adoption_official_states.csv / adoption_tracker_states.csv give the same headline figures (no split)."""
    prov = json.loads(ADOPTION_META.read_text(encoding="utf-8")) if ADOPTION_META.exists() else {}
    if not prov:
        print(f"  MISSING {ADOPTION_META}: official and tracker figures taken from the state tables, if present")
    official = {k: v for k, v in prov.get("official", {}).items() if not isinstance(v, dict)}
    tracker = {k: v for k, v in prov.get("tracker", {}).items() if not isinstance(v, dict)}
    official["states"], tracker["states"] = {}, {}
    o_csv = pd.read_csv(OFFICIAL_STATES).set_index("state_code") if OFFICIAL_STATES.exists() else None
    t_csv = pd.read_csv(TRACKER_STATES).set_index("state_code") if TRACKER_STATES.exists() else None
    for code in codes:
        name, st = ic.STATE_NAME[code], prov.get("states", {}).get(code)
        o = {"code": code, "annexure_name": ic.STATE_ANNEXURE[code]}
        t = {"code": code}
        if st:
            o.update({k: _clean(v) for k, v in st.get("official", {}).items() if k in ("installs", "households", "subsidy_cr", "as_on")})
            tr = st.get("tracker", {})
            t.update({k: _clean(v) for k, v in tr.items() if k not in ("headline", "source")})
            t.update({k: _clean(v) for k, v in tr.get("headline", {}).items()})   # the state total: installs, applications, ...
            t.update(installs_listed_districts=st.get("installs_listed_districts"),
                     installs_in_units=st.get("installs_in_units"), crosswalk=st.get("crosswalk"))
        else:
            if o_csv is not None and code in o_csv.index:
                r = o_csv.loc[code]
                o.update(installs=_clean(r["installs"]), households=_clean(r["households"]),
                         subsidy_cr=_clean(r["subsidy_cr"]), as_on=str(r["as_on"]))
            if t_csv is not None and code in t_csv.index:
                r = t_csv.loc[code]
                t.update(url=r["url"], as_on=str(r["as_on"]), last_updated=str(r["last_updated"]),
                         snapshot=str(r["snapshot"]), html_sha256=r["html_sha256"], sum_check=r["status"],
                         **{k: _clean(r[f"head_{k}"]) for k in ("installs", "applications", "households", "capacity_mw",
                                                                 "subsidy_cr")})
        if len(o) > 2:
            official["states"][name] = o
        if len(t) > 1:
            tracker["states"][name] = t
    for dst in (official, tracker):
        ason = sorted({str(v["as_on"]) for v in dst["states"].values() if v.get("as_on")})
        if ason:
            dst["as_on"] = ason[0] if len(ason) == 1 else ason
    official.setdefault("source", "Lok Sabha Unstarred Question 1698, answered 29-07-2026, Annexure (MNRE), as on 27-07-2026")
    tracker.setdefault("source", "Solentra PM Surya Ghar tracker (third-party; states it reads pmsuryaghar.gov.in daily; "
                                 "not affiliated with MNRE)")
    tracker["label"] = "third-party"
    missing = [c for c in codes if ic.STATE_NAME[c] not in official["states"] or ic.STATE_NAME[c] not in tracker["states"]]
    if missing:
        print(f"  no official or tracker figures for {missing}")
    return official, tracker, prov.get("method", {})


# ---------------------------------------------------------------- tracker vs official, per state
def reconciliation_meta(official: dict, codes: list[str]) -> dict | None:
    """The third-party tracker against the official figure, per selected state (app/model.py reconciliation, with its
    named assumptions), and the large states that fail one of its checks (reconciliation_outliers): recorded here so a
    real outlier is visible with its reason, not hidden and not "fixed". None when tracker_daily.csv is missing."""
    if not DAILY.exists():
        print(f"  MISSING {DAILY} (src/clean_adoption.py): no reconciliation in meta.json")
        return None
    sys.path.insert(0, str(ic.ROOT / "app"))
    import model  # noqa: E402  (app/model.py: one implementation for the pipeline, the tests and the website build)
    names = {ic.STATE_NAME[c] for c in codes}
    daily = pd.read_csv(DAILY, parse_dates=["date"])
    r = model.reconciliation({"meta": {"official": official}, "daily": daily[daily["state"].isin(names)]})
    bad = model.reconciliation_outliers(r)
    lo, hi = model.RECONCILE_RATIO_BAND
    print(f"  reconciliation: {len(r)} states; large states (official >= {model.RECONCILE_MIN_OFFICIAL:,}) failing a "
          f"check: " + (", ".join(f"{s} ({', '.join(f)})" for s, f in bad["flags"].items()) or "none"))
    return {"rule": "official installs rolled forward to the tracker's first reading; the implied daily rate divided by "
                    "the tracker's own rate over its first early_days days (early_rate_ratio) and over its whole series "
                    "(rate_ratio); app/model.py reconciliation and reconciliation_outliers",
            "params": {"min_official": model.RECONCILE_MIN_OFFICIAL, "early_days": model.RECONCILE_EARLY_DAYS,
                       "ratio_band": [lo, hi], "label": "assumptions (rules of thumb)"},
            "tracker_daily": {"file": str(DAILY), "sha256": ic.sha256(DAILY)},
            "states": {s: {k: _clean(v) for k, v in row.items()} for s, row in r.to_dict(orient="index").items()},
            "outliers": [{"state": s, **{k: (v if k == "flags" else _clean(v)) for k, v in row.items()}}
                         for s, row in bad.to_dict(orient="index").items()]}


# ---------------------------------------------------------------- adoption units -> the model's ranking units
RANKING_RULE = ("app/model.py ranks units, not districts: a district the tracker lists on its own is one ranking unit; "
                "an adoption unit (OSM districts the tracker counts together, adoption_units.csv) is one ranking unit, "
                "its districts ranked together with the unit's totals, never split")


def _members(districts) -> list[str]:
    """Member district keys of a unit (';'-separated; empty: none). Same rule as app/model.py unit_members."""
    return [] if pd.isna(districts) else [x.strip() for x in str(districts).split(";") if x.strip()]


def ranking_units(adop: pd.DataFrame, units: pd.DataFrame, d) -> dict:
    """Counts of the model's ranking units per selected state and in all, after checking adoption.csv against the units:
    in each state the districts naming a unit in adoption.csv must be exactly that unit's `districts`, every unit they
    name must exist, and a listed district is in no unit (otherwise SystemExit: the model would refuse the files too).
    adop: the adoption.csv rows of the selected districts; units: adoption_units.csv."""
    unit = (adop["unit"] if "unit" in adop.columns else pd.Series("", index=adop.index)).fillna("").astype(str).str.strip()
    listed = adop["listed"].astype(str).str.strip().str.lower().isin(["true", "1"])
    both = listed & unit.ne("")
    if both.any():
        raise SystemExit(f"adoption.csv: listed districts also in an adoption unit: {adop.loc[both, 'district'].tolist()[:10]}")
    states, keys = {}, ("ranking_units", "listed_alone", "adoption_units", "shared_units", "districts_in_units",
                        "not_listed", "installs_in_adoption_units")
    for code in [c for c in ic.STATE_CODES if c in set(d["state_code"])]:
        name = ic.STATE_NAME[code]
        a = adop["state"] == name
        u = units[units["state"] == name]
        size = u["districts"].map(lambda s: len(_members(s))).astype(int)
        placed = u[size > 0]
        for r in placed.itertuples():
            got = sorted(adop.loc[a & unit.eq(r.unit), "district"])
            if got != sorted(_members(r.districts)):
                raise SystemExit(f"adoption unit {r.unit!r}: adoption.csv puts {got} in it, {UNITS} lists "
                                 f"{sorted(_members(r.districts))}: rerun src/clean_adoption.py")
        unknown = sorted(set(unit[a]) - {""} - set(placed["unit"]))
        if unknown:
            raise SystemExit(f"adoption.csv names adoption units that {UNITS} does not hold: {unknown}")
        rec = {"code": code, "listed_alone": int((listed & a).sum()), "adoption_units": int(len(placed)),
               "shared_units": int((size[size > 0] > 1).sum()), "districts_in_units": int(size[size > 0].sum()),
               "not_listed": int((a & ~listed & unit.eq("")).sum()),
               "installs_in_adoption_units": _clean(placed["installs"].sum()),
               "units_without_districts": sorted(u.loc[size == 0, "unit"])}
        rec["ranking_units"] = rec["listed_alone"] + rec["adoption_units"]
        states[name] = {k: rec[k] for k in ("code",) + keys + ("units_without_districts",)}
    total = {k: _clean(sum(v[k] for v in states.values())) for k in keys}
    total["units_without_districts"] = sorted(x for v in states.values() for x in v["units_without_districts"])
    return {"rule": RANKING_RULE, "total": total, "states": states}


# ---------------------------------------------------------------- per-state completeness
def _districts_of(path: Path, col: str = "district") -> set | None:
    if not path.exists():
        return None
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq
        s = pq.read_table(path, columns=[col]).column(col)
        return set(s.unique().to_pylist())
    return set(pd.read_csv(path, usecols=[col])[col].astype(str))


REQUIRED = ("building_bins", "rooftop_grid", "rooftop_cell_all", "adoption", "solar_resource")


def completeness(d, codes: list[str]) -> dict:
    """Per state: which inputs hold every one of its districts (True), some (a count), or none/missing (False); for OSM
    solar and farm patches, the number of features in the state (0 can be real). A state is complete when every REQUIRED
    input holds all its districts and the OSM solar and farm files exist (big_roofs is informational: a district can
    have no roof of the size cut)."""
    per_district = {
        "building_bins": OUT / "building_bins.csv", "rooftop_grid": OUT / "rooftop_grid.parquet",
        "rooftop_cell_all": OUT / "rooftop_cell_all.parquet", "big_roofs": OUT / "big_roofs.csv",
        "adoption": OUT / "adoption.csv", "solar_resource": OUT / "solar_resource.csv",
    }
    have = {k: _districts_of(p) for k, p in per_district.items()}
    per_state_files = {"osm_solar": OUT / "osm_solar.csv", "farm_patches": next(
        (p for p in (OUT / "farm_patches.parquet", OUT / "farm_patches.csv") if p.exists()), OUT / "farm_patches.csv")}
    state_counts = {}
    for k, p in per_state_files.items():
        if not p.exists():
            state_counts[k] = None
            continue
        t = pd.read_parquet(p, columns=["state"]) if p.suffix == ".parquet" else pd.read_csv(p, usecols=lambda c: c == "state")
        state_counts[k] = t["state"].value_counts().to_dict() if "state" in t.columns else None
    out = {}
    for code in codes:
        name = ic.STATE_NAME[code]
        ds = set(d.loc[d["state_code"] == code, "district"])
        rec = {"code": code, "districts": len(ds)}
        for k, s in have.items():
            n = 0 if s is None else len(ds & s)
            rec[k] = True if ds and n == len(ds) else (n if n else False)
        for k, c in state_counts.items():
            rec[k] = None if c is None else int(c.get(name, 0))   # features in the state (0 can be real)
        rec["complete"] = bool(ds) and all(rec[k] is True for k in REQUIRED) and all(state_counts[k] is not None for k in state_counts)
        out[name] = rec
    return out


# ---------------------------------------------------------------- main
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--states", help="comma-separated ISO 3166-2:IN codes (default: all 36)")
    ap.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE, help="simplification tolerance, degrees")
    a = ap.parse_args(argv)
    codes = parse_states(a.states)
    OUT.mkdir(parents=True, exist_ok=True)

    d = ic.load_districts()
    missing_cols = [c for c in ic.DISTRICT_COLUMNS if c not in d.columns]
    if missing_cols:
        raise SystemExit(f"{ic.DISTRICTS} has no column {missing_cols}")
    d = d[d["state_code"].isin(codes)].sort_values(["state", "district"]).reset_index(drop=True)
    if d["district"].duplicated().any():
        raise SystemExit(f"duplicate district keys: {sorted(set(d.loc[d['district'].duplicated(), 'district']))}")
    absent = [c for c in codes if c not in set(d["state_code"])]
    print(f"districts: {len(d)} in {d['state_code'].nunique()} states/UTs" + (f"; no districts for {absent}" if absent else ""))

    # 1. outlines for the website
    geo = build_geometry(d, a.tolerance)
    print(f"  geojson ({geo['method']}, tolerance {a.tolerance} deg): " + ", ".join(f"{k} {v:,} B" for k, v in geo["bytes"].items()))

    # 2. district areas (equal-area, from the full-resolution polygons)
    areas = d[["district", "state", "area_km2", "state_code", "name", "lgd"]].copy()
    areas.to_csv(OUT / "district_areas.csv", index=False)

    # 3. solar resource
    solar_info = {"source": "NASA POWER climatology API (power.larc.nasa.gov), one point inside each district"}
    if NASA.exists():
        s = pd.read_csv(NASA)
        miss = [c for c in SOLAR_COLUMNS[:6] if c not in s.columns]
        if miss:
            raise SystemExit(f"{NASA} has no column {miss}")
        s = s[s["district"].isin(set(d["district"]))]
        s = s[[c for c in SOLAR_COLUMNS if c in s.columns]].sort_values("district")
        s.to_csv(OUT / "solar_resource.csv", index=False)
        lacking = sorted(set(d["district"]) - set(s["district"]))
        print(f"  solar_resource.csv: {len(s)} districts" + (f"; {len(lacking)} without a NASA POWER row" if lacking else ""))
        solar_info.update({"file": str(NASA), "sha256": ic.sha256(NASA),
                           **{k: sorted(set(map(str, s[k].dropna())))[:3] for k in ("source", "api", "range") if k in s.columns}})
    else:
        print(f"  MISSING {NASA}: solar_resource.csv not written")

    # 4. the hand-hidden large roofs: header only, never overwrite a person's list
    excl = OUT / "roof_exclusions.csv"
    if not excl.exists():
        excl.write_text(ROOF_EXCL_HEADER)

    # 5. official and tracker figures per state, and the tracker sums of adoption.csv
    official, tracker, adoption_method = adoption_meta(codes)
    reconcile = reconciliation_meta(official, codes)
    adop = OUT / "adoption.csv"
    t = None
    if adop.exists():
        t = pd.read_csv(adop)
        t = t[t["district"].isin(set(d["district"]))]
        listed = t["listed"].astype(str).str.lower().isin(["true", "1"])
        sums = t[listed].groupby("state").agg(installs=("installs", "sum"), applications=("applications", "sum"),
                                              capacity_mw=("capacity_mw", "sum"), districts_listed=("district", "size"))
        for state, r in sums.iterrows():
            rec = {k: _clean(v) for k, v in r.items()}
            rec["districts_listed"] = int(rec["districts_listed"])
            tracker["states"].setdefault(state, {})["in_adoption_csv"] = rec
    else:
        print(f"  MISSING {adop} (src/clean_adoption.py)")

    # 6. adoption units: checked against adoption.csv, copied for the model; the ranking units they make
    rank_units = None
    if UNITS.exists():
        units = pd.read_csv(UNITS)
        miss = [c for c in UNIT_COLUMNS if c not in units.columns]
        if miss:
            raise SystemExit(f"{UNITS} has no column {miss}")
        if t is not None:
            rank_units = ranking_units(t, units, d)
            rank_units["file"] = {"file": str(UNITS), "sha256": ic.sha256(UNITS), "rows": int(len(units))}
            tot = rank_units["total"]
            print(f"  ranking units: {tot['ranking_units']} ({tot['listed_alone']} districts listed alone, "
                  f"{tot['adoption_units']} adoption units holding {tot['districts_in_units']} districts, "
                  f"{tot['shared_units']} of them shared); {tot['not_listed']} districts not listed"
                  + (f"; units without districts: {tot['units_without_districts']}" if tot["units_without_districts"] else ""))
        shutil.copyfile(UNITS, OUT / "adoption_units.csv")
    else:
        print(f"  MISSING {UNITS} (src/clean_adoption.py): adoption_units.csv not written")
    # 7. meta.json
    grid_meta = json.loads(GRID_META.read_text()) if GRID_META.exists() else {}
    if not grid_meta:
        print(f"  MISSING {GRID_META}: rooftop grid constants taken from src/india_common.py only")
    grid = {"grid_deg": ic.GRID_DEG, "lon0": ic.LON0, "lat0": ic.LAT0, "id_stride": ic.ID_STRIDE, "tile_deg": ic.TILE_DEG}
    for k, v in grid.items():
        if k in grid_meta and float(grid_meta[k]) != float(v):
            raise SystemExit(f"{GRID_META}: {k} = {grid_meta[k]}, but src/india_common.py says {v}")
    rooftop_grid = {**{k: v for k, v in grid_meta.items() if not isinstance(v, (list, dict))}, **grid,
                    "licence": "ODbL v1.0 (derived from the building footprints)"}
    districts_sha = ic.sha256(ic.DISTRICTS)
    if grid_meta.get("districts_sha256") and grid_meta["districts_sha256"] != districts_sha:
        print(f"  WARNING: the footprint pass used another {ic.DISTRICTS} (SHA-256 {grid_meta['districts_sha256'][:12]}..., "
              f"now {districts_sha[:12]}...): building_bins / rooftop_grid / big_roofs are stale")
        rooftop_grid["stale_districts"] = True
    osm = json.loads(OSM_MANIFEST.read_text()) if OSM_MANIFEST.exists() else {}
    if not osm:
        print(f"  MISSING {OSM_MANIFEST}")
    states = completeness(d, codes)
    meta = {
        "built": ic.today(),
        "built_by": "src/build_app_data.py",
        "states_selected": codes,
        "states": states,
        "states_complete": [v["code"] for v in states.values() if v["complete"]],
        "districts": int(len(d)),
        "official": official,
        "tracker": tracker,
        "adoption_method": adoption_method,
        "reconciliation": reconcile,
        "ranking_units": rank_units,
        "buildings": {"source": "Google-Microsoft Open Buildings, combined by VIDA (Google V3 + Microsoft), source.coop, "
                                "country_iso=IND, read in place", "licence": "ODbL v1.0",
                      "footprint_pass": {k: v for k, v in grid_meta.items() if isinstance(v, (list, dict))}},
        "solar": solar_info,
        "boundaries": {"source": "OpenStreetMap districts (boundary=administrative, admin_level=5) of the 36 states and "
                                 "union territories, Geofabrik India extract", "licence": "ODbL v1.0 (© OpenStreetMap contributors)",
                       "districts_file": {"file": str(ic.DISTRICTS), "sha256": districts_sha},
                       "outline": "DataMeet Census-2011 districts, union (CC BY 4.0): drawing only", **geo},
        "rooftop_grid": rooftop_grid,
        "osm": osm,
    }
    ic.dump_json(meta, OUT / "meta.json", indent=1)
    done = meta["states_complete"]
    print(f"  meta.json: complete states {done or 'none'}; incomplete: "
          + (", ".join(f"{v['code']} ({', '.join([k for k in REQUIRED if v[k] is not True] + [k for k in ('osm_solar', 'farm_patches') if v[k] is None])})"
                      for v in states.values() if not v["complete"]) or "none"))
    for f in ["districts.geojson", "states.geojson", "india.geojson", "district_areas.csv", "solar_resource.csv",
              "adoption_units.csv", "meta.json", "roof_exclusions.csv"]:
        p = OUT / f
        if p.exists():
            print(f"  {p}: {p.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
