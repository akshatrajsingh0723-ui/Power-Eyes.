"""Adoption inputs: official annexure, tracker pages, crosswalk, adoption units and the NASA POWER helpers."""
import csv
import glob
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import india_common as ic  # noqa: E402
import fetch_adoption as fa  # noqa: E402
import clean_adoption as ca  # noqa: E402
import fetch_nasa_power as fnp  # noqa: E402


@pytest.fixture(autouse=True)
def _repo_root(monkeypatch):
    monkeypatch.chdir(ROOT)


# ---------------------------------------------------------------- parsing helpers
def test_indian_numbers_and_units():
    assert fa.num("12,95,952") == 1295952
    assert fa.to_int("+1,265") == 1265
    assert fa.num("–") is None
    assert fa.capacity_mw("65.2 MW") == pytest.approx(65.2)
    assert fa.capacity_mw("29 kW") == pytest.approx(0.029)
    assert fa.rupees_cr("₹123 Cr") == pytest.approx(123)
    assert fa.rupees_cr("₹1.7 L") == pytest.approx(0.017)
    assert fa.rounding_halfstep("65.2 MW") == pytest.approx(0.05)
    assert fa.rounding_halfstep("₹123 Cr") == pytest.approx(0.5)


def test_daily_dates_cross_the_year_newest_first():
    assert fa.daily_dates(["2 Jan", "31 Dec", "30 Nov"], "2027-01-02") == ["2027-01-02", "2026-12-31", "2026-11-30"]
    with pytest.raises(ValueError):
        fa.daily_dates(["17 Dec"], "2026-12-16")


# ---------------------------------------------------------------- official annexure
@pytest.mark.skipif(not fa.OFFICIAL_PDF.exists(), reason="annexure PDF not downloaded")
def test_annexure_rows_add_up_to_total():
    assert ic.sha256(fa.OFFICIAL_PDF) == fa.OFFICIAL_SHA256
    a = fa.parse_annexure(fa.OFFICIAL_PDF)
    assert fa.check_annexure(a) == []
    assert len(a["rows"]) == 36 and {r["state_code"] for r in a["rows"]} == set(ic.STATE_CODES)
    assert a["as_on"] == "2026-07-27"
    assert (a["total"]["installs"], a["total"]["households"], a["total"]["subsidy_cr"]) == (4045298, 4880796, 27343.9)
    od = next(r for r in a["rows"] if r["state_code"] == "OD")
    assert (od["installs"], od["households"], od["subsidy_cr"]) == (143890, 144978, 692.34)


@pytest.mark.skipif(not fa.OFFICIAL_CSV.exists(), reason="run src/fetch_adoption.py first")
def test_official_csv_matches_annexure():
    o = pd.read_csv(fa.OFFICIAL_CSV)
    assert list(o.columns) == ["state_code", "state", "installs", "households", "subsidy_cr", "as_on"]
    assert len(o) == 36 and o["state_code"].is_unique
    assert o["installs"].sum() == 4045298 and o["households"].sum() == 4880796


# ---------------------------------------------------------------- tracker pages
SNAPS = {c: fa.latest_snapshot(ic.STATE_SLUG[c], None) for c in ic.STATE_CODES}
HAVE_SNAPS = [c for c, p in SNAPS.items() if p is not None]


@pytest.mark.parametrize("code", HAVE_SNAPS)
def test_tracker_district_rows_add_up_to_headline(code):
    p = fa.parse_tracker_page(SNAPS[code].read_text(encoding="utf-8"))
    h = p["headline"]
    if p["districts"] is None:
        assert p["single_district"], f"{code}: no district table and not a single-district State/UT"
        return
    rows = fa.district_records(p["districts"])
    assert sum(r["installs"] for r in rows) == h["installs"]
    assert sum(r["applications"] for r in rows) == h["applications"]
    rec = fa.state_checks(code, p, None)
    assert abs(rec["diff_capacity_mw"]) <= rec["capacity_tol_mw"]
    assert abs(rec["diff_subsidy_cr"]) <= rec["subsidy_tol_cr"]
    assert len({r["name"] for r in rows}) == len(rows)


