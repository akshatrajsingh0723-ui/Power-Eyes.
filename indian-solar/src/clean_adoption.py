"""Tracker district rows -> OpenStreetMap districts, through the crosswalk; writes the adoption model inputs.

District numbers are THIRD-PARTY (Solentra PM Surya Ghar tracker, which reads the public dashboard of
pmsuryaghar.gov.in); the official anchor is the state-wise Lok Sabha USQ 1698 annexure (MNRE, as on 27-07-2026), kept
beside them in the metadata and never mixed into the district numbers.

Inputs (src/fetch_adoption.py): data/raw/adoption/solentra/solentra_<slug>_districts_<date>_raw.csv and
..._daily_<date>_raw.csv (state pages), solentra_compare-districts_<date>_raw.csv (unrounded figures of every district),
data/processed/adoption_tracker_states.csv, data/processed/adoption_official_states.csv; data/processed/districts.parquet
(OSM districts, src/build_boundaries.py); data/corrections/district_crosswalk.csv.

The crosswalk has one row per tracker row (state_code, tracker_name = the name the state page prints; Chandigarh and
Lakshadweep, which the portal records as a single district each, use the state name) with `district` (OSM district
key(s), ';'-separated), `relation` and `evidence`:
  same         india_common.norm_name of the tracker name equals that of the OSM district's name
  spelling     the same district spelled differently (the OSM relation, its LGD code and the citation in evidence)
  renamed      the same district under an older or newer official name
  merged_into  the tracker row is a district that no longer exists as such (abolished, or not yet in OSM) whose whole
               area lies in that one OSM district: its numbers are added to that district
  parent_of    the tracker row covers several OSM districts (an old parent, or a district whose area was divided):
               those OSM districts get listed=False and the total is kept in an adoption unit, never split
  unmatched    no OSM district can be named: the numbers are kept in an adoption unit without districts
Adoption units are the connected groups of tracker rows and OSM districts that contain a parent_of row: every tracker
row pointing at an OSM district of the group joins it, so no OSM district gets numbers twice and nothing is
apportioned. Curation rule for districts carved out of a parent that the portal still records under the parent
(LAG_SHARE below, an assumption): when the new district has less than LAG_SHARE of the pair's installs AND of its
applications, the parent row is written as parent_of both; the evidence states the dates, the source and the shares.

Outputs (rows of the states run replace those already in the files, so a pilot run can precede the national one):
  app/data/adoption.csv          one row per OSM district: district, state, installs, applications, capacity_mw,
                                 avg_system_kw, subsidy_cr, added_7d, as_on, tracker_names, listed, unit
                                 (listed=False: no numbers; `unit` names its adoption unit when it is in one).
                                 capacity_mw and subsidy_cr are the unrounded values embedded in the tracker's
                                 compare-districts page of the same day (checked against the rounded state-page tables
                                 by fetch_adoption.py). avg_system_kw is the tracker's own figure when one tracker row
                                 makes the district, and capacity / installs when rows are summed.
  app/data/tracker_daily.csv     state, date, applications, installs, change (the state's daily table)
  data/processed/adoption_units.csv   unit, state, state_code, kind (parent_of | unmatched), tracker_names, districts,
                                 and the same number columns
  data/processed/adoption_meta.json   per state: official annexure row, tracker headline + read date + URL +
                                 snapshot SHA-256, sum checks, crosswalk counts (listed / unlisted / units)

Run: python src/clean_adoption.py [--states OD,GA,DL,LA] [--update-crosswalk]
  --update-crosswalk adds rows for tracker names not yet in the crosswalk: `same` when norm_name matches one OSM
  district of the state, otherwise `unmatched` marked UNVERIFIED for review; existing rows are never changed.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import india_common as ic  # noqa: E402
import fetch_adoption as fa  # noqa: E402

CROSSWALK = Path("data/corrections/district_crosswalk.csv")
CROSSWALK_COLUMNS = ["state_code", "tracker_name", "district", "relation", "evidence"]
RELATIONS = {"same", "spelling", "renamed", "merged_into", "parent_of", "unmatched"}
ONE_DISTRICT = {"same", "spelling", "renamed", "merged_into"}
UNITS_CSV = ic.PROC / "adoption_units.csv"
META_JSON = ic.PROC / "adoption_meta.json"
ADOPTION_CSV = ic.APP_DATA / "adoption.csv"
DAILY_CSV = ic.APP_DATA / "tracker_daily.csv"
NUM_COLUMNS = ["installs", "applications", "capacity_mw", "avg_system_kw", "subsidy_cr", "added_7d"]
ADOPTION_COLUMNS = ["district", "state"] + NUM_COLUMNS + ["as_on", "tracker_names", "listed", "unit"]
UNIT_COLUMNS = ["unit", "state", "state_code", "kind", "tracker_names", "districts"] + NUM_COLUMNS + ["as_on"]
# Assumption (curation rule, see the module docstring): a district carved out of a parent is taken to be still recorded
# under the parent on the portal when it has less than this share of the pair's tracker installs and applications.
LAG_SHARE = 0.05


# ---------------------------------------------------------------- tracker rows
def tracker_rows(code: str, snapshot: str | None = None) -> tuple[list[dict], dict]:
    """The tracker rows of one state (one per district row of its page; one state-level row for a State/UT the portal
    records as a single district) with unrounded capacity / subsidy where the compare-districts data has them."""
    states = {r["state_code"]: r for r in csv.DictReader(open(fa.TRACKER_STATES_CSV, encoding="utf-8"))}
    if code not in states:
        raise SystemExit(f"{code}: not in {fa.TRACKER_STATES_CSV}; run src/fetch_adoption.py --states {code} first")
    st = states[code]
    snap = snapshot or st["snapshot"]
    slug = ic.STATE_SLUG[code]
    comp_path = fa.SNAP_DIR / f"solentra_compare-districts_{snap}_raw.csv"
    comp = {}
    if comp_path.exists():
        recs = [dict(r) for r in csv.DictReader(open(comp_path, encoding="utf-8"))]
        comp = fa.compare_index(recs, slug)
    dpath = fa.SNAP_DIR / f"solentra_{slug}_districts_{snap}_raw.csv"
    rows = []
    if dpath.exists():
        for r in fa.district_records(list(csv.reader(open(dpath, encoding="utf-8")))):
            c = comp.get(r["name"].casefold())
            rows.append(dict(tracker_name=r["name"], installs=r["installs"], applications=r["applications"],
                             capacity_kw=float(c["capacity_kw"]) if c else r["capacity_mw"] * 1e3,
                             subsidy_inr=float(c["subsidy_inr"]) if c else r["subsidy_cr"] * 1e7,
                             avg_system_kw=r["avg_system_kw"], added_7d=r["added_7d"],
                             precise=bool(c)))
    else:  # single-district State/UT: the state headline is the district
        name = ic.STATE_NAME[code]
        c = comp.get(name.casefold())
        if c is None:
            raise SystemExit(f"{code}: no district table and no compare-districts row for {name}")
        rows.append(dict(tracker_name=name, installs=int(c["installs"]), applications=int(c["applications"]),
                         capacity_kw=float(c["capacity_kw"]), subsidy_inr=float(c["subsidy_inr"]), avg_system_kw=None,
                         added_7d=int(c["added_7d"]) if c["added_7d"] not in ("", None) else None, precise=True,
                         state_level=True))
    names = [r["tracker_name"] for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit(f"{code}: tracker names repeat: {sorted(n for n in set(names) if names.count(n) > 1)}")
    return rows, st


def daily_rows(code: str, st: dict) -> list[dict]:
    path = fa.SNAP_DIR / f"solentra_{ic.STATE_SLUG[code]}_daily_{st['snapshot']}_raw.csv"
    raw = list(csv.reader(open(path, encoding="utf-8")))[1:]
    dates = fa.daily_dates([r[0] for r in raw], st["as_on"])
    return [dict(state=ic.STATE_NAME[code], date=d, applications=fa.to_int(r[1]), installs=fa.to_int(r[2]),
                 change=fa.to_int(r[3])) for d, r in zip(dates, raw)]


# ---------------------------------------------------------------- crosswalk
def read_crosswalk(path: Path = CROSSWALK) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=CROSSWALK_COLUMNS)
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def district_list(s: str) -> list[str]:
    return [x.strip() for x in str(s).split(";") if x.strip()]


def osm_districts(codes: list[str]) -> pd.DataFrame:
    if not ic.DISTRICTS.exists():
        raise SystemExit(f"{ic.DISTRICTS} not found: run python src/build_boundaries.py first")
    d = pd.read_parquet(ic.DISTRICTS, columns=["district", "name", "state", "state_code", "lgd", "osm_id"])
    return d[d["state_code"].isin(codes)].reset_index(drop=True)


def auto_row(code: str, name: str, osm: pd.DataFrame) -> dict:
    """`same` when norm_name matches exactly one OSM district of the state, else `unmatched` for review."""
    cand = osm[(osm["state_code"] == code) & (osm["name"].map(ic.norm_name) == ic.norm_name(name))]
    if len(cand) == 1:
        r = cand.iloc[0]
        lgd = f", ref:LGD:district {r['lgd']}" if r["lgd"] else ""
        return dict(state_code=code, tracker_name=name, district=r["district"], relation="same",
                    evidence=f"norm_name match: OSM relation {r['osm_id']} '{r['name']}'{lgd}")
    return dict(state_code=code, tracker_name=name, district="", relation="unmatched",
                evidence="UNVERIFIED: no OSM district of the state has the same normalised name; review")


def update_crosswalk(codes: list[str], osm: pd.DataFrame, path: Path = CROSSWALK) -> pd.DataFrame:
    cw = read_crosswalk(path)
    have = set(zip(cw["state_code"], cw["tracker_name"]))
    new = []
    for code in codes:
        rows, _ = tracker_rows(code)
        for r in rows:
            if (code, r["tracker_name"]) not in have:
                new.append(auto_row(code, r["tracker_name"], osm))
    if new:
        cw = pd.concat([cw, pd.DataFrame(new, columns=CROSSWALK_COLUMNS)], ignore_index=True)
    order = {c: i for i, c in enumerate(ic.STATE_CODES)}
    cw = cw.sort_values(["state_code", "tracker_name"], key=lambda s: s.map(order) if s.name == "state_code" else s)
    path.parent.mkdir(parents=True, exist_ok=True)
    cw.to_csv(path, index=False, quoting=csv.QUOTE_MINIMAL)
    print(f"crosswalk: {len(new)} rows added ({sum(1 for r in new if r['relation'] == 'unmatched')} unmatched to "
          f"review) -> {path}")
    return cw


def check_crosswalk(cw: pd.DataFrame, trows: dict[str, list[dict]], osm: pd.DataFrame) -> list[str]:
    """Problems that make the crosswalk unusable for the given states (empty list = valid)."""
    problems = []
    keys = dict(zip(osm["district"], osm["state_code"]))
    names = dict(zip(osm["district"], osm["name"]))
    for code, rows in trows.items():
        sub = cw[cw["state_code"] == code]
        dup = sub["tracker_name"][sub["tracker_name"].duplicated()].tolist()
        if dup:
            problems.append(f"{code}: tracker names twice in the crosswalk: {dup}")
        tn = {r["tracker_name"] for r in rows}
        missing = sorted(tn - set(sub["tracker_name"]))
        if missing:
            problems.append(f"{code}: tracker rows not in the crosswalk: {missing}")
        stale = sorted(set(sub["tracker_name"]) - tn)
        if stale:
            problems.append(f"{code}: crosswalk rows for names the tracker no longer prints: {stale}")
        for r in sub.itertuples():
            ds = district_list(r.district)
            if r.relation not in RELATIONS:
                problems.append(f"{code} {r.tracker_name}: unknown relation {r.relation!r}")
                continue
            if not str(r.evidence).strip():
                problems.append(f"{code} {r.tracker_name}: no evidence")
            if r.relation == "unmatched":
                if ds:
                    problems.append(f"{code} {r.tracker_name}: unmatched row names districts")
                continue
            if r.relation in ONE_DISTRICT and len(ds) != 1:
                problems.append(f"{code} {r.tracker_name}: {r.relation} needs exactly one district")
            if r.relation == "parent_of" and not ds:
                problems.append(f"{code} {r.tracker_name}: parent_of needs districts")
            if len(set(ds)) != len(ds):
                problems.append(f"{code} {r.tracker_name}: a district repeats")
            for d in ds:
                if d not in keys:
                    problems.append(f"{code} {r.tracker_name}: OSM district {d!r} not in districts.parquet")
                elif keys[d] != code:
                    problems.append(f"{code} {r.tracker_name}: OSM district {d!r} is in {keys[d]}")
            if r.relation == "same" and ds and ds[0] in names and \
                    ic.norm_name(names[ds[0]]) != ic.norm_name(r.tracker_name):
                problems.append(f"{code} {r.tracker_name}: 'same' but the OSM name is {names[ds[0]]!r}")
    return problems


# ---------------------------------------------------------------- units and aggregation
def build_groups(cw: pd.DataFrame, code: str) -> list[dict]:
    """Connected groups of tracker rows and OSM districts of one state. A group with a parent_of row is an adoption
    unit; a group without one holds exactly one OSM district; an unmatched row is a unit of its own."""
    sub = cw[cw["state_code"] == code]
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    for r in sub.itertuples():
        t = ("t", r.tracker_name)
        find(t)
        for d in district_list(r.district):
            union(t, ("d", d))
    groups = defaultdict(lambda: dict(tracker=[], districts=[], relations=set()))
    rel = dict(zip(sub["tracker_name"], sub["relation"]))
    for node in list(parent):
        g = groups[find(node)]
        if node[0] == "t":
            g["tracker"].append(node[1])
            g["relations"].add(rel[node[1]])
        else:
            g["districts"].append(node[1])
    out = []
    for g in groups.values():
        g["tracker"].sort()
        g["districts"].sort()
        if "parent_of" in g["relations"]:
            g["kind"] = "parent_of"
        elif not g["districts"]:
            g["kind"] = "unmatched"
        else:
            if len(g["districts"]) != 1:
                raise ValueError(f"{code}: group without parent_of spans {g['districts']}")
            g["kind"] = "district"
        out.append(g)
    return sorted(out, key=lambda g: (g["kind"], g["districts"], g["tracker"]))


def added_7d_sum(rows: list[dict]) -> int | None:
    """Sum of the 7-day changes. The tracker prints 'n/a' for a district with no reading 7 days earlier (all such rows
    in the 16 Dec 2026 snapshot have 0 installs); a row with 0 installs cannot have added any, so its 'n/a' counts as
    0 in a sum of several rows. A single 'n/a' row stays empty, and so does a sum with an 'n/a' row that has installs."""
    if len(rows) == 1:
        return rows[0]["added_7d"]
    if any(r["added_7d"] is None and r["installs"] != 0 for r in rows):
        return None
    return sum(r["added_7d"] or 0 for r in rows)


def aggregate(rows: list[dict]) -> dict:
    """Sum tracker rows. avg_system_kw: the tracker's own figure for one row, capacity / installs for several."""
    inst = sum(r["installs"] for r in rows)
    cap_kw = sum(r["capacity_kw"] for r in rows)
    out = dict(installs=inst, applications=sum(r["applications"] for r in rows),
               capacity_mw=round(cap_kw / 1e3, 4), subsidy_cr=round(sum(r["subsidy_inr"] for r in rows) / 1e7, 4),
               added_7d=added_7d_sum(rows))
    if len(rows) == 1 and rows[0]["avg_system_kw"] is not None:
        out["avg_system_kw"] = rows[0]["avg_system_kw"]
    else:
        out["avg_system_kw"] = round(cap_kw / inst, 2) if inst else None
    return out


