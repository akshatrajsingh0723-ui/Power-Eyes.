"""The district model (app/model.py) on app/data as built: a pilot of a few states or all of India.

Nothing here hard-codes a district, a state or a total: the checks are the model's rules (joins, totals, the national
fit and ranks over ranking units, ranks within states, adoption units ranked as one, unlisted districts, the official
per-state scaling, grid = bins). Set INDIA_SOLAR_APP_DATA to run them on another folder with the same files.
"""
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402
import model  # noqa: E402


@pytest.fixture(scope="module")
def data():
    return model.load_data()


@pytest.fixture(scope="module")
def base(data):
    return model.compute(data, model.Params())


def _listed(df):
    """Districts with tracker numbers: listed on their own, or in an adoption unit."""
    return df[df["listed"]]


def _units(df):
    """One row per ranking unit (each unit's adoption numbers once)."""
    return model.ranking_rows(df)


def _alone(df):
    """Districts the tracker lists on their own (each its own ranking unit)."""
    return df[df["listed"] & (df["rank_unit"] == df["district"])]


def _placed_units(data):
    """adoption_units.csv rows that hold districts of the data (the others, if any, hold no OSM district)."""
    u = data["units"]
    return u[u["districts"].map(lambda s: len(model.unit_members(s)) > 0)]


def _unlist(data, districts):
    """A copy of the data in which the tracker does not list these districts (their adoption numbers removed)."""
    a = data["adoption"].copy()
    m = a["district"].isin(districts)
    a.loc[m, model.ADOPTION_COLS] = np.nan
    a["listed"] = model._as_bool(a["listed"]) & ~m
    return {**data, "adoption": a}


def _same(a, b) -> bool:
    """Equal value lists, NaN / NA equal to each other (exact, no tolerance)."""
    norm = lambda s: [None if (not isinstance(v, list) and pd.isna(v)) else v for v in s]  # noqa: E731
    return norm(list(a)) == norm(list(b))


def _only_states(data, states):
    """The data restricted to whole states (as a pilot build would be)."""
    areas = data["areas"][data["areas"]["state"].isin(states)]
    keep = set(areas["district"])
    by = lambda df: df[df["district"].isin(keep)]  # noqa: E731
    return {**data, "areas": areas, "bins": by(data["bins"]), "adoption": by(data["adoption"]), "solar": by(data["solar"]),
            "units": data["units"][data["units"]["state"].isin(states)]}


def _two_alone(df):
    """Two districts of one state that the tracker lists on their own, or skip."""
    A = _alone(df)
    n = A["state"].value_counts()
    if not (n >= 2).any():
        pytest.skip("no state with two districts listed on their own")
    state = n[n >= 2].index[0]
    return state, sorted(A.loc[A["state"] == state, "district"].head(2))


def _merge_into_unit(data, districts, name):
    """A copy of the data in which the tracker reports these listed districts (one state) together, as one adoption unit
    whose totals are the sums of their rows (avg_system_kw = capacity / installs, as src/clean_adoption.py sums rows).
    The numbers are the districts' own tracker numbers, only grouped: used to check the unit rules."""
    a = data["adoption"].copy()
    m = a["district"].isin(districts)
    rows = a[m]
    tot = {c: float(rows[c].sum()) for c in ["installs", "applications", "capacity_mw", "subsidy_cr", "added_7d"]}
    tot["avg_system_kw"] = round(tot["capacity_mw"] * 1000 / tot["installs"], 2) if tot["installs"] else np.nan
    a.loc[m, model.ADOPTION_COLS] = np.nan
    a["listed"] = model._as_bool(a["listed"]) & ~m
    a["unit"] = (a["unit"] if "unit" in a.columns else pd.Series(np.nan, index=a.index)).astype(object)
    a.loc[m, "unit"] = name
    unit = {"unit": name, "state": rows["state"].iloc[0], "kind": "parent_of", "tracker_names": "; ".join(sorted(districts)),
            "districts": "; ".join(sorted(districts)), **tot, "as_on": rows["as_on"].iloc[0] if "as_on" in rows else ""}
    return {**data, "adoption": a, "units": pd.concat([data["units"], pd.DataFrame([unit])], ignore_index=True)}


# ---------------------------------------------------------------- joins and totals
def test_every_district_joins_once(data, base):
    df, s = base
    areas = data["areas"]
    assert len(df) == len(areas) == s["districts"] and df["district"].is_unique
    assert set(df["district"]) == set(areas["district"])
    assert {f["properties"]["district"] for f in data["geojson"]["features"]} == set(areas["district"])
    assert df[["candidates", "all_footprints", "potential_mw", "ghi_kwh_m2_day", "area_km2", "state"]].notna().all().all()
    assert set(df["state"]) <= set(ic.STATE_NAME.values())
    assert (df["state"] == df["district"].map(areas.set_index("district")["state"])).all()
    # the district key is the one of src/india_common.py (name, or "Name (State)" when two states share the name)
    if "name" in areas.columns:
        assert list(areas["district"]) == ic.unique_district_keys(areas["name"], areas["state"])


def test_totals_match_sources(data, base):
    df, s = base
    a = data["adoption"]
    la = a[model._as_bool(a["listed"])]
    pu = _placed_units(data)
    # each ranking unit's tracker numbers once: the listed districts' own rows plus the adoption units' totals
    assert s["installs"] == la["installs"].sum() + pu["installs"].sum()
    assert s["applications"] == la["applications"].sum() + pu["applications"].sum()
    assert s["installed_mw"] == pytest.approx(la["capacity_mw"].sum() + pu["capacity_mw"].sum())
    assert s["all_footprints"] == data["bins"]["count"].sum()
    assert s["candidates"] == df["candidates"].sum() and s["potential_mw"] == pytest.approx(df["potential_mw"].sum())
    by = s["by_state"]
    assert set(by) == set(df["state"])
    assert sum(v["districts"] for v in by.values()) == len(df)
    assert sum(v["installs"] or 0 for v in by.values()) == pytest.approx(s["installs"])
    assert sum(v["ranking_units"] for v in by.values()) == s["ranking_units"]
    # a state none of whose districts the tracker covers has no adoption totals (missing, never zero)
    for v in by.values():
        if not v["districts_listed"]:
            assert v["installs"] is None and v["installed_mw"] is None and v["penetration_pct"] is None
            assert v["ranking_units"] == 0 and v["top_unit"] is None
    assert sum(v["potential_mw"] for v in by.values()) == pytest.approx(s["potential_mw"])


