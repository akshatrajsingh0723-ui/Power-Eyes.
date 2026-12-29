"""Adoption sources for every State/UT: the official state-wise anchor and the third-party district tracker.

Official (pinned by SHA-256; downloaded if missing, refused if the hash differs):
  Lok Sabha Unstarred Question 1698, answered 29-07-2026, Annexure (MNRE): installations, households and subsidy
  released for the 36 States/UTs as on 27.07.2026, plus a Total row. Parsed into
  data/processed/adoption_official_states.csv (state_code, state, installs, households, subsidy_cr, as_on); the 36 rows
  must add up to the printed Total and to the totals in the answer text.

Third-party (Solentra PM Surya Ghar tracker, https://solentra.in/pm-surya-ghar/<slug>.html; it states that it reads the
public dashboard of pmsuryaghar.gov.in every morning and is not affiliated with MNRE):
  By default the latest saved snapshot data/raw/adoption/solentra/solentra_<slug>_<YYYY-MM-DD>.html of each state is
  parsed (the date in the file name is the day the page was saved). --refresh-tracker first saves today's pages of the
  selected states and the compare-states / compare-districts pages as new dated snapshots (an existing snapshot is
  never overwritten; manifest.json records URL, bytes, SHA-256, ETag, Last-Modified and the access date; snapshots
  saved by hand get an entry with the file date when first parsed). For every state page this writes, next to it:
    solentra_<slug>_<date>.html.sha256              SHA-256 of the page (the HTML itself is not redistributed: no
                                                    licence is stated and it carries the publisher's branding)
    solentra_<slug>_districts_<date>_raw.csv        the district table, cells as displayed (34 States/UTs; Chandigarh
                                                    and Lakshadweep are recorded on the portal as a single district
                                                    and have no table)
    solentra_<slug>_daily_<date>_raw.csv            the daily state table (Date, Applications, Installations, Change)
  and from the compare-districts page (one embedded JSON object with the unrounded figures of every district):
    solentra_compare-districts_<date>_raw.csv       state_slug, district_slug, name, portal_name, installs, applications,
                                                    households, capacity_kw, subsidy_inr, added_7d, added_30d, rank
  Checks, reported per state in data/processed/adoption_tracker_states.csv:
    - district rows (installs, applications) add up to the state headline exactly; capacity and subsidy within the
      rounding of the displayed figures;
    - every district row of the state page has the same installs / applications / 7-day change as the compare-districts
      data, and the rounded capacity and subsidy agree with the unrounded ones.

Run: python src/fetch_adoption.py [--states OD,GA,DL,LA] [--refresh-tracker] [--snapshot YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import csv
import glob
import html
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import india_common as ic  # noqa: E402

OUT = ic.RAW / "adoption"
SNAP_DIR = OUT / "solentra"
OFFICIAL_PDF = OUT / "LokSabha_AU1698_2026-07-29_annexure.pdf"
OFFICIAL_URL = "https://sansad.in/getFile/lsapps/loksabhaquestions/annex/188/AU1698_2rIKl9.pdf"
OFFICIAL_SHA256 = "618fcbe74a7b2ddcbd2190bca30eb02c84bcdfd19f5f932ce3959135da1551ce"
OFFICIAL_SOURCE = "Lok Sabha Unstarred Question 1698, answered 29-07-2026, Annexure (MNRE)"
OFFICIAL_CSV = ic.PROC / "adoption_official_states.csv"
TRACKER_STATES_CSV = ic.PROC / "adoption_tracker_states.csv"
TRACKER_BASE = "https://solentra.in/pm-surya-ghar/"
TRACKER_SOURCE = ("Solentra PM Surya Ghar tracker (third-party; states it reads the public dashboard of "
                  "pmsuryaghar.gov.in every morning; not affiliated with MNRE)")
COMPARE_PAGES = ["compare-states", "compare-districts"]
DISTRICT_HEADER = ["District", "Installations", "Applications", "Built", "Capacity", "Avg system", "Subsidy", "7 days"]
DAILY_HEADER = ["Date", "Applications", "Installations", "Change"]
COMPARE_COLUMNS = ["state_slug", "district_slug", "name", "portal_name", "installs", "applications", "households",
                   "capacity_kw", "subsidy_inr", "added_7d", "added_30d", "rank"]
MONTHS = {m: i + 1 for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                           "Dec"])}
# Units the tracker prints (Indian conventions): rupees in crore (1e7) or lakh (1e5); capacity in kW, MW or GW.
RUPEES_PER_UNIT = {"Cr": 1e7, "L": 1e5, "K": 1e3, "": 1.0}
KW_PER_UNIT = {"kW": 1.0, "MW": 1e3, "GW": 1e6}


# ---------------------------------------------------------------- number parsing
def num(s) -> float | None:
    """A displayed number with Indian digit grouping (12,95,952), a sign, % or units around it; None if there is none."""
    s = str(s).replace("−", "-")
    m = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", s)
    if not m:
        return None
    return float(m.group(0).replace(",", "").replace("+", ""))


def to_int(s) -> int | None:
    v = num(s)
    return None if v is None else int(round(v))


def capacity_mw(s) -> float | None:
    """'65.2 MW' / '29 kW' / '1.2 GW' -> MW."""
    v = num(s)
    if v is None:
        return None
    m = re.search(r"\b(kW|MW|GW)\b", str(s))
    if not m:
        raise ValueError(f"capacity without unit: {s!r}")
    return v * KW_PER_UNIT[m.group(1)] / 1e3


def rupees_cr(s) -> float | None:
    """'₹123 Cr' / '₹1.7 L' / '₹950' -> crore rupees."""
    v = num(s)
    if v is None:
        return None
    m = re.search(r"\d\s*(Cr|L|K)\b", str(s))
    return v * RUPEES_PER_UNIT[m.group(1) if m else ""] / 1e7


def rounding_halfstep(s) -> float:
    """Half of the last displayed digit of a figure ('65.2 MW' -> 0.05), in the figure's own unit."""
    m = re.search(r"\d[\d,]*(?:\.(\d+))?", str(s))
    if not m:
        return 0.0
    return 0.5 * 10 ** -(len(m.group(1)) if m.group(1) else 0)


