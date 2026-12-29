"""Place search for the map website: a small national index plus shards of every other OSM place name.

    python src/build_places.py            # writes site/data/places/ for the districts in app/data/district_areas.csv

src/build_site.py calls build() itself (one command rebuilds all of site/data/); running this file alone rewrites only
site/data/places/. The website searches with site/js/analysis.js (normPlace, placeShard, createPlaceSearch), which
uses exactly the rules below; tests/test_site_parity.py checks that Python and JavaScript agree on them.

Input: data/processed/osm/places.parquet (src/osm_extract.py: place=city/town/suburb/village/hamlet/neighbourhood nodes
with a name, from the dated Geofabrik India extract; ODbL 1.0) and, for the district and state entries,
app/data/districts.geojson and app/data/states.geojson (src/build_app_data.py; OpenStreetMap boundaries, ODbL 1.0).
Only places inside the districts of the build are kept (all of India, or the states of a pilot).

Output, site/data/places/:
  index.json   loaded on the first search. cols [name, alt, lat, lon, kind, d]:
                 name  the OSM `name` (a district: its key; a state: its name)
                 alt   other names joined with '|': name:en first when it differs from name, then name:<Indian
                       language>, alt_name and old_name (as osm_extract.alt_names); "" when none
                 lat, lon  4 decimals (about 11 m). A district or state: a point inside its simplified polygon
                       (shapely point_on_surface of app/data/districts.geojson / states.geojson)
                 kind  index into `kinds` (state, district, city, town, suburb, village, neighbourhood, hamlet)
                 d     district index (= position in site/data/meta.json "districts"); null for a state
               rows: every state and district of the build, then every city and town (kind order, then name).
               Also: kinds, kind_rank (search order of the kinds), norm (the normalisation rule), shards {n, prefix_chars,
               hash, width, rows (rows per shard, 0 = no file)}, source (OSM snapshot), counts.
  <b>.json     shard b (zero-padded to `width` digits) = every suburb, village, neighbourhood and hamlet with a word
               whose shard is b: {"cols": same as index, "rows": [...]}. A place with several words or names is in
               the shard of each of them (so it can be in several shards). Shards with no rows are not written.

Normalisation (normPlace in analysis.js), for every script of India, not only Latin:
  Unicode NFKD, lower case, drop the combining diacritics U+0300-U+036F (Latin accents; the vowel signs, nukta and
  virama of the Indian scripts are in their own blocks and are kept), every character that is not a letter, mark or
  number (Unicode categories L, M, N) becomes a space, spaces collapsed, trimmed.
Shard of a word: its first PREFIX_CHARS code points (the whole word if shorter), UTF-8 encoded, hashed with 32-bit
FNV-1a, modulo the number of shards n (a power of two: the smallest one that keeps the average shard at most
TARGET_SHARD_BYTES, at least MIN_SHARDS). The shard of a query is the shard of its first word.

Search semantics (createPlaceSearch in analysis.js; the single-state site searched one list of every place):
  score 0 = a name equals the query, 1 = a name starts with it, 2 = a word of a name starts with it (word start),
  3 = a name contains it anywhere; then kind (state, district, city, ..., hamlet), then shorter name first.
  What changed with sharding: (a) states, districts, cities and towns are always searched with all four scores;
  (b) suburbs, villages, neighbourhoods and hamlets come from the query's shard and match with scores 0-2 only
  (a mid-word match is not searched for them); (c) for those smaller places a starts-with or word-start match needs the
  query's first word to have at least PREFIX_CHARS characters (with fewer, only places having a word exactly equal to
  it are found). With a first word of PREFIX_CHARS or more characters, every exact, starts-with and word-start match
  is found, because such a name has a word beginning with the query's first word.
"""
from __future__ import annotations

import json
import os
import sys
import unicodedata
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402

PLACES = ROOT / "data" / "processed" / "osm" / "places.parquet"
OSM_MANIFEST = ROOT / "data" / "processed" / "osm" / "manifest.json"
APP_DATA = ROOT / "app" / "data"
OUT = ROOT / "site" / "data"
KINDS = ["state", "district", "city", "town", "suburb", "village", "neighbourhood", "hamlet"]
INDEX_KINDS = ("city", "town")                     # with states and districts: always searched, all four scores
SHARD_KINDS = ("suburb", "village", "neighbourhood", "hamlet")
PREFIX_CHARS = 3
TARGET_SHARD_BYTES = 64_000                        # a display choice: shards near this size load fast on a phone
MIN_SHARDS = 16
COLS = ["name", "alt", "lat", "lon", "kind", "d"]
NORM_RULE = ("NFKD; lower case; drop U+0300-U+036F; every character not in Unicode categories L, M, N becomes a space; "
             "spaces collapsed and trimmed")


