"""Transparent district model for India: technical potential, adoption gap, priority score, recommendations.

Every number here is either read from a sourced file in app/data/ or is a named, user-adjustable assumption in `Params`.
Nothing is trained on hidden data. Heuristic rules are labelled as such.

The analysis units are the OpenStreetMap districts of India (docs/INDIA_PLAN.md, D1), keyed by `district` (unique in India,
see src/india_common.unique_district_keys) and carrying their `state`. District adoption numbers come from the third-party
tracker (app/data/adoption.csv).

Ranking units. The tracker counts some groups of OSM districts together (an old parent district that was divided, a
whole State/UT): src/clean_adoption.py keeps each such group as one "adoption unit" (app/data/adoption_units.csv; its
member districts have `listed` False and the unit's name in `unit` in adoption.csv) and never splits its numbers. The
model ranks such a group as one unit. A ranking unit is either one district the tracker lists on its own, or one
adoption unit with its member districts. Its size (candidate roofs, footprints, roof area, potential MW and GWh with
each district's own GHI, area) is the sum over its districts; its adoption numbers are the tracker's totals for it. The
fit, the coverage check, the percentile ranks, the priority score, the national and state ranks and the tiers are all
computed over ranking units. The district table keeps one row per district (its own potential), and a member of a
shared unit carries the unit's adoption numbers, score, ranks, tier and advice (identical across the members).
A district the tracker does not list at all (no row and no unit) keeps its technical potential but has no adoption
metrics, no priority score and no rank: those are NaN (missing), never zero.

The method is that of the single-state map this project extends (docs/INDIA_PLAN.md), scaled to the country (plan D6):
the expected-installs baseline is fitted over every ranking unit of India, the percentile ranks and the priority rank
are national, each unit also gets its rank within its state, tiers are shares of the national ranking, and the
"official" adoption basis scales each state's units to that state's official total (official / tracker state total).
With only single-district units (no adoption unit), every result is exactly that of the per-district model.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd

# app/data/, or another folder with the same files (INDIA_SOLAR_APP_DATA, e.g. to run the tests on a regression copy)
DATA = Path(os.environ.get("INDIA_SOLAR_APP_DATA") or Path(__file__).parent / "data")

# Lower edge of each bin written by the footprint pass (src/process_vida.py)
AREA_BIN_LOW = {"<20": 0, "20-40": 20, "40-60": 40, "60-100": 60, "100-200": 100, "200-500": 200, ">=500": 500}
CONF_BIN_LOW = {"na": None, "<0.65": 0.0, "0.65-0.7": 0.65, "0.7-0.75": 0.70, "0.75-0.8": 0.75, "0.8-0.9": 0.80, ">=0.9": 0.90}
# Adoption columns of adoption.csv (tracker, third-party). "official" basis scales the counts, not the average system size.
ADOPTION_COLS = ["installs", "applications", "capacity_mw", "avg_system_kw", "subsidy_cr", "added_7d"]
SCALED_COLS = ["installs", "applications", "capacity_mw", "subsidy_cr", "added_7d"]
TIERS = ("High", "Medium", "Low")
# Adoption units (copy of data/processed/adoption_units.csv, src/clean_adoption.py): the tracker's totals for groups of
# OSM districts it counts together. `districts` lists the member district keys (';'-separated; empty for a tracker row
# no OSM district can be named, kind "unmatched": its numbers are in the state total but on no district).
UNITS_FILE = "adoption_units.csv"
UNIT_FILE_COLUMNS = ["unit", "state", "kind", "tracker_names", "districts"] + ADOPTION_COLS + ["as_on"]
# Size of a ranking unit: sums over its districts (potential_gwh: each district with its own GHI)
UNIT_SUM_COLS = ["candidates", "all_footprints", "roof_area_m2", "usable_area_m2", "potential_mw", "potential_gwh", "area_km2"]
# Columns of the district table holding the value of the district's ranking unit (identical across a shared unit)
UNIT_VALUE_COLS = ["installs", "applications", "pending", "conversion_pct", "capacity_mw", "avg_system_kw", "subsidy_cr",
                   "added_7d", "penetration_pct", "untapped_mw", "installs_per_1k_candidates", "expected_installs",
                   "adoption_gap_pct", "coverage_flag", "priority_score", "priority_rank", "state_rank", "priority_tier",
                   "recommendations"]


@dataclass
class Params:
    # Which buildings count as candidate rooftops
    min_area_m2: int = 40            # footprints below this are excluded (sheds, kiosks, ML noise)
    min_confidence: float = 0.70     # Google V3 model confidence threshold (Microsoft rows have none and are kept)
    # Physical assumptions (rules of thumb, adjustable; see Methods tab)
    usable_fraction: float = 0.40    # share of footprint usable for panels (shading, obstructions, access)
    m2_per_kwp: float = 10.0         # shadow-free roof area needed per kWp
    performance_ratio: float = 0.75  # system losses (temperature, inverter, soiling, wiring)
    # Adoption basis
    adoption_basis: str = "tracker"  # "tracker" (latest, third-party) or "official" (each state's district shares scaled
    #                                  to that state's official total, Lok Sabha USQ 1698 annexure)
    # Priority weights (normalised internally). Defaults favour size-adjusted adoption signals so the ranking
    # is not just "biggest district first"; untapped MW keeps a smaller, deliberate scale term.
    w_gap: float = 0.35              # fewer installs than expected from building stock
    w_low_penetration: float = 0.30  # small share of potential installed
    w_low_conversion: float = 0.15   # applications not turning into installs (pipeline problem)
    w_untapped: float = 0.20         # absolute untapped MW (scale)
    # Priority tiers (ASSUMPTION, India only): shares of the national priority ranking of the ranking units (a district
    # the tracker lists on its own, or an adoption unit of districts it counts together). The single-state map cut its
    # ranking into thirds (top third High, middle third Medium, bottom third Low); India keeps the same thirds of the
    # national ranking. Rank <= round(n * tier_high_pct / 100) is High, rank <= round(n * (tier_high_pct + tier_medium_pct)
    # / 100) is Medium, the rest Low (n = number of ranking units).
    tier_high_pct: float = 100 / 3
    tier_medium_pct: float = 100 / 3
    # Data-coverage check (ASSUMPTION, a rule of thumb): a ranking unit (or a district the tracker does not list) whose
    # footprints per km2 are below this share of the national median over districts is flagged "verify coverage"; a
    # flagged unit is left out of the expected-installs fit. Sparse but real settlement (deserts, high mountains, forests)
    # is flagged too: the flag asks for a check, it does not say the data are wrong.
    coverage_low_share: float = 0.25
    # Rooftop site finder
    home_max_m2: int = 200           # candidate roofs below this size count as home-size (one household, a few kW)
    big_roof_min_m2: int = 500       # roofs at least this big go to the large-roof list (institutions, offices, sheds)
    osm_match_m: float = 15.0        # an OSM solar feature within this distance of a roof's bounding box marks it "known solar"
    # Greenhouse / farm-shed rule for the large-roof list (a shape rule of thumb, NOT validated; see roof_shape()).
    # Polytunnel greenhouses and poultry sheds are long and narrow; a listed outline at most shed_max_width_m wide AND
    # at least shed_min_length_ratio times longer than wide is left off the list. 0 turns the rule off.
    shed_max_width_m: float = 18.0
    shed_min_length_ratio: float = 4.0

    def as_dict(self) -> dict:
        return asdict(self)


def _read_grid(path: Path) -> pd.DataFrame:
    """The rooftop grid. Labels stay categorical (the national grid has tens of millions of rows: string columns would
    take several GB); counts and areas are widened so sums cannot overflow."""
    import pyarrow.parquet as pq
    labels = ["district", "area_cls", "conf_cls"]
    g = pq.read_table(path, read_dictionary=labels).to_pandas()   # dictionary-encoded columns arrive as categoricals
    for c in labels:
        if not isinstance(g[c].dtype, pd.CategoricalDtype):
            g[c] = g[c].astype("category")
    return g.astype({"cell_id": "int64", "count": "int32", "area_m2": "float64"})


def load_data(data_dir: Path = DATA) -> dict:
    """Every model input in app/data/ (file contracts: docs/INDIA_PLAN.md).

    district_areas.csv (src/build_app_data.py) is the list of districts the build covers (all of India, or the states of
    a pilot). Rows of the other inputs for districts outside it (another step may have run on more states) are left
    out here, and data["dropped"] counts them per file; a district of the list that an input lacks is an error in
    compute(). OSM solar features, the tracker's daily series and the adoption units (adoption_units.csv, units never
    cross a state border) are kept for the states of the list."""
    data_dir = Path(data_dir)
    areas = pd.read_csv(data_dir / "district_areas.csv")
    keep, states = set(areas["district"]), set(areas["state"])
    dropped = {}

    def only(name: str, df: pd.DataFrame, col: str = "district", allowed: set = keep) -> pd.DataFrame:
        m = df[col].isin(allowed)
        if not m.all():
            dropped[name] = int((~m).sum())
            df = df[m].reset_index(drop=True)
        return df

    grid = _read_grid(data_dir / "rooftop_grid.parquet")
    grid = only("rooftop_grid.parquet", grid)
    if isinstance(grid["district"].dtype, pd.CategoricalDtype):
        grid["district"] = grid["district"].cat.remove_unused_categories()
    osm = pd.read_csv(data_dir / "osm_solar.csv")
    return {
        "bins": only("building_bins.csv", pd.read_csv(data_dir / "building_bins.csv")),
        "adoption": only("adoption.csv", pd.read_csv(data_dir / "adoption.csv")),
        "units": only(UNITS_FILE, read_units(data_dir / UNITS_FILE), "state", states),
        "solar": only("solar_resource.csv", pd.read_csv(data_dir / "solar_resource.csv")),
        "areas": areas,
        "daily": only("tracker_daily.csv", pd.read_csv(data_dir / "tracker_daily.csv", parse_dates=["date"]), "state", states),
        "geojson": json.loads((data_dir / "districts.geojson").read_text(encoding="utf-8")),
        "meta": json.loads((data_dir / "meta.json").read_text(encoding="utf-8")),
        # Rooftop site finder (national 0.01 degree grid, src/india_common.py)
        "grid": grid,
        "big_roofs": only("big_roofs.csv", pd.read_csv(data_dir / "big_roofs.csv")),
        "osm_solar": only("osm_solar.csv", osm, "state", states) if "state" in osm.columns else osm,
        # large roofs a person hid after checking them on imagery (greenhouses, farm sheds, not buildings)
        "roof_exclusions": read_roof_exclusions(data_dir / ROOF_EXCLUSIONS_FILE),
        "dropped": dropped,
    }


def read_units(path: Path) -> pd.DataFrame:
    """The adoption units (UNIT_FILE_COLUMNS). A missing file means no unit: then no district of adoption.csv may name
    one (compute() checks)."""
    if not Path(path).exists():
        return pd.DataFrame(columns=UNIT_FILE_COLUMNS)
    u = pd.read_csv(path, dtype={"unit": str, "state": str, "kind": str, "tracker_names": str, "districts": str,
                                 "as_on": str})
    missing = [c for c in UNIT_FILE_COLUMNS if c not in u.columns]
    if missing:
        raise ValueError(f"{path} has no column {missing}")
    return u


def unit_members(districts) -> list[str]:
    """Member district keys of an adoption unit from its `districts` field (';'-separated; empty or missing: none)."""
    if districts is None or (isinstance(districts, float) and np.isnan(districts)):
        return []
    return [d.strip() for d in str(districts).split(";") if d.strip()]


def _lookup(s: pd.Series, table: dict) -> np.ndarray:
    """Numeric value of each label (string or categorical column) from table; None in the table gives NaN.
    A label the table does not know is an error (it would otherwise be dropped or kept silently)."""
    if isinstance(s.dtype, pd.CategoricalDtype):
        cats = [str(c) for c in s.cat.categories]
        unknown = [c for c in cats if c not in table]
        vals = np.array([np.nan if table.get(c) is None else table[c] for c in cats] + [np.nan], dtype=float)
        codes = s.cat.codes.to_numpy()
        used = np.unique(codes)
        bad = sorted({cats[i] for i in used if i >= 0 and cats[i] in unknown} | ({"<missing>"} if (used < 0).any() else set()))
        if bad:
            raise ValueError(f"{s.name}: labels not in {list(table)}: {bad}")
        return vals[codes]
    unknown = set(s.dropna().unique()) - set(table)
    if unknown or s.isna().any():
        raise ValueError(f"{s.name}: labels not in {list(table)}: {sorted(map(str, unknown))}")
    return s.map(lambda v: np.nan if table[v] is None else table[v]).to_numpy(dtype=float)


def candidate_buildings(bins: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Count and roof area of footprints passing the size and confidence filters, per district."""
    area_ok = _lookup(bins["area_bin"], AREA_BIN_LOW) >= p.min_area_m2
    conf_low = _lookup(bins["conf_bin"], CONF_BIN_LOW)
    conf_ok = np.isnan(conf_low) | (conf_low >= p.min_confidence - 1e-9)
    kept = bins[area_ok & conf_ok]
    out = kept.groupby("district").agg(candidates=("count", "sum"), roof_area_m2=("area_m2", "sum"))
    allb = bins.groupby("district").agg(all_footprints=("count", "sum"))
    return allb.join(out).fillna(0).reset_index()


