"""Building footprints for every district of India, read in place: VIDA files -> rooftop model inputs (plan D2).

Source: Google-Microsoft Open Buildings combined by VIDA (ODbL v1.0), GeoParquet partitioned by country (CGAZ ADM0)
and S2 cell, folder country_iso=IND of the source.coop bucket (198 files, 67.7 GB, all Last-Modified 2024-09-03 when
first listed). Nothing is downloaded whole and no footprint is saved: for each file the Parquet footer is read, then
only the column chunks of bf_source, confidence, area_in_meters and bbox (about a third of the bytes) are fetched with
HTTP range requests (several connections, retries with backoff, every response checked for length, Content-Range and
ETag) and decoded by pyarrow from the fetched bytes (reading anything outside them is an error).

Rules, exactly as the Odisha pipeline (src/process_vida.py and src/process_rooftop_grid.py at commit edd05b6):
  - a footprint's location is the centre of its bounding box; its district is the polygon of
    data/processed/districts.parquet (full resolution) that contains that point (shapely `within`: a point exactly on a
    boundary is in no district); points in no district are counted as read and dropped;
  - area = VIDA's area_in_meters; confidence = Google's model confidence (Microsoft rows have none: class "na");
  - bins, classes and filters: AREA_BINS / CONF_BINS (district bins), GRID_AREA_BINS (grid: footprints >= 20 m2 with
    confidence >= 0.65 or none), BIG_MIN_M2 and TOP_N (large roofs, same filter).
The point-in-district test is exact and fast: 0.01 degree grid cells that lie strictly inside one district (or touch
none) are classified once with shapely; only the points of the remaining (boundary) cells are tested one by one.

One pass per file writes data/processed/rooftop/parts/<s2>.{bins,grid,all,big}.parquet and, last, <s2>.done.json
(rows read, rows inside districts, bytes fetched, ETag, digest of the district table, timings). A re-run skips
finished files and redoes a file whose ETag, districts (keys, states or geometries) or part format changed.

Merge (`merge`): app/data/building_bins.csv (district, area_bin, conf_bin, bf_source, count, area_m2),
app/data/rooftop_grid.parquet (cell_id int64 on the national grid of india_common, district, area_cls, conf_cls,
count int32, area_m2 float32), app/data/rooftop_cell_all.parquet (cell_id, district, all_footprints),
app/data/big_roofs.csv (the TOP_N largest footprints >= BIG_MIN_M2 per district: the edd05b6 columns + state),
data/processed/rooftop/rooftop_grid_meta.json and data/processed/rooftop/district_complete.csv. A district is
"complete" only when every listed file (IND and other partitions) whose S2 cell (grown by CELL_MARGIN_DEG) meets the
district is done; by default the app/data files hold complete districts only (--include-incomplete writes the others
too, still flagged).

Other partitions. VIDA files a footprint under the country whose CGAZ ADM0 polygon holds its centroid (VIDA README), and
CGAZ borders differ from OSM's, so some footprints whose bbox centre lies in an OSM district of India are filed under
another country_iso (BGD, NPL, CHN, ...) or under country_iso=None (unnamed CGAZ areas). The method counts every
footprint whose bbox centre is in a district, so these are read too: data/raw/buildings/vida_neighbour_files.json lists
every non-IND file of by_country_s2 whose S2 cell (grown by CELL_MARGIN_DEG) meets a district, and for each of them only
the row groups whose bbox statistics (min xmin, min ymin, max xmax, max ymax: a closed box that holds every bbox centre
of the row group) meet a district polygon are fetched. Every point read is located with the same rule against all
districts. A file without the bbox columns (country_iso=None is still the older VIDA v1.1 schema, Last-Modified
2023-10-09) has no usable statistics: all its row groups are read, with bf_source, confidence, area_in_meters and the
WKB geometry, and the bbox is the bounds of the geometry (VIDA's bbox column equals those bounds bit for bit; checked on
3,041,398 IND rows). Their parts are named <ISO>-<s2> (a cell id can occur in several partitions) and also keep the rows
inside districts (<id>.rows.parquet: bbox, area, confidence, source, district; a few tens of thousands of rows) for
`crosscheck`, which looks for the same footprints (identical bbox) in the IND files and in the other partitions.
A footprint is in exactly one VIDA file (one boundary id per footprint), so this adds no footprint twice; `crosscheck`
verifies it on the data.

Usage (repository root):
  .venv/bin/python src/vida_stream.py list                       # write vida_ind_files.json + vida_neighbour_files.json
  .venv/bin/python src/vida_stream.py list-neighbours            # (re)write vida_neighbour_files.json only
  .venv/bin/python src/vida_stream.py select --states OD,GA      # files needed for those states
  .venv/bin/python src/vida_stream.py run --states OD,GA         # process them (resumes)
  .venv/bin/python src/vida_stream.py merge                      # write the merged outputs
  .venv/bin/python src/vida_stream.py all [--states ...]         # list (if missing) + run + merge; default: all 36
  .venv/bin/python src/vida_stream.py neighbours                 # report what the other partitions add (from parts)
  .venv/bin/python src/vida_stream.py crosscheck                 # look for those footprints in the IND files
Derived from ODbL data, so every output is ODbL v1.0 too.
"""
from __future__ import annotations

import argparse
import bisect
import gc
import io
import json
import os
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent))
import india_common as ic  # noqa: E402

# ---------------------------------------------------------------- source
BUCKET_URL = "https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop"
PREFIX = "vida/google-microsoft-open-buildings/geoparquet/by_country_s2/country_iso=IND/"
SOURCE_NAME = "Google-Microsoft Open Buildings, combined by VIDA (Google V3 + Microsoft 2024-05-28), source.coop"
LICENCE = "ODbL v1.0"
LISTING = ic.RAW / "buildings" / "vida_ind_files.json"
ROOF_DIR = ic.PROC / "rooftop"
COLUMNS = ["bf_source", "confidence", "area_in_meters", "bbox"]          # read; everything else is never fetched
LEAVES = ["bf_source", "confidence", "area_in_meters", "bbox.xmin", "bbox.ymin", "bbox.xmax", "bbox.ymax"]
BBOX_LEAVES = ["bbox.xmin", "bbox.ymin", "bbox.xmax", "bbox.ymax"]
# older schema without bbox (country_iso=None, VIDA v1.1): the bbox is taken from the WKB geometry
GEOM_COLUMNS = ["bf_source", "confidence", "area_in_meters", "geometry"]
S2_ROOT = PREFIX.rsplit("country_iso=IND/", 1)[0]                     # .../by_country_s2/ (every partition)
NB_LISTING_NAME = "vida_neighbour_files.json"                         # sibling of the IND listing
ROWS_COLUMNS = ["district", "bf_source", "confidence", "area_in_meters", "xmin", "ymin", "xmax", "ymax"]

# ---------------------------------------------------------------- bins, classes and filters of edd05b6 (unchanged)
# district bins (edd05b6 src/process_vida.py): pandas.cut(..., right=False), confidence NaN -> -1 -> "na"
AREA_BINS = [0, 20, 40, 60, 100, 200, 500, 1e12]
AREA_LAB = ["<20", "20-40", "40-60", "60-100", "100-200", "200-500", ">=500"]
CONF_BINS = [-10, 0, 0.65, 0.7, 0.75, 0.8, 0.9, 10]
CONF_LAB = ["na", "<0.65", "0.65-0.7", "0.7-0.75", "0.75-0.8", "0.8-0.9", ">=0.9"]
# rooftop grid (edd05b6 src/process_rooftop_grid.py): footprints >= 20 m2, confidence class not "<0.65"
GRID_AREA_BINS = [20, 40, 60, 100, 200, 1e12]
GRID_AREA_LAB = ["20-40", "40-60", "60-100", "100-200", ">=200"]
LOW_CONF = CONF_LAB.index("<0.65")
BIG_MIN_M2, TOP_N = 500, 300
BIG_COLUMNS = ["district", "area_in_meters", "confidence", "bf_source", "lon", "lat", "xmin", "ymin", "xmax", "ymax"]
BIG_ROUND = {"lon": 6, "lat": 6, "xmin": 6, "ymin": 6, "xmax": 6, "ymax": 6, "area_in_meters": 1, "confidence": 3}

# ---------------------------------------------------------------- reading parameters (not data assumptions)
# How far (degrees) a footprint's bbox centre may lie outside the S2 cell of the file that holds it, for choosing the
# files of a district. Every processed file counts its points beyond this margin (done marker: outside_margin); a
# non-zero count is reported, because the file selection and the "complete" flags rely on it.
CELL_MARGIN_DEG = 0.02
TAIL_BYTES = 64 * 1024          # pyarrow reads the last 64 KiB first to find the footer
MAX_GAP = 16 * 1024             # byte ranges closer than this are fetched as one request
PIECE_BYTES = 4 << 20           # longest single range request
CONNS = 8                       # parallel HTTP connections per file being read
WORKERS = 3                     # files read at the same time (separate processes, about 0.7 GB each)
BATCH_BYTES = 48 << 20          # column bytes decoded at once (bounds memory)
MERGE_BAND_ROWS = 8_000_000     # merge: grid part rows summed at once
TRIES = 7                       # attempts per HTTP request (backoff 2, 4, ... 60 s)
PARTS_VERSION = 1               # bump when the per-file part format or the rules change (forces a redo)
NB_VERSION = 1                  # bump when the row-group rule of other-partition files changes (redoes those only)
EPS_DEG = 1e-9                  # cell boxes are grown by this much so floor() rounding can never put a point outside
MAX_DISTRICTS = 4096            # district index bound used to pack group keys into int64

UNKNOWN, OUTSIDE, MIXED = -3, -1, -2


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def obj_url(key: str) -> str:
    return f"{BUCKET_URL}/{key}"


# ================================================================ HTTP
class ETagChanged(RuntimeError):
    pass


_tls = threading.local()


def _session() -> requests.Session:
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update(ic.UA)
        _tls.session = s
    return s


def http_get(url: str, tries: int = TRIES, **kw) -> requests.Response:
    for i in range(tries):
        try:
            r = _session().get(url, timeout=(20, 120), **kw)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if i == tries - 1:
                raise
            wait = min(60, 2 * 2 ** i)
            print(f"  GET retry {i + 1} in {wait}s: {e}", flush=True)
            time.sleep(wait)
    raise AssertionError


