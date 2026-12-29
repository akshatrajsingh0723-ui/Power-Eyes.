"""District and state boundaries of India from OpenStreetMap (plan D1), and the national outline drawn on the map.

Source: the Geofabrik India extract (data/raw/osm/india-261215.osm.pbf, ODbL v1.0; checked and cut by src/osm_extract.py).
  states     boundary=administrative + admin_level=4 relations whose ISO3166-2 is IN-<code> for the 36 codes of
             india_common.STATES (exactly one each).
  districts  boundary=administrative + admin_level=5 relations, assigned to the state whose polygon holds their
             representative point; relations outside the 36 states are dropped.
Polygons are assembled by libosmium (src/osm_extract.py). A state or district relation (tagged IN-<code> or
ref:LGD:district) whose rings do not join, because OSM's boundary is being re-mapped or a member way lies outside the
extract, is repaired: its open ends are paired (least total closing length) and each pair is joined along OSM boundary
ways of the same extract (administrative or disputed, admin_level 2 up to the relation's own level, not its own members)
when that path is at most PATH_MAX_RATIO times the straight gap, else by a straight segment. Every repair is written to
the decisions file with its gap lengths.

Overlaps: two kept districts whose intersection exceeds OVERLAP_TOL of the smaller one are resolved so the districts tile
each state without double counting. A hand decision in data/corrections/district_boundary_decisions.csv wins: `drop` (the
relation is not used), `trim` (the district minus every kept district it overlaps) or `keep` (kept despite the overlap),
each with its evidence; otherwise, when exactly one of the pair has an LGD code, the one without is dropped. Any other
overlap stops the script. Gaps: per state, the share of the state polygon not covered by its districts is
reported and flagged above GAP_FLAG.

Outputs
  data/processed/districts.parquet  GeoParquet EPSG:4326: district (india_common.unique_district_keys), name (name:en,
                                    else name, without a trailing "District"), state, state_code, lgd (ref:LGD:district,
                                    "" if none), osm_id, area_km2 (Albers equal-area), geometry (full resolution, valid).
  data/processed/states.parquet     state, state_code, osm_id, geometry.
  data/processed/india_outline.geojson  union of the DataMeet Census-2011 districts (CC BY 4.0, data/raw/boundaries/),
                                    which follow the Survey of India depiction, outer rings only (the union's holes are
                                    slivers between district polygons); used only to draw and dim the map. SHA-256 files
                                    and data/raw/boundaries/manifest.json are written for the four shapefile parts.
  data/corrections/district_boundary_decisions.csv  osm_id, name, state_code, decision, reason: the hand decisions
                                    (drop / trim / keep) are kept as written; the script rewrites the automatic rows
                                    (drop_outside, drop_no_geometry, drop_overlap_lgd, repair).
Usage: python src/build_boundaries.py [--states OD,GA,DL,LA]   (default: all 36 states and union territories)
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import osm_extract as ox  # noqa: E402
from india_common import (DISTRICTS, INDIA_OUTLINE, PROC, RAW, STATE_CODES, STATE_NAME, STATE_SLUG,  # noqa: E402
                          haversine_km, unique_district_keys, update_manifest, write_sha256)

STATES_OUT = PROC / "states.parquet"
DECISIONS = Path("data/corrections/district_boundary_decisions.csv")
DECISION_COLUMNS = ["osm_id", "name", "state_code", "decision", "reason"]
HAND_DECISIONS = ("drop", "keep", "trim")
OVERLAP_TOL = 0.01      # an intersection above 1 % of the smaller district is an overlap to resolve (task rule)
GAP_FLAG = 0.005        # a state with more than 0.5 % of its polygon outside every district is flagged (task rule)
# Assumption: a ring gap is closed along OSM boundary ways when that path is at most this many times the straight
# distance between the two open ends (a longer path is running round some other boundary); else a straight segment.
PATH_MAX_RATIO = 3.0
SEARCH_MARGIN_DEG = 1.0  # boundary ways within this margin of the relation's box are searched for closing paths
DATAMEET_URL = "https://raw.githubusercontent.com/datameet/maps/master/Districts/Census_2011/2011_Dist"
DATAMEET_DIR = RAW / "boundaries"
DATAMEET_PARTS = ("shp", "shx", "dbf", "prj")
TRACKER_DIR = RAW / "adoption" / "solentra"


# ---------------------------------------------------------------- reading the admin cut
def read_admin_cut(path: Path):
    """Relations (tags, members) of the admin group and every way of the cut: node ids, coordinates, `boundary` and
    `level` (the way's own boundary and admin_level tags; for an untagged member way, "member" and the highest level of
    the relations it belongs to)."""
    import osmium
    rels = ox.relation_members(path, ox.is_admin)
    ways = {}
    for w in osmium.FileProcessor(str(path), osmium.osm.NODE | osmium.osm.WAY).with_locations().with_filter(
            osmium.filter.EntityFilter(osmium.osm.WAY)):
        nodes = [(n.ref, n.lon, n.lat) for n in w.nodes if n.location.valid()]
        if len(nodes) < 2:
            continue
        a = np.array(nodes)
        ways[w.id] = {"refs": a[:, 0].astype(np.int64), "xy": a[:, 1:], "boundary": w.tags.get("boundary", ""),
                      "level": w.tags.get("admin_level", "")}
    # an untagged member way of a state or district relation is a boundary way of the highest level it bounds
    for tags, members in rels.values():
        lvl = tags.get("admin_level", "")
        for ty, ref, _ in members:
            w = ways.get(ref) if ty == "w" else None
            if w is not None and not w["boundary"]:
                w["member_level"] = min(w.get("member_level", lvl), lvl, key=int)
    for w in ways.values():
        if not w["boundary"] and "member_level" in w:
            w["boundary"], w["level"] = "member", w.pop("member_level")
    return rels, ways


def member_graph(members: list, ways: dict, roles=("outer", "")) -> dict:
    """Adjacency of the OSM nodes of a relation's member ways (with the given roles): {node id: set of neighbours}."""
    adj = {}
    for ty, ref, role in members:
        if ty != "w" or role not in roles or ref not in ways:
            continue
        r = ways[ref]["refs"]
        for a, b in zip(r[:-1].tolist(), r[1:].tolist()):
            if a != b:
                adj.setdefault(a, set()).add(b)
                adj.setdefault(b, set()).add(a)
    return adj