def _pct_rank(s: pd.Series, ascending: bool = True) -> pd.Series:
    """Percentile rank (0-1]. A missing value (e.g. conversion of a district with no applications) gets the lowest
    ranks, so it counts as the lowest priority on that term; with no missing values this is the plain percentile rank."""
    return s.rank(pct=True, ascending=ascending, na_option="top")


def fit_expected_installs(df: pd.DataFrame) -> tuple[pd.Series, dict]:
    """Baseline: log(installs) = a + b*log(candidates). Returns expected installs and fit stats incl. leave-one-out."""
    x = np.log(df["candidates"].clip(lower=1).to_numpy(dtype=float))
    y = np.log(df["installs"].clip(lower=1).to_numpy(dtype=float))
    if len(x) < 3:
        raise ValueError(f"the expected-installs fit needs at least 3 listed districts, got {len(x)}")
    A = np.c_[np.ones_like(x), x]
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    pred = A @ coef
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    loo = []
    for i in range(len(x)):
        m = np.arange(len(x)) != i
        c, *_ = np.linalg.lstsq(A[m], y[m], rcond=None)
        loo.append(abs(float(A[i] @ c - y[i])))
    stats = {
        "intercept": float(coef[0]), "slope": float(coef[1]),
        "r2": 1 - ss_res / ss_tot if ss_tot else float("nan"),
        "loo_median_abs_pct_error": float(np.median(np.expm1(np.array(loo))) * 100),
        "n": int(len(x)),
    }
    return pd.Series(np.exp(pred), index=df.index), stats


