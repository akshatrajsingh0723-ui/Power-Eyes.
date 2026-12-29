"""Draw the hand-check validation samples (seed 2026) and write the label templates in docs/validation/.

  python src/sample_validation.py roofs    # 100 roofs from the listed large roofs  -> docs/validation/roof_sample.csv
  python src/sample_validation.py farms    # 60 solar-farm sites that pass the default screening
                                           #   -> docs/validation/farm_sample.csv
  python src/sample_validation.py check    # re-draw both and confirm the CSVs on disk are exactly that draw

The draw is from the lists in app/data/ as they are: all of India after the full build, or the states of a pilot
(sample_meta.json records which). Re-draw after app/data is rebuilt for more states; a template that already holds labels
is never overwritten (move it away first: its labels belong to the old draw).

Design:
- Roof population = model.big_roofs(data, model.Params(), hand_hidden=False): the large-roof list as the website shows it
  with the default settings (roofs >= 500 m2 among the 300 largest per district, Google confidence >= 0.70 or a Microsoft
  footprint with no score, minus the greenhouse / farm-shed shape rule), but BEFORE the roofs hidden by hand in
  app/data/roof_exclusions.csv: a hand hide is itself an imagery check, and hiding a sampled roof later must not change
  the population.
- Farm population = farms.screen(patches, farms.FarmParams(), ...): the sites that pass the default screening (land basis
  "open", size, cropland share, slope, substation distance, protected areas, distance from existing plants), i.e. the
  sites the website lists as candidates.
- Simple random sample without replacement. Each population is first put in a fixed order (roofs: district, lat, lon,
  area; sites: patch_id), so the draw does not depend on how pandas breaks ties when sorting.
- numpy.random.RandomState(2026): NumPy's legacy generator, whose stream is frozen across NumPy versions (NEP 19),
  so anyone can reproduce the same rows later. Sample ids follow the draw order (R001 is the first roof drawn).
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from datetime import date

import numpy as np
import pandas as pd

from validation_common import (APP_META, BIG_ROOFS_CSV, FARM_COLUMNS, FARM_CSV, FARM_FILLED, FARM_ID_COLUMNS,
                               N_PATCHES, N_ROOFS, ROOF_COLUMNS, ROOF_CSV, ROOF_FILLED, ROOF_ID_COLUMNS, ROOT,
                               SAMPLE_META, SEED, file_sha256, read_sample, sample_ids)

sys.path.insert(0, str(ROOT / "app"))
import farms  # noqa: E402
import model  # noqa: E402

GENERATOR = "numpy.random.RandomState(seed).choice(population_size, size=k, replace=False)"


def draw_indices(population_size: int, k: int, seed: int = SEED) -> np.ndarray:
    """Positions of k items drawn without replacement, in draw order."""
    if population_size < k:
        raise ValueError(f"population has {population_size} rows, fewer than the {k} to draw")
    return np.random.RandomState(seed).choice(population_size, size=k, replace=False)


def roof_population(data: dict | None = None) -> pd.DataFrame:
    """The large-roof list with default settings (shape rule applied, hand hides not), in a fixed order."""
    data = model.load_data() if data is None else data
    roofs = model.big_roofs(data, model.Params(), hand_hidden=False)
    return roofs.sort_values(["district", "lat", "lon", "area_in_meters"], kind="mergesort").reset_index(drop=True)


def site_population(data: dict | None = None, fd: dict | None = None) -> pd.DataFrame:
    """The solar-farm sites that pass the default screening, ordered by patch_id."""
    data = model.load_data() if data is None else data
    fd = farms.load_farm_data() if fd is None else fd
    s = farms.screen(fd["patches"], farms.FarmParams(), data["solar"], model.Params().performance_ratio)
    return s.sort_values("patch_id", kind="mergesort").reset_index(drop=True)


def patches_in_layer(sample: pd.DataFrame, layer: pd.DataFrame) -> list[str]:
    """sample_ids of sampled sites that are NOT in a farm layer ('open' basis). Matched by district, centroid (5 dp)
    and area within 0.01 ha, because patch_id is only stable within one build."""
    layer = layer[layer["land_basis"] == "open"]
    area = {(d, round(float(la), 5), round(float(lo), 5)): float(a)
            for d, la, lo, a in zip(layer["district"], layer["lat"], layer["lon"], layer["area_ha"])}
    missing = []
    for _, r in sample.iterrows():
        k = (r["district"], round(float(r["lat"]), 5), round(float(r["lon"]), 5))
        if k not in area or abs(area[k] - float(r["area_ha"])) > 0.01:
            missing.append(r["sample_id"])
    return missing


def _template(rows: pd.DataFrame, prefix: str, id_cols: list[str], all_cols: list[str]) -> pd.DataFrame:
    out = rows[id_cols[1:]].reset_index(drop=True).copy()
    out.insert(0, "sample_id", sample_ids(prefix, len(out)))
    for c in all_cols[len(id_cols):]:
        out[c] = ""
    return out[all_cols]


def roof_template(data: dict | None = None) -> pd.DataFrame:
    pop = roof_population(data)
    return _template(pop.iloc[draw_indices(len(pop), N_ROOFS)], "R", ROOF_ID_COLUMNS, ROOF_COLUMNS)


def farm_template(data: dict | None = None, fd: dict | None = None) -> pd.DataFrame:
    pop = site_population(data, fd)
    return _template(pop.iloc[draw_indices(len(pop), N_PATCHES)], "F", FARM_ID_COLUMNS, FARM_COLUMNS)


NUMERIC_ID_COLUMNS = {"lat", "lon", "area_in_meters", "area_ha", "patch_id"}


def as_written(df: pd.DataFrame) -> pd.DataFrame:
    """The frame exactly as read back from the CSV that write_template() produces (all strings)."""
    return read_sample(io.StringIO(df.to_csv(index=False, lineterminator="\n")))


def matches_on_disk(template: pd.DataFrame, path, id_cols: list[str]) -> bool:
    """True if the CSV at path holds exactly this draw (same ids, same rows, same order).
    Numbers are compared as numbers, so a spreadsheet that saves 600.0 as 600 does not break the match."""
    if not path.exists():
        return False
    disk, mine = read_sample(path), as_written(template)
    if list(disk.columns[:len(id_cols)]) != id_cols or len(disk) != len(mine):
        return False
    for c in id_cols:
        if c in NUMERIC_ID_COLUMNS:
            a = pd.to_numeric(disk[c], errors="coerce").to_numpy(float)
            b = pd.to_numeric(mine[c], errors="coerce").to_numpy(float)
            if np.isnan(a).any() or not np.allclose(a, b, rtol=0, atol=1e-6):
                return False
        elif not disk[c].equals(mine[c]):
            return False
    return True


def write_template(template: pd.DataFrame, path, id_cols: list[str], filled_cols: list[str]) -> bool:
    """Write the template unless the file already holds this draw. Refuse to replace a file that has labels."""
    if matches_on_disk(template, path, id_cols):
        print(f"{path.relative_to(ROOT)} already holds this draw; nothing written.")
        return False
    if path.exists():
        disk = read_sample(path)
        touched = [c for c in filled_cols if c in disk.columns and (disk[c] != "").any()]
        if touched:
            sys.exit(f"{path.relative_to(ROOT)} holds labels ({', '.join(touched)}) but is not this seed-{SEED} draw. "
                     "The source data probably changed. Move the file away yourself before drawing again; "
                     "nothing was overwritten.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template.to_csv(index=False, lineterminator="\n"), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)} ({len(template)} rows)")
    return True


def build_states() -> dict:
    """Which states the app/data lists cover (app/data/meta.json, src/build_app_data.py)."""
    m = json.loads(APP_META.read_text(encoding="utf-8")) if APP_META.exists() else {}
    sel = m.get("states_selected") or []
    return {"states": sel, "all_india": len(sel) == 36}


def _update_meta(section: str, info: dict) -> None:
    meta = json.loads(SAMPLE_META.read_text(encoding="utf-8")) if SAMPLE_META.exists() else {}
    meta = {k: v for k, v in meta.items() if k in ("roofs", "farms")}
    meta.update({"seed": SEED, "generator": GENERATOR, section: info})
    order = ["seed", "generator", "roofs", "farms"]
    SAMPLE_META.write_text(json.dumps({k: meta[k] for k in order if k in meta}, indent=1, ensure_ascii=False) + "\n",
                           encoding="utf-8")


def cmd_roofs(_args) -> None:
    data = model.load_data()
    p = model.Params()
    pop = roof_population(data)
    if write_template(roof_template(data), ROOF_CSV, ROOF_ID_COLUMNS, ROOF_FILLED):
        _update_meta("roofs", {
            "n": N_ROOFS, "population_size": int(len(pop)), **build_states(),
            "population": "model.big_roofs(data, model.Params(), hand_hidden=False): app/data/big_roofs.csv rows with "
                          f"area_in_meters >= {p.big_roof_min_m2} and (confidence >= {p.min_confidence} or no confidence, "
                          f"i.e. Microsoft), minus outlines at most {p.shed_max_width_m:g} m wide and at least "
                          f"{p.shed_min_length_ratio:g} times longer than wide (greenhouse / farm-shed shape rule); "
                          "roofs hidden by hand are NOT removed",
            "order_before_draw": ["district", "lat", "lon", "area_in_meters"],
            "source": "app/data/big_roofs.csv", "source_sha256": file_sha256(BIG_ROOFS_CSV),
            "params": {"big_roof_min_m2": p.big_roof_min_m2, "min_confidence": p.min_confidence,
                       "shed_max_width_m": p.shed_max_width_m, "shed_min_length_ratio": p.shed_min_length_ratio},
            "drawn_on": date.today().isoformat(),
        })


def cmd_farms(_args) -> None:
    data, fd = model.load_data(), farms.load_farm_data()
    pop = site_population(data, fd)
    fp = farms.FarmParams()
    src = farms.patches_path()
    if write_template(farm_template(data, fd), FARM_CSV, FARM_ID_COLUMNS, FARM_FILLED):
        _update_meta("farms", {
            "n": N_PATCHES, "population_size": int(len(pop)), **build_states(),
            "population": "farms.screen(patches, farms.FarmParams(), ...): the solar-farm sites that pass the default "
                          "screening (the website's candidate sites)",
            "farm_params": fp.as_dict(),
            "order_before_draw": ["patch_id"],
            "source": f"app/data/{src.name}", "source_sha256": file_sha256(src),
            "farm_meta_sha256": file_sha256(src.parent / "farm_meta.json"),
            "drawn_on": date.today().isoformat(),
        })


def cmd_check(_args) -> None:
    data, fd = model.load_data(), farms.load_farm_data()
    ok = True
    for name, template, path, cols in (("roofs", roof_template(data), ROOF_CSV, ROOF_ID_COLUMNS),
                                       ("farms", farm_template(data, fd), FARM_CSV, FARM_ID_COLUMNS)):
        good = matches_on_disk(template, path, cols)
        print(f"{name}: {path.relative_to(ROOT)} {'matches' if good else 'does NOT match'} the seed-{SEED} draw")
        ok &= good
    sys.exit(0 if ok else 1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("roofs").set_defaults(fn=cmd_roofs)
    sub.add_parser("farms").set_defaults(fn=cmd_farms)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
