"""NASA POWER climatology (annual and July GHI, annual 2 m temperature) at a representative point inside each district.

One request per district to the POWER Climatology API (community RE, parameters ALLSKY_SFC_SW_DWN and T2M, the same
call as the earlier single-state run), at shapely's representative_point() of the district polygon in
data/processed/districts.parquet (a point guaranteed inside the polygon). The raw JSON is saved as
data/raw/nasa_power/lgd_<LGD code>.json (or osm_<relation id>.json for a district without an LGD code) with a .sha256
file; data/raw/nasa_power/manifest.json records URL, bytes, SHA-256 and access date per file. A file whose manifest
URL matches the current point is reused, so the script resumes after an interruption and re-fetches only districts
whose point moved. At most one request per second; HTTP 429 / 5xx are retried with exponential backoff.

Writes data/processed/nasa_power_districts.csv: district, state, lon, lat, ghi_kwh_m2_day, ghi_monsoon_jul, t2m_c,
source, api, range, raw_file (rows of the states run replace those already in the file).

Run: python src/fetch_nasa_power.py [--states OD,GA,DL,LA]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import india_common as ic  # noqa: E402

OUT = ic.RAW / "nasa_power"
CSV = ic.PROC / "nasa_power_districts.csv"
API = "https://power.larc.nasa.gov/api/temporal/climatology/point"
PARAMS = "ALLSKY_SFC_SW_DWN,T2M"
MIN_INTERVAL_S = 1.0  # at most one request per second
COLUMNS = ["district", "state", "lon", "lat", "ghi_kwh_m2_day", "ghi_monsoon_jul", "t2m_c", "source", "api", "range",
           "raw_file"]


def request_url(lon: float, lat: float) -> str:
    return f"{API}?parameters={PARAMS}&community=RE&longitude={lon:.4f}&latitude={lat:.4f}&format=JSON"


def raw_name(lgd, osm_id) -> str:
    """File name from the LGD code, or the OSM relation id when the district has no LGD code (never the display name)."""
    lgd = str(lgd or "").strip()
    return f"lgd_{lgd}.json" if lgd and lgd.lower() != "nan" else f"osm_{int(osm_id)}.json"


def parse(j: dict) -> dict:
    """The model's fields from one POWER climatology response; fill values (-999) are refused."""
    pr = j["properties"]["parameter"]
    fill = j["header"].get("fill_value", -999.0)
    out = dict(ghi_kwh_m2_day=pr["ALLSKY_SFC_SW_DWN"]["ANN"], ghi_monsoon_jul=pr["ALLSKY_SFC_SW_DWN"]["JUL"],
               t2m_c=pr["T2M"]["ANN"], source=j["header"]["title"], api=j["header"]["api"]["version"],
               range=j["header"].get("range"))
    for k in ("ghi_kwh_m2_day", "ghi_monsoon_jul", "t2m_c"):
        if out[k] is None or out[k] == fill:
            raise ValueError(f"fill value for {k}")
    return out


class Client:
    def __init__(self):
        self.last = 0.0
        self.s = requests.Session()
        self.s.headers.update(ic.UA)

    def get(self, url: str, tries: int = 6) -> requests.Response:
        for i in range(tries):
            wait = MIN_INTERVAL_S - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            try:
                r = self.s.get(url, timeout=90)
                if r.status_code == 429 or r.status_code >= 500:
                    raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
                r.raise_for_status()
                r.json()
                return r
            except (requests.RequestException, ValueError) as e:
                if i == tries - 1:
                    raise
                ra = getattr(getattr(e, "response", None), "headers", {}).get("Retry-After")
                back = max(float(ra) if ra and str(ra).isdigit() else 0, 5 * 2 ** i)
                print(f"  retry {i + 1}/{tries} in {back:.0f}s: {e}", flush=True)
                time.sleep(back)
        raise RuntimeError("unreachable")


def load(codes: list[str]):
    import geopandas as gpd
    if not ic.DISTRICTS.exists():
        raise SystemExit(f"{ic.DISTRICTS} not found: run python src/build_boundaries.py first")
    cols = ["district", "state", "state_code", "lgd", "osm_id", "geometry"]
    try:
        d = gpd.read_parquet(ic.DISTRICTS, columns=cols, filters=[("state_code", "in", codes)])
    except TypeError:
        d = gpd.read_parquet(ic.DISTRICTS, columns=cols)
    d = d[d["state_code"].isin(codes)].to_crs(4326)
    return d.sort_values(["state_code", "district"]).reset_index(drop=True)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--states", default=",".join(ic.STATE_CODES), help="ISO codes, comma separated (default: all 36)")
    a = ap.parse_args(argv)
    codes = [c.strip().upper() for c in a.states.split(",") if c.strip()]
    unknown = sorted(set(codes) - set(ic.STATE_CODES))
    if unknown:
        sys.exit(f"unknown state codes: {unknown}")
    d = load(codes)
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = ic.load_manifest(OUT)
    client = Client()
    rows, fetched = [], 0
    names = [raw_name(r.lgd, r.osm_id) for r in d.itertuples()]
    if len(set(names)) != len(names):
        raise SystemExit("two districts would share a raw file name (LGD codes repeat)")
    for i, (r, name) in enumerate(zip(d.itertuples(), names)):
        p = r.geometry.representative_point()
        lon, lat = round(p.x, 4), round(p.y, 4)
        url = request_url(lon, lat)
        path = OUT / name
        m = manifest.get(name)
        if not (path.exists() and m and m.get("url") == url and ic.sha256(path) == m.get("sha256")):
            resp = client.get(url)
            path.write_bytes(resp.content)
            digest = ic.write_sha256(path)
            ic.update_manifest(OUT, name, dict(url=url, bytes=len(resp.content), sha256=digest, accessed=ic.today(),
                                               district=r.district, state=r.state, osm_id=int(r.osm_id),
                                               lgd=str(r.lgd or ""),
                                               api_version=resp.headers.get("x-app-version")))
            manifest = ic.load_manifest(OUT)
            fetched += 1
            if fetched % 50 == 0:
                print(f"  {fetched} fetched ({i + 1}/{len(d)})", flush=True)
        j = json.loads(path.read_text())
        rows.append(dict(district=r.district, state=r.state, lon=lon, lat=lat, **parse(j), raw_file=str(path)))
    new = pd.DataFrame(rows, columns=COLUMNS)
    if CSV.exists():
        old = pd.read_csv(CSV)
        new = pd.concat([old[~old["state"].isin(new["state"].unique().tolist() +
                                                [ic.STATE_NAME[c] for c in codes])], new], ignore_index=True)
    order = {ic.STATE_NAME[c]: k for k, c in enumerate(ic.STATE_CODES)}
    new = new.assign(_o=new["state"].map(order)).sort_values(["_o", "district"]).drop(columns="_o")
    ic.PROC.mkdir(parents=True, exist_ok=True)
    new[COLUMNS].to_csv(CSV, index=False)
    print(f"NASA POWER: {len(rows)} districts in {','.join(codes) if len(codes) < 36 else 'all 36 States/UTs'} "
          f"({fetched} fetched, {len(rows) - fetched} reused) -> {CSV} ({len(new)} rows)")


if __name__ == "__main__":
    main()