def recommend(r: pd.Series, med: dict) -> list[str]:
    """Rule-based (heuristic, not validated) suggestions. Thresholds are shown in the Methods tab.
    r: a ranking unit (listed True) or a district the tracker does not list (listed False), which gets only the
    coverage note. med: national medians of the ranking units."""
    recs = []
    if r["coverage_flag"]:
        recs.append("Data check: building-footprint density is unusually low here; verify coverage before acting.")
    if not r["listed"]:
        recs.append("No adoption advice: the tracker does not list this district, so it has no adoption numbers, "
                    "priority score or rank. Its rooftop potential is shown.")
        return recs
    if r["conversion_pct"] < 55:
        recs.append(f"Clear the pipeline: {int(r['pending']):,} applications not yet installed "
                    f"({r['conversion_pct']:.0f}% converted). Fast-track DISCOM inspection and net-metering.")
    if r["penetration_pct"] < med["penetration_pct"] and r["untapped_mw"] > med["untapped_mw"]:
        recs.append("Generate demand: large untapped rooftop potential with below-median uptake. "
                    "Awareness camps, loan and subsidy facilitation.")
    if r["adoption_gap_pct"] < -30:
        recs.append(f"Under-adopting: {abs(r['adoption_gap_pct']):.0f}% fewer installs than districts with a similar "
                    "building stock. Investigate local barriers (vendor availability, awareness, affordability).")
    if r["avg_system_kw"] < 1.9:
        recs.append(f"Small systems dominate (average {r['avg_system_kw']:.2f} kW): 1-2 kW packages or the "
                    "utility-led aggregation model may fit better.")
    if not recs:
        recs.append("On track: keep installer capacity and quality inspections in step with demand.")
    return recs


def _as_bool(s: pd.Series) -> pd.Series:
    if s.dtype == bool:
        return s
    m = s.astype(str).str.strip().str.lower().map({"true": True, "1": True, "false": False, "0": False})
    if m.isna().any():
        raise ValueError(f"adoption.csv: listed must be True or False, found {sorted(set(s[m.isna()].astype(str)))}")
    return m.astype(bool)


def official_scale(data: dict) -> dict[str, float]:
    """Per state with a ranking unit (a listed district, or a district in an adoption unit): official installs (Lok
    Sabha USQ 1698 annexure) / the tracker's state total (its headline: the listed districts plus the adoption units),
    both from meta.json. Multiplying a state's unit counts by it keeps each unit's share of the state's tracker total,
    so the state total becomes the official figure (less the share of any unit that holds no OSM district)."""
    a = data["adoption"]
    in_unit = a["unit"].fillna("").astype(str).str.strip().ne("") if "unit" in a.columns else False
    states = sorted(a.loc[_as_bool(a["listed"]) | in_unit, "state"].unique())
    official, tracker = data["meta"]["official"]["states"], data["meta"]["tracker"]["states"]
    out = {}
    for state in states:
        o, t = official.get(state, {}).get("installs"), tracker.get(state, {}).get("installs")
        if o is None:
            raise ValueError(f"no official installs for {state} in meta.json: the official basis cannot be used")
        if not t or t <= 0:
            raise ValueError(f"no tracker total for {state} in meta.json: the official basis cannot scale its districts")
        out[state] = float(o) / float(t)
    return out


def _join(data: dict) -> pd.DataFrame:
    """One row per district: footprints (bins), adoption, solar resource and area. Every source must hold exactly the same
    districts (adoption.csv has a row for every district, `listed` False where the tracker has none)."""
    sources = {"building_bins.csv": data["bins"]["district"], "adoption.csv": data["adoption"]["district"],
               "solar_resource.csv": data["solar"]["district"], "district_areas.csv": data["areas"]["district"]}
    ref = set(data["areas"]["district"])
    for name, s in sources.items():
        if name != "building_bins.csv" and s.duplicated().any():
            raise ValueError(f"District join failed: {name} lists a district twice: {sorted(set(s[s.duplicated()]))[:10]}")
        if set(s) != ref:
            miss, extra = sorted(ref - set(s)), sorted(set(s) - ref)
            raise ValueError(f"District join failed: {name} misses {miss[:10]} ({len(miss)}) and has extra {extra[:10]} "
                             f"({len(extra)}) compared with district_areas.csv")
    adop = data["adoption"]
    if "state" in adop.columns:
        st = adop.set_index("district")["state"]
        area_st = data["areas"].set_index("district")["state"]
        bad = st.index[st != area_st.reindex(st.index)]
        if len(bad):
            raise ValueError(f"District join failed: adoption.csv gives another state for {list(bad)[:10]}")
        adop = adop.drop(columns="state")
    missing = [c for c in ["listed"] + ADOPTION_COLS if c not in adop.columns]
    if missing:
        raise ValueError(f"adoption.csv has no column {missing}")
    # passed through for the website: tracker date and rows, and the adoption unit an unlisted district belongs to
    adop = adop[["district", "listed"] + ADOPTION_COLS + [c for c in ("as_on", "tracker_names", "unit") if c in adop.columns]]
    solar = data["solar"][["district", "ghi_kwh_m2_day"]]
    return (data["areas"][["district", "state", "area_km2"]].merge(adop, on="district", how="left")
            .merge(solar, on="district", how="left"))


def _ranking_units(df: pd.DataFrame, units: pd.DataFrame | None) -> tuple[pd.Series, pd.DataFrame, list[str]]:
    """The ranking unit of every district, checked against the adoption units.

    df: one row per district with district, state, listed (the tracker lists the district on its own) and, when
    adoption.csv has it, unit (the adoption unit holding an unlisted district). units: adoption_units.csv rows (those of
    other states are ignored). Returns
      rank_unit  per row of df: the district key for a listed district, the unit name for a member of an adoption unit,
                 "" for a district the tracker does not list at all;
      shared     the adoption units holding districts of df (index: unit name; state, ADOPTION_COLS, as_on,
                 tracker_names: the tracker's totals for the unit);
      unplaced   names of the adoption units of df's states that hold no OSM district (kind "unmatched"): their numbers
                 are in the tracker's state total but on no district, so they are in no ranking unit.
    Inconsistent files (members that differ from the unit's `districts`, a unit in two states, a listed district that
    is also in a unit, a unit without numbers) are errors: a unit is never split, guessed or dropped silently."""
    unit = (df["unit"] if "unit" in df.columns else pd.Series("", index=df.index)).fillna("").astype(str).str.strip()
    listed = df["listed"].astype(bool)
    both = listed & unit.ne("")
    if both.any():
        raise ValueError(f"adoption.csv: listed districts that are also in an adoption unit: {df.loc[both, 'district'].tolist()[:10]}")
    member = ~listed & unit.ne("")
    u = units if units is not None else pd.DataFrame(columns=UNIT_FILE_COLUMNS)
    u = u[u["state"].isin(set(df["state"]))]
    if u["unit"].duplicated().any():
        raise ValueError(f"{UNITS_FILE}: a unit is listed twice: {sorted(set(u.loc[u['unit'].duplicated(), 'unit']))}")
    u = u.set_index("unit", drop=False)
    named = set(unit[member])
    unplaced = sorted(n for n, ds in zip(u["unit"], u["districts"]) if not unit_members(ds))
    for name, ds in zip(u["unit"], u["districts"]):
        if unit_members(ds) and name not in named:
            raise ValueError(f"{UNITS_FILE}: unit {name!r} holds {unit_members(ds)}, but adoption.csv puts none of them in it")
    for name in sorted(named):
        if name not in u.index:
            raise ValueError(f"adoption.csv puts districts in the adoption unit {name!r}, which {UNITS_FILE} does not have "
                             "(run src/build_app_data.py, which copies it from data/processed)")
        got = df.loc[member & unit.eq(name)]
        want = unit_members(u.at[name, "districts"])
        if sorted(got["district"]) != sorted(want):
            raise ValueError(f"adoption unit {name!r}: adoption.csv puts {sorted(got['district'])} in it, {UNITS_FILE} "
                             f"lists {sorted(want)}")
        if set(got["state"]) != {u.at[name, "state"]}:
            raise ValueError(f"adoption unit {name!r} ({u.at[name, 'state']}) holds districts of {sorted(set(got['state']))}")
        if pd.isna(u.loc[name, ["installs", "applications", "capacity_mw"]]).any():
            raise ValueError(f"{UNITS_FILE}: unit {name!r} has no installs, applications or capacity")
    shared = u.loc[sorted(named), ["state"] + ADOPTION_COLS + ["as_on", "tracker_names"]].astype({c: float for c in ADOPTION_COLS})
    clash = set(df.loc[listed, "district"]) & set(shared.index)
    if clash:
        raise ValueError(f"adoption unit names equal to district keys: {sorted(clash)}")
    rank_unit = pd.Series(np.where(listed, df["district"].astype(str), np.where(member, unit, "")), index=df.index,
                          dtype=object)
    return rank_unit, shared, unplaced


