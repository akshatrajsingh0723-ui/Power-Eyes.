"""The large-roof dataset with only the roofs the app lists now: app/data/big_roofs_listed.csv.

    python src/export_listed_roofs.py                      # write it (all states in big_roofs.csv)
    python src/export_listed_roofs.py --states OD,GA       # only the roofs of these states (ISO 3166-2:IN codes)
    python src/export_listed_roofs.py --check              # exit 1 if the file on disk is not what this script would write

Same format as app/data/big_roofs.csv (district, state, area, confidence, source, centre, bounding box, ...): the header
and every kept line are copied byte for byte, in the original order, so the columns, number formatting and line endings
cannot change. Only rows are left out. A row is kept when it is on the large-roof list with the DEFAULT settings
(app/model.py big_roofs(data, Params())): at least 500 m2, Google confidence >= 0.70 or a Microsoft footprint, not a long,
narrow greenhouse / farm-shed shape, and not hidden by hand in app/data/roof_exclusions.csv. Nothing is added, moved or
rounded. Before writing, every row of big_roofs.csv is checked: its district is a district of app/data/district_areas.csv,
its state is that district's state, and its centre lies inside the national grid (India: 68-98 E, 6-38 N).

Derived from Google-Microsoft Open Buildings by VIDA, so the file is ODbL v1.0 like big_roofs.csv.
Run it again after app/data/big_roofs.csv, app/data/roof_exclusions.csv or the default Params change
(tests/test_roof_filter.py checks it).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402
import model  # noqa: E402

SOURCE = model.DATA / "big_roofs.csv"
OUT = model.DATA / "big_roofs_listed.csv"


def check_rows(rows: pd.DataFrame, areas: pd.DataFrame | None) -> None:
    """Every roof: a known district, that district's state, a centre inside the national grid."""
    if "state" not in rows.columns:
        raise ValueError(f"{SOURCE.name}: no state column")
    out = ~rows["lat"].between(*model.INDIA_LAT) | ~rows["lon"].between(*model.INDIA_LON)
    if out.any():
        raise ValueError(f"{SOURCE.name}: {int(out.sum())} roofs lie outside India's grid, e.g. "
                         f"{rows.loc[out, ['district', 'lat', 'lon']].head(3).to_dict(orient='records')}")
    if areas is not None:
        st = areas.set_index("district")["state"]
        unknown = ~rows["district"].isin(st.index)
        if unknown.any():
            raise ValueError(f"{SOURCE.name}: districts not in district_areas.csv: {sorted(set(rows.loc[unknown, 'district']))[:10]}")
        wrong = rows["state"].to_numpy() != rows["district"].map(st).to_numpy()
        if wrong.any():
            raise ValueError(f"{SOURCE.name}: {int(wrong.sum())} roofs carry another state than their district's, e.g. "
                             f"{rows.loc[wrong, ['district', 'state']].head(3).to_dict(orient='records')}")


def build(data: dict | None = None, states: list[str] | None = None) -> bytes:
    """The file's bytes. states: state names to keep (None = every state of the build). Rows of districts outside the
    build's district list (app/data/district_areas.csv; another step may have run on more states) are not listed."""
    data = model.load_data() if data is None else data
    raw = SOURCE.read_bytes().splitlines(keepends=True)
    rows = pd.read_csv(SOURCE)          # every line, to keep lines and rows aligned (load_data keeps the build's districts)
    if len(raw) != len(rows) + 1:
        raise ValueError(f"{SOURCE.name}: {len(raw) - 1} data lines but {len(rows)} parsed rows (quoted line breaks?)")
    areas = data.get("areas")
    if areas is not None:
        check_rows(rows[rows["district"].isin(set(areas["district"]))], areas)
    else:
        check_rows(rows, None)
    keys = model.roof_key(rows["district"], rows["lat"], rows["lon"], rows["area_in_meters"])
    if keys.duplicated().any():
        raise ValueError(f"{SOURCE.name}: two rows share district, position and area")
    listed = model.big_roofs(data, model.Params())
    keep = set(model.roof_key(listed["district"], listed["lat"], listed["lon"], listed["area_in_meters"]))
    in_states = (rows["state"].isin(states) if states is not None else pd.Series(True, index=rows.index)).to_numpy()
    lines = [raw[0]] + [line for line, k, st in zip(raw[1:], keys, in_states) if st and k in keep]
    expect = len(listed) if states is None else int(listed["state"].isin(states).sum())
    if len(lines) - 1 != expect:
        raise ValueError(f"kept {len(lines) - 1} lines for {expect} listed roofs")
    return b"".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Write app/data/big_roofs_listed.csv (the large roofs listed by default).")
    ap.add_argument("--states", help="comma-separated ISO 3166-2:IN codes (default: all 36)")
    ap.add_argument("--check", action="store_true", help="exit 1 if the file on disk is stale")
    a = ap.parse_args(argv)
    states = None
    if a.states:
        codes = [c.strip().upper() for c in a.states.split(",") if c.strip()]
        bad = [c for c in codes if c not in ic.STATE_CODES]
        if bad:
            raise SystemExit(f"unknown state codes {bad}")
        states = [ic.STATE_NAME[c] for c in codes]
    out = build(states=states)
    if a.check:
        same = OUT.exists() and OUT.read_bytes() == out
        print(f"{OUT} {'is up to date' if same else 'is STALE: run python src/export_listed_roofs.py'}")
        sys.exit(0 if same else 1)
    OUT.write_bytes(out)
    src, new = pd.read_csv(SOURCE), pd.read_csv(OUT)
    by_state = new["state"].value_counts().sort_index().to_dict() if len(new) else {}
    print(f"wrote {OUT}: {len(new):,} of {len(src):,} rows, columns {list(new.columns)}; per state {by_state}")


if __name__ == "__main__":
    main()
