"""Every OpenStreetMap layer of the India Solar Map, from one dated Geofabrik extract (plan D4).  Licence: ODbL v1.0.

Input: data/raw/osm/india-261215.osm.pbf from https://download.geofabrik.de/asia/india/ (OSM data up to the replication
timestamp in the file header, recorded everywhere as the OSM snapshot time). Its MD5 is checked against the .md5 file
Geofabrik publishes next to it, and its SHA-256 is recorded (.sha256 file). Overpass is not used for bulk data: its usage
policy forbids mass downloads.

Steps
 1. check_pbf(): MD5 against Geofabrik's .md5, SHA-256, snapshot time from the header.
 2. cut(): for each group (admin, power, protected, water, ownership), one pass over the extract with a tag filter
    writes the matching objects, with every way and node they reference, to a small extract
    data/processed/osm/work/<group>.osm.pbf (pyosmium BackReferenceWriter; groups one at a time, about 2 GB each).
    Polygons are then assembled from these small files, so the node locations of all of India are never held in memory.
    The admin group (used by build_boundaries.py) also carries the administrative and disputed boundary ways of
    admin_level 2-5, used only to close gaps in broken state or district rings.
 3. Polygons come from libosmium's multipolygon assembler (closed ways, and relations of type multipolygon or boundary).
    A matching relation the assembler cannot build (another relation type, or broken rings) is rebuilt as the Overpass
    scripts this module replaces did (src/fetch_osm_*.py at commit edd05b6): rings polygonized from its outer (or
    unlabelled) member ways, minus the rings of its inner ones.
 4. Each layer keeps only the features in the 36 states/UTs (data/processed/states.parquet, from build_boundaries.py):
    points inside a state polygon, lines and polygons that intersect one. Solar, substations and places get the
    `district` (key of data/processed/districts.parquet), `state` and `state_code` of the district or state polygon their
    point lies in (district empty where the point is in a state but outside every kept district).

Layers (GeoParquet, EPSG:4326, data/processed/osm/), with the tag filters of the replaced Overpass scripts:
  solar.parquet        power=generator + generator:source=solar, power=plant + plant:source=solar (nodes, ways,
                       relations). One row per feature: osm_type, osm_id, lat, lon (a point inside its outline, shapely
                       representative_point; the node position, or the middle of the bounding box like Overpass
                       "out center", where there is no closed outline), pos ("outline" / "centre"), kind (plant =
                       power=plant; rooftop = location roof|rooftop; other), power, location, output_power, name,
                       area_m2 (outline, equal-area), geometry (outline or empty).
  substations.parquet  power=substation (nodes, ways, relations); point = the node, or the middle of the bounding box;
                       kv = highest tagged voltage in kV (parse_kv; missing when the tag gives none above 0), voltage,
                       substation, name, operator.
  lines.parquet        power=line ways (LineString): osm_id, kv, voltage, minx/miny/maxx/maxy; ordered by 1-degree tile.
  protected.parquet    boundary=protected_area, leisure=nature_reserve polygons, with their protection tags.
  water.parquet        natural=water, landuse=reservoir polygons (natural, water, landuse, intermittent, seasonal), sorted
                       by 1-degree tile, with minx/miny/maxx/maxy columns so a state's box can be read with a pyarrow
                       filter (read_box()).
  places.parquet       place=city/town/suburb/village/hamlet/neighbourhood nodes with a name: name, name_en, alt_names
                       (names in the scheduled Indian languages, alt_name, old_name; ";"-separated), place, lat, lon.
  ownership.parquet    the filter of src/farm_ownership.py: ways and relations with ownership=*, ways and relations with
                       access=private + landuse=*, ways with access=private + leisure/amenity/man_made.
  manifest.json        extract name, URL, SHA-256, MD5, snapshot time, counts per layer, run date and runtimes.

IMPORTANT: OSM is volunteer-mapped and incomplete. A roof without OSM solar is not a roof without panels, a patch with no
substation nearby in OSM may still be near one, and land outside every OSM protected area may still be protected.

Usage: python src/osm_extract.py [--states OD,GA,...] [--layers solar,substations,...] [--force]
       (--states keeps only those states' features in the layers written; default: all 36 states and union territories)
"""
from __future__ import annotations

import argparse
import json
import re
import resource
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from india_common import (PROC, RAW, STATE_CODES, STATE_NAME, UA, dump_json, sha256, state_aea,  # noqa: E402
                          today)

PBF_NAME = "india-261215.osm.pbf"
PBF_URL = f"https://download.geofabrik.de/asia/india/{PBF_NAME}"
PBF = RAW / "osm" / PBF_NAME
OSM_DIR = PROC / "osm"
WORK = OSM_DIR / "work"
MANIFEST = OSM_DIR / "manifest.json"
STATES_FILE = PROC / "states.parquet"
DISTRICTS_FILE = PROC / "districts.parquet"
LICENCE = "ODbL v1.0, (c) OpenStreetMap contributors"
# The national grid's extent (india_common: India with its islands lies within 68-98 E and 6-38 N).
INDIA_BOUNDS = (68.0, 6.0, 98.0, 38.0)
# Albers equal-area over that extent: areas (m2) are exact in any equal-area projection.
INDIA_AEA = state_aea(INDIA_BOUNDS)
LAYERS = ["substations", "lines", "protected", "water", "solar", "ownership", "places"]

# ---------------------------------------------------------------- tag filters (the replaced Overpass queries)
PLACE_KINDS = ("city", "town", "suburb", "village", "hamlet", "neighbourhood")
# name:<code> keys read as alternative place names: the 22 languages of the Eighth Schedule (Konkani as kok and gom).
INDIAN_LANGS = ("as", "bn", "brx", "doi", "gu", "hi", "kn", "ks", "kok", "gom", "mai", "ml", "mni", "mr", "ne", "or",
                "pa", "sa", "sat", "sd", "ta", "te", "ur")