def test_no_tracker_installs_lost_in_the_district_mapping(data, base):
    """Per state, the tracker installs of the ranking units (listed districts + adoption units holding districts) equal
    what the adoption step recorded for them, and listed districts + adoption units make the tracker's state total
    (meta.json): no tracker row dropped or counted twice when tracker names were matched to OSM districts."""
    tr = data["meta"]["tracker"]["states"]
    _, s = base
    u = data["units"]
    checked = 0
    for state, v in s["by_state"].items():
        t = tr.get(state, {})
        if t.get("installs_listed_districts") is None:
            continue
        su = u[u["state"] == state]
        placed = su["districts"].map(lambda x: len(model.unit_members(x)) > 0).astype(bool)
        assert (v["installs"] or 0) == t["installs_listed_districts"] + su.loc[placed, "installs"].sum(), state
        assert su["installs"].sum() == (t.get("installs_in_units") or 0), state
        assert t["installs_listed_districts"] + (t.get("installs_in_units") or 0) == t["installs"], state
        checked += 1
    assert checked, "meta.json has no per-state split of the tracker installs to compare"


def test_all_footprints_equal_the_cell_table(data):
    """rooftop_cell_all.parquet (every footprint per cell) and building_bins.csv come from the same pass and the same
    point-in-district rule: per district they must count the same footprints."""
    path = model.DATA / "rooftop_cell_all.parquet"
    if not path.exists():
        pytest.skip("rooftop_cell_all.parquet not built")
    cells = pd.read_parquet(path, columns=["district", "all_footprints"])
    a = cells.groupby("district", observed=True)["all_footprints"].sum()
    b = data["bins"].groupby("district")["count"].sum()
    a.index = a.index.astype(str)
    assert set(a.index) == set(b.index)
    assert (a.loc[b.index] == b).all()


def test_official_basis_scales_each_state_to_its_official_total(data, base):
    """Each state's ranking units (listed districts and adoption units) are scaled by official / tracker state total:
    they then hold their share of the official figure (all of it unless an adoption unit of the state holds no OSM
    district). Every district of a unit carries the unit's scaled numbers."""
    df0, _ = base
    df, s = model.compute(data, model.Params(adoption_basis="official"))
    official, tracker = data["meta"]["official"]["states"], data["meta"]["tracker"]["states"]
    u0, u1 = _units(df0).set_index("rank_unit"), _units(df).set_index("rank_unit")
    assert set(u0.index) == set(u1.index)
    units = data["units"]
    unplaced = units.loc[~units["districts"].map(lambda x: len(model.unit_members(x)) > 0).astype(bool), "state"]
    for state, g in u1.groupby("state"):
        tracker_units = u0.loc[u0["state"] == state, "installs"].sum()
        assert s["scale"][state] == pytest.approx(official[state]["installs"] / tracker[state]["installs"])
        assert g["installs"].sum() == pytest.approx(official[state]["installs"] * tracker_units / tracker[state]["installs"]), state
        if state not in set(unplaced):
            assert g["installs"].sum() == pytest.approx(official[state]["installs"]), state
    m, m0 = _listed(df).set_index("district"), df0.set_index("district")
    assert np.allclose(m["installs"], m0.loc[m.index, "installs"] * m["state"].map(s["scale"]))
    # within a state the unit shares do not change; average system size is not scaled
    b = u1.loc[u0.index]
    share = lambda x: x["installs"] / x.groupby("state")["installs"].transform("sum")  # noqa: E731
    assert np.allclose(share(u0).fillna(0), share(b).fillna(0))
    assert np.allclose(u0["avg_system_kw"].fillna(-1), b["avg_system_kw"].fillna(-1))
    assert s["installs"] == pytest.approx(sum(official[st]["installs"] * u0.loc[u0["state"] == st, "installs"].sum()
                                              / tracker[st]["installs"] for st in u1["state"].unique()))


def test_potential_monotonic_in_assumptions(data, base):
    _, s0 = base
    _, more_usable = model.compute(data, replace(model.Params(), usable_fraction=0.5))
    _, stricter = model.compute(data, replace(model.Params(), min_area_m2=100))
    _, denser = model.compute(data, replace(model.Params(), m2_per_kwp=8.0))
    assert more_usable["potential_mw"] > s0["potential_mw"]
    assert stricter["potential_mw"] < s0["potential_mw"]
    assert denser["potential_mw"] > s0["potential_mw"]


def test_filters(data):
    loose = model.candidate_buildings(data["bins"], model.Params(min_area_m2=0, min_confidence=0.65))
    assert loose["candidates"].sum() == loose["all_footprints"].sum()
    strict = model.candidate_buildings(data["bins"], model.Params(min_area_m2=100, min_confidence=0.9))
    assert (strict["candidates"] <= strict["all_footprints"]).all()


def test_unknown_bin_labels_are_refused(data):
    bad = data["bins"].copy()
    bad.loc[bad.index[0], "area_bin"] = "15-25"
    with pytest.raises(ValueError):
        model.candidate_buildings(bad, model.Params())