# ---------------------------------------------------------------- official annexure
def parse_annexure(pdf_path) -> dict:
    """The 36 State/UT rows, the Total row and the as-on date of the Lok Sabha USQ 1698 annexure, checked:
    S No. runs 1..36, every name is a known annexure name, and the rows add up to the printed Total."""
    from pypdf import PdfReader
    pages = [p.extract_text() or "" for p in PdfReader(str(pdf_path)).pages]
    text = re.sub(r"\s+", " ", " ".join(pages))
    i = text.find("Subsidy Released Amt")
    if i < 0:
        raise ValueError("annexure table header not found")
    table = text[i:]
    m_as_on = re.search(r"As on (\d{2})\.(\d{2})\.(\d{4})", text, flags=re.I)
    as_on = f"{m_as_on.group(3)}-{m_as_on.group(2)}-{m_as_on.group(1)}"
    rows = []
    for m in re.finditer(r"(?<!\S)(\d{1,2}) ([A-Za-z][A-Za-z&. ]*?) (\d+) (\d+) (\d+(?:\.\d+)?)(?=\s|$)", table):
        rows.append(dict(sno=int(m.group(1)), annexure_name=m.group(2).strip(), installs=int(m.group(3)),
                         households=int(m.group(4)), subsidy_cr=float(m.group(5))))
    if [r["sno"] for r in rows] != list(range(1, 37)):
        raise ValueError(f"annexure rows parsed: {[r['sno'] for r in rows]}")
    code_of = {v: k for k, v in ic.STATE_ANNEXURE.items()}
    for r in rows:
        if r["annexure_name"] not in code_of:
            raise ValueError(f"unknown annexure name {r['annexure_name']!r}")
        r["state_code"] = code_of[r["annexure_name"]]
        r["state"] = ic.STATE_NAME[r["state_code"]]
    mt = re.search(r"Total ([\d,]+) ([\d,]+) ([\d,]+(?:\.\d+)?)", table)
    total = dict(installs=int(mt.group(1).replace(",", "")), households=int(mt.group(2).replace(",", "")),
                 subsidy_cr=float(mt.group(3).replace(",", "")), subsidy_decimals=len(mt.group(3).split(".")[-1])
                 if "." in mt.group(3) else 0)
    # the answer text repeats the national totals in words and figures
    ma = re.search(r"a total of ([\d,]+) RTS systems have been installed, benefitting ([\d,]+) households, and an "
                   r"amount of Rs\. ([\d,.]+) crore", text)
    answer = None if not ma else dict(installs=int(ma.group(1).replace(",", "")),
                                      households=int(ma.group(2).replace(",", "")),
                                      subsidy_cr=float(ma.group(3).replace(",", "")))
    return dict(rows=rows, total=total, answer=answer, as_on=as_on)