@pytest.mark.skipif(fa.latest_snapshot("compare-districts", None) is None, reason="no compare-districts snapshot")
def test_compare_districts_agree_with_state_pages():
    c = fa.parse_compare_districts(fa.latest_snapshot("compare-districts", None).read_text(encoding="utf-8"))
    pages = {ic.STATE_SLUG[k]: fa.parse_tracker_page(SNAPS[k].read_text(encoding="utf-8")) for k in HAVE_SNAPS}
    fa.check_compare_fields(c["districts"], pages)
    for k in HAVE_SNAPS:
        p = pages[ic.STATE_SLUG[k]]
        if p["as_on"] == c["as_on"]:
            assert fa.state_checks(k, p, c)["compare_mismatches"] in (0, None), k


# ---------------------------------------------------------------- crosswalk groups (synthetic)
def _cw(rows):
    return pd.DataFrame(rows, columns=ca.CROSSWALK_COLUMNS)


def test_groups_make_units_and_never_give_a_district_twice():
    cw = _cw([
        ("XX", "A", "A", "same", "e"),
        ("XX", "A Rural", "A", "merged_into", "e"),
        ("XX", "B", "B; C", "parent_of", "e"),
        ("XX", "C", "C", "same", "e"),            # joins B's unit through C
        ("XX", "D", "D", "same", "e"),
        ("XX", "Ghost", "", "unmatched", "e"),
    ])
    groups = ca.build_groups(cw, "XX")
    kinds = sorted((g["kind"], tuple(g["districts"]), tuple(g["tracker"])) for g in groups)
    assert kinds == [("district", ("A",), ("A", "A Rural")), ("district", ("D",), ("D",)),
                     ("parent_of", ("B", "C"), ("B", "C")), ("unmatched", (), ("Ghost",))]
    seen = [d for g in groups for d in g["districts"]]
    assert len(seen) == len(set(seen))


def test_check_crosswalk_reports_gaps_and_wrong_districts():
    osm = pd.DataFrame(dict(district=["A", "B", "Z"], name=["A", "B", "Z"], state="X", state_code=["XX", "XX", "YY"],
                            lgd="", osm_id=[1, 2, 3]))
    trows = {"XX": [dict(tracker_name="A"), dict(tracker_name="B"), dict(tracker_name="New")]}
    cw = _cw([("XX", "A", "A", "same", "e"), ("XX", "B", "Z", "spelling", "e"), ("XX", "Old", "", "unmatched", "e")])
    p = " | ".join(ca.check_crosswalk(cw, trows, osm))
    assert "not in the crosswalk: ['New']" in p and "no longer prints: ['Old']" in p and "'Z' is in YY" in p
    cw2 = _cw([("XX", "A", "B", "same", "e"), ("XX", "B", "B", "parent_of", ""), ("XX", "New", "A; A", "parent_of", "e")])
    p2 = " | ".join(ca.check_crosswalk(cw2, trows, osm))
    assert "'same' but the OSM name is 'B'" in p2 and "no evidence" in p2 and "a district repeats" in p2


def test_lag_screen_warns_when_shares_rise():
    cw = _cw([("XX", "P", "P; C", "parent_of", "rule LAG_SHARE: child=C; carved out of P")])
    low = {"XX": [dict(tracker_name="P", installs=990, applications=990), dict(tracker_name="C", installs=10,
                                                                              applications=10)]}
    high = {"XX": [dict(tracker_name="P", installs=900, applications=900), dict(tracker_name="C", installs=100,
                                                                               applications=100)]}
    assert ca.lag_screen(cw, low) == []
    assert len(ca.lag_screen(cw, high)) == 1


def test_aggregate_sums_and_recomputes_average():
    r1 = dict(installs=10, applications=20, capacity_kw=30.0, subsidy_inr=1e7, avg_system_kw=3.0, added_7d=1)
    r2 = dict(installs=10, applications=10, capacity_kw=10.0, subsidy_inr=5e6, avg_system_kw=1.0, added_7d=None)
    one = ca.aggregate([r1])
    assert one["avg_system_kw"] == 3.0 and one["capacity_mw"] == 0.03 and one["subsidy_cr"] == 1.0
    two = ca.aggregate([r1, r2])
    assert (two["installs"], two["applications"], two["avg_system_kw"], two["added_7d"]) == (20, 30, 2.0, None)
    assert two["subsidy_cr"] == 1.5


# ---------------------------------------------------------------- crosswalk and outputs (real data)
need_districts = pytest.mark.skipif(not ic.DISTRICTS.exists() or not ca.CROSSWALK.exists(),
                                    reason="districts.parquet or the crosswalk not built yet")