def open_ends(adj: dict) -> list[int]:
    """Loose ends of a relation's rings: nodes with a single neighbour in its member graph."""
    return sorted(n for n, nb in adj.items() if len(nb) == 1)


def min_matching(cost: np.ndarray) -> list[tuple[int, int]]:
    """Perfect matching of an even number of ends with the least total cost (exact, by dynamic programming)."""
    n = len(cost)

    @lru_cache(maxsize=None)
    def best(mask: int) -> tuple[float, tuple]:
        if mask == (1 << n) - 1:
            return 0.0, ()
        i = next(k for k in range(n) if not mask >> k & 1)
        out = (float("inf"), ())
        for j in range(i + 1, n):
            if not mask >> j & 1:
                c, pairs = best(mask | 1 << i | 1 << j)
                if cost[i, j] + c < out[0]:
                    out = (cost[i, j] + c, ((i, j),) + pairs)
        return out

    return list(best(0)[1])


def close_gaps(rel_level: str, members: list, ways: dict) -> tuple[list, list[dict]]:
    """Closing lines for the loose ends of a relation's outer rings. The ends are paired with the least total closing
    length; with an odd number of ends (a member way running past a junction) one end is left as a loose tail. A pair
    is joined along OSM boundary ways that are not members of the relation (administrative or disputed, admin_level 2
    up to the relation's level) when that path is at most PATH_MAX_RATIO times the straight distance, else straight.
    Returns (lines as coordinate arrays, one record per gap)."""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import dijkstra
    own = {ref for ty, ref, role in members if ty == "w"}
    ends = open_ends(member_graph(members, ways))
    if not ends:
        return [], []
    xy_of = {}
    for ref in own:
        if ref in ways:
            xy_of.update(zip(ways[ref]["refs"].tolist(), map(tuple, ways[ref]["xy"])))
    exy = np.array([xy_of[e] for e in ends])
    x0, y0 = exy.min(0) - SEARCH_MARGIN_DEG
    x1, y1 = exy.max(0) + SEARCH_MARGIN_DEG
    levels = {"", *[str(k) for k in range(2, int(rel_level) + 1)]}
    idx, rows, cols, wts = {}, [], [], []
    for wid, w in ways.items():
        if wid in own or not w["boundary"] or w["level"] not in levels:
            continue
        xy = w["xy"]
        if xy[:, 0].max() < x0 or xy[:, 0].min() > x1 or xy[:, 1].max() < y0 or xy[:, 1].min() > y1:
            continue
        ids = [idx.setdefault(r, len(idx)) for r in w["refs"].tolist()]
        for r, p in zip(w["refs"].tolist(), map(tuple, xy)):
            xy_of.setdefault(r, p)
        d = haversine_km(xy[:-1, 1], xy[:-1, 0], xy[1:, 1], xy[1:, 0]).tolist()
        rows += ids[:-1] + ids[1:]
        cols += ids[1:] + ids[:-1]
        wts += d + d
    n = len(ends)
    straight = np.array([[haversine_km(exy[i, 1], exy[i, 0], exy[j, 1], exy[j, 0]).item() for j in range(n)]
                         for i in range(n)])
    path = np.full((n, n), np.inf)
    have = [i for i, e in enumerate(ends) if e in idx]
    nodes = np.array(list(idx.keys()), dtype=np.int64)
    pred = None
    if len(have) > 1:
        # several ways can share a segment: keep the shortest, not the sum csr_matrix would make of duplicates
        e = pd.DataFrame({"r": rows, "c": cols, "w": np.maximum(wts, 1e-9)}).groupby(["r", "c"])["w"].min()
        g = sp.csr_matrix((e.values, (e.index.get_level_values(0), e.index.get_level_values(1))),
                          shape=(len(idx), len(idx)))
        dist, pred = dijkstra(g, indices=[idx[ends[i]] for i in have], return_predecessors=True)
        for a, i in enumerate(have):
            for j in have:
                path[i, j] = dist[a, idx[ends[j]]]
    use_path = path <= PATH_MAX_RATIO * np.maximum(straight, 1e-6)
    cost = np.where(use_path, path, straight)
    np.fill_diagonal(cost, np.inf)
    if n % 2:  # one loose tail: a dummy end that costs nothing to pair with
        cost = np.pad(cost, ((0, 1), (0, 1)), constant_values=0.0)
        cost[n, n] = np.inf
    lines, gaps = [], []
    for i, j in min_matching(cost):
        if j == n:
            gaps.append({"ends": (ends[i],), "straight_km": 0.0, "closed_km": 0.0, "how": "loose tail left open"})
            continue
        if use_path[i, j]:
            a = have.index(i)
            seq, k = [], idx[ends[j]]
            while k >= 0 and k != idx[ends[i]]:
                seq.append(int(nodes[k]))
                k = pred[a, k]
            seq.append(ends[i])
            lines.append(np.array([xy_of[r] for r in seq[::-1]]))
            how = "along OSM boundary ways"
        else:
            lines.append(np.array([xy_of[ends[i]], xy_of[ends[j]]]))
            how = "straight segment"
        gaps.append({"ends": (ends[i], ends[j]), "straight_km": round(float(straight[i, j]), 2),
                     "closed_km": round(float(cost[i, j]), 2), "how": how})
    return lines, gaps