def check_annexure(a: dict) -> list[str]:
    """Differences between the rows and the Total row / the answer text (empty list = all consistent)."""
    problems = []
    rows, tot = a["rows"], a["total"]
    for k in ("installs", "households"):
        s = sum(r[k] for r in rows)
        if s != tot[k]:
            problems.append(f"{k}: rows sum {s} != Total {tot[k]}")
        if a["answer"] and a["answer"][k] != tot[k]:
            problems.append(f"{k}: answer text {a['answer'][k]} != Total {tot[k]}")
    s = sum(r["subsidy_cr"] for r in rows)
    tol = 0.5 * 10 ** -tot["subsidy_decimals"] + 1e-9
    if abs(s - tot["subsidy_cr"]) > tol:
        problems.append(f"subsidy_cr: rows sum {s:.2f} != Total {tot['subsidy_cr']} (+-{tol:.2f})")
    if len({r["state_code"] for r in rows}) != 36:
        problems.append("annexure does not cover 36 distinct States/UTs")
    return problems


def verify_official() -> None:
    if not OFFICIAL_PDF.exists():
        print("downloading", OFFICIAL_URL)
        ic.download(OFFICIAL_URL, OFFICIAL_PDF)
    got = ic.sha256(OFFICIAL_PDF)
    if got != OFFICIAL_SHA256:
        sys.exit(f"HASH MISMATCH for {OFFICIAL_PDF}: {got} (expected {OFFICIAL_SHA256}). The source changed; review "
                 "before use.")
    if not Path(f"{OFFICIAL_PDF}.sha256").exists():
        ic.write_sha256(OFFICIAL_PDF)
    print("verified", OFFICIAL_PDF, got[:12])


def write_official() -> list[dict]:
    a = parse_annexure(OFFICIAL_PDF)
    problems = check_annexure(a)
    if problems:
        sys.exit("annexure does not add up: " + "; ".join(problems))
    ic.PROC.mkdir(parents=True, exist_ok=True)
    order = {c: i for i, c in enumerate(ic.STATE_CODES)}
    rows = sorted(a["rows"], key=lambda r: order[r["state_code"]])
    with open(OFFICIAL_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["state_code", "state", "installs", "households", "subsidy_cr", "as_on"])
        for r in rows:
            w.writerow([r["state_code"], r["state"], r["installs"], r["households"], f"{r['subsidy_cr']:.2f}",
                        a["as_on"]])
    t = a["total"]
    print(f"official annexure: 36 States/UTs as on {a['as_on']}, rows add up to the Total "
          f"({t['installs']:,} installs, {t['households']:,} households, {t['subsidy_cr']:,} crore) -> {OFFICIAL_CSV}")
    return rows


# ---------------------------------------------------------------- tracker pages
def table_rows(tb: str) -> list[list[str]]:
    """Cells of an HTML table as displayed text (tags become spaces, so '<span>1</span>Baleshwar' -> '1 Baleshwar')."""
    return [[re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
             for c in re.findall(r"<t[hd]\b.*?</t[hd]>", r, flags=re.S)]
            for r in re.findall(r"<tr\b.*?</tr>", tb, flags=re.S)]


def _table(s: str, cls: str) -> str | None:
    for t in re.findall(r"<table\b.*?</table>", s, flags=re.S):
        m = re.match(r'<table\b[^>]*class="([^"]*)"', t)
        if m and cls in m.group(1).split():
            return t
    return None


def _dmy(s: str) -> str:
    return datetime.strptime(s.strip(), "%d %b %Y").date().isoformat()