# ---------------------------------------------------------------- ranking units
def test_ranking_units_follow_the_adoption_files(data, base):
    """A district listed on its own is its own ranking unit; the districts of an adoption unit share the unit's name;
    a district the tracker does not list at all has none. meta.json (src/build_app_data.py) counts the same units."""
    df, s = base
    a = data["adoption"].set_index("district")
    alone = model._as_bool(a["listed"])
    unit = (a["unit"] if "unit" in a.columns else pd.Series("", index=a.index)).fillna("").astype(str).str.strip()
    m = df.set_index("district")
    for d, r in m.iterrows():
        if alone[d]:
            assert r["rank_unit"] == d and r["unit_districts"] == [d] and not r["unit_shared"] and r["listed"], d
        elif unit[d]:
            assert r["rank_unit"] == unit[d] and r["listed"], d
            assert r["unit_districts"] == sorted(unit.index[unit == unit[d]]), d
        else:
            assert r["rank_unit"] == "" and r["unit_districts"] == [] and not r["listed"] and not r["unit_shared"], d
            assert pd.isna(r["unit_candidates"]) and np.isnan(r["unit_potential_mw"]), d
    pu = _placed_units(data)
    for row in pu.itertuples():
        assert sorted(model.unit_members(row.districts)) == sorted(m.index[m["rank_unit"] == row.unit]), row.unit
    assert (m["unit_shared"] == (m["unit_districts"].map(len) > 1)).all()
    assert s["ranking_units"] == int(alone.sum()) + len(pu)
    assert s["ranking_units_shared"] == int((pu["districts"].map(lambda x: len(model.unit_members(x))) > 1).sum())
    assert s["districts_in_shared_units"] == int(m["unit_shared"].sum())
    assert s["districts_listed"] == int(m["listed"].sum()) == len(m) - len(s["not_listed"])
    ru = data["meta"].get("ranking_units")
    if ru and set(ru["states"]) == set(df["state"]):
        assert ru["total"]["ranking_units"] == s["ranking_units"] and ru["total"]["not_listed"] == len(s["not_listed"])
        for st, v in ru["states"].items():
            assert v["ranking_units"] == s["by_state"][st]["ranking_units"], st


def test_members_of_a_shared_unit_carry_the_units_values(data, base):
    """Every adoption-derived column of a shared unit's districts holds the unit's value (identical across them): the
    tracker's totals for the unit, its score, ranks, tier and advice. Each district keeps its own potential."""
    df, _ = base
    S = df[df["unit_shared"]]
    if S.empty:
        pytest.skip("no adoption unit with several districts in these data")
    u = data["units"].set_index("unit")
    for name, g in S.groupby("rank_unit"):
        for c in model.UNIT_VALUE_COLS + ["unit_candidates", "unit_potential_mw", "unit_potential_gwh", "unit_districts",
                                          "as_on", "tracker_names"]:
            assert _same(g[c], [g[c].iloc[0]] * len(g)), (name, c)
        r = g.iloc[0]
        for c in ["installs", "applications", "capacity_mw", "subsidy_cr", "added_7d", "avg_system_kw"]:
            assert _same([r[c]], [float(u.at[name, c])]), (name, c)
        if r["installs"] > 0:
            assert r["avg_system_kw"] == pytest.approx(round(r["capacity_mw"] * 1000 / r["installs"], 2), abs=1e-9)
        assert r["tracker_names"] == u.at[name, "tracker_names"]
        assert r["recommendations"][0].startswith("Counted together") and f"{len(g)} districts" in r["recommendations"][0]
        assert g["potential_mw"].sum() == pytest.approx(r["unit_potential_mw"], rel=1e-12)


def test_unit_size_is_the_sum_of_its_districts(base):
    """Candidates, potential MW and GWh (each district with its own GHI) of a ranking unit are sums over its districts,
    and the unit's penetration, untapped MW and installs per 1,000 candidates are computed on those sums."""
    df, _ = base
    p = model.Params()
    for name, g in _listed(df).groupby("rank_unit"):
        r = g.iloc[0]
        assert r["unit_candidates"] == g["candidates"].sum(), name
        assert r["unit_potential_mw"] == pytest.approx(g["potential_mw"].sum(), rel=1e-12), name
        gwh = (g["potential_mw"] * g["ghi_kwh_m2_day"] * 365 * p.performance_ratio / 1000).sum()
        assert r["unit_potential_gwh"] == pytest.approx(gwh, rel=1e-12), name
        assert r["penetration_pct"] == pytest.approx(r["capacity_mw"] / r["unit_potential_mw"] * 100, rel=1e-12), name
        assert r["untapped_mw"] == pytest.approx(max(r["unit_potential_mw"] - r["capacity_mw"], 0), rel=1e-12, abs=1e-12)
        assert r["installs_per_1k_candidates"] == pytest.approx(r["installs"] / max(r["unit_candidates"], 1) * 1000, rel=1e-12)
        assert r["pending"] == max(r["applications"] - r["installs"], 0), name


def test_summary_counts_each_unit_once(base):
    df, s = base
    R = _units(df)
    assert s["installs"] == R["installs"].sum() and s["applications"] == R["applications"].sum()
    assert s["installed_mw"] == pytest.approx(R["capacity_mw"].sum()) and s["pending"] == pytest.approx(R["pending"].sum())
    assert s["potential_mw_listed"] == pytest.approx(_listed(df)["potential_mw"].sum())
    assert s["potential_mw_listed"] == pytest.approx(R["unit_potential_mw"].sum())
    assert s["tiers"] == {t: int((R["priority_tier"] == t).sum()) for t in model.TIERS}
    assert sum(s["tiers"].values()) == s["ranking_units"] == len(R)
    for state, v in s["by_state"].items():
        g, d = R[R["state"] == state], df[df["state"] == state]
        assert v["ranking_units"] == len(g) and v["ranking_units_shared"] == int(g["unit_shared"].sum()), state
        assert (v["installs"] or 0) == g["installs"].sum(), state
        assert v["high_tier"] == int((g["priority_tier"] == "High").sum()), state
        assert v["districts"] == len(d) and v["districts_listed"] == int(d["listed"].sum()), state
        assert v["districts_in_shared_units"] == int(d["unit_shared"].sum()), state
    shared = df[df["unit_shared"]]
    if len(shared) and shared["installs"].max() > 0:
        # summing district rows would count a shared unit's numbers once per district
        assert _listed(df)["installs"].sum() > s["installs"]


