"""Browser check of the India Solar Map website (site/), on whatever site/data holds (the pilot or all of India).

    python tools/check_site.py SCREENSHOT_DIR

Serves site/ on a free local port, drives it with Playwright (Chromium) and checks every flow of the page: the national
view (nothing dense drawn, the zoom hints on the layer toggles), district hover with the national and state ranks, a
district the tracker counts together with others, a district the tracker does not list (from the data if there is one,
otherwise a test fixture that changes districts.json in the test browser only), mapped solar drawn from the solar files of
the tiles in view (and never from their heavy files), cities and towns, substations, click (coordinates), double-click (whole district), both circle analyses, the hidden-roof
workflow (its CSV checked by app/model.py), the custom solar area tool, the India panel and a state drill-down, place search,
Review mode (plant correction and sample labelling, their CSVs checked by the project's own Python readers), one panel at a
time, theme, a phone-sized screen and console errors. It uses a point in Odisha, Goa and Delhi when those states are in the
data. Screenshots go to SCREENSHOT_DIR. It also measures the first paint, the bytes loaded before it (and checks that they
are exactly src/build_site.py START_FILES, the set tests/test_site_parity.py keeps in budget), the bytes fetched to draw
mapped solar at zoom 11 in Delhi, Bengaluru and Jaipur (with the bytes of the same tiles' heavy files, which it must not
fetch) and the time of a 25 km circle in Delhi, and prints them. Every helper that moves the map
stops a running flight (flyTo) first, so a slow animation from an earlier step cannot move the map under a later one.

Map tiles come from the internet; a missing base-map tile does not fail the check, a JavaScript error does.
Exits non-zero on any failure.
"""
from __future__ import annotations

import functools
import http.server
import json
import re
import statistics
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
DATA = SITE / "data"
sys.path.insert(0, str(ROOT / "src"))
import build_site  # noqa: E402
import solar_positions as sp  # noqa: E402
import validation_common as vc  # noqa: E402

sys.path.insert(0, str(ROOT / "app"))
import model  # noqa: E402

REPO_URL = "https://github.com/akshatrajsingh0723-ui/Odisha-Solar-"   # = site/js/app.js REPO_URL
# Points used when their state is in the data (lat, lon).
CUTTACK = (20.4625, 85.883)            # Odisha: a city spot for the click and both analyses
ODISHA_DBL = (20.9, 84.9)              # Odisha: open district ground for a double-click
BHUBANESWAR = (20.2603, 85.8395)       # Odisha: a city to hover
JHARSUGUDA = (21.70, 83.96)            # Odisha: open land that passes the default screening within 15 km
PANAJI = (15.4909, 73.8278)            # Goa
MARGAO = (15.2832, 73.9862)            # Goa: the district the tracker counts with Kushavati
NEW_DELHI = (28.6139, 77.2090)         # Delhi: the 25 km circle that is timed
BENGALURU = (12.9716, 77.5946)         # Karnataka
JAIPUR = (26.9124, 75.7873)            # Rajasthan
# where the bytes fetched to draw mapped solar at zoom 11 are measured (city, state code, point), when the state is in the data
SOLAR_Z11 = (("Delhi", "DL", NEW_DELHI), ("Bengaluru", "KA", BENGALURU), ("Jaipur", "RJ", JAIPUR))
OUTSIDE_INDIA = (30.0, 70.0)           # Pakistan: dimmed, outside every district of any build
GAP_MARGIN_DEG = 0.01                  # a point of India outside the data keeps about 1 km from every district
STOP_WAIT_MS = 1000                    # longest wait for map.stop()'s zoom snap (Leaflet animates a zoom in 250 ms)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # keep the check's output readable
        pass


def serve() -> tuple[http.server.ThreadingHTTPServer, int]:
    handler = functools.partial(_Quiet, directory=str(SITE))
    # threaded, like `python -m http.server` and GitHub Pages: the page fetches several files at once
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def load(name: str):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def outside_data_point() -> tuple[float, float] | None:
    """A point of India's outline (india.geojson) that no district of the data covers (None if there is none): inside the
    largest such piece, at least GAP_MARGIN_DEG from every district. For all of India that is land the OpenStreetMap
    districts of Jammu and Kashmir and Ladakh do not cover; for a build of some states, another state."""
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from shapely.validation import make_valid
    india = unary_union([make_valid(shape(f["geometry"])) for f in load("india.geojson")["features"]])
    dist = unary_union([make_valid(shape(f["geometry"])) for f in load("districts.geojson")["features"]])
    gap = india.difference(dist.buffer(GAP_MARGIN_DEG))
    parts = [g for g in getattr(gap, "geoms", [gap]) if g.geom_type == "Polygon" and not g.is_empty]
    if not parts:
        return None
    pt = max(parts, key=lambda g: g.area).representative_point()
    return round(pt.y, 5), round(pt.x, 5)


