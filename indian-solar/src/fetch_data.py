"""Rebuild every model input and the website for India from the original sources, in order (docs/INDIA_PLAN.md).

    python src/fetch_data.py                        # all 36 states and union territories
    python src/fetch_data.py --states OD,GA,DL,LA   # a pilot (ISO 3166-2:IN codes), passed to every step that takes it
    python src/fetch_data.py --refresh-tracker      # first save today's tracker pages as a new snapshot (fetch_adoption)
    python src/fetch_data.py --update-crosswalk     # let clean_adoption add rows for new tracker names (marked UNVERIFIED
                                                    # for review; existing rows are never changed)
    python src/fetch_data.py --skip-farms           # no WorldCover / DEM and no farm layer (build_site needs it, so the
                                                    # website step is skipped too)
    python src/fetch_data.py --from build_app_data  # resume at a step; --only <step> runs one step; --list prints the plan

Run from the repository root with requirements-pipeline.txt installed (.venv/bin/python). Each step runs as its own
process, prints what it does, and is idempotent: saved downloads are reused when their size / hash checks pass, and the
long steps resume from their parts. The orchestrator prints every command and stops at the first step that fails.

Steps, in order (each script's own docstring has the details):
  raw                 download, when missing, the Geofabrik India extract data/raw/osm/india-261215.osm.pbf (1.72 GB,
                      ODbL; MD5 checked against Geofabrik's .md5 by osm_extract.check_pbf, SHA-256 recorded) and the
                      DataMeet Census-2011 district shapefile (4 parts, 10 MB, CC BY 4.0; drawing outline only)
  build_boundaries    OSM districts and states -> data/processed/districts.parquet, states.parquet, india_outline.geojson
  osm_extract         every other OSM layer (solar, substations, lines, protected, water, places, ownership)
  solar_positions     OSM solar points / plant sites / hand corrections -> app/data/osm_solar.csv, osm_solar_geom.geojson
  vida_stream all     building footprints read in place (VIDA Google-Microsoft Open Buildings: the 198 country_iso=IND
                      files, 67.7 GB, plus the border row groups of 46 files of other partitions; about 26 GB of column
                      chunks are fetched with HTTP range requests, no footprint is saved)
                      -> app/data/building_bins.csv, rooftop_grid.parquet, rooftop_cell_all.parquet, big_roofs.csv
  fetch_nasa_power    NASA POWER climatology, one small JSON per district (788, at most one request per second)
  fetch_adoption      official annexure (Lok Sabha USQ 1698, pinned by SHA-256) and the tracker snapshot (third-party)
  clean_adoption      tracker rows -> OSM districts and adoption units -> app/data/adoption.csv, tracker_daily.csv,
                      data/processed/adoption_units.csv
  fetch_worldcover    ESA WorldCover 2021 v200, 66 tiles, 5.24 GB (all of India)
  fetch_dem           Copernicus DEM GLO-90, 395 tiles, 1.78 GB (all of India)
  process_farm_sites  open-land screening on 100 m cells, state by state -> data/processed/farm/<STATE>/
  build_farm_data     -> app/data/farm_patches.*, farm_meta.json
  farm_outlines       -> app/data/farm_outlines.json
  farm_ownership      -> app/data/farm_ownership.csv, farm_ownership_meta.json
  build_app_data      outlines, district areas, solar resource, adoption units, meta.json (ranking units, sources)
  export_listed_roofs -> app/data/big_roofs_listed.csv
  sample_roofs        sample_validation.py roofs: draw the 100-roof validation sample (seed 2026) from the listed roofs
                      -> docs/validation/roof_sample.csv, sample_meta.json
  sample_farms        sample_validation.py farms: draw the 60-site sample from the sites passing the default screening
                      -> docs/validation/farm_sample.csv, sample_meta.json
  validation_report   summarise the labels -> app/data/validation_summary.json (build_site copies it into the website)
  build_site          -> site/data/ (the website)

sample_validation.py, validation_report.py and build_site.py take no --states: they use app/data as it is (all of India,
or the states of a pilot). A sample file that already holds this draw is left alone (nothing written); one that holds
labels but is not this draw makes the step fail without touching it (move it away first: its labels belong to the old
draw). --skip-farms also skips sample_farms. The 16 evidence documents behind the farm defaults are not in the chain:
check them with python src/farm_sources.py (--fetch downloads the missing ones).

Downloads for all of India: about 8.9 GB saved (OSM extract 1.72 GB, WorldCover 5.24 GB, DEM 1.78 GB, 118 MB of evidence
documents fetched by farm_sources.py --fetch, plus a few MB of tracker pages, the annexure, NASA POWER JSON and the
DataMeet shapefile) and about 26 GB of building-footprint column chunks read over HTTP and not saved. Keep about 15 GB
of disk free for the downloads and the intermediates.
Time, as measured on the 2026-12-17 runs (16 GB Mac, home broadband; README has the table): the OSM layers about 3 min;
the footprint pass about 45 min (168 files in 38.2 min at 9.48 MB/s, plus 27 pilot files in 4.7 min and 3 files of an
interrupted first start; the 46 other-partition files add 343 MB); NASA POWER about 15 to 30 min cold (788 requests);
the farm screening about 25 min; the model and website files under 2 min. Downloads depend on the connection (8.9 GB is
about 15 min at 10 MB/s, over an hour at 2 MB/s). A pilot of a few states takes well under an hour once the raw files
are saved.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

FARM_STEPS = ("fetch_worldcover", "fetch_dem", "process_farm_sites", "build_farm_data", "farm_outlines", "farm_ownership",
              "sample_farms")
# name -> (script, fixed arguments); the order is the run order
STEPS = [
    ("raw", None, []),
    ("build_boundaries", "build_boundaries.py", []),
    ("osm_extract", "osm_extract.py", []),
    ("solar_positions", "solar_positions.py", []),
    ("vida_stream", "vida_stream.py", ["all"]),
    ("fetch_nasa_power", "fetch_nasa_power.py", []),
    ("fetch_adoption", "fetch_adoption.py", []),
    ("clean_adoption", "clean_adoption.py", []),
    ("fetch_worldcover", "fetch_worldcover.py", []),
    ("fetch_dem", "fetch_dem.py", []),
    ("process_farm_sites", "process_farm_sites.py", []),
    ("build_farm_data", "build_farm_data.py", []),
    ("farm_outlines", "farm_outlines.py", []),
    ("farm_ownership", "farm_ownership.py", []),
    ("build_app_data", "build_app_data.py", []),
    ("export_listed_roofs", "export_listed_roofs.py", []),
    # after the listed roofs and the farm layer, before build_site (it copies the validation summary into the website)
    ("sample_roofs", "sample_validation.py", ["roofs"]),
    ("sample_farms", "sample_validation.py", ["farms"]),
    ("validation_report", "validation_report.py", []),
    ("build_site", "build_site.py", []),
]
NAMES = [s[0] for s in STEPS]


def takes_states(script: str) -> bool:
    """Whether a pipeline script has a --states option (read from its source, so a rewritten script is picked up)."""
    return '"--states"' in (SRC / script).read_text(encoding="utf-8")


def plan(a: argparse.Namespace) -> list[tuple[str, list[str] | None]]:
    """The steps to run as (name, command); the raw-download step has no command (it runs in this process)."""
    names = NAMES[NAMES.index(a.start):] if a.start else list(NAMES)
    if a.only:
        names = [a.only]
    if a.skip_farms:
        names = [n for n in names if n not in FARM_STEPS + ("build_site",)]
    out = []
    for name, script, fixed in STEPS:
        if name not in names:
            continue
        if script is None:
            out.append((name, None))
            continue
        cmd = [sys.executable, str(Path("src") / script), *fixed]
        if a.states and takes_states(script):
            cmd += ["--states", a.states]
        if name == "fetch_adoption" and a.refresh_tracker:
            cmd.append("--refresh-tracker")
        if name == "clean_adoption" and a.update_crosswalk:
            cmd.append("--update-crosswalk")
        out.append((name, cmd))
    return out


def fetch_raw() -> None:
    """The two inputs no pipeline script downloads itself: the dated Geofabrik extract and the DataMeet outline parts.
    Nothing is replaced when present (osm_extract.check_pbf and build_boundaries verify and record what is there)."""
    import india_common as ic
    import osm_extract as ox
    import build_boundaries as bb
    if ox.PBF.exists():
        print(f"  {ox.PBF}: present ({ox.PBF.stat().st_size:,} bytes)")
    else:
        size = ic.head_size(ox.PBF_URL)
        if size is None:
            raise SystemExit(f"{ox.PBF_URL} is no longer served. A newer extract is a new OSM snapshot (every OSM count "
                             "changes): download it by hand, set osm_extract.PBF_NAME and rebuild from build_boundaries.")
        print(f"  downloading {ox.PBF_URL} ({size / 1e9:.2f} GB)", flush=True)
        ic.download(ox.PBF_URL, ox.PBF, expect_bytes=size)
    for ext in bb.DATAMEET_PARTS:
        p = bb.DATAMEET_DIR / f"2011_Dist.{ext}"
        if p.exists():
            print(f"  {p}: present ({p.stat().st_size:,} bytes)")
        else:
            print(f"  downloading {bb.DATAMEET_URL}.{ext}", flush=True)
            ic.download(f"{bb.DATAMEET_URL}.{ext}", p)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--states", help="comma-separated ISO 3166-2:IN codes (default: all 36)")
    ap.add_argument("--refresh-tracker", action="store_true", help="save today's tracker pages first (fetch_adoption)")
    ap.add_argument("--update-crosswalk", action="store_true", help="clean_adoption: add rows for new tracker names")
    ap.add_argument("--skip-farms", action="store_true", help="skip WorldCover, DEM, the farm layer, the farm sample "
                                                                   "and build_site")
    ap.add_argument("--from", dest="start", choices=NAMES, help="start at this step")
    ap.add_argument("--only", choices=NAMES, help="run only this step")
    ap.add_argument("--list", action="store_true", help="print the steps and exit")
    a = ap.parse_args(argv)
    if a.states:
        import india_common as ic
        codes = [c.strip().upper() for c in a.states.split(",") if c.strip()]
        bad = [c for c in codes if c not in ic.STATE_CODES]
        if bad:
            raise SystemExit(f"unknown state codes {bad}; use: {','.join(ic.STATE_CODES)}")
        a.states = ",".join(codes)
    os.chdir(ROOT)
    steps = plan(a)
    if a.list:
        for name, cmd in steps:
            print(f"{name:20s} {' '.join(cmd[1:]) if cmd else '(downloads, in this process)'}")
        return
    free = shutil.disk_usage(ROOT).free / 1e9
    print(f"{len(steps)} steps, states: {a.states or 'all 36'}; {free:.1f} GB free on disk", flush=True)
    times = []
    t_all = time.time()
    for i, (name, cmd) in enumerate(steps, 1):
        t0 = time.time()
        print(f"\n=== [{i}/{len(steps)}] {name}: {' '.join(cmd[1:]) if cmd else 'raw downloads'}", flush=True)
        if cmd is None:
            fetch_raw()
        else:
            r = subprocess.run(cmd)
            if r.returncode != 0:
                print(f"\nFAILED at {name} (exit {r.returncode}). Fix it, then resume with: "
                      f"python src/fetch_data.py --from {name}" + (f" --states {a.states}" if a.states else ""), flush=True)
                sys.exit(r.returncode)
        times.append((name, time.time() - t0))
    print("\nDone. " + ", ".join(f"{n} {s / 60:.1f} min" for n, s in times) + f"; total {(time.time() - t_all) / 3600:.2f} h")
    print("Check: .venv/bin/python -m pytest -q, and open site/index.html")


if __name__ == "__main__":
    main()