ALT_NAME_KEYS = tuple(f"name:{c}" for c in INDIAN_LANGS) + ("alt_name", "old_name")
SOLAR_TAGS = ["power", "location", "generator:output:electricity", "plant:output:electricity", "name"]
SUBSTATION_TAGS = ["voltage", "substation", "name", "operator"]
PROTECTED_TAGS = ["name", "boundary", "leisure", "protect_class", "protection_title", "protected_area", "designation",
                  "operator"]
WATER_TAGS = ["name", "natural", "water", "landuse", "intermittent", "seasonal"]
OWNERSHIP_TAGS = ["name", "ownership", "access", "landuse", "leisure", "amenity", "man_made", "operator"]
ADMIN_TAGS = ["name", "name:en", "admin_level", "boundary", "ISO3166-2", "ref:LGD:district", "wikidata", "type"]
TYPE_NAME = {"n": "node", "w": "way", "r": "relation"}


def is_solar(ty: str, t) -> bool:
    return ((t.get("power") == "generator" and t.get("generator:source") == "solar")
            or (t.get("power") == "plant" and t.get("plant:source") == "solar"))


def is_substation(ty: str, t) -> bool:
    return t.get("power") == "substation"


def is_line(ty: str, t) -> bool:
    return ty == "w" and t.get("power") == "line"


def is_power(ty: str, t) -> bool:
    return is_solar(ty, t) or is_substation(ty, t) or is_line(ty, t)


def is_protected(ty: str, t) -> bool:
    return t.get("boundary") == "protected_area" or t.get("leisure") == "nature_reserve"


def is_water(ty: str, t) -> bool:
    return t.get("natural") == "water" or t.get("landuse") == "reservoir"


def is_ownership(ty: str, t) -> bool:
    """src/farm_ownership.py's query: way/relation[ownership]; way/relation[access=private][landuse];
    way[access=private][leisure|amenity|man_made]."""
    if ty == "n":
        return False
    if "ownership" in t:
        return True
    if t.get("access") != "private":
        return False
    if "landuse" in t:
        return True
    return ty == "w" and any(k in t for k in ("leisure", "amenity", "man_made"))


def is_admin(ty: str, t) -> bool:
    """States (admin_level=4) and districts (admin_level=5): boundary=administrative relations."""
    return ty == "r" and t.get("boundary") == "administrative" and t.get("admin_level") in ("4", "5")


def is_place(ty: str, t) -> bool:
    return ty == "n" and t.get("place") in PLACE_KINDS and "name" in t


def is_boundary_way(ty: str, t) -> bool:
    """Administrative or disputed boundary ways of national to district level (admin_level 2-5 or untagged level).
    build_boundaries.py uses them only to close gaps in a state or district relation whose rings do not join."""
    return (ty == "w" and t.get("boundary") in ("administrative", "disputed")
            and t.get("admin_level", "") in ("", "2", "3", "4", "5"))


def in_admin_group(ty: str, t) -> bool:
    return is_admin(ty, t) or is_boundary_way(ty, t)


GROUPS = {"admin": in_admin_group, "power": is_power, "protected": is_protected, "water": is_water,
          "ownership": is_ownership}
# C++ prefilter of each group's pass (a KeyFilter: only objects carrying one of these keys reach Python)
GROUP_KEYS = {"admin": ("boundary",), "power": ("power",), "protected": ("boundary", "leisure"),
              "water": ("natural", "landuse"), "ownership": ("ownership", "access")}


def kind_of(t) -> str:
    """plant = power=plant; rooftop = generator with location roof|rooftop; other = any other generator (the rule of
    the replaced src/fetch_osm_solar.py)."""
    if t.get("power") == "plant":
        return "plant"
    return "rooftop" if str(t.get("location", "")).lower() in ("roof", "rooftop") else "other"


# A number in an OSM voltage tag, with its unit if the mapper wrote one ("33 kV", "433V"). Anything between numbers
# (";" as OSM documents, or ",", "/", ":", "-" as some mappers write) separates values.
VOLTAGE_VALUE = re.compile(r"(\d+(?:\.\d+)?)\s*(kv|v)?", re.IGNORECASE)
# A value without a unit below this many volts is read as kV when no value of the same tag is at or above it ("33",
# "220": some mappers write kV); in a tag that also lists volts it stays volts ("11000;433" = 11 kV and 433 V).
KV_WRITTEN_BELOW = 1000.0


def voltages_v(voltage) -> list[float]:
    """Every value of an OSM voltage tag in volts. OSM records volts ("220000;132000;33000"); a value with a kV unit is
    kV; a value without a unit is read as kV only when the whole tag has no value of KV_WRITTEN_BELOW or more."""
    vals = [(float(m.group(1)), (m.group(2) or "").lower()) for m in VOLTAGE_VALUE.finditer(str(voltage or ""))]
    in_volts = any(u == "v" or (not u and v >= KV_WRITTEN_BELOW) for v, u in vals)
    return [v * 1000 if u == "kv" or (not u and not in_volts) else v for v, u in vals]


def parse_kv(voltage) -> float | None:
    """Highest voltage in kV from an OSM voltage tag (voltages_v), or None when the tag has no voltage above 0: empty,
    "unknown", or "0" (e.g. the HVDC earth electrode "Chandrapur Electrode site", way 413377364: voltage=0, frequency=0),
    so an unusable tag is missing (NaN in the layers), never 0 kV."""
    v = [x for x in voltages_v(voltage) if x > 0]
    return max(v) / 1000 if v else None