def fmt_in(x: float, d: int = 0) -> str:
    """A number as the page prints it (Intl en-IN: 1,43,890)."""
    neg, x = x < 0, abs(x)
    s = f"{x:.{d}f}" if d else str(int(round(x)))
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    frac = frac.rstrip("0")
    return ("-" if neg else "") + whole + (f".{frac}" if frac else "")


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    meta, states, dist = load("meta.json"), load("states.json"), load("districts.json")
    D = {r[0]: dict(zip(dist["cols"], r)) for r in dist["rows"]}
    codes = {s["code"] for s in meta["states"]}
    srv, port = serve()
    origin = f"http://127.0.0.1:{port}"
    errors: list[str] = []
    fails: list[str] = []
    perf: dict = {}

    def check(cond: bool, what: str) -> None:
        print(("ok   " if cond else "FAIL ") + what)
        if not cond:
            fails.append(what)

    def skip(what: str) -> None:
        print("skip " + what)

    def on_console(m, where=""):
        # base-map tiles come from the internet: their load errors are not the page's
        url = (m.location or {}).get("url", "")
        if m.type == "error" and (not url or urlparse(url).netloc == f"127.0.0.1:{port}"):
            errors.append(f"{where}console.{m.type}: {m.text} ({url})")

    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", on_console)
        fetched: list[str] = []          # every data file the main page requests, in order (path under site/data/)
        page.on("request", lambda r: fetched.append(urlparse(r.url).path.removeprefix("/data/"))
                if urlparse(r.url).path.startswith("/data/") else None)
        page.goto(f"{origin}/index.html")
        page.wait_for_selector("#loader.done", timeout=60000)

        J = "window.__solarMap"

        def ev(js: str, arg=None):
            return page.evaluate(js, arg)

        def idle(pg=None, ms: int = 250):
            pg = pg or page
            pg.wait_for_timeout(ms)
            pg.wait_for_function("document.getElementById('busy').hidden", timeout=60000)
            pg.wait_for_timeout(100)

        # Every helper that moves the map stops a running flight first (a search result, a state, an analysis or its tab
        # switch fly for about a second), or the flight would carry the map on after the jump. Leaflet's map.stop() does not
        # just halt: it snaps the zoom it stopped at to the zoom grid with an ANIMATED zoom, and when that animation ends
        # Leaflet moves the map to the animation's target, the place the flight was. So the helpers wait for stop()'s own
        # moveend (at once when there is nothing to snap, after the snap otherwise; STOP_WAIT_MS at most) and only then
        # jump, and they check that the map stayed there (zoom, and the point sent to in view). stop() ends a flight with a
        # moveend, so what the page does at the end of a flight (a search result drops its pin) can still happen: a step
        # that clicks the map closes popups first (no_popup).
        stop_flight = (f"await new Promise((done) => {{ const m = {J}.map; m.once('moveend', done); m.stop(); "
                       f"setTimeout(() => {{ m.off('moveend', done); done(); }}, {STOP_WAIT_MS}); }});")

        def at_view(pg, lat=None, lon=None) -> list:
            """[centre lat, centre lon, zoom, is (lat, lon) in view]."""
            return pg.evaluate(f"""([a, o]) => {{ const m = {J}.map, c = m.getCenter();
                return [c.lat, c.lng, m.getZoom(), a === null || m.getBounds().contains([a, o])]; }}""", [lat, lon])

        def set_view(lat, lon, z, pg=None):
            pg = pg or page
            pg.evaluate(f"async ([a, o, z]) => {{ {stop_flight} {J}.map.setView([a, o], z, {{animate: false}}); }}", [lat, lon, z])
            idle(pg)
            # the steps click at the point they sent the map to: it must be in view at that zoom (the centre itself may move
            # a little: maxBounds keeps a wide view inside India's box, and Leaflet's centre is rounded to whole pixels)
            a, o, zz, inview = at_view(pg, lat, lon)
            if zz != z or not inview:
                check(False, f"the map stays where it was sent ({lat}, {lon} in view at zoom {z}; the centre is {a:.5f}, {o:.5f} at zoom {zz})")

        def set_zoom(z, pg=None):
            pg = pg or page
            pg.evaluate(f"async (z) => {{ {stop_flight} {J}.map.setZoom(z, {{animate: false}}); }}", z)
            pg.wait_for_timeout(300)
            if at_view(pg)[2] != z:
                check(False, f"the map stays at zoom {z} (it is at zoom {at_view(pg)[2]})")

        def no_popup(pg=None):
            """Close any open popup and wait until it has left the page: Leaflet fades a popup out and removes it 200 ms later,
            and until then it still takes clicks (a map click there would press a button of the old popup)."""
            pg = pg or page
            pg.evaluate(f"void {J}.map.closePopup()")
            pg.wait_for_function("!document.querySelector('.leaflet-popup')", timeout=5000)

        def pin_text(timeout=5000, pg=None) -> str:
            """The pin popup's place line after a map click (waits for it: the click waits CLICK_DELAY, then the popup opens),
            or what was under the click instead."""
            pg = pg or page
            try:
                pg.wait_for_selector(".pick .pc", timeout=timeout)
                return pg.locator(".pick .pc").inner_text()
            except Exception:  # noqa: BLE001  (no pin: report the toast instead)
                return f"no pin; toast {pg.locator('#toast').inner_text()!r}"

        def to_px(lat, lon, pg=None):
            return (pg or page).evaluate(f"([a, o]) => {{ const q = {J}.map.latLngToContainerPoint([a, o]); return [q.x, q.y]; }}", [lat, lon])

        def tooltip_text(pg=None) -> str:
            t = (pg or page).locator(".leaflet-tooltip")
            return t.last.inner_text() if t.count() else ""

        def district_point(key: str, zoom: float, pg=None):
            """A point inside the district where the map shows the district itself (no marker on top), at this zoom."""
            pg = pg or page
            cands = pg.evaluate("""async (key) => {
                const A = await import('/js/analysis.js'), S = window.__solarMap.store(), b = S.district(key).bbox, out = [];
                const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
                for (let i = 1; i < 12; i++) for (let j = 1; j < 12; j++) {
                  const lat = b[1] + (b[3] - b[1]) * i / 12, lon = b[0] + (b[2] - b[0]) * j / 12;
                  if (A.locateDistrict(S.geojson, lat, lon) === key) out.push([Math.hypot(lat - cy, lon - cx), lat, lon]);
                }
                return out.sort((p, q) => p[0] - q[0]).map((r) => [r[1], r[2]]); }""", key)
            for lat, lon in cands[:25]:
                set_view(lat, lon, zoom, pg)
                x, y = to_px(lat, lon, pg)
                if pg.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y); return !!(e && e.closest('.leaflet-districts-pane')); }", [x, y]):
                    return lat, lon
            return None

        # ------------------------------------------------------------ start: light files only, nothing dense drawn
        perf["first_paint_ms"] = ev(f"{J}.perf.firstPaintMs")
        res = ev("performance.getEntriesByType('resource').map((r) => ({name: r.name, start: r.startTime, end: r.responseEnd, size: r.encodedBodySize, transfer: r.transferSize}))")
        own = [r for r in res if r["name"].startswith(origin)]
        at_start = [r for r in own if r["start"] <= perf["first_paint_ms"]]
        data_start = [r for r in at_start if "/data/" in r["name"]]
        perf["start_files"] = {urlparse(r["name"]).path.removeprefix("/data/"): r["size"] for r in data_start}
        perf["start_data_bytes"] = sum(r["size"] for r in data_start)
        perf["start_all_bytes"] = sum(r["size"] for r in at_start)
        idle(ms=1500)
        page.screenshot(path=str(out / "01_start.png"))
        check(page.title() == "India Solar Map" and "India" in page.locator(".brand").inner_text(), "title and brand say India Solar Map")
        heavy = [f for f in perf["start_files"] if f.startswith(("tiles/", "places/")) and f != "tiles/index.json"
                 or f in ("subs.json", "solar_points.json", "review.json", "cities.json")]
        check(not heavy, f"nothing heavy loads at start ({sorted(perf['start_files'])})")
        check(sorted(perf["start_files"]) == sorted(build_site.START_FILES),
              f"the data loaded before the first paint is exactly build_site.START_FILES, the budgeted set ({sorted(perf['start_files'])})")
        budget = build_site.sizes(DATA)
        perf["start_budget_bytes"], perf["start_budget_gzip_bytes"] = budget["initial_bytes"], budget["initial_gzip_bytes"]
        check(page.locator("#sheet").is_hidden(), "nothing open at start (sheet hidden)")
        z0 = ev(f"{J}.map.getZoom()")
        check(4 <= z0 <= 6 and ev(f"{J}.map.getMinZoom()") == 4, f"the map fits India (zoom {z0}, min zoom 4)")
        b0 = ev(f"(() => {{ const b = {J}.map.getBounds(); return [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()]; }})()")
        check(b0[0] <= 8.1 and b0[2] >= 35.5 and b0[1] <= 68.5 and b0[3] >= 97, f"India is in view at start ({[round(v, 1) for v in b0]})")
        n_feat = ev(f"(() => {{ let n = 0; {J}.districtLayer().eachLayer(() => n++); return n; }})()")
        check(n_feat == len(meta["districts"]), f"district layer drawn: {n_feat} districts")
        check(page.locator(".outside-mask").count() == 1, "outside India dimmed by one mask (india.geojson)")
        check(page.locator(".solar-dot").count() == 0 and page.locator(".plant-ic").count() == 0 and ev(f"{J}.view.solar && {J}.view.solar.mode") is None,
              "no mapped solar drawn at national zoom")
        check(ev(f"{J}.store().loadedTiles().length") == 0, "no tile is loaded at national zoom")
        # tiles can be held back in this test page to see the loading states (a wrapper around fetch; 0 = no delay)
        ev("""(() => { window.__delayTiles = 0; const f = window.fetch.bind(window);
            window.fetch = (u, o) => (String(u).includes('/tiles/') && window.__delayTiles
              ? new Promise((r) => setTimeout(r, window.__delayTiles)).then(() => f(u, o)) : f(u, o)); })()""")
        page.locator("#t-layers").click()
        page.wait_for_timeout(300)
        zh = {k: page.locator(f"#zh-{k}").inner_text() if page.locator(f"#zh-{k}").is_visible() else "" for k in ("solar", "cities", "subs")}
        check(all("Zoom in" in v for v in zh.values()), f"the layer toggles say they need zoom ({zh})")
        page.locator("#l-subs").check(force=True)
        idle()
        check(page.locator(".sub-dot").count() == 0, "substations are not drawn at national zoom even when switched on")
        page.screenshot(path=str(out / "02_layers_national.png"))
        page.locator("#t-layers").click()

        # ------------------------------------------------------------ Odisha: hover, overview, detail, cities, substations
        if "OD" in codes:
            od = states["Odisha"]
            pt = district_point("Angul", 7.5)
            check(pt is not None, "a hover point on open district ground in Odisha")
            if pt:
                page.mouse.move(*to_px(*pt))
                page.wait_for_timeout(400)
                tt, d = tooltip_text(), D["Angul"]
                want = f"#{d['rank']} of {meta['india']['ranking_units']} ranking units in India, #{d['state_rank']} of {od['ranking_units']} in Odisha"
                check(want in tt and "Double-click: all solar in the district" in tt, f"district hover shows the national and state rank ({want!r} in {tt!r})")
                check(page.locator("#sheet").is_hidden(), "hover alone opens no panel")
                page.screenshot(path=str(out / "03_hover_district.png"))
            # overview of mapped solar on a canvas: hover still reaches the districts below
            set_view(20.6, 84.6, 8)
            check(ev(f"{J}.view.solar.mode") == "all" and page.locator(".solar-dot").count() == 0
                  and page.locator(".leaflet-overview-pane canvas").count() == 1, "zoom 8: mapped solar as an overview (canvas), no SVG markers")
            sp_pts = load("solar_points.json")["rows"]
            inview = ev(f"(pts) => pts.filter(([a, o]) => {J}.map.getBounds().pad(-0.1).contains([a, o]))", sp_pts)
            if inview:
                page.mouse.move(*to_px(*inview[0][:2]))
                page.wait_for_timeout(400)
                check("ranking units in India" in tooltip_text() or "rooftop systems" in tooltip_text(),
                      "hovering an overview dot still shows the district (or city) under it")
            check(page.locator(".city-label").count() > 0 and page.locator(".city-dot.town").count() == 0, "zoom 8: cities with labels, no towns yet")
            check(page.locator(".sub-dot").count() == 0, "zoom 8: substations still wait for a closer zoom")
            set_view(20.6, 84.6, 6.5)
            check(ev(f"{J}.view.solar.mode") == "plants", "zoom 6.5: only solar plants in the overview")
            set_view(*BHUBANESWAR, 9.5)
            check(page.locator(".city-dot.town").count() > 0, "zoom 9.5: towns drawn")
            check(page.locator(".sub-dot").count() > 0, "zoom 9.5: substations drawn in view")
            n_subs_view = page.locator(".sub-dot").count()
            check(n_subs_view < len(load("subs.json")["rows"]), f"only the substations in view are drawn ({n_subs_view})")
            page.locator("#t-layers").click(); page.locator("#l-subs").uncheck(force=True); page.locator("#t-layers").click()
            idle()
            x, y = to_px(*BHUBANESWAR)
            page.mouse.move(x, y)
            page.wait_for_timeout(400)
            txt = tooltip_text()
            check("Bhubaneswar" in txt and "rooftop systems installed" in txt and "third-party" in txt, "city hover shows solar numbers and the tracker label")
            page.screenshot(path=str(out / "04_hover_city.png"))
            set_view(*BHUBANESWAR, 11.5)
            check(ev(f"{J}.view.solar.mode") == "detail", "zoom 11.5: mapped solar drawn in detail from the tiles in view")
            loaded, heavy = ev(f"{J}.store().loaded('solar')"), ev(f"{J}.store().loaded('heavy')")
            heavy_req = [f for f in fetched if f.startswith("tiles/") and not f.startswith("tiles/solar/") and f != "tiles/index.json"]
            check(0 < len(loaded) <= 6 and not heavy and not heavy_req,
                  f"only the solar files of the tiles in view are loaded, no heavy tile file ({loaded}; heavy {heavy}, requested {heavy_req})")
            icons = page.locator(".plant-ic:not(.farm-ic)").count()
            sites = ev(f"new Set([...{J}.solarMarkers.values()].filter((o) => o.row.kind === 'plant').map((o) => o.row.site ?? o.row.id)).size")
            check(icons == sites, f"one solar plant icon per plant site in view ({icons} icons, {sites} sites)")

            # double-click a district: all of its rooftop and solar-farm possibilities at once, no pin
            set_view(20.85, 84.6, 7.5)
            ev(f"{J}.store().evict(); window.__delayTiles = 1200")
            x, y = to_px(*ODISHA_DBL)
            page.mouse.dblclick(x, y)
            page.wait_for_timeout(500)
            loading = page.locator("#sh-body .loading").inner_text() if page.locator("#sh-body .loading").count() else ""
            check(re.search(r"Loading \d+ map tiles?, [\d.]+ MB", loading) is not None, f"the district panel shows what it is loading ({loading!r})")
            ev("window.__delayTiles = 0")
            page.wait_for_selector("#sh-body .loading", state="detached", timeout=60000)
            idle(ms=1500)
            dname = ev(f"{J}.state.dview && {J}.state.dview.district")
            check(page.locator("#sheet").is_visible() and page.locator("#sh-kicker").text_content().startswith("District · all solar")
                  and dname and page.locator("#sh-title").inner_text() == D[dname]["name"], f"double-click opens the district's all-solar panel ({dname})")
            body = page.locator("#sh-body").inner_text()
            check("MW possible on rooftops" in body and "MW possible as solar farms" in body, "district panel shows rooftop and farm possibilities separately")
            check(f"of {meta['india']['ranking_units']} ranking units in India" in body and "in Odisha" in body, "district panel gives the national and state rank")
            dv = ev(f"(() => {{ const a = {J}.state.dview; return {{cells: a.cells.length, big: a.big.length, farms: a.farms.length, tiles: a.tiles}}; }})()")
            check(page.locator(".leaflet-analysis-pane canvas").count() == 1 and dv["cells"] > 500 and dv["big"] > 50,
                  f"district rooftop cells (canvas) and large roofs drawn ({dv['cells']} cells, {dv['big']} roofs)")
            check(set(dv["tiles"]) <= set(ev(f"{J}.store().loadedTiles()")), "the district's tiles were loaded for it")
            check(page.locator(".leaflet-popup").count() == 0, "double-click drops no pin")
            page.screenshot(path=str(out / "05_district.png"))
            if dv["farms"]:
                z1 = ev(f"{J}.map.getZoom()")
                f1 = ev(f"(() => {{ const f = {J}.state.dview.farms[0]; return [f.lat, f.lon]; }})()")
                page.mouse.dblclick(*to_px(*f1))
                page.wait_for_timeout(1600)
                z2 = ev(f"{J}.map.getZoom()")
                check(z2 > z1 + 1 and ev(f"{J}.map.getBounds().contains([{f1[0]}, {f1[1]}])") and ev(f"{J}.state.dview.district") == dname,
                      f"double-click on a farm site zooms in to it (zoom {z1:.2f} -> {z2:.2f}), the district view stays")
                x, y = to_px(*f1)
                page.mouse.dblclick(x, y + 8)
                page.wait_for_timeout(1000)
                check(ev(f"{J}.map.getZoom()") > z2, "a second double-click on the framed site goes one step closer")
            page.keyboard.press("Escape")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check(page.locator("#sheet").is_hidden() and ev(f"{J}.state.dview") is None, "Esc closes the panel and clears the district")

            # double-click a mapped solar plant (OSM outline): zoom in to it, no district panel
            set_view(20.6, 84.6, 8)
            plants = [r for r in sp_pts if r[2] == 1]
            ev(f"(keys) => {J}.store().ensureSolar(keys)", sorted({f"{int(r[0] - 6)}_{int(r[1] - 68)}" for r in plants
                                                                     if 17.8 < r[0] < 22.6 and 81.4 < r[1] < 87.5})[:12])
            part = ev(f"""(() => {{ const rows = {J}.store().rows('solar').filter((s) => s.kind === 'plant' && s.pos === 'o')
                .sort((a, b) => (b.m2 || 0) - (a.m2 || 0)); return rows.length ? [rows[0].lat, rows[0].lon] : null; }})()""")
            if part:
                set_view(part[0], part[1], 12)
                page.mouse.dblclick(*to_px(*part))
                page.wait_for_timeout(1500)
                check(ev(f"{J}.map.getZoom()") > 12 and ev(f"{J}.state.dview") is None and page.locator("#sheet").is_hidden(),
                      "double-click on a mapped solar plant zooms in to it, not out to the district")
            else:
                skip("no mapped solar plant with an outline in Odisha's tiles")

            # click a spot near Cuttack: its coordinates (and the analysis menu), no panel
            set_view(*CUTTACK, 11)
            page.mouse.click(*to_px(*CUTTACK))
            page.wait_for_timeout(900)
            coord = page.locator(".pick .coord code").inner_text()
            lat_s, lon_s = (float(v) for v in coord.split(","))
            check(page.locator("#sheet").is_hidden() and abs(lat_s - CUTTACK[0]) < 0.002 and abs(lon_s - CUTTACK[1]) < 0.002
                  and all(len(v.strip().split(".")[1]) == 6 for v in coord.split(",")), f"click shows the spot's coordinates ({coord}), no panel")
            pc = page.locator(".pick .pc").inner_text()
            check("Cuttack district, Odisha" in pc and "N" in pc, f"pin popup names the district and state, with degrees-minutes-seconds ({pc!r})")
            page.locator("#pk-copy").click()
            page.wait_for_timeout(300)
            try:
                clip = ev("navigator.clipboard.readText()")
            except Exception:  # noqa: BLE001  (no clipboard in this browser: the fallback selects the text)
                clip = None
            check(clip == coord or "Selected" in page.locator("#toast").inner_text(), f"Copy puts the coordinates on the clipboard ({clip!r})")
            check(page.locator(".pick .go").count() == 2, "pin menu offers two analyses")
            page.screenshot(path=str(out / "06_click.png"))
            ev(f"{J}.store().evict(); window.__delayTiles = 1200")
            page.locator(".pick .go.rooftop").click()
            page.wait_for_timeout(400)
            pk = page.locator(".pk-load").inner_text() if page.locator(".pk-load").is_visible() else ""
            check("Loading" in pk and "map tile" in pk and page.locator(".pick .go.rooftop").is_disabled(),
                  f"the circle shows a loading line while its tiles come, buttons off ({pk!r})")
            ev("window.__delayTiles = 0")
            page.wait_for_function(f"{J}.state.result !== null", timeout=60000)
            idle(ms=1200)
            body = page.locator("#sh-body").inner_text()
            check("home-size roofs" in body and "A typical home here" in body, "rooftop analysis shows homes and a typical system")
            check("cuttack district today" in body.lower() and "ranking units in India" in body, "rooftop panel gives the district's adoption and rank")
            check(page.locator(".leaflet-analysis-pane path").count() > 20, "rooftop cells drawn on the map")
            check("Greenhouses and farm sheds" in body, "rooftop panel says long greenhouse / farm-shed shapes are left off")
            page.screenshot(path=str(out / "07_rooftop.png"))

            # hide a large roof as a greenhouse: only on the satellite view and with a name; download; undo
            n_big = ev(f"{J}.state.result.big.length")
            roof = ev(f"(() => {{ const b = {J}.state.result.big[0]; return [b.lat, b.lon, b.a]; }})()")
            page.mouse.click(*to_px(roof[0], roof[1]))
            page.wait_for_timeout(500)
            check(page.locator(".hide-roof").count() == 1 and page.locator(".hide-roof .hr-sat").count() == 1,
                  "clicking a roof dot opens the hide popup, asking for the satellite view first")
            page.locator('.hide-roof [data-reason="greenhouse"]').click()
            page.wait_for_timeout(300)
            check(ev(f"{J}.hiddenRoofs().length") == 0 and "satellite" in page.locator("#toast").inner_text(), "a roof cannot be hidden on the street map")
            page.locator(".hide-roof .hr-sat").click()
            page.locator(".hide-roof .hr-who").fill("TEST")
            page.screenshot(path=str(out / "07b_hide_roof.png"))
            page.locator('.hide-roof [data-reason="greenhouse"]').click()
            page.wait_for_timeout(900)
            left = ev(f"{J}.state.result.big.map((b) => [b.lat, b.lon, b.a])")
            gone = ev(f"(() => {{ const h = {J}.hiddenRoofs()[0]; return h ? [h.lat, h.lon, h.area_in_meters] : null; }})()")
            check(gone is not None and len(left) == n_big - 1 and gone not in left, f"the hidden roof leaves the map and the list ({n_big} -> {len(left)})")
            check("You hid 1 roof" in page.locator("#sh-body").inner_text(), "the panel offers the hidden-roof file")
            with page.expect_download() as dl:
                page.locator('[data-hr="dl"]').click()
            tmp = out / "roof_exclusions_check.csv"
            tmp.write_text(Path(dl.value.path()).read_text(encoding="utf-8"), encoding="utf-8")
            try:
                ex = model.read_roof_exclusions(tmp)
                check(len(ex) == 1 and ex.loc[0, "reason"] == "greenhouse" and ex.loc[0, "checker"] == "TEST" and ex.loc[0, "imagery"] == "Esri World Imagery",
                      "downloaded roof_exclusions.csv passes app/model.py's checks (one greenhouse row)")
                big = pd.read_csv(model.DATA / "big_roofs.csv", usecols=["district", "lat", "lon", "area_in_meters"])
                keys = set(model.roof_key(big["district"], big["lat"], big["lon"], big["area_in_meters"]))
                check(ex.loc[0, "key"] in keys, "the hidden roof matches a row of app/data/big_roofs.csv")
            except ValueError as e:
                check(False, f"downloaded roof_exclusions.csv passes app/model.py's checks ({e})")
            page.locator('[data-hr="undo"]').click()
            page.wait_for_timeout(900)
            check(ev(f"{J}.state.result.big.length") == n_big and page.locator('[data-hr="dl"]').count() == 0, "undo brings the roof back")
            ev("document.querySelector('[data-base=\"map\"]').click()")

            page.locator(".tabs button.farm").click()
            page.wait_for_function(f"{J}.state.mode === 'farm'", timeout=30000)
            page.wait_for_timeout(800)
            body = page.locator("#sh-body").inner_text()
            check("kWh" in body and ("MW of solar farm" in body or "patches pass" in body), "solar farm analysis shows MW and kWh")
            check("state land records" in body and "desert states" in body, "farm panel: state land records, screening caveat (desert states)")
            page.screenshot(path=str(out / "08_farm.png"))

            # open land that passes the default screening: Jharsuguda, 15 km
            page.keyboard.press("Escape")
            set_view(*JHARSUGUDA, 10)
            page.mouse.click(*to_px(*JHARSUGUDA))
            page.wait_for_timeout(800)
            ev("(() => { const r = document.querySelector('#pk-r'); r.value = 15; r.dispatchEvent(new Event('input')); })()")
            page.locator(".pick .go.farm").click()
            page.wait_for_function(f"{J}.state.result !== null", timeout=60000)
            idle(ms=1500)
            page.screenshot(path=str(out / "09_farm_rich.png"))
            body = page.locator("#sh-body").inner_text()
            check("MW of solar farm" in body, "farm-rich circle finds passing land")
            drawn = ev("""(() => { let boxes = 0, shapes = 0;
                window.__solarMap.map.eachLayer((l) => {
                  if (l instanceof L.Rectangle) boxes += 1;
                  else if (l instanceof L.Polygon && ["#4cd18a", "#c39bff"].includes(l.options.color)) shapes += 1; });
                return { boxes, shapes }; })()""")
            check(drawn["boxes"] == 0 and drawn["shapes"] > 0, f"farm sites drawn as their own outlines, never as boxes ({drawn['shapes']} outlines)")
            check("cropland" in body and "Ownership is marked only where OpenStreetMap tags it" in body, "farm panel states the cropland rule and where ownership comes from")

            # click a farm site: zoom in, popup with its coordinates and "Custom solar area"
            f0 = ev(f"(() => {{ const f = {J}.state.result.farms[0]; return [f.lat, f.lon]; }})()")
            zf = ev(f"{J}.map.getZoom()")
            page.mouse.click(*to_px(*f0))
            page.wait_for_timeout(2300)
            check(ev(f"{J}.map.getZoom()") > zf and page.locator("[data-custom]").count() == 1 and page.locator(".pick .coord code").count() == 1,
                  "clicking a farm site zooms in and offers Custom solar area")
            page.locator("[data-custom]").click()
            page.wait_for_timeout(500)
            check(page.locator("#sh-title").inner_text() == "Custom solar area" and ev(f"!!{J}.state.draw"), "Custom solar area turns the drawing tool on")

            def tap(px_, py_):
                page.mouse.click(px_, py_)
                page.wait_for_timeout(350)
            n_shapes = f"{J}.state.custom.shapes.length"
            tap(250, 260); tap(400, 380)                       # rectangle 1
            tap(450, 260); tap(600, 380)                       # rectangle 2, the tool is still on
            check(ev(n_shapes) == 2 and ev(f"!!{J}.state.draw"), "two rectangles drawn, the tool stays on")
            tap(300, 300); tap(520, 420)                       # overlaps both: refused
            check(ev(n_shapes) == 2 and "overlaps" in page.locator("#toast").inner_text(), "an overlapping rectangle is refused with a warning")
            page.locator('[data-tool="free"]').click()
            page.wait_for_timeout(200)
            tap(250, 460); tap(400, 440); tap(430, 560); tap(270, 590); tap(250, 460)   # free shape, closed on its first corner
            check(ev(n_shapes) == 3, "a free-form shape is drawn and closed")
            shapes = ev(f"{J}.state.custom.shapes.map((s) => ({{ring: s.ring, m2: s.area_m2}}))")
            from pyproj import Geod
            geod = Geod(ellps="WGS84")
            worst = max(abs(abs(geod.polygon_area_perimeter([q[1] for q in sh["ring"]], [q[0] for q in sh["ring"]])[0]) - sh["m2"]) / sh["m2"] for sh in shapes)
            check(worst < 0.005, f"shape areas match the WGS84 geodesic area (worst {worst:.3%})")
            body = page.locator("#sh-body").inner_text()
            tot_m2 = sum(sh["m2"] for sh in shapes)
            check("a year" in body and "solar panel area" in body and "total land drawn" in body and fmt_in(tot_m2).replace(",", "") in body.replace(",", ""),
                  "panel shows total land, panel area and yearly electricity")
            page.screenshot(path=str(out / "10_custom_area.png"))
            set_zoom(12)
            page.mouse.move(300, 300)
            page.mouse.wheel(0, 800)
            page.wait_for_timeout(700)
            check(ev(f"{J}.map.getZoom()") >= 12 and "zoom out further" in page.locator("#toast").inner_text(), "zooming out is limited while drawing, with a warning")
            page.locator('[data-cu="done"]').click()
            page.wait_for_timeout(300)
            check(not ev(f"!!{J}.state.draw") and ev(f"{J}.map.getMinZoom()") == 4 and ev(n_shapes) == 3 and "Draw more shapes" in page.locator("#sh-body").inner_text(),
                  "Done leaves the tool, lifts the zoom limit (back to 4) and keeps the shapes and totals")
            page.keyboard.press("Escape")
        else:
            skip("Odisha is not in the data: its hover, district, analysis and custom-area flows")

        # ------------------------------------------------------------ the India panel and a state drill-down
        set_view(22, 82, 5)
        page.locator("#t-state").click()
        page.wait_for_timeout(1000)
        check(page.locator("#sh-title").inner_text() == "India", "the chart button opens the India panel")
        rows = page.locator(".st-table tbody tr")
        check(rows.count() == len(meta["states"]), f"the states table has a row per state/UT of the data ({rows.count()})")
        body = page.locator("#sh-body").inner_text()
        tr = meta["india"]["tracker"]
        check(fmt_in(tr["installs"]) in body and fmt_in(meta["india"]["official"]["installs"]) in body and "third-party" in body,
              "India panel: tracker (third-party) and official totals")
        first = states[meta["states"][0]["name"]]
        row0 = page.locator(f'.st-table tbody tr[data-state="{meta["states"][0]["name"]}"]').inner_text()
        vals = [first.get("official", {}).get("installs"), first.get("tracker", {}).get("installs"), first["potential_mw"], first["farm_mw"]]
        check(all(fmt_in(v) in row0 for v in vals if v is not None),
              f"a state's row shows its official, tracker, rooftop and farm figures ({row0!r})")
        page.screenshot(path=str(out / "11_india.png"))
        page.locator('.st-table [data-sort="official"]').click()
        page.wait_for_timeout(300)
        top_off = max(meta["states"], key=lambda s: states[s["name"]]["official"].get("installs") or -1)["name"]
        check(page.locator(".st-table tbody tr").first.get_attribute("data-state") == top_off, f"sorting by the official figure puts {top_off} first")
        st_name = "Odisha" if "OD" in codes else meta["states"][0]["name"]
        page.locator(f'.st-table tbody tr[data-state="{st_name}"]').click()
        page.wait_for_timeout(1500)
        sb = states[st_name]
        check(page.locator("#sh-title").inner_text() == st_name and "State or union territory" in page.locator("#sh-kicker").text_content(),
              f"clicking a state opens its drill-down ({st_name})")
        n_items = page.locator("#sh-body .list > .item").count()
        check(n_items == len(sb["units"]), f"the state's ranking units are listed ({n_items} of {len(sb['units'])})")
        bb = sb["bbox"]
        check(ev(f"{J}.map.getBounds().contains([{(bb[1] + bb[3]) / 2}, {(bb[0] + bb[2]) / 2}])"), "the map moves to the state")
        page.screenshot(path=str(out / "12_state.png"))
        page.locator("#sh-body .list > .item").first.click()
        page.wait_for_function(f"{J}.state.dview !== null", timeout=60000)
        check(page.locator("#sh-kicker").text_content().startswith("District · all solar"), "clicking a ranked district opens its district view")
        page.keyboard.press("Escape")
        if "DL" in codes:
            page.locator("#t-state").click()
            page.wait_for_timeout(500)
            page.locator('.st-table tbody tr[data-state="Delhi"]').click()
            page.wait_for_timeout(1200)
            body = page.locator("#sh-body").inner_text()
            n_dl = len(states["Delhi"]["units"][0][1])
            check(f"{n_dl} districts the tracker counts as one" in body and page.locator("#sh-body .mchip").count() >= min(n_dl, 9),
                  "Delhi's drill-down shows its districts as one ranking unit, each district clickable")
            page.screenshot(path=str(out / "12b_state_delhi.png"))
            page.locator("#sh-body .mchip:not(.more)").first.click()
            page.wait_for_function(f"{J}.state.dview !== null", timeout=60000)
            idle(ms=800)
            body = page.locator("#sh-body").inner_text()
            check("Counted together" in body and "the tracker counts them as one" in body, "a Delhi district's panel says it is counted together with the others")
            page.keyboard.press("Escape")

        # ------------------------------------------------------------ mapped solar at zoom 11 in big cities, from nothing loaded
        # only the solar files of the tiles in view may be fetched (tiles/solar/), never their heavy files (cells, roofs, farms)
        tindex = load("tiles/index.json")
        tcol = {name: i for i, name in enumerate(tindex["cols"])}
        perf["solar_z11"] = {}
        for city, code, (lat, lon) in SOLAR_Z11:
            if code not in codes:
                skip(f"{city}: its state is not in the data (mapped solar at zoom 11)")
                continue
            set_view(lat, lon, 6)
            ev(f"{J}.store().evict()")
            mark = len(fetched)
            set_view(lat, lon, 11)
            page.wait_for_function(f"{J}.view.solar && {J}.view.solar.mode === 'detail'", timeout=60000)
            got = [f for f in fetched[mark:] if f.startswith("tiles/")]
            keys = sorted(ev(f"{J}.store().loaded('solar')"))
            z = {"tiles": keys, "files": got, "bytes": sum((DATA / f).stat().st_size for f in got),
                 "solar_bytes_of_tiles": sum(tindex["tiles"][k][tcol["solar_bytes"]] for k in keys),
                 "heavy_bytes_not_fetched": sum(tindex["tiles"][k][tcol["bytes"]] for k in keys),
                 "markers": ev(f"{J}.solarMarkers.size")}
            perf["solar_z11"][city] = z
            check(got and all(f.startswith("tiles/solar/") for f in got) and not ev(f"{J}.store().loaded('heavy')")
                  and z["bytes"] == z["solar_bytes_of_tiles"] and z["markers"] > 0,
                  f"zoom 11 in {city}: mapped solar ({z['markers']} features) drawn from {len(got)} solar files of {len(keys)} tiles, "
                  f"{z['bytes'] / 1e3:.0f} kB; their heavy files ({z['heavy_bytes_not_fetched'] / 1e6:.2f} MB) not fetched")
            page.screenshot(path=str(out / f"12c_solar_z11_{city.lower()}.png"))

        # ------------------------------------------------------------ a shared ranking unit (Delhi), Goa, the 25 km circle in Delhi
        if "DL" in codes:
            pt = district_point("South Delhi", 10.5)
            if pt:
                page.mouse.move(*to_px(*pt))
                page.wait_for_timeout(400)
                tt = tooltip_text()
                check("Ranked together with" in tt and "the tracker counts them as one" in tt and "of 1 in Delhi" in tt,
                      f"a Delhi district's hover says it is ranked together with the others ({tt[:160]!r})")
                page.screenshot(path=str(out / "13_hover_shared.png"))
            set_view(*NEW_DELHI, 10)
            ev(f"{J}.store().evict()")
            page.mouse.click(*to_px(*NEW_DELHI))
            page.wait_for_timeout(700)
            ev("(() => { const r = document.querySelector('#pk-r'); r.value = 25; r.dispatchEvent(new Event('input')); })()")
            t0 = time.perf_counter()
            page.locator(".pick .go.rooftop").click()
            page.wait_for_function(f"{J}.state.result !== null && {J}.state.result.r_km === 25", timeout=60000)
            perf["delhi_25km_cold_ms"] = round((time.perf_counter() - t0) * 1000)
            page.wait_for_function(f"{J}.perf.lastPaintMs !== undefined && {J}.perf.lastPaintMs > 0", timeout=30000)
            perf["delhi_25km_cold_app_ms"] = round(ev(f"{J}.perf.lastAnalysisMs"))
            perf["delhi_25km_cold_paint_ms"] = round(ev(f"{J}.perf.lastPaintMs"))
            idle(ms=1500)
            body = page.locator("#sh-body").inner_text()
            check("together with" in body and "home-size roofs" in body, "Delhi 25 km circle: rooftop panel, adoption of the shared unit")
            page.screenshot(path=str(out / "14_delhi_25km.png"))
            page.locator(".tabs button.farm").click()
            page.wait_for_function(f"{J}.state.mode === 'farm'", timeout=30000)
            ev(f"{J}.perf.lastPaintMs = 0")
            page.locator(".tabs button.rooftop").click()
            page.wait_for_function(f"{J}.state.mode === 'rooftop' && {J}.perf.lastPaintMs > 0", timeout=30000)
            perf["delhi_25km_warm_app_ms"] = round(ev(f"{J}.perf.lastAnalysisMs"))
            perf["delhi_25km_warm_paint_ms"] = round(ev(f"{J}.perf.lastPaintMs"))
            perf["delhi_25km_analysis_only_ms"] = ev("""async ([lat, lon]) => {
                const A = await import('/js/analysis.js'), S = window.__solarMap.store(), t = [];
                for (let i = 0; i < 7; i++) { const t0 = performance.now(); A.analyseArea(S, lat, lon, 25); t.push(performance.now() - t0); }
                return t.sort((a, b) => a - b)[3]; }""", list(NEW_DELHI))
            perf["delhi_25km_cells"] = ev(f"{J}.state.result.cells.length")
            perf["delhi_25km_roofs"] = ev(f"{J}.state.result.big.length")
            perf["delhi_25km_tiles"] = ev(f"{J}.state.result.tiles")
            page.keyboard.press("Escape")
            page.keyboard.press("Escape")
        else:
            skip("Delhi is not in the data: the shared-unit hover and the timed 25 km circle")
        if "GA" in codes:
            set_view(*PANAJI, 11)
            page.mouse.click(*to_px(*PANAJI))
            pc = pin_text()
            check(pc.endswith(", Goa") or ", Goa" in pc, f"a click in Goa: the pin names a Goa district ({pc!r})")
            page.keyboard.press("Escape")
            set_view(*MARGAO, 11)
            page.mouse.click(*to_px(*MARGAO))
            page.wait_for_timeout(800)
            page.locator(".pick .go.rooftop").click()
            page.wait_for_function(f"{J}.state.result !== null", timeout=60000)
            idle(ms=1000)
            body = page.locator("#sh-body").inner_text()
            check("together with" in body and "Goa" in body, "a circle in South Goa: the panel says the tracker counts it together with Kushavati")
            page.screenshot(path=str(out / "15_goa.png"))
            page.keyboard.press("Escape")
            page.keyboard.press("Escape")
        else:
            skip("Goa is not in the data")

        # ------------------------------------------------------------ a district the tracker does not list
        unlisted = [k for k, d in D.items() if not d["rank_unit"]]
        if unlisted:
            key = unlisted[0]
            pt = district_point(key, 9)
            if pt:
                page.mouse.move(*to_px(*pt))
                page.wait_for_timeout(400)
                check("Not listed by the tracker" in tooltip_text(), f"an unlisted district's hover says it is not listed ({key})")
                page.mouse.dblclick(*to_px(*pt))
                page.wait_for_function(f"{J}.state.dview !== null", timeout=60000)
                body = page.locator("#sh-body").inner_text()
                check("Not listed by the tracker" in body and "unknown, not zero" in body, "its district panel says not listed (unknown, not zero)")
                page.screenshot(path=str(out / "16_unlisted.png"))
                page.keyboard.press("Escape")
        elif "GA" in codes:
            # test fixture, in this test browser only: North Goa is served as a district the tracker does not list, to check the
            # page's wording for such districts (the data have none in this build)
            fx = b.new_context(viewport={"width": 1440, "height": 900})
            fpage = fx.new_page()
            fpage.on("pageerror", lambda e: errors.append(f"fixture pageerror: {e}"))
            cols = dist["cols"]
            fixed = {"listed": False, "rank_unit": "", "unit_districts": [], "unit_shared": False, "recs": []}
            nulls = ["unit_candidates", "unit_potential_mw", "rank", "state_rank", "tier", "score", "installs", "applications", "pending",
                     "conversion_pct", "capacity_mw", "avg_kw", "subsidy_cr", "added_7d", "untapped_mw", "penetration_pct", "gap_pct",
                     "expected_installs", "installs_per_1k"]
            rows_fx = [[(fixed.get(c, None if c in nulls else v) if r[0] == "North Goa" else v) for c, v in zip(cols, r)] for r in dist["rows"]]
            fpage.route("**/data/districts.json", lambda route: route.fulfill(status=200, content_type="application/json",
                                                                               body=json.dumps({"cols": cols, "rows": rows_fx})))
            fpage.goto(f"{origin}/index.html")
            fpage.wait_for_selector("#loader.done", timeout=60000)
            pt = district_point("North Goa", 10, fpage)
            if pt:
                fpage.mouse.move(*to_px(*pt, pg=fpage))
                fpage.wait_for_timeout(400)
                check("Not listed by the tracker" in tooltip_text(fpage), "fixture: an unlisted district's hover says not listed by the tracker")
                fpage.mouse.dblclick(*to_px(*pt, pg=fpage))
                fpage.wait_for_function(f"{J}.state.dview !== null", timeout=60000)
                fpage.wait_for_timeout(800)
                body = fpage.locator("#sh-body").inner_text()
                check("Not listed by the tracker" in body and "unknown, not zero" in body and "0 rooftop systems" not in body,
                      "fixture: its district panel says not listed (unknown, not zero), never 0")
                fpage.screenshot(path=str(out / "16_unlisted_fixture.png"))
                fpage.keyboard.press("Escape")
                fpage.locator("#t-state").click()
                fpage.wait_for_timeout(400)
                fpage.locator('.st-table tbody tr[data-state="Goa"]').click()
                fpage.wait_for_timeout(800)
                check("not listed by the tracker" in fpage.locator("#sh-body").inner_text().lower(), "fixture: the state drill-down lists it under not listed")
            fx.close()
        else:
            skip("no unlisted district in the data and no Goa for the fixture")

        # ------------------------------------------------------------ search
        set_view(22, 82, 5)
        page.locator("#q").fill("Puri" if "OD" in codes else meta["districts"][0])
        page.wait_for_timeout(700)
        check(page.locator("#sugg li[role=option]").count() > 0, "search suggests places")
        page.keyboard.press("Enter")
        page.wait_for_timeout(2200)
        check(page.locator(".pick").count() == 1, "picking a search result drops a pin")
        page.screenshot(path=str(out / "17_search.png"))
        page.keyboard.press("Escape")
        page.locator("#q").fill("zzqxwv")
        page.wait_for_timeout(800)
        empty = page.locator("#sugg li.empty").inner_text() if page.locator("#sugg li.empty").count() else ""
        check("No place in India matches" in empty, f"no match: the message mentions India ({empty!r})")
        idx = load("places/index.json")
        shard_files = sorted((DATA / "places").glob("[0-9]*.json"))
        if shard_files:
            sh = json.loads(shard_files[0].read_text(encoding="utf-8"))
            name = next((r[0] for r in sh["rows"] if len(r[0]) >= 5 and r[0].isascii() and r[0].isalpha()), None)
            if name:
                page.locator("#q").fill(name)
                page.wait_for_timeout(900)
                opts = page.locator("#sugg li[role=option] .nm").all_inner_texts()
                check(name in opts, f"a village-level place from a shard is found ({name!r})")
        st0 = idx["rows"][0][0]
        page.locator("#q").fill(st0)
        page.wait_for_timeout(700)
        page.locator("#sugg li[role=option]").first.dispatch_event("mousedown")
        page.wait_for_timeout(1200)
        check(page.locator("#sh-title").inner_text() == st0 and "State or union territory" in page.locator("#sh-kicker").text_content(),
              f"choosing a state in the search opens its drill-down ({st0})")
        page.keyboard.press("Escape")

        # ------------------------------------------------------------ outside the data
        # land of India no district of the data covers (found from the files, so it is outside the data in any build: a
        # fixed point of one state would be inside the districts of all of India, and a click there drops a pin)
        gap_pt = outside_data_point()
        if gap_pt:
            set_view(*gap_pt, 6)
            no_popup()
            page.mouse.click(*to_px(*gap_pt))
            page.wait_for_timeout(700)
            msg = page.locator("#toast").inner_text()
            check("not inside any district in this map's data" in msg and "India" in msg and page.locator(".pick").count() == 0,
                  f"a click on land of India outside the data's districts is refused, no pin ({gap_pt}: {msg[:90]!r})")
        else:
            skip("the data's districts cover all of India's outline: no land of India outside the data to click")
        set_view(22, 80, 5)
        no_popup()
        page.mouse.click(*to_px(*OUTSIDE_INDIA))
        page.wait_for_timeout(700)
        msg = page.locator("#toast").inner_text()
        check("not inside any district in this map's data" in msg and page.locator(".pick").count() == 0,
              f"a click outside India (dimmed) is refused, no pin ({msg[:60]!r})")

        # ------------------------------------------------------------ review mode
        page.keyboard.press("Escape")
        # a mapped plant with its own outline that carries its site's icon (the largest part of its site), from the loaded tiles
        plant = ev(f"""(() => {{ const rows = {J}.store().rows('solar').filter((s) => s.kind === 'plant' && s.pos === 'o');
            const big = new Map(); for (const s of rows) if (s.site !== null && (!big.has(s.site) || (s.m2 || 0) > (big.get(s.site).m2 || 0))) big.set(s.site, s);
            const o = rows.find((s) => s.site === null || big.get(s.site) === s);
            return o ? [o.lat, o.lon, o.type + '/' + o.id] : null; }})()""")
        if plant:
            set_view(plant[0], plant[1], 16)
            check(ev(f"{J}.solarMarkers.has('{plant[2]}') && !!{J}.solarMarkers.get('{plant[2]}').marker"), f"the plant to review is drawn from its tile ({plant[2]})")
            page.locator("#t-review").click()
            page.wait_for_timeout(900)
            check("Review mode" in page.locator("#sh-title").inner_text(), "review button opens review mode")
            check(page.locator('[data-base="sat"]').get_attribute("aria-checked") == "true", "review switches to the satellite view")
            x, y = to_px(plant[0] + 0.002, plant[1] + 0.002)
            page.mouse.click(x, y)
            page.mouse.dblclick(x, y)
            page.wait_for_timeout(500)
            check(page.locator(".pick").count() == 0 and "Review mode" in page.locator("#sh-title").inner_text(),
                  "in review, map clicks drop no pin and double-click opens no district panel")
            x, y = to_px(plant[0], plant[1])
            page.mouse.click(x, y)
            page.wait_for_timeout(400)
            body = page.locator("#sh-body").inner_text()
            check("Solar plant" in body and plant[2] in body, "clicking a plant in review selects it (no popup)")
            page.locator('[data-act="move"]').click()
            page.wait_for_timeout(300)
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 25, y + 15, steps=6)
            page.mouse.move(x + 50, y + 30, steps=6)
            page.mouse.up()
            page.wait_for_timeout(400)
            check("New position" in page.locator("#sh-body").inner_text(), "dragging the pin records a new position")
            page.locator("#rv-reason").fill("marker beside the panels")
            page.locator("#rv-who").fill("TEST")
            page.locator('[data-act="save-corr"]').click()
            page.wait_for_timeout(300)
            check("Saved in this browser (1)" in page.locator("#sh-body").inner_text(), "the correction is saved")
            with page.expect_download() as dl:
                page.locator('[data-act="dl-corr"]').click()
            text = Path(dl.value.path()).read_text(encoding="utf-8")
            lines = text.strip().splitlines()
            check(lines[0].split(",") == sp.CORR_COLUMNS and len(lines) == 2 and ",move," in lines[1], "corrections CSV has the exact columns and one move row")
            tmp = out / "corr_check.csv"
            tmp.write_text(text, encoding="utf-8")
            try:
                sp.read_corrections(tmp)
                check(True, "downloaded corrections pass src/solar_positions.py's checks")
            except ValueError as e:
                check(False, f"downloaded corrections pass src/solar_positions.py's checks ({e})")
            page.screenshot(path=str(out / "18_review_plant.png"))
        else:
            page.locator("#t-review").click()
            page.wait_for_timeout(900)
            skip("no mapped solar plant with an outline near the review point")

        page.locator('[data-rv-tab="roof"]').click()
        idle(ms=1500)
        check(page.locator(".solar-dot").count() == 0 and page.locator(".plant-ic:not(.farm-ic)").count() == 0 and not ev(f"{J}.solarOn()"),
              "label blind: mapped solar hidden while labelling")
        ref = vc.read_sample(vc.ROOF_CSV)
        first_id, second_id = ref["sample_id"].iloc[0], ref["sample_id"].iloc[1]
        check(first_id in page.locator("#sh-body").inner_text(), f"roof labelling starts at {first_id}")
        for seg in page.locator(".rv-seg").all():
            seg.locator("button").first.click()
        page.locator("#rv-who").fill("TEST")
        page.locator('[data-act="lab-save"]').click()
        page.wait_for_timeout(900)
        check(second_id in page.locator("#sh-body").inner_text(), f"saving a label moves on to {second_id}")
        with page.expect_download() as dl:
            page.locator('[data-act="lab-dl"]').click()
        got = vc.read_sample(dl.value.path())
        check(list(got.columns) == vc.ROOF_COLUMNS and len(got) == len(ref) and got[vc.ROOF_ID_COLUMNS].equals(ref[vc.ROOF_ID_COLUMNS]),
              "roof CSV keeps the exact columns and id values")
        check(got.loc[0, "label_is_building"] == "yes" and got.loc[0, "checker"] == "TEST" and got.loc[1, "label_is_building"] == "",
              f"roof CSV holds {first_id}'s label only")
        page.screenshot(path=str(out / "19_review_label.png"))
        page.locator('[data-rv-tab="farm"]').click()
        page.wait_for_timeout(1200)
        fref = vc.read_sample(vc.FARM_CSV)
        check(fref["sample_id"].iloc[0] in page.locator("#sh-body").inner_text(), f"farm labelling starts at {fref['sample_id'].iloc[0]}")
        page.locator("#sh-close").click()
        idle(ms=600)
        check(page.locator('[data-base="map"]').get_attribute("aria-checked") == "true" and ev(f"{J}.solarOn()") and not ev(f"{J}.state.solarHidden"),
              "closing review restores the map and the solar layer")

        # ------------------------------------------------------------ one panel at a time, About
        page.locator("#t-state").click()
        page.wait_for_timeout(400)
        page.locator("#t-layers").click()
        page.wait_for_timeout(300)
        check(page.locator("#layers").is_visible() and page.locator("#sheet").is_hidden(), "opening Layers closes the India panel")
        page.locator("#t-about").click()
        page.wait_for_timeout(400)
        check(page.locator("#layers").is_hidden() and page.locator("#sh-title").inner_text() == "What this map shows", "opening About closes Layers")
        about = page.locator("#sh-body").inner_text()
        link = page.locator(f'#sh-body a[href="{REPO_URL}"]')
        check(link.count() == 1 and link.inner_text() == "Source code", "About links the source code (neutral link text)")
        check(all(s in about for s in ("not an authoritative depiction", "DataMeet", "OpenStreetMap", "desert states", "third-party", "annexure")),
              "About carries the India caveats (boundaries, farm screening, tracker, official anchor)")
        page.screenshot(path=str(out / "20_about.png"))
        page.keyboard.press("Escape")
        if "OD" in codes:
            set_view(20.85, 84.6, 7.5)
            page.mouse.dblclick(*to_px(*ODISHA_DBL))
            page.wait_for_function(f"{J}.state.dview !== null", timeout=60000)
            page.locator("#t-layers").click()
            page.wait_for_timeout(300)
            check(page.locator("#layers").is_visible() and page.locator("#sheet").is_hidden() and ev(f"!!{J}.state.dview"), "Layers tucks the district panel away without losing it")
            page.locator("#t-layers").click()
            page.wait_for_timeout(300)
            check(page.locator("#layers").is_hidden() and page.locator("#sheet").is_visible() and page.locator("#sh-kicker").text_content().startswith("District · all solar"),
                  "closing Layers brings the district panel back")
            page.keyboard.press("Escape")

        # ------------------------------------------------------------ light theme
        page.locator("#t-theme").click()
        page.wait_for_timeout(400)
        check(ev("document.documentElement.dataset.theme") == "light", "theme toggles to light")
        page.locator("#t-state").click()
        page.wait_for_timeout(900)
        page.screenshot(path=str(out / "21_light.png"))
        page.keyboard.press("Escape")
        page.locator("#t-theme").click()

        # ------------------------------------------------------------ small screen
        m = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        m.on("pageerror", lambda e: errors.append(f"mobile pageerror: {e}"))
        m.on("console", lambda msg: on_console(msg, "mobile "))
        m.goto(f"{origin}/index.html")
        m.wait_for_selector("#loader.done", timeout=60000)
        idle(m, 800)
        zm = m.evaluate(f"{J}.map.getZoom()")
        check(zm >= 4, f"mobile: India fits at zoom {zm}")
        m.screenshot(path=str(out / "22_mobile_start.png"))
        m.locator("#t-state").tap()
        m.wait_for_timeout(900)
        check(m.locator("#sheet").is_visible() and m.locator("#sh-title").inner_text() == "India", "mobile: the chart button opens the India panel")
        m.screenshot(path=str(out / "23_mobile_india.png"))
        m.locator("#sh-close").tap()
        m.wait_for_timeout(400)
        if "OD" in codes:
            pt = district_point("Angul", 8, m)
            if pt:
                mx, my = to_px(*pt, pg=m)
                m.touchscreen.tap(mx, my)
                m.wait_for_timeout(90)
                m.touchscreen.tap(mx, my)
                m.wait_for_function(f"{J}.state.dview !== null", timeout=60000)
                m.wait_for_timeout(1500)
                check(m.locator("#sheet").is_visible() and m.locator("#sh-kicker").text_content().startswith("District · all solar"), "mobile: double-tap opens the district panel")
                m.screenshot(path=str(out / "24_mobile_district.png"))
        b.close()
    srv.shutdown()

    # ------------------------------------------------------------ no single-state leftovers in the page's own files
    leftovers = []
    for f in ("site/index.html", "site/js/app.js", "site/js/review.js", "site/css/style.css"):
        for i, line in enumerate((ROOT / f).read_text(encoding="utf-8").splitlines(), 1):
            if REPO_URL in line:
                continue
            if re.search(r"Odisha|Bhulekh|30 districts|IN-OD|17\.75|87\.55", line):
                leftovers.append(f"{f}:{i}")
    check(not leftovers, f"no Odisha-only text, bounds or links in the page's files ({leftovers[:5]})")
    check(not errors, "no JavaScript errors" + ("" if not errors else ": " + " | ".join(errors[:5])))

    print("\nperformance (local server, this machine):")
    print(f"  first paint: {perf.get('first_paint_ms', 0):.0f} ms after navigation")
    print(f"  loaded before the first paint: {perf.get('start_data_bytes', 0) / 1e6:.3f} MB of data "
          f"({perf.get('start_budget_gzip_bytes', 0) / 1e6:.3f} MB gzip), {perf.get('start_all_bytes', 0) / 1e6:.3f} MB with the page's code and Leaflet")
    for f, n in sorted(perf.get("start_files", {}).items(), key=lambda kv: -kv[1]):
        print(f"    {f}: {n / 1e3:.1f} kB")
    for city, z in perf.get("solar_z11", {}).items():
        print(f"  mapped solar at zoom 11 in {city}: {z['bytes'] / 1e3:.0f} kB in {len(z['files'])} solar tile files "
              f"(tiles {z['tiles']}; their heavy files, not fetched: {z['heavy_bytes_not_fetched'] / 1e6:.2f} MB)")
    if "delhi_25km_cold_ms" in perf:
        print(f"  Delhi 25 km rooftop circle, click to painted: {perf['delhi_25km_cold_paint_ms']} ms with its tiles not loaded "
              f"(tiles {perf['delhi_25km_tiles']} + subs.json fetched, summed, {perf['delhi_25km_cells']} cells and {perf['delhi_25km_roofs']} roofs drawn; "
              f"{perf['delhi_25km_cold_ms']} ms as the test driver saw it), {perf['delhi_25km_warm_paint_ms']} ms again with them loaded; "
              f"the sum alone {perf['delhi_25km_analysis_only_ms']:.1f} ms (median of 7)")
    (out / "perf.json").write_text(json.dumps(perf, indent=1), encoding="utf-8")
    print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