def fetch_range(url: str, start: int, end: int, etag: str | None, tries: int = TRIES) -> bytes:
    """Bytes [start, end) of an object, with retries; the response must be 206 for exactly that range, of exactly that
    length, from the object version with this ETag (If-Match: a changed object raises ETagChanged, never retried)."""
    hdr = {"Range": f"bytes={start}-{end - 1}"}
    if etag:
        hdr["If-Match"] = f'"{etag}"'
    for i in range(tries):
        try:
            r = _session().get(url, headers=hdr, timeout=(20, 180))
            if r.status_code == 412:
                raise ETagChanged(f"{url}: ETag is no longer {etag}; run `list` again")
            if r.status_code != 206:
                raise IOError(f"HTTP {r.status_code}")
            cr = r.headers.get("Content-Range", "")
            if not cr.startswith(f"bytes {start}-{end - 1}/"):
                raise IOError(f"unexpected Content-Range {cr!r}")
            b = r.content
            if len(b) != end - start:
                raise IOError(f"got {len(b)} bytes, expected {end - start}")
            return b
        except ETagChanged:
            raise
        except (requests.RequestException, IOError) as e:
            if i == tries - 1:
                raise
            time.sleep(min(60, 2 * 2 ** i))
    raise AssertionError


def list_objects(prefix: str = PREFIX) -> list[dict]:
    """Every .parquet object under prefix (S3 ListObjectsV2, paged): key, s2 (file name), bytes, etag, last_modified."""
    ns = "{http://s3.amazonaws.com/doc/2006-03-01/}"
    out, token = [], None
    while True:
        params = {"list-type": "2", "prefix": prefix}
        if token:
            params["continuation-token"] = token
        root = ET.fromstring(http_get(BUCKET_URL, params=params).content)
        for c in root.iter(ns + "Contents"):
            key = c.find(ns + "Key").text
            if key.endswith(".parquet"):
                out.append({"key": key, "s2": key.rsplit("/", 1)[1][:-len(".parquet")],
                            "bytes": int(c.find(ns + "Size").text), "etag": c.find(ns + "ETag").text.strip('"'),
                            "last_modified": c.find(ns + "LastModified").text})
        if (root.find(ns + "IsTruncated").text or "").lower() == "true":
            token = root.find(ns + "NextContinuationToken").text
        else:
            return out


def write_listing(path: Path = LISTING) -> dict:
    files = list_objects()
    listed_at = now_iso()
    old = {f["s2"]: f for f in json.loads(path.read_text())["files"]} if path.exists() else {}
    for f in files:
        f["listed_at"] = listed_at
        o = old.get(f["s2"])
        if o and o.get("etag") == f["etag"]:      # keep what a run measured for the same object version
            for k in ("rows", "rows_in_districts", "bytes_fetched", "processed"):
                if k in o:
                    f[k] = o[k]
    doc = {"source": SOURCE_NAME, "licence": LICENCE, "bucket": BUCKET_URL, "prefix": PREFIX,
           "listed_at": listed_at, "n_files": len(files), "total_bytes": sum(f["bytes"] for f in files),
           "note": "Files are read in place with HTTP range requests (only bf_source, confidence, area_in_meters, "
                   "bbox); rows = rows read, rows_in_districts = rows whose bbox centre lies in a district of "
                   "data/processed/districts.parquet (filled by src/vida_stream.py merge).",
           "files": sorted(files, key=lambda f: int(f["s2"]))}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1))
    lm = sorted({f["last_modified"][:10] for f in files})
    print(f"listed {len(files)} files, {doc['total_bytes'] / 1e9:.2f} GB, Last-Modified {lm} -> {path}")
    return doc


def load_listing(path: Path = LISTING) -> dict:
    if not path.exists():
        raise SystemExit(f"{path} not found: run `python src/vida_stream.py list` first")
    return json.loads(path.read_text())


# ---------------------------------------------------------------- files of other partitions
def fid(f: dict) -> str:
    """A file's id: its S2 cell for country_iso=IND (as before), <ISO>-<s2> for another partition (the same cell id
    occurs in several partitions). Part and done-marker file names use it."""
    return f.get("id") or f["s2"]


def is_neighbour(f: dict) -> bool:
    return f.get("partition", "IND") != "IND"


def partition_of(key: str) -> str:
    seg = key.rsplit("/", 2)[-2]
    if not seg.startswith("country_iso="):
        raise ValueError(f"{key}: no country_iso= folder")
    return seg[len("country_iso="):]


NB_MEASURED = ("centres_from", "row_groups", "row_groups_read", "rows_file", "rows_read", "rows_in_districts",
               "bytes_fetched", "processed")


def nb_listing_path(listing_path) -> Path:
    return Path(listing_path).with_name(NB_LISTING_NAME)


def write_neighbour_listing(path: Path, dt: pa.Table, ddigest: str, margin: float = CELL_MARGIN_DEG) -> dict:
    """List every object of by_country_s2 and keep the non-IND files whose S2 cell, grown by margin, meets a district
    of dt (the same rule that picks the IND files of a district). Depends on the districts: their digest is kept."""
    objs = list_objects(S2_ROOT)
    other = []
    for o in objs:
        p = partition_of(o["key"])
        if p != "IND":
            other.append({"id": f"{p}-{o['s2']}", "partition": p, **o})
    listed_at = now_iso()
    geoms = geoms_from_table(dt)
    tree = shapely.STRtree(geoms)
    hit = sorted(set(tree.query(file_regions(other, margin), predicate="intersects")[0].tolist()))
    files = [other[i] for i in hit]
    old = {f["id"]: f for f in json.loads(path.read_text())["files"]} if path.exists() else {}
    for f in files:
        f["listed_at"] = listed_at
        o = old.get(f["id"])
        if o and o.get("etag") == f["etag"]:      # keep what a run measured for the same object version
            for k in NB_MEASURED:
                if k in o:
                    f[k] = o[k]
    doc = {"source": SOURCE_NAME, "licence": LICENCE, "bucket": BUCKET_URL, "prefix": S2_ROOT,
           "listed_at": listed_at, "objects_scanned": len(objs), "non_ind_objects_scanned": len(other),
           "partitions_scanned": len({o["partition"] for o in other}),
           "rule": f"non-IND files whose S2 cell grown by {margin} degrees meets a district of districts.parquet",
           "districts_digest": ddigest, "margin_deg": margin, "n_files": len(files),
           "total_bytes": sum(f["bytes"] for f in files),
           "note": "Files are read in place with HTTP range requests: the footer, then, of the row groups whose bbox "
                   "statistics meet a district, only bf_source, confidence, area_in_meters and bbox (files without "
                   "the bbox columns: every row group, with the WKB geometry instead of bbox). row_groups_read, "
                   "rows_read and rows_in_districts (rows whose bbox centre lies in a district) are filled from the "
                   "done markers by `run`, `neighbours` and `merge`.",
           "files": sorted(files, key=lambda f: (f["partition"], int(f["s2"])))}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1))
    parts = sorted({f["partition"] for f in files})
    print(f"other partitions: {len(other)} non-IND files scanned; {len(files)} files of {len(parts)} partitions "
          f"({', '.join(parts)}) meet a district, {doc['total_bytes'] / 1e9:.2f} GB whole -> {path}")
    return doc


def load_files(listing_path, ddigest: str | None = None) -> tuple[dict, dict | None, list[dict]]:
    """The IND listing, the neighbour listing (None if it does not exist) and all their files (IND first). A neighbour
    listing made for other districts is refused (run `list-neighbours` again)."""
    listing = load_listing(Path(listing_path))
    npath = nb_listing_path(listing_path)
    nb = json.loads(npath.read_text()) if npath.exists() else None
    if nb is not None and ddigest is not None and nb.get("districts_digest") != ddigest:
        raise SystemExit(f"{npath} was made for other districts: run `python src/vida_stream.py list-neighbours`")
    files = listing["files"] + (nb["files"] if nb else [])
    ids = [fid(f) for f in files]
    if len(set(ids)) != len(ids):
        raise SystemExit("file ids are not unique across the listings")
    return listing, nb, files


def record_neighbour_provenance(listing_path, nb: dict | None, markers: dict, done: set) -> None:
    """Write what was read from each other-partition file (from its done marker) into the neighbour listing."""
    if not nb:
        return
    for f in nb["files"]:
        m = markers.get(fid(f))
        if fid(f) in done and m:
            f.update(centres_from=m.get("centres_from"), row_groups=m["row_groups"],
                     row_groups_read=m["row_groups_read"], rows_file=m["rows_file"], rows_read=m["rows"],
                     rows_in_districts=m["rows_in_districts"], bytes_fetched=m["bytes_fetched"],
                     processed=m["processed"])
        else:
            for k in NB_MEASURED:
                f.pop(k, None)
    done_files = [f for f in nb["files"] if fid(f) in done]
    nb["files_done"] = len(done_files)
    nb["rows_in_districts"] = sum(f["rows_in_districts"] for f in done_files)
    nb["bytes_fetched"] = sum(f["bytes_fetched"] for f in done_files)
    nb_listing_path(listing_path).write_text(json.dumps(nb, indent=1))


# ================================================================ reading Parquet from fetched byte ranges
class RangeSource(io.RawIOBase):
    """A read-only, seekable file made of byte ranges fetched beforehand. Reading any byte that was not fetched raises
    IOError, so pyarrow can only decode what was asked for."""

    def __init__(self, size: int):
        super().__init__()
        self.size, self.pos = int(size), 0
        self._starts: list[int] = []
        self._data: dict[int, bytes] = {}

    def add(self, start: int, data: bytes) -> None:
        if start in self._data:
            raise ValueError(f"range at {start} added twice")
        bisect.insort(self._starts, start)
        self._data[start] = data

    def drop_before(self, offset: int) -> None:
        """Forget every range starting before offset (the footer tail stays)."""
        keep = [s for s in self._starts if s >= offset]
        for s in self._starts:
            if s < offset:
                del self._data[s]
        self._starts = keep

    def held(self) -> int:
        return sum(len(d) for d in self._data.values())

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        return self.pos

    def _slice(self, a: int, b: int) -> bytes:
        i = bisect.bisect_right(self._starts, a) - 1
        parts = []
        while a < b:
            if i < 0 or i >= len(self._starts):
                raise IOError(f"read of bytes {a}-{b} is outside the fetched ranges")
            s = self._starts[i]
            d = self._data[s]
            if not s <= a < s + len(d):
                raise IOError(f"read of bytes {a}-{b} is outside the fetched ranges")
            e = min(b, s + len(d))
            parts.append(d[a - s:e - s])
            a = e
            i += 1
        return parts[0] if len(parts) == 1 else b"".join(parts)

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        n = max(0, min(n, self.size - self.pos))
        if n == 0:
            return b""
        out = self._slice(self.pos, self.pos + n)
        self.pos += n
        return out

    def readinto(self, buf) -> int:
        b = self.read(len(buf))
        buf[:len(b)] = b
        return len(b)


def chunk_range(col, file_size: int, created_by: str) -> tuple[int, int]:
    """Byte range of one column chunk, computed the way the Arrow Parquet reader does (dictionary page first; the
    PARQUET-816 padding for files written by old parquet-mr)."""
    start = col.data_page_offset
    dpo = col.dictionary_page_offset if col.has_dictionary_page else None
    if dpo and 0 < dpo < start:
        start = dpo
    end = start + col.total_compressed_size
    if "parquet-mr" in (created_by or ""):
        end = min(file_size, end + 100)
    return start, end