def is_zero_voltage(voltage) -> bool:
    """True when the tag gives voltages and every one is 0 (an HVDC earth electrode station: no grid voltage)."""
    v = voltages_v(voltage)
    return bool(v) and max(v) == 0


def alt_names(t) -> str:
    """Alternative names of a place: name:<Indian language>, alt_name and old_name (OSM ';' lists split), without the
    main and English names, unique, in key order, joined with ';'."""
    main = {str(t.get("name", "")).strip(), str(t.get("name:en", "")).strip()}
    out = []
    for k in ALT_NAME_KEYS:
        for v in str(t.get(k, "") or "").split(";"):
            v = v.strip()
            if v and v not in main and v not in out:
                out.append(v)
    return ";".join(out)


def tag_dict(t, keys) -> dict:
    return {k: str(t.get(k, "") or "") for k in keys}


# ---------------------------------------------------------------- the extract
def peak_rss_gb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e9 if sys.platform == "darwin" else r / 1e6


def snapshot_time(path: Path = PBF) -> str:
    """OSM data time of the extract (osmosis_replication_timestamp in the PBF header)."""
    import osmium
    ts = osmium.io.Reader(str(path), osmium.osm.NOTHING).header().get("osmosis_replication_timestamp")
    if not ts:
        raise SystemExit(f"{path}: no osmosis_replication_timestamp in the header")
    return ts


def check_pbf(path: Path = PBF, url: str = PBF_URL) -> dict:
    """Verify the extract: MD5 against Geofabrik's published .md5 (downloaded next to the file if missing), SHA-256 from
    the .sha256 file (computed and written if missing). Returns the provenance record."""
    import hashlib
    part = Path(f"{path}.part")
    if not path.exists():
        raise SystemExit(f"{path} not found" + (" (still downloading)" if part.exists() else ""))
    md5_file = Path(f"{path}.md5")
    if not md5_file.exists():
        for i in range(4):
            try:
                r = requests.get(f"{url}.md5", headers=UA, timeout=60)
                r.raise_for_status()
                md5_file.write_text(r.text)
                break
            except requests.RequestException as e:
                print(f"  .md5 retry {i + 1}: {e}", flush=True)
                time.sleep(5 * 2 ** i)
        else:
            raise SystemExit(f"could not fetch {url}.md5")
    published = md5_file.read_text().split()[0].lower()
    sha_file = Path(f"{path}.sha256")
    stamp = WORK / "pbf_check.json"   # cache: hashing 1.7 GB twice takes a while
    st = path.stat()
    cached = json.loads(stamp.read_text()) if stamp.exists() else {}
    if cached.get("bytes") == st.st_size and cached.get("mtime") == st.st_mtime and cached.get("md5") == published:
        md5, digest = cached["md5"], cached["sha256"]
    else:
        h5, h256 = hashlib.md5(), hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                h5.update(chunk)
                h256.update(chunk)
        md5, digest = h5.hexdigest(), h256.hexdigest()
        if md5 != published:
            raise SystemExit(f"{path}: MD5 {md5} does not match Geofabrik's {published}")
        WORK.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps({"bytes": st.st_size, "mtime": st.st_mtime, "md5": md5, "sha256": digest}))
    if sha_file.exists():
        recorded = sha_file.read_text().split()[0].lower()
        if recorded != digest:
            raise SystemExit(f"{path}: SHA-256 {digest} does not match {sha_file} ({recorded})")
    else:
        sha_file.write_text(f"{digest}  {path.name}\n")
    accessed = datetime.fromtimestamp(st.st_mtime).date().isoformat()
    head = cached.get("http") or {}
    if not head:  # the server's ETag and Last-Modified for this file (best effort; recorded once)
        try:
            r = requests.head(url, headers=UA, timeout=60, allow_redirects=True)
            if r.ok and int(r.headers.get("Content-Length", -1)) == st.st_size:
                head = {"etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified"),
                        "checked": today()}
                stamp.write_text(json.dumps({**json.loads(stamp.read_text()), "http": head}))
        except requests.RequestException as e:
            print(f"  HEAD {url} failed ({e}); ETag not recorded", flush=True)
    return {"file": path.name, "url": url, "md5_url": f"{url}.md5", "bytes": st.st_size, "md5": md5,
            "md5_matches_published": True, "sha256": digest, "accessed": accessed, **head,
            "snapshot": snapshot_time(path), "licence": LICENCE}


def cut_path(group: str) -> Path:
    return WORK / f"{group}.osm.pbf"


