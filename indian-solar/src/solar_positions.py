"""Where each OSM solar feature really is: outline-based points, plant sites, and hand corrections.

Input: data/processed/osm/solar.parquet (src/osm_extract.py, from the dated Geofabrik extract). For a feature with a closed
outline, its point is a point always inside that outline (shapely representative_point); a feature without one (a node,
an open way) keeps its node position or the middle of its bounding box. This module groups the polygons of one plant
into a site, applies the hand corrections in data/corrections/solar_corrections.csv (checked by a person on imagery; see
docs/validation/LABELLING_GUIDE.md), and gives every feature the district and state its (corrected) point lies in.
Features outside every district are dropped (and counted). Used by build_app_data.py; can also be run alone to refresh
app/data/osm_solar.csv and app/data/osm_solar_geom.geojson without rebuilding the rest of app/data.

The output is deterministic: rows sorted by (osm_type, osm_id), coordinates rounded, no timestamps.

Usage: python src/solar_positions.py [--states OD,GA,...]   (default: all 36 states and union territories)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import wkt as shp_wkt
from shapely.geometry import mapping, shape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from india_common import STATE_CODES  # noqa: E402
from osm_extract import INDIA_AEA, INDIA_BOUNDS, MANIFEST  # noqa: E402

SOLAR = ROOT / "data" / "processed" / "osm" / "solar.parquet"
CORRECTIONS = ROOT / "data" / "corrections" / "solar_corrections.csv"
CORR_COLUMNS = ["osm_type", "osm_id", "action", "kind", "name", "lat", "lon", "wkt",
                "checker", "imagery", "imagery_date", "reason", "notes"]
ACTIONS = ("move", "outline", "hide", "add")
KINDS = ("plant", "rooftop", "other")
OSM_COLUMNS = ["osm_type", "osm_id", "lat", "lon", "kind", "power", "location", "output_power", "name"]
# The national extent (lon 68-98 E, lat 6-38 N): a corrected point outside it is a typing mistake (lat/lon swapped, etc.).
LAT_RANGE, LON_RANGE = (INDIA_BOUNDS[1], INDIA_BOUNDS[3]), (INDIA_BOUNDS[0], INDIA_BOUNDS[2])
SITE_GAP_M = 150  # plant polygons closer than this belong to one site (one plant mapped as several polygons)
TO_M = INDIA_AEA


def read_corrections(path: Path = CORRECTIONS) -> pd.DataFrame:
    """The hand-correction table, checked. Every row needs an action, a checker (human initials) and a reason."""
    if not Path(path).exists():
        return pd.DataFrame(columns=CORR_COLUMNS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df.columns = [c.strip() for c in df.columns]
    if list(df.columns) != CORR_COLUMNS:
        raise ValueError(f"{path}: columns must be exactly {CORR_COLUMNS}, got {list(df.columns)}")
    df = df.apply(lambda c: c.str.strip())
    problems = []
    for i, r in df.iterrows():
        where = f"row {i + 2} ({r['osm_type']}/{r['osm_id']})"
        if r["action"] not in ACTIONS:
            problems.append(f"{where}: action must be one of {ACTIONS}")
        if not r["checker"]:
            problems.append(f"{where}: checker (the initials of the person who looked) is required")
        if not r["reason"]:
            problems.append(f"{where}: reason is required")
        if r["osm_type"] not in ("node", "way", "relation", "manual"):
            problems.append(f"{where}: osm_type must be node, way, relation or manual")
        if not r["osm_id"].lstrip("-").isdigit():
            problems.append(f"{where}: osm_id must be a whole number")
        if r["action"] in ("move", "add"):
            try:
                lat, lon = float(r["lat"]), float(r["lon"])
                if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
                    problems.append(f"{where}: {lat}, {lon} is outside India (lat and lon swapped?)")
            except ValueError:
                problems.append(f"{where}: lat and lon are required numbers for {r['action']}")
        if r["action"] == "outline":
            try:
                g = shp_wkt.loads(r["wkt"])
                if g.geom_type not in ("Polygon", "MultiPolygon") or not g.is_valid:
                    problems.append(f"{where}: wkt must be a valid POLYGON or MULTIPOLYGON")
            except Exception:  # noqa: BLE001 - any parse failure is a data error to report
                problems.append(f"{where}: wkt does not parse")
        if r["action"] == "add":
            if r["osm_type"] != "manual":
                problems.append(f"{where}: an added feature has osm_type 'manual'")
            if r["kind"] not in KINDS:
                problems.append(f"{where}: kind must be one of {KINDS}")
        if r["action"] != "add" and r["osm_type"] == "manual":
            problems.append(f"{where}: only 'add' can use osm_type 'manual'")
    dup = df[df.duplicated(["osm_type", "osm_id"], keep=False)]
    if len(dup):
        problems.append(f"one row per feature: duplicated {sorted(set(dup['osm_type'] + '/' + dup['osm_id']))}")
    if problems:
        raise ValueError(f"{path}:\n  " + "\n  ".join(problems))
    return df.sort_values(["osm_type", "osm_id"], key=lambda s: s if s.name == "osm_type" else s.astype(int))


def load_solar(path: Path = SOLAR) -> tuple[pd.DataFrame, dict]:
    """The OSM solar table (osm_type, osm_id, lat, lon, kind, power, location, output_power, name) and the outlines
    {(osm_type, osm_id): GeoJSON Feature with rep_lat, rep_lon, area_m2} from data/processed/osm/solar.parquet."""
    if not Path(path).exists():
        raise SystemExit(f"{path} not found: run python src/osm_extract.py first")
    g = gpd.read_parquet(path)
    osm = pd.DataFrame(g[OSM_COLUMNS]).fillna({c: "" for c in ("power", "location", "output_power", "name")})
    outlines = {}
    for r in g[g.geometry.notna() & ~g.geometry.is_empty].itertuples():
        outlines[(r.osm_type, int(r.osm_id))] = {
            "type": "Feature", "geometry": mapping(r.geometry),
            "properties": {"osm_type": r.osm_type, "osm_id": int(r.osm_id), "rep_lat": float(r.lat),
                           "rep_lon": float(r.lon), "area_m2": float(r.area_m2)}}
    return osm, outlines


def _area_m2(g) -> float:
    return float(gpd.GeoSeries([g], crs=4326).to_crs(TO_M).area.iloc[0])


def number_sites(osm: pd.DataFrame) -> pd.Series:
    """Site ids 1..N, numbered by the first member (sorted by osm_type, osm_id), so the ids are stable and readable."""
    first = osm.dropna(subset=["site_id"]).sort_values(["osm_type", "osm_id"]).groupby("site_id").head(1)
    renum = {old: new + 1 for new, old in enumerate(first["site_id"])}
    return osm["site_id"].map(renum).astype("Int64")


def apply(osm: pd.DataFrame, outlines: dict, corr: pd.DataFrame) -> tuple[pd.DataFrame, list]:
    """osm: the OSM solar table (osm_type, osm_id, lat, lon, kind, ...).
    Returns the table with lat/lon moved inside each outline, plus area_m2, pos_src and site_id columns, and the list of
    outline features to draw (GeoJSON Feature dicts)."""
    osm = osm.copy()
    osm["osm_id"] = osm["osm_id"].astype("int64")
    osm["lat"], osm["lon"] = osm["lat"].astype(float), osm["lon"].astype(float)
    osm["pos_src"] = "osm_bbox_centre"
    osm["area_m2"] = float("nan")
    geoms = {}
    for i, r in osm.iterrows():
        f = outlines.get((r["osm_type"], int(r["osm_id"])))
        if f is None:
            continue
        p = f["properties"]
        osm.at[i, "lat"], osm.at[i, "lon"] = p["rep_lat"], p["rep_lon"]
        osm.at[i, "area_m2"] = p["area_m2"]
        osm.at[i, "pos_src"] = "osm_outline"
        geoms[i] = shape(f["geometry"])

    hidden = set()
    for _, c in corr.iterrows():
        key = (c["osm_type"], int(c["osm_id"]))
        if c["action"] == "add":
            row = {col: "" for col in osm.columns}
            row.update(osm_type="manual", osm_id=int(c["osm_id"]), lat=float(c["lat"]), lon=float(c["lon"]),
                       kind=c["kind"], power="plant" if c["kind"] == "plant" else "generator", name=c["name"],
                       area_m2=float("nan"), pos_src="hand")
            osm = pd.concat([osm, pd.DataFrame([row])], ignore_index=True)
            continue
        hit = osm.index[(osm["osm_type"] == key[0]) & (osm["osm_id"] == key[1])]
        if not len(hit):
            raise ValueError(f"{CORRECTIONS.name}: {key[0]}/{key[1]} is not in the OSM snapshot")
        i = hit[0]
        if c["action"] == "hide":
            hidden.add(i)
        elif c["action"] == "move":
            osm.at[i, "lat"], osm.at[i, "lon"] = float(c["lat"]), float(c["lon"])
            osm.at[i, "pos_src"] = "hand"
        elif c["action"] == "outline":
            g = shp_wkt.loads(c["wkt"])
            geoms[i] = g
            rp = g.representative_point()
            osm.at[i, "lat"], osm.at[i, "lon"] = rp.y, rp.x
            osm.at[i, "area_m2"] = _area_m2(g)
            osm.at[i, "pos_src"] = "hand"
        if c["name"]:
            osm.at[i, "name"] = c["name"]
    osm = osm.drop(index=sorted(hidden))
    geoms = {i: g for i, g in geoms.items() if i not in hidden}

    # Plant sites: plant outlines (or points) closer than SITE_GAP_M to each other are one site.
    plants = osm[osm["kind"] == "plant"]
    shapes = gpd.GeoSeries([geoms.get(i, shapely.Point(r["lon"], r["lat"])) for i, r in plants.iterrows()],
                           index=plants.index, crs=4326).to_crs(TO_M)
    arr = shapes.values
    tree = shapely.STRtree(arr)
    pos = {k: n for n, k in enumerate(shapes.index)}
    site = {}
    for j, i in enumerate(plants.sort_values(["osm_type", "osm_id"]).index):
        if i in site:
            continue
        site[i] = j
        stack = [i]
        while stack:
            k = stack.pop()
            cand = tree.query(arr[pos[k]], predicate="dwithin", distance=SITE_GAP_M)
            for n in cand[shapely.distance(arr[cand], arr[pos[k]]) < SITE_GAP_M]:
                m = shapes.index[n]
                if m not in site:
                    site[m] = j
                    stack.append(m)
    osm["site_id"] = pd.Series(site, dtype="Int64").reindex(osm.index)
    osm["site_id"] = number_sites(osm)

    osm["lat"] = osm["lat"].astype(float).round(7)
    osm["lon"] = osm["lon"].astype(float).round(7)
    osm["area_m2"] = osm["area_m2"].astype(float).round(1)
    osm = osm.sort_values(["osm_type", "osm_id"]).reset_index(drop=True)
    hand_outline = {(c["osm_type"], int(c["osm_id"])): c["wkt"] for _, c in corr.iterrows() if c["action"] == "outline"}
    feats = []
    for r in osm.itertuples():
        g = None
        if r.pos_src in ("osm_outline", "hand") and r.osm_type != "manual":
            key = (r.osm_type, int(r.osm_id))
            if key in hand_outline:
                g = shp_wkt.loads(hand_outline[key])
            elif key in outlines:
                g = shape(outlines[key]["geometry"])
        if g is None:
            continue
        feats.append({"type": "Feature",
                      "properties": {"osm_type": r.osm_type, "osm_id": int(r.osm_id), "kind": r.kind},
                      "geometry": mapping(shapely.set_precision(g, 1e-6))})
    return osm, feats


def locate(out: pd.DataFrame) -> pd.DataFrame:
    """district (key of data/processed/districts.parquet), state and state_code of each row's point."""
    from india_common import load_districts
    dist = load_districts(["district", "state", "state_code", "geometry"])
    pts = gpd.GeoDataFrame(out, geometry=gpd.points_from_xy(out["lon"], out["lat"]), crs=4326)
    j = gpd.sjoin(pts, dist, how="left", predicate="within")
    j = j[~j.index.duplicated(keep="first")]  # a point on a shared border: the first district in file order
    return pd.DataFrame(j.drop(columns=["geometry", "index_right"]))