def parse_tracker_page(s: str) -> dict:
    """Headline figures, dates and the district and daily tables of one tracker state page (HTML text)."""
    m = re.search(r"Read\s+(\d{1,2} \w{3} \d{4})\s+from the national portal", s)
    if not m:
        raise ValueError("read date ('Read <d Mon yyyy> from the national portal') not found")
    out = {"as_on": _dmy(m.group(1))}
    m = re.search(r"Last updated:\s*(?:<[^>]+>\s*)*(\d{1,2} \w{3} \d{4})", s)
    out["last_updated"] = _dmy(m.group(1)) if m else None
    m = re.search(r'"dateModified":"(\d{4}-\d{2}-\d{2})"', s)
    out["date_modified"] = m.group(1) if m else None
    m = re.search(r'<link rel="canonical" href="([^"]+)"', s)
    out["url"] = m.group(1) if m else None
    kpis = dict(re.findall(r'<div class="db-kpi db-kpi-(\w+)"><dt>.*?</dt><dd><span class="db-kv">(.*?)</span>', s,
                           flags=re.S))
    need = ["applications", "installations", "households", "capacity", "subsidy"]
    if not all(k in kpis for k in need):
        raise ValueError(f"key figures missing: {sorted(set(need) - set(kpis))}")
    kpis = {k: html.unescape(v) for k, v in kpis.items()}
    out["headline"] = dict(applications=to_int(kpis["applications"]), installs=to_int(kpis["installations"]),
                           households=to_int(kpis["households"]), capacity_mw=capacity_mw(kpis["capacity"]),
                           subsidy_cr=rupees_cr(kpis["subsidy"]))
    out["headline_text"] = {k: kpis[k] for k in need}
    t = _table(s, "db-dist")
    out["districts"] = table_rows(t) if t else None
    if out["districts"] is not None and out["districts"][0] != DISTRICT_HEADER:
        raise ValueError(f"unexpected district header {out['districts'][0]}")
    m = re.search(r"(\d+) of (\d+) districts with applications", s)
    out["districts_with_applications"] = (int(m.group(1)), int(m.group(2))) if m else None
    out["single_district"] = bool(re.search(r"is recorded on the portal as a single district", s))
    t = _table(s, "db-hist")
    if t is None:
        raise ValueError("daily table (db-hist) not found")
    out["daily"] = table_rows(t)
    if out["daily"][0] != DAILY_HEADER:
        raise ValueError(f"unexpected daily header {out['daily'][0]}")
    return out


def district_records(rows: list[list[str]]) -> list[dict]:
    """Parsed district rows of a state page table (header row first). Rank and name come from the first cell."""
    out = []
    for r in rows[1:]:
        m = re.match(r"(\d+)\s+(.*)$", r[0])
        if not m:
            raise ValueError(f"district cell without rank: {r[0]!r}")
        out.append(dict(rank=int(m.group(1)), name=m.group(2).strip(), installs=to_int(r[1]),
                        applications=to_int(r[2]), built_pct=num(r[3]), capacity_mw=capacity_mw(r[4]),
                        avg_system_kw=num(r[5]), subsidy_cr=rupees_cr(r[6]), added_7d=to_int(r[7]),
                        capacity_text=r[4], subsidy_text=r[6]))
    return out


def daily_dates(labels: list[str], last: str) -> list[str]:
    """ISO dates for the 'd Mon' labels of a daily table that runs newest first and ends (top row) on or before `last`
    (the page's read date): the year steps back each time the month number goes up while reading down the table."""
    year, prev, out = int(last[:4]), None, []
    for lab in labels:
        d, mon = lab.split()
        mo = MONTHS[mon[:3]]
        if prev is not None and mo > prev:
            year -= 1
        prev = mo
        out.append(date(year, mo, int(d)).isoformat())
    if out and out[0] > last:
        raise ValueError(f"daily table starts after the read date: {out[0]} > {last}")
    return out


def parse_compare_districts(s: str) -> dict:
    """The JSON embedded in the compare-districts page: read date and one record per district (all States/UTs)."""
    m = re.search(r'<script type="application/json" id="cdx-data">(.*?)</script>', s, flags=re.S)
    if not m:
        raise ValueError("compare-districts data (cdx-data) not found")
    j = json.loads(m.group(1))
    st = j["st"]
    recs = []
    for r in j["d"]:
        recs.append(dict(state_slug=st[r[0]][0], district_slug=r[1], name=r[2], portal_name=r[3] or "",
                         installs=r[4], applications=r[5], households=r[6], capacity_kw=r[7], subsidy_inr=r[8],
                         added_7d=r[9], added_30d=r[10], rank=r[11]))
    return dict(as_on=j["date"], whole=j.get("whole", []), districts=recs)


def compare_index(recs: list[dict], slug: str) -> dict:
    """compare-districts records of one state keyed by the names a state page may use: the display name and the
    portal's own spelling (e.g. Delhi pages print the portal name 'North West' for 'North West Delhi'); case is ignored."""
    out = {}
    for r in recs:
        if r["state_slug"] == slug:
            out[r["name"].casefold()] = r
            if r["portal_name"]:
                out.setdefault(r["portal_name"].casefold(), r)
    return out