def unit_name(code: str, g: dict, n_osm_state: int) -> str:
    """'<code>: <tracker rows joined by +>', or '<code>: whole State/UT' when the unit holds every OSM district."""
    if g["districts"] and len(g["districts"]) == n_osm_state:
        return f"{code}: whole State/UT"
    return f"{code}: " + " + ".join(g["tracker"])


def build_state(code: str, cw: pd.DataFrame, osm: pd.DataFrame) -> tuple[list[dict], list[dict], dict]:
    rows, st = tracker_rows(code)
    by_name = {r["tracker_name"]: r for r in rows}
    groups = build_groups(cw, code)
    state = ic.STATE_NAME[code]
    as_on = st["as_on"]
    dist_rows, units = {}, []
    for g in groups:
        agg = aggregate([by_name[t] for t in g["tracker"]])
        if g["kind"] == "district":
            d = g["districts"][0]
            dist_rows[d] = dict(district=d, state=state, **agg, as_on=as_on, tracker_names="; ".join(g["tracker"]),
                                listed=True, unit="")
        else:
            u = unit_name(code, g, int((osm["state_code"] == code).sum()))
            units.append(dict(unit=u, state=state, state_code=code, kind=g["kind"], tracker_names="; ".join(g["tracker"]),
                              districts="; ".join(g["districts"]), **agg, as_on=as_on))
            for d in g["districts"]:
                dist_rows[d] = dict(district=d, state=state, **{k: None for k in NUM_COLUMNS}, as_on="",
                                    tracker_names="", listed=False, unit=u)
    for d in osm.loc[osm["state_code"] == code, "district"]:
        dist_rows.setdefault(d, dict(district=d, state=state, **{k: None for k in NUM_COLUMNS}, as_on="",
                                     tracker_names="", listed=False, unit=""))
    adoption = sorted(dist_rows.values(), key=lambda r: r["district"])
    sub = cw[cw["state_code"] == code]
    rel_counts = sub["relation"].value_counts().to_dict()
    precise = sum(r["precise"] for r in rows)
    meta = dict(
        tracker=dict(source=fa.TRACKER_SOURCE, url=st["url"], as_on=as_on, last_updated=st["last_updated"] or None,
                     snapshot=st["snapshot"], html_sha256=st["html_sha256"],
                     headline=dict(applications=int(st["head_applications"]), installs=int(st["head_installs"]),
                                   households=int(st["head_households"]),
                                   capacity_mw=float(st["head_capacity_mw"]), subsidy_cr=float(st["head_subsidy_cr"])),
                     district_rows=len(rows), state_level_only=len(rows) == 1 and rows[0].get("state_level", False),
                     rows_with_unrounded_capacity_subsidy=precise,
                     sum_check=st["status"]),
        crosswalk=dict(relations={k: int(v) for k, v in sorted(rel_counts.items())},
                       osm_districts=int((osm["state_code"] == code).sum()),
                       listed=sum(1 for r in adoption if r["listed"]),
                       unlisted=sum(1 for r in adoption if not r["listed"]),
                       unlisted_in_units=sum(1 for r in adoption if not r["listed"] and r["unit"]),
                       unlisted_not_on_tracker=sum(1 for r in adoption if not r["listed"] and not r["unit"]),
                       units=sum(1 for u in units if u["kind"] == "parent_of"),
                       unmatched_rows=sum(1 for u in units if u["kind"] == "unmatched")))
    return adoption, units, meta