def _per_district_reference(data, p):
    """The per-district model (every listed district ranked alone), as app/model.py computed it before ranking units.
    The regression reference for data with no shared adoption unit."""
    df = (model.candidate_buildings(data["bins"], p).merge(model._join(data), on="district")
          .sort_values("district").reset_index(drop=True))
    listed = model._as_bool(df["listed"])
    scale = (model.official_scale(data) if p.adoption_basis == "official"
             else {s: 1.0 for s in df.loc[listed, "state"].unique()})
    f = df["state"].map(scale).astype(float)
    for c in model.ADOPTION_COLS:
        df[c] = df[c].astype(float)
    for c in model.SCALED_COLS:
        df[c] = df[c] * f
    df["potential_mw"] = df["roof_area_m2"] * p.usable_fraction / p.m2_per_kwp / 1000
    df["pending"] = (df["applications"] - df["installs"]).clip(lower=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        df["conversion_pct"] = (df["installs"] / df["applications"] * 100).replace([np.inf, -np.inf], np.nan)
        df["untapped_mw"] = (df["potential_mw"] - df["capacity_mw"]).clip(lower=0)
        df["penetration_pct"] = (df["capacity_mw"] / df["potential_mw"] * 100).replace([np.inf, -np.inf], np.nan)
    dens = df["all_footprints"] / df["area_km2"]
    df["coverage_flag"] = dens < p.coverage_low_share * dens.median()
    ok = listed & ~df["coverage_flag"]
    exp, fit = model.fit_expected_installs(df[ok])
    df["expected_installs"] = np.nan
    df.loc[ok, "expected_installs"] = exp
    fl = listed & df["coverage_flag"]
    df.loc[fl, "expected_installs"] = np.exp(fit["intercept"] + fit["slope"] * np.log(df.loc[fl, "candidates"].clip(lower=1)))
    df["adoption_gap_pct"] = (df["installs"] / df["expected_installs"] - 1) * 100
    w = np.array([p.w_gap, p.w_low_penetration, p.w_low_conversion, p.w_untapped], dtype=float)
    w = w / w.sum()
    L = df[listed]
    df["priority_score"] = np.nan
    df.loc[listed, "priority_score"] = 100 * (
        w[0] * model._pct_rank(L["adoption_gap_pct"], ascending=False)
        + w[1] * model._pct_rank(L["penetration_pct"], ascending=False)
        + w[2] * model._pct_rank(L["conversion_pct"], ascending=False)
        + w[3] * model._pct_rank(L["untapped_mw"]))
    df["priority_rank"] = np.nan
    df.loc[listed, "priority_rank"] = df.loc[listed, "priority_score"].rank(ascending=False, method="first")
    df["state_rank"] = np.nan
    df.loc[listed, "state_rank"] = df[listed].groupby("state")["priority_rank"].rank(method="first")
    n = int(listed.sum())
    high = int(np.floor(n * p.tier_high_pct / 100 + 0.5))
    mid = int(np.floor(n * (p.tier_high_pct + p.tier_medium_pct) / 100 + 0.5))
    r = df["priority_rank"]
    df["priority_tier"] = np.where(r <= high, "High", np.where(r <= mid, "Medium", np.where(r > mid, "Low", None)))
    med = {"penetration_pct": L["penetration_pct"].median(), "untapped_mw": df.loc[listed, "untapped_mw"].median()}
    df["listed"] = listed
    df["recommendations"] = [model.recommend(row, med) for _, row in df.iterrows()]
    return df.set_index("district"), fit


@pytest.mark.parametrize("basis", ["tracker", "official"])
def test_single_district_units_give_the_per_district_model(data, basis):
    """With no adoption unit (the states whose districts the tracker lists one by one, e.g. a single-state build), the
    ranking-unit model is exactly the per-district model: same numbers, scores, ranks, tiers, fit and advice (no
    tolerance), and every unit is its own district."""
    a = data["adoption"]
    unit = (a["unit"] if "unit" in a.columns else pd.Series("", index=a.index)).fillna("").astype(str).str.strip()
    states = sorted(set(a["state"]) - set(a.loc[unit.ne(""), "state"]))
    sub = _only_states(data, states)
    if model._as_bool(sub["adoption"]["listed"]).sum() < 3:
        pytest.skip("fewer than 3 listed districts outside adoption units")
    p = model.Params(adoption_basis=basis)
    df, s = model.compute(sub, p)
    ref, fit = _per_district_reference(sub, p)
    m = df.set_index("district").loc[ref.index]
    for c in ["installs", "applications", "capacity_mw", "avg_system_kw", "pending", "potential_mw", "penetration_pct",
              "untapped_mw", "conversion_pct", "coverage_flag", "expected_installs", "adoption_gap_pct", "priority_score",
              "priority_rank", "state_rank", "priority_tier", "recommendations"]:
        assert _same(m[c], ref[c]), c
    assert s["fit"] == fit
    L = m[m["listed"]]
    assert (L["rank_unit"] == L.index).all() and not m["unit_shared"].any()
    assert (L["unit_candidates"] == L["candidates"]).all() and (L["unit_potential_mw"] == L["potential_mw"]).all()
    assert s["ranking_units"] == s["districts_listed"] == len(L) and s["ranking_units_shared"] == 0


def test_districts_counted_together_are_ranked_once(data, base):
    """Two listed districts of one state put into one adoption unit (their own numbers, summed) become one ranking unit:
    they share its rank, score and tier, its numbers are the sums, each keeps its own potential, and the national and
    state totals do not change (each unit counted once), on both adoption bases."""
    df0, _ = base
    state, pick = _two_alone(df0)
    name = "TEST: " + " + ".join(pick)
    merged = _merge_into_unit(data, pick, name)
    for basis in ("tracker", "official"):
        p = model.Params(adoption_basis=basis)
        d0, s0 = model.compute(data, p)
        df, s = model.compute(merged, p)
        g = df[df["district"].isin(pick)]
        assert (g["rank_unit"] == name).all() and g["unit_shared"].all() and g["listed"].all()
        assert all(sorted(x) == pick for x in g["unit_districts"])
        for c in ["priority_rank", "state_rank", "priority_score", "priority_tier", "installs", "penetration_pct"]:
            assert g[c].nunique() == 1, c
        old, r = d0.set_index("district").loc[pick], g.iloc[0]
        assert r["installs"] == pytest.approx(old["installs"].sum()) and r["capacity_mw"] == pytest.approx(old["capacity_mw"].sum())
        assert r["unit_candidates"] == old["candidates"].sum()
        assert r["unit_potential_mw"] == pytest.approx(old["potential_mw"].sum())
        assert (g.set_index("district").loc[pick, "potential_mw"] == old["potential_mw"]).all()
        assert s["installs"] == pytest.approx(s0["installs"]) and s["installed_mw"] == pytest.approx(s0["installed_mw"])
        assert s["by_state"][state]["installs"] == pytest.approx(s0["by_state"][state]["installs"])
        assert s["ranking_units"] == s0["ranking_units"] - 1 and s["ranking_units_shared"] == s0["ranking_units_shared"] + 1
        assert s["by_state"][state]["ranking_units"] == s0["by_state"][state]["ranking_units"] - 1
        assert s["districts_listed"] == s0["districts_listed"] and s["not_listed"] == s0["not_listed"]
        assert sorted(_units(df)["priority_rank"].astype(int)) == list(range(1, s["ranking_units"] + 1))
        assert all(x[0].startswith("Counted together") for x in g["recommendations"])


def test_inconsistent_unit_files_are_refused(data, base):
    """A unit is never split, guessed or dropped: files that disagree about a unit's districts stop the model."""
    df0, _ = base
    _, pick = _two_alone(df0)
    name = "TEST: " + " + ".join(pick)
    good = _merge_into_unit(data, pick, name)
    p = model.Params()
    with pytest.raises(ValueError, match="does not have"):          # adoption.csv names a unit the units file lacks
        model.compute({**good, "units": data["units"]}, p)
    u = good["units"].copy()
    u.loc[u["unit"] == name, "districts"] = pick[0]
    with pytest.raises(ValueError, match="puts"):                   # the unit lists other districts
        model.compute({**good, "units": u}, p)
    with pytest.raises(ValueError, match="none of them"):           # a unit whose districts adoption.csv does not put in it
        model.compute({**data, "units": good["units"]}, p)
    a = data["adoption"].copy()
    a["unit"] = (a["unit"] if "unit" in a.columns else pd.Series(np.nan, index=a.index)).astype(object)
    a.loc[a["district"] == pick[0], "unit"] = name
    with pytest.raises(ValueError, match="also in an adoption unit"):  # a listed district in a unit
        model.compute({**data, "adoption": a, "units": good["units"]}, p)
    u = good["units"].copy()
    u.loc[u["unit"] == name, "installs"] = np.nan
    with pytest.raises(ValueError, match="no installs"):             # a unit without numbers
        model.compute({**good, "units": u}, p)


# ---------------------------------------------------------------- national fit, ranks, tiers
def test_fit_uses_every_ranking_unit_of_the_data(base):
    df, s = base
    R = _units(df)
    ok = ~R["coverage_flag"].astype(bool)
    assert s["fit"]["n"] == int(ok.sum())
    assert s["fit"]["slope"] > 0
    assert _listed(df)["expected_installs"].notna().all()
    # the line is fitted on the unit sums (candidates of the whole unit, the unit's installs)
    _, fit = model.fit_expected_installs(pd.DataFrame({"candidates": R.loc[ok, "unit_candidates"].astype(float),
                                                       "installs": R.loc[ok, "installs"]}))
    assert fit["slope"] == pytest.approx(s["fit"]["slope"], rel=1e-9)
    assert fit["intercept"] == pytest.approx(s["fit"]["intercept"], rel=1e-9)


def test_coverage_flag_uses_the_national_median(base):
    """The national median density is over districts; a district alone (or not listed) is flagged on its own density,
    a shared unit on the density over its whole area."""
    df, s = base
    p = model.Params()
    med = df["footprints_per_km2"].median()
    assert s["coverage_median_footprints_per_km2"] == pytest.approx(med)
    solo = ~df["unit_shared"]
    own = df["footprints_per_km2"] < p.coverage_low_share * med
    assert (df.loc[solo, "coverage_flag"] == own[solo]).all()
    for name, g in df[df["unit_shared"]].groupby("rank_unit"):
        dens = g["all_footprints"].sum() / g["area_km2"].sum()
        assert (g["coverage_flag"] == (dens < p.coverage_low_share * med)).all(), name


def test_scores_ranks_and_tiers(base):
    df, s = base
    R, p = _units(df), model.Params()
    n = len(R)
    assert n == s["ranking_units"]
    assert R["priority_score"].between(0, 100).all()
    assert sorted(R["priority_rank"].astype(int)) == list(range(1, n + 1))
    # the table is sorted by national rank (the districts of a shared unit together), unlisted districts last
    k = len(_listed(df))
    r = df["priority_rank"].iloc[:k].astype(int).to_numpy()
    assert (np.diff(r) >= 0).all() and sorted(set(r)) == list(range(1, n + 1))
    assert df["priority_rank"].iloc[k:].isna().all()
    assert (np.diff(R["priority_score"].to_numpy()) <= 1e-12).all()
    high = int(np.floor(n * p.tier_high_pct / 100 + 0.5))
    med = int(np.floor(n * (p.tier_high_pct + p.tier_medium_pct) / 100 + 0.5))
    assert s["tiers"] == {"High": high, "Medium": med - high, "Low": n - med}
    assert (R.loc[R["priority_rank"] <= high, "priority_tier"] == "High").all()
    assert (R.loc[R["priority_rank"] > med, "priority_tier"] == "Low").all()
    assert df["recommendations"].map(len).min() >= 1


def test_state_ranks_follow_the_national_order(base):
    df, s = base
    for state, g in _units(df).groupby("state"):
        g = g.sort_values("priority_rank")
        assert list(g["state_rank"].astype(int)) == list(range(1, len(g) + 1)), state
        assert s["by_state"][state]["top_unit"] == g["rank_unit"].iloc[0], state
        assert s["by_state"][state]["top_unit_districts"] == g["unit_districts"].iloc[0], state
    assert df.loc[~df["listed"], "state_rank"].isna().all()
    # a ranking unit never crosses a state border
    assert (_listed(df).groupby("rank_unit")["state"].nunique() == 1).all()


def test_unlisted_districts_keep_potential_but_get_no_adoption_numbers_or_rank(data, base):
    df0, s0 = base
    A = _alone(df0)
    if len(A) < 2:
        pytest.skip("fewer than two districts listed on their own")
    # two listed districts, from two states when the data have two, become "not listed by the tracker"
    pick = A.drop_duplicates("state")["district"].head(2).tolist()
    if len(pick) < 2:
        pick = A["district"].head(2).tolist()
    df, s = model.compute(_unlist(data, pick), model.Params())
    u = df.set_index("district").loc[pick]
    for c in ["installs", "applications", "capacity_mw", "conversion_pct", "penetration_pct", "untapped_mw",
              "expected_installs", "adoption_gap_pct", "priority_score", "unit_potential_mw"]:
        assert u[c].isna().all(), c
    assert u["priority_rank"].isna().all() and u["state_rank"].isna().all() and u["priority_tier"].isna().all()
    assert u["unit_candidates"].isna().all() and (u["rank_unit"] == "").all() and (u["unit_districts"].map(len) == 0).all()
    assert not u["listed"].any() and not u["unit_shared"].any()
    # potential is kept, identical
    a = df0.set_index("district").loc[pick]
    assert np.allclose(u["potential_mw"], a["potential_mw"]) and (u["candidates"] == a["candidates"]).all()
    assert s["potential_mw"] == pytest.approx(s0["potential_mw"])
    assert s["installs"] == pytest.approx(s0["installs"] - a["installs"].sum())
    # left out of the fit and the ranks; every ranking unit left is ranked 1..n
    flagged = int(a["coverage_flag"].sum())
    assert s["fit"]["n"] == s0["fit"]["n"] - (len(pick) - flagged)
    assert s["ranking_units"] == s0["ranking_units"] - len(pick)
    assert sorted(_units(df)["priority_rank"].astype(int)) == list(range(1, s["ranking_units"] + 1))
    assert s["districts_listed"] == s0["districts_listed"] - len(pick) and sorted(s["not_listed"]) == sorted(set(s0["not_listed"]) | set(pick))
    assert all("tracker does not list" in " ".join(r) for r in u["recommendations"])
    # the shipped unlisted districts (if any) follow the same rule
    un = df0[~df0["listed"]]
    assert un["priority_score"].isna().all() and un["installs"].isna().all() and un["potential_mw"].notna().all()
    assert (un["rank_unit"] == "").all()


def test_unlisted_rows_must_have_no_numbers(data):
    a = data["adoption"].copy()
    i = a.index[model._as_bool(a["listed"])][0]
    a.loc[i, "listed"] = False
    with pytest.raises(ValueError):
        model.compute({**data, "adoption": a}, model.Params())


def test_missing_district_breaks_the_join(data):
    with pytest.raises(ValueError):
        model.compute({**data, "solar": data["solar"].iloc[1:]}, model.Params())


def test_zero_weights_do_not_crash(data):
    df, _ = model.compute(data, model.Params(w_gap=0, w_low_penetration=0, w_low_conversion=0, w_untapped=0))
    assert _listed(df)["priority_score"].notna().all()


def test_priority_is_not_just_district_size(base):
    _, s = base
    if s["ranking_units"] < 20:
        pytest.skip("too few ranking units for a size comparison")
    assert s["top10_overlap_with_naive"] <= 6
    assert abs(s["spearman_score_vs_buildings"]) < 0.5


# Gross-error bound for the reconciliation rate ratios (a test tolerance, not a model assumption): a factor of 10 either
# way is far beyond any real change of uptake speed and is what a wrong unit, a wrong state or a cumulative count read as a
# daily one would give. A real change of speed (e.g. uptake accelerating after the tracker's first weeks) stays inside it
# and is reported by model.reconciliation_outliers instead of failing.
GROSS_RATIO = 10.0


def test_reconciliation_is_the_stated_arithmetic(data):
    """Each state's row recomputed from the tracker's daily series and the official figure; the states left out are
    exactly those with no official installs or fewer than two tracker days."""
    r = model.reconciliation(data)
    official = data["meta"]["official"]["states"]
    assert len(r) > 0
    expected_states = []
    for state, x in data["daily"].dropna(subset=["installs"]).groupby("state"):
        o = official.get(state)
        if o is None or o.get("installs") is None or len(x) < 2:
            continue
        expected_states.append(state)
        x = x.sort_values("date")
        first, last = x.iloc[0], x.iloc[-1]
        early = x[x["date"] <= first["date"] + pd.Timedelta(days=model.RECONCILE_EARLY_DAYS)].iloc[-1]
        row = r.loc[state]
        gap = (first["date"] - pd.Timestamp(o.get("as_on", data["meta"]["official"]["as_on"]))).days
        assert gap > 0 and row["official_installs"] == o["installs"]
        assert row["tracker_first_installs"] == first["installs"] and row["tracker_days"] == len(x)
        implied = (first["installs"] - o["installs"]) / gap
        whole = (last["installs"] - first["installs"]) / (last["date"] - first["date"]).days
        span = (early["date"] - first["date"]).days
        assert 0 <= span <= model.RECONCILE_EARLY_DAYS and row["tracker_early_date"] == early["date"].date().isoformat()
        early_rate = (early["installs"] - first["installs"]) / span if span else float("nan")
        assert row["implied_rate_per_day"] == pytest.approx(implied)
        assert row["tracker_rate_per_day"] == pytest.approx(whole)
        assert row["tracker_early_rate_per_day"] == pytest.approx(early_rate)
        for col, rate in (("rate_ratio", whole), ("early_rate_ratio", early_rate)):
            if rate > 0:
                assert row[col] == pytest.approx(implied / rate)
            else:   # not positive, or no reading after the first in the early window
                assert np.isnan(row[col])
    assert sorted(r.index) == sorted(expected_states)


def test_reconciliation_holds_for_large_states(data):
    """What must hold whatever the uptake curve, for states with at least RECONCILE_MIN_OFFICIAL official installs
    (smaller counts move by a few a day, so their rates are noise): the tracker's first reading, taken after the official
    date, is not below the official cumulative count, and both rate ratios are positive and within GROSS_RATIO."""
    r = model.reconciliation(data)
    big = r[r["official_installs"] >= model.RECONCILE_MIN_OFFICIAL]
    if big.empty:
        pytest.skip("no state with enough official installs in the data")
    below = big[big["tracker_first_installs"] < big["official_installs"]]
    assert below.empty, below[["official_installs", "tracker_first_installs"]].to_dict(orient="index")
    for col in ("early_rate_ratio", "rate_ratio"):
        off = big[~big[col].between(1 / GROSS_RATIO, GROSS_RATIO, inclusive="neither")]   # NaN fails too
        assert off.empty, (col, off[[col, "implied_rate_per_day", "tracker_rate_per_day"]].to_dict(orient="index"))


def test_reconciliation_outliers_are_reported(data):
    """A large state that fails a check (tracker below official, or a rate ratio outside RECONCILE_RATIO_BAND) is listed
    by model.reconciliation_outliers with exactly the checks it fails and a note, and no other state is; app/data/meta.json
    (src/build_app_data.py) records the same list."""
    r = model.reconciliation(data)
    lo, hi = model.RECONCILE_RATIO_BAND
    expected = {}
    for state, x in r[r["official_installs"] >= model.RECONCILE_MIN_OFFICIAL].iterrows():
        flags = (["first_below_official"] if x["tracker_first_installs"] < x["official_installs"] else []) + \
                [c for c in ("early_rate_ratio", "rate_ratio") if not lo < x[c] < hi]
        if flags:
            expected[state] = flags
    out = model.reconciliation_outliers(r)
    assert out["flags"].to_dict() == expected
    assert all(isinstance(n, str) and n for n in out["note"])
    rec = data["meta"].get("reconciliation")
    assert rec is not None, "app/data/meta.json has no reconciliation: rerun src/build_app_data.py"
    assert {o["state"]: o["flags"] for o in rec["outliers"]} == expected
    assert rec["params"]["early_days"] == model.RECONCILE_EARLY_DAYS
    assert rec["params"]["min_official"] == model.RECONCILE_MIN_OFFICIAL
    assert tuple(rec["params"]["ratio_band"]) == model.RECONCILE_RATIO_BAND


# ---------------- Rooftop site finder ----------------
def test_grid_constants_are_the_national_grid(data):
    gm = data["meta"]["rooftop_grid"]
    assert (gm["grid_deg"], gm["lon0"], gm["lat0"], gm["id_stride"]) == (ic.GRID_DEG, ic.LON0, ic.LAT0, ic.ID_STRIDE)
    assert model.ID_STRIDE == ic.ID_STRIDE
    ids = data["grid"]["cell_id"].drop_duplicates().sample(min(5000, data["grid"]["cell_id"].nunique()), random_state=1)
    x0, y0 = model.cell_bounds(ids, gm)
    x1, y1 = ic.cell_bounds(ids.to_numpy())
    assert np.allclose(x0, x1) and np.allclose(y0, y1)
    assert (x0 >= model.INDIA_LON[0]).all() and (x0 < model.INDIA_LON[1]).all()
    assert (y0 >= model.INDIA_LAT[0]).all() and (y0 < model.INDIA_LAT[1]).all()
    assert (model.cell_ids_of(x0 + gm["grid_deg"] / 2, y0 + gm["grid_deg"] / 2, gm) == ids.to_numpy()).all()


@pytest.mark.parametrize("min_area,min_conf", [(40, 0.70), (100, 0.90), (20, 0.65)])
def test_grid_matches_district_bins(data, min_area, min_conf):
    """The ~1 km grid and the district bins come from the same footprints and the same point-in-district rule,
    so per-district candidate counts must agree exactly for any filter."""
    p = model.Params(min_area_m2=min_area, min_confidence=min_conf)
    cells = model.rooftop_cells(data, p)
    by_d = cells.groupby("district")[["candidates", "roof_area_m2"]].sum()
    ref = model.candidate_buildings(data["bins"], p).set_index("district")
    ref = ref[ref["candidates"] > 0]
    assert set(by_d.index) == set(ref.index)
    assert (by_d["candidates"] == ref.loc[by_d.index, "candidates"]).all()
    assert by_d["roof_area_m2"].to_numpy() == pytest.approx(ref.loc[by_d.index, "roof_area_m2"].to_numpy(), rel=1e-4)


def _busiest(data):
    return model.candidate_buildings(data["bins"], model.Params()).nlargest(1, "candidates")["district"].iloc[0]


def test_home_split_and_potential(data, base):
    d = _busiest(data)
    cells = model.rooftop_cells(data, model.Params(), d)
    assert (cells["home_roofs"] + cells["larger_roofs"] == cells["candidates"]).all()
    smaller = model.rooftop_cells(data, model.Params(home_max_m2=100), d)
    assert smaller["home_roofs"].sum() < cells["home_roofs"].sum()
    p = model.Params()
    assert cells["potential_kwp"].sum() == pytest.approx(cells["roof_area_m2"].sum() * p.usable_fraction / p.m2_per_kwp)
    # District rooftop potential equals the district model's potential (same filters, same formula).
    df, _ = base
    mw = df.set_index("district").loc[d, "potential_mw"]
    assert cells["potential_kwp"].sum() / 1000 == pytest.approx(mw, rel=1e-4)


def test_osm_solar_counted_in_its_own_cell(data):
    cells = model.rooftop_cells(data, model.Params())   # (one national pass; the grid tests above make three more)
    osm = data["osm_solar"]
    gm = data["meta"]["rooftop_grid"]
    pairs = pd.DataFrame({"cell_id": model.cell_ids_of(osm["lon"], osm["lat"], gm), "district": osm["district"].astype(str)})
    have = pairs.merge(cells[["cell_id", "district"]], on=["cell_id", "district"])
    assert cells["osm_solar_mapped"].sum() == len(have)


def test_cells_geojson_one_square_per_cell(data):
    cells = model.rooftop_cells(data, model.Params(), _busiest(data))
    gj = model.cells_geojson(cells, data["meta"]["rooftop_grid"])
    ids = [f["id"] for f in gj["features"]]
    assert len(ids) == len(set(ids)) == len(cells)
    ring = gj["features"][0]["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1] and len(ring) == 5
    # cell centres fall inside their squares
    x0, y0 = model.cell_bounds(cells["cell_id"], data["meta"]["rooftop_grid"])
    assert ((cells["lon"] > x0) & (cells["lat"] > y0)).all()


def test_known_solar_matches_inside_buffer_only():
    roofs = pd.DataFrame({"lat": [20.0, 20.0], "xmin": [85.0, 85.1], "xmax": [85.0005, 85.1005],
                          "ymin": [20.0, 20.0], "ymax": [20.0005, 20.0005]})
    osm = pd.DataFrame({"lon": [85.0002], "lat": [20.0002]})            # inside roof 0
    assert model.known_solar(roofs, osm, 0).tolist() == [True, False]
    near = pd.DataFrame({"lon": [85.1005 + 10 / 111320], "lat": [20.0002]})  # about 10 m east of roof 1
    assert model.known_solar(roofs, near, 5).tolist() == [False, False]
    assert model.known_solar(roofs, near, 15).tolist() == [False, True]
    assert model.known_solar(roofs, osm.iloc[:0], 15).tolist() == [False, False]


@pytest.mark.parametrize("buffer_m,max_pairs", [(0, 1), (15, 7), (15, 2_000_000), (800, 50)])
def test_known_solar_batches_equal_the_full_box_test(buffer_m, max_pairs):
    """The batched search gives exactly the all-pairs box test (random boxes and points, some on box edges)."""
    rng = np.random.default_rng(5)
    n = 2000
    roofs = pd.DataFrame({"lat": rng.uniform(20, 22, n), "xmin": rng.uniform(80, 82, n)})
    roofs["ymin"], roofs["ymax"] = roofs["lat"] - 1e-4, roofs["lat"] + 1e-4
    roofs["xmax"] = roofs["xmin"] + rng.uniform(0, 5e-4, n)
    osm = pd.DataFrame({"lon": np.r_[rng.uniform(80, 82, 3000), roofs["xmax"][:200]],
                        "lat": np.r_[rng.uniform(20, 22, 3000), roofs["ymin"][:200]]})
    dlat = buffer_m / model.M_PER_DEG_LAT
    dlon = buffer_m / (model.M_PER_DEG_LAT * np.cos(np.radians(roofs["lat"].to_numpy())))
    ox, oy = osm["lon"].to_numpy()[None, :], osm["lat"].to_numpy()[None, :]
    full = ((ox >= (roofs["xmin"].to_numpy() - dlon)[:, None]) & (ox <= (roofs["xmax"].to_numpy() + dlon)[:, None])
            & (oy >= (roofs["ymin"].to_numpy() - dlat)[:, None]) & (oy <= (roofs["ymax"].to_numpy() + dlat)[:, None])).any(axis=1)
    assert (model.known_solar(roofs, osm, buffer_m, max_pairs=max_pairs) == full).all()
    assert full.sum() >= 200


def test_big_roofs_respect_filters(data):
    p = model.Params(big_roof_min_m2=1000, min_confidence=0.8)
    b = model.big_roofs(data, p)
    assert (b["area_in_meters"] >= 1000).all()
    assert (b["confidence"].isna() | (b["confidence"] >= 0.8)).all()
    assert b.groupby("district")["rank_in_district"].min().eq(1).all()
    assert b["system_kwp"].to_numpy() == pytest.approx((b["area_in_meters"] * p.usable_fraction / p.m2_per_kwp).to_numpy())
    assert b.groupby("district").size().max() <= data["meta"]["rooftop_grid"]["top_n"]
    # every roof carries its district's state
    st = data["areas"].set_index("district")["state"]
    assert (b["state"] == b["district"].map(st)).all()