def check_compare_fields(recs: list[dict], pages: dict) -> None:
    """The field order of the embedded JSON is not documented: confirm it on the state pages before using it
    (installs and applications of every district must agree with the state-page tables)."""
    n = 0
    for slug, p in pages.items():
        if not p["districts"]:
            continue
        by = compare_index(recs, slug)
        for d in district_records(p["districts"]):
            c = by.get(d["name"].casefold())
            if c is None:
                continue
            n += 1
            if (c["installs"], c["applications"]) != (d["installs"], d["applications"]):
                raise ValueError(f"compare-districts fields do not match the state page: {slug} {d['name']}")
    if n == 0:
        raise ValueError("no district of the selected state pages found in the compare-districts data")


def latest_snapshot(slug: str, snapshot: str | None) -> Path | None:
    if snapshot:
        p = SNAP_DIR / f"solentra_{slug}_{snapshot}.html"
        return p if p.exists() else None
    snaps = sorted(glob.glob(str(SNAP_DIR / f"solentra_{slug}_????-??-??.html")))
    return Path(snaps[-1]) if snaps else None


def snap_date(path: Path) -> str:
    return re.search(r"_(\d{4}-\d{2}-\d{2})\.html$", str(path)).group(1)


def record_snapshot(path: Path, url: str) -> str:
    """.sha256 note and a manifest entry for a snapshot saved earlier (by --refresh-tracker or by hand: then ETag and
    Last-Modified are unknown and the access date is the date in the file name)."""
    digest = write_sha256_note(path, url)
    m = ic.load_manifest(SNAP_DIR).get(path.name)
    if not m or m.get("sha256") != digest:
        ic.update_manifest(SNAP_DIR, path.name, dict(url=url, bytes=path.stat().st_size, sha256=digest,
                                                     accessed=snap_date(path), etag=None, last_modified=None,
                                                     note="saved outside this script; recorded when first parsed"))
    return digest


def write_sha256_note(path: Path, url: str) -> str:
    digest = ic.sha256(path)
    Path(f"{path}.sha256").write_text(
        f"{digest}  {path.name}\n"
        f"# SHA-256 of the third-party tracker page saved on {snap_date(path)} ({url}).\n"
        "# The page itself is not redistributed (no licence stated; it carries the publisher's branding and contact "
        "details).\n")
    return digest


def refresh_tracker(slugs: list[str]) -> None:
    """Save today's pages as new dated snapshots (one request at a time, retries with backoff)."""
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    day = ic.today()
    for slug in slugs:
        url = f"{TRACKER_BASE}{slug}.html"
        path = SNAP_DIR / f"solentra_{slug}_{day}.html"
        if path.exists():  # a snapshot is evidence: never overwrite one
            print("kept", path, "(already saved today)")
            continue
        for i in range(5):
            try:
                r = requests.get(url, headers=ic.UA, timeout=60)
                r.raise_for_status()
                break
            except requests.RequestException as e:
                if i == 4:
                    raise
                print(f"  retry {i + 1} {url}: {e}", flush=True)
                time.sleep(5 * 2 ** i)
        path.write_bytes(r.content)
        digest = write_sha256_note(path, url)
        ic.update_manifest(SNAP_DIR, path.name, dict(url=url, bytes=len(r.content), sha256=digest, accessed=day,
                                                     etag=r.headers.get("ETag"),
                                                     last_modified=r.headers.get("Last-Modified")))
        print("saved", path, digest[:12], flush=True)
        time.sleep(1.0)