def cut(groups: list[str], src: Path = PBF, src_sha256: str | None = None, force: bool = False) -> dict:
    """Write data/processed/osm/work/<group>.osm.pbf for each group: the objects matching the group's filter, plus every
    way and node they reference (tags of referenced objects removed): one filtered pass over the extract plus the
    back-reference passes, one group at a time (the id sets of the back-reference writer take about 2 GB each).
    A cut is reused while its stamp names the same extract SHA-256. Returns {group: stamp}."""
    import osmium
    WORK.mkdir(parents=True, exist_ok=True)
    src_sha256 = src_sha256 or sha256(src)
    stamps = {}
    for g in groups:
        sp = WORK / f"{g}.json"
        st = json.loads(sp.read_text()) if sp.exists() else {}
        if not force and cut_path(g).exists() and st.get("source_sha256") == src_sha256:
            stamps[g] = st
            continue
        t0 = time.time()
        tmp = WORK / f"{g}.tmp.osm.pbf"
        tmp.unlink(missing_ok=True)
        counts = {"node": 0, "way": 0, "relation": 0}
        pred = GROUPS[g]
        with osmium.BackReferenceWriter(str(tmp), ref_src=str(src), overwrite=True) as writer:
            for obj in osmium.FileProcessor(str(src)).with_filter(osmium.filter.KeyFilter(*GROUP_KEYS[g])):
                ty = obj.type_str()
                if pred(ty, obj.tags):
                    writer.add(obj)
                    counts[TYPE_NAME[ty]] += 1
            print(f"cut {g}: matched {counts} in {time.time() - t0:.0f}s; completing references", flush=True)
        tmp.replace(cut_path(g))
        st = {"group": g, "source": src.name, "source_sha256": src_sha256, "matched": counts,
              "bytes": cut_path(g).stat().st_size, "built": today(), "seconds": round(time.time() - t0)}
        sp.write_text(json.dumps(st, indent=1))
        stamps[g] = st
        print(f"cut {g}: {st['bytes'] / 1e6:.1f} MB in {st['seconds']}s (peak RSS {peak_rss_gb():.2f} GB)", flush=True)
    return stamps


# ---------------------------------------------------------------- geometry from a cut
def _wkb(hexstr: str) -> bytes:
    return bytes.fromhex(hexstr)


def relation_members(path: Path, pred) -> dict:
    """{relation id: (tags, [(member type, ref, role), ...])} for the relations of a cut that match pred."""
    import osmium
    out = {}
    for r in osmium.FileProcessor(str(path), osmium.osm.RELATION):
        if pred("r", r.tags):
            out[r.id] = ({t.k: t.v for t in r.tags}, [(m.type, m.ref, m.role) for m in r.members])
    return out


def ring_polygons(ways: list[list[tuple[float, float]]]):
    """Polygons from member ways (outer or inner) by merging line pieces into rings (as the replaced Overpass scripts)."""
    from shapely.geometry import LineString, MultiLineString
    from shapely.ops import linemerge, polygonize
    lines = [LineString(w) for w in ways if len(w) >= 2]
    if not lines:
        return []
    return list(polygonize(linemerge(MultiLineString(lines))))


def polygonal(g):
    """Only the polygon parts of a geometry (make_valid can return a collection with stray lines), or None."""
    import shapely
    from shapely.geometry import MultiPolygon, Polygon
    if g is None or g.is_empty:
        return None
    if not g.is_valid:
        g = shapely.make_valid(g)
    if isinstance(g, (Polygon, MultiPolygon)):
        return g
    parts = [p for p in getattr(g, "geoms", []) if isinstance(p, (Polygon, MultiPolygon))]
    return shapely.union_all(parts) if parts else None


def fallback_polygons(path: Path, rels: dict) -> dict:
    """Polygons for relations libosmium did not assemble: rings from the outer (or unlabelled) member ways minus the
    rings of the inner ones. {relation id: shapely geometry or None}."""
    import osmium
    import shapely
    if not rels:
        return {}
    need = {ref for _, members in rels.values() for ty, ref, _ in members if ty == "w"}
    coords = {}
    for w in osmium.FileProcessor(str(path), osmium.osm.NODE | osmium.osm.WAY).with_locations().with_filter(
            osmium.filter.EntityFilter(osmium.osm.WAY)):
        if w.id in need:
            coords[w.id] = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
    out = {}
    for rid, (_, members) in rels.items():
        outer = [coords[ref] for ty, ref, role in members if ty == "w" and role in ("outer", "") and ref in coords]
        inner = [coords[ref] for ty, ref, role in members if ty == "w" and role == "inner" and ref in coords]
        polys = ring_polygons(outer)
        if not polys:
            out[rid] = None
            continue
        g = shapely.union_all(polys)
        holes = ring_polygons(inner)
        if holes:
            g = g.difference(shapely.union_all(holes))
        out[rid] = polygonal(g)
    return out


def iter_polygons(path: Path, pred, keep: list[str], stats: dict):
    """Polygon features of a cut matching pred: yields dicts {osm_type, osm_id, <keep tags>, wkb, assembly}. Closed ways and
    multipolygon/boundary relations are assembled by libosmium; other matching relations fall back to member rings.
    stats counts what was used and skipped (nodes, open ways, relations without rings)."""
    import osmium
    import osmium.geom
    import shapely
    rels = relation_members(path, pred)
    fab = osmium.geom.WKBFactory()
    done = set()
    for k in ("way_polygons", "relation_polygons", "relation_fallback", "node_skipped", "open_way_skipped",
              "relation_no_ring", "closed_way_failed", "invalid_repaired"):
        stats.setdefault(k, 0)
    closed = 0
    for o in osmium.FileProcessor(str(path)).with_areas().with_filter(osmium.filter.KeyFilter(*_keys_of(pred))):
        ty = o.type_str()
        if ty == "a":
            if not pred("w" if o.from_way() else "r", o.tags):
                continue
            try:
                wkb = _wkb(fab.create_multipolygon(o))
            except RuntimeError:
                continue
            otype = "way" if o.from_way() else "relation"
            stats["way_polygons" if o.from_way() else "relation_polygons"] += 1
            if otype == "relation":
                done.add(o.orig_id())
            yield {"osm_type": otype, "osm_id": o.orig_id(), **tag_dict(o.tags, keep), "wkb": wkb, "assembly": "libosmium"}
        elif ty == "n":
            if pred("n", o.tags):
                stats["node_skipped"] += 1
        elif ty == "w":
            if pred("w", o.tags):
                if len(o.nodes) >= 4 and o.nodes[0].ref == o.nodes[-1].ref:
                    closed += 1
                else:
                    stats["open_way_skipped"] += 1
    stats["closed_way_failed"] += closed - stats["way_polygons"]
    left = {rid: v for rid, v in rels.items() if rid not in done}
    for rid, g in fallback_polygons(path, left).items():
        if g is None:
            stats["relation_no_ring"] += 1
            continue
        stats["relation_fallback"] += 1
        yield {"osm_type": "relation", "osm_id": rid, **tag_dict(left[rid][0], keep), "wkb": shapely.to_wkb(g),
               "assembly": "member_rings"}