def _states_in_crosswalk():
    if not ca.CROSSWALK.exists():
        return []
    return sorted(set(ca.read_crosswalk()["state_code"]))


@need_districts
def test_crosswalk_covers_every_tracker_row_and_is_valid():
    codes = _states_in_crosswalk()
    osm = ca.osm_districts(codes)
    trows = {c: ca.tracker_rows(c)[0] for c in codes}
    assert ca.check_crosswalk(ca.read_crosswalk(), trows, osm) == []
    cw = ca.read_crosswalk()
    assert set(cw["relation"]) <= ca.RELATIONS
    assert (cw["evidence"].str.strip() != "").all()


need_outputs = pytest.mark.skipif(not ca.ADOPTION_CSV.exists() or not ca.UNITS_CSV.exists(),
                                  reason="run src/clean_adoption.py first")


@need_outputs
def test_no_osm_district_gets_numbers_twice():
    a = pd.read_csv(ca.ADOPTION_CSV)
    u = pd.read_csv(ca.UNITS_CSV, keep_default_na=False)
    assert list(a.columns) == ca.ADOPTION_COLUMNS
    assert a["district"].is_unique
    in_units = [d for s in u["districts"] for d in ca.district_list(s)]
    assert len(in_units) == len(set(in_units))
    listed = set(a.loc[a["listed"], "district"])
    assert not listed & set(in_units)
    assert a.loc[~a["listed"], ["installs", "applications", "capacity_mw"]].isna().all().all()
    assert a.loc[a["listed"], ["installs", "applications"]].notna().all().all()


@need_outputs
def test_sums_preserved_state_by_state():
    a = pd.read_csv(ca.ADOPTION_CSV)
    u = pd.read_csv(ca.UNITS_CSV, keep_default_na=False)
    for state in a["state"].unique():
        code = ic.CODE_OF_STATE[state]
        rows, st = ca.tracker_rows(code)
        for k in ("installs", "applications"):
            tot = a.loc[a["listed"] & (a["state"] == state), k].sum() + pd.to_numeric(u.loc[u["state"] == state, k]).sum()
            assert tot == sum(r[k] for r in rows), (state, k)
        assert sum(r["installs"] for r in rows) == int(st["head_installs"])
        cap = a.loc[a["listed"] & (a["state"] == state), "capacity_mw"].sum() + \
            pd.to_numeric(u.loc[u["state"] == state, "capacity_mw"]).sum()
        assert cap == pytest.approx(sum(r["capacity_kw"] for r in rows) / 1e3, abs=1e-3)


@need_outputs
def test_daily_series_is_complete_and_dated():
    d = pd.read_csv(ca.DAILY_CSV)
    assert list(d.columns) == ["state", "date", "applications", "installs", "change"]
    assert not d.duplicated(["state", "date"]).any()
    for state, g in d.groupby("state"):
        assert g["date"].is_monotonic_increasing


# ---------------------------------------------------------------- NASA POWER helpers
def test_nasa_power_names_and_parse():
    assert fnp.raw_name("345", 123) == "lgd_345.json"
    assert fnp.raw_name("", 123) == "osm_123.json"
    assert fnp.raw_name(None, 7.0) == "osm_7.json"
    j = {"header": {"title": "t", "api": {"version": "v2.10.2"}, "range": "r", "fill_value": -999.0},
         "properties": {"parameter": {"ALLSKY_SFC_SW_DWN": {"ANN": 5.1, "JUL": 4.0}, "T2M": {"ANN": 26.0}}}}
    assert fnp.parse(j)["ghi_kwh_m2_day"] == 5.1
    j["properties"]["parameter"]["T2M"]["ANN"] = -999.0
    with pytest.raises(ValueError):
        fnp.parse(j)


@pytest.mark.skipif(not fnp.CSV.exists(), reason="run src/fetch_nasa_power.py first")
def test_nasa_power_one_row_per_district():
    n = pd.read_csv(fnp.CSV)
    assert list(n.columns) == fnp.COLUMNS
    assert n["district"].is_unique
    assert n["ghi_kwh_m2_day"].between(2.5, 7.5).all() and n["t2m_c"].between(-25, 35).all()
    for f in n["raw_file"]:
        assert Path(f).exists() and Path(f"{f}.sha256").exists()