def write_csv(path: Path, rows: list[list]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def state_checks(code: str, p: dict, compare: dict | None) -> dict:
    """Per-state record: headline, read date, and the district-sum and compare-districts checks."""
    h = p["headline"]
    rec = dict(state_code=code, state=ic.STATE_NAME[code], slug=ic.STATE_SLUG[code], url=p["url"], as_on=p["as_on"],
               last_updated=p["last_updated"], **{f"head_{k}": v for k, v in h.items()},
               n_districts=None, sum_installs=None, sum_applications=None, sum_capacity_mw=None, sum_subsidy_cr=None,
               diff_installs=None, diff_applications=None, diff_capacity_mw=None, diff_subsidy_cr=None,
               capacity_tol_mw=None, subsidy_tol_cr=None, compare_rows=None, compare_mismatches=None, status="ok")
    notes = []
    if p["districts"] is None:
        rec["n_districts"] = 1 if p["single_district"] else 0
        if not p["single_district"]:
            notes.append("no district table")
        if compare:
            c = [r for r in compare["districts"] if r["state_slug"] == rec["slug"]]
            rec["compare_rows"] = len(c)
            if len(c) == 1 and (c[0]["installs"], c[0]["applications"]) != (h["installs"], h["applications"]):
                notes.append("compare-districts row differs from the headline")
        rec["status"] = "; ".join(notes) or "ok (single district: state level only)"
        return rec
    recs = district_records(p["districts"])
    rec["n_districts"] = len(recs)
    rec["sum_installs"] = sum(r["installs"] for r in recs)
    rec["sum_applications"] = sum(r["applications"] for r in recs)
    rec["sum_capacity_mw"] = round(sum(r["capacity_mw"] for r in recs), 4)
    rec["sum_subsidy_cr"] = round(sum(r["subsidy_cr"] for r in recs), 4)
    rec["diff_installs"] = rec["sum_installs"] - h["installs"]
    rec["diff_applications"] = rec["sum_applications"] - h["applications"]
    rec["diff_capacity_mw"] = round(rec["sum_capacity_mw"] - h["capacity_mw"], 4)
    rec["diff_subsidy_cr"] = round(rec["sum_subsidy_cr"] - h["subsidy_cr"], 4)
    # tolerance: the rounding of every district figure plus that of the headline, in the figure's own unit
    cap_unit = lambda t: KW_PER_UNIT[re.search(r"\b(kW|MW|GW)\b", t).group(1)] / 1e3  # noqa: E731
    sub_unit = lambda t: rupees_cr(re.sub(r"[\d.,]+", "1", t, count=1))  # noqa: E731
    rec["capacity_tol_mw"] = round(sum(rounding_halfstep(r["capacity_text"]) * cap_unit(r["capacity_text"])
                                       for r in recs) + rounding_halfstep(p["headline_text"]["capacity"])
                                   * cap_unit(p["headline_text"]["capacity"]), 4)
    rec["subsidy_tol_cr"] = round(sum(rounding_halfstep(r["subsidy_text"]) * sub_unit(r["subsidy_text"]) for r in recs)
                                  + rounding_halfstep(p["headline_text"]["subsidy"])
                                  * sub_unit(p["headline_text"]["subsidy"]), 4)
    if rec["diff_installs"]:
        notes.append(f"installs differ by {rec['diff_installs']:+d}")
    if rec["diff_applications"]:
        notes.append(f"applications differ by {rec['diff_applications']:+d}")
    if abs(rec["diff_capacity_mw"]) > rec["capacity_tol_mw"]:
        notes.append(f"capacity differs by {rec['diff_capacity_mw']:+.2f} MW (rounding allows {rec['capacity_tol_mw']})")
    if abs(rec["diff_subsidy_cr"]) > rec["subsidy_tol_cr"]:
        notes.append(f"subsidy differs by {rec['diff_subsidy_cr']:+.2f} Cr (rounding allows {rec['subsidy_tol_cr']})")
    if p["districts_with_applications"] and p["districts_with_applications"][1] != len(recs):
        notes.append(f"page says {p['districts_with_applications'][1]} districts, table has {len(recs)}")
    if compare:
        c = compare_index(compare["districts"], rec["slug"])
        rec["compare_rows"] = sum(1 for r in compare["districts"] if r["state_slug"] == rec["slug"])
        bad = []
        for r in recs:
            x = c.get(r["name"].casefold())
            if x is None:
                bad.append(f"{r['name']} not in compare-districts")
                continue
            if (x["installs"], x["applications"], x["added_7d"]) != (r["installs"], r["applications"], r["added_7d"]):
                bad.append(f"{r['name']} counts differ")
            if abs(x["capacity_kw"] / 1e3 - r["capacity_mw"]) > rounding_halfstep(r["capacity_text"]) * \
                    cap_unit(r["capacity_text"]) + 1e-9:
                bad.append(f"{r['name']} capacity {x['capacity_kw']} kW vs {r['capacity_text']}")
            if abs(x["subsidy_inr"] / 1e7 - r["subsidy_cr"]) > rounding_halfstep(r["subsidy_text"]) * \
                    sub_unit(r["subsidy_text"]) + 1e-9:
                bad.append(f"{r['name']} subsidy {x['subsidy_inr']} INR vs {r['subsidy_text']}")
        if rec["compare_rows"] != len(recs):
            bad.append(f"compare-districts has {rec['compare_rows']} districts, page {len(recs)}")
        rec["compare_mismatches"] = len(bad)
        if bad:
            notes.append("compare-districts: " + ", ".join(bad[:5]) + (" ..." if len(bad) > 5 else ""))
    rec["status"] = "; ".join(notes) or "ok"
    return rec


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--states", default=",".join(ic.STATE_CODES), help="ISO codes, comma separated (default: all 36)")
    ap.add_argument("--refresh-tracker", action="store_true", help="save today's tracker pages as new snapshots first")
    ap.add_argument("--snapshot", help="parse this snapshot date (YYYY-MM-DD) instead of the latest")
    a = ap.parse_args(argv)
    codes = [c.strip().upper() for c in a.states.split(",") if c.strip()]
    unknown = sorted(set(codes) - set(ic.STATE_CODES))
    if unknown:
        sys.exit(f"unknown state codes: {unknown}")

    verify_official()
    write_official()

    if a.refresh_tracker:
        refresh_tracker([ic.STATE_SLUG[c] for c in codes] + COMPARE_PAGES)

    compare = None
    cpath = latest_snapshot("compare-districts", a.snapshot)
    if cpath:
        compare = parse_compare_districts(cpath.read_text(encoding="utf-8"))
        cdate = snap_date(cpath)
        record_snapshot(cpath, f"{TRACKER_BASE}compare-districts.html")
        write_csv(SNAP_DIR / f"solentra_compare-districts_{cdate}_raw.csv",
                  [COMPARE_COLUMNS] + [[r[k] for k in COMPARE_COLUMNS] for r in compare["districts"]])
        print(f"compare-districts {cdate} (read {compare['as_on']}): {len(compare['districts'])} districts")
    spath = latest_snapshot("compare-states", a.snapshot)
    if spath:
        record_snapshot(spath, f"{TRACKER_BASE}compare-states.html")

    pages, recs = {}, []
    for code in codes:
        slug = ic.STATE_SLUG[code]
        path = latest_snapshot(slug, a.snapshot)
        if path is None:
            print(f"{code}: no tracker snapshot for {slug}; run with --refresh-tracker")
            continue
        d = snap_date(path)
        p = parse_tracker_page(path.read_text(encoding="utf-8"))
        pages[slug] = p
        record_snapshot(path, p["url"] or f"{TRACKER_BASE}{slug}.html")
        if p["districts"] is not None:
            write_csv(SNAP_DIR / f"solentra_{slug}_districts_{d}_raw.csv", p["districts"])
        write_csv(SNAP_DIR / f"solentra_{slug}_daily_{d}_raw.csv", p["daily"])
        daily_dates([r[0] for r in p["daily"][1:]], p["as_on"])  # check the dates resolve
        r = state_checks(code, p, compare if compare and compare["as_on"] == p["as_on"] else None)
        r.update(snapshot=d, html_sha256=ic.sha256(path), last_updated=p["last_updated"])
        recs.append(r)
        print(f"{code} {slug}: read {p['as_on']}, {r['n_districts']} districts, {r['head_installs']:,} installs; "
              f"{r['status']}")
    if compare:
        check_compare_fields(compare["districts"], pages)
    if recs:
        ic.PROC.mkdir(parents=True, exist_ok=True)
        cols = list(recs[0].keys())
        old = []
        if TRACKER_STATES_CSV.exists():  # keep the states not run this time
            with open(TRACKER_STATES_CSV, encoding="utf-8") as f:
                old = [r for r in csv.DictReader(f) if r["state_code"] not in {x["state_code"] for x in recs}]
        order = {c: i for i, c in enumerate(ic.STATE_CODES)}
        allr = sorted(old + recs, key=lambda r: order[r["state_code"]])
        with open(TRACKER_STATES_CSV, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(allr)
        print(f"tracker states -> {TRACKER_STATES_CSV} ({len(allr)} rows; "
              f"{sum(1 for r in recs if str(r['status']).startswith('ok'))}/{len(recs)} ok this run)")


if __name__ == "__main__":
    main()