def _keys_of(pred) -> tuple[str, ...]:
    """Keys an object must carry (at least one) to possibly match pred: a fast C++ prefilter for the area pass."""
    return {is_admin: ("boundary",), is_power: ("power",), is_solar: ("power",), is_protected: ("boundary", "leisure"),
            is_water: ("natural", "landuse"), is_ownership: ("ownership", "access")}[pred]


# ---------------------------------------------------------------- districts and states for points and shapes
class Admin:
    """Point-in-polygon lookups against data/processed/districts.parquet and states.parquet (prepared, STRtree)."""

    def __init__(self, states: list[str] | None = None):
        import geopandas as gpd
        import shapely
        if not STATES_FILE.exists() or not DISTRICTS_FILE.exists():
            raise SystemExit("states.parquet / districts.parquet not found: run python src/build_boundaries.py first")
        self.st = gpd.read_parquet(STATES_FILE).to_crs(4326).reset_index(drop=True)
        self.di = gpd.read_parquet(DISTRICTS_FILE).to_crs(4326).reset_index(drop=True)
        if states:
            self.st = self.st[self.st["state_code"].isin(states)].reset_index(drop=True)
            self.di = self.di[self.di["state_code"].isin(states)].reset_index(drop=True)
        for g in (self.st.geometry.values, self.di.geometry.values):
            shapely.prepare(g)

    @staticmethod
    def _first_hit(polys, geoms, predicate: str) -> np.ndarray:
        """Index of the first polygon (in table order) meeting each geometry under predicate, -1 for none. The tree is
        built on the geometries and queried with the prepared polygons, so each test runs against a prepared polygon."""
        import shapely
        hit = np.full(len(geoms), -1)
        if not len(geoms):
            return hit
        tree = shapely.STRtree(geoms)
        for k, poly in enumerate(polys):
            j = tree.query(poly, predicate=predicate)
            j = j[hit[j] < 0]
            hit[j] = k
        return hit

    def locate(self, lon, lat) -> pd.DataFrame:
        """district, state, state_code of each point (district empty outside every district; state empty outside every
        state). A point on a shared border goes to the first polygon in table order."""
        import shapely
        pts = shapely.points(np.asarray(lon, float), np.asarray(lat, float))
        di = self._first_hit(self.di.geometry.values, pts, "intersects")
        st = self._first_hit(self.st.geometry.values, pts, "intersects")
        out = pd.DataFrame({"district": np.where(di >= 0, self.di["district"].values[np.maximum(di, 0)], None),
                            "state_code": np.where(di >= 0, self.di["state_code"].values[np.maximum(di, 0)],
                                                   np.where(st >= 0, self.st["state_code"].values[np.maximum(st, 0)],
                                                            None))})
        out["state"] = out["state_code"].map(STATE_NAME)
        return out[["district", "state", "state_code"]]

    def in_states(self, geoms) -> np.ndarray:
        """True for each geometry that intersects one of the states."""
        geoms = np.asarray(geoms, dtype=object)
        return self._first_hit(self.st.geometry.values, geoms, "intersects") >= 0


# ---------------------------------------------------------------- writing
def _geo_meta(types: list[str]) -> bytes:
    from pyproj import CRS
    return json.dumps({"version": "1.0.0", "primary_column": "geometry",
                       "columns": {"geometry": {"encoding": "WKB", "geometry_types": types,
                                                "crs": CRS.from_epsg(4326).to_json_dict()}}}).encode()