def coalesce(ranges, max_gap: int = MAX_GAP) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(ranges):
        if out and a - out[-1][1] <= max_gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def split_pieces(ranges, piece: int = PIECE_BYTES) -> list[tuple[int, int]]:
    out = []
    for a, b in ranges:
        while b - a > piece:
            out.append((a, a + piece))
            a += piece
        out.append((a, b))
    return out


class RemoteParquet:
    """One Parquet file read in place: footer, then the needed column chunks, batch by batch.

    fetch(start, end) -> bytes is the only access to the object (HTTP ranges in production, local bytes in tests).
    fallback (columns): read these instead when some of `leaves` are missing but all of them are in the file (flat
    columns: leaf = column); centres_from then says "geometry" instead of "bbox"."""

    def __init__(self, size: int, fetch, pool: ThreadPoolExecutor, leaves=LEAVES, columns=COLUMNS,
                 batch_bytes: int = BATCH_BYTES, fallback: list[str] | None = None):
        self.size, self.fetch, self.pool = int(size), fetch, pool
        self.columns, self.batch_bytes = columns, batch_bytes
        self.bytes_fetched = 0
        self.fetch_wait = 0.0
        self.src = RangeSource(self.size)
        self.tail_start = max(0, self.size - TAIL_BYTES)
        tail = self._get(self.tail_start, self.size)
        if self.size < 12 or tail[-4:] != b"PAR1":
            raise IOError("not a Parquet file (no PAR1 at the end)")
        flen = int.from_bytes(tail[-8:-4], "little")
        meta_start = self.size - 8 - flen
        if meta_start < self.tail_start:      # a footer longer than the first read: fetch the rest in pieces
            pieces = split_pieces([(meta_start, self.tail_start)], 1 << 20)
            futs = [(a, pool.submit(self._get, a, b)) for a, b in pieces]
            for a, f in futs:
                self.src.add(a, f.result())
            self.tail_start = meta_start
        self.src.add(self.size - len(tail), tail)
        self.pf = pq.ParquetFile(self.src, pre_buffer=False)
        md = self.pf.metadata
        self.num_rows, self.num_row_groups = md.num_rows, md.num_row_groups
        paths = [md.schema.column(j).path for j in range(md.num_columns)]
        self.leaf_paths = paths
        missing = [p for p in leaves if p not in paths]
        self.centres_from = "bbox"
        if missing and fallback is not None and all(p in paths for p in fallback):
            leaves, self.columns, self.centres_from = list(fallback), list(fallback), "geometry"
            missing = []
        if missing:
            raise IOError(f"columns not in the file: {missing}")
        idx = [paths.index(p) for p in leaves]
        self.rg_ranges, self.rg_bytes, self.rg_rows = [], [], []
        for i in range(self.num_row_groups):
            rg = md.row_group(i)
            rr = [chunk_range(rg.column(j), self.size, md.created_by) for j in idx]
            # anything inside the footer tail is already held
            rr = [(a, min(b, self.tail_start)) for a, b in rr if a < self.tail_start]
            self.rg_ranges.append(rr)
            self.rg_bytes.append(sum(b - a for a, b in rr))
            self.rg_rows.append(rg.num_rows)

    def _get(self, a: int, b: int) -> bytes:
        data = self.fetch(a, b)
        if len(data) != b - a:
            raise IOError(f"range {a}-{b}: got {len(data)} bytes")
        self.bytes_fetched += len(data)
        return data

    def batches(self, row_groups=None) -> list[list[int]]:
        out, cur, acc = [], [], 0
        for i in (range(self.num_row_groups) if row_groups is None else row_groups):
            cur.append(int(i))
            acc += self.rg_bytes[i]
            if acc >= self.batch_bytes:
                out.append(cur)
                cur, acc = [], 0
        if cur:
            out.append(cur)
        return out

    def _submit(self, rgs):
        pieces = split_pieces(coalesce([r for i in rgs for r in self.rg_ranges[i]]))
        return [(a, self.pool.submit(self._get, a, b)) for a, b in pieces]

    def iter_tables(self, row_groups=None):
        """Yield (row group indices, pyarrow Table of COLUMNS) for all (or the given) row groups; the next batch
        downloads while this one is used."""
        bs = self.batches(row_groups)
        pending = self._submit(bs[0]) if bs else None
        for k, rgs in enumerate(bs):
            t0 = time.perf_counter()
            for a, f in pending:
                self.src.add(a, f.result())
            self.fetch_wait += time.perf_counter() - t0
            pending = self._submit(bs[k + 1]) if k + 1 < len(bs) else None
            table = self.pf.read_row_groups(rgs, columns=self.columns, use_threads=True)
            self.src.drop_before(self.tail_start)
            yield rgs, table


# ================================================================ districts and the exact point-in-district test
def read_districts_table(path: Path) -> pa.Table:
    """district, state, state_code and WKB geometry of the district table (row order = district index)."""
    t = pq.read_table(path, columns=["district", "state", "state_code", "geometry"])
    geo = json.loads((t.schema.metadata or {}).get(b"geo", b"{}") or b"{}")
    enc = geo.get("columns", {}).get("geometry", {}).get("encoding", "WKB")
    if enc.upper() != "WKB":
        raise SystemExit(f"{path}: geometry encoding {enc} (expected WKB)")
    crs = geo.get("columns", {}).get("geometry", {}).get("crs")
    if crs and (crs.get("id", {}) or {}).get("code") not in (4326, None):
        raise SystemExit(f"{path}: CRS is not EPSG:4326")
    if t.num_rows >= MAX_DISTRICTS:
        raise SystemExit(f"{t.num_rows} districts: raise MAX_DISTRICTS")
    if len(set(t.column("district").to_pylist())) != t.num_rows:
        raise SystemExit(f"{path}: district keys are not unique")
    return t


def districts_digest(t: pa.Table) -> str:
    """SHA-256 of what the parts depend on: district keys, state codes and geometries (WKB), in row order. Parts stay
    valid when districts.parquet is rewritten with the same districts (other columns or file metadata changed)."""
    import hashlib
    h = hashlib.sha256()
    for col in ("district", "state_code"):
        h.update("\x1f".join(map(str, t.column(col).to_pylist())).encode())
        h.update(b"\x1e")
    for chunk in t.column("geometry").chunks:
        for v in chunk:
            h.update(len(v.as_py()).to_bytes(8, "little"))
            h.update(v.as_py())
    return h.hexdigest()


def geoms_from_table(t: pa.Table, rows=None) -> np.ndarray:
    col = t.column("geometry")
    vals = col.to_pylist() if rows is None else col.take(pa.array(rows, pa.int64())).to_pylist()
    return shapely.from_wkb(np.array(vals, dtype=object))