def norm_place(s) -> str:
    """Searchable form of a place name (see the module docstring; = normPlace in site/js/analysis.js)."""
    s = unicodedata.normalize("NFKD", str(s or "")).lower()
    out = []
    for ch in s:
        if "̀" <= ch <= "ͯ":
            continue
        out.append(ch if unicodedata.category(ch)[0] in "LMN" else " ")
    return " ".join("".join(out).split())


def fnv1a32(text: str) -> int:
    """32-bit FNV-1a hash of the UTF-8 bytes of text (= fnv1a32 in site/js/analysis.js)."""
    h = 0x811C9DC5
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def word_shard(word: str, n: int) -> int:
    """Shard of one normalised word: hash of its first PREFIX_CHARS code points, modulo n (a power of two)."""
    return fnv1a32(word[:PREFIX_CHARS]) & (n - 1)


def query_shard(text: str, n: int) -> int | None:
    """Shard of a search text (its first normalised word), or None for an empty text."""
    words = norm_place(text).split(" ")
    return word_shard(words[0], n) if words[0] else None


def district_order(areas: pd.DataFrame) -> list[str]:
    """Order of the districts everywhere on the website (index d): by state name, then district key."""
    return areas.sort_values(["state", "district"], kind="mergesort")["district"].tolist()


def state_order(states_present) -> list[str]:
    """States of the build in india_common.STATES order (index s)."""
    present = set(states_present)
    return [name for _, name, _, _ in ic.STATES if name in present]


def _names(name: str, name_en: str, alt: str) -> list[str]:
    """[name, other names...]: name:en first when it differs, then the alt names (unique, in order)."""
    out = [name]
    for n in [name_en] + str(alt or "").split(";"):
        n = str(n or "").strip()
        if n and n not in out:
            out.append(n)
    return out


def load_places(names: list[str], path: Path = PLACES) -> pd.DataFrame:
    """OSM places inside the build's districts: name, names (all names), lat, lon (4 decimals), kind, d. Exact
    duplicates (same normalised name, kind and district, within about 100 m) are kept once. Sorted by kind, name, lat,
    lon, so the output does not depend on the file order."""
    if not Path(path).exists():
        raise SystemExit(f"{path} not found: run python src/osm_extract.py first (OpenStreetMap places)")
    p = pd.read_parquet(path, columns=["osm_id", "name", "name_en", "alt_names", "place", "lat", "lon", "district"])
    didx = {d: i for i, d in enumerate(names)}
    p = p[p["district"].isin(didx) & p["place"].isin(INDEX_KINDS + SHARD_KINDS)].copy()
    p["name"] = p["name"].astype(str).str.strip()
    p = p[p["name"] != ""]
    p["d"] = p["district"].map(didx).astype(int)
    p["kind"] = p["place"].map({k: i for i, k in enumerate(KINDS)}).astype(int)
    p["lat"], p["lon"] = p["lat"].astype(float).round(4), p["lon"].astype(float).round(4)
    p["names"] = [_names(a, b, c) for a, b, c in zip(p["name"], p["name_en"].fillna(""), p["alt_names"].fillna(""))]
    p["key"] = [norm_place(n) for n in p["name"]]
    p = p.sort_values(["kind", "name", "lat", "lon", "osm_id"], kind="mergesort")
    dup = p.assign(la=p["lat"].round(3), lo=p["lon"].round(3)).duplicated(["key", "kind", "d", "la", "lo"])
    return p[~dup][["osm_id", "name", "names", "lat", "lon", "kind", "d"]].reset_index(drop=True)


def _row(name: str, names: list[str], lat: float, lon: float, kind: int, d) -> list:
    return [name, "|".join(names[1:]), float(lat), float(lon), int(kind), None if d is None else int(d)]


def _points(geojson_path: Path, key: str) -> dict[str, tuple[float, float]]:
    """A point inside each feature's polygon (shapely point_on_surface), 4 decimals: {key: (lat, lon)}."""
    import shapely
    from shapely.geometry import shape
    gj = json.loads(Path(geojson_path).read_text(encoding="utf-8"))
    out = {}
    for f in gj["features"]:
        pt = shapely.point_on_surface(shape(f["geometry"]))
        out[f["properties"][key]] = (round(pt.y, 4), round(pt.x, 4))
    return out


def shard_count(total_bytes: int) -> int:
    n = MIN_SHARDS
    while total_bytes / n > TARGET_SHARD_BYTES:
        n *= 2
    return n