def compute(data: dict, p: Params) -> tuple[pd.DataFrame, dict]:
    """The district table and a summary with national and per-state totals (_summary).

    One row per district, sorted by national priority rank (the districts of a shared unit together, by state and
    district), districts the tracker does not list last. Columns:
      the district's own size and potential: candidates, all_footprints, roof_area_m2, usable_area_m2, potential_mw,
        yield_kwh_per_kwp, potential_gwh, ghi_kwh_m2_day, area_km2, footprints_per_km2; state; as_on, tracker_names,
        unit (from adoption.csv; for a member of a shared unit, as_on and tracker_names are the unit's);
      listed: True when the tracker covers the district (its own row, or the adoption unit it is in);
      its ranking unit: rank_unit (the district key, the adoption unit's name, or "" when not listed), unit_districts
        (member district keys; [] when not listed), unit_shared (more than one district), unit_candidates,
        unit_potential_mw, unit_potential_gwh (sums over the unit; NA / NaN when not listed);
      UNIT_VALUE_COLS: the value of the district's ranking unit, identical across the districts of a shared unit; NaN /
        NA for a district the tracker does not list, except coverage_flag and recommendations (then its own)."""
    if p.adoption_basis not in ("tracker", "official"):
        raise ValueError(f"adoption_basis must be 'tracker' or 'official', not {p.adoption_basis!r}")
    base = _join(data)
    cand = candidate_buildings(data["bins"], p)
    df = cand.merge(base, on="district", how="left").sort_values("district").reset_index(drop=True)
    alone = _as_bool(df["listed"])                  # adoption.csv: the tracker lists the district on its own
    df["listed"] = alone
    if df.loc[~alone, ADOPTION_COLS].notna().any().any():
        raise ValueError("adoption.csv: a district with listed=False has adoption numbers (they must be empty)")
    if df.loc[alone, ["installs", "applications", "capacity_mw"]].isna().any().any():
        raise ValueError("adoption.csv: a listed district has no installs, applications or capacity")
    if df[["ghi_kwh_m2_day", "area_km2"]].isna().any().any():
        raise ValueError("District join failed: a district has no solar resource or no area")
    df["rank_unit"], shared, unplaced = _ranking_units(df, data.get("units"))
    ranked = df["rank_unit"].ne("")
    for c in ADOPTION_COLS:
        df[c] = df[c].astype(float)

    # Technical potential (every district, listed or not)
    df["usable_area_m2"] = df["roof_area_m2"] * p.usable_fraction
    df["potential_mw"] = df["usable_area_m2"] / p.m2_per_kwp / 1000
    df["yield_kwh_per_kwp"] = df["ghi_kwh_m2_day"] * 365 * p.performance_ratio
    df["potential_gwh"] = df["potential_mw"] * df["yield_kwh_per_kwp"] / 1000
    df["footprints_per_km2"] = df["all_footprints"] / df["area_km2"]
    median_density = float(df["footprints_per_km2"].median())
    df["coverage_flag"] = df["footprints_per_km2"] < p.coverage_low_share * median_density   # own (unlisted districts)

    # Ranking units: size summed over their districts; adoption = the tracker's numbers for the unit (a listed district's
    # own row, or the adoption unit's totals, never split and never summed from district rows)
    U = (df[ranked].groupby("rank_unit", sort=True)
         .agg(state=("state", "first"), unit_districts=("district", list), **{c: (c, "sum") for c in UNIT_SUM_COLS}))
    nums = pd.concat([df.loc[alone].set_index("district")[ADOPTION_COLS], shared[ADOPTION_COLS]])
    U = U.join(nums)

    scale = {s: 1.0 for s in sorted(U["state"].unique())}
    if p.adoption_basis == "official":
        scale = official_scale(data)
    factor = U["state"].map(scale).astype(float)
    for c in SCALED_COLS:
        U[c] = U[c] * factor

    U["pending"] = (U["applications"] - U["installs"]).clip(lower=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        U["conversion_pct"] = (U["installs"] / U["applications"] * 100).replace([np.inf, -np.inf], np.nan)
        U["untapped_mw"] = (U["potential_mw"] - U["capacity_mw"]).clip(lower=0)
        U["penetration_pct"] = (U["capacity_mw"] / U["potential_mw"] * 100).replace([np.inf, -np.inf], np.nan)
    U["installs_per_1k_candidates"] = U["installs"] / U["candidates"].clip(lower=1) * 1000
    U["footprints_per_km2"] = U["all_footprints"] / U["area_km2"]
    U["coverage_flag"] = U["footprints_per_km2"] < p.coverage_low_share * median_density

    # Baseline: how many installs would we expect from the building stock alone? (ranking units of all India)
    ok = ~U["coverage_flag"]
    expected, fit = fit_expected_installs(U[ok])
    U["expected_installs"] = np.nan
    U.loc[ok, "expected_installs"] = expected
    flagged = U["coverage_flag"]
    if flagged.any():
        U.loc[flagged, "expected_installs"] = np.exp(fit["intercept"] + fit["slope"] * np.log(U.loc[flagged, "candidates"].clip(lower=1)))
    U["adoption_gap_pct"] = (U["installs"] / U["expected_installs"] - 1) * 100

    # Priority score: weighted national percentile ranks (0-100) over the ranking units.
    w = np.array([p.w_gap, p.w_low_penetration, p.w_low_conversion, p.w_untapped], dtype=float)
    w = w / w.sum() if w.sum() > 0 else np.full(4, 0.25)
    U["priority_score"] = 100 * (
        w[0] * _pct_rank(U["adoption_gap_pct"], ascending=False)
        + w[1] * _pct_rank(U["penetration_pct"], ascending=False)
        + w[2] * _pct_rank(U["conversion_pct"], ascending=False)
        + w[3] * _pct_rank(U["untapped_mw"])
    )
    # ties keep the order of the unit keys (district key or unit name)
    U["priority_rank"] = U["priority_score"].rank(ascending=False, method="first").astype("int64")
    U["state_rank"] = U.groupby("state")["priority_rank"].rank(method="first").astype("int64")
    n = len(U)
    high_n = int(np.floor(n * p.tier_high_pct / 100 + 0.5))
    med_n = int(np.floor(n * (p.tier_high_pct + p.tier_medium_pct) / 100 + 0.5))
    r = U["priority_rank"].to_numpy()
    U["priority_tier"] = np.where(r <= high_n, TIERS[0], np.where(r <= med_n, TIERS[1], TIERS[2])).astype(object)
    U["listed"] = True

    med = {"penetration_pct": U["penetration_pct"].median(), "untapped_mw": U["untapped_mw"].median()}

    def unit_recs(u: pd.Series) -> list[str]:
        recs = recommend(u, med)
        k = len(u["unit_districts"])
        if k > 1:
            recs.insert(0, f"Counted together: the tracker reports these {k} districts as one ({u.name}); the adoption "
                           "figures, the ranks and this advice are for all of them together.")
        return recs
    U["recommendations"] = [unit_recs(u) for _, u in U.iterrows()]

    # Back to one row per district: the unit's values on every district of the unit
    idx = df.loc[ranked, "rank_unit"].to_numpy()
    member = ranked & df["rank_unit"].ne(df["district"])
    for c in ("as_on", "tracker_names"):
        if c in df.columns and member.any():
            df[c] = df[c].astype(object)
            df.loc[member, c] = shared.loc[df.loc[member, "rank_unit"], c].to_numpy()
    for c in ["installs", "applications", "pending", "conversion_pct", "capacity_mw", "avg_system_kw", "subsidy_cr",
              "added_7d", "penetration_pct", "untapped_mw", "installs_per_1k_candidates", "expected_installs",
              "adoption_gap_pct", "priority_score"]:
        df[c] = np.nan
        df.loc[ranked, c] = U.loc[idx, c].to_numpy(dtype=float)
    df.loc[ranked, "coverage_flag"] = U.loc[idx, "coverage_flag"].to_numpy(dtype=bool)
    for c in ("priority_rank", "state_rank"):
        df[c] = pd.array([pd.NA] * len(df), dtype="Int64")
        df.loc[ranked, c] = U.loc[idx, c].to_numpy(dtype=np.int64)
    tier = np.full(len(df), None, dtype=object)
    tier[ranked.to_numpy()] = U.loc[idx, "priority_tier"].to_numpy()
    df["priority_tier"] = tier                              # missing (not a tier) where the tracker has no numbers
    df["listed"] = ranked
    df["unit_districts"] = [list(U.at[u, "unit_districts"]) if u else [] for u in df["rank_unit"]]
    df["unit_shared"] = df["unit_districts"].map(len) > 1
    df["unit_candidates"] = pd.array([pd.NA] * len(df), dtype="Int64")
    df.loc[ranked, "unit_candidates"] = U.loc[idx, "candidates"].to_numpy(dtype=np.int64)
    df["unit_potential_mw"], df["unit_potential_gwh"] = np.nan, np.nan
    df.loc[ranked, "unit_potential_mw"] = U.loc[idx, "potential_mw"].to_numpy(dtype=float)
    df.loc[ranked, "unit_potential_gwh"] = U.loc[idx, "potential_gwh"].to_numpy(dtype=float)
    df["recommendations"] = [list(U.at[u, "recommendations"]) if u else recommend(row, med)
                             for u, (_, row) in zip(df["rank_unit"], df.iterrows())]

    df = df.sort_values(["priority_rank", "state", "district"], na_position="last").reset_index(drop=True)
    summary = _summary(df, fit, scale, median_density, p, data["meta"], unplaced)
    return df, summary


def ranking_rows(df: pd.DataFrame) -> pd.DataFrame:
    """One row per ranking unit of a district table from compute(): its first district, which carries the unit's
    adoption numbers, score, ranks and tier, and the unit sums (unit_candidates, unit_potential_mw, ...). Adoption totals
    must be summed over these rows, never over the districts of a shared unit."""
    L = df[df["listed"]]
    return L.drop_duplicates("rank_unit") if "rank_unit" in L.columns else L


def state_totals(df: pd.DataFrame, meta: dict | None = None) -> pd.DataFrame:
    """Per state: potential sums over its districts (every district); adoption sums over its ranking units (each unit
    once); penetration is installed MW over the potential of the districts the tracker covers (the districts the
    installs belong to). Counts of districts and ranking units, the High-tier units and the state's top unit. With
    meta, also the state figures as published: the official annexure installs and the tracker's state total and the
    part of it in adoption units, unscaled."""
    official = (meta or {}).get("official", {}).get("states", {})
    tracker = (meta or {}).get("tracker", {}).get("states", {})
    rows = []
    for state, g in df.groupby("state", sort=True):
        L = g[g["listed"]]
        R = ranking_rows(g)
        shared = R["unit_shared"] if "unit_shared" in R.columns else pd.Series(False, index=R.index)
        pot_l = float(L["potential_mw"].sum())
        top = R.sort_values("priority_rank").head(1)
        # a state none of whose districts the tracker covers has no adoption numbers: missing, not zero
        total = (lambda c: float(R[c].sum())) if len(R) else (lambda c: float("nan"))
        rows.append({
            "state": state, "districts": int(len(g)), "districts_listed": int(len(L)),
            "districts_in_shared_units": int(L["unit_shared"].sum()) if "unit_shared" in L.columns else 0,
            "ranking_units": int(len(R)), "ranking_units_shared": int(shared.sum()),
            "candidates": int(g["candidates"].sum()), "all_footprints": int(g["all_footprints"].sum()),
            "potential_mw": float(g["potential_mw"].sum()), "potential_gwh": float(g["potential_gwh"].sum()),
            "potential_mw_listed": pot_l,
            "installed_mw": total("capacity_mw"), "installs": total("installs"),
            "applications": total("applications"), "pending": total("pending"),
            "penetration_pct": float(R["capacity_mw"].sum() / pot_l * 100) if pot_l > 0 else float("nan"),
            "high_tier": int((R["priority_tier"] == "High").sum()),
            "top_unit": str(top["rank_unit"].iloc[0]) if len(top) and "rank_unit" in top.columns
            else (str(top["district"].iloc[0]) if len(top) else None),
            "top_unit_districts": (list(top["unit_districts"].iloc[0]) if "unit_districts" in top.columns
                                   else [str(top["district"].iloc[0])]) if len(top) else [],
            "official_installs": official.get(state, {}).get("installs"),
            "tracker_state_installs": tracker.get(state, {}).get("installs"),
            "tracker_installs_in_units": tracker.get(state, {}).get("installs_in_units"),
        })
    return pd.DataFrame(rows).set_index("state")


def _summary(df: pd.DataFrame, fit: dict, scale: dict, median_density: float, p: Params, meta: dict,
             unplaced: list[str]) -> dict:
    L = df[df["listed"]]
    R = ranking_rows(df)                    # one row per ranking unit, in national rank order
    cand_u = R["unit_candidates"].astype(float)
    naive_top10 = set(R.loc[cand_u.nlargest(10).index, "rank_unit"])
    ours_top10 = set(R.nsmallest(10, "priority_rank")["rank_unit"])
    pot_l = float(L["potential_mw"].sum())
    st = state_totals(df, meta)
    return {
        "districts": int(len(df)),
        "districts_listed": int(len(L)),                          # the tracker covers them (own row or unit)
        "districts_in_shared_units": int(L["unit_shared"].sum()),
        "ranking_units": int(len(R)), "ranking_units_shared": int(R["unit_shared"].sum()),
        "states": int(df["state"].nunique()),
        # technical potential: every district
        "candidates": int(df["candidates"].sum()),
        "all_footprints": int(df["all_footprints"].sum()),
        "potential_mw": float(df["potential_mw"].sum()),
        "potential_gwh": float(df["potential_gwh"].sum()),
        # adoption: each ranking unit once
        "potential_mw_listed": pot_l,
        "installed_mw": float(R["capacity_mw"].sum()),
        "installs": float(R["installs"].sum()),
        "applications": float(R["applications"].sum()),
        "pending": float(R["pending"].sum()),
        "penetration_pct": float(R["capacity_mw"].sum() / pot_l * 100) if pot_l > 0 else float("nan"),
        "fit": fit,
        "spearman_buildings_vs_installs": float(cand_u.rank().corr(R["installs"].rank())),
        "top10_overlap_with_naive": len(naive_top10 & ours_top10),
        "spearman_score_vs_buildings": float(cand_u.rank().corr(R["priority_score"].rank())),
        "coverage_flagged": df.loc[df["coverage_flag"], "district"].tolist(),
        "coverage_median_footprints_per_km2": median_density,
        "not_listed": sorted(df.loc[~df["listed"], "district"]),
        "unplaced_units": list(unplaced),
        "tiers": {t: int((R["priority_tier"] == t).sum()) for t in TIERS},
        "scale": scale,
        "by_state": {s: {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in row.items()}
                     for s, row in st.to_dict(orient="index").items()},
        "adoption_basis": p.adoption_basis,
    }


# ---------------- Tracker vs official reconciliation (a check of the two adoption sources; not a model input) --------------
# ASSUMPTIONS (rules of thumb, not from a source):
RECONCILE_MIN_OFFICIAL = 10_000   # states with fewer official installs are not judged: their counts move by a few a day,
#                                   so daily rates and rate ratios are noise
RECONCILE_EARLY_DAYS = 28         # the tracker's rate over its first 28 days (whole weeks, about as long as the gap from
#                                   the official date to the tracker's first reading) is its rate nearest to that gap
RECONCILE_RATIO_BAND = (0.5, 2.0)  # a rate ratio outside this band is reported by reconciliation_outliers()
RECONCILE_COLUMNS = ["official_installs", "official_date", "tracker_first_date", "tracker_first_installs",
                     "tracker_early_date", "tracker_last_date", "tracker_days", "implied_rate_per_day",
                     "tracker_early_rate_per_day", "tracker_rate_per_day", "early_rate_ratio", "rate_ratio"]


def reconciliation(data: dict, early_days: int = RECONCILE_EARLY_DAYS) -> pd.DataFrame:
    """Per state: is the third-party tracker consistent with the official parliamentary figure? The official count (as on
    its date) must grow to the tracker's first reading; implied_rate_per_day is the daily rate that takes. It is compared
    with the tracker's own observed rates:
      early_rate_ratio = implied rate / the tracker's rate over its first `early_days` days (tracker_first_date to
                         tracker_early_date, the last reading in that window): the rate nearest in time to the gap, so a
                         value near 1 means the two sources agree;
      rate_ratio       = implied rate / the tracker's rate over its whole series (first to last reading): it also assumes
                         the rate stayed constant until the last reading, so it moves away from 1 when uptake speeds up or
                         slows down later, even when the sources agree (early_rate_ratio near 1).
    A ratio is NaN when the tracker's rate is not positive. States with fewer than two tracker days, or no official
    figure, are left out. reconciliation_outliers() lists the large states whose numbers fail a check."""
    official = data["meta"]["official"]["states"]
    rows = []
    for state, daily in data["daily"].groupby("state", sort=True):
        o = official.get(state)
        daily = daily.dropna(subset=["installs"]).sort_values("date")
        if o is None or o.get("installs") is None or len(daily) < 2:
            continue
        first, last = daily.iloc[0], daily.iloc[-1]
        early = daily[daily["date"] <= first["date"] + pd.Timedelta(days=early_days)].iloc[-1]
        days = max((last["date"] - first["date"]).days, 1)
        tracker_rate = (last["installs"] - first["installs"]) / days
        early_span = (early["date"] - first["date"]).days
        early_rate = (early["installs"] - first["installs"]) / early_span if early_span > 0 else float("nan")
        gap_days = (first["date"] - pd.Timestamp(o.get("as_on", data["meta"]["official"]["as_on"]))).days
        implied_rate = (first["installs"] - o["installs"]) / gap_days if gap_days > 0 else float("nan")
        rows.append({
            "state": state, "official_installs": o["installs"],
            "official_date": o.get("as_on", data["meta"]["official"]["as_on"]),
            "tracker_first_date": first["date"].date().isoformat(), "tracker_first_installs": int(first["installs"]),
            "tracker_early_date": early["date"].date().isoformat(),
            "tracker_last_date": last["date"].date().isoformat(), "tracker_days": int(len(daily)),
            "implied_rate_per_day": float(implied_rate), "tracker_early_rate_per_day": float(early_rate),
            "tracker_rate_per_day": float(tracker_rate),
            "early_rate_ratio": float(implied_rate / early_rate) if early_rate > 0 else float("nan"),
            "rate_ratio": float(implied_rate / tracker_rate) if tracker_rate > 0 else float("nan"),
        })
    return pd.DataFrame(rows).set_index("state") if rows else pd.DataFrame(columns=RECONCILE_COLUMNS)


def reconciliation_outliers(r: pd.DataFrame, min_official: int = RECONCILE_MIN_OFFICIAL,
                            band: tuple[float, float] = RECONCILE_RATIO_BAND) -> pd.DataFrame:
    """The states of reconciliation() with at least `min_official` official installs that fail a check, with the checks
    (`flags`, a list) and a plain-language `note`. Checks:
      first_below_official  the tracker's first reading is below the official count of an earlier date (cumulative
                            counts cannot fall: different definitions, or an error in one source)
      early_rate_ratio      outside `band` (or NaN): the two sources disagree near the official date
      rate_ratio            outside `band` (or NaN): with early_rate_ratio inside it, the uptake rate changed during the
                            tracker's series (a property of the data, not a disagreement of the sources)
    Smaller states are not judged (RECONCILE_MIN_OFFICIAL). An empty frame (same columns) when no state fails."""
    lo, hi = band
    rows = []
    for state, x in r[r["official_installs"] >= min_official].iterrows():
        flags, notes = [], []
        if x["tracker_first_installs"] < x["official_installs"]:
            flags.append("first_below_official")
            notes.append(f"the tracker's first reading ({x['tracker_first_installs']:,} on {x['tracker_first_date']}) is "
                         f"below the official count ({x['official_installs']:,} on {x['official_date']})")
        for col, what in (("early_rate_ratio", f"its first {RECONCILE_EARLY_DAYS} days to {x['tracker_early_date']}, "
                                               f"{x['tracker_early_rate_per_day']:,.1f}/day"),
                          ("rate_ratio", f"its whole series to {x['tracker_last_date']}, {x['tracker_rate_per_day']:,.1f}/day")):
            if not lo < x[col] < hi:   # NaN fails too
                flags.append(col)
                notes.append(f"the official count needs {x['implied_rate_per_day']:,.1f} installs/day from "
                             f"{x['official_date']} to reach the tracker's first reading on {x['tracker_first_date']}: "
                             f"{x[col]:.3f} times the tracker's own rate over {what}")
        if flags:
            if flags == ["rate_ratio"]:
                notes.append(f"near the official date the rates agree (early_rate_ratio {x['early_rate_ratio']:.3f}): "
                             "the uptake rate changed during the tracker's series")
            rows.append({"state": state, **x[["official_installs", "tracker_first_installs", "implied_rate_per_day",
                                               "tracker_early_rate_per_day", "tracker_rate_per_day", "early_rate_ratio",
                                               "rate_ratio"]].to_dict(), "flags": flags, "note": "; ".join(notes)})
    cols = ["official_installs", "tracker_first_installs", "implied_rate_per_day", "tracker_early_rate_per_day",
            "tracker_rate_per_day", "early_rate_ratio", "rate_ratio", "flags", "note"]
    return pd.DataFrame(rows).set_index("state") if rows else pd.DataFrame(columns=cols)


# ---------------- Rooftop site finder ----------------
# Lower edge of each grid area class written by the footprint pass (footprints under 20 m2 are not in the grid).
GRID_AREA_LOW = {"20-40": 20, "40-60": 40, "60-100": 60, "100-200": 100, ">=200": 200}
M_PER_DEG_LAT = 111_320.0
# The national grid (src/india_common.py; meta.json "rooftop_grid" repeats these): cell_id = iy * ID_STRIDE + ix,
# ix = floor((lon - lon0) / grid_deg), iy = floor((lat - lat0) / grid_deg). India lies within 68-98 E and 6-38 N.
ID_STRIDE = 10_000
INDIA_LAT, INDIA_LON = (6.0, 38.0), (68.0, 98.0)


def _grid_mask(grid: pd.DataFrame, p: Params) -> tuple[np.ndarray, np.ndarray]:
    """(kept, home) per grid row: the size and confidence rule of candidate_buildings(), and home-size (< home_max_m2)."""
    low = _lookup(grid["area_cls"], GRID_AREA_LOW)
    conf_low = _lookup(grid["conf_cls"], CONF_BIN_LOW)
    conf_ok = np.isnan(conf_low) | (conf_low >= p.min_confidence - 1e-9)
    return (low >= p.min_area_m2) & conf_ok, low < p.home_max_m2


def _grid_filter(grid: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Same size and confidence rule as candidate_buildings(), applied to the grid (kept rows, with a `home` column)."""
    keep, home = _grid_mask(grid, p)
    return grid[keep].assign(home=home[keep])


def _stride(gm: dict) -> int:
    return int(gm.get("id_stride", ID_STRIDE))


def cell_bounds(cell_id: pd.Series | np.ndarray, gm: dict) -> tuple[np.ndarray, np.ndarray]:
    """Lower-left (lon, lat) of grid cells. cell_id = iy * id_stride + ix (national grid, id_stride 10000)."""
    cid = np.asarray(cell_id, dtype=np.int64)
    s = _stride(gm)
    return gm["lon0"] + (cid % s) * gm["grid_deg"], gm["lat0"] + (cid // s) * gm["grid_deg"]


def cell_ids_of(lon, lat, gm: dict) -> np.ndarray:
    """Grid cell id of each point (the same rule as the footprint pass)."""
    ix = np.floor((np.asarray(lon, float) - gm["lon0"]) / gm["grid_deg"]).astype(np.int64)
    iy = np.floor((np.asarray(lat, float) - gm["lat0"]) / gm["grid_deg"]).astype(np.int64)
    return iy * _stride(gm) + ix


def rooftop_cells(data: dict, p: Params, district: str | None = None, cell_ids=None) -> pd.DataFrame:
    """Candidate roofs per grid cell (about 1 km), with home-size vs larger split, potential kWp, generation and
    the number of solar features mapped in OpenStreetMap in the cell. cell_ids (optional) limits it to those cells.
    A cell cut by a district boundary has one row per district."""
    gm = data["meta"]["rooftop_grid"]
    g = data["grid"] if district is None else data["grid"][data["grid"]["district"] == district]
    if cell_ids is not None:
        g = g[g["cell_id"].isin(np.asarray(list(cell_ids), dtype="int64"))]
    # Sums per (cell, district) with numpy on one integer key: the national grid has tens of millions of rows, and a
    # pandas filter + two-key groupby would copy it several times.
    keep, home = _grid_mask(g, p)
    if isinstance(g["district"].dtype, pd.CategoricalDtype):
        codes, names = g["district"].cat.codes.to_numpy()[keep], np.asarray(g["district"].cat.categories, dtype=object)
    else:
        codes, names = pd.factorize(g["district"].to_numpy()[keep], sort=True)
        names = np.asarray(names, dtype=object)
    nd = max(len(names), 1)
    key = g["cell_id"].to_numpy(dtype=np.int64)[keep] * nd + codes
    uk, inv = np.unique(key, return_inverse=True)
    del key
    cnt = g["count"].to_numpy()[keep]
    cand = np.bincount(inv, weights=cnt, minlength=len(uk))
    area = np.bincount(inv, weights=g["area_m2"].to_numpy(dtype=float)[keep], minlength=len(uk))
    homes = np.bincount(inv, weights=np.where(home[keep], cnt, 0), minlength=len(uk))
    del inv, cnt, codes
    dcode = uk % nd
    cid = uk // nd
    # OSM solar features per (cell, district): a cell cut by a district boundary has one row per district
    osm = data["osm_solar"]
    pos = {n: i for i, n in enumerate(names)}
    ocode = np.array([pos.get(d, -1) for d in osm["district"].astype(str)], dtype=np.int64)
    okey = cell_ids_of(osm["lon"], osm["lat"], gm)[ocode >= 0] * nd + ocode[ocode >= 0]
    osm_n = np.zeros(len(uk), dtype=np.int64)
    if len(uk) and len(okey):
        j = np.searchsorted(uk, okey)
        hit = (j < len(uk)) & (uk[np.minimum(j, len(uk) - 1)] == okey)
        np.add.at(osm_n, j[hit], 1)
    ghi_of = data["solar"].set_index("district")["ghi_kwh_m2_day"]
    ghi = np.array([ghi_of.get(n, np.nan) for n in names], dtype=float)[dcode] if len(uk) else np.zeros(0)
    kwp = area * p.usable_fraction / p.m2_per_kwp
    order = np.argsort(-kwp, kind="stable")          # largest potential first
    lon0, lat0 = cell_bounds(cid, gm)
    lat = lat0 + gm["grid_deg"] / 2
    cell_km2 = (gm["grid_deg"] * M_PER_DEG_LAT / 1000) ** 2 * np.cos(np.radians(lat))
    cand_i, home_i = cand.astype(np.int64), homes.astype(np.int64)
    out = pd.DataFrame({
        "cell_id": cid[order], "district": pd.array(names[dcode[order]] if len(uk) else [], dtype=str),
        "candidates": cand_i[order], "roof_area_m2": area[order], "home_roofs": home_i[order],
        "larger_roofs": (cand_i - home_i)[order], "lon": (lon0 + gm["grid_deg"] / 2)[order], "lat": lat[order],
        "cell_km2": cell_km2[order], "roofs_per_km2": (cand / cell_km2)[order], "potential_kwp": kwp[order],
        "potential_mwh": (kwp * ghi * 365 * p.performance_ratio / 1000)[order], "osm_solar_mapped": osm_n[order],
    })
    return out


def known_solar(roofs: pd.DataFrame, osm: pd.DataFrame, buffer_m: float, max_pairs: int = 2_000_000) -> np.ndarray:
    """True where an OSM solar feature lies inside a roof's bounding box grown by buffer_m metres.
    False does NOT mean the roof has no panels: OSM maps only a tiny share of installations.
    Exact box test; for speed only the OSM points whose longitude falls in a roof's grown box are tested (binary search
    on the sorted longitudes), in batches of at most max_pairs roof-point pairs."""
    n = len(roofs)
    if n == 0 or osm.empty:
        return np.zeros(n, bool)
    dlat = buffer_m / M_PER_DEG_LAT
    dlon = buffer_m / (M_PER_DEG_LAT * np.cos(np.radians(roofs["lat"].to_numpy(float))))
    x0, x1 = roofs["xmin"].to_numpy(float) - dlon, roofs["xmax"].to_numpy(float) + dlon
    y0, y1 = roofs["ymin"].to_numpy(float) - dlat, roofs["ymax"].to_numpy(float) + dlat
    ox, oy = osm["lon"].to_numpy(float), osm["lat"].to_numpy(float)
    order = np.argsort(ox, kind="stable")
    ox, oy = ox[order], oy[order]
    lo, hi = np.searchsorted(ox, x0, side="left"), np.searchsorted(ox, x1, side="right")
    cnt = np.maximum(hi - lo, 0)
    out = np.zeros(n, bool)
    start = 0
    csum = np.cumsum(cnt)
    while start < n:
        base = csum[start - 1] if start else 0
        stop = max(int(np.searchsorted(csum, base + max_pairs, side="right")), start + 1)
        stop = min(stop, n)
        c = cnt[start:stop]
        if c.sum():
            ridx = np.repeat(np.arange(start, stop), c)
            off = np.arange(int(c.sum())) - np.repeat(np.cumsum(c) - c, c)
            j = lo[ridx] + off
            hit = (ox[j] >= x0[ridx]) & (ox[j] <= x1[ridx]) & (oy[j] >= y0[ridx]) & (oy[j] <= y1[ridx])
            out[ridx[hit]] = True
        start = stop
    return out


def roof_shape(b: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Length and width (m) of each outline, read as a rectangle, from its bounding box and its area.

    The footprint polygons are not in app/data, only the box and the area. A rectangle L x W turned by angle t has a box
    of a = L cos t + W sin t by b = L sin t + W cos t, and L W = A. With k = sin t cos t (0 to 0.5):
        4 A k^2 - (a^2 + b^2) k + (a b - A) = 0   and   L^2 + W^2 = a^2 + b^2 - 4 A k.
    The smaller root is the true k (the other is >= 0.5). Exact for rectangles; for L-shaped or ragged outlines it is
    only a rough reading, which is one reason the shed rule is a rule of thumb.
    """
    a = (b["xmax"] - b["xmin"]).to_numpy(float) * M_PER_DEG_LAT * np.cos(np.radians(b["lat"].to_numpy(float)))
    h = (b["ymax"] - b["ymin"]).to_numpy(float) * M_PER_DEG_LAT
    area = b["area_in_meters"].to_numpy(float)
    s2 = a ** 2 + h ** 2
    disc = np.clip(s2 ** 2 - 16 * area * (a * h - area), 0, None)
    k = np.clip((s2 - np.sqrt(disc)) / (8 * area), 0, 0.5)
    u = np.maximum(s2 - 4 * area * k, 2 * area)          # L^2 + W^2 is at least 2 L W
    length = np.sqrt((u + np.sqrt(np.clip(u ** 2 - 4 * area ** 2, 0, None))) / 2)
    return length, area / length


def long_shed(length_m, width_m, p: Params) -> np.ndarray:
    """True where an outline has the long, narrow shape of a polytunnel greenhouse or a poultry shed (Params rule)."""
    length_m, width_m = np.asarray(length_m, float), np.asarray(width_m, float)
    if p.shed_min_length_ratio <= 0:
        return np.zeros(len(length_m), bool)
    return (width_m <= p.shed_max_width_m + 1e-9) & (length_m >= p.shed_min_length_ratio * width_m - 1e-9)


# ---- large roofs hidden by hand: a person looked at the roof on imagery and found it is not a usable roof ----
ROOF_EXCLUSIONS_FILE = "roof_exclusions.csv"
ROOF_EXCL_COLUMNS = ["district", "lat", "lon", "area_in_meters", "reason", "checker", "imagery", "imagery_date", "notes"]
ROOF_EXCL_REASONS = ("greenhouse", "farm_shed", "not_a_building")


def roof_key(district, lat, lon, area) -> pd.Series:
    """Identity of a listed roof (big_roofs.csv has no id): district | lat, lon to 6 decimals | area to 0.1 m2.
    The district key is unique in India, so the key is national."""
    keys = [f"{d}|{la:.6f}|{lo:.6f}|{a:.1f}" for d, la, lo, a in
            zip(np.asarray(district, str), np.asarray(lat, float), np.asarray(lon, float), np.asarray(area, float))]
    return pd.Series(keys, dtype=object)


def read_roof_exclusions(path: Path) -> pd.DataFrame:
    """The hand-made list of hidden large roofs, checked. A missing file means nothing is hidden."""
    if not Path(path).exists():
        return pd.DataFrame(columns=ROOF_EXCL_COLUMNS + ["key"])
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if list(df.columns) != ROOF_EXCL_COLUMNS:
        raise ValueError(f"{path}: columns must be exactly {ROOF_EXCL_COLUMNS}, found {list(df.columns)}")
    for c in ["lat", "lon", "area_in_meters"]:
        num = pd.to_numeric(df[c], errors="coerce")
        if num.isna().any():
            raise ValueError(f"{path}: {c} is not a number in rows {list(df.index[num.isna()] + 2)}")
        df[c] = num
    bad = ~df["lat"].between(*INDIA_LAT) | ~df["lon"].between(*INDIA_LON) | (df["area_in_meters"] <= 0)
    if bad.any():
        raise ValueError(f"{path}: rows {list(df.index[bad] + 2)} are outside India's grid (lat {INDIA_LAT}, "
                         f"lon {INDIA_LON}) or have no area")
    bad = ~df["reason"].isin(ROOF_EXCL_REASONS)
    if bad.any():
        raise ValueError(f"{path}: reason must be one of {ROOF_EXCL_REASONS} (rows {list(df.index[bad] + 2)})")
    for c in ["district", "checker", "imagery", "imagery_date"]:
        empty = df[c].str.strip() == ""
        if empty.any():
            raise ValueError(f"{path}: {c} is empty in rows {list(df.index[empty] + 2)} (who checked it, on what imagery)")
    df["key"] = roof_key(df["district"], df["lat"], df["lon"], df["area_in_meters"]).to_numpy()
    if df["key"].duplicated().any():
        raise ValueError(f"{path}: the same roof is listed twice: {df.loc[df['key'].duplicated(), 'key'].tolist()}")
    return df


def _big_roofs_base(data: dict, p: Params, district: str | None) -> pd.DataFrame:
    """The kept list after the size and confidence filters, with each outline's shape and the two removal flags."""
    b = data["big_roofs"] if district is None else data["big_roofs"][data["big_roofs"]["district"] == district]
    conf_ok = b["confidence"].isna() | (b["confidence"] >= p.min_confidence - 1e-9)
    b = b[conf_ok & (b["area_in_meters"] >= p.big_roof_min_m2)].copy()
    length, width = roof_shape(b)
    b["length_m"], b["width_m"] = length.round(1), width.round(1)
    b["long_shed"] = long_shed(length, width, p)
    hidden = set(data.get("roof_exclusions", pd.DataFrame(columns=["key"]))["key"])
    b["hidden_by_hand"] = roof_key(b["district"], b["lat"], b["lon"], b["area_in_meters"]).isin(hidden).to_numpy()
    return b


def big_roof_removals(data: dict, p: Params, district: str | None = None) -> dict:
    """How many outlines of the kept list the shed rule and the hand-hidden list take out (current settings)."""
    b = _big_roofs_base(data, p, district)
    return {"before": int(len(b)), "long_shed": int(b["long_shed"].sum()),
            "hidden_by_hand": int((b["hidden_by_hand"] & ~b["long_shed"]).sum())}


def big_roofs(data: dict, p: Params, district: str | None = None, hand_hidden: bool = True) -> pd.DataFrame:
    """The largest roofs per district (the pipeline keeps the top N >= 500 m2; big_roofs.csv carries district and state),
    filtered by the sidebar rules (size, confidence, the greenhouse / farm-shed shape rule) and, unless hand_hidden=False,
    without the roofs a person hid on imagery (app/data/roof_exclusions.csv). Adds estimated system size, generation and
    an OSM 'known solar' flag."""
    b = _big_roofs_base(data, p, district)
    b = b[~b["long_shed"] & ~(b["hidden_by_hand"] & hand_hidden)].drop(columns=["long_shed", "hidden_by_hand"])
    b["system_kwp"] = b["area_in_meters"] * p.usable_fraction / p.m2_per_kwp
    ghi = data["solar"].set_index("district")["ghi_kwh_m2_day"]
    b["generation_mwh"] = b["system_kwp"] * b["district"].map(ghi).astype(float) * 365 * p.performance_ratio / 1000
    b["known_solar_osm"] = known_solar(b, data["osm_solar"], p.osm_match_m)
    # largest first; equal areas (the source rounds to 0.1 m2) in a fixed order: south to north, then west to east
    b = b.sort_values(["area_in_meters", "lat", "lon"], ascending=[False, True, True], kind="stable")
    b["rank_in_district"] = b.groupby("district").cumcount() + 1
    return b.reset_index(drop=True)


def cells_geojson(cells: pd.DataFrame, gm: dict) -> dict:
    """Square polygons for grid cells (feature id = cell_id) for a choropleth map."""
    x0, y0 = cell_bounds(cells["cell_id"], gm)
    d = gm["grid_deg"]
    feats = [{"type": "Feature", "id": int(c),
              "geometry": {"type": "Polygon", "coordinates": [[[round(x, 4), round(y, 4)], [round(x + d, 4), round(y, 4)],
                                                                [round(x + d, 4), round(y + d, 4)], [round(x, 4), round(y + d, 4)],
                                                                [round(x, 4), round(y, 4)]]]}}
             for c, x, y in zip(cells["cell_id"], x0, y0)]
    return {"type": "FeatureCollection", "features": feats}
