"""Write the model's farm files from the per-state screening output: app/data/farm_patches.csv (or .parquet) and
app/data/farm_meta.json.

- Merges data/processed/farm/<STATE>/patches.parquet of the given states (default: every state with a result). All of them
  must come from the same inputs (the `key` in each state's stats.json equals the key of data/processed/farm/inputs.json).
- One national floor (FLOOR_HA, 20 ha = the floor the Odisha site shipped; --floor to change): patches of either land basis
  with area_ha below it are not written. The choice is recorded in farm_meta.json["floor"], together with the patch counts
  and file sizes at the other floors of FLOOR_STEPS, so it can be revisited from the real numbers.
- Format: CSV while it stays at or under CSV_MAX_BYTES, else Parquet; the file of the other format is removed so
  app/farms.py reads exactly one.
- Columns: the contract columns (app/farms.py REQUIRED_COLUMNS) in order, then state, footprint_ha, share_excluded_pct.
  patch_id comes from the pipeline (state number x 10,000,000 + rank within the state) and does not depend on the floor.
- farm_meta.json: build date, the projection of each state, cell size, every pipeline threshold, the floor, patch counts,
  per-state statistics (grid, land-cover shares, cell counts, patches, the default screening result, runtime, peak memory,
  the NISE 2025 area benchmark), sources with URL, licence, access date and SHA-256 of every input, the evidence documents
  behind each default (src/farm_sources.py), and the OSM substations used, for the map.

Usage: python src/build_farm_data.py [--states OD,GA,...] [--floor 20]      (after src/process_farm_sites.py)
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import farm_sources  # noqa: E402
import farms  # noqa: E402
from farm_common import (APP_DATA, DEM_DIR, OSM, PLANTS_CSV, STATE_CODES, STATE_NAME, WC_DIR,  # noqa: E402
                         load_districts, load_manifest, parse_states, state_dir, today)
from process_farm_sites import INPUTS, THRESHOLDS, load_substations, state_key  # noqa: E402
from osm_extract import is_zero_voltage  # noqa: E402

FLOOR_HA = 20.0               # assumption: one floor for all of India (the Odisha site's shipped floor), see FarmParams
FLOOR_STEPS = [1, 2, 5, 10, 20, 30, 50, 100]
CSV_MAX_BYTES = 50_000_000    # assumption: above this the patches are written as Parquet (a practical file-size limit)
SAMPLE_ROWS = 50_000          # CSV size at the other floors is estimated from this many rows (seeded sample)
EXTRA = farms.EXTRA_COLUMNS


def tidy(p: pd.DataFrame) -> pd.DataFrame:
    p = p.copy()
    for c in ["lat", "lon", "xmin", "ymin", "xmax", "ymax"]:
        p[c] = p[c].round(5)
    p["area_ha"] = p["area_ha"].round(2)
    for c in [c for c in p if c.startswith(("share_", "slope_"))]:
        p[c] = p[c].round(1)
    for c in ["dist_substation_km", "dist_line_km", "dist_solar_plant_km"]:
        p[c] = p[c].round(2)
    p["footprint_ha"] = p["footprint_ha"].round().astype(int)
    p["in_protected"] = p["in_protected"].astype(bool)
    p["patch_id"] = p["patch_id"].astype("int64")
    return p[farms.REQUIRED_COLUMNS + EXTRA].sort_values("patch_id").reset_index(drop=True)


def csv_bytes_per_row(p: pd.DataFrame) -> float:
    s = p.sample(min(len(p), SAMPLE_ROWS), random_state=2026) if len(p) else p
    return len(s.to_csv(index=False, header=False).encode()) / max(1, len(s))


def parquet_bytes(p: pd.DataFrame) -> int:
    buf = io.BytesIO()
    p.to_parquet(buf, index=False)
    return buf.tell()


def floor_table(allp: pd.DataFrame) -> list[dict]:
    """Patch counts and file sizes at each floor of FLOOR_STEPS (CSV size estimated from a sample; Parquet exact). A floor
    selects on the unrounded area_ha, as main() does, so each row counts exactly what that floor would write."""
    rows = []
    t = tidy(allp)
    exact = allp.set_index("patch_id")["area_ha"].reindex(t["patch_id"]).to_numpy()  # tidy() rounds area_ha to 0.01 ha
    bpr = csv_bytes_per_row(t)
    head = len(t.head(0).to_csv(index=False).encode())
    for f in FLOOR_STEPS:
        sub = t[exact >= f]
        op = sub[sub["land_basis"] == "open"]
        rows.append({"min_patch_ha": f, "patches": int(len(sub)), "open": int(len(op)),
                     "open_plus_crop": int(len(sub) - len(op)), "area_ha_open": round(float(op["area_ha"].sum()), 1),
                     "csv_mb_est": round((head + bpr * len(sub)) / 1e6, 1), "parquet_mb": round(parquet_bytes(sub) / 1e6, 1),
                     "open_csv_mb_est": round((head + bpr * len(op)) / 1e6, 1)})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description="Write app/data/farm_patches and farm_meta.json")
    ap.add_argument("--states", default=None, help="ISO codes, comma-separated (default: every state with a result)")
    ap.add_argument("--floor", type=float, default=FLOOR_HA, help=f"national minimum patch area in ha (default {FLOOR_HA})")
    a = ap.parse_args()
    inputs = json.loads(INPUTS.read_text())
    key = state_key(inputs)
    if a.states:
        codes = parse_states(a.states)
    else:
        codes = [c for c in STATE_CODES if (state_dir(c) / "stats.json").exists()]
    stats, parts, stale = {}, [], []
    for c in codes:
        f = state_dir(c) / "stats.json"
        if not f.exists() or not (state_dir(c) / "patches.parquet").exists():
            raise SystemExit(f"{c}: no screening result; run python src/process_farm_sites.py --states {c}")
        stats[c] = json.loads(f.read_text())
        if stats[c].get("key") != key:
            stale.append(c)
        parts.append(pd.read_parquet(state_dir(c) / "patches.parquet"))
    if stale:
        raise SystemExit(f"states processed with other inputs than data/processed/farm/inputs.json: {stale}; "
                         f"run python src/process_farm_sites.py --states {','.join(stale)}")
    allp = pd.concat(parts, ignore_index=True)
    names = set(load_districts(["district"])["district"])
    bad = set(allp["district"]) - names
    if bad:
        raise SystemExit(f"district keys not in data/processed/districts.parquet: {sorted(bad)[:10]}")
    if not allp["patch_id"].is_unique:
        raise SystemExit("patch_id is not unique across states")

    floor = float(a.floor)
    sizes = floor_table(allp)
    out = tidy(allp[allp["area_ha"] >= floor])
    csv = out.to_csv(index=False, lineterminator="\n").encode()
    APP_DATA.mkdir(parents=True, exist_ok=True)
    if len(csv) <= CSV_MAX_BYTES:
        fmt, path = "csv", APP_DATA / "farm_patches.csv"
        path.write_bytes(csv)
        (APP_DATA / "farm_patches.parquet").unlink(missing_ok=True)
    else:
        fmt, path = "parquet", APP_DATA / "farm_patches.parquet"
        out.to_parquet(path, index=False)
        (APP_DATA / "farm_patches.csv").unlink(missing_ok=True)
    print(f"floor {floor:g} ha -> {len(out):,} patches, {path} ({path.stat().st_size / 1e6:.2f} MB; CSV would be "
          f"{len(csv) / 1e6:.1f} MB)")

    fp = farms.FarmParams()
    passed = out[farms.passes(out, fp)]
    dropped, per_state = {}, {}
    for b in ["open", "open+crop"]:  # against ALL connected land, including the patches under the pipeline's 1 ha floor
        kept = out[out["land_basis"] == b]
        n_all = sum(s[b]["patches_before_floor"] for s in stats.values())
        ha_all = sum(s[b]["area_ha_before_floor"] for s in stats.values())
        dropped[b] = {"patches": int(n_all - len(kept)), "area_ha": round(ha_all - float(kept["area_ha"].sum()), 1),
                      "share_of_area_pct": round(100 * (1 - float(kept["area_ha"].sum()) / ha_all), 1) if ha_all else None,
                      "all_patches": int(n_all), "all_area_ha": round(ha_all, 1)}
    for c in codes:
        s = stats[c]
        po, ps = out[out["state"] == STATE_NAME[c]], passed[passed["state"] == STATE_NAME[c]]
        open_all = allp[(allp["state"] == STATE_NAME[c]) & (allp["land_basis"] == "open")]
        nise = farm_sources.nise_benchmark(c)
        per_state[c] = {
            "name": STATE_NAME[c], "projection": s["grid"]["crs_name"], "projection_proj4": s["grid"]["crs"],
            "grid": {k: s["grid"][k] for k in ("nx", "ny", "cells_in_state", "cells_without_landcover", "cells_slope_nan",
                                               "districts")},
            "landcover_share_pct": s["landcover_share_pct"],
            "pipeline_stats": {b: s[b] for b in ["open", "open+crop"]},
            "n_patches": {b: int((po["land_basis"] == b).sum()) for b in ["open", "open+crop"]},
            "default_screening": {"patches": int(len(ps)), "area_ha": round(float(ps["area_ha"].sum()), 1),
                                  "capacity_mw": round(float(ps["area_ha"].sum()) / fp.ha_per_mw, 1)},
            "open_land_km2": {"patches_min_1ha": round(float(open_all["area_ha"].sum()) / 100, 1),
                              "patches_at_floor": round(float(po.loc[po["land_basis"] == "open", "area_ha"].sum()) / 100, 1)},
            "nise_2025_benchmark": nise,
            "context": s["context"], "raster": {k: s["raster"][k] for k in ("worldcover_tiles", "dem_tiles",
                                                                             "absent_from_bucket")},
            "times_s": s["times"], "peak_rss_mb": s["peak_rss_mb"],
            "grid_run": s.get("grid_run"),  # land-cover counting and slope (possibly an earlier run, cached)
        }
    th = dict(THRESHOLDS)
    th["pipeline_min_patch_ha"] = th.pop("min_patch_ha")
    th["min_patch_ha"] = floor

    wc, dem = load_manifest(WC_DIR), load_manifest(DEM_DIR)
    wc_tiles, dem_tiles, absent = {}, {}, {"worldcover": set(), "dem": set()}
    for c in codes:
        gi = json.loads((state_dir(c) / "grid.json").read_text())["inputs"]
        wc_tiles.update(gi["worldcover"])
        dem_tiles.update(gi["dem"])
        absent["worldcover"] |= set(gi["absent"]["worldcover"])
        absent["dem"] |= set(gi["absent"]["dem"])
    acc = lambda m, ks: min((m[k]["accessed"] for k in ks if k in m), default=None)  # noqa: E731
    osm_man = json.loads((OSM / "manifest.json").read_text(encoding="utf-8")) if (OSM / "manifest.json").exists() else {}
    subs_all, subs = load_substations()
    kv = subs["kv"]
    src = farm_sources.SOURCES
    meta = {
        "built": today(),
        "states": codes,
        "projection": "Albers equal-area conic per state (india_common.state_aea): see states[<code>].projection",
        "cell_m": 100.0,
        "area_definition": "area_ha = hectares of eligible WorldCover pixels (shrub, grass, bare; plus crop for open+crop) in "
                           "the patch's 1-ha cells, in its state's equal-area projection. footprint_ha = number of cells.",
        "patch_id": "state number (position in india_common.STATES, 1-36) x 10,000,000 + rank within the state (land basis, "
                    "district, largest first); stable for given inputs, independent of the floor",
        "pipeline_thresholds": th,
        "floor": {"min_patch_ha": floor, "applies_to": "both land bases, all states",
                  "rule": "assumption: one national floor, the floor the Odisha site shipped (20 ha), chosen for the size "
                          "of the website data, not from a siting rule; see 'sizes' for the counts at other floors",
                  "format": fmt, "file": path.name, "bytes": path.stat().st_size, "csv_max_bytes": CSV_MAX_BYTES,
                  "sizes": sizes, "sizes_note": f"csv_mb_est from a {SAMPLE_ROWS}-row sample; parquet_mb exact"},
        "n_patches": {b: int((out["land_basis"] == b).sum()) for b in ["open", "open+crop"]},
        "default_screening": {"farm_params": fp.as_dict(), "patches": int(len(passed)),
                              "area_ha": round(float(passed["area_ha"].sum()), 1),
                              "capacity_mw": round(float(passed["area_ha"].sum()) / fp.ha_per_mw, 1)},
        "dropped_by_floor": dropped,
        "states_stats": per_state,
        "licence": src["farm_csv"],
        "sources": {
            "worldcover": {**src["worldcover"], "accessed": acc(wc, wc_tiles), "tiles": dict(sorted(wc_tiles.items())),
                           "product_user_manual_sha256": wc.get("WorldCover_PUM_V2.0.pdf", {}).get("sha256"),
                           "not_in_bucket": sorted(absent["worldcover"])},
            "dem": {**src["dem"], "accessed": acc(dem, dem_tiles), "tiles": dict(sorted(dem_tiles.items())),
                    "not_in_bucket": sorted(absent["dem"])},
            "osm": {**src["osm"], "snapshot": osm_man.get("snapshot"), "extract_file": osm_man.get("extract", {}).get("file"),
                    "extract_sha256": osm_man.get("extract", {}).get("sha256"),
                    "extract_md5": osm_man.get("extract", {}).get("md5"),
                    "layers_states": osm_man.get("states"),
                    "layers": {n: inputs[n] for n in ("substations", "lines", "protected", "water")},
                    "use": {"substations": "distance (traction, industrial and zero-voltage excluded)", "lines": "distance",
                            "protected": "flag (in_protected)", "water": "cells whose centre lies in a water polygon are "
                                                                         "never eligible"}},
            "boundaries": {"name": "OpenStreetMap districts (boundary=administrative, admin_level=5), plan D1",
                           "file": inputs["districts"], "licence": src["osm"]["licence"]},
            "osm_solar_plants": {"file": inputs["plants"]["file"], "rows_used": "kind == 'plant'",
                                 "n": int(next(iter(stats.values()))["context"]["n_plants"]) if stats else 0,
                                 "sha256": inputs["plants"]["sha256"], "bytes": inputs["plants"]["bytes"],
                                 "licence": src["osm"]["licence"],
                                 "note": None if inputs["plants"]["file"] == str(PLANTS_CSV) else
                                 "app/data/osm_solar.csv did not exist yet: the same OSM features were read from the "
                                 "OSM layer (no hand corrections)"},
        },
        "evidence": [{**e, "accessed": farm_sources.ACCESSED} for e in farm_sources.EVIDENCE],
        "substations": {
            "n_osm": int(len(subs_all)), "n_used": int(len(subs)), "n_kv_tagged": int(kv.notna().sum()),
            "n_kv_33_or_less": int((kv <= 33).sum()), "excluded_types": th["substation_types_excluded"],
            "excluded_zero_voltage": int(subs_all["voltage"].map(is_zero_voltage).sum()),
            "scope": "all of India (national OSM layer)",
            "columns": ["lat", "lon", "kv", "name", "substation"],
            "rows": [[round(r.lat, 5), round(r.lon, 5), None if pd.isna(r.kv) else float(r.kv), r.name, r.substation]
                     for r in subs.itertuples()],
        },
    }
    (APP_DATA / "farm_meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"n_patches": meta["n_patches"], "default_screening": {k: meta["default_screening"][k] for k in
                      ("patches", "area_ha", "capacity_mw")}, "dropped_by_floor": dropped}, indent=1))
    print(pd.DataFrame(sizes).to_string(index=False))
    print("wrote", path, "and", APP_DATA / "farm_meta.json", f"({(APP_DATA / 'farm_meta.json').stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