class DistrictLocator:
    """District of points, with exactly the result of shapely `within` against the district polygons (edd05b6's
    STRtree.query(points, predicate="within")), but fast.

    Each 0.01 degree cell of the national grid (india_common) that holds a point is classified once: OUTSIDE (its box,
    grown by EPS_DEG, touches no polygon: every point in it is in no district), a district (the grown box lies strictly
    inside that polygon - shapely contains_properly - and touches no other: every point in it is in that district's
    interior and in no other), or MIXED. Only the points of MIXED cells are tested one by one (prepared contains_xy,
    which equals `within` for a point). A point in the interior of more than one polygon (overlapping districts, which
    districts.parquet must not have) gets the lowest district index and is counted in `ambiguous`.
    ids: the global district index of each geometry."""

    def __init__(self, geoms: np.ndarray, ids):
        self.geoms = np.asarray(geoms, dtype=object)
        self.ids = np.asarray(ids, dtype=np.int32)
        self.ambiguous = 0
        self.exact_points = 0
        self.seconds = 0.0
        if len(self.geoms) == 0:
            self.tree = None
            return
        shapely.prepare(self.geoms)
        self.tree = shapely.STRtree(self.geoms)
        x0, y0, x1, y1 = shapely.total_bounds(self.geoms)
        ix0, iy0 = ic.cell_index(x0, y0)
        ix1, iy1 = ic.cell_index(x1, y1)
        self.ix0, self.iy0 = int(ix0) - 1, int(iy0) - 1
        self.status = np.full((int(iy1) - self.iy0 + 2, int(ix1) - self.ix0 + 2), UNKNOWN, np.int32)

    def _classify(self, cx: np.ndarray, cy: np.ndarray) -> None:
        gx, gy = cx + self.ix0, cy + self.iy0
        bx0 = ic.LON0 + gx * ic.GRID_DEG - EPS_DEG
        by0 = ic.LAT0 + gy * ic.GRID_DEG - EPS_DEG
        boxes = shapely.box(bx0, by0, bx0 + ic.GRID_DEG + 2 * EPS_DEG, by0 + ic.GRID_DEG + 2 * EPS_DEG)
        bi, gi = self.tree.query(boxes)
        hit = shapely.intersects(self.geoms[gi], boxes[bi])
        bi, gi = bi[hit], gi[hit]
        n = np.bincount(bi, minlength=len(boxes))
        st = np.full(len(boxes), MIXED, np.int32)
        st[n == 0] = OUTSIDE
        one = n[bi] == 1
        if one.any():
            inside = shapely.contains_properly(self.geoms[gi[one]], boxes[bi[one]])
            st[bi[one][inside]] = gi[one][inside]
        self.status[cy, cx] = st

    def _exact(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        out = np.full(len(x), -1, np.int32)
        pi, gi = self.tree.query(shapely.points(x, y))
        hit = shapely.contains_xy(self.geoms[gi], x[pi], y[pi])
        pi, gi = pi[hit], gi[hit]
        if len(pi):
            order = np.lexsort((gi, pi))          # per point, lowest local index first
            pi, gi = pi[order], gi[order]
            first = np.r_[True, pi[1:] != pi[:-1]]
            self.ambiguous += int((~first).sum())
            out[pi[first]] = gi[first]
        return out

    def locate(self, x, y) -> np.ndarray:
        """Global district index of each point, -1 where it is in no district (or is not a finite point)."""
        t0 = time.perf_counter()
        x, y = np.asarray(x, float), np.asarray(y, float)
        out = np.full(len(x), -1, np.int32)
        if self.tree is None or len(x) == 0:
            return out
        ok = np.flatnonzero(np.isfinite(x) & np.isfinite(y))
        ix, iy = ic.cell_index(x[ok], y[ok])
        cx, cy = ix - self.ix0, iy - self.iy0
        inr = (cx >= 0) & (cy >= 0) & (cx < self.status.shape[1]) & (cy < self.status.shape[0])
        ok, cx, cy = ok[inr], cx[inr], cy[inr]          # points beyond every polygon's bounds stay -1
        st = self.status[cy, cx]
        unk = st == UNKNOWN
        if unk.any():
            flat = np.unique(cy[unk].astype(np.int64) * self.status.shape[1] + cx[unk])
            self._classify(flat % self.status.shape[1], flat // self.status.shape[1])
            st = self.status[cy, cx]
        local = np.full(len(ok), -1, np.int32)
        inside = st >= 0
        local[inside] = st[inside]
        mixed = np.flatnonzero(st == MIXED)
        if len(mixed):
            local[mixed] = self._exact(x[ok[mixed]], y[ok[mixed]])
            self.exact_points += len(mixed)
        found = local >= 0
        out[ok[found]] = self.ids[local[found]]
        self.seconds += time.perf_counter() - t0
        return out


def locate_plain(geoms: np.ndarray, x, y) -> np.ndarray:
    """Reference rule (edd05b6): STRtree(geoms).query(points, predicate="within"); index of the polygon, -1 if none."""
    tree = shapely.STRtree(geoms)
    pi, gi = tree.query(shapely.points(np.asarray(x, float), np.asarray(y, float)), predicate="within")
    out = np.full(len(x), -1, np.int64)
    out[pi] = gi
    return out


# ================================================================ S2 cells of the files
def s2_cell_polygon(s2, densify: int = 16) -> shapely.Polygon:
    """The S2 cell of a file as a lon/lat polygon; its edges are great-circle arcs, so each is densified."""
    import s2sphere
    cell = s2sphere.Cell(s2sphere.CellId(int(s2) % (1 << 64)))
    v = np.array([[cell.get_vertex(k)[i] for i in range(3)] for k in range(4)], float)
    pts = []
    for k in range(4):
        a, b = v[k], v[(k + 1) % 4]
        for t in np.linspace(0, 1, densify, endpoint=False):
            p = a * (1 - t) + b * t
            p /= np.linalg.norm(p)
            pts.append((np.degrees(np.arctan2(p[1], p[0])), np.degrees(np.arctan2(p[2], np.hypot(p[0], p[1])))))
    return shapely.Polygon(pts)


def file_regions(files: list[dict], margin: float = CELL_MARGIN_DEG) -> np.ndarray:
    """Each file's S2 cell grown by `margin` degrees: the area its footprints' bbox centres can lie in."""
    return np.array([s2_cell_polygon(f["s2"]).buffer(margin) for f in files], dtype=object)


def file_district_map(files: list[dict], dt: pa.Table, margin: float = CELL_MARGIN_DEG) -> dict[str, list[int]]:
    """For every file (by fid): the indices of the districts that meet its grown S2 cell."""
    geoms = geoms_from_table(dt)
    shapely.prepare(geoms)
    tree = shapely.STRtree(geoms)
    regions = file_regions(files, margin)
    fi, di = tree.query(regions, predicate="intersects")
    out = {fid(f): [] for f in files}
    for a, b in zip(fi.tolist(), di.tolist()):
        out[fid(files[a])].append(b)
    del geoms, tree
    gc.collect()
    return {k: sorted(v) for k, v in out.items()}


# ================================================================ binning and per-batch aggregation
def cut_left_closed(v, bins) -> np.ndarray:
    """Index of the interval [bins[i], bins[i+1]) holding each value; -1 for NaN, below the first edge or at/above the
    last edge. The same as pandas.cut(v, bins, right=False) codes."""
    v = np.asarray(v, float)
    i = np.searchsorted(np.asarray(bins, float), v, side="right") - 1
    i[(i < 0) | (i >= len(bins) - 1) | np.isnan(v)] = -1
    return i.astype(np.int64)


def table_arrays(t: pa.Table, source_codes: dict[str, int]):
    """numpy columns of a batch: source code (-1 for none), confidence, area, bbox (NaN for nulls)."""
    col = t.column("bf_source").combine_chunks()
    enc = col if pa.types.is_dictionary(col.type) else pc.dictionary_encode(col)
    names = enc.dictionary.to_pylist()
    for n in names:
        source_codes.setdefault(n, len(source_codes))
    if len(source_codes) > 63:
        raise ValueError(f"more than 63 bf_source values: {list(source_codes)[:5]}...")
    remap = np.array([source_codes[n] for n in names] + [-1], np.int64)
    idx = enc.indices.fill_null(len(names)).to_numpy(zero_copy_only=False).astype(np.int64)
    src = remap[idx]

    def num(a):
        return np.asarray(pc.cast(a, pa.float64()).to_numpy(zero_copy_only=False), float)

    return (src, num(t.column("confidence")), num(t.column("area_in_meters"))) + bbox_arrays(t)


def bbox_arrays(t: pa.Table) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """xmin, ymin, xmax, ymax of each row: the bbox column, or - in a file without it - the bounds of the WKB geometry
    (VIDA's bbox is exactly those bounds). NaN for a null or empty geometry; a WKB that cannot be parsed is an error."""
    if "bbox" in t.column_names:
        bb = t.column("bbox")
        return tuple(np.asarray(pc.cast(pc.struct_field(bb, k), pa.float64()).to_numpy(zero_copy_only=False), float)
                     for k in ("xmin", "ymin", "xmax", "ymax"))
    b = shapely.bounds(shapely.from_wkb(t.column("geometry").to_numpy(zero_copy_only=False)))
    return b[:, 0].copy(), b[:, 1].copy(), b[:, 2].copy(), b[:, 3].copy()


def border_row_groups(md: pq.FileMetaData, loc: "DistrictLocator") -> list[int]:
    """Row groups that can hold a footprint whose bbox centre lies in a district of loc. A centre (xmin + xmax) / 2,
    (ymin + ymax) / 2 lies in the closed box [min xmin, max xmax] x [min ymin, max ymax] of its row group's bbox
    statistics; a row group is kept when that box (grown by EPS_DEG, so it is never degenerate) meets a district
    polygon. Without bbox columns or with incomplete statistics every row group is kept."""
    paths = [md.schema.column(j).path for j in range(md.num_columns)]
    n = md.num_row_groups
    if loc.tree is None:
        return []
    if not all(p in paths for p in BBOX_LEAVES):
        return list(range(n))
    jx = [paths.index(p) for p in BBOX_LEAVES]
    b = np.empty((n, 4), float)
    for r in range(n):
        st = [md.row_group(r).column(j).statistics for j in jx]
        v = [st[0].min, st[1].min, st[2].max, st[3].max] if all(s is not None and s.has_min_max for s in st) else []
        b[r] = v if len(v) == 4 and np.isfinite(v).all() else (-181.0, -91.0, 181.0, 91.0)
    boxes = shapely.box(b[:, 0] - EPS_DEG, b[:, 1] - EPS_DEG, b[:, 2] + EPS_DEG, b[:, 3] + EPS_DEG)
    return sorted(set(loc.tree.query(boxes, predicate="intersects")[0].tolist()))


def _sum_by(key: np.ndarray, area: np.ndarray) -> pd.DataFrame:
    g = pd.DataFrame({"k": key, "a": area}).groupby("k", sort=False)["a"].agg(["size", "sum"])
    return g.rename(columns={"size": "count", "sum": "area_m2"})


def aggregate(src, conf, area, xmin, ymin, xmax, ymax, district) -> dict:
    """All per-file outputs of one batch, with integer codes. district: global district index per row (-1 = none).

    bins: key ((d * 8 + area_bin) * 8 + conf_bin) * 64 + source -> count, area_m2 (rows with every key defined, as
          pandas groupby drops NaN keys in the edd05b6 code)
    grid: key ((cell_id * MAX_DISTRICTS + d) * 8 + area_cls) * 8 + conf_cls -> count, area_m2
    all:  key cell_id * MAX_DISTRICTS + d -> count
    big:  rows (d, area, conf, source, lon, lat, bbox) of footprints >= BIG_MIN_M2 passing the grid filter"""
    keep = np.flatnonzero(district >= 0)
    x = (xmin[keep] + xmax[keep]) / 2
    y = (ymin[keep] + ymax[keep]) / 2
    d = district[keep].astype(np.int64)
    a, c, s = area[keep], np.where(np.isnan(conf[keep]), -1.0, conf[keep]), src[keep]
    cid = ic.cell_id(x, y).astype(np.int64)
    a_bin, c_bin = cut_left_closed(a, AREA_BINS), cut_left_closed(c, CONF_BINS)
    ok_b = (a_bin >= 0) & (c_bin >= 0) & (s >= 0)
    bins = _sum_by((((d * 8 + a_bin) * 8 + c_bin) * 64 + s)[ok_b], a[ok_b])
    g_cls = cut_left_closed(a, GRID_AREA_BINS)
    ok = (g_cls >= 0) & (c_bin != LOW_CONF)          # edd05b6: area_cls.notna() & (conf_cls != "<0.65")
    ok_g = ok & (c_bin >= 0)                         # ... and groupby drops a NaN conf_cls (confidence >= 10)
    grid = _sum_by((((cid * MAX_DISTRICTS + d) * 8 + g_cls) * 8 + c_bin)[ok_g], a[ok_g])
    allk = pd.Series(cid * MAX_DISTRICTS + d).value_counts(sort=False)
    big = np.flatnonzero(ok & (a >= BIG_MIN_M2))
    bigdf = pd.DataFrame({"d": d[big], "area_in_meters": a[big], "confidence": conf[keep][big], "source": s[big],
                          "lon": x[big], "lat": y[big], "xmin": xmin[keep][big], "ymin": ymin[keep][big],
                          "xmax": xmax[keep][big], "ymax": ymax[keep][big]})
    return {"bins": bins, "grid": grid, "all": allk, "big": bigdf, "rows": len(district), "rows_in": len(keep),
            "bins_dropped": int(len(keep) - ok_b.sum())}


def finish_parts(acc: dict, names: np.ndarray, sources: list[str]) -> dict[str, pd.DataFrame]:
    """Combine the batch aggregates of one file and decode the keys to the labelled columns."""
    out = {}
    b = pd.concat(acc["bins"]).groupby(level=0).sum() if acc["bins"] else pd.DataFrame(columns=["count", "area_m2"])
    k = b.index.to_numpy(np.int64)
    out["bins"] = pd.DataFrame({
        "district": names[k // (8 * 8 * 64)], "area_bin": np.array(AREA_LAB)[(k // (8 * 64)) % 8],
        "conf_bin": np.array(CONF_LAB)[(k // 64) % 8], "bf_source": np.array(sources + [""], object)[k % 64],
        "count": b["count"].to_numpy(np.int64), "area_m2": b["area_m2"].to_numpy(float)})
    g = pd.concat(acc["grid"]).groupby(level=0).sum() if acc["grid"] else pd.DataFrame(columns=["count", "area_m2"])
    k = g.index.to_numpy(np.int64)
    out["grid"] = pd.DataFrame({
        "cell_id": k // (64 * MAX_DISTRICTS), "district": names[(k // 64) % MAX_DISTRICTS],
        "area_cls": np.array(GRID_AREA_LAB)[(k // 8) % 8], "conf_cls": np.array(CONF_LAB)[k % 8],
        "count": g["count"].to_numpy(np.int64), "area_m2": g["area_m2"].to_numpy(float)})
    s = pd.concat(acc["all"]).groupby(level=0).sum() if acc["all"] else pd.Series(dtype=np.int64)
    k = s.index.to_numpy(np.int64)
    out["all"] = pd.DataFrame({"cell_id": k // MAX_DISTRICTS, "district": names[k % MAX_DISTRICTS],
                               "all_footprints": s.to_numpy(np.int64)})
    big = pd.concat(acc["big"], ignore_index=True) if acc["big"] else pd.DataFrame(columns=["d", "source"])
    big.insert(0, "district", names[big.pop("d").to_numpy(np.int64)])
    big.insert(3, "bf_source", np.array(sources + [""], object)[big.pop("source").to_numpy(np.int64)])
    out["big"] = big.reindex(columns=BIG_COLUMNS)
    for name, df in out.items():
        sort = ["district"] + [c for c in ("cell_id", "area_bin", "conf_bin", "area_cls", "conf_cls", "bf_source")
                               if c in df.columns]
        if name == "big":
            sort = ["district", "area_in_meters", "lat", "lon"]
        out[name] = df.sort_values(sort, kind="mergesort").reset_index(drop=True)
    return out


# ================================================================ one file
_DT_CACHE: dict = {}


def _districts(path: str, sha: str) -> pa.Table:
    if _DT_CACHE.get("key") != (path, sha):
        _DT_CACHE.clear()
        _DT_CACHE.update(key=(path, sha), table=read_districts_table(Path(path)))
    return _DT_CACHE["table"]


def part_paths(parts: Path, s2: str) -> dict[str, Path]:
    """Part files of one file id (fid: the S2 cell for IND, <ISO>-<s2> for another partition); `rows` is written for
    other partitions only."""
    paths = {k: parts / f"{s2}.{k}.parquet" for k in ("bins", "grid", "all", "big", "rows")}
    return paths | {"done": parts / f"{s2}.done.json"}


def read_done(parts: Path, s2: str) -> dict | None:
    p = part_paths(parts, s2)["done"]
    return json.loads(p.read_text()) if p.exists() else None


def is_done(marker: dict | None, f: dict, ddigest: str) -> bool:
    ok = bool(marker) and marker.get("etag") == f["etag"] and marker.get("districts_digest") == ddigest \
        and marker.get("parts_version") == PARTS_VERSION
    if ok and is_neighbour(f):
        ok = marker.get("nb_version") == NB_VERSION and marker.get("key") == f["key"]
    return ok


def process_file(f: dict, district_rows: list[int], districts_path: str, ddigest: str, parts: str,
                 conns: int = CONNS, batch_bytes: int = BATCH_BYTES, fetch=None) -> dict:
    """Read one file in place and write its parts and done marker. district_rows: indices of the districts that meet
    the file's grown S2 cell (others are loaded only if a point lies outside that region). fetch (tests): the
    bytes source (default: HTTP range requests to the object).

    A file of another partition (is_neighbour) is read only in its border_row_groups, against every district, and
    also writes the rows inside districts (<id>.rows.parquet)."""
    t_start = time.perf_counter()
    nb = is_neighbour(f)
    parts = Path(parts)
    parts.mkdir(parents=True, exist_ok=True)
    paths = part_paths(parts, fid(f))
    for p in paths.values():
        p.unlink(missing_ok=True)
    dt = _districts(districts_path, ddigest)
    names = np.array(dt.column("district").to_pylist() + [""], dtype=object)
    region = s2_cell_polygon(f["s2"]).buffer(CELL_MARGIN_DEG)
    shapely.prepare(region)
    if nb:          # row groups are chosen against every district, so every point is located against all of them
        near = far = DistrictLocator(geoms_from_table(dt), np.arange(dt.num_rows))
    else:
        near = DistrictLocator(geoms_from_table(dt, district_rows), district_rows)
        far = None
    url = obj_url(f["key"])
    fetch = fetch or (lambda a, b: fetch_range(url, a, b, f["etag"]))
    acc = {"bins": [], "grid": [], "all": [], "big": []}
    kept_rows: list[pd.DataFrame] = []
    stats = dict(rows=0, rows_in=0, bins_dropped=0, outside_margin=0, outside_margin_in_district=0,
                 decode_s=0.0, aggregate_s=0.0)
    sources: dict[str, int] = {}
    with ThreadPoolExecutor(conns) as pool:
        rp = RemoteParquet(f["bytes"], fetch, pool, batch_bytes=batch_bytes, fallback=GEOM_COLUMNS)
        rgs = border_row_groups(rp.pf.metadata, far) if nb else list(range(rp.num_row_groups))
        it = rp.iter_tables(rgs)
        while True:
            t0, w0 = time.perf_counter(), rp.fetch_wait
            try:
                _, table = next(it)
            except StopIteration:
                break
            src, conf, area, xmin, ymin, xmax, ymax = table_arrays(table, sources)
            del table
            stats["decode_s"] += time.perf_counter() - t0 - (rp.fetch_wait - w0)
            x, y = (xmin + xmax) / 2, (ymin + ymax) / 2
            fin = np.isfinite(x) & np.isfinite(y)
            inreg = np.zeros(len(x), bool)
            inreg[fin] = shapely.contains_xy(region, x[fin], y[fin])
            d = near.locate(np.where(inreg, x, np.nan), np.where(inreg, y, np.nan))
            out_idx = np.flatnonzero(fin & ~inreg)
            if len(out_idx):                  # beyond the margin: test against every district (exact, rare)
                if far is None:
                    far = DistrictLocator(geoms_from_table(dt), np.arange(dt.num_rows))
                d[out_idx] = far.locate(x[out_idx], y[out_idx])
                stats["outside_margin"] += len(out_idx)
                stats["outside_margin_in_district"] += int((d[out_idx] >= 0).sum())
            t1 = time.perf_counter()
            r = aggregate(src, conf, area, xmin, ymin, xmax, ymax, d)
            for k in acc:
                acc[k].append(r[k])
            for k in ("rows", "rows_in", "bins_dropped"):
                stats[k] += r[k]
            if nb:
                k = np.flatnonzero(d >= 0)
                kept_rows.append(pd.DataFrame({"d": d[k], "source": src[k], "confidence": conf[k],
                                               "area_in_meters": area[k], "xmin": xmin[k], "ymin": ymin[k],
                                               "xmax": xmax[k], "ymax": ymax[k]}))
            stats["aggregate_s"] += time.perf_counter() - t1
    if not acc["bins"]:             # no row group read (a file of another partition far from every district)
        e = np.empty(0, float)
        r = aggregate(np.empty(0, np.int64), e, e, e, e, e, e, np.empty(0, np.int32))
        for k in acc:
            acc[k].append(r[k])
    # row accounting: every row of the row groups read was read once, and every row inside a district is in the parts
    want = sum(rp.rg_rows[i] for i in rgs)
    if want != stats["rows"] or (not nb and rp.num_rows != stats["rows"]):
        raise IOError(f"{fid(f)}: read {stats['rows']} rows, the footer says {want} in the row groups read "
                      f"({rp.num_rows} in the file)")
    src_names = sorted(sources, key=sources.get)
    res = finish_parts(acc, names, src_names)
    if int(res["all"]["all_footprints"].sum()) != stats["rows_in"] \
            or int(res["bins"]["count"].sum()) + stats["bins_dropped"] != stats["rows_in"]:
        raise AssertionError(f"{fid(f)}: part totals differ from the {stats['rows_in']} rows inside districts")
    if nb:
        kr = pd.concat(kept_rows, ignore_index=True) if kept_rows else pd.DataFrame(columns=["d", "source"])
        kr.insert(0, "district", names[kr.pop("d").to_numpy(np.int64)])
        kr.insert(1, "bf_source", np.array(src_names + [""], object)[kr.pop("source").to_numpy(np.int64)])
        res["rows"] = kr.reindex(columns=ROWS_COLUMNS).astype(
            {c: float for c in ROWS_COLUMNS[2:]}).sort_values(["district", "ymin", "xmin"], kind="mergesort")
        if len(res["rows"]) != stats["rows_in"]:
            raise AssertionError(f"{fid(f)}: {len(res['rows'])} rows kept, {stats['rows_in']} inside districts")
    for k, df in res.items():
        tmp = paths[k].with_suffix(".tmp")
        df.to_parquet(tmp, index=False, compression="zstd")
        os.replace(tmp, paths[k])
    locs = [near] if far is None or far is near else [near, far]
    marker = {
        "s2": f["s2"], "key": f["key"], "etag": f["etag"], "bytes": f["bytes"], "last_modified": f["last_modified"],
        "parts_version": PARTS_VERSION, "districts_digest": ddigest, "processed": now_iso(),
        "row_groups": rp.num_row_groups, "rows": stats["rows"], "rows_in_districts": stats["rows_in"],
        "rows_not_in_bins": stats["bins_dropped"], "bytes_fetched": rp.bytes_fetched,
        "outside_margin": stats["outside_margin"], "outside_margin_in_district": stats["outside_margin_in_district"],
        "ambiguous_points": sum(lc.ambiguous for lc in locs),
        "exact_tested_points": sum(lc.exact_points for lc in locs),
        "sources": src_names, "districts_near": len(district_rows), "centres_from": rp.centres_from,
        "seconds": round(time.perf_counter() - t_start, 2), "fetch_wait_s": round(rp.fetch_wait, 2),
        "decode_s": round(stats["decode_s"], 2), "pip_s": round(sum(lc.seconds for lc in locs), 2),
        "aggregate_s": round(stats["aggregate_s"], 2),
    }
    if nb:
        marker.update(id=fid(f), partition=f["partition"], nb_version=NB_VERSION, rows_file=rp.num_rows,
                      row_groups_read=len(rgs),
                      row_group_rule="bbox statistics box (grown by EPS_DEG) meets a district; every row group "
                                     "when the file has no bbox columns")
    tmp = paths["done"].with_suffix(".tmp")
    tmp.write_text(json.dumps(marker, indent=1))
    os.replace(tmp, paths["done"])
    return marker


def _worker(args):
    return process_file(*args)


# ================================================================ selection, run, merge
def district_meta(dt: pa.Table) -> pd.DataFrame:
    return pd.DataFrame({"district": dt.column("district").to_pylist(), "state": dt.column("state").to_pylist(),
                         "state_code": dt.column("state_code").to_pylist()})


def parse_states(s: str | None) -> list[str]:
    if not s:
        return list(ic.STATE_CODES)
    codes = [c.strip().upper() for c in s.split(",") if c.strip()]
    bad = [c for c in codes if c not in ic.STATE_CODES]
    if bad:
        raise SystemExit(f"unknown state codes {bad}; use the ISO codes of india_common.STATES")
    return codes


def file_map(files: list[dict], dt: pa.Table, ddigest: str, roof_dir: Path) -> dict[str, list[int]]:
    """files (by fid) -> district indices, cached in <roof_dir>/file_districts.json for this district table and
    these files."""
    cache = roof_dir / "file_districts.json"
    sig = {"districts_digest": ddigest, "margin_deg": CELL_MARGIN_DEG, "files": {fid(f): f["etag"] for f in files}}
    if cache.exists():
        c = json.loads(cache.read_text())
        if c.get("sig") == sig:
            return c["map"]
    t0 = time.perf_counter()
    m = file_district_map(files, dt)
    roof_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"sig": sig, "map": m}))
    print(f"file-district map: {len(m)} files, {sum(map(len, m.values()))} pairs ({time.perf_counter() - t0:.1f} s)")
    return m


def select(files: list[dict], fmap: dict, meta: pd.DataFrame, states: list[str]) -> list[dict]:
    want = set(np.flatnonzero(meta["state_code"].isin(states).to_numpy()).tolist())
    return [f for f in files if want.intersection(fmap[fid(f)])]


def run(args) -> None:
    dpath = Path(args.districts)
    dt = read_districts_table(dpath)
    dsha = districts_digest(dt)
    _, nbl, files = load_files(args.listing, dsha)
    if nbl is None:
        print(f"note: {nb_listing_path(args.listing)} not found: footprints of Indian districts filed under other "
              f"partitions are not read (run `list-neighbours`)")
    meta = district_meta(dt)
    fmap = file_map(files, dt, dsha, args.proc_dir)
    states = parse_states(args.states)
    todo = select(files, fmap, meta, states)
    parts = args.proc_dir / "parts"
    redo = [f for f in todo if not is_done(read_done(parts, fid(f)), f, dsha)]
    if args.limit:
        redo = redo[:args.limit]
    nb = sum(f["bytes"] for f in todo)
    n_nb = sum(is_neighbour(f) for f in todo)
    print(f"states {','.join(states)}: {len(todo)} files ({len(todo) - n_nb} IND, {n_nb} other partitions: border "
          f"row groups only; {nb / 1e9:.2f} GB whole), {len(todo) - len(redo)} done, "
          f"{len(redo)} to read with {args.workers} worker(s) x {args.conns} connections")
    if not redo:
        record_run_provenance(args, files, nbl, dsha)
        return
    redo.sort(key=lambda f: -f["bytes"])          # biggest first: the slowest file does not start last
    t0 = time.perf_counter()
    tot = {"bytes": 0, "rows": 0, "pip": 0.0}
    jobs = [(f, fmap[fid(f)], str(dpath), dsha, str(parts), args.conns, args.batch_mb << 20) for f in redo]
    del dt
    gc.collect()

    def report(m, k):
        tot["bytes"] += m["bytes_fetched"]
        tot["rows"] += m["rows"]
        tot["pip"] += m["pip_s"]
        el = time.perf_counter() - t0
        rg = f" ({m['row_groups_read']}/{m['row_groups']} row groups)" if "row_groups_read" in m else ""
        print(f"[{k}/{len(jobs)}] {m.get('id', m['s2'])}: {m['rows']:,} rows{rg} ({m['rows_in_districts']:,} in "
              f"districts), "
              f"{m['bytes_fetched'] / 1e6:.1f} of {m['bytes'] / 1e6:.1f} MB in {m['seconds']:.0f} s "
              f"(wait {m['fetch_wait_s']:.0f}, decode {m['decode_s']:.0f}, pip {m['pip_s']:.0f}, "
              f"agg {m['aggregate_s']:.0f})"
              f"{' OUTSIDE MARGIN ' + str(m['outside_margin']) if m['outside_margin'] else ''}"
              f"{' AMBIGUOUS ' + str(m['ambiguous_points']) if m['ambiguous_points'] else ''} | total "
              f"{tot['bytes'] / 1e9:.2f} GB, {tot['bytes'] / 1e6 / el:.2f} MB/s, {tot['rows'] / el:,.0f} rows/s",
              flush=True)

    if args.workers <= 1:
        for k, j in enumerate(jobs, 1):
            report(process_file(*j), k)
    else:
        import multiprocessing as mp
        with ProcessPoolExecutor(args.workers, mp_context=mp.get_context("spawn")) as ex:
            futs = [ex.submit(_worker, j) for j in jobs]
            for k, fu in enumerate(as_completed(futs), 1):
                report(fu.result(), k)
    el = time.perf_counter() - t0
    print(f"read {len(jobs)} files: {tot['bytes'] / 1e9:.2f} GB in {el / 60:.1f} min = "
          f"{tot['bytes'] / 1e6 / el:.2f} MB/s, {tot['rows']:,} rows = {tot['rows'] / el:,.0f} rows/s; "
          f"point-in-district {tot['pip']:.0f} s (summed over files)")
    record_run_provenance(args, files, nbl, dsha)


def record_run_provenance(args, files: list[dict], nbl: dict | None, dsha: str) -> None:
    """After a run: what was read from each other-partition file goes into the neighbour listing."""
    if nbl is None:
        return
    parts = args.proc_dir / "parts"
    markers = {fid(f): read_done(parts, fid(f)) for f in nbl["files"]}
    done = {fid(f) for f in nbl["files"] if is_done(markers[fid(f)], f, dsha)}
    record_neighbour_provenance(args.listing, nbl, markers, done)
    print(f"other partitions: {len(done)} of {len(nbl['files'])} files done, "
          f"{sum(markers[i]['rows_in_districts'] for i in done):,} footprints inside districts "
          f"-> {nb_listing_path(args.listing)}")


LABELS = {"area_bin": AREA_LAB, "conf_bin": CONF_LAB, "area_cls": GRID_AREA_LAB, "conf_cls": CONF_LAB}


def _packed_sum(parts: Path, s2s: list[str], kind: str, keys: list[str], cats: dict[str, list], cols: list[str],
                keep: set[str], cell_range: tuple[int, int] | None = None) -> pd.DataFrame:
    """Sum cols over keys across the parts of one kind (a cell or bin can come from two files that meet at an S2 cell
    edge), in bounded memory: each part is read once and its keys packed into one int64 (an integer key first, then
    categorical keys on the fixed categories `cats`); one sort and np.add.reduceat do the rest. The result is sorted by
    the keys (categories in the order given) and holds them as categoricals. cell_range (lo, hi): only cell_id in
    [lo, hi)."""
    packed, vals = [], {c: [] for c in cols}
    for s2 in s2s:
        df = pd.read_parquet(part_paths(parts, s2)[kind], columns=keys + cols)
        if cell_range is not None:
            df = df[(df["cell_id"] >= cell_range[0]) & (df["cell_id"] < cell_range[1])]
        df = df[df["district"].isin(keep)]
        if df.empty:
            continue
        key = None
        for k in keys:
            if k in cats:
                v = pd.Categorical(df[k], categories=cats[k]).codes.astype(np.int64)
                if (v < 0).any():
                    raise ValueError(f"{s2}.{kind}: {k} value outside {cats[k][:5]}...")
                key = v if key is None else key * len(cats[k]) + v
            else:
                key = df[k].to_numpy(np.int64)
        packed.append(key)
        for c in cols:
            vals[c].append(df[c].to_numpy())
    if not packed:
        return pd.DataFrame({k: pd.Categorical([], categories=cats[k]) if k in cats else np.array([], np.int64)
                             for k in keys} | {c: np.array([], float) for c in cols})
    key = np.concatenate(packed)
    del packed
    order = np.argsort(key, kind="stable")
    key = key[order]
    start = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    sums = {c: np.add.reduceat(np.concatenate(vals[c])[order], start) for c in cols}
    del order, vals
    k = key[start]
    del key
    out = {}
    for name in reversed(keys[1:]):
        n = len(cats[name])
        out[name] = pd.Categorical.from_codes(k % n, categories=cats[name])
        k = k // n
    out[keys[0]] = pd.Categorical.from_codes(k, categories=cats[keys[0]]) if keys[0] in cats else k
    return pd.DataFrame({c: out[c] for c in keys} | sums)


def _top_big(parts: Path, s2s: list[str], keep: set[str], top_n: int) -> pd.DataFrame:
    """The top_n largest roofs per district (ties: lat, then lon), largest first. Each part is cut to its own top_n per
    district first; with this total order that loses nothing."""
    def top(df):
        df = df.iloc[np.lexsort((df["lon"].to_numpy(), df["lat"].to_numpy(), -df["area_in_meters"].to_numpy()))]
        return df[df.groupby("district", sort=False).cumcount() < top_n]
    frames = []
    for s2 in s2s:
        df = pd.read_parquet(part_paths(parts, s2)["big"])
        df = df[df["district"].isin(keep)]
        if len(df):
            frames.append(top(df.astype({"district": str, "bf_source": str})))
    if not frames:
        return pd.DataFrame(columns=BIG_COLUMNS)
    return top(pd.concat(frames, ignore_index=True)).reindex(columns=BIG_COLUMNS).reset_index(drop=True)


def completeness(files: list[dict], fmap: dict, markers: dict, dsha: str, meta: pd.DataFrame):
    """Per district: the files (IND and other partitions) whose grown S2 cell meets it, how many are done, and
    complete = all of them done. Returns (table, done ids in listing order, stale ids)."""
    done = [fid(f) for f in files if is_done(markers[fid(f)], f, dsha)]
    done_set = set(done)
    stale = [fid(f) for f in files if markers[fid(f)] and fid(f) not in done_set]
    other = {fid(f) for f in files if is_neighbour(f)}
    need: dict[int, list[str]] = {}
    for f in files:
        for d in fmap[fid(f)]:
            need.setdefault(d, []).append(fid(f))
    comp = meta.copy()
    n = range(len(meta))
    comp["files_needed"] = [len(need.get(i, [])) for i in n]
    comp["files_done"] = [sum(s in done_set for s in need.get(i, [])) for i in n]
    comp["other_files_needed"] = [sum(s in other for s in need.get(i, [])) for i in n]
    comp["other_files_done"] = [sum(s in other and s in done_set for s in need.get(i, [])) for i in n]
    comp["complete"] = comp["files_needed"] == comp["files_done"]
    return comp, done, stale


def merge(args) -> dict:
    dpath = Path(args.districts)
    dt = read_districts_table(dpath)
    dsha = districts_digest(dt)
    listing, nbl, files = load_files(args.listing, dsha)
    meta = district_meta(dt)
    fmap = file_map(files, dt, dsha, args.proc_dir)
    del dt
    parts = args.proc_dir / "parts"
    markers = {fid(f): read_done(parts, fid(f)) for f in files}
    comp, done, stale = completeness(files, fmap, markers, dsha, meta)
    done_set = set(done)
    nb_done = [fid(f) for f in files if is_neighbour(f) and fid(f) in done_set]
    states = parse_states(args.states)
    out_d = comp[comp["state_code"].isin(states) & (comp["complete"] | args.include_incomplete)]
    keep = sorted(out_d["district"])
    n_nb = len(nbl["files"]) if nbl else 0
    print(f"merge: {len(done)} of {len(files)} files done ({len(done) - len(nb_done)} of {len(files) - n_nb} IND, "
          f"{len(nb_done)} of {n_nb} other partitions{'' if nbl else ': no neighbour listing'}; {len(stale)} stale "
          f"parts ignored); {int(comp['complete'].sum())} of {len(comp)} districts complete; writing {len(keep)} "
          f"districts ({'complete only' if not args.include_incomplete else 'incomplete ones included'}) "
          f"of states {','.join(states)}")

    app, proc = args.app_dir, args.proc_dir
    app.mkdir(parents=True, exist_ok=True)
    keep_set = set(keep)
    sources = sorted({x for s2 in done for x in markers[s2].get("sources", [])})
    # 1. district bins (rows sorted by the label strings, as edd05b6 wrote them)
    keys = ["district", "area_bin", "conf_bin", "bf_source"]
    bins = _packed_sum(parts, done, "bins", keys, {"district": keep, "area_bin": AREA_LAB, "conf_bin": CONF_LAB,
                                                   "bf_source": sources}, ["count", "area_m2"], keep_set)
    bins = bins.astype({k: str for k in keys}).sort_values(keys).reset_index(drop=True)
    bins = bins.astype({"count": "int64", "area_m2": "float64"})
    bins.to_csv(app / "building_bins.csv", index=False)
    # 2. rooftop grid; label columns dictionary-encoded (pandas categoricals), as in the edd05b6 app file
    # (in cell_id bands of about MERGE_BAND_ROWS part rows each, so all of India merges in bounded memory)
    gk = ["cell_id", "district", "area_cls", "conf_cls"]
    gcats = {"district": keep, "area_cls": GRID_AREA_LAB, "conf_cls": CONF_LAB}
    ids = [pd.read_parquet(part_paths(parts, s2)["grid"], columns=["cell_id"])["cell_id"].to_numpy() for s2 in done]
    ids = np.sort(np.concatenate(ids)) if ids else np.array([], np.int64)
    n_bands = max(1, int(np.ceil(len(ids) / MERGE_BAND_ROWS)))
    edges = np.unique(np.r_[ids[(np.arange(1, n_bands) * len(ids)) // n_bands] if len(ids) else [], 2 ** 62, -1])
    del ids
    grid_rows, grid_cells, writer = 0, 0, None
    for lo, hi in zip(edges[:-1], edges[1:]):
        grid = _packed_sum(parts, done, "grid", gk, gcats, ["count", "area_m2"], keep_set, (int(lo), int(hi)))
        if len(grid) and grid["count"].max() >= 2 ** 31:
            raise ValueError("grid count does not fit int32")
        grid = grid.astype({"cell_id": "int64", "count": "int32", "area_m2": "float32"})
        tb = pa.Table.from_pandas(grid, preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(app / "rooftop_grid.parquet.tmp", tb.schema, compression="zstd")
        writer.write_table(tb)
        grid_rows += len(grid)
        grid_cells += int(grid["cell_id"].nunique())
        del grid, tb
        gc.collect()
    writer.close()
    os.replace(app / "rooftop_grid.parquet.tmp", app / "rooftop_grid.parquet")
    # 3. every footprint per cell and district
    alls = _packed_sum(parts, done, "all", ["cell_id", "district"], {"district": keep}, ["all_footprints"], keep_set)
    alls = alls.astype({"cell_id": "int64", "all_footprints": "int32"})
    alls.to_parquet(app / "rooftop_cell_all.parquet", index=False, compression="zstd")
    # 4. largest roofs: per district the TOP_N largest (ties: lat, lon), listed largest first as in edd05b6
    big = _top_big(parts, done, keep_set, TOP_N)
    big["state"] = big["district"].map(dict(zip(meta["district"], meta["state"])))
    big.round(BIG_ROUND).to_csv(app / "big_roofs.csv", index=False)
    # 5. completeness and metadata
    fp = alls.groupby(alls["district"].astype(str))["all_footprints"].sum() if len(alls) else pd.Series(dtype=int)
    comp["footprints"] = comp["district"].map(fp)
    comp["footprints_other_partitions"] = comp["district"].map(other_partition_counts(parts, nb_done)).fillna(0) \
        .astype("int64")
    comp["in_outputs"] = comp["district"].isin(set(keep))
    comp.to_csv(proc / "district_complete.csv", index=False)
    used = [markers[s] for s in done]
    used_nb = [markers[s] for s in nb_done]
    totals = {
        "files_listed": len(files), "files_done": len(done), "files_stale": len(stale),
        "other_partition_files_listed": n_nb, "other_partition_files_done": len(nb_done),
        "bytes_listed": sum(f["bytes"] for f in files),
        "bytes_whole_done_files": sum(m["bytes"] for m in used), "bytes_fetched": sum(m["bytes_fetched"] for m in used),
        "rows_read": sum(m["rows"] for m in used), "rows_in_districts": sum(m["rows_in_districts"] for m in used),
        "rows_outside_margin": sum(m["outside_margin"] for m in used),
        "ambiguous_points": sum(m["ambiguous_points"] for m in used),
        "rows_read_other_partitions": sum(m["rows"] for m in used_nb),
        "rows_in_districts_other_partitions": sum(m["rows_in_districts"] for m in used_nb),
        "footprints_other_partitions_in_outputs": int(comp.loc[comp["in_outputs"],
                                                               "footprints_other_partitions"].sum()),
        "districts": len(comp), "districts_complete": int(comp["complete"].sum()), "districts_in_outputs": len(keep),
        "footprints_in_outputs": int(alls["all_footprints"].sum()) if len(alls) else 0,
        "footprints_in_bins": int(bins["count"].sum()) if len(bins) else 0,
        "grid_rows": grid_rows, "grid_cells": grid_cells,
        "big_roofs": len(big),
    }
    gm = {"grid_deg": ic.GRID_DEG, "lon0": ic.LON0, "lat0": ic.LAT0, "id_stride": ic.ID_STRIDE,
          "big_min_m2": BIG_MIN_M2, "top_n": TOP_N, "built": now_iso(), "source": SOURCE_NAME, "licence": LICENCE,
          "listing": str(args.listing), "listed_at": listing.get("listed_at"),
          "neighbour_listing": str(nb_listing_path(args.listing)) if nbl else None,
          "neighbour_listed_at": nbl.get("listed_at") if nbl else None, "districts": str(dpath),
          "districts_sha256": ic.sha256(dpath), "districts_digest": dsha, "cell_margin_deg": CELL_MARGIN_DEG,
          "states": states,
          "complete_only": not args.include_incomplete,
          "files": sorted([s for s in done if s not in set(nb_done)], key=int),
          "other_partition_files": sorted(nb_done), "totals": totals}
    ic.dump_json(gm, proc / "rooftop_grid_meta.json", indent=1)
    # provenance: rows read per file go into the listings
    for f in listing["files"]:
        m = markers.get(fid(f))
        if fid(f) in done_set:
            f.update(rows=m["rows"], rows_in_districts=m["rows_in_districts"], bytes_fetched=m["bytes_fetched"],
                     processed=m["processed"])
        else:
            for k in ("rows", "rows_in_districts", "bytes_fetched", "processed"):
                f.pop(k, None)
    Path(args.listing).write_text(json.dumps(listing, indent=1))
    record_neighbour_provenance(args.listing, nbl, markers, done_set)
    print(json.dumps(totals, indent=1))
    return gm


def other_partition_counts(parts: Path, ids: list[str]) -> pd.Series:
    """Footprints per district read from the given other-partition files (their `all` parts)."""
    frames = [pd.read_parquet(part_paths(parts, i)["all"], columns=["district", "all_footprints"]) for i in ids]
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.Series(dtype="int64")
    a = pd.concat(frames, ignore_index=True)
    return a.groupby(a["district"].astype(str))["all_footprints"].sum().astype("int64")


# ================================================================ other partitions: report and cross-check
def neighbours(args) -> None:
    """Report, from the parts (no network), what the files of other partitions add: <proc-dir>/neighbour_files.csv
    (per file: what was read) and <proc-dir>/neighbour_districts.csv (per district and file: footprints whose bbox
    centre lies in the district); also fills the neighbour listing's provenance fields."""
    dpath = Path(args.districts)
    dt = read_districts_table(dpath)
    dsha = districts_digest(dt)
    meta = district_meta(dt)
    del dt
    _, nbl, files = load_files(args.listing, dsha)
    if nbl is None:
        raise SystemExit(f"{nb_listing_path(args.listing)} not found: run `list-neighbours` and `run` first")
    parts = args.proc_dir / "parts"
    markers = {fid(f): read_done(parts, fid(f)) for f in files}
    nbf = nbl["files"]
    done = [fid(f) for f in nbf if is_done(markers[fid(f)], f, dsha)]
    record_neighbour_provenance(args.listing, nbl, markers, set(done))
    rows, per_d = [], []
    for f in nbf:
        m = markers[fid(f)] if fid(f) in done else {}
        rows.append({"id": fid(f), "partition": f"country_iso={f['partition']}", "s2": f["s2"], "key": f["key"],
                     "bytes": f["bytes"], "etag": f["etag"], "last_modified": f["last_modified"],
                     "done": fid(f) in done, "centres_from": m.get("centres_from"), "row_groups": m.get("row_groups"),
                     "row_groups_read": m.get("row_groups_read"), "rows_file": m.get("rows_file"),
                     "rows_read": m.get("rows"), "rows_in_districts": m.get("rows_in_districts"),
                     "bytes_fetched": m.get("bytes_fetched"), "outside_margin": m.get("outside_margin"),
                     "processed": m.get("processed")})
        if fid(f) in done:
            c = other_partition_counts(parts, [fid(f)])
            for d, n in c.items():
                per_d.append({"district": d, "partition": f"country_iso={f['partition']}", "s2": f["s2"],
                              "id": fid(f), "footprints": int(n)})
    nd = pd.DataFrame(per_d, columns=["district", "partition", "s2", "id", "footprints"])
    nd.insert(1, "state", nd["district"].map(dict(zip(meta["district"], meta["state"]))))
    args.proc_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(args.proc_dir / "neighbour_files.csv", index=False)
    nd.to_csv(args.proc_dir / "neighbour_districts.csv", index=False)
    print(f"other partitions: {len(done)} of {len(nbf)} files done; {int(nd['footprints'].sum()):,} footprints in "
          f"{nd['district'].nunique()} districts")
    if len(nd):
        print(nd.groupby("partition")["footprints"].sum().to_string())
        # IND footprints of the same districts (done IND files), to show the change
        dl = set(nd["district"])
        ind = [fid(f) for f in files if not is_neighbour(f) and is_done(markers[fid(f)], f, dsha)]
        fr = []
        for i in ind:
            a = pd.read_parquet(part_paths(parts, i)["all"], columns=["district", "all_footprints"])
            fr.append(a[a["district"].isin(dl)])
        a = pd.concat(fr, ignore_index=True) if fr else pd.DataFrame(columns=["district", "all_footprints"])
        base = a.groupby(a["district"].astype(str))["all_footprints"].sum()
        s = nd.groupby(["state", "district"])["footprints"].sum().rename("added").reset_index()
        s["ind_files"] = s["district"].map(base).fillna(0).astype("int64")
        s["added_pct"] = (100 * s["added"] / s["ind_files"].where(s["ind_files"] > 0)).round(3)
        print(s.sort_values("added", ascending=False).to_string(index=False))
    print(f"-> {args.proc_dir / 'neighbour_files.csv'}, {args.proc_dir / 'neighbour_districts.csv'}")


def crosscheck(args) -> dict:
    """Look for the footprints read from other partitions (their rows inside districts) elsewhere: an identical bbox
    in another other-partition file, or in an IND file. A twin has the same bbox, so the same centre: it can only be
    in an IND file whose grown S2 cell holds that centre, in a row group whose bbox statistics box holds it; exactly
    those row groups are read (bbox only). Also counts the centres that lie inside the bbox of some IND footprint
    (overlap, not a duplicate: shown for information). Writes <proc-dir>/neighbour_crosscheck.json; exits with an error
    if any identical bbox is found."""
    dpath = Path(args.districts)
    dt = read_districts_table(dpath)
    dsha = districts_digest(dt)
    del dt
    _, nbl, files = load_files(args.listing, dsha)
    if nbl is None:
        raise SystemExit(f"{nb_listing_path(args.listing)} not found")
    parts = args.proc_dir / "parts"
    nb_ids = [fid(f) for f in nbl["files"] if is_done(read_done(parts, fid(f)), f, dsha)]
    if len(nb_ids) != len(nbl["files"]):
        raise SystemExit(f"only {len(nb_ids)} of {len(nbl['files'])} other-partition files are done: `run` first")
    ev = []
    for i in nb_ids:
        r = pd.read_parquet(part_paths(parts, i)["rows"], columns=["district", "xmin", "ymin", "xmax", "ymax"])
        if len(r):
            r["id"] = i
            ev.append(r)
    ev = pd.concat(ev, ignore_index=True)
    key = ["xmin", "ymin", "xmax", "ymax"]
    dup_any = ev.duplicated(key, keep=False)
    dup_cross = ev[dup_any].groupby(key)["id"].nunique()
    evx = ((ev["xmin"] + ev["xmax"]) / 2).to_numpy()
    evy = ((ev["ymin"] + ev["ymax"]) / 2).to_numpy()
    evidx = pd.MultiIndex.from_frame(ev[key])
    ind = [f for f in files if not is_neighbour(f)]
    regions = file_regions(ind)
    pi, fi = shapely.STRtree(regions).query(shapely.points(evx, evy), predicate="intersects")
    print(f"crosscheck: {len(ev):,} footprints read from {len(nb_ids)} other-partition files; "
          f"{int(dup_any.sum())} rows share a bbox with another of them; {len(set(fi.tolist()))} IND files to scan")
    out_files, matched, overlapped = [], np.zeros(len(ev), bool), np.zeros(len(ev), bool)
    pool = ThreadPoolExecutor(args.conns)
    for k in sorted(set(fi.tolist()), key=lambda k: ind[k]["s2"]):
        f = ind[k]
        mine = np.unique(pi[fi == k])
        url = obj_url(f["key"])
        rp = RemoteParquet(f["bytes"], lambda a, b, u=url, e=f["etag"]: fetch_range(u, a, b, e), pool,
                           leaves=BBOX_LEAVES, columns=["bbox"])
        md = rp.pf.metadata
        jx = [rp.leaf_paths.index(p) for p in BBOX_LEAVES]
        b = np.empty((md.num_row_groups, 4), float)
        for r in range(md.num_row_groups):
            st = [md.row_group(r).column(j).statistics for j in jx]
            ok = all(s is not None and s.has_min_max for s in st)
            b[r] = (st[0].min, st[1].min, st[2].max, st[3].max) if ok else (-181.0, -91.0, 181.0, 91.0)
        ptree = shapely.STRtree(shapely.points(evx[mine], evy[mine]))
        rgs = sorted(set(ptree.query(shapely.box(b[:, 0], b[:, 1], b[:, 2], b[:, 3]))[0].tolist()))
        n_rows = n_match = 0
        for _, tb in rp.iter_tables(rgs):
            x0, y0, x1, y1 = bbox_arrays(tb)
            n_rows += len(x0)
            hit = pd.MultiIndex.from_arrays([x0, y0, x1, y1]).isin(evidx)
            n_match += int(hit.sum())
            if hit.any():
                matched |= evidx.isin(pd.MultiIndex.from_arrays([x0[hit], y0[hit], x1[hit], y1[hit]]))
            ok = np.isfinite(x0) & np.isfinite(y0) & np.isfinite(x1) & np.isfinite(y1)
            bi, qi = ptree.query(shapely.box(x0[ok], y0[ok], x1[ok], y1[ok]))
            overlapped[mine[np.unique(qi)]] = True
        out_files.append({"s2": f["s2"], "bytes": f["bytes"], "etag": f["etag"], "row_groups": md.num_row_groups,
                          "row_groups_read": len(rgs), "rows_read": n_rows, "bytes_fetched": rp.bytes_fetched,
                          "footprints_near": len(mine), "identical_bbox": n_match})
        print(f"  IND {f['s2']}: {len(rgs)}/{md.num_row_groups} row groups, {n_rows:,} rows, "
              f"{n_match} identical bbox, {rp.bytes_fetched / 1e6:.1f} MB", flush=True)
        del rp
        gc.collect()
    pool.shutdown()
    by_part = ev.assign(partition=ev["id"].str.split("-").str[0], matched=matched, overlapped=overlapped) \
        .groupby("partition")[["matched", "overlapped"]].sum().astype(int)
    by_part["rows"] = ev.groupby(ev["id"].str.split("-").str[0]).size()
    res = {"checked": now_iso(), "rule": crosscheck.__doc__.split("Writes")[0].strip(),
           "other_partition_files": len(nb_ids), "footprints": len(ev),
           "identical_bbox_within_other_partitions": int(dup_any.sum()),
           "identical_bbox_across_other_partition_files": int((dup_cross > 1).sum()),
           "ind_files_scanned": len(out_files), "ind_rows_compared": sum(o["rows_read"] for o in out_files),
           "bytes_fetched": sum(o["bytes_fetched"] for o in out_files),
           "footprints_with_identical_bbox_in_ind": int(matched.sum()),
           "footprints_whose_centre_is_inside_an_ind_bbox": int(overlapped.sum()),
           "by_partition": {p: {k: int(v) for k, v in r.items()} for p, r in by_part.iterrows()},
           "ind_files": out_files}
    ic.dump_json(res, args.proc_dir / "neighbour_crosscheck.json", indent=1)
    print(json.dumps({k: v for k, v in res.items() if k not in ("ind_files", "rule")}, indent=1))
    if res["footprints_with_identical_bbox_in_ind"] or res["identical_bbox_within_other_partitions"]:
        raise SystemExit("identical footprints found: the other partitions would count some footprints twice")
    return res


# ================================================================ CLI
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", nargs="?", default="all",
                    choices=["all", "list", "list-neighbours", "select", "run", "merge", "neighbours", "crosscheck"])
    ap.add_argument("--states", help="ISO codes, e.g. OD,GA,DL,LA (default: all 36)")
    ap.add_argument("--workers", type=int, default=WORKERS, help="files read at the same time (processes)")
    ap.add_argument("--conns", type=int, default=CONNS, help="HTTP connections per file")
    ap.add_argument("--batch-mb", type=int, default=BATCH_BYTES >> 20, help="column MB decoded at once per file")
    ap.add_argument("--limit", type=int, default=0, help="read at most this many files (testing)")
    ap.add_argument("--relist", action="store_true", help="list the bucket again even if the listing exists")
    ap.add_argument("--include-incomplete", action="store_true",
                    help="merge: also write districts not every file of which is done (still flagged)")
    ap.add_argument("--districts", default=str(ic.DISTRICTS), help=argparse.SUPPRESS)
    ap.add_argument("--listing", type=Path, default=LISTING, help=argparse.SUPPRESS)
    ap.add_argument("--proc-dir", type=Path, default=ROOF_DIR, help=argparse.SUPPRESS)
    ap.add_argument("--app-dir", type=Path, default=ic.APP_DATA, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    os.chdir(ic.ROOT)
    if args.command == "list" or (args.command == "all" and (args.relist or not Path(args.listing).exists())):
        write_listing(args.listing)
    if args.command in ("list", "list-neighbours") or (
            args.command == "all" and (args.relist or not nb_listing_path(args.listing).exists())):
        dt = read_districts_table(Path(args.districts))
        write_neighbour_listing(nb_listing_path(args.listing), dt, districts_digest(dt))
        del dt
    if args.command == "select":
        dpath = Path(args.districts)
        dt = read_districts_table(dpath)
        dsha = districts_digest(dt)
        _, _, files = load_files(args.listing, dsha)
        meta = district_meta(dt)
        fmap = file_map(files, dt, dsha, args.proc_dir)
        sel = select(files, fmap, meta, parse_states(args.states))
        nb = sum(f["bytes"] for f in sel if not is_neighbour(f))
        for f in sel:
            st = sorted(set(meta["state_code"].iloc[fmap[fid(f)]]))
            print(f"{fid(f)}  {f['bytes'] / 1e6:8.1f} MB  states {','.join(st)}"
                  f"{'  (border row groups only)' if is_neighbour(f) else ''}")
        print(f"{len(sel)} files ({sum(map(is_neighbour, sel))} of other partitions); IND files {nb / 1e9:.2f} GB "
              f"whole (the needed columns are about a third of that)")
    if args.command in ("run", "all"):
        run(args)
    if args.command in ("merge", "all"):
        merge(args)
    if args.command == "neighbours":
        neighbours(args)
    if args.command == "crosscheck":
        crosscheck(args)


if __name__ == "__main__":
    main()
