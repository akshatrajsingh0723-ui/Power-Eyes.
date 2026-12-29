"""Land ownership EVIDENCE for the solar farm candidate sites, from OpenStreetMap tags only.  Licence: ODbL v1.0.

There is no open national land-ownership map of India: the states' land-record portals are plot-by-plot lookups. So this
script never infers ownership from land cover or anything else. A site is marked only where OSM mappers tagged an area:
  ownership=private                                   -> "private"
  ownership=public|national|state|municipal|county|government -> "public" (government or public body)
  access=private on an area (landuse/leisure/amenity/man_made) with no ownership tag -> "private" (no public access, the
                                                          usual OSM tagging of private property; shown with its tag)
Everywhere else the site is "not known" (the normal case): check the plots in the state's land records. Private land stays
a candidate; it is only labelled.

Steps
 1. The tagged areas come from data/processed/osm/ownership.parquet (src/osm_extract.py: ways and relations with
    ownership=*, ways and relations with access=private + landuse=*, ways with access=private + leisure/amenity/man_made,
    from the dated Geofabrik extract; no Overpass query).
 2. Each candidate site's exact outline (app/data/farm_outlines.json) is overlaid on those areas in its state's equal-area
    grid projection. An area marks the site only where it reaches into the site by more than the outline's own corner
    rounding (farm_outlines.rounding_shift_m, under 1 m): an area that only touches the outline, or overlaps it by a
    sliver within that rounding (e.g. both follow the same road), is not evidence. The share of the site under each class
    is the site's area inside the union of that class's marking areas (overlapping OSM areas are not counted twice). A
    site without an exact outline is tested at its centre point only (recorded as basis "centre").
 3. Shares are written to SHARE_DECIMALS decimals (as the map shows them); a share above 0 that would round to 0 (a small
    OSM area inside a large site) is written as the smallest step, 10^-SHARE_DECIMALS %, an upper bound of the true share,
    so a site that an OSM area marks never reads 0 % and its evidence is never dropped from the map.
Output: app/data/farm_ownership.csv  patch_id, basis, private_pct, public_pct, evidence (the marking areas: "way/<id>
        <tag> (<name>)", "; "-separated; empty iff both shares are 0)  (+ the OSM snapshot, file hashes and counts in
        app/data/farm_ownership_meta.json)
Usage:  python src/farm_ownership.py [--states OD,GA,...]   (default: the states in farm_outlines.json)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer
from shapely.geometry import Point, Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import farms  # noqa: E402
from farm_outlines import rounding_shift_m  # noqa: E402
from farm_common import OSM, STATE_CODES, file_info, osm_path, parse_states, read_osm_layer, state_dir  # noqa: E402
from process_farm_sites import ID_BASE  # noqa: E402

PUBLIC = {"public", "national", "state", "municipal", "county", "government"}
TAGS = ["osm_type", "osm_id", "name", "ownership", "access", "landuse", "leisure", "amenity", "man_made", "operator"]
APP_DATA = ROOT / "app" / "data"
OUT_CSV = APP_DATA / "farm_ownership.csv"
OUT_META = APP_DATA / "farm_ownership_meta.json"
CAVEAT = "OSM ownership tags are sparse: 'not known' is the normal case and does not mean unowned or government."
SHARE_DECIMALS = 1  # private_pct / public_pct are written to 0.1 % (the map's precision); see share_out()


def share_out(pct: float) -> float:
    """A share for the file: rounded to SHARE_DECIMALS, but never 0 when the share is above 0 (then the smallest step)."""
    if pct <= 0:
        return 0.0
    return max(round(min(pct, 100.0), SHARE_DECIMALS), 10.0 ** -SHARE_DECIMALS)


def tag(tags: dict, key: str) -> str:
    """A tag value as text, stripped; a missing tag, None or a null cell read from Parquet (NaN, pd.NA) is ""."""
    v = tags.get(key)
    return "" if v is None or (not isinstance(v, str) and pd.isna(v)) else str(v).strip()


def classify(tags: dict) -> str | None:
    own = tag(tags, "ownership").lower()
    if own == "private":
        return "private"
    if own in PUBLIC:
        return "public"
    if not own and tag(tags, "access") == "private":
        return "private"
    return None  # other ownership values (e.g. religious, community, individual) are not ownership classes we label


def evidence_tag(tags: dict) -> str:
    return f"ownership={tag(tags, 'ownership')}" if tag(tags, "ownership") else "access=private"


def site_shape(pid: int, outl: dict, patches: pd.DataFrame, fwd: Transformer):
    if str(pid) in outl["outlines"]:
        polys = [Polygon([fwd.transform(lo, la) for la, lo in rings[0]],
                         [[fwd.transform(lo, la) for la, lo in h] for h in rings[1:]]) for rings in outl["outlines"][str(pid)]]
        return shapely.union_all(polys), "outline"
    r = patches.loc[pid]
    return Point(fwd.transform(r.lon, r.lat)), "centre"


def mark_site(site, basis: str, cands: list, shift_m: float) -> tuple[dict, list[str]]:
    """Shares of a site (projected) under each class, and the evidence texts of the areas that mark it.
    cands: (class, projected area geometry, evidence text) of the areas whose box meets the site. For an outline, an area
    marks the site only where it overlaps the site less shift_m (its corner rounding); for a centre point, where it
    contains or touches the point. A class's share is the site's area inside the union of its marking areas."""
    marking, ev = {"private": [], "public": []}, []
    core = site.buffer(-shift_m) if basis == "outline" and cands else None
    for cls, g, text in cands:
        if (core.intersection(g).area <= 0) if basis == "outline" else not g.intersects(site):
            continue
        marking[cls].append(g)
        ev.append(text)
    share = {k: (100.0 if basis == "centre" else 100 * site.intersection(shapely.union_all(v)).area / site.area)
             if v else 0.0 for k, v in marking.items()}
    return share, sorted(set(ev))


def main() -> None:
    ap = argparse.ArgumentParser(description="OSM ownership evidence for the farm candidate sites")
    ap.add_argument("--states", default=None, help="ISO codes, comma-separated (default: the states in farm_outlines.json)")
    a = ap.parse_args()
    outl = json.loads((APP_DATA / "farm_outlines.json").read_text(encoding="utf-8"))
    codes = outl.get("states") or STATE_CODES
    if a.states:
        codes = [c for c in parse_states(a.states) if c in codes]
    patches = farms.load_farm_data()["patches"].set_index("patch_id")
    targets = sorted(int(k) for k in [*outl["outlines"], *outl["without_outline"]])
    targets = [t for t in targets if STATE_CODES[t // ID_BASE - 1] in codes]
    areas = read_osm_layer("ownership", columns=TAGS)
    n_read = len(areas)
    areas["cls"] = [classify(r) for r in areas[[c for c in TAGS if c in areas]].to_dict("records")]
    areas = areas[areas["cls"].notna()].reset_index(drop=True)
    tree = shapely.STRtree(areas.geometry.values)  # lon/lat index; exact overlay below in each state's projection
    rows = []
    for code in codes:
        ids = [t for t in targets if STATE_CODES[t // ID_BASE - 1] == code]
        if not ids:
            continue
        crs = json.loads((state_dir(code) / "stats.json").read_text())["grid"]["crs"]
        fwd = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        to_xy = lambda c: np.column_stack(fwd.transform(c[:, 0], c[:, 1]))  # noqa: E731
        for pid in ids:
            site, basis = site_shape(pid, outl, patches, fwd)
            site_ll = shapely.transform(site, lambda c: np.column_stack(inv.transform(c[:, 0], c[:, 1])))
            cands = []
            for j in tree.query(site_ll, predicate="intersects"):
                rec = areas.iloc[j]
                name = rec["name"] if "name" in rec and isinstance(rec["name"], str) else ""
                cands.append((rec["cls"], shapely.transform(rec.geometry, to_xy),
                              f"{rec['osm_type']}/{rec['osm_id']} {evidence_tag(rec)}" + (f" ({name})" if name else "")))
            share, ev = mark_site(site, basis, cands, rounding_shift_m(fwd, site_ll.bounds) if cands else 0.0)
            rows.append({"patch_id": pid, "basis": basis, "private_pct": share_out(share["private"]),
                         "public_pct": share_out(share["public"]), "evidence": "; ".join(ev)})
    df = pd.DataFrame(rows, columns=["patch_id", "basis", "private_pct", "public_pct", "evidence"])
    df.to_csv(OUT_CSV, index=False, lineterminator="\n")  # same bytes on every OS
    man = json.loads((OSM / "manifest.json").read_text(encoding="utf-8")) if (OSM / "manifest.json").exists() else {}
    ext = man.get("extract", {})
    meta = {"built_by": "src/farm_ownership.py", "states": codes,
            "snapshot": ext.get("file", "india-261215.osm.pbf"), "sha256": ext.get("sha256"),
            "osm_base": man.get("snapshot"), "layer": file_info(osm_path("ownership")) | {"rows": int(n_read)},
            "licence": "ODbL v1.0, © OpenStreetMap contributors",
            "filter": ("ways and relations with ownership=*; ways and relations with access=private + landuse=*; ways with "
                       "access=private + leisure, amenity or man_made (src/osm_extract.py is_ownership)"),
            "classes": {"private": "ownership=private, or access=private on an area without an ownership tag",
                        "public": f"ownership in {sorted(PUBLIC)}"},
            "overlay": ("share = site area inside the union of the class's areas; an area counts only where it reaches "
                        "into the site by more than the outline's corner rounding (under 1 m)"),
            "share_decimals": SHARE_DECIMALS,
            "share_floor": (f"a share above 0 that would round to 0 is written as {10.0 ** -SHARE_DECIMALS:g} % "
                            "(an upper bound), so a marked site never reads 0 %"),
            "osm_areas_used": {"private": int((areas["cls"] == "private").sum()), "public": int((areas["cls"] == "public").sum())},
            "sites": int(len(df)), "sites_private": int((df["private_pct"] > 0).sum()),
            "sites_public": int((df["public_pct"] > 0).sum()),
            "sites_by_basis": {k: int(v) for k, v in df["basis"].value_counts().items()},
            "caveat": CAVEAT}
    OUT_META.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("snapshot", "osm_base", "osm_areas_used", "sites", "sites_private", "sites_public")}))


if __name__ == "__main__":
    main()