def osm_source() -> str:
    m = json.loads(OSM_MANIFEST.read_text(encoding="utf-8")) if OSM_MANIFEST.exists() else {}
    ext = m.get("extract", {})
    return (f"© OpenStreetMap contributors (ODbL 1.0), Geofabrik extract {ext.get('file', '?')}, "
            f"OSM data up to {m.get('snapshot', '?')}")


def build(out: Path = OUT, names: list[str] | None = None, places: pd.DataFrame | None = None,
          app_data: Path = APP_DATA) -> dict:
    """Write out/places/ (index + shards). names: the district order of the website (default: from
    app/data/district_areas.csv). Returns counts and the city/town rows (for cities.json)."""
    areas = pd.read_csv(Path(app_data) / "district_areas.csv")
    names = district_order(areas) if names is None else names
    if sorted(names) != sorted(areas["district"]):
        raise ValueError("district names differ from app/data/district_areas.csv")
    states = state_order(areas["state"])
    places = load_places(names) if places is None else places
    dpt = _points(Path(app_data) / "districts.geojson", "district")
    spt = _points(Path(app_data) / "states.geojson", "state")
    missing = sorted(set(names) - set(dpt)) + sorted(set(states) - set(spt))
    if missing:
        raise ValueError(f"no polygon in districts.geojson / states.geojson for {missing[:10]}")

    folder = Path(out) / "places"
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("*.json"):          # shard numbering depends on the data: never leave old shards behind
        f.unlink()
    rows = [_row(s, [s], *spt[s], KINDS.index("state"), None) for s in states]
    rows += [_row(d, [d], *dpt[d], KINDS.index("district"), i) for i, d in enumerate(names)]
    big = places[places["kind"].isin([KINDS.index(k) for k in INDEX_KINDS])]
    rows += [_row(r.name, r.names, r.lat, r.lon, r.kind, r.d) for r in big.itertuples()]

    small = places[places["kind"].isin([KINDS.index(k) for k in SHARD_KINDS])]
    srows = [_row(r.name, r.names, r.lat, r.lon, r.kind, r.d) for r in small.itertuples()]
    texts = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in srows]
    words = [sorted({w for n in r.names for w in norm_place(n).split(" ") if w}) for r in small.itertuples()]
    # size of all shards if every distinct word prefix of a place gave its own shard (an upper bound)
    n = shard_count(sum((len(t.encode("utf-8")) + 1) * len({x[:PREFIX_CHARS] for x in w}) for t, w in zip(texts, words)))
    shards: list[list[int]] = [[] for _ in range(n)]
    for i, w in enumerate(words):
        for b in sorted({word_shard(x, n) for x in w}):
            shards[b].append(i)
    width = len(str(n - 1))
    for b, ids in enumerate(shards):
        if ids:
            body = ",".join(texts[i] for i in ids)
            (folder / f"{b:0{width}d}.json").write_text(f'{{"cols":{json.dumps(COLS)},"rows":[{body}]}}',
                                                        encoding="utf-8")
    index = {
        "built_from": "src/build_places.py", "source": osm_source(), "kinds": KINDS,
        "kind_rank": {k: i for i, k in enumerate(KINDS)}, "index_kinds": ["state", "district", *INDEX_KINDS],
        "shard_kinds": list(SHARD_KINDS), "norm": NORM_RULE,
        "shards": {"n": n, "prefix_chars": PREFIX_CHARS, "hash": "FNV-1a 32-bit of the UTF-8 bytes, modulo n",
                   "width": width, "rows": [len(s) for s in shards]},
        "counts": {"states": len(states), "districts": len(names), **{k: int((places["kind"] == KINDS.index(k)).sum())
                                                                     for k in INDEX_KINDS + SHARD_KINDS}},
        "cols": COLS, "rows": rows,
    }
    ic.dump_json(index, folder / "index.json")
    return {"index_rows": len(rows), "shard_places": len(srows), "shards": n,
            "shard_files": sum(1 for s in shards if s), "cities": big}


if __name__ == "__main__":
    os.chdir(ROOT)
    r = build()
    sizes = sorted(f.stat().st_size for f in (OUT / "places").glob("*.json") if f.name != "index.json")
    print(f"places: index {r['index_rows']} rows ({(OUT / 'places' / 'index.json').stat().st_size / 1e3:.0f} kB), "
          f"{r['shard_places']} smaller places in {r['shard_files']} of {r['shards']} shards "
          f"(total {sum(sizes) / 1e6:.1f} MB, largest {sizes[-1] / 1e3 if sizes else 0:.0f} kB, "
          f"median {sizes[len(sizes) // 2] / 1e3 if sizes else 0:.0f} kB)")
