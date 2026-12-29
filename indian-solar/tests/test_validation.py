"""Validation contract (src/validation_common.py, docs/validation/LABELLING_GUIDE.md): the samples reproduce from seed
2026 out of the lists in app/data/ (100 listed large roofs, 60 solar-farm sites that pass the default screening), the
label files follow the template, app/data/validation_summary.json matches the labelled CSVs, and the website's Review mode
(site/data/review.json) carries exactly these samples and vocabularies. Also checks the Wilson interval."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))
import farms  # noqa: E402
import model  # noqa: E402
import sample_validation as sv  # noqa: E402
import validation_report as vr  # noqa: E402
from validation_common import (FARM_COLUMNS, FARM_CSV, FARM_ID_COLUMNS, FARM_LABELS, FARM_TARGET, N_PATCHES,  # noqa: E402
                               N_ROOFS, ROOF_COLUMNS, ROOF_CSV, ROOF_ID_COLUMNS, ROOF_LABELS, ROOF_TARGET, SAMPLE_META,
                               SUMMARY_JSON, read_sample, sample_ids)


# numpy.random.RandomState(2026).choice(1000, size=5, replace=False), recorded with NumPy 2.5.5 on 2026-12-04.
PINNED_FIRST_FIVE_OF_1000 = [246, 132, 597, 134, 237]


@pytest.fixture(scope="module")
def data():
    return model.load_data()


@pytest.fixture(scope="module")
def fd():
    return farms.load_farm_data()


# ---------------- Samples ----------------
def test_draw_is_seeded_frozen_and_without_replacement():
    a = sv.draw_indices(1000, 50)
    assert (a == sv.draw_indices(1000, 50)).all()
    assert len(set(a.tolist())) == 50 and a.min() >= 0 and a.max() < 1000
    assert not (sv.draw_indices(1000, 50, seed=2027) == a).all()
    # RandomState's stream is frozen across NumPy versions; pinning a few values makes any break loud.
    assert sv.draw_indices(1000, 5).tolist() == PINNED_FIRST_FIVE_OF_1000
    with pytest.raises(ValueError):
        sv.draw_indices(10, 11)


def test_sample_ids_sort_in_draw_order():
    for prefix, n in (("R", N_ROOFS), ("F", N_PATCHES), ("R", 9), ("F", 1000)):
        ids = sample_ids(prefix, n)
        assert ids == sorted(ids) and len(set(ids)) == n and ids[0] == f"{prefix}{1:0{max(2, len(str(n)))}d}"
    assert sample_ids("R", 100)[:2] == ["R001", "R002"] and sample_ids("F", 60)[-1] == "F60"


def test_roof_template_layout():
    df = read_sample(ROOF_CSV)
    assert list(df.columns) == ROOF_COLUMNS
    assert len(df) == N_ROOFS
    assert df["sample_id"].tolist() == sample_ids("R", N_ROOFS)


def test_roof_sample_reproduces_from_seed(data):
    assert sv.matches_on_disk(sv.roof_template(data), ROOF_CSV, ROOF_ID_COLUMNS), (
        "docs/validation/roof_sample.csv is not the seed-2026 draw from the current app/data/big_roofs.csv; "
        "run python src/sample_validation.py check")


def test_sampled_roofs_are_on_the_default_large_roof_list(data):
    pop = sv.roof_population(data)
    s = read_sample(ROOF_CSV)
    s[["lat", "lon", "area_in_meters"]] = s[["lat", "lon", "area_in_meters"]].astype(float)
    m = s.merge(pop, on=["district", "lat", "lon", "area_in_meters"], how="left", indicator=True)
    assert (m["_merge"] == "both").all()
    assert len(m) == N_ROOFS and s[["district", "lat", "lon"]].drop_duplicates().shape[0] == N_ROOFS
    assert (m["area_in_meters"] >= model.Params().big_roof_min_m2).all()


def test_farm_sample_layout_and_reproduction(data, fd):
    df = read_sample(FARM_CSV)
    assert list(df.columns) == FARM_COLUMNS
    assert len(df) == N_PATCHES and df["patch_id"].is_unique
    assert df["sample_id"].tolist() == sample_ids("F", N_PATCHES)
    assert sv.matches_on_disk(sv.farm_template(data, fd), FARM_CSV, FARM_ID_COLUMNS), (
        "docs/validation/farm_sample.csv is not the seed-2026 draw from the current farm sites; "
        "run python src/sample_validation.py check")


def test_sample_meta_records_the_draw(data, fd):
    meta = json.loads(SAMPLE_META.read_text(encoding="utf-8"))
    assert meta["seed"] == 2026 and meta["generator"] == sv.GENERATOR
    assert meta["roofs"]["n"] == N_ROOFS and meta["roofs"]["population_size"] == len(sv.roof_population(data))
    assert meta["farms"]["n"] == N_PATCHES and meta["farms"]["population_size"] == len(sv.site_population(data, fd))
    assert meta["farms"]["farm_params"] == farms.FarmParams().as_dict()
    states = json.loads((ROOT / "app" / "data" / "meta.json").read_text(encoding="utf-8"))["states_selected"]
    for layer in ("roofs", "farms"):
        assert meta[layer]["states"] == states and meta[layer]["all_india"] == (len(states) == 36), (
            f"the {layer} sample was drawn from other states than app/data holds: re-draw (src/sample_validation.py)")


def test_review_page_carries_the_samples():
    """site/data/review.json (src/build_site.py) is what the Review mode labels: the same rows and vocabularies."""
    review = json.loads((ROOT / "site" / "data" / "review.json").read_text(encoding="utf-8"))
    for key, path, id_cols, cols, labels in (("roof", ROOF_CSV, ROOF_ID_COLUMNS, ROOF_COLUMNS, ROOF_LABELS),
                                             ("farm", FARM_CSV, FARM_ID_COLUMNS, FARM_COLUMNS, FARM_LABELS)):
        r = review[key]
        assert r["sample"]["cols"] == id_cols and r["columns"] == cols
        assert r["sample"]["rows"] == read_sample(path)[id_cols].values.tolist()
        assert r["labels"] == {k: list(v) for k, v in labels.items()}
    c = review["corrections"]
    assert c["lat_range"] == [6.0, 38.0] and c["lon_range"] == [68.0, 98.0]


def test_template_never_overwrites_labels(tmp_path, monkeypatch):
    t = pd.DataFrame({c: [""] for c in ROOF_COLUMNS}).assign(sample_id="R001", district="Puri", lat="1", lon="2",
                                                              area_in_meters="600")
    path = tmp_path / "roof_sample.csv"
    monkeypatch.setattr(sv, "ROOT", tmp_path)
    assert sv.write_template(t, path, ROOF_ID_COLUMNS, sv.ROOF_FILLED) is True
    assert sv.write_template(t, path, ROOF_ID_COLUMNS, sv.ROOF_FILLED) is False      # same draw: untouched
    labelled = t.assign(label_is_building="yes")
    path.write_text(labelled.to_csv(index=False), encoding="utf-8")
    other = t.assign(district="Khordha")
    with pytest.raises(SystemExit):
        sv.write_template(other, path, ROOF_ID_COLUMNS, sv.ROOF_FILLED)
    assert read_sample(path)["label_is_building"].tolist() == ["yes"]


# ---------------- Labels and summary ----------------
def test_labels_use_allowed_values():
    problems = vr.check_rows(read_sample(ROOF_CSV), ROOF_LABELS, ROOF_TARGET, "roof_sample.csv")
    if FARM_CSV.exists():
        problems += vr.check_rows(read_sample(FARM_CSV), FARM_LABELS, FARM_TARGET, "farm_sample.csv")
    assert not problems, "\n".join(problems)


def test_summary_matches_labelled_csvs():
    assert SUMMARY_JSON.exists(), "run python src/validation_report.py"
    on_disk = json.loads(SUMMARY_JSON.read_text(encoding="utf-8"))
    fresh = json.loads(json.dumps(vr.build_summary(previous=on_disk)))
    assert fresh == on_disk, ("app/data/validation_summary.json does not match the labels, big_roofs.csv or the OSM data: "
                              "run python src/validation_report.py")
    for layer in ("roofs", "farms"):
        if layer in on_disk:
            s = on_disk[layer]
            for key in ("n", "n_yes", "precision", "wilson_95", "label_counts", "checked_on"):
                assert key in s
            assert 0 <= s["n_yes"] <= s["n"] <= s["n_drawn"]


def _row(**kw):
    base = {c: "" for c in ROOF_COLUMNS}
    base.update(sample_id="R01", imagery="Esri World Imagery", imagery_date="2024-03", checker="AB")
    base.update(kw)
    return base


def test_check_rows_flags_problems():
    ok = pd.DataFrame([_row(label_is_building="yes", label_roof_type="rcc_flat", label_panels_visible="no")])
    assert vr.check_rows(ok, ROOF_LABELS, ROOF_TARGET, "t") == []
    bad = pd.DataFrame([
        _row(sample_id="R02", label_is_building="maybe", label_roof_type="rcc_flat", label_panels_visible="no"),
        _row(sample_id="R03", label_is_building="yes", label_roof_type="", label_panels_visible="no"),
        _row(sample_id="R04", label_is_building="yes", label_roof_type="tile", label_panels_visible="no", imagery=""),
        _row(sample_id="R05", label_is_building="no", label_roof_type="unclear", label_panels_visible="no",
             imagery_date="March 2024"),
        _row(sample_id="R06", label_roof_type="tile"),
    ])
    found = vr.check_rows(bad, ROOF_LABELS, ROOF_TARGET, "t")
    for sid in ("R02", "R03", "R04", "R05", "R06"):
        assert any(f" {sid}:" in p for p in found), (sid, found)


def _labelled(sid, **kw):
    return _row(sample_id=sid, label_is_building="yes", label_roof_type="rcc_flat", label_panels_visible="no", **kw)


def test_rows_must_be_labelled_in_draw_order():
    gap = pd.DataFrame([_labelled("R01"), _row(sample_id="R02"), _labelled("R03")])
    found = vr.check_rows(gap, ROOF_LABELS, ROOF_TARGET, "t")
    assert len(found) == 1 and " R03:" in found[0] and "R02" in found[0]
    prefix = pd.DataFrame([_labelled("R01"), _labelled("R02"), _row(sample_id="R03")])
    assert vr.check_rows(prefix, ROOF_LABELS, ROOF_TARGET, "t") == []


@pytest.mark.parametrize("value,ok", [("2024", True), ("2024-03", True), ("2024-02-29", True), ("unknown", True),
                                      ("2024-13", False), ("2024-02-31", False), ("2024-31-03", False), ("2023-02-29", False),
                                      ("2999-01", False), ("Mar-24", False), ("15-03-2024", False), ("", False)])
def test_imagery_dates_must_exist_and_be_past(value, ok):
    assert vr.imagery_date_ok(value) is ok


def test_sorted_file_is_rejected():
    df = pd.DataFrame([_labelled("R02"), _row(sample_id="R01")])
    found = vr.check_rows(df, ROOF_LABELS, ROOF_TARGET, "t")
    assert len(found) == 1 and "sample_id order" in found[0]


@pytest.mark.parametrize("imagery,bad", [("Google Street View", True), ("Google StreetView", True), ("Mapillary", True),
                                         ("Google Maps Photo Sphere", True), ("Esri World Imagery (OpenStreetMap iD)", False),
                                         ("Mapbox Satellite Streets", False), ("Google Earth Pro", False)])
def test_ground_level_imagery_is_rejected(imagery, bad):
    df = pd.DataFrame([_labelled("R01", imagery=imagery)])
    assert bool(vr.check_rows(df, ROOF_LABELS, ROOF_TARGET, "t")) is bad


def test_non_utf8_csv_gives_a_clear_error(tmp_path):
    t = pd.DataFrame([_labelled("R01", notes="flat roof 600 m²")])
    path = tmp_path / "roof_sample.csv"
    path.write_bytes(t.to_csv(index=False).encode("cp1252"))
    with pytest.raises(ValueError, match="UTF-8"):
        read_sample(path)


def _label_first(df: pd.DataFrame, k: int) -> pd.DataFrame:
    df = df.copy()
    for i in range(k):
        df.loc[i, ["label_is_building", "label_roof_type", "label_panels_visible", "imagery", "imagery_date", "checker"]] = [
            "yes" if i % 3 else "no", "rcc_flat" if i % 3 else "unclear", "yes" if i == 1 else "no",
            "Esri World Imagery", "2024-03", "AB"]
    return df


def test_checked_on_is_kept_until_the_labels_change(tmp_path, monkeypatch):
    """Re-running the report (for example after an OSM refresh) must not re-date labels made earlier."""
    roofs = tmp_path / "roof_sample.csv"
    base = read_sample(ROOF_CSV).assign(**{c: "" for c in sv.ROOF_FILLED})   # independent of any real labels
    _label_first(base, 3).to_csv(roofs, index=False)
    monkeypatch.setattr(vr, "ROOF_CSV", roofs)
    monkeypatch.setattr(vr, "FARM_CSV", tmp_path / "no_farm_sample.csv")
    s1 = vr.build_summary(checked_on="2026-12-05")
    r = s1["roofs"]
    assert (r["status"], r["n"], r["n_yes"], r["checked_on"]) == ("in_progress", 3, 2, "2026-12-05")
    assert r["panels_on_unmapped_roofs"]["n"] + r["panels_on_unmapped_roofs"]["mapped_buildings_in_sample"] == 2
    assert vr.build_summary(checked_on="2026-12-09", previous=s1)["roofs"]["checked_on"] == "2026-12-05"
    _label_first(base, 4).to_csv(roofs, index=False)
    assert vr.build_summary(checked_on="2026-12-09", previous=s1)["roofs"]["checked_on"] == "2026-12-09"
    assert "farms" not in s1


def test_farm_sample_is_in_the_farm_layer_and_passes(data, fd):
    """Every sampled site must still be in the farm layer and still pass the default screening (a rebuild can renumber,
    drop or re-screen patches)."""
    s = read_sample(FARM_CSV)
    missing = sv.patches_in_layer(s, fd["patches"])
    assert not missing, (f"sampled sites {missing} are not in app/data/{farms.patches_path().name}: the farm layer changed "
                         "since the sample was drawn. Re-draw (src/sample_validation.py farms) and re-label.")
    passing = set(sv.site_population(data, fd)["patch_id"].astype(int))
    assert set(s["patch_id"].astype(int)) <= passing


def test_patches_in_layer_matching():
    sample = pd.DataFrame({"sample_id": ["F01", "F02", "F03"], "district": ["Puri", "Puri", "Ganjam"],
                           "lat": ["19.80001", "19.9", "19.3"], "lon": ["85.80001", "85.9", "84.8"], "area_ha": ["12.5", "8", "5"]})
    layer = pd.DataFrame({"district": ["Puri", "Puri", "Ganjam"], "lat": [19.800012, 19.9, 19.3], "lon": [85.800008, 85.9, 84.8],
                          "area_ha": [12.505, 9.0, 5.0], "land_basis": ["open", "open", "open+crop"]})
    assert sv.patches_in_layer(sample, layer) == ["F02", "F03"]


def test_summarise_counts_unsure_as_not_correct():
    df = pd.DataFrame([
        _row(sample_id="R01", label_is_building="yes", label_roof_type="rcc_flat", label_panels_visible="yes"),
        _row(sample_id="R02", label_is_building="no", label_roof_type="unclear", label_panels_visible="no"),
        _row(sample_id="R03", label_is_building="unsure", label_roof_type="unclear", label_panels_visible="unclear",
             imagery_date="unknown"),
        _row(sample_id="R04"),
    ])
    s = vr.summarise_layer(df, ROOF_LABELS, ROOF_TARGET)
    assert (s["n_drawn"], s["n"], s["n_yes"], s["status"]) == (4, 3, 1, "in_progress")
    assert s["precision"] == pytest.approx(1 / 3)
    assert s["wilson_95"] == pytest.approx(list(vr.wilson(1, 3)))
    assert s["label_counts"]["label_is_building"] == {"yes": 1, "no": 1, "unsure": 1}
    assert s["imagery_dates"] == ["2024-03", "2024-03"] and s["imagery_date_unknown"] == 1
    empty = vr.summarise_layer(df.assign(label_is_building=""), ROOF_LABELS, ROOF_TARGET)
    assert empty["status"] == "not_started" and empty["precision"] is None and empty["wilson_95"] == [None, None]


@pytest.mark.parametrize("k,n", [(0, 10), (1, 30), (17, 30), (25, 50), (45, 50), (50, 50)])
def test_wilson_bounds_solve_the_score_equation(k, n):
    """The Wilson bounds are the roots of (p - k/n)^2 = z^2 p (1 - p) / n; check against numpy's polynomial solver."""
    z2, ph = vr.Z95 ** 2, k / n
    roots = np.sort(np.roots([1 + z2 / n, -(2 * ph + z2 / n), ph * ph]).real)
    lo, hi = vr.wilson(k, n)
    assert [lo, hi] == pytest.approx(roots.tolist(), abs=1e-12)
    rlo, rhi = vr.wilson(n - k, n)
    assert lo == pytest.approx(1 - rhi) and hi == pytest.approx(1 - rlo)


def test_wilson_edge_cases():
    assert vr.wilson(0, 0) == (None, None)
    lo, hi = vr.wilson(0, 10)
    assert lo == 0 and hi == pytest.approx(vr.Z95 ** 2 / (10 + vr.Z95 ** 2))