def official_rows() -> dict:
    return {r["state_code"]: r for r in csv.DictReader(open(fa.OFFICIAL_CSV, encoding="utf-8"))}


def merge_write(path: Path, new: pd.DataFrame, codes: list[str], key_state: str, columns: list[str],
                sort: list[str]) -> pd.DataFrame:
    """Replace the rows of the states run in a national CSV (keep the others)."""
    names = {ic.STATE_NAME[c] for c in codes}
    if path.exists():
        old = pd.read_csv(path, dtype=str, keep_default_na=False)
        old = old[~old[key_state].isin(names | set(codes))]
        new = pd.concat([old, new.astype(object)], ignore_index=True)
    new = new[columns]
    order = {ic.STATE_NAME[c]: i for i, c in enumerate(ic.STATE_CODES)}
    new = new.assign(_o=new["state"].map(order)).sort_values(["_o"] + sort).drop(columns="_o")
    path.parent.mkdir(parents=True, exist_ok=True)
    new.to_csv(path, index=False)
    return new


def lag_screen(cw: pd.DataFrame, trows: dict[str, list[dict]]) -> list[str]:
    """Re-check the curation rule on every parent_of row whose evidence cites it ('LAG_SHARE'): the evidence names the
    new district as 'child=<tracker name>'; warn when the shares are no longer below LAG_SHARE."""
    warn = []
    for r in cw[cw["evidence"].str.contains("LAG_SHARE", regex=False)].itertuples():
        m = re.search(r"child=([^;|]+?)(?:;|\||$)", r.evidence)
        rows = {x["tracker_name"]: x for x in trows.get(r.state_code, [])}
        if not m or r.tracker_name not in rows:
            continue
        child = rows.get(m.group(1).strip())
        if child is None:  # the new district is not on the tracker at all: nothing to compare
            continue
        p = rows[r.tracker_name]
        si = child["installs"] / max(1, child["installs"] + p["installs"])
        sa = child["applications"] / max(1, child["applications"] + p["applications"])
        if si >= LAG_SHARE or sa >= LAG_SHARE:
            warn.append(f"{r.state_code} {r.tracker_name}/{child['tracker_name']}: shares {si:.3f}/{sa:.3f} no longer "
                        f"below LAG_SHARE={LAG_SHARE}")
    return warn


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--states", default=",".join(ic.STATE_CODES), help="ISO codes, comma separated (default: all 36)")
    ap.add_argument("--update-crosswalk", action="store_true", help="add rows for new tracker names, then build")
    a = ap.parse_args(argv)
    codes = [c.strip().upper() for c in a.states.split(",") if c.strip()]
    unknown = sorted(set(codes) - set(ic.STATE_CODES))
    if unknown:
        sys.exit(f"unknown state codes: {unknown}")
    osm = osm_districts(codes)
    if a.update_crosswalk:
        update_crosswalk(codes, osm)
    cw = read_crosswalk()
    trows = {c: tracker_rows(c)[0] for c in codes}
    problems = check_crosswalk(cw, trows, osm)
    if problems:
        sys.exit("crosswalk problems:\n  " + "\n  ".join(problems))
    for w in lag_screen(cw, trows):
        print("WARNING", w)

    official = official_rows()
    adoption, units, daily, meta_states = [], [], [], {}
    for code in codes:
        a_rows, u_rows, m = build_state(code, cw, osm)
        _, st = tracker_rows(code)
        daily += daily_rows(code, st)
        o = official[code]
        m["official"] = dict(source=fa.OFFICIAL_SOURCE, as_on=o["as_on"], installs=int(o["installs"]),
                             households=int(o["households"]), subsidy_cr=float(o["subsidy_cr"]))
        tot = sum(r["installs"] for r in a_rows if r["listed"]) + sum(u["installs"] for u in u_rows)
        if tot != m["tracker"]["headline"]["installs"]:
            sys.exit(f"{code}: adoption + units installs {tot} != tracker headline {m['tracker']['headline']['installs']}")
        m["installs_listed_districts"] = sum(r["installs"] for r in a_rows if r["listed"])
        m["installs_in_units"] = sum(u["installs"] for u in u_rows)
        meta_states[code] = dict(state=ic.STATE_NAME[code], **m)
        adoption += a_rows
        units += u_rows
        c = m["crosswalk"]
        print(f"{code}: {len(trows[code])} tracker rows -> {c['listed']} listed of {c['osm_districts']} OSM districts, "
              f"{c['units']} units ({c['unlisted_in_units']} districts), {c['unmatched_rows']} unmatched rows, "
              f"{c['unlisted_not_on_tracker']} not on the tracker; installs {m['installs_listed_districts']:,} listed + "
              f"{m['installs_in_units']:,} in units")

    adf = pd.DataFrame(adoption, columns=ADOPTION_COLUMNS)
    for k in ("installs", "applications", "added_7d"):
        adf[k] = adf[k].astype("Int64")
    merge_write(ADOPTION_CSV, adf, codes, "state", ADOPTION_COLUMNS, ["district"])
    udf = pd.DataFrame(units, columns=UNIT_COLUMNS)
    for k in ("installs", "applications", "added_7d"):
        udf[k] = udf[k].astype("Int64")
    merge_write(UNITS_CSV, udf, codes, "state", UNIT_COLUMNS, ["unit"])
    merge_write(DAILY_CSV, pd.DataFrame(daily), codes, "state", ["state", "date", "applications", "installs", "change"],
                ["date"])

    meta = json.loads(META_JSON.read_text()) if META_JSON.exists() else {}
    meta.setdefault("states", {}).update(meta_states)
    meta["states"] = {c: meta["states"][c] for c in ic.STATE_CODES if c in meta["states"]}
    meta.update(
        official=dict(source=fa.OFFICIAL_SOURCE, url=fa.OFFICIAL_URL, sha256=fa.OFFICIAL_SHA256,
                      file=str(fa.OFFICIAL_PDF), as_on=next(iter(official.values()))["as_on"]),
        tracker=dict(source=fa.TRACKER_SOURCE, label="third-party", base_url=fa.TRACKER_BASE,
                     note="District numbers are third-party; the official anchor is the state-wise annexure. "
                          "OSM districts the tracker does not list have no numbers (not zero)."),
        method=dict(crosswalk=str(CROSSWALK), lag_share=LAG_SHARE,
                    lag_share_label="assumption: curation rule for districts the portal still records under the "
                                    "parent district",
                    capacity_subsidy="unrounded values embedded in the tracker's compare-districts page of the same "
                                     "day, checked against the rounded state-page tables",
                    avg_system_kw="the tracker's figure for a district made of one tracker row; capacity / installs "
                                  "when tracker rows are summed (merged_into, spelling duplicates) and for units",
                    added_7d="sum of the tracker's 7-day changes; a row printed 'n/a' (no reading 7 days earlier) "
                             "with 0 installs counts as 0 in a sum of several rows"))
    ic.PROC.mkdir(parents=True, exist_ok=True)
    ic.dump_json(meta, META_JSON, indent=1)
    print(f"-> {ADOPTION_CSV}, {DAILY_CSV}, {UNITS_CSV}, {META_JSON}")


if __name__ == "__main__":
    main()