def noded_polygons(lines: list) -> list:
    """Faces enclosed by a set of lines, noded first (ways that cross or meet mid-way are split there)."""
    import shapely
    from shapely.geometry import LineString
    ls = [LineString(a) for a in lines if len(a) >= 2 and shapely.length(LineString(a)) > 0]
    if not ls:
        return []
    return list(shapely.get_parts(shapely.polygonize(shapely.get_parts(shapely.union_all(ls)))))


def repaired_polygon(rel_level: str, members: list, ways: dict):
    """Polygon of a relation whose rings do not close: member rings plus the closing lines (noded), inner rings
    removed. Returns (geometry or None, gap records)."""
    import shapely
    lines, gaps = close_gaps(rel_level, members, ways)
    outer = [ways[ref]["xy"] for ty, ref, role in members if ty == "w" and role in ("outer", "") and ref in ways]
    inner = [ways[ref]["xy"] for ty, ref, role in members if ty == "w" and role == "inner" and ref in ways]
    polys = noded_polygons(outer + lines)
    if not polys:
        return None, gaps
    g = shapely.union_all(polys)
    holes = noded_polygons(inner)
    if holes:
        g = g.difference(shapely.union_all(holes))
    return ox.polygonal(g), gaps


def repair_reason(rep: dict) -> str:
    """Decision-file text for a repaired relation: every gap with its nodes, length and how it was closed."""
    parts = []
    for g in rep["gaps"]:
        if len(g["ends"]) == 1:
            parts.append(f"loose tail at node {g['ends'][0]} left open")
        elif g["how"] == "straight segment":
            parts.append(f"nodes {g['ends'][0]}-{g['ends'][1]}: {g['straight_km']} km gap closed by a straight segment")
        else:
            parts.append(f"nodes {g['ends'][0]}-{g['ends'][1]}: {g['straight_km']} km gap closed {g['how']} "
                         f"({g['closed_km']} km)")
    gaps = sum(len(g["ends"]) == 2 for g in rep["gaps"])
    miss = f"; member ways not in the extract: {rep['missing_ways']}" if rep["missing_ways"] else ""
    return f"auto: rings do not close in OSM, {gaps} gap{'s' * (gaps != 1)} closed ({'; '.join(parts)}){miss}"