def build(out_dir: str = "app/data", states: list[str] | None = None) -> tuple[pd.DataFrame, dict]:
    """Write <out_dir>/osm_solar.csv (one row per feature, district and state by point-in-polygon on the corrected
    point; features outside every district dropped) and <out_dir>/osm_solar_geom.geojson (outlines to draw).
    Paths are relative to the project root. Returns the table and counts."""
    os.chdir(ROOT)
    osm, outlines = load_solar()
    out, feats = apply(osm, outlines, read_corrections())
    out = locate(out)
    counts = {"features": int(len(out)), "outside_districts": int(out["district"].isna().sum())}
    out = out[out["district"].notna()]
    if states:
        counts["other_states"] = int((~out["state_code"].isin(states)).sum())
        out = out[out["state_code"].isin(states)]
    out = out.reset_index(drop=True)
    out["site_id"] = number_sites(out)
    out = out.drop(columns="state_code")
    state_of = dict(zip(zip(out["osm_type"], out["osm_id"]), out["state"]))
    feats = [{**f, "properties": {**f["properties"], "state": state_of[k]}} for f in feats
             if (k := (f["properties"]["osm_type"], f["properties"]["osm_id"])) in state_of]
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out.to_csv(f"{out_dir}/osm_solar.csv", index=False, lineterminator="\n")
    with open(f"{out_dir}/osm_solar_geom.geojson", "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, separators=(",", ":"))
    counts.update(written=int(len(out)), outlines=len(feats))
    return out, counts


def provenance() -> dict:
    """What to record in app/data/meta.json -> osm_solar about the source, the outlines and the hand corrections."""
    man = json.loads((ROOT / MANIFEST).read_text()) if (ROOT / MANIFEST).exists() else {}
    ext = man.get("extract", {})
    corr = read_corrections()
    return {"source": ext.get("file"), "source_url": ext.get("url"), "source_sha256": ext.get("sha256"),
            "osm_snapshot": man.get("snapshot"), "licence": ext.get("licence"),
            "position": "a point inside each feature's own OSM outline (shapely representative_point); the node, or "
                        "the middle of the bounding box, where OSM has no closed outline",
            "hand_corrections": int(len(corr)),
            "corrections_file": "data/corrections/solar_corrections.csv"}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--states", default=",".join(STATE_CODES), help="ISO codes, comma-separated (default: all 36)")
    a = ap.parse_args(argv)
    states = [s.strip().upper() for s in a.states.split(",") if s.strip()]
    if set(states) - set(STATE_CODES):
        raise SystemExit(f"unknown state codes {sorted(set(states) - set(STATE_CODES))}")
    out, counts = build(states=None if sorted(states) == sorted(STATE_CODES) else states)
    print(f"{counts}; {out['pos_src'].value_counts().to_dict()}, {out['site_id'].nunique()} plant sites -> "
          f"app/data/osm_solar.csv, app/data/osm_solar_geom.geojson")
    tab = out.groupby("state").agg(features=("osm_id", "size"), plants=("kind", lambda s: int((s == "plant").sum())),
                                   rooftop=("kind", lambda s: int((s == "rooftop").sum())),
                                   other=("kind", lambda s: int((s == "other").sum())),
                                   sites=("site_id", "nunique"))
    print(tab.to_string())


if __name__ == "__main__":
    main()
