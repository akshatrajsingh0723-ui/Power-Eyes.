"""One list of every raw input the India build saved locally (too large or too many for git), with its SHA-256 and size,
plus the building-footprint files read in place over HTTP (key, size, ETag, Last-Modified). For DATA.md.

    python src/hash_inputs.py             # writes docs/input_sha256.txt from the .sha256 files saved at download
    python src/hash_inputs.py --verify    # also re-hashes every file and stops on a mismatch (reads about 9 GB)

Every download step saves `<file>.sha256` next to the file (india_common.write_sha256) and records URL, bytes, SHA-256
and access date in the folder's manifest.json; this script gathers them, hashes (and marks) a file saved without one,
and with --verify re-hashes every file and stops if a recorded hash no longer matches. Groups: OpenStreetMap extract,
ESA WorldCover tiles and Product User Manual, Copernicus DEM tiles, NASA POWER responses, adoption sources (Lok Sabha
annexure, tracker snapshots), the DataMeet boundaries (national outline), evidence documents, the VIDA README, and the
two VIDA footprint listings: the country_iso=IND files and the files of other partitions that meet an Indian district
(read in place, not saved: key, bytes, ETag and Last-Modified instead of a SHA-256).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
GROUPS = [
    ("OpenStreetMap India extract, Geofabrik (ODbL)", "osm", "*.osm.pbf"),
    ("ESA WorldCover 10 m 2021 v200 tiles (CC BY 4.0)", "worldcover", "*.tif"),
    ("ESA WorldCover Product User Manual v2.0 (licence, citation, accuracy)", "worldcover", "WorldCover_PUM_*.pdf"),
    ("Copernicus DEM GLO-90 tiles", "dem", "*.tif"),
    ("NASA POWER climatology API responses", "nasa_power", "*.json"),
    ("Lok Sabha USQ 1698 annexure (MNRE)", "adoption", "*.pdf"),
    # the saved pages; the *_raw.csv files next to them are tables parsed from these pages (derived, not inputs)
    ("Solentra PM Surya Ghar tracker pages (third-party)", "adoption/solentra", "*.html"),
    ("DataMeet Census-2011 district boundaries (CC BY 4.0; national outline, drawing only)", "boundaries", "2011_Dist.*"),
    ("Evidence documents (guidelines, papers, terms)", "docs", "*"),
    ("VIDA Google-Microsoft Open Buildings README (footprint licence, ODbL)", "buildings", "vida_README.md"),
]
# (heading, listing written by src/vida_stream.py); every file in them is read in place over HTTP, none is saved
VIDA_LISTINGS = [
    ("country_iso=IND", RAW / "buildings" / "vida_ind_files.json"),
    ("other partitions whose S2 cell meets an Indian district", RAW / "buildings" / "vida_neighbour_files.json"),
]
OUT = ROOT / "docs" / "input_sha256.txt"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def recorded(path: Path) -> str | None:
    """The hash saved next to the file at download (`<file>.sha256`: '<hex>  <name>'), or None."""
    side = path.with_name(path.name + ".sha256")
    return side.read_text(encoding="utf-8").split()[0] if side.exists() else None


def files_of(folder: str, pattern: str) -> list[Path]:
    skip = (".sha256", ".md5", ".part")
    return sorted(p for p in (RAW / folder).glob(pattern)
                  if p.is_file() and not p.name.endswith(skip) and p.name != "manifest.json")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verify", action="store_true", help="re-hash every file and compare with the recorded hash")
    args = ap.parse_args(argv)
    lines = [f"# SHA-256  bytes  path. Written by src/hash_inputs.py on {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC "
             f"({'every hash re-computed and matched' if args.verify else 'hashes as recorded at download'}).",
             "# URLs, licences and access dates: the manifest.json in each data/raw folder, and DATA.md."]
    problems, unrecorded = [], []
    for title, folder, pattern in GROUPS:
        files = files_of(folder, pattern)
        if not files:
            problems.append(f"no files for data/raw/{folder}/{pattern}")
            continue
        lines += ["", f"## {title}: {len(files)} files"]
        for p in files:
            rec, note = recorded(p), ""
            if rec is None:            # saved before hashes were recorded next to files: hash it now and say so
                rec, note = sha256(p), "  (hashed now: no .sha256 was saved at download)"
                unrecorded.append(p.relative_to(ROOT).as_posix())
            elif args.verify and sha256(p) != rec:
                problems.append(f"{p.relative_to(ROOT)}: SHA-256 differs from the recorded {rec[:12]}...")
            lines.append(f"{rec}  {p.stat().st_size:>11}  {p.relative_to(ROOT).as_posix()}{note}")
    for what, listing in VIDA_LISTINGS:
        if not listing.exists():
            problems.append(f"{listing.relative_to(ROOT)} not found")
            continue
        v = json.loads(listing.read_text(encoding="utf-8"))
        files = v["files"]
        total = sum(f["bytes"] for f in files)
        if v.get("n_files") not in (None, len(files)) or v.get("total_bytes") not in (None, total):
            problems.append(f"{listing.relative_to(ROOT)}: n_files or total_bytes disagree with its file list")
        lines += ["", f"## Google-Microsoft Open Buildings by VIDA (ODbL), {what}, read in place, not saved: "
                      f"{len(files)} files listed {v.get('listed_at')} ({v.get('bucket')}/{v.get('prefix')})",
                  "# ETag  bytes  Last-Modified  key"]
        lines += [f"{f['etag']}  {f['bytes']:>11}  {f['last_modified']}  {f['key']}" for f in files]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(lines)} lines)")
    if unrecorded:
        print(f"{len(unrecorded)} files had no .sha256 from their download and were hashed now: {unrecorded[:5]}")
    if problems:
        raise SystemExit("problems:\n  " + "\n  ".join(problems))


if __name__ == "__main__":
    main()