def missing_members(members: list, ways: dict) -> list[int]:
    return [ref for ty, ref, role in members if ty == "w" and ref not in ways]


# ---------------------------------------------------------------- names, decisions, tracker
def display_name(tags: dict) -> str:
    n = (tags.get("name:en") or tags.get("name") or "").strip()
    return re.sub(r"\s+[Dd]istrict$", "", n)


def latin(name: str) -> bool:
    """True when every letter of the name is a Latin letter (diacritics allowed: Zunheboto with an umlaut is Latin)."""
    import unicodedata
    return all(unicodedata.name(c, "").startswith("LATIN") for c in name if c.isalpha())


def read_decisions(path: Path = DECISIONS) -> pd.DataFrame:
    """The hand decisions (drop / trim / keep) of the decisions file; automatic rows are rebuilt each run."""
    if not path.exists():
        return pd.DataFrame(columns=DECISION_COLUMNS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if list(df.columns) != DECISION_COLUMNS:
        raise ValueError(f"{path}: columns must be {DECISION_COLUMNS}, got {list(df.columns)}")
    hand = df[df["decision"].isin(HAND_DECISIONS)].copy()
    problems = [f"osm_id {r.osm_id}: a hand decision needs a reason" for r in hand.itertuples() if not r.reason.strip()]
    problems += [f"osm_id {r.osm_id}: not a whole number" for r in hand.itertuples() if not r.osm_id.isdigit()]
    dup = hand[hand["osm_id"].duplicated(keep=False)]
    if len(dup):
        problems.append(f"one hand decision per relation: {sorted(set(dup['osm_id']))}")
    if problems:
        raise ValueError(f"{path}:\n  " + "\n  ".join(problems))
    hand["osm_id"] = hand["osm_id"].astype("int64")
    return hand.reset_index(drop=True)


def tracker_district_counts(folder: Path = TRACKER_DIR) -> dict:
    """Number of district rows in each saved tracker state page (Solentra, third-party), by state code."""
    out = {}
    for code in STATE_CODES:
        pages = sorted(folder.glob(f"solentra_{STATE_SLUG[code]}_????-??-??.html"))
        if not pages:
            continue
        html = pages[-1].read_text(encoding="utf-8")
        m = re.search(r'<table class="db-table db-dist">(.*?)</table>', html, re.S)
        if m:
            out[code] = len(re.findall(r'<tr><th scope="row">', m.group(1)))
    return out


# ---------------------------------------------------------------- geometry checks
def trim(gdf, ids: set):
    """Remove from each district in ids the area of every other district it intersects (hand decision `trim`)."""
    import shapely
    gdf = gdf.copy()
    others = gdf.geometry.values
    tree = shapely.STRtree(others)
    for k in gdf.index[gdf["osm_id"].isin(ids)]:
        g = gdf.at[k, "geometry"]
        near = [j for j in tree.query(g, predicate="intersects") if j != k]
        if near:
            gdf.at[k, "geometry"] = ox.polygonal(g.difference(shapely.union_all(others[near])))
    return gdf



def overlaps(gdf, tol: float = OVERLAP_TOL) -> pd.DataFrame:
    """Pairs of districts whose intersection exceeds tol of the smaller one (areas in an equal-area projection)."""
    import shapely
    g = gdf.to_crs(ox.INDIA_AEA).geometry.values
    shapely.prepare(g)
    tree = shapely.STRtree(g)
    a, b = tree.query(g, predicate="intersects")
    keep = a < b
    rows = []
    for i, j in zip(a[keep], b[keep]):
        inter = shapely.intersection(g[i], g[j]).area
        if inter <= 0:
            continue
        small = min(g[i].area, g[j].area)
        rows.append({"i": int(i), "j": int(j), "km2": inter / 1e6, "share": inter / small})
    df = pd.DataFrame(rows, columns=["i", "j", "km2", "share"])
    df["over_tol"] = df["share"] > tol
    return df


def gaps_by_state(states, districts) -> pd.DataFrame:
    """Per state: area of the state polygon outside every district of the state, and district area outside the state."""
    import shapely
    st = states.to_crs(ox.INDIA_AEA)
    di = districts.to_crs(ox.INDIA_AEA)
    rows = []
    for code, sg in zip(st["state_code"], st.geometry):
        dg = shapely.union_all(di[di["state_code"] == code].geometry.values)
        gap = sg.difference(dg).area
        out = dg.difference(sg).area
        rows.append({"state_code": code, "state_km2": sg.area / 1e6, "gap_km2": gap / 1e6, "gap_pct": 100 * gap / sg.area,
                     "outside_state_km2": out / 1e6})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- the national outline
def india_outline() -> dict:
    """Union of the DataMeet Census-2011 districts; records SHA-256 of the four shapefile parts and a manifest."""
    import geopandas as gpd
    import shapely
    from datetime import datetime
    for ext in DATAMEET_PARTS:
        p = DATAMEET_DIR / f"2011_Dist.{ext}"
        if not p.exists():
            raise SystemExit(f"{p} not found (download {DATAMEET_URL}.{ext})")
        digest = write_sha256(p)
        update_manifest(DATAMEET_DIR, p.name, {"url": f"{DATAMEET_URL}.{ext}", "bytes": p.stat().st_size,
                                               "sha256": digest, "licence": "CC BY 4.0 (DataMeet)",
                                               "accessed": datetime.fromtimestamp(p.stat().st_mtime).date().isoformat()})
    from shapely.geometry import MultiPolygon, Polygon
    d = gpd.read_file(DATAMEET_DIR / "2011_Dist.shp").to_crs(4326)
    geoms = shapely.make_valid(d.geometry.values)
    u = ox.polygonal(shapely.union_all(geoms))
    # Interior rings of the union are gaps between neighbouring DataMeet district polygons (digitising slivers; 282 of
    # them, 0.003 km2 in all, in the 2011_Dist files of 2026-12-17): the outline keeps only the outer rings.
    parts = list(getattr(u, "geoms", [u]))
    holes = [Polygon(r) for p in parts for r in p.interiors]
    holes_km2 = float(gpd.GeoSeries(holes, crs=4326).to_crs(ox.INDIA_AEA).area.sum() / 1e6) if holes else 0.0
    u = MultiPolygon([Polygon(p.exterior) for p in parts])
    fc = {"type": "FeatureCollection",
          "features": [{"type": "Feature", "properties": {"source": "DataMeet Census-2011 districts (union, outer rings)",
                                                          "licence": "CC BY 4.0", "districts": int(len(d))},
                        "geometry": shapely.geometry.mapping(u)}]}
    INDIA_OUTLINE.parent.mkdir(parents=True, exist_ok=True)
    INDIA_OUTLINE.write_text(json.dumps(fc, separators=(",", ":")), encoding="utf-8")
    return {"districts": int(len(d)), "polygons": len(parts), "holes_removed": len(holes),
            "holes_km2": round(holes_km2, 4),
            "area_km2": round(float(gpd.GeoSeries([u], crs=4326).to_crs(ox.INDIA_AEA).area.iloc[0] / 1e6))}


# ---------------------------------------------------------------- main
def build(states: list[str]) -> None:
    import geopandas as gpd
    import shapely
    t0 = time.time()
    info = ox.check_pbf()
    print(f"{info['file']}: MD5 ok, SHA-256 {info['sha256'][:12]}..., OSM snapshot {info['snapshot']}", flush=True)
    ox.cut(["admin"], src_sha256=info["sha256"])
    path = ox.cut_path("admin")
    st_ = {}
    recs = {r["osm_id"]: r for r in ox.iter_polygons(path, ox.is_admin, ox.ADMIN_TAGS, st_)}
    rels, ways = read_admin_cut(path)
    print(f"admin relations {len(rels)}; assembled {len(recs)} ({st_}); {time.time() - t0:.0f}s", flush=True)
    hand = read_decisions()
    auto = []

    # polygons; repair Indian relations whose rings do not close
    geom, repaired = {}, {}
    for rid, (tags, members) in rels.items():
        if rid in recs and recs[rid]["assembly"] == "libosmium":
            g = ox.polygonal(shapely.from_wkb(recs[rid]["wkb"]))
            if g is not None:
                geom[rid] = g
                continue
        indian = tags.get("ISO3166-2", "").startswith("IN-") or bool(tags.get("ref:LGD:district", "").strip())
        if not indian:
            auto.append({"osm_id": rid, "name": tags.get("name:en") or tags.get("name", ""), "state_code": "",
                         "decision": "drop_no_geometry",
                         "reason": f"auto: rings do not close in the extract (member ways outside it); not an Indian "
                                   f"relation (ISO3166-2={tags.get('ISO3166-2', '') or 'none'}, no ref:LGD:district)"})
            continue
        g, gaps = repaired_polygon(tags.get("admin_level", "5"), members, ways)
        if g is None:
            raise SystemExit(f"relation {rid} ({tags.get('name')}): cannot build a polygon even after closing gaps")
        geom[rid] = g
        miss = missing_members(members, ways)
        repaired[rid] = {"gaps": gaps, "missing_ways": miss}

    # states
    srows = []
    for rid, (tags, _) in rels.items():
        iso = tags.get("ISO3166-2", "")
        if tags.get("admin_level") == "4" and iso.startswith("IN-") and iso[3:] in STATE_CODES and rid in geom:
            srows.append({"state": STATE_NAME[iso[3:]], "state_code": iso[3:], "osm_id": rid, "geometry": geom[rid]})
    sdf = gpd.GeoDataFrame(srows, geometry="geometry", crs=4326)
    dup = sdf["state_code"][sdf["state_code"].duplicated()].tolist()
    miss = sorted(set(STATE_CODES) - set(sdf["state_code"]))
    if dup or miss:
        raise SystemExit(f"state relations: duplicated {dup}, missing {miss}")
    sdf = sdf.set_index("state_code").loc[STATE_CODES].reset_index()[["state", "state_code", "osm_id", "geometry"]]

    # districts -> state by representative point
    drows = []
    for rid, (tags, _) in rels.items():
        if tags.get("admin_level") != "5" or rid not in geom:
            continue
        drows.append({"osm_id": rid, "osm_name": tags.get("name", ""), "name": display_name(tags),
                      "lgd": tags.get("ref:LGD:district", "").strip(), "geometry": geom[rid]})
    ddf = gpd.GeoDataFrame(drows, geometry="geometry", crs=4326)
    rp = shapely.point_on_surface(ddf.geometry.values)
    sg = sdf.geometry.values
    shapely.prepare(sg)
    i, j = shapely.STRtree(sg).query(rp, predicate="within")
    code = np.full(len(ddf), None, dtype=object)
    code[i] = sdf["state_code"].values[j]
    ddf["state_code"] = code
    for r in ddf[ddf["state_code"].isna()].itertuples():
        auto.append({"osm_id": r.osm_id, "name": r.name or r.osm_name, "state_code": "", "decision": "drop_outside",
                     "reason": "auto: representative point outside the 36 state/UT relations"})
    ddf = ddf[ddf["state_code"].notna()].reset_index(drop=True)
    for rid, rep in repaired.items():
        tags = rels[rid][0]
        sc = tags.get("ISO3166-2", "")[3:] if tags.get("admin_level") == "4" else \
            (ddf.loc[ddf["osm_id"] == rid, "state_code"].tolist() or [""])[0]
        auto.append({"osm_id": rid, "name": display_name(tags), "state_code": sc, "decision": "repair",
                     "reason": repair_reason(rep)})

    # hand decisions, then automatic overlap resolution
    hand_drop = set(hand.loc[hand["decision"] == "drop", "osm_id"])
    hand_keep = set(hand.loc[hand["decision"] == "keep", "osm_id"])
    hand_trim = set(hand.loc[hand["decision"] == "trim", "osm_id"])
    unknown = sorted((hand_drop | hand_keep | hand_trim) - set(rels))
    if unknown:
        raise SystemExit(f"{DECISIONS}: relations not in the extract {unknown}")
    ddf = ddf[~ddf["osm_id"].isin(hand_drop)].reset_index(drop=True)
    ddf = trim(ddf, hand_trim)
    ov = overlaps(ddf)
    big = ov[ov["over_tol"]]
    drop_auto, unresolved = {}, []
    for r in big.itertuples():
        a, b = ddf.iloc[r.i], ddf.iloc[r.j]
        if a["osm_id"] in hand_keep or b["osm_id"] in hand_keep:
            continue
        if bool(a["lgd"]) != bool(b["lgd"]):
            loser, winner = (b, a) if a["lgd"] else (a, b)
            drop_auto[loser["osm_id"]] = (loser, winner, r.share)
        else:
            unresolved.append(f"{a['name']} ({a['osm_id']}, LGD {a['lgd'] or '-'}) x {b['name']} ({b['osm_id']}, "
                              f"LGD {b['lgd'] or '-'}): {100 * r.share:.1f} % of the smaller, {r.km2:.1f} km2")
    if unresolved:
        raise SystemExit("overlaps without a decision (add drop/keep rows to " f"{DECISIONS}):\n  " + "\n  ".join(unresolved))
    for oid, (loser, winner, share) in sorted(drop_auto.items()):
        auto.append({"osm_id": oid, "name": loser["name"], "state_code": loser["state_code"],
                     "decision": "drop_overlap_lgd",
                     "reason": f"auto: no ref:LGD:district and {100 * share:.1f} % of it overlaps {winner['name']} "
                               f"(relation {winner['osm_id']}, LGD {winner['lgd']})"})
    ddf = ddf[~ddf["osm_id"].isin(drop_auto)].reset_index(drop=True)
    ov = overlaps(ddf)
    left = ov[ov["over_tol"]]
    for r in left.itertuples():
        a, b = ddf.iloc[r.i], ddf.iloc[r.j]
        if not ({a["osm_id"], b["osm_id"]} & hand_keep):
            raise SystemExit(f"overlap left after decisions: {a['name']} x {b['name']} ({100 * r.share:.1f} %)")
    print(f"overlaps above {OVERLAP_TOL:.0%} after decisions: {len(left)} (all with a hand 'keep'); below tolerance: "
          f"{len(ov) - len(left)} pairs, {ov.loc[~ov['over_tol'], 'km2'].sum():.2f} km2 in all", flush=True)

    # keys, areas, checks
    ddf["state"] = ddf["state_code"].map(STATE_NAME)
    ddf["district"] = unique_district_keys(ddf["name"], ddf["state"])
    lgd = ddf.loc[ddf["lgd"] != "", "lgd"]
    if lgd.duplicated().any():
        raise SystemExit(f"LGD codes used twice: {sorted(set(lgd[lgd.duplicated()]))}")
    ddf["area_km2"] = (ddf.to_crs(ox.INDIA_AEA).area / 1e6).round(3)
    nonlatin = ddf[[not latin(n) for n in ddf["name"]]]
    if len(nonlatin):
        print(f"WARNING names not in Latin script: {nonlatin['name'].tolist()}", flush=True)
    ddf = ddf.sort_values(["state", "district"]).reset_index(drop=True)
    gaps = gaps_by_state(sdf, ddf)

    # write (restricted to --states)
    sel_s = sdf[sdf["state_code"].isin(states)].reset_index(drop=True)
    sel_d = ddf[ddf["state_code"].isin(states)].reset_index(drop=True)
    sel_d["osm_id"] = sel_d["osm_id"].astype("int64")
    sel_s["osm_id"] = sel_s["osm_id"].astype("int64")
    ox.write_gdf(sel_d[["district", "name", "state", "state_code", "lgd", "osm_id", "area_km2", "geometry"]], DISTRICTS)
    ox.write_gdf(sel_s, STATES_OUT)
    rows = pd.concat([hand.assign(osm_id=hand["osm_id"].astype("int64")), pd.DataFrame(auto, columns=DECISION_COLUMNS)],
                     ignore_index=True)
    # a hand decision replaces any automatic drop of the same relation; repair records stay (they describe its geometry)
    rows = rows[~(rows["osm_id"].isin(hand["osm_id"]) & rows["decision"].str.startswith("drop_"))]
    rows["osm_id"] = rows["osm_id"].astype("int64")
    rows = rows.sort_values(["state_code", "decision", "osm_id"]).reset_index(drop=True)
    DECISIONS.parent.mkdir(parents=True, exist_ok=True)
    rows[DECISION_COLUMNS].to_csv(DECISIONS, index=False, lineterminator="\n")
    print(f"wrote {DISTRICTS} ({len(sel_d)} districts), {STATES_OUT} ({len(sel_s)} states), {DECISIONS} "
          f"({len(rows)} rows: {rows['decision'].value_counts().to_dict()}); {time.time() - t0:.0f}s", flush=True)

    # report
    trk = tracker_district_counts()
    tab = sel_s[["state_code", "state"]].merge(
        sel_d.groupby("state_code").agg(districts=("district", "size"), lgd_coded=("lgd", lambda s: int((s != "").sum()))),
        on="state_code", how="left").merge(gaps, on="state_code", how="left")
    tab["tracker"] = tab["state_code"].map(trk)
    tab["flag"] = np.where(tab["gap_pct"] > 100 * GAP_FLAG, "GAP", "")
    pd.set_option("display.width", 200)
    print(tab[["state_code", "state", "districts", "lgd_coded", "tracker", "state_km2", "gap_km2", "gap_pct",
               "outside_state_km2", "flag"]].round(3).to_string(index=False))
    print(f"total: {int(tab['districts'].sum())} districts, {int(tab['lgd_coded'].sum())} with LGD; tracker rows "
          f"{int(tab['tracker'].sum())}", flush=True)
    out = india_outline()
    print(f"india outline: {out} -> {INDIA_OUTLINE}; peak RSS {ox.peak_rss_gb():.2f} GB; {time.time() - t0:.0f}s",
          flush=True)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--states", default=",".join(STATE_CODES), help="ISO codes, comma-separated (default: all 36)")
    a = ap.parse_args(argv)
    states = [s.strip().upper() for s in a.states.split(",") if s.strip()]
    bad = sorted(set(states) - set(STATE_CODES))
    if bad:
        raise SystemExit(f"unknown state codes {bad}")
    build(states)


if __name__ == "__main__":
    main()