def write_gdf(gdf, path: Path, row_group_size: int | None = None) -> None:
    """GeoParquet, written to a temporary name first so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.parquet")
    gdf.to_parquet(tmp, index=False, row_group_size=row_group_size)
    tmp.replace(path)


def area_m2(geoms) -> np.ndarray:
    import geopandas as gpd
    return gpd.GeoSeries(geoms, crs=4326).to_crs(INDIA_AEA).area.values


# ---------------------------------------------------------------- layers
def scan_power(path: Path, stats: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """One pass over the power cut: solar features (with outlines), substations (centre points), power lines."""
    import osmium
    import osmium.geom
    import shapely
    fab = osmium.geom.WKBFactory()
    rels = relation_members(path, lambda ty, t: is_solar(ty, t) or is_substation(ty, t))
    member_nodes = {ref for _, m in rels.values() for ty, ref, _ in m if ty == "n"}
    member_ways = {ref for _, m in rels.values() for ty, ref, _ in m if ty == "w"}
    node_loc, way_box = {}, {}
    solar, subs, lines, outline = [], [], [], {}

    def centre(box):
        return (box[1] + box[3]) / 2, (box[0] + box[2]) / 2

    for o in osmium.FileProcessor(str(path)).with_areas():
        ty = o.type_str()
        t = o.tags
        if ty == "n":
            if o.id in member_nodes:
                node_loc[o.id] = (o.location.lon, o.location.lat)
            if not len(t):
                continue
            lat, lon = o.location.lat, o.location.lon
            if is_solar(ty, t):
                solar.append({"osm_type": "node", "osm_id": o.id, "c_lat": lat, "c_lon": lon, **tag_dict(t, SOLAR_TAGS)})
            if is_substation(ty, t):
                subs.append({"osm_type": "node", "osm_id": o.id, "lat": lat, "lon": lon, **tag_dict(t, SUBSTATION_TAGS)})
        elif ty == "w":
            box = None
            pts = [(n.lon, n.lat) for n in o.nodes if n.location.valid()]
            if pts:
                xs, ys = zip(*pts)
                box = (min(xs), min(ys), max(xs), max(ys))
            if o.id in member_ways and box:
                way_box[o.id] = box
            if not len(t) or box is None:
                continue
            if is_solar(ty, t):
                lat, lon = centre(box)
                solar.append({"osm_type": "way", "osm_id": o.id, "c_lat": lat, "c_lon": lon, **tag_dict(t, SOLAR_TAGS)})
            if is_substation(ty, t):
                lat, lon = centre(box)
                subs.append({"osm_type": "way", "osm_id": o.id, "lat": lat, "lon": lon, **tag_dict(t, SUBSTATION_TAGS)})
            if is_line(ty, t) and len(pts) >= 2:
                lines.append({"osm_id": o.id, "voltage": str(t.get("voltage", "") or ""), "wkb": _wkb(fab.create_linestring(o))})
        elif ty == "a":
            if is_solar("w" if o.from_way() else "r", t):
                try:
                    outline[("way" if o.from_way() else "relation", o.orig_id())] = _wkb(fab.create_multipolygon(o))
                except RuntimeError:
                    pass
    for rid, (t, members) in rels.items():
        boxes = [way_box[ref] for ty, ref, _ in members if ty == "w" and ref in way_box]
        boxes += [(*node_loc[ref], *node_loc[ref]) for ty, ref, _ in members if ty == "n" and ref in node_loc]
        if not boxes:
            stats["relation_without_members"] = stats.get("relation_without_members", 0) + 1
            continue
        b = np.array(boxes)
        lat, lon = (b[:, 1].min() + b[:, 3].max()) / 2, (b[:, 0].min() + b[:, 2].max()) / 2
        if is_solar("r", t):
            solar.append({"osm_type": "relation", "osm_id": rid, "c_lat": lat, "c_lon": lon, **tag_dict(t, SOLAR_TAGS)})
        if is_substation("r", t):
            subs.append({"osm_type": "relation", "osm_id": rid, "lat": lat, "lon": lon, **tag_dict(t, SUBSTATION_TAGS)})
    # solar relations libosmium could not assemble: member rings, as the replaced geometry script did
    left = {rid: v for rid, v in rels.items() if is_solar("r", v[0]) and ("relation", rid) not in outline}
    for rid, g in fallback_polygons(path, left).items():
        if g is not None:
            outline[("relation", rid)] = shapely.to_wkb(g)
            stats["solar_relation_fallback"] = stats.get("solar_relation_fallback", 0) + 1
    sol = pd.DataFrame(solar, columns=["osm_type", "osm_id", "c_lat", "c_lon", *SOLAR_TAGS])
    sol["wkb"] = [outline.get((a, b)) for a, b in zip(sol["osm_type"], sol["osm_id"])]
    return sol, pd.DataFrame(subs, columns=["osm_type", "osm_id", "lat", "lon", *SUBSTATION_TAGS]), \
        pd.DataFrame(lines, columns=["osm_id", "voltage", "wkb"])


def build_solar(sol: pd.DataFrame, admin: Admin, stats: dict):
    """solar.parquet rows: point inside the outline (or the centre), kind, area, district/state."""
    import geopandas as gpd
    import shapely
    geoms = np.array([polygonal(shapely.from_wkb(w)) if w is not None else None for w in sol["wkb"]], dtype=object)
    has = np.array([g is not None for g in geoms])
    rp = shapely.point_on_surface(geoms[has]) if has.any() else np.array([])
    lat = sol["c_lat"].to_numpy(float).copy()
    lon = sol["c_lon"].to_numpy(float).copy()
    lat[has], lon[has] = shapely.get_y(rp), shapely.get_x(rp)
    out = pd.DataFrame({"osm_type": sol["osm_type"], "osm_id": sol["osm_id"].astype("int64"), "lat": lat.round(7),
                        "lon": lon.round(7), "pos": np.where(has, "outline", "centre"),
                        "kind": [kind_of({"power": p, "location": loc}) for p, loc in zip(sol["power"], sol["location"])],
                        "power": sol["power"], "location": sol["location"],
                        "output_power": [a or b for a, b in zip(sol["generator:output:electricity"],
                                                                sol["plant:output:electricity"])],
                        "name": sol["name"]})
    area = np.full(len(out), np.nan)
    if has.any():
        area[has] = area_m2(list(geoms[has])).round(1)
    out["area_m2"] = area
    out = pd.concat([out, admin.locate(out["lon"], out["lat"])], axis=1)
    stats["outside_states"] = int(out["state_code"].isna().sum())
    keep = out["state_code"].notna().values
    gdf = gpd.GeoDataFrame(out[keep].reset_index(drop=True), geometry=list(geoms[keep]), crs=4326)
    return gdf.sort_values(["osm_type", "osm_id"]).reset_index(drop=True)


def build_substations(subs: pd.DataFrame, admin: Admin, stats: dict):
    import geopandas as gpd
    out = subs.copy()
    out["osm_id"] = out["osm_id"].astype("int64")
    out["lat"], out["lon"] = out["lat"].round(7), out["lon"].round(7)
    out.insert(4, "kv", [parse_kv(v) for v in out["voltage"]])
    out = pd.concat([out.reset_index(drop=True), admin.locate(out["lon"], out["lat"])], axis=1)
    stats["outside_states"] = int(out["state_code"].isna().sum())
    out = out[out["state_code"].notna()].sort_values(["osm_type", "osm_id"]).reset_index(drop=True)
    return gpd.GeoDataFrame(out, geometry=gpd.points_from_xy(out["lon"], out["lat"]), crs=4326)


def build_lines(lines: pd.DataFrame, admin: Admin, stats: dict):
    import geopandas as gpd
    import shapely
    g = shapely.from_wkb(lines["wkb"].values) if len(lines) else np.array([])
    keep = admin.in_states(g) if len(g) else np.zeros(0, bool)
    stats["outside_states"] = int((~keep).sum())
    out = pd.DataFrame({"osm_id": lines["osm_id"].astype("int64").values[keep],
                        "kv": [parse_kv(v) for v in lines["voltage"].values[keep]],
                        "voltage": lines["voltage"].values[keep]})
    b = shapely.bounds(g[keep])
    out["minx"], out["miny"], out["maxx"], out["maxy"] = b[:, 0], b[:, 1], b[:, 2], b[:, 3]
    order = np.lexsort((out["osm_id"].values, np.floor(out["minx"].values), np.floor(out["miny"].values)))
    return gpd.GeoDataFrame(out.iloc[order].reset_index(drop=True), geometry=list(g[keep][order]), crs=4326)


def polygon_layer(group: str, pred, keep: list[str], admin: Admin, stats: dict, batch: int = 200_000):
    """Polygons of a group cut inside the states, as a list of GeoDataFrame batches (valid geometry, bbox columns)."""
    import geopandas as gpd
    import shapely
    parts, buf = [], []
    stats["outside_states"] = 0

    def flush():
        if not buf:
            return
        df = pd.DataFrame(buf).drop(columns="assembly")
        g = shapely.from_wkb(df.pop("wkb").values)
        bad = ~shapely.is_valid(g)
        if bad.any():
            stats["invalid_repaired"] += int(bad.sum())
            g[bad] = [polygonal(x) for x in g[bad]]
        ok = np.array([x is not None and not x.is_empty for x in g])
        ok &= admin.in_states(np.where(ok, g, None)) if ok.any() else ok
        stats["outside_states"] += int((~ok).sum())
        df, g = df[ok].reset_index(drop=True), g[ok]
        b = shapely.bounds(g)
        df["minx"], df["miny"], df["maxx"], df["maxy"] = b[:, 0], b[:, 1], b[:, 2], b[:, 3]
        parts.append(gpd.GeoDataFrame(df, geometry=list(g), crs=4326))
        buf.clear()

    for rec in iter_polygons(cut_path(group), pred, keep, stats):
        buf.append(rec)
        if len(buf) >= batch:
            flush()
    flush()
    return parts


def write_polygons(parts: list, path: Path, sort_tiles: bool = False):
    """Concatenate batches and write GeoParquet; with sort_tiles, rows are ordered by the 1-degree tile of their box's
    lower-left corner, then osm id, and written in row groups of 10,000 so pyarrow filters on the box columns skip
    most of the file."""
    import geopandas as gpd
    if not parts:
        return 0
    gdf = pd.concat(parts, ignore_index=True)
    parts.clear()
    gdf["osm_id"] = gdf["osm_id"].astype("int64")
    if sort_tiles:
        ty = np.floor(gdf["miny"].values).astype(int)
        tx = np.floor(gdf["minx"].values).astype(int)
        order = np.lexsort((gdf["osm_id"].values, (gdf["osm_type"] == "relation").values, tx, ty))
    else:
        order = np.lexsort((gdf["osm_id"].values, (gdf["osm_type"] == "relation").values))
    gdf = gpd.GeoDataFrame(gdf.iloc[order].reset_index(drop=True), geometry="geometry", crs=4326)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.parquet")
    gdf.to_parquet(tmp, index=False, row_group_size=10_000)
    tmp.replace(path)
    return len(gdf)


def read_box(path: Path, box: tuple[float, float, float, float], columns: list[str] | None = None):
    """Rows of a polygon layer whose bounding box meets box = (minx, miny, maxx, maxy): a pyarrow filter on the
    minx/miny/maxx/maxy columns, so only the row groups near the box are read."""
    import geopandas as gpd
    x0, y0, x1, y1 = box
    flt = [("maxx", ">=", x0), ("minx", "<=", x1), ("maxy", ">=", y0), ("miny", "<=", y1)]
    return gpd.read_parquet(path, columns=columns, filters=flt)


def build_places(src: Path, admin: Admin, stats: dict):
    """Place nodes with a name from the full extract (nodes only, a C++ tag filter)."""
    import geopandas as gpd
    import osmium
    rows = []
    flt = osmium.filter.TagFilter(*[("place", k) for k in PLACE_KINDS])
    for n in osmium.FileProcessor(str(src), osmium.osm.NODE).with_filter(flt):
        t = n.tags
        if not is_place("n", t):
            continue
        name = str(t.get("name", "")).strip()
        if not name:
            stats["empty_name"] = stats.get("empty_name", 0) + 1
            continue
        rows.append((n.id, name, str(t.get("name:en", "") or "").strip(), alt_names(t), t.get("place"),
                     round(n.location.lat, 7), round(n.location.lon, 7)))
    df = pd.DataFrame(rows, columns=["osm_id", "name", "name_en", "alt_names", "place", "lat", "lon"])
    df = pd.concat([df, admin.locate(df["lon"], df["lat"])], axis=1)
    stats["outside_states"] = int(df["state_code"].isna().sum())
    df = df[df["state_code"].notna()].sort_values("osm_id").reset_index(drop=True)
    return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df["lon"], df["lat"]), crs=4326)


# ---------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--states", default=",".join(STATE_CODES), help="ISO codes, comma-separated (default: all 36)")
    ap.add_argument("--layers", default=",".join(LAYERS), help=f"comma-separated subset of {LAYERS}")
    ap.add_argument("--force", action="store_true", help="rebuild the group cuts even if their stamps match")
    a = ap.parse_args(argv)
    states = [s.strip().upper() for s in a.states.split(",") if s.strip()]
    bad = sorted(set(states) - set(STATE_CODES))
    if bad:
        raise SystemExit(f"unknown state codes {bad}")
    layers = [x.strip() for x in a.layers.split(",") if x.strip()]
    if set(layers) - set(LAYERS):
        raise SystemExit(f"unknown layers {sorted(set(layers) - set(LAYERS))}")
    all_states = sorted(states) == sorted(STATE_CODES)
    t_start = time.time()
    info = check_pbf()
    print(f"{info['file']}: MD5 ok, SHA-256 {info['sha256']}, OSM snapshot {info['snapshot']}", flush=True)
    need = {"substations": "power", "lines": "power", "solar": "power", "protected": "protected", "water": "water",
            "ownership": "ownership"}
    groups = sorted({need[x] for x in layers if x in need})
    stamps = cut(groups, src_sha256=info["sha256"], force=a.force) if groups else {}
    admin = Admin(None if all_states else states)
    man = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    if man.get("extract", {}).get("sha256") not in (None, info["sha256"]):
        man = {}  # a new extract: older layer entries no longer apply
    man.update({"extract": info, "snapshot": info["snapshot"], "licence": LICENCE,
                "states": "all" if all_states else states, "cuts": {**man.get("cuts", {}), **stamps}})
    man.setdefault("layers", {})
    OSM_DIR.mkdir(parents=True, exist_ok=True)

    def record(name, n, stats, t0, extra=None):
        man["layers"][name] = {"file": f"{name}.parquet", "rows": int(n), "stats": stats, "run_date": today(),
                               "seconds": round(time.time() - t0), "peak_rss_gb": round(peak_rss_gb(), 2), **(extra or {})}
        MANIFEST.write_text(json.dumps(man, indent=1, ensure_ascii=False))
        print(f"{name}: {n} rows {stats} ({time.time() - t0:.0f}s, peak RSS {peak_rss_gb():.2f} GB)", flush=True)

    sol = None
    if {"substations", "lines", "solar"} & set(layers):
        t0 = time.time()
        pstats = {}
        sol, subs, lines = scan_power(cut_path("power"), pstats)
        print(f"power cut scanned: {len(sol)} solar, {len(subs)} substations, {len(lines)} lines "
              f"({time.time() - t0:.0f}s)", flush=True)
        if "substations" in layers:
            t1, st = time.time(), {}
            g = build_substations(subs, admin, st)
            st["kv_tagged"] = int(g["kv"].notna().sum())
            st["by_state"] = {k: int(v) for k, v in g["state_code"].value_counts().sort_index().items()}
            st["outside_districts"] = int(g["district"].isna().sum())
            write_gdf(g, OSM_DIR / "substations.parquet")
            record("substations", len(g), st, t1)
        if "lines" in layers:
            t1, st = time.time(), {}
            g = build_lines(lines, admin, st)
            write_gdf(g, OSM_DIR / "lines.parquet", row_group_size=5_000)
            record("lines", len(g), st, t1, {"columns": list(g.columns)})
        del subs, lines
    polys = {"protected": ("protected", is_protected, PROTECTED_TAGS), "water": ("water", is_water, WATER_TAGS),
             "ownership": ("ownership", is_ownership, OWNERSHIP_TAGS)}
    for name in [x for x in ("protected", "water", "solar", "ownership") if x in layers]:
        t0, st = time.time(), {}
        if name == "solar":
            st.update(pstats)
            g = build_solar(sol, admin, st)
            st["by_kind"] = {k: int(v) for k, v in g["kind"].value_counts().items()}
            st["by_type"] = {k: int(v) for k, v in g["osm_type"].value_counts().items()}
            st["with_outline"] = int((g["pos"] == "outline").sum())
            st["by_state"] = {k: int(v) for k, v in g["state_code"].value_counts().sort_index().items()}
            st["outside_districts"] = int(g["district"].isna().sum())
            write_gdf(g, OSM_DIR / "solar.parquet")
            record("solar", len(g), st, t0)
            continue
        group, pred, keep = polys[name]
        parts = polygon_layer(group, pred, keep, admin, st)
        n = write_polygons(parts, OSM_DIR / f"{name}.parquet", sort_tiles=(name == "water"))
        record(name, n, st, t0, {"columns": ["osm_type", "osm_id", *keep, "minx", "miny", "maxx", "maxy", "geometry"]})
    if "places" in layers:
        t0, st = time.time(), {}
        g = build_places(PBF, admin, st)
        write_gdf(g, OSM_DIR / "places.parquet")
        st["by_place"] = {k: int(v) for k, v in g["place"].value_counts().items()}
        st["by_state"] = {k: int(v) for k, v in g["state_code"].value_counts().sort_index().items()}
        st["outside_districts"] = int(g["district"].isna().sum())
        record("places", len(g), st, t0)
    man["total_seconds"] = round(time.time() - t_start)
    MANIFEST.write_text(json.dumps(man, indent=1, ensure_ascii=False))
    print(f"done in {time.time() - t_start:.0f}s; peak RSS {peak_rss_gb():.2f} GB -> {OSM_DIR}", flush=True)


if __name__ == "__main__":
    main()
