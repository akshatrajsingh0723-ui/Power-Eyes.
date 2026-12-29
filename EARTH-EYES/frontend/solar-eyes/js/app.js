// Solar Eyes (Earth Eyes): the India Solar Map in the Earth Eyes layout (index.html, css/style.css). The page (Leaflet). Data: site/data/ (src/build_site.py). The light national files load first; the heavy
// layers come in 1-degree tiles through the store of analysis.js, whose sums are tested against the project's Python
// (tests/test_site_parity.py). Each tile has two files: rooftop grid, large roofs and farm patches (loaded for an analysis)
// and mapped solar with outlines (tiles/solar/, small: all that drawing mapped solar in view loads). Rooftop and solar-farm
// numbers are separate metrics everywhere and are never added together.
import { openStore, analyseAreaAt, analyseDistrictNamed, locateDistrict, geometryContains, polygonAreaM2, ringSelfIntersects,
         ringsOverlap, customSolar, MODULE, outsideMessage, roofKey, createPlaceSearch, normPlace } from "./analysis.js";
import { initReview, toCSV, download } from "./review.js";

/** The repository with the source code and the full data log (About panel). */
const REPO_URL = "https://github.com/akshatrajsingh0723-ui/Odisha-Solar-";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = (d = 0) => new Intl.NumberFormat("en-IN", { maximumFractionDigits: d, minimumFractionDigits: 0 });
const num = (x, d = 0) => (x === null || x === undefined || !Number.isFinite(+x) ? "–" : nf(d).format(+x));
const pct = (x, d = 1) => (x === null || x === undefined ? "–" : `${num(x, d)}%`);
/** Energy in kWh, in Indian units (lakh = 1e5, crore = 1e7). */
function kwh(x) {
  if (!Number.isFinite(x)) return "–";
  if (x >= 1e7) return `${num(x / 1e7, 2)} crore kWh`;
  if (x >= 1e5) return `${num(x / 1e5, 2)} lakh kWh`;
  return `${num(x, 0)} kWh`;
}
const mb = (bytes) => `${num(bytes / 1e6, bytes < 1e6 ? 2 : 1)} MB`;
const dateTxt = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "");
const wide = () => window.innerWidth > 760;

// ---------------------------------------------------------------- view constants
const MIN_ZOOM = 4;
const INDIA_VIEW = [[6.7, 68.1], [37.1, 97.4]];          // until india.geojson is loaded; then the outline's own bounds
const MAX_BOUNDS = [[-1, 58], [44, 108]];                 // India with room around it
const INDIA_GRID = { lat: [6, 38], lon: [68, 98] };       // the data's grid (meta.json grid, review.json corrections)
/**
 * Zoom levels at which the dense national layers are drawn (only what is in view, never all of India at once):
 * the national data hold tens of thousands of OSM solar features and substations and thousands of towns (counts in
 * site/data: solar_points.json, subs.json, cities.json), which would bury the map at country scale.
 */
const ZOOM = {
  plants: 6,          // OSM solar plants as points (solar_points.json)
  solar: 8,           // every OSM solar feature as a point
  detail: 11,         // the solar files of the tiles in view are loaded: names, outlines, links (1 to 6 tiles on a screen)
  detailLoaded: 10,   // details from here too when those files are loaded already (after an analysis)
  cities: 6, cityLabels: 8, towns: 9, subs: 9,
  thinLines: 6,       // district lines are thinner below this (788 districts at country scale)
};
const VIEW_PAD = 0.5;                                     // draw a margin around the screen, so a small pan redraws nothing
const TILE_PAD = 0.25;                                    // a smaller margin where the layer needs tiles (a zoom-11 screen: about 4)
const MAX_TILES = 64;                                     // tiles kept in memory (least recently used dropped)
const CLICK_DELAY = 260;                                  // ms: a double-click must not also drop a pin
const state = { pin: null, radius: 5, mode: null, result: null, selected: null, sheet: null, clickTimer: null, touched: false,
                review: false, dview: null, dviewToken: 0, draw: null, custom: null, solarHidden: false, stateShown: null };
let S = null, ST = null;                                  // the data store (analysis.js) and states.json

// ---------------------------------------------------------------- theme: Earth Eyes is dark only (#t-theme stays in the page, hidden)
document.documentElement.dataset.theme = "dark";
const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

// ---------------------------------------------------------------- Earth Eyes layout (index.html, style.css)
// Wide screens: header, controls on the left, results on the right and the map between them, with the "Map layers" bar
// floating at the bottom of the map. Below 1100 px the controls become a drawer (menu button); on phones (≤ 760 px) the results are a
// bottom sheet and the layer switches sit at the foot of the drawer. In the Earth Eyes shell its mode switch floats in the
// middle of the header (and at the bottom centre below 900 px: style.css --shell-gap).
const drawerMQ = matchMedia("(max-width: 1099px)");
/** Open or close the controls drawer (narrow screens only). */
function setDrawer(open) {
  open = !!open && drawerMQ.matches;
  $("control-panel").classList.toggle("open", open);
  $("se-menu").setAttribute("aria-expanded", String(open));
  $("se-menu").setAttribute("aria-label", open ? "Hide the controls" : "Show the controls");
  $("se-scrim").hidden = !open;
  document.body.classList.toggle("drawer-open", open);
}
$("se-menu").addEventListener("click", () => setDrawer(!$("control-panel").classList.contains("open")));
$("se-scrim").addEventListener("click", () => setDrawer(false));
drawerMQ.addEventListener("change", () => setDrawer(false));
/** The layers bar's height, for the legend and zoom buttons above it (style.css --bar-h). */
new ResizeObserver(() => document.documentElement.style.setProperty("--bar-h", `${Math.ceil($("layers").getBoundingClientRect().height)}px`))
  .observe($("layers"));
/** The results sheet's height: on phones the zoom buttons sit above the open sheet (style.css --sheet-h). */
new ResizeObserver(() => document.documentElement.style.setProperty("--sheet-h", `${Math.ceil($("sheet").getBoundingClientRect().height)}px`))
  .observe($("sheet"));
const shellGap = () => parseFloat(cssVar("--shell-gap")) || 0;

// ---- the status pill in the header: loading, busy (an analysis loading its tiles, any file on its way), ready
let work = null;                                          // {msg}: what an analysis is waiting for
function updateStatus() {
  if (!S) return;                                         // "Loading map data…" (index.html) until the national files are in
  const busy = !!work || inflight > 0;
  $("se-status").dataset.state = busy ? "busy" : "ready";
  $("se-status-text").textContent = work ? work.msg : inflight > 0 ? "Loading data…" : "Ready to Analyze";
}
function startWork(msg) { const w = { msg }; work = w; updateStatus(); return w; }
function endWork(w) { if (work === w) { work = null; updateStatus(); } }

// ---------------------------------------------------------------- map (SVG layers for anything that is hovered: a canvas would block hover on the layers below it)
const map = L.map("map", { zoomControl: false, doubleClickZoom: false, minZoom: MIN_ZOOM, maxZoom: 18, zoomSnap: 0.25, wheelPxPerZoomLevel: 90,
                           maxBounds: MAX_BOUNDS, maxBoundsViscosity: 0.8 });
map.fitBounds(INDIA_VIEW, { padding: [10, 10] });
L.control.zoom({ position: "bottomright" }).addTo(map);
map.attributionControl.setPrefix('<a href="https://leafletjs.com" target="_blank" rel="noopener">Leaflet</a>');
// the credits stay visible: top-right of the map on wide screens (the layers bar takes the bottom), bottom-right on phones
const placeCredits = () => map.attributionControl.setPosition(wide() ? "topright" : "bottomright");
placeCredits();
matchMedia("(max-width: 760px)").addEventListener("change", placeCredits);
// shown again by the Earth Eyes shell (its tabs hide the other apps): the map's size may have changed while hidden
let fitWhenShown = false;                                 // India was fitted while the page had no size (a hidden frame)
window.addEventListener("message", (e) => {
  if (e.origin !== location.origin || !e.data || e.data.type !== "app-visibility") return;
  clearTimeout(baseWait);                                 // the shell is there: it says when the page is on screen
  if (!e.data.visible) { setDrawer(false); return; }
  showBase();
  requestAnimationFrame(() => {
    map.invalidateSize();
    if (fitWhenShown && S && map.getSize().x > 0) { fitWhenShown = false; map.fitBounds(indiaBounds, { ...FIT_PAD(0), animate: false }); }
  });
});
for (const [name, z] of [["districts", 410], ["overview", 420], ["analysis", 430], ["solar", 450], ["cities", 460], ["pin", 640]]) map.createPane(name).style.zIndex = z;
// overview dots (thousands of points, nothing to hover) go on a canvas that lets the mouse through (style.css)
const overviewCanvas = L.canvas({ pane: "overview", padding: VIEW_PAD });

const OSM_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors';
// OpenStreetMap's standard tiles (tile usage policy: attribution, no bulk download), darkened with a CSS filter in the dark theme.
// CARTO's raster basemaps now answer "API key required", so they are not used.
const baseMap = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, className: "base-osm", attribution: OSM_ATTR });
const baseSat = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  { maxZoom: 19, attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics and the GIS user community" });
// The Earth Eyes shell loads this page in a hidden frame before it is picked: the street map's tiles wait until the shell says
// Solar Eyes is on screen (app-visibility), so no OpenStreetMap tiles are fetched for a map nobody sees. Framed by a page that
// never says so, the tiles come 3 s after load.
let baseShown = false, baseWait = null;
function showBase() {
  clearTimeout(baseWait);
  if (baseShown) return;
  baseShown = true;
  if (!map.hasLayer(baseSat)) baseMap.addTo(map);
}
if (!document.documentElement.classList.contains("in-shell")) showBase();
else addEventListener("load", () => { if (!baseShown) baseWait = setTimeout(showBase, 3000); }, { once: true });
map.attributionControl.addAttribution("Data: OpenStreetMap (ODbL) · Google-Microsoft Open Buildings by VIDA (ODbL) · ESA WorldCover 2021 (CC BY 4.0) · Copernicus DEM · NASA POWER · DataMeet (CC BY 4.0)");

// ---------------------------------------------------------------- small UI helpers
let toastTimer = null;
function toast(msg, ms = 3200) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), ms);
}
function firstUse() { if (!state.touched) { state.touched = true; $("hint").classList.add("gone"); } }
const tip = () => ({ className: "tip", direction: "top", offset: [0, -6], opacity: 1 });

function openSheet(kind, kicker, title, html) {
  // one panel at a time: a new panel ends the drawing tool and the district view unless it belongs to them
  if (kind !== "custom" && (state.draw || state.custom)) { endDraw(false); clearCustom(); }
  if (kind !== "district" && kind !== "custom" && state.dview) clearDistrictView();
  if (kind !== "state") highlightState(null);
  setLayers(false); setDrawer(false);
  $("sheet").classList.remove("tucked");
  state.sheet = kind;
  $("sh-kicker").textContent = kicker; $("sh-title").innerHTML = title; $("sh-body").innerHTML = html;
  const s = $("sheet"); s.hidden = false; s.style.animation = "none"; void s.offsetWidth; s.style.animation = "";
  $("sh-body").scrollTop = 0;
  toolsOn(kind);
}
function toolsOn(kind) {
  for (const [id, on] of [["t-state", kind === "india" || kind === "state"], ["t-about", kind === "about"], ["t-review", kind === "review"]]) {
    $(id).classList.toggle("on", on); $(id).setAttribute("aria-pressed", String(on));
  }
}
/**
 * In the India Solar Map the layers panel and the side panel shared a corner, and this showed one at a time. In Solar Eyes
 * the layer switches are always on screen (the "Map layers" bar) and the results have their own panel, so nothing is
 * hidden or tucked away any more: kept as a no-op for the code that still calls it (#t-layers stays in the page, hidden).
 */
function setLayers() {}
/** Close the panel and clear what it was about (selection, pin, analysis), so nothing stays on the map. */
function closeSheet() {
  if (state.sheet === "review" && review) review.exit();
  $("sheet").hidden = true; $("sheet").classList.remove("tucked"); state.sheet = null;
  toolsOn(null);
  if (state.draw) endDraw(false);
  selectDistrict(null); highlightState(null); clearAnalysis(); clearPin(); clearDistrictView(); clearCustom();
}
$("sh-close").addEventListener("click", closeSheet);

// ---------------------------------------------------------------- data
const getJSON = (f) => fetch(`data/${f}`).then((r) => { if (!r.ok) throw new Error(`${f}: HTTP ${r.status}`); return r.json(); });
let inflight = 0;
/** getJSON with the "loading" pill shown while anything is on its way (tiles, substations, place names). */
function tracked(f) {
  inflight += 1; $("busy").hidden = false; updateStatus();
  return getJSON(f).finally(() => { inflight -= 1; if (!inflight) $("busy").hidden = true; updateStatus(); });
}
const ONCE = new Map();
/** A file fetched once and shared (a failed fetch is tried again next time). */
function once(f) {
  if (!ONCE.has(f)) ONCE.set(f, tracked(f).catch((e) => { ONCE.delete(f); throw e; }));
  return ONCE.get(f);
}
/** The district of the data at a point, or null (outside every district; a boundary the tables do not know counts as outside). */
const districtAt = (lat, lon) => { const k = locateDistrict(S.geojson, lat, lon); return k !== null && S.dIndex.has(k) ? k : null; };
const dName = (key) => S.district(key)?.name ?? key;
/** What an analysis of these tiles still loads: the tiles with a file not loaded yet and their size (both files of a tile). */
function loadingText(keys, subs = false) {
  const n = S.missingTiles(keys).length;
  const parts = [];
  if (n) parts.push(`${n} map ${n === 1 ? "tile" : "tiles"}, ${mb(S.bytesToLoad(keys))}`);
  if (subs) parts.push("the substations");
  return parts.length ? `Loading ${parts.join(" and ")}…` : "Working…";
}

// ---------------------------------------------------------------- ranking units (the tracker counts some districts together)
const N_UNITS = () => S.meta.india.ranking_units;
/** "All of Delhi", "Kargil", ...: the unit's name without its state code. */
function unitTitle(unit, stateName) {
  const n = String(unit || "").replace(/^[A-Z]{2}:\s*/, "");
  return /^whole state/i.test(n) ? `All of ${stateName}` : n;
}
/** "A, B, C and 4 more" from district keys (display names). */
function listNames(keys, max = 4) {
  const n = keys.map(dName);
  return n.length <= max ? n.join(", ").replace(/, ([^,]*)$/, " and $1") : `${n.slice(0, max).join(", ")} and ${n.length - max} more`;
}
function rankLine(d) {
  if (!d.rank_unit) return "Not listed by the tracker: no adoption numbers, so no rank (unknown, not zero)";
  const st = ST[d.state];
  return `${d.tier ? esc(d.tier) + " priority: " : ""}#${num(d.rank)} of ${num(N_UNITS())} ranking units in India, #${num(d.state_rank)} of ${num(st?.ranking_units)} in ${esc(d.state)}`;
}
function sharedLine(d) {
  if (!d.unit_shared) return "";
  return `Ranked together with ${esc(listNames(d.unit_districts.filter((k) => k !== d.district)))}: the tracker counts them as one`;
}
const TRACKER = "PM Surya Ghar tracker (third-party)";

// ---------------------------------------------------------------- layers: India outline and mask, districts, states
let districtLayer = null, indiaLine = null, stateLines = null, stateHi = null;
const thin = () => map.getZoom() < ZOOM.thinLines;
const distStyle = () => ({ color: cssVar("--dist-line"), weight: thin() ? 0.5 : 1.1, opacity: thin() ? 0.7 : 1, fillColor: "#000", fillOpacity: 0 });
const hoverStyle = () => ({ color: cssVar("--dist-hover"), weight: 2.4, opacity: 1, fillColor: "#f5b83d", fillOpacity: 0.05 });
const selStyle = () => ({ color: cssVar("--dist-hover"), weight: 3, opacity: 1, fillColor: "#f5b83d", fillOpacity: 0.05 });
function restyleDistricts() {
  if (!districtLayer) return;
  districtLayer.eachLayer((l) => l.setStyle(l.feature.properties.district === state.selected ? selStyle() : distStyle()));
}
function restyleOutlines() {
  indiaLine?.setStyle({ color: cssVar("--india-line") });
  stateLines?.setStyle({ color: cssVar("--state-line") });
}
function selectDistrict(name) {
  state.selected = name;
  restyleDistricts();
  if (name) districtLayer.eachLayer((l) => { if (l.feature.properties.district === name) l.bringToFront(); });
}
const polysOf = (g) => (g.type === "Polygon" ? [g.coordinates] : g.type === "MultiPolygon" ? g.coordinates : []);

/** Dim everything outside India's official outline (india.geojson): a world-sized polygon with India's outer rings as holes.
 *  Land inside the outline is never dimmed, even where no district of the data covers it. */
function drawMask(india) {
  const holes = [];
  for (const f of india.features || [india]) for (const p of polysOf(f.geometry)) holes.push(p[0].map(([x, y]) => [y, x]));
  L.polygon([[[-89, -179], [-89, 179], [89, 179], [89, -179]], ...holes],
    { pane: "districts", interactive: false, stroke: false, fillColor: "#000", fillOpacity: 0.38, className: "outside-mask" }).addTo(map);
  indiaLine = L.geoJSON(india, { pane: "districts", interactive: false, style: { color: cssVar("--india-line"), weight: 1.3, fill: false } }).addTo(map);
  return indiaLine.getBounds();
}
function drawDistricts() {
  districtLayer = L.geoJSON(S.geojson, {
    pane: "districts",
    style: distStyle,
    onEachFeature: (f, layer) => {
      const key = f.properties.district;
      // built when shown: 788 tooltips are not made up front
      layer.bindTooltip(() => districtTip(key), { ...tip(), sticky: true });
      layer.on("mouseover", () => { if (key !== state.selected) layer.setStyle(hoverStyle()); });
      layer.on("mouseout", () => { if (key !== state.selected) layer.setStyle(distStyle()); });
    },
  }).addTo(map);
}
function districtTip(key) {
  const d = S.district(key);
  if (!d) return `<div class="tt">${esc(key)}</div><div class="ts">No numbers for this district in this build of the data.</div>`;
  const sh = sharedLine(d);
  return `<div class="tt">${esc(d.name)} <span class="ts">${esc(d.state)}</span></div>
    <div class="ts">${rankLine(d)}</div>${sh ? `<div class="ts">${sh}</div>` : ""}
    <div class="ts">Double-click: all solar in the district · click: coordinates</div>`;
}
/** State borders (states.geojson, OSM), drawn after the first paint: thin lines that nothing hovers. */
async function drawStates() {
  const g = await once("states.geojson");
  if (stateLines) return g;
  stateLines = L.geoJSON(g, { pane: "districts", interactive: false, style: { color: cssVar("--state-line"), weight: 1.4, fill: false } }).addTo(map);
  return g;
}
/** Outline one state (state drill-down), or none. */
async function highlightState(name) {
  state.stateShown = name;
  if (stateHi) { map.removeLayer(stateHi); stateHi = null; }
  if (!name) return;
  let g;
  try { g = await drawStates(); } catch { return; }
  if (state.stateShown !== name) return;
  if (stateHi) map.removeLayer(stateHi);
  stateHi = L.geoJSON({ type: "FeatureCollection", features: g.features.filter((f) => f.properties.state === name) },
    { pane: "districts", interactive: false, style: { color: "#f5b83d", weight: 3, fill: true, fillColor: "#f5b83d", fillOpacity: 0.05 } }).addTo(map);
}

// ---------------------------------------------------------------- layers in view: mapped solar (OSM), cities and towns, substations
// Nothing dense is drawn for all of India: each layer draws only what lies in view (plus a margin) once the zoom is close
// enough (ZOOM), and is drawn again when the view leaves that margin. The details of mapped solar (names, outlines, links)
// come from the solar files of the tiles in view (never the tiles' heavy files); at wider zooms a point overview
// (solar_points.json) stands in for them.
const PLANT_SVG = `<svg viewBox="0 0 28 28" width="26" height="26"><rect x="1" y="1" width="26" height="26" rx="7" fill="#0d1b33" stroke="#3aa0ff" stroke-width="2"/>
<path d="M6 19l3-10h13l-3 10z" fill="#3aa0ff"/><path d="M10.3 14h10.4M14 9l-2 10M18 9l-2 10" stroke="#0d1b33" stroke-width="1.3"/>
<path d="M12 19v4M17 19v4" stroke="#3aa0ff" stroke-width="1.6"/></svg>`;
const plantIcon = L.divIcon({ className: "plant-ic", html: PLANT_SVG, iconSize: [26, 26], iconAnchor: [13, 13] });
const solarLayer = L.layerGroup(), cityLayer = L.layerGroup(), subsLayer = L.layerGroup();   // their markers carry their own panes
let review = null;
const view = { solar: null, cities: null, subs: null };   // what is drawn: {mode, box, group}
let solarToken = 0, cityToken = 0, subsToken = 0;

const osmLink = (s) => `https://www.openstreetmap.org/${s.type}/${s.id}`;
const KIND_LABEL = { plant: "Solar plant", rooftop: "Rooftop solar", panels: "Solar panels" };
const POS_NOTE = { o: "Point inside the feature's own OpenStreetMap outline.",
                   b: "OpenStreetMap gives no outline, so this is the middle of its bounding box: it can sit beside the panels.",
                   h: "Position corrected by hand on satellite imagery (see the corrections file)." };
const solarMarkers = new Map();   // "type/id" -> {row, marker} of the detailed solar drawn now
let solarOutlines = null;
const outlineByKey = new Map();   // "type/id" -> outline layer
const FEATURE_BOX = new WeakMap();
function featureBounds(f) {
  let b = FEATURE_BOX.get(f);
  if (!b) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const poly of polysOf(f.geometry)) for (const [x, y] of poly[0]) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
    b = L.latLngBounds([y0, x0], [y1, x1]);
    FEATURE_BOX.set(f, b);
  }
  return b;
}
const tilesIn = (box) => S.tilesForBox(box.getSouth(), box.getWest(), box.getNorth(), box.getEast());

// ---- double-click on a solar farm (mapped plant or panel array, or a candidate site) zooms IN to it, never out
/** The mapped solar feature whose outline is under the point (only while detailed solar is shown), or null. */
function solarOutlineAt(lat, lon) {
  if (!solarOutlines || !map.hasLayer(solarLayer) || view.solar?.mode !== "detail") return null;
  const ll = L.latLng(lat, lon);
  let hit = null;
  solarOutlines.eachLayer((l) => {
    if (!hit && l.getBounds().contains(ll) && geometryContains(l.feature.geometry, lat, lon))
      hit = solarMarkers.get(`${l.feature.properties.type}/${l.feature.properties.id}`)?.row || null;
  });
  return hit;
}
/** Outline bounds of a mapped feature; a plant mapped as several polygons gets the bounds of all its parts. */
function solarBounds(row) {
  const rows = row.kind === "plant" && row.site != null
    ? [...solarMarkers.values()].map((o) => o.row).filter((r) => r.kind === "plant" && r.site === row.site) : [row];
  let b = null;
  for (const r of rows) {
    const l = outlineByKey.get(`${r.type}/${r.id}`);
    if (!l) continue;
    const lb = l.getBounds();
    b = b ? b.extend(lb) : L.latLngBounds(lb.getSouthWest(), lb.getNorthEast());   // a copy: extend() changes the object
  }
  return b || L.latLng(row.lat, row.lon).toBounds(200);
}
const farmBounds = (f) => L.latLngBounds([[f.y0, f.x0], [f.y1, f.x1]]);
/**
 * The part of the map the floating controls cover, in px from its top and bottom edges. On wide screens the map is the space
 * between the panels and the layers bar covers its bottom; for a result (share > 0) the legend above the bar counts too, as
 * the result's key shows there (style.css). On phones the results sheet covers the bottom: as it is now, or at least `share`
 * of the screen's height when the sheet opens with (or just after) the move, as the India Solar Map assumed; plus the Earth
 * Eyes mode switch below it (--shell-gap).
 */
function mapCover(share = 0) {
  const c = map.getContainer().getBoundingClientRect();
  if (wide()) {
    const b = $("layers").getBoundingClientRect(), l = $("legend").getBoundingClientRect();
    let bottom = b.height ? Math.max(0, c.bottom - b.top) : 0;
    if (share && l.height) bottom = Math.max(bottom, c.bottom - l.top);
    return { top: 0, bottom };
  }
  const s = $("sheet"), open = s.hidden ? 0 : Math.max(0, c.bottom - s.getBoundingClientRect().top);
  return { top: 0, bottom: Math.max(open, share ? window.innerHeight * share + shellGap() : shellGap()) };
}
/** fitBounds / flyToBounds paddings that keep what is shown in the visible map (share: see mapCover). */
const FIT_PAD = (share = 0.45) => {
  const k = mapCover(share), m = wide() ? 30 : 20;
  return { paddingTopLeft: L.point(m, k.top + m), paddingBottomRight: L.point(m, k.bottom + m) };
};
/** Popup auto-pan paddings: clear of the controls over the map as they are now. */
const POP_PAD = () => {
  const k = mapCover(0);
  return { autoPanPaddingTopLeft: L.point(20, k.top + 20), autoPanPaddingBottomRight: L.point(20, k.bottom + 20) };
};
/** Is the map already zoomed in to these bounds (as far as fitting them allows)? */
function isFramed(bounds) {
  const p = FIT_PAD(), fit = Math.min(map.getBoundsZoom(bounds, false, p.paddingTopLeft.add(p.paddingBottomRight)), 17);
  return map.getZoom() >= fit - 0.25 && map.getBounds().contains(bounds.getCenter());
}
/** Zoom in to a solar farm: fit it first; once it is framed, each double-click goes one step closer around the click. */
function zoomInOn(bounds, latlng) {
  if (!isFramed(bounds)) map.flyToBounds(bounds, { ...FIT_PAD(), maxZoom: 17, duration: 0.7 });
  else map.flyTo(latlng, Math.min(map.getZoom() + 1, map.getMaxZoom()), { duration: 0.4 });
}

function solarMode(bounds) {
  const z = map.getZoom();
  if (z >= ZOOM.detail || (z >= ZOOM.detailLoaded && S.hasSolar(tilesIn(bounds.pad(TILE_PAD))))) return "detail";
  return z >= ZOOM.solar ? "all" : z >= ZOOM.plants ? "plants" : null;
}
function swapSolar(group, mode, box) {
  if (view.solar?.group) solarLayer.removeLayer(view.solar.group);
  if (group) solarLayer.addLayer(group);
  view.solar = { mode, box, group };
}
let solarPts = null;
async function solarPoints() {
  if (!solarPts) { const t = await once("solar_points.json"); solarPts = t.rows; }
  return solarPts;
}
/** Draw mapped solar for the current view (see ZOOM). Hidden while labelling in Review mode, or when switched off. */
async function refreshSolar() {
  if (!S) return;
  if (!$("l-solar").checked || state.solarHidden) { if (map.hasLayer(solarLayer)) map.removeLayer(solarLayer); return; }
  if (!map.hasLayer(solarLayer)) solarLayer.addTo(map);
  const bounds = map.getBounds(), mode = solarMode(bounds), box = bounds.pad(mode === "detail" ? TILE_PAD : VIEW_PAD), cur = view.solar;
  if (cur && cur.mode === mode && (!mode || cur.box.contains(bounds))) return;
  const tok = ++solarToken;
  if (!mode) { swapSolar(null, null, box); return; }
  try {
    if (mode === "detail") await S.ensureSolar(tilesIn(box)); else await solarPoints();
  } catch {
    if (tok === solarToken) toast("Mapped solar could not load for this area. Check the connection and move the map to try again.");
    return;
  }
  if (tok !== solarToken) return;
  if (mode === "detail") drawSolarDetail(box); else drawSolarOverview(mode, box);
}
function drawSolarOverview(mode, box) {
  const g = L.layerGroup(), s = box.getSouth(), n = box.getNorth(), w = box.getWest(), e = box.getEast();
  for (const [lat, lon, plant] of solarPts) {
    if ((mode === "plants" && !plant) || lat < s || lat > n || lon < w || lon > e) continue;
    L.circleMarker([lat, lon], plant
      ? { renderer: overviewCanvas, interactive: false, radius: 4.5, weight: 2, color: "#3aa0ff", fillColor: "#0d1b33", fillOpacity: 1 }
      : { renderer: overviewCanvas, interactive: false, radius: 2.6, weight: 1, color: "#bfe0ff", fillColor: "#3aa0ff", fillOpacity: 0.9 }).addTo(g);
  }
  solarMarkers.clear(); outlineByKey.clear(); solarOutlines = null;
  swapSolar(g, mode, box);
}
function drawSolarDetail(box) {
  const keys = tilesIn(box), names = S.names;
  const all = S.rows("solar", keys), rows = all.filter((s) => box.contains([s.lat, s.lon]));
  const kindOf = new Map(all.map((s) => [`${s.type}/${s.id}`, s.kind]));
  const bySite = new Map();
  for (const s of rows) if (s.kind === "plant" && s.site != null) bySite.set(s.site, [...(bySite.get(s.site) || []), s]);
  const g = L.layerGroup();
  solarMarkers.clear(); outlineByKey.clear();
  // outlines first (below the icons): the real shape of each plant or panel array, from OpenStreetMap
  const feats = S.solarOutlines(keys).features.filter((f) => featureBounds(f).intersects(box));
  solarOutlines = L.geoJSON({ type: "FeatureCollection", features: feats }, {
    pane: "solar", interactive: false,
    style: (f) => (kindOf.get(`${f.properties.type}/${f.properties.id}`) === "plant"
      ? { color: "#3aa0ff", weight: 1.6, fillColor: "#3aa0ff", fillOpacity: 0.18, className: "solar-outline" }
      : { color: "#7cc4ff", weight: 1, fillColor: "#3aa0ff", fillOpacity: 0.35, className: "solar-outline" }),
  });
  g.addLayer(solarOutlines);
  solarOutlines.eachLayer((l) => outlineByKey.set(`${l.feature.properties.type}/${l.feature.properties.id}`, l));
  for (const s of rows) {
    const site = s.kind === "plant" && s.site != null ? bySite.get(s.site) : null;
    const parts = site ? site.length : 1;
    const label = KIND_LABEL[s.kind] || "Solar";
    const dd = S.district(names[s.d]);
    const where = dd ? `${esc(dd.name)}, ${esc(dd.state)}` : "";
    const size = s.m2 ? ` · ${s.m2 >= 1e4 ? num(s.m2 / 1e4, 1) + " ha" : num(s.m2) + " m²"} outline` : "";
    const html = `<div class="tt">${label}${s.name ? ": " + esc(s.name) : ""}</div><div class="ts">${where}${size}${parts > 1 ? ` · mapped as ${parts} parts` : ""} · OpenStreetMap · click for link</div>`;
    const popup = `<b>${label}</b>${s.name ? "<br>" + esc(s.name) : ""}<br><span class="note">${where} · ${s.lat.toFixed(5)}, ${s.lon.toFixed(5)}${size}</span>
      <br><span class="note">${esc(POS_NOTE[s.pos] || "")}</span><br>
      ${s.type === "manual" ? "" : `<a href="${osmLink(s)}" target="_blank" rel="noopener">Open in OpenStreetMap ↗</a>`}`;
    // one icon per plant site: a plant mapped as several polygons gets its icon on the largest part only
    if (site && parts > 1 && s !== site.reduce((a, b) => ((b.m2 || 0) > (a.m2 || 0) ? b : a))) {
      solarMarkers.set(`${s.type}/${s.id}`, { row: s, marker: null });
      continue;
    }
    const m = s.kind === "plant"
      ? L.marker([s.lat, s.lon], { icon: plantIcon, pane: "solar", riseOnHover: true, keyboard: false })
      : L.circleMarker([s.lat, s.lon], { pane: "solar", bubblingMouseEvents: false, radius: 4.5, weight: 1.5, color: "#bfe0ff",
                                         fillColor: "#3aa0ff", fillOpacity: 1, className: "solar-dot" });
    m.bindTooltip(html, tip());
    // a click opens the feature's popup; in Review mode it selects the feature instead (review.js)
    m.on("click", (e) => {
      L.DomEvent.stopPropagation(e);
      if (state.review) { m.closeTooltip(); review.pickSolar(s); return; }
      if (state.draw) return;
      L.popup({ maxWidth: 300, ...POP_PAD() })
        .setLatLng([s.lat, s.lon]).setContent(popup).openOn(map);
    });
    m.on("dblclick", (e) => {
      L.DomEvent.stopPropagation(e);
      clearTimeout(state.clickTimer);
      if (state.review || state.draw) return;
      zoomInOn(solarBounds(s), e.latlng);
    });
    solarMarkers.set(`${s.type}/${s.id}`, { row: s, marker: m });
    g.addLayer(m);
  }
  swapSolar(g, "detail", box);
}

// ---- cities and towns (cities.json, loaded after the first paint)
let cityRows = null;
async function loadCities() {
  if (!cityRows) {
    const t = await once("cities.json"), c = t.cols;
    cityRows = t.rows.map((r) => Object.fromEntries(c.map((k, i) => [k, r[i]])));
  }
  return cityRows;
}
function installsHTML(dd) {
  const tr = ST[dd.state]?.tracker || {};
  if (!dd.rank_unit) return `<div style="margin-top:4px" class="ts"><b>${esc(dd.name)}</b> district is not listed by the ${TRACKER}: no installation numbers (unknown, not zero).</div>`;
  const where = dd.unit_shared ? `<b>${esc(unitTitle(dd.rank_unit, dd.state))}</b> (${dd.unit_districts.length} districts the tracker counts as one)` : `<b>${esc(dd.name)} district</b>`;
  return `<div style="margin-top:4px"><span class="tn">${num(dd.installs)}</span> rooftop systems installed in ${where}</div>
    <div class="ts">${TRACKER}, ${dateTxt(tr.as_on || S.meta.as_on.tracker)}. Counts per city are not published, so this is the ${dd.unit_shared ? "unit's" : "district"} total.</div>`;
}
function cityTip(c) {
  const dd = S.district(S.names[c.d]), mapped = c.osm_panels + c.osm_plants;
  return `<div class="tt">${esc(c.name)} <span class="ts">${c.kind} · ${esc(dd.name)}, ${esc(dd.state)}</span></div>
    <div><span class="tsolar">${mapped}</span> solar ${mapped === 1 ? "site" : "sites"} mapped within ${S.meta.city_radius_km} km
      <span class="ts">(${c.osm_panels} panel ${c.osm_panels === 1 ? "array" : "arrays"}, ${c.osm_plants} ${c.osm_plants === 1 ? "plant" : "plants"}; OpenStreetMap)</span></div>
    ${installsHTML(dd)}`;
}
async function refreshCities() {
  if (!S) return;
  const z = map.getZoom();
  if (!$("l-cities").checked || z < ZOOM.cities) { cityLayer.clearLayers(); view.cities = null; return; }
  if (!map.hasLayer(cityLayer)) cityLayer.addTo(map);
  const mode = z >= ZOOM.towns ? "towns" : z >= ZOOM.cityLabels ? "labels" : "cities";
  const bounds = map.getBounds(), box = bounds.pad(VIEW_PAD);
  if (view.cities && view.cities.mode === mode && view.cities.box.contains(bounds)) return;
  const tok = ++cityToken;
  try { await loadCities(); } catch { if (tok === cityToken) toast("City names could not load."); return; }
  if (tok !== cityToken) return;
  cityLayer.clearLayers();
  for (const c of cityRows) {
    if ((c.kind === "town" && mode !== "towns") || !box.contains([c.lat, c.lon])) continue;
    const m = L.circleMarker([c.lat, c.lon], { pane: "cities", bubblingMouseEvents: false, radius: c.kind === "city" ? 5.5 : 3.8, weight: 2,
                                               color: "#1b2436", fillColor: "#ffffff", fillOpacity: 1, className: `city-dot ${c.kind}` });
    m.bindTooltip(() => cityTip(c), tip());
    pinnable(m, c.lat, c.lon, `${c.name} (${c.kind}, ${dName(S.names[c.d])})`);
    cityLayer.addLayer(m);
    if (c.kind === "city" && mode !== "cities") {
      cityLayer.addLayer(L.marker([c.lat, c.lon], { pane: "cities", interactive: false, keyboard: false,
        icon: L.divIcon({ className: "city-label", html: `<span style="position:relative;left:9px;top:-8px;white-space:nowrap">${esc(c.name)}</span>`, iconSize: [0, 0] }) }));
    }
  }
  view.cities = { mode, box };
}

// ---- substations (subs.json: every OSM substation the farm screening uses)
async function refreshSubs() {
  if (!S) return;
  const z = map.getZoom();
  if (!$("l-subs").checked || z < ZOOM.subs) { subsLayer.clearLayers(); view.subs = null; return; }
  if (!map.hasLayer(subsLayer)) subsLayer.addTo(map);
  const bounds = map.getBounds(), box = bounds.pad(VIEW_PAD);
  if (view.subs && view.subs.box.contains(bounds)) return;
  const tok = ++subsToken;
  try { await S.ensureSubs(); } catch { if (tok === subsToken) toast("Substations could not load."); return; }
  if (tok !== subsToken) return;
  subsLayer.clearLayers();
  for (const s of S.subs) {
    if (!box.contains([s.lat, s.lon])) continue;
    subsLayer.addLayer(L.circleMarker([s.lat, s.lon], { pane: "solar", bubblingMouseEvents: false, radius: 3, weight: 1, color: "#ffd84d",
                                                         fillColor: "#5a4a00", fillOpacity: 1, className: "sub-dot" })
      .bindTooltip(`<div class="tt">Substation${s.name ? ": " + esc(s.name) : ""}</div><div class="ts">${s.kv ? s.kv + " kV · " : ""}OpenStreetMap</div>`, tip()));
  }
  view.subs = { box };
}

/** What each layer toggle says about the zoom it needs (the Map layers bar), and the legend's matching line. */
function zoomHints() {
  const z = map.getZoom(), sm = S ? solarMode(map.getBounds()) : null;
  const solar = !sm ? "Zoom in to see mapped solar." : sm === "plants" ? "Plants only at this zoom: zoom in for every panel array."
    : sm === "all" ? "Points only: zoom in for names, outlines and links." : "";
  const cities = z < ZOOM.cities ? "Zoom in to see cities." : z < ZOOM.towns ? "Cities only: zoom in for towns." : "";
  const subs = z < ZOOM.subs ? "Zoom in to see substations." : "";
  for (const [id, t] of [["zh-solar", solar], ["zh-cities", cities], ["zh-subs", subs]]) { $(id).textContent = t; $(id).hidden = !t; }
  const lz = $("legend-zoom");
  lz.textContent = $("l-solar").checked && solar ? solar : "";
}
let lastThin = null;
function refreshView() {
  if (!S) return;
  if (thin() !== lastThin) { lastThin = thin(); restyleDistricts(); }
  zoomHints();
  refreshSolar(); refreshCities(); refreshSubs();
}
map.on("moveend", refreshView);

// ---------------------------------------------------------------- click / double-click
// Click (tap) = a pin with that spot's exact coordinates and the analysis menu. Double-click (double-tap) a district = all of
// its rooftop and solar-farm possibilities at once. A click waits CLICK_DELAY ms, so a double-click does not also drop a pin.
// Review mode handles its own clicks (review.js).
function onSingle(lat, lon, label) {
  if (state.draw) { drawClick(lat, lon); return; }   // the custom-area tool places corners at once
  if (!S || state.review) return;
  clearTimeout(state.clickTimer);
  state.clickTimer = setTimeout(() => { firstUse(); pickPoint(lat, lon, label); }, CLICK_DELAY);
}
function onDouble(lat, lon) {
  clearTimeout(state.clickTimer);
  if (state.draw) { if (state.draw.tool === "free") finishFree(); return; }
  if (!S || state.review) return;
  firstUse();
  const sol = solarOutlineAt(lat, lon);
  if (sol) { zoomInOn(solarBounds(sol), L.latLng(lat, lon)); return; }   // on a solar farm: zoom in, not out to the district
  const d = districtAt(lat, lon);
  if (!d) { toast(`${outsideMessage(S.meta)} India & State Totals (left panel) shows the totals for India.`, 6000); return; }
  showDistrictSolar(d);
}
map.on("click", (e) => onSingle(e.latlng.lat, e.latlng.lng));
map.on("dblclick", (e) => onDouble(e.latlng.lat, e.latlng.lng));
/** A marker that pins its own point when clicked (not the pixel under the mouse); a double-click on it still opens the district. */
function pinnable(layer, lat, lon, label) {
  layer.on("click", (e) => { L.DomEvent.stopPropagation(e); onSingle(lat, lon, label); });
  layer.on("dblclick", (e) => { L.DomEvent.stopPropagation(e); onDouble(e.latlng.lat, e.latlng.lng); });
  return layer;
}

function pickPoint(lat, lon, label) {
  const district = districtAt(lat, lon);
  if (!district) { toast(outsideMessage(S.meta), 6000); return; }
  // an open circle analysis is closed; a district view stays, so its roofs and farm sites can be clicked one by one
  if (state.sheet === "analysis") closeSheet(); else clearAnalysis();
  placePin(lat, lon, label, district);
}

// ---------------------------------------------------------------- pin and the analysis chooser
let pinMarker = null, previewCircle = null;
const pinIcon = L.divIcon({ className: "", html: '<div class="pin"><span class="ring"></span><span class="dot"></span></div>', iconSize: [22, 22], iconAnchor: [11, 11] });
const HOUSE_SVG = `<svg viewBox="0 0 32 32"><rect width="32" height="32" rx="9" fill="rgba(245,184,61,.16)"/><path d="M7 16l9-7 9 7" fill="none" stroke="#f5b83d" stroke-width="2.2" stroke-linejoin="round"/><path d="M10 15v9h12v-9" fill="none" stroke="#f5b83d" stroke-width="2.2"/><path d="M12.5 13.2l6-4.6 4 3.1-6 4.6z" fill="#3aa0ff"/></svg>`;
const FARM_SVG = `<svg viewBox="0 0 32 32"><rect width="32" height="32" rx="9" fill="rgba(76,209,138,.16)"/><path d="M5 20l3-8h9l-3 8zM15 20l3-8h9l-3 8z" fill="#3aa0ff"/><path d="M10 20v4M20 20v4M4 25h24" stroke="#4cd18a" stroke-width="2" stroke-linecap="round"/><circle cx="24" cy="7" r="2.6" fill="#f5b83d"/></svg>`;

/** 20.296100 → 20°17′46.0″ N (rounded to a tenth of a second first, so 60.0″ never shows) */
function dms(v, pos, neg) {
  let t = Math.round(Math.abs(v) * 36000);
  const d = Math.floor(t / 36000); t -= d * 36000;
  const m = Math.floor(t / 600); t -= m * 600;
  return `${d}°${String(m).padStart(2, "0")}′${(t / 10).toFixed(1).padStart(4, "0")}″ ${v >= 0 ? pos : neg}`;
}
function copyText(text, el) {
  const done = () => toast(`Copied ${text}`);
  const manual = () => {   // no clipboard access (old browser, or not localhost / https): select it for Ctrl+C
    const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
    toast("Selected: press Ctrl+C to copy.");
  };
  if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(done, manual); else manual();
}

function placePin(lat, lon, label, district) {
  // 6 decimals = about 0.1 m, the precision the project's roof keys use
  const coord = `${lat.toFixed(6)}, ${lon.toFixed(6)}`, dd = S.district(district);
  state.pin = { lat, lon, label: label || `Point ${lat.toFixed(5)}, ${lon.toFixed(5)}`, district };
  if (!pinMarker) pinMarker = L.marker([lat, lon], { icon: pinIcon, pane: "pin", keyboard: false }).addTo(map);
  else pinMarker.setLatLng([lat, lon]);
  drawPreview();
  // the left panel shows the spot its buttons will analyse, and its coordinates (6 decimals, no trailing zeros). Written before
  // the popup opens: its auto-pan can end a flight whose pin (goTo) then drops inside this call, and that newer pin must win
  $("se-lat").value = String(+lat.toFixed(6)); $("se-lon").value = String(+lon.toFixed(6)); coordPrefixes();
  pinHint();
  const html = `<div class="pick">
    <div class="pt">${esc(label || "Coordinates")}</div>
    <div class="coord"><code id="pk-c" title="Latitude, longitude (WGS84)">${coord}</code><button class="btn cp" id="pk-copy" type="button">Copy</button></div>
    <div class="pc">${dms(lat, "N", "S")}, ${dms(lon, "E", "W")} · ${esc(dd.name)} district, ${esc(dd.state)}</div>
    <label class="rad">Radius <input type="range" id="pk-r" min="0.5" max="${S.meta.max_radius_km}" step="0.5" value="${state.radius}" aria-label="Radius in km"><output id="pk-o">${state.radius} km</output></label>
    <button class="go rooftop" data-mode="rooftop">${HOUSE_SVG}<span><b>Rooftop solar</b><small>Which homes and buildings here can take panels</small></span></button>
    <button class="go farm" data-mode="farm">${FARM_SVG}<span><b>Solar farm</b><small>Empty land for a ground-mounted plant, and its kWh</small></span></button>
    <div class="pk-load" role="status" hidden><span class="spin sm"></span><span class="pk-lt"></span></div>
  </div>`;
  pinMarker.unbindPopup().bindPopup(html, { minWidth: 270, maxWidth: 300, ...POP_PAD() }).openPopup();
}
function clearPin() {
  const pin = state.pin;
  map.closePopup();
  if (pinMarker) { map.removeLayer(pinMarker); pinMarker = null; }
  if (previewCircle) { map.removeLayer(previewCircle); previewCircle = null; }
  state.pin = null;
  // the coordinate fields still showing the pin's coordinates go with it; coordinates the user typed stay
  if (samePoint(typedCoords(), pin)) { $("se-lat").value = $("se-lon").value = ""; coordPrefixes(); }
  pinHint();
}
map.on("popupclose", () => { state.popupOpen = false; });
map.on("popupopen", (e) => {
  state.popupOpen = true;
  const el = e.popup.getElement();
  const c = el.querySelector("#pk-c");
  el.querySelector("#pk-copy")?.addEventListener("click", () => copyText(c.textContent, c));
  el.querySelector("[data-custom]")?.addEventListener("click", () => startDraw());
  L.DomEvent.disableClickPropagation(el);
  const r = el.querySelector("#pk-r");
  if (!r) return;
  r.addEventListener("input", () => setRadius(+r.value));
  el.querySelectorAll(".go").forEach((b) => b.addEventListener("click", () => runAnalysis(b.dataset.mode)));
});
function drawPreview() {
  if (!state.pin || state.result) return;
  const ll = [state.pin.lat, state.pin.lon];
  if (!previewCircle) previewCircle = L.circle(ll, { radius: state.radius * 1000, pane: "analysis", color: "#f5b83d", weight: 1.5, dashArray: "5 6", fillOpacity: 0.04, interactive: false }).addTo(map);
  else previewCircle.setLatLng(ll).setRadius(state.radius * 1000);
}
/** One radius for the left panel's slider, the pin popup's slider and the dashed preview circle. */
function setRadius(v) {
  state.radius = v;
  const r = $("se-radius");
  if (+r.value !== v) r.value = v;
  r.style.setProperty("--fill", `${((v - +r.min) / ((+r.max - +r.min) || 1)) * 100}%`);
  $("se-rval").textContent = `${v} km`;
  const pk = document.querySelector(".leaflet-popup #pk-r");
  if (pk && +pk.value !== v) pk.value = v;
  const po = document.querySelector(".leaflet-popup #pk-o");
  if (po) po.textContent = `${v} km`;
  drawPreview(); pinHint();
}
/** The left panel says which spot its analysis buttons will use, or how to pick one. */
function pinHint() {
  $("se-pin-hint").innerHTML = state.pin
    ? `Pinned: <b>${esc(state.pin.label)}</b>. The buttons analyse ${state.radius} km around it.`
    : "Pick a spot first: click the map, search a place or enter coordinates.";
}
/** N/S and E/W beside the coordinate inputs. */
function coordPrefixes() {
  $("se-lat-p").textContent = +$("se-lat").value < 0 ? "S" : "N";
  $("se-lon-p").textContent = +$("se-lon").value < 0 ? "W" : "E";
}

// ---------------------------------------------------------------- analysis (a circle around the pin)
let resultLayer = null;
function clearAnalysis() {
  if (resultLayer) { map.removeLayer(resultLayer); resultLayer = null; }
  state.result = null; state.mode = null;
  if (!state.dview && !state.custom) $("legend-extra").innerHTML = "";
}
/** Analyse the circle around the pin. The tiles it needs (and the substations) are loaded first, with a loading line. */
async function runAnalysis(mode) {
  if (!state.pin) return;
  const pin = state.pin, r = state.radius;
  const pop = pinMarker?.getPopup()?.getElement();
  let w = null;
  const busy = (on, msg = "") => {
    pop?.querySelectorAll(".go").forEach((b) => { b.disabled = on; });
    const l = pop?.querySelector(".pk-load");
    if (l) { l.hidden = !on || !msg; l.querySelector(".pk-lt").textContent = msg; }
    // the left panel's buttons and the header's status pill say the same
    for (const id of ["se-rooftop", "se-farm"]) $(id).disabled = on;
    if (on) w = startWork(msg || (mode === "farm" ? "Finding solar farm land…" : "Analysing rooftops…")); else endWork(w);
  };
  const keys = S.tilesForCircle(pin.lat, pin.lon, r);
  const t0 = performance.now();
  busy(true, S.hasTiles(keys) && S.subs ? "" : loadingText(keys, !S.subs));
  let a;
  try {
    [a] = await Promise.all([analyseAreaAt(S, pin.lat, pin.lon, r, { hidden: hiddenKeys() }), hideConfig().catch(() => null)]);
  } catch {
    toast("The roof and land data for this area could not load. Check the connection and try again."); busy(false); return;
  }
  busy(false);
  if (state.pin !== pin) return;                                    // the user moved on while the data loaded
  if (!a.ok) { toast(a.reason, 5000); return; }
  map.closePopup();
  clearDistrictView(); clearAnalysis(); selectDistrict(pin.district);
  districtLayer.eachLayer((l) => { l.closeTooltip(); if (l.feature.properties.district !== state.selected) l.setStyle(distStyle()); });
  if (previewCircle) { map.removeLayer(previewCircle); previewCircle = null; }
  drawResult(a, mode);
  perf.lastAnalysisMs = performance.now() - t0;
  requestAnimationFrame(() => setTimeout(() => { perf.lastPaintMs = performance.now() - t0; }));   // after the browser painted it
  map.flyToBounds(L.latLng(a.lat, a.lon).toBounds(a.r_km * 2000 * 1.05), { ...FIT_PAD(0.55), duration: 0.8, maxZoom: 15 });
}

function drawResult(a, mode) {
  state.result = a; state.mode = mode;
  resultLayer = L.layerGroup().addTo(map);
  const color = mode === "farm" ? "#4cd18a" : "#f5b83d";
  L.circle([a.lat, a.lon], { radius: a.r_km * 1000, pane: "analysis", color, weight: 2, dashArray: "6 6", fillColor: color, fillOpacity: 0.04, interactive: false }).addTo(resultLayer);
  if (mode === "farm") drawFarm(a); else drawRooftop(a);
  showAnalysis();
}
/** Same circle again after a roof was hidden or un-hidden, without moving the map. */
async function refreshAnalysis() {
  if (!state.result) return;
  const { lat, lon, r_km } = state.result, mode = state.mode, was = state.result;
  const a = await analyseAreaAt(S, lat, lon, r_km, { hidden: hiddenKeys() });
  if (!a.ok || state.result !== was) return;
  map.closePopup(); clearAnalysis(); drawResult(a, mode);
}

// ---------------------------------------------------------------- large roofs hidden by hand (greenhouses, farm sheds)
// The data already leave off long, narrow greenhouse and farm-shed shapes (app/model.py, shed rule). The rest are hidden by a
// person who checked the roof on satellite imagery. A hide works at once in this browser (localStorage). The downloaded file
// replaces app/data/roof_exclusions.csv; after python src/build_site.py the roof is gone for everyone.
const LS_HIDDEN = "ism-roof-hidden", LS_WHO = "ism-checker";   // the checker's name is shared with Review mode
const HIDE_IMAGERY = "Esri World Imagery";
const REASON_TXT = { greenhouse: "Greenhouse, polyhouse or shade-net", farm_shed: "Poultry or other farm shed", not_a_building: "Not a building" };
const lsGet = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode: kept until reload */ } };
let hiddenRoofs = lsGet(LS_HIDDEN, []);
let hideCfg = null;
/** The hidden-roof file's columns, reasons and committed rows (review.json "roof_exclusions"), once. */
async function hideConfig() { if (!hideCfg) hideCfg = (await once("review.json")).roof_exclusions; return hideCfg; }
const hideKey = (r) => roofKey(r.district, r.lat, r.lon, r.area_in_meters);
/** Roofs hidden in this browser, as analysis.js wants them (a Set of roof keys). Committed ones are gone from the data already. */
const hiddenKeys = () => new Set(hiddenRoofs.map(hideKey));
const committedHides = () => (hideCfg ? hideCfg.rows.map((r) => Object.fromEntries(hideCfg.columns.map((c, i) => [c, r[i]]))) : []);
/** Hides made in this browser that are not yet in the shared file (only for districts of this map's data). */
function pendingHides() {
  const done = new Set(committedHides().map(hideKey));
  return hiddenRoofs.filter((r) => !done.has(hideKey(r)) && S.dIndex.has(r.district));
}
const onSatellite = () => document.querySelector('[data-base="sat"]').getAttribute("aria-checked") === "true";
function hideRoofHTML(b) {
  const who = lsGet(LS_WHO, "");
  const reasons = (hideCfg?.reasons || Object.keys(REASON_TXT))
    .map((r) => `<button class="btn hr-go" data-reason="${esc(r)}">${esc(REASON_TXT[r] || r)}</button>`).join("");
  return `<div class="hide-roof">
    <div class="pt">Large roof · ${num(b.a)} m²</div>
    <div class="pc">Not a roof that can take panels? Look at it on the satellite view first, then hide it.</div>
    ${onSatellite() ? "" : `<button class="btn primary hr-sat">Switch to satellite view</button>`}
    <label class="rv-f"><span>Checked by (your name)</span><input class="hr-who" value="${esc(who)}" autocomplete="name"></label>
    <div class="hr-why">Hide it as:</div><div class="hr-reasons">${reasons}</div></div>`;
}
function bindHideRoof(el, b) {
  // stop clicks here: a button removed by its own click has no parents left, and Leaflet would then take it for a map click
  L.DomEvent.disableClickPropagation(el);
  L.DomEvent.on(el, "click", L.DomEvent.stopPropagation);
  el.querySelector(".hr-sat")?.addEventListener("click", (e) => { setBase("sat"); e.currentTarget.hidden = true; });
  el.querySelectorAll(".hr-go").forEach((btn) => btn.addEventListener("click", () => {
    const who = el.querySelector(".hr-who").value.trim();
    if (!onSatellite()) { toast("Switch to the satellite view and look at the roof before hiding it."); return; }
    if (!who) { toast("Type your name: every hidden roof records who checked it."); el.querySelector(".hr-who").focus(); return; }
    lsSet(LS_WHO, who);
    const district = S.names[b.d], key = roofKey(district, b.lat, b.lon, b.a);
    hiddenRoofs = hiddenRoofs.filter((r) => hideKey(r) !== key);
    hiddenRoofs.push({ district, lat: b.lat, lon: b.lon, area_in_meters: b.a, reason: btn.dataset.reason, checker: who,
                       imagery: HIDE_IMAGERY, imagery_date: "unknown", notes: "" });
    lsSet(LS_HIDDEN, hiddenRoofs);
    refreshAnalysis();
    toast(`Hidden as "${REASON_TXT[btn.dataset.reason] || btn.dataset.reason}". Download the list from the panel to share it.`);
  }));
}
function downloadHides() {
  if (!hideCfg) { toast("The roof data are still loading."); return; }
  const rows = [...committedHides(), ...pendingHides()]
    .map((r) => ({ ...r, lat: (+r.lat).toFixed(6), lon: (+r.lon).toFixed(6), area_in_meters: (+r.area_in_meters).toFixed(1) }));
  download("roof_exclusions.csv", toCSV(hideCfg.columns, rows));
}
function undoHide() {
  const last = pendingHides().at(-1);
  if (!last) return;
  const k = hideKey(last);
  hiddenRoofs = hiddenRoofs.filter((r) => hideKey(r) !== k);
  lsSet(LS_HIDDEN, hiddenRoofs);
  refreshAnalysis();
  toast("The last hidden roof is back.");
}

const RAMP = ["#4a3a12", "#7a5a12", "#b07d14", "#e3a520", "#ffd166"];
function rampFor(values) {
  const v = values.filter((x) => x > 0).sort((p, q) => p - q);
  const q = (f) => v[Math.min(v.length - 1, Math.floor(f * v.length))] || 0;
  const cuts = [q(0.2), q(0.4), q(0.6), q(0.8)];
  return (x) => RAMP[cuts.filter((c) => x > c).length];
}
const dot = (c) => `<span class="k-sq" style="background:${c};border:2px solid #fff;border-radius:50%;width:11px;height:11px"></span>`;
function roofTip(b) {
  return `<div class="tt">Large roof · ${num(b.a)} m²</div><div>About <b>${num(b.kwp)} kW</b> of panels · ${kwh(b.mwh * 1000)} a year</div>
    <div class="ts">#${b.r} largest in ${esc(dName(S.names[b.d]))} · ${b.k ? "solar mapped on or next to it (OSM)" : "no solar mapped in OSM (it may still have panels)"}</div>
    <div class="ts">A candidate from satellite building outlines, not checked on the ground.</div>`;
}

function drawRooftop(a) {
  const g = S.grid.grid_deg;
  // a cell cut by a district boundary has one row per district: draw it once
  const byId = new Map();
  for (const c of a.cells) {
    const o = byId.get(c.id) || { ...c, cand: 0, home: 0, kwp: 0, mwh: 0 };
    o.cand += c.cand; o.home += c.home; o.kwp += c.kwp; o.mwh += c.mwh; byId.set(c.id, o);
  }
  const cells = [...byId.values()], col = rampFor(cells.map((c) => c.home));
  for (const c of cells) {
    L.rectangle([[c.lat - g / 2, c.lon - g / 2], [c.lat + g / 2, c.lon + g / 2]],
      { pane: "analysis", weight: 0.6, color: "rgba(0,0,0,.35)", fillColor: col(c.home), fillOpacity: 0.6, bubblingMouseEvents: false })
      .bindTooltip(() => `<div class="tt">About 1.1 km square</div>
        <div><span class="tn">${num(c.home)}</span> home-size roofs</div>
        <div class="ts">${num(c.cand - c.home)} larger roofs · up to ${num(c.kwp / 1000, 2)} MW · ${kwh(c.mwh * 1000)} a year</div>`, { ...tip(), sticky: true })
      .addTo(resultLayer);
  }
  for (const b of a.big) {
    const withHide = (layer) => layer.bindTooltip(() => roofTip(b) + `<div class="ts">Click to hide it if it is a greenhouse or farm shed.</div>`, tip())
      .bindPopup(() => hideRoofHTML(b), { minWidth: 250, maxWidth: 280 })
      .on("popupopen", (e) => { layer.closeTooltip(); bindHideRoof(e.popup.getElement(), b); }).addTo(resultLayer);
    withHide(L.rectangle([[b.y0, b.x0], [b.y1, b.x1]], { pane: "analysis", weight: 1.5, color: "#ff9f43", fillColor: "#ff9f43", fillOpacity: 0.25, bubblingMouseEvents: false }));
    withHide(L.circleMarker([b.lat, b.lon], { pane: "analysis", radius: 5, weight: 2, color: "#fff", fillColor: b.k ? "#3aa0ff" : "#ff9f43", fillOpacity: 1, bubblingMouseEvents: false }));
  }
  $("legend-extra").innerHTML = `<div class="lgd"><span class="k-sq" style="background:linear-gradient(90deg,${RAMP.join(",")})"></span>Home-size roofs per 1.1 km square (darker = few, brighter = many)</div>
    <div class="lgd">${dot("#ff9f43")}Large roof (≥ ${S.meta.grid.big_min_m2} m²), no solar mapped</div>
    <div class="lgd">${dot("#3aa0ff")}Large roof with solar mapped (OSM)</div>
    <div class="lgd">${dot("var(--sun)")}Your pin: centre of the circle</div>`;
}

const WHY = { crop: "have too much cropland", slope: "too steep", substation: "too far from a substation", protected: "touch a protected area", plant: "next to an existing plant", size: "too small" };
const PRIVATE_COLOR = "#c39bff";
// Ownership comes only from OpenStreetMap tags (src/farm_ownership.py); anything untagged is "not known", never assumed.
function ownership(f) {
  const at = f.own_at === "centre" ? " (at the site's centre point)" : "";
  const parts = [];
  if (f.priv > 0) parts.push(`<b class="own-priv">Private property</b> on ${f.own_at === "centre" ? "this site" : num(f.priv) + "% of the site"}${at}`);
  if (f.pub > 0) parts.push(`<b>Government / public land</b> on ${f.own_at === "centre" ? "this site" : num(f.pub) + "% of the site"}${at}`);
  if (!parts.length) return { text: "Ownership not known: check the plots in the state land records", ev: "", priv: false };
  return { text: parts.join(" · "), ev: `OpenStreetMap: ${esc(f.own_ev)}`, priv: f.priv > 0 };
}
function farmTip(f) {
  const own = ownership(f), dd = S.district(S.names[f.d]);
  return `<div class="tt">Solar farm candidate · ${num(f.ha, 1)} ha</div>
    <div>About <b>${num(f.mw, 1)} MW</b> · <b>${kwh(f.gwh * 1e6)}</b> a year</div>
    <div class="ts">Slope (90th pct.) ${num(f.slope, 1)}% · ${num(f.sub_km, 1)} km to a ${f.kv ? f.kv + " kV " : ""}substation · ${esc(dd.name)}, ${esc(dd.state)}</div>
    <div class="ts">Cropland ${num(f.crop, 1)}% of the land cover (satellite, 2021)</div>
    <div>${own.text}</div>${own.ev ? `<div class="ts">${own.ev}</div>` : ""}
    <div class="ts">${f.shape ? "Outline = the site's own 1-ha cells." : "Exact outline not available: marker only."}</div>`;
}
const farmIconOf = (c) => L.divIcon({ className: "plant-ic farm-ic", html: PLANT_SVG.replaceAll("#3aa0ff", c), iconSize: [24, 24], iconAnchor: [12, 12] });
const FARM_ICON = farmIconOf("#4cd18a"), PRIV_ICON = farmIconOf(PRIVATE_COLOR);
/** A candidate site (outline + icon). Clicking it zooms to the site and offers the custom solar area tool. Returns the icon. */
function drawFarmSite(f, layer) {
  const own = ownership(f), col = own.priv ? PRIVATE_COLOR : "#4cd18a";
  const html = () => farmTip(f) + `<div class="ts">Click to zoom in and draw your own solar area.</div>`;
  const hit = (l) => l.on("click", (e) => {
      L.DomEvent.stopPropagation(e);
      if (state.draw) return;
      clearTimeout(state.clickTimer);
      state.clickTimer = setTimeout(() => zoomToFarm(f), CLICK_DELAY);   // a double-click cancels this
    }).on("dblclick", (e) => {
      L.DomEvent.stopPropagation(e);
      clearTimeout(state.clickTimer);
      if (state.draw) return;
      if (isFramed(farmBounds(f))) zoomInOn(farmBounds(f), e.latlng); else zoomToFarm(f);   // zoom in, never out to the district
    });
  if (f.shape) {
    hit(L.polygon(f.shape, { pane: "analysis", weight: 2, color: col, fillColor: col, fillOpacity: 0.22, dashArray: own.priv ? "6 4" : null, bubblingMouseEvents: false })
      .bindTooltip(html, { ...tip(), sticky: true })).addTo(layer);
  }
  const m = L.marker([f.lat, f.lon], { icon: own.priv ? PRIV_ICON : FARM_ICON, pane: "solar", keyboard: false }).bindTooltip(html, tip());
  hit(m).addTo(layer);
  return m;
}
/** Zoom to a candidate site, then a popup with its coordinates and the "Custom solar area" button. */
let farmZoomN = 0;
function zoomToFarm(f) {
  clearTimeout(state.clickTimer);
  map.closePopup();
  map.flyToBounds([[f.y0, f.x0], [f.y1, f.x1]], { ...FIT_PAD(0.45), maxZoom: 17, duration: 0.8 });
  // the popup opens when the flight ends, unless by then the user has moved on: another site, the panel closed, another analysis
  const n = ++farmZoomN, ctx = state.result || state.dview;
  let shown = false;
  const show = () => {
    map.off("moveend", show);
    if (shown) return;
    shown = true;
    if (state.draw || n !== farmZoomN || (state.result || state.dview) !== ctx) return;
    const coord = `${f.lat.toFixed(6)}, ${f.lon.toFixed(6)}`, dd = S.district(S.names[f.d]);
    L.popup({ minWidth: 260, maxWidth: 290, ...POP_PAD() })
      .setLatLng([f.lat, f.lon]).setContent(`<div class="pick">
        <div class="pt">Solar farm candidate · ${num(f.ha, 1)} ha</div>
        <div class="coord"><code id="pk-c" title="Latitude, longitude (WGS84)">${coord}</code><button class="btn cp" id="pk-copy" type="button">Copy</button></div>
        <div class="pc">${dms(f.lat, "N", "S")}, ${dms(f.lon, "E", "W")} · ${esc(dd.name)} district, ${esc(dd.state)} · about ${num(f.mw, 1)} MW, ${kwh(f.gwh * 1e6)} a year</div>
        <button class="go farm" data-custom="1">${FARM_SVG}<span><b>Custom solar area</b><small>Draw rectangles or free shapes: land, panel area and kWh</small></span></button>
      </div>`).openOn(map);
  };
  map.once("moveend", show);
  setTimeout(show, 1300);   // in case the map was already there and did not move
}

// ---------------------------------------------------------------- custom solar area: draw rectangles or free shapes
// Opened from a farm site's popup, or from the "Draw your own solar area" button of the Solar farm and district panels.
// Rectangle: press and drag with the mouse (or click one corner, then the opposite corner; on a touch screen tap the two
// corners). While the rectangle tool is on, a mouse drag draws instead of moving the map: hold Space and drag to move it.
// Free form: click each corner, then click the first corner again, double-click, or press Enter. The tool stays on after
// each shape until Done (or Esc). Shapes may not overlap or cross themselves (land would be counted twice or wrongly).
// Zooming out is limited while drawing. A drawn shape needs no tiles: only its district's sunshine (meta.json).
const DRAW_MIN_ZOOM = 12;            // about 10 km across the screen: the widest view in which corners can still be placed well
const SNAP_PX = 10;                  // a click this close to the first corner closes a free shape
let zoomWarnAt = 0;
function warnZoom() {
  if (Date.now() - zoomWarnAt < 2500) return;
  zoomWarnAt = Date.now();
  toast("You can't zoom out further while drawing. Press Done to leave the drawing tool, then zoom out.", 3500);
}
function onWheelDraw(e) { if (state.draw && e.deltaY > 0 && map.getZoom() <= map.getMinZoom() + 1e-6) warnZoom(); }
// Was focus last moved with the keyboard (Tab)? Then Space and Enter press the focused button, as they normally do.
let kbNav = false;
document.addEventListener("keydown", (e) => { if (e.key === "Tab") kbNav = true; }, true);
document.addEventListener("pointerdown", () => { kbNav = false; }, true);
const typing = () => {               // a text field has focus: keys are typing, not drawing keys (a checkbox is not typing)
  const a = document.activeElement;
  if (!a) return false;
  if (a.tagName === "INPUT") return !/^(checkbox|radio|range|button|submit|reset|color|file|image)$/i.test(a.type);
  return /^(TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable;
};
const outsideMap = (f) => f && f !== document.body && !map.getContainer().contains(f);
function onKeyDraw(e) {
  if (!state.draw || typing()) return;
  if ((e.key === " " || e.code === "Space") && state.draw.tool === "rect") {   // hold Space to move the map with the mouse
    const f = document.activeElement;
    if (outsideMap(f)) {
      if (kbNav) return;             // a keyboard user pressing the focused button (Done, Free form, ...)
      f.blur();                      // a button last clicked with the mouse: Space moves the map instead of pressing it again
    }
    e.preventDefault();
    if (!state.draw.panKey) { state.draw.panKey = true; map.getContainer().classList.add("pan-key"); }
    return;
  }
  if ((e.key === "-" || e.key === "_") && map.getZoom() <= map.getMinZoom() + 1e-6) warnZoom();
  else if (e.key === "Enter" && state.draw.tool === "free" && !(kbNav && outsideMap(document.activeElement))) { e.preventDefault(); finishFree(); }
  else if (e.key === "Backspace" && state.draw.pts.length) { e.preventDefault(); state.draw.pts.pop(); drawPreviewShape(); renderCustom(); }
}
let pinchD = null;
function onTouchDraw(e) {            // a pinch that tries to go below the drawing zoom limit
  if (!state.draw || e.touches.length !== 2) { pinchD = null; return; }
  const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
  if (pinchD !== null && d < pinchD - 8 && map.getZoom() <= map.getMinZoom() + 1e-6) warnZoom();
  pinchD = d;
}
function onKeyUpDraw(e) {
  if (state.draw && (e.key === " " || e.code === "Space")) releasePanKey();
}
function releasePanKey() {
  if (state.draw) state.draw.panKey = false;
  map.getContainer().classList.remove("pan-key");
}
document.addEventListener("click", (e) => {
  if (state.draw && e.target.closest(".leaflet-control-zoom-out") && map.getZoom() <= map.getMinZoom() + 1e-6) warnZoom();
});

// Rectangle by press-and-drag (mouse or pen). The listener runs in the capture phase on pointerdown, before Leaflet sees the
// mousedown, so the map's own dragging is switched off before it can start moving the map. A press that moves less than
// DRAG_PX is an ordinary click and goes on to drawClick (the two-click rectangle). Touch keeps one-finger panning and tap-tap.
const DRAG_PX = 6;
function onDownDraw(e) {
  const d = state.draw;
  if (d) d.ignoreNextClick = false;   // a new press: its click is a real one (a click after a drag released off the map never came)
  if (!d || d.tool !== "rect" || d.panKey || e.pointerType === "touch" || e.button !== 0) return;
  if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest(".leaflet-control-container, .leaflet-popup")) return;
  map._stop();                        // as Leaflet's own drag does: end a glide or flight first, or the start corner would slide
  const at = map.mouseEventToContainerPoint(e);
  d.drag = { id: e.pointerId, x: at.x, y: at.y, start: map.containerPointToLatLng(at), moved: false, pts: d.pts };
  map.dragging.disable();
  L.DomUtil.disableTextSelection();   // Leaflet's own drag did this; without it the drag would select the labels' text
  window.addEventListener("pointermove", onDragMove, true);
  window.addEventListener("pointerup", onDragUp, true);
  window.addEventListener("pointercancel", onDragCancel, true);
}
/** The part of the map no control covers, in map pixels from the top left: above the layers bar on wide screens (the panels
 *  are beside the map, not on it), above the results sheet on phones (mapCover). */
function openMapArea() {
  const sz = map.getSize(), k = mapCover(0);
  return { w: Math.max(sz.x, 0), h: Math.max(sz.y - k.bottom - 4, 0) };
}
function dragPoint(e, g) {
  const r = map.getContainer().getBoundingClientRect(), a = openMapArea();
  // a drag may leave the map or run under the panel: hold the corner on the edge of the map you can see
  const w = g.x <= a.w ? a.w : r.width, h = g.y <= a.h ? a.h : r.height;
  const p = L.point(Math.min(Math.max(e.clientX - r.left, 0), w), Math.min(Math.max(e.clientY - r.top, 0), h));
  return { p, ll: map.containerPointToLatLng(p) };
}
function onDragMove(e) {
  const d = state.draw, g = d?.drag;
  if (!g || e.pointerId !== g.id) return;
  const { p, ll } = dragPoint(e, g);
  if (!g.moved && Math.hypot(p.x - g.x, p.y - g.y) < DRAG_PX) return;
  g.moved = true;
  d.pts = [[g.start.lat, g.start.lng]];
  drawPreviewShape([ll.lat, ll.lng]);
}
function stopDrag() {
  window.removeEventListener("pointermove", onDragMove, true);
  window.removeEventListener("pointerup", onDragUp, true);
  window.removeEventListener("pointercancel", onDragCancel, true);
  if (state.draw) state.draw.drag = null;
  map.dragging.enable();
  L.DomUtil.enableTextSelection();
}
function onDragUp(e) {
  const d = state.draw, g = d?.drag;
  if (!g || e.pointerId !== g.id) return;
  stopDrag();
  if (!g.moved) return;                       // a plain click: Leaflet's click event places a corner (drawClick)
  d.ignoreNextClick = true;           // the browser still fires a click after the drag: not a corner
  const { ll } = dragPoint(e, g), a = g.start;
  d.pts = [];
  addShape("Rectangle", [[a.lat, a.lng], [a.lat, ll.lng], [ll.lat, ll.lng], [ll.lat, a.lng]]);
}
function onDragCancel(e) {
  const d = state.draw, g = d?.drag;
  if (!g || e.pointerId !== g.id) return;
  stopDrag();
  if (g.moved) { d.pts = g.pts; drawPreviewShape(); renderCustom(); }
}
/** Esc during a drag: drop the rectangle, and do not let the release that follows place a corner. */
function cancelDrag() {
  stopDrag();
  const ignoreRelease = () => { if (state.draw) state.draw.ignoreNextClick = true; };
  window.addEventListener("pointerup", ignoreRelease, { capture: true, once: true });
  cancelShape();
}

function startDraw() {
  if (!S) { toast("The map data are still loading. Try again in a moment."); return; }
  if (state.draw) { renderCustom(); return; }   // already on
  map.closePopup();
  if (!state.custom) state.custom = { shapes: [], layer: L.layerGroup().addTo(map), n: 0 };
  state.draw = { tool: state.custom.tool || "rect", pts: [], temp: L.layerGroup().addTo(map) };
  if (map.getZoom() < DRAW_MIN_ZOOM) {
    // zoom in around the middle of the map the panel leaves uncovered, so what the user was looking at stays in view. Not
    // animated: setMinZoom below would otherwise zoom again around the centre of the whole map, which on a phone is under the panel.
    const a = openMapArea();
    map.setZoomAround(L.point(a.w / 2, a.h / 2), DRAW_MIN_ZOOM, { animate: false });
  }
  map.setMinZoom(DRAW_MIN_ZOOM);
  map.options.bounceAtZoomLimits = false;   // a pinch past the limit would otherwise throw the map far away on release
  map.getContainer().classList.add("drawing");
  map.on("mousemove", onMoveDraw);
  map.getContainer().addEventListener("wheel", onWheelDraw, { passive: true });
  map.getContainer().addEventListener("touchmove", onTouchDraw, { passive: true });
  map.getContainer().addEventListener("pointerdown", onDownDraw, true);
  document.addEventListener("keydown", onKeyDraw);
  document.addEventListener("keyup", onKeyUpDraw);
  window.addEventListener("blur", releasePanKey);
  renderCustom();
}
/** Done (keep=true): leave the tool, keep the shapes and the totals. keep=false: the panel is closing. */
function endDraw(keep) {
  if (!state.draw) return;
  if (state.draw.drag) stopDrag();
  releasePanKey();
  map.removeLayer(state.draw.temp);
  state.draw = null;
  map.setMinZoom(MIN_ZOOM);
  map.options.bounceAtZoomLimits = true;
  map.getContainer().classList.remove("drawing");
  map.off("mousemove", onMoveDraw);
  map.getContainer().removeEventListener("wheel", onWheelDraw);
  map.getContainer().removeEventListener("touchmove", onTouchDraw);
  map.getContainer().removeEventListener("pointerdown", onDownDraw, true);
  document.removeEventListener("keydown", onKeyDraw);
  document.removeEventListener("keyup", onKeyUpDraw);
  window.removeEventListener("blur", releasePanKey);
  if (keep) renderCustom();
}
function clearCustom() {
  if (state.custom) map.removeLayer(state.custom.layer);
  state.custom = null;
  if (!state.result && !state.dview) $("legend-extra").innerHTML = "";
}
function cancelShape() { state.draw.pts = []; drawPreviewShape(); renderCustom(); }
function setTool(tool) { state.custom.tool = tool; if (state.draw) { state.draw.tool = tool; cancelShape(); } }

const px = (ll) => map.latLngToContainerPoint(ll);
function drawClick(lat, lon) {
  const d = state.draw, pt = [lat, lon];
  if (d.ignoreNextClick) { d.ignoreNextClick = false; return; }   // the end of a drag
  if (d.tool === "rect") {
    if (!d.pts.length) { d.pts = [pt]; drawPreviewShape(pt); renderCustom(); return; }
    const a = d.pts[0];
    if (px(a).distanceTo(px(pt)) < 4) return;   // the second click of a double-click: keep waiting for the far corner
    d.pts = [];
    addShape("Rectangle", [[a[0], a[1]], [a[0], lon], [lat, lon], [lat, a[1]]]);
    return;
  }
  if (d.pts.length >= 3 && px(d.pts[0]).distanceTo(px(pt)) <= SNAP_PX) { finishFree(); return; }
  if (d.pts.length && px(d.pts.at(-1)).distanceTo(px(pt)) < 3) return;   // the same corner clicked twice
  d.pts.push(pt);
  drawPreviewShape(pt); renderCustom();
}
function onMoveDraw(e) { if (state.draw?.pts.length) drawPreviewShape([e.latlng.lat, e.latlng.lng]); }
function drawPreviewShape(cursor) {
  const d = state.draw;
  d.temp.clearLayers();
  if (!d.pts.length) return;
  const style = { color: "#f5b83d", weight: 2, dashArray: "5 5", fill: true, fillColor: "#f5b83d", fillOpacity: 0.12, interactive: false };
  if (d.tool === "rect") {
    if (cursor) L.rectangle([d.pts[0], cursor], style).addTo(d.temp);
    L.circleMarker(d.pts[0], { radius: 6, weight: 2, color: "#fff", fillColor: "#f5b83d", fillOpacity: 1, interactive: false }).addTo(d.temp);
  } else {
    L.polyline(cursor ? [...d.pts, cursor] : d.pts, { ...style, fill: false, dashArray: null }).addTo(d.temp);
    if (cursor && d.pts.length >= 2) L.polyline([cursor, d.pts[0]], { ...style, fill: false, opacity: 0.5 }).addTo(d.temp);
    d.pts.forEach((p, i) => L.circleMarker(p, { radius: i === 0 ? 6 : 4, weight: 2, color: "#fff", fillColor: "#f5b83d", fillOpacity: 1, interactive: false }).addTo(d.temp));
  }
}
function finishFree() {
  const d = state.draw;
  const ring = d.pts.filter((p, i, a) => i === 0 || px(p).distanceTo(px(a[i - 1])) >= 3);
  if (ring.length < 3) { toast("A free shape needs at least 3 corners. Click each corner of the land."); return; }
  if (ringSelfIntersects(ring)) { toast("The edges of this shape cross each other. Draw it again without crossing lines."); cancelShape(); return; }
  d.pts = [];
  addShape("Free shape", ring);
}
function addShape(type, ring) {
  const c = ring.reduce((s, p) => [s[0] + p[0] / ring.length, s[1] + p[1] / ring.length], [0, 0]);
  const district = districtAt(c[0], c[1]);
  if (!district) { toast(`This shape is outside every district of the data. ${outsideMessage(S.meta)}`, 6000); drawPreviewShape(); renderCustom(); return; }
  if (state.custom.shapes.some((s) => ringsOverlap(s.ring, ring))) {
    toast("This shape overlaps one you already drew, so that land would be counted twice. Draw it beside the other one.", 4000);
    drawPreviewShape(); renderCustom(); return;
  }
  const r = customSolar(S, district, polygonAreaM2(ring));
  if (!r.ok) { toast(r.reason); drawPreviewShape(); renderCustom(); return; }
  if (r.area_m2 < 1) { toast("That shape is too small to measure."); drawPreviewShape(); renderCustom(); return; }
  const n = ++state.custom.n;
  const layer = L.polygon(ring, { color: "#f5b83d", weight: 2, fillColor: "#f5b83d", fillOpacity: 0.25, interactive: false })
    .bindTooltip(`#${n} · ${areaTxt(r.area_m2)}`, { permanent: true, direction: "center", className: "shape-label", interactive: false });
  state.custom.layer.addLayer(layer);
  state.custom.shapes.push({ n, type, ring, layer, ...r });
  drawPreviewShape(); renderCustom();
}
function undoShape() { const s = state.custom.shapes.pop(); if (s) state.custom.layer.removeLayer(s.layer); renderCustom(); }
function clearShapes() { state.custom.shapes = []; state.custom.layer.clearLayers(); if (state.draw) cancelShape(); else renderCustom(); }
const areaTxt = (m2) => (m2 >= 1e4 ? `${num(m2 / 1e4, 2)} ha` : `${num(m2)} m²`);

function renderCustom() {
  const cu = state.custom, d = state.draw, shapes = cu.shapes, tool = d ? d.tool : cu.tool || "rect";
  const T = shapes.reduce((t, s) => ({ m2: t.m2 + s.area_m2, panel: t.panel + s.panel_m2, kwp: t.kwp + s.kwp, mods: t.mods + s.modules, kwh: t.kwh + s.kwh_year }),
                          { m2: 0, panel: 0, kwp: 0, mods: 0, kwh: 0 });
  const mouse = matchMedia("(any-pointer: fine)").matches;
  const finger = matchMedia("(any-pointer: coarse)").matches;   // a touch screen, perhaps beside a mouse or trackpad
  const how = tool === "rect"
    ? (mouse ? "Press and drag over the land to draw a rectangle (or click one corner, then the opposite corner). To move the map, hold <b>Space</b> and drag."
               + (finger ? " With a finger: tap two corners; a finger drag moves the map." : "")
             : "Tap one corner of the land, then the opposite corner.")
    : "Click each corner of the land. Close the shape by clicking the first corner, double-clicking or pressing Enter.";
  const step = d && d.pts.length ? (tool === "rect" ? `Now ${mouse ? "click" : "tap"} the opposite corner (${mouse ? "Esc cancels" : "tap Rectangle again to cancel"}).` : `${d.pts.length} ${d.pts.length === 1 ? "corner" : "corners"} placed · Backspace removes the last · Esc cancels`) : "";
  let html = d ? `<div class="seg" role="radiogroup" aria-label="Shape" style="margin-bottom:10px">
        <button role="radio" data-tool="rect" aria-checked="${tool === "rect"}">Rectangle</button>
        <button role="radio" data-tool="free" aria-checked="${tool === "free"}">Free form</button></div>
      <div class="card"><b>Drawing is on.</b> ${how}${step ? `<div class="ts" style="margin-top:4px">${step}</div>` : ""}
        <div class="ts" style="margin-top:4px">Draw as many shapes as you like; the tool stays on until you press Done.</div></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin:8px 0">
        ${tool === "free" && d.pts.length >= 3 ? '<button class="btn" data-cu="finish">Finish shape</button>' : ""}
        <button class="btn" data-cu="undo" ${shapes.length ? "" : "disabled"}>Undo last shape</button>
        <button class="btn" data-cu="clear" ${shapes.length ? "" : "disabled"}>Clear all</button>
        <button class="btn primary" data-cu="done">Done</button></div>`
    : `<div style="display:flex;gap:8px;margin-bottom:10px"><button class="btn primary" data-cu="more">Draw more shapes</button>
        <button class="btn" data-cu="clear" ${shapes.length ? "" : "disabled"}>Clear all</button></div>`;
  if (shapes.length) {
    html += `<div class="hero"><div class="big" style="color:var(--sun)">${kwh(T.kwh)} <small>a year</small></div>
        <div class="sub">from ${num(T.kwp / 1000, 2)} MW of panels on ${areaTxt(T.m2)} of land (${shapes.length} ${shapes.length === 1 ? "shape" : "shapes"}) · about ${kwh(T.kwh / 12)} a month</div></div>
      <div class="grid2">
        <div class="stat"><div class="v">${areaTxt(T.m2)}</div><div class="l">total land drawn (${num(T.m2)} m², ${num(T.m2 / 4046.86, 2)} acres)</div></div>
        <div class="stat sun"><div class="v">${num(T.panel)} m²</div><div class="l">solar panel area: ${num(T.mods)} modules of ${MODULE.wp} W (${num(T.panel / T.m2 * 100, 0)}% of the land)</div></div>
        <div class="stat sun"><div class="v">${num(T.kwp)} kW</div><div class="l">capacity (${num(T.kwp / 1000, 2)} MW)</div></div>
        <div class="stat sun"><div class="v">${kwh(T.kwh / 365)}</div><div class="l">a day on average</div></div></div>
      <div class="sect">Shapes</div><div class="list">` +
      shapes.map((s) => `<div class="item" style="cursor:default"><span><span class="t">#${s.n} ${s.type} · ${areaTxt(s.area_m2)}</span><br>
          <span class="s">${esc(dName(s.district))} · panels ${num(s.panel_m2)} m² · ${num(s.kwp)} kW</span></span>
          <span class="r"><b>${kwh(s.kwh_year)}</b><br><span class="s">a year</span></span></div>`).join("") + "</div>";
  } else {
    html += `<div class="note">No shapes yet. ${d ? how : "Press Draw more shapes to start."}</div>`;
  }
  const P = S.P, F = S.F, mArea = MODULE.length_m * MODULE.width_m;
  html += `<div class="warn">A first estimate for land you choose, not a site check: slope, shade, ownership, land use and the grid connection are not
      checked here. Look at the land on the satellite view and check the plots in the state land records.</div>
    <div class="src">Area on the map's sphere (WGS84 mean radius). Capacity: ${F.ha_per_mw} ha of land per MW (${esc(S.meta.farm_ha_per_mw_source)}), as the solar farm
      screening. Electricity: kW × the district's sunshine (NASA POWER, kWh/m²/day) × 365 × performance ratio ${P.performance_ratio}. Panel area: ${MODULE.wp} W modules of
      ${MODULE.length_m} × ${MODULE.width_m} m (${num(mArea, 2)} m² each), the module of the project's home-solar data (Vikram Solar PARADEA datasheet); an assumption,
      the rest of the land is spacing between rows, access and equipment.</div>`;
  openSheet("custom", "Solar area you draw", "Custom solar area", html);
  const body = $("sh-body");
  body.querySelectorAll("[data-tool]").forEach((b) => b.addEventListener("click", () => setTool(b.dataset.tool)));
  body.querySelector('[data-cu="finish"]')?.addEventListener("click", finishFree);
  body.querySelector('[data-cu="undo"]')?.addEventListener("click", undoShape);
  body.querySelector('[data-cu="clear"]')?.addEventListener("click", clearShapes);
  body.querySelector('[data-cu="done"]')?.addEventListener("click", () => endDraw(true));
  body.querySelector('[data-cu="more"]')?.addEventListener("click", startDraw);
  $("legend-extra").innerHTML = `<div class="lgd"><span class="k-sq" style="background:rgba(245,184,61,.35);border:2px solid #f5b83d"></span>Your custom solar area</div>`;
}

function drawFarm(a) {
  for (const f of a.farms_all) {
    if (f.ok) continue;
    // a dot, not the patch's bounding box: the box covered far more land than the patch (often farmland)
    L.circleMarker([f.lat, f.lon], { pane: "analysis", radius: 3.5, weight: 1, color: "#8792a8", fillColor: "#8792a8", fillOpacity: 0.5, bubblingMouseEvents: false })
      .bindTooltip(`<div class="tt">Open land, ${num(f.ha)} ha</div><div class="ts">Does not pass the screening: ${WHY[f.why] || f.why}</div>`, tip()).addTo(resultLayer);
  }
  for (const f of a.farms) drawFarmSite(f, resultLayer);
  const s = a.substation;
  if (s) {
    L.polyline([[a.lat, a.lon], [s.lat, s.lon]], { pane: "analysis", color: "#ffd84d", weight: 1.6, dashArray: "2 6", interactive: false }).addTo(resultLayer);
    L.marker([s.lat, s.lon], { pane: "solar", keyboard: false, icon: L.divIcon({ className: "sub-ic", html: '<svg width="14" height="14" viewBox="0 0 24 24" fill="#ffd84d" stroke="#0b1220" stroke-width="1.2" stroke-linejoin="round" aria-hidden="true"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg>', iconSize: [18, 18], iconAnchor: [9, 9] }) })
      .bindTooltip(`<div class="tt">Nearest substation in OSM${s.name ? ": " + esc(s.name) : ""}</div><div class="ts">${num(s.dist_km, 1)} km from the pin${s.kv ? " · " + s.kv + " kV" : ""}</div>`, tip())
      .addTo(resultLayer);
  }
  $("legend-extra").innerHTML = `<div class="lgd"><span class="k-sq" style="background:rgba(76,209,138,.45);border:2px solid #4cd18a"></span>Candidate site (its own land only)</div>
    <div class="lgd"><span class="k-sq" style="background:rgba(195,155,255,.45);border:2px dashed ${PRIVATE_COLOR}"></span>Candidate on land OSM marks private</div>
    <div class="lgd"><span class="k-sq" style="background:#8792a8;border-radius:50%;width:8px;height:8px;margin:0 4px"></span>Open land that does not pass</div>
    <div class="lgd"><span style="width:16px;text-align:center"><svg width="14" height="14" viewBox="0 0 24 24" fill="#ffd84d" stroke="#0b1220" stroke-width="1.2" stroke-linejoin="round" aria-hidden="true"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg></span>Nearest substation (OSM)</div>`;
}

// ---------------------------------------------------------------- sheets
function tabsHTML(mode) {
  return `<div class="tabs" role="tablist" aria-label="Analysis type">
    <button role="tab" class="rooftop" data-mode="rooftop" aria-selected="${mode === "rooftop"}">Rooftop solar</button>
    <button role="tab" class="farm" data-mode="farm" aria-selected="${mode === "farm"}">Solar farm</button></div>`;
}
/** The district's (or its ranking unit's) adoption today, for the rooftop panel. */
function districtTodayHTML(dd) {
  const tr = ST[dd.state]?.tracker || {};
  if (!dd.rank_unit) {
    return `<div class="sect">${esc(dd.name)} district today</div>
      <div class="note">Not listed by the ${TRACKER}: no installation numbers for this district (unknown, not zero).</div>`;
  }
  const where = dd.unit_shared
    ? `in ${esc(unitTitle(dd.rank_unit, dd.state))}: the tracker counts ${esc(dd.name)} together with ${esc(listNames(dd.unit_districts.filter((k) => k !== dd.district)))}, so these are their combined numbers`
    : "";
  return `<div class="sect">${esc(dd.name)} district today</div>
    <div class="note"><b>${num(dd.installs)}</b> rooftop systems installed (${num(dd.capacity_mw, 1)} MW)${where ? " " + where : ""}, using about ${pct(dd.penetration_pct, 2)} of
      ${dd.unit_shared ? "their" : "the district's"} rooftop potential. ${rankLine(dd)}. ${TRACKER}, ${dateTxt(tr.as_on || S.meta.as_on.tracker)}.</div>`;
}

function rooftopHTML(a) {
  const P = S.P, meta = S.meta, dd = S.district(a.district), r = a.roofs, h = a.home;
  let html = `<div class="hero"><div class="big">${num(r.home)} <small>candidate home-size roofs</small></div>
    <div class="sub">for solar panels within ${a.r_km} km, plus ${num(r.larger)} larger roofs (an upper bound: not every roof is suitable)</div></div>`;
  if (h.system_kw !== null) {
    html += `<div class="card"><b>A typical home here</b><br>Roof about <b>${num(h.avg_roof_m2)} m²</b> → room for about <b>${num(h.system_kw, 1)} kW</b> of panels
      → <b>${kwh(h.kwh_year)}</b> a year (about ${num(h.kwh_year / 12)} kWh a month).</div>`;
  }
  html += `<div class="grid2">
    <div class="stat sun"><div class="v">${num(r.potential_mw, 1)} MW</div><div class="l">rooftop potential, all ${num(r.candidates)} roofs (upper bound)</div></div>
    <div class="stat sun"><div class="v">${kwh(r.potential_mwh * 1000).replace(" kWh", "")}</div><div class="l">kWh a year from those roofs${r.potential_mwh >= 1000 ? ` (${num(r.potential_gwh, 1)} GWh)` : ""}</div></div>
    <div class="stat"><div class="v">${num(a.big.length)}</div><div class="l">listed large roofs (≥ ${meta.grid.big_min_m2} m²), ${num(a.big_free)} with no solar mapped</div></div>
    <div class="stat solar"><div class="v">${num(a.osm.length)}</div><div class="l">solar sites mapped in OpenStreetMap in the circle</div></div></div>`;
  html += `<div class="note"><b>On the map:</b> the <b style="color:#ff9f43">orange dots</b> are large roofs (≥ ${meta.grid.big_min_m2} m², such as
    schools, offices, warehouses and sheds), the ${num(meta.grid.top_n)} largest in each district, taken from satellite building outlines. A dot is
    <b style="color:#3aa0ff">blue</b> when OpenStreetMap shows solar on or next to that roof. Orange only means no one has mapped panels there, not that it
    has none. Hover a dot for its size, kW and yearly kWh, or click a roof in the list to zoom to it. The bigger pulsing dot is your pin, the centre of
    the circle. These roofs are candidates, not checked on the ground: some may not be real buildings or usable roofs.</div>`;
  const rf = meta.roof_filter, pend = pendingHides().length;
  html += `<div class="card"><b>Greenhouses and farm sheds.</b> Long, narrow outlines (at most ${num(P.shed_max_width_m)} m wide and
    ${num(P.shed_min_length_ratio)} times longer), the usual shape of polytunnel greenhouses and poultry sheds, are already left off the list
    (${num(rf.long_shed)} of ${num(rf.before)} in this map's data${rf.hidden_by_hand ? `, plus ${num(rf.hidden_by_hand)} hidden by hand` : ""}). The shape rule misses square polyhouses
    and shade-nets: if an orange dot is one, switch to <b>Satellite</b>, click the dot and hide it.
    ${pend ? `<div style="margin-top:8px">You hid <b>${num(pend)}</b> ${pend === 1 ? "roof" : "roofs"} in this browser. To remove ${pend === 1 ? "it" : "them"} for everyone, download the list,
      save it as <code>app/data/roof_exclusions.csv</code> and rebuild the site (<code>python src/build_site.py</code>).</div>
      <div style="display:flex;gap:8px;margin-top:8px"><button class="btn primary" data-hr="dl">Download roof_exclusions.csv</button><button class="btn" data-hr="undo">Undo last</button></div>` : ""}</div>`;
  if (a.big.length) {
    html += `<div class="sect">Largest roofs here: good first calls (schools, offices, sheds)</div><div class="list">` +
      a.big.slice(0, 6).map((b, i) => `<button class="item" data-roof="${i}"><span><span class="t">${num(b.a)} m² roof</span><br><span class="s">${num(b.dist, 1)} km from the pin · ${b.k ? "solar mapped (OSM)" : "no solar mapped"}</span></span>
        <span class="r"><b>${num(b.kwp)} kW</b><br><span class="s">${kwh(b.mwh * 1000)}/yr</span></span></button>`).join("") + "</div>";
  }
  html += districtTodayHTML(dd);
  return html + `<div class="warn">Upper bound from building outlines: roof material, shading and strength are not in the data. The colours show how many roofs
    each 1.1 km square holds, not individual houses: switch on <b>Satellite</b> (Map layers bar) to look at the roofs. "No solar mapped" does not mean "no panels".</div>
    <div class="src">Default assumptions: ${num(P.usable_fraction * 100)}% of a roof usable, ${num(P.m2_per_kwp)} m² per kW, performance ratio ${P.performance_ratio},
    sunshine ${num(a.ghi, 2)} kWh/m²/day in ${esc(dd.name)} (NASA POWER) → ${num(a.yield_kwh_per_kwp)} kWh per kW a year. Home-size = ${num(P.min_area_m2)}–${num(P.home_max_m2)} m².
    Buildings: Google-Microsoft Open Buildings by VIDA (ODbL). Same method and numbers as the project's tested Python (app/site_analysis.py).</div>`;
}

/** The way into the custom solar area tool from a panel (it is also in each candidate site's popup). */
const drawCTA = () => `<button class="draw-cta" type="button" data-draw="1">${FARM_SVG}<span><b>Draw your own solar area</b>
    <small>Draw rectangles or free shapes on the land: total area, solar panel area and the electricity it would make</small></span></button>`;
const FARM_CAVEAT = "Solar farm candidates are screening results from satellite land cover, slope and distances, not surveyed sites. "
  + "States with large dry, open land (the desert states) dominate the totals.";
function farmHTML(a) {
  const P = S.P, meta = S.meta, f = a.farm, s = a.substation, fp = S.F;
  const floor = meta.farm_floor?.min_patch_ha ?? fp.min_area_ha;
  const why = {}; for (const p of a.farms_all) if (!p.ok) why[p.why] = (why[p.why] || 0) + 1;
  let html;
  if (f.patches) {
    html = `<div class="hero"><div class="big">${num(f.mw, 1)} <small>MW of solar farm</small></div>
      <div class="sub">could fit on ${num(f.patches)} open-land ${f.patches === 1 ? "patch" : "patches"} (${num(f.area_ha)} ha) within ${a.r_km} km</div></div>
      <div class="card farm">That land could generate about <b>${kwh(f.gwh * 1e6)}</b> a year (${num(f.gwh, 1)} GWh)${a.home.kwh_year
        ? `: as much as about <b>${num(f.gwh * 1e6 / a.home.kwh_year)}</b> typical ${num(a.home.system_kw, 1)} kW home rooftop systems here would make` : ""}.</div>`;
  } else {
    html = `<div class="hero"><div class="big">0 <small>patches pass</small></div>
      <div class="sub">${f.patches_any ? `${num(f.patches_any)} open-land ${f.patches_any === 1 ? "patch lies" : "patches lie"} here, but none passes the screening` : `No open-land patch of ${num(floor)} ha or more has its centre in this circle`}.
      Try a bigger radius.</div></div>`;
  }
  html += drawCTA();
  html += `<div class="grid2">
    <div class="stat farm"><div class="v">${num(f.patches)} / ${num(f.patches_any)}</div><div class="l">patches passing / all open-land patches here</div></div>
    <div class="stat"><div class="v">${s ? num(s.dist_km, 1) + " km" : "–"}</div><div class="l">to the nearest substation mapped in OSM${s && s.kv ? ` (${s.kv} kV)` : ""}</div></div></div>`;
  if (Object.keys(why).length) {
    html += `<div class="note">Not passing: ${Object.entries(why).sort((p, q) => q[1] - p[1]).map(([k, n]) => `${n} ${WHY[k] || k}`).join(", ")}.</div>`;
  }
  if (a.farms.length) {
    html += `<div class="sect">Candidate sites (click to zoom)</div><div class="list">` +
      a.farms.slice(0, 8).map((p) => `<button class="item" data-farm="${p.id}"><span><span class="t">${num(p.ha, 1)} ha</span>${p.priv > 0 ? ` <b class="own-priv">· private (OSM)</b>` : ""}<br><span class="s">slope ${num(p.slope, 1)}% · cropland ${num(p.crop, 1)}% · ${num(p.sub_km, 1)} km to substation</span></span>
        <span class="r"><b>${num(p.mw, 1)} MW</b><br><span class="s">${kwh(p.gwh * 1e6)}/yr</span></span></button>`).join("") + "</div>";
  }
  const ow = meta.farm_ownership, ol = meta.farm_outlines;
  return html + `<div class="warn">${FARM_CAVEAT} Satellite land cover cannot show how land is used (grazing, fallow fields that look
    like grassland, forest land without trees), so check every site on imagery. Ownership is marked only where OpenStreetMap tags it
    (${num(ow.osm_areas_used.private + ow.osm_areas_used.public)} tagged areas in this map's data, snapshot ${esc(String(ow.osm_base).slice(0, 10))}); private land stays a candidate
    but is marked. "Not known" is the normal case: check the plots in the state land records. Outlines are each site's own 1-ha cells
    (${num(ol.without_outline)} of ${num(ol.targets)} sites could not be outlined exactly and show a marker only). MW is indicative.</div>
    <div class="src">Default screening: open land (shrub, grass, bare ground) with cropland ≤ ${fp.max_crop_share_pct}% of the patch, patch ≥ ${fp.min_area_ha} ha, slope (90th percentile) ≤ ${fp.max_slope_pct}%,
    ≤ ${fp.max_substation_km} km to an OSM substation, outside OSM protected areas, ≥ ${fp.min_dist_solar_plant_km} km from a mapped solar plant.
    ${fp.ha_per_mw} ha per MW (${esc(meta.farm_ha_per_mw_source)}). kWh = MW × ${num(a.yield_kwh_per_kwp)} kWh per kW a year (NASA POWER sunshine, performance ratio ${P.performance_ratio}).
    Land cover © ESA WorldCover 2021 (CC BY 4.0); slope from Copernicus DEM GLO-90 (© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under COPERNICUS by the EU and ESA); OSM (ODbL).</div>`;
}

function showAnalysis() {
  const a = state.result, mode = state.mode;
  const cross = a.districts_in_circle.length > 1 ? `<div class="note">The circle crosses districts: ${a.districts_in_circle.map((k) => esc(dName(k))).join(", ")}.</div>` : "";
  openSheet("analysis", `${mode === "farm" ? "Solar farm" : "Rooftop solar"} · ${a.r_km} km around`, esc(state.pin.label),
            tabsHTML(mode) + (mode === "farm" ? farmHTML(a) : rooftopHTML(a)) + cross);
  const body = $("sh-body");
  body.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => { if (b.dataset.mode !== state.mode) runAnalysis(b.dataset.mode); }));
  body.querySelector('[data-hr="dl"]')?.addEventListener("click", downloadHides);
  body.querySelector('[data-hr="undo"]')?.addEventListener("click", undoHide);
  body.querySelectorAll("[data-roof]").forEach((el) => el.addEventListener("click", () => {
    const b = a.big[+el.dataset.roof]; map.flyTo([b.lat, b.lon], 18, { duration: 0.8 });
  }));
  body.querySelectorAll("[data-farm]").forEach((el) => el.addEventListener("click", () => zoomToFarm(a.farms.find((x) => x.id === +el.dataset.farm))));
  body.querySelector("[data-draw]")?.addEventListener("click", startDraw);
}

// ---------------------------------------------------------------- double-click: everything in one district
// Rooftop and solar-farm POSSIBILITIES (candidates, upper bounds) for the whole district, drawn together, plus what is already
// there. Its tiles are loaded first. Thousands of grid cells per district go on one canvas (no hover there; style.css lets
// the mouse through it).
let districtView = null;
const cellCanvas = L.canvas({ pane: "analysis", padding: 0.3 });
function clearDistrictView() {
  if (districtView) { map.removeLayer(districtView); districtView = null; }
  state.dview = null;
  if (!state.result && !state.custom) $("legend-extra").innerHTML = "";
}
async function showDistrictSolar(name) {
  const token = ++state.dviewToken, d = S.district(name);
  if (state.draw) endDraw(false);
  clearCustom(); clearAnalysis(); clearPin(); clearDistrictView();
  selectDistrict(name); highlightState(null);
  // the district's key goes up first, so the fit below keeps the district clear of the legend (mapCover)
  $("legend-extra").innerHTML = districtKey();
  const dropKey = () => { if (!state.result && !state.custom && !state.dview) $("legend-extra").innerHTML = ""; };
  const b = d.bbox;
  if (b) map.flyToBounds([[b[1], b[0]], [b[3], b[2]]], { ...FIT_PAD(0.55), duration: 0.8 });
  const keys = S.tilesForDistrict(name);
  openSheet("district", `District · all solar · ${d.state}`, esc(d.name),
            `<div class="loading" role="status"><span class="spin sm"></span>${esc(S.hasTiles(keys) ? "Working…" : loadingText(keys))}</div>
             <div class="note">The roofs, open land and mapped solar of ${esc(d.name)} come in map tiles of 1 degree, loaded when you ask.</div>`);
  let a;
  const w = startWork(S.hasTiles(keys) ? `Analysing ${d.name}…` : loadingText(keys));
  try { [a] = await Promise.all([analyseDistrictNamed(S, name, { hidden: hiddenKeys() }), hideConfig().catch(() => null)]); } catch {
    endWork(w);
    if (token === state.dviewToken) { toast("The roof and land data could not load. Check the connection and try again."); dropKey(); }
    return;
  }
  endWork(w);
  if (token !== state.dviewToken || state.sheet !== "district") return;   // the user moved on while the data loaded
  if (!a.ok) { toast(a.reason); dropKey(); return; }
  state.dview = a;
  drawDistrictSolar(a);
  showDistrictSheet(a);
}

function drawDistrictSolar(a) {
  const g = S.grid.grid_deg;
  districtView = L.layerGroup().addTo(map);
  const col = rampFor(a.cells.map((c) => c.home));
  for (const c of a.cells) {
    if (!c.cand) continue;
    L.rectangle([[c.lat - g / 2, c.lon - g / 2], [c.lat + g / 2, c.lon + g / 2]],
      { renderer: cellCanvas, interactive: false, stroke: false, fillColor: col(c.home), fillOpacity: 0.5 }).addTo(districtView);
  }
  for (const f of a.farms_all) {
    if (f.ok) continue;
    L.circleMarker([f.lat, f.lon], { renderer: cellCanvas, interactive: false, radius: 3, weight: 1, color: "#8792a8", fillColor: "#8792a8", fillOpacity: 0.55 })
      .addTo(districtView);
  }
  for (const b of a.big) {
    pinnable(L.circleMarker([b.lat, b.lon], { pane: "analysis", radius: 4.5, weight: 1.5, color: "#fff", fillColor: b.k ? "#3aa0ff" : "#ff9f43",
                                              fillOpacity: 1, bubblingMouseEvents: false })
      .bindTooltip(() => roofTip(b) + `<div class="ts">Click for its coordinates.</div>`, tip()), b.lat, b.lon, `Large roof · ${num(b.a)} m²`).addTo(districtView);
  }
  for (const f of a.farms) drawFarmSite(f, districtView);
  $("legend-extra").innerHTML = districtKey();
}
/** The legend's key for a district view. */
function districtKey() {
  return `<div class="lgd"><span class="k-sq" style="background:linear-gradient(90deg,${RAMP.join(",")})"></span>Home-size roofs per 1.1 km square (brighter = more)</div>
    <div class="lgd">${dot("#ff9f43")}Large roof (≥ ${S.meta.grid.big_min_m2} m²), no solar mapped</div>
    <div class="lgd">${dot("#3aa0ff")}Large roof with solar mapped (OSM)</div>
    <div class="lgd"><span class="k-sq" style="background:rgba(76,209,138,.45);border:2px solid #4cd18a"></span>Solar farm candidate site</div>
    <div class="lgd"><span class="k-sq" style="background:#8792a8;border-radius:50%;width:8px;height:8px;margin:0 4px"></span>Open land that does not pass</div>`;
}

/** The tier chip and rank lines of a district (its own, or its ranking unit's), or "not listed by the tracker". */
function rankBlock(d) {
  if (!d.rank_unit) {
    return `<div class="rankline"><span class="chip">Not listed</span><span class="note" style="margin:0">Not listed by the tracker: no installs, rank or tier (unknown, not zero)</span></div>`;
  }
  const st = ST[d.state];
  return `<div class="rankline"><span class="chip ${esc(d.tier)}">${esc(d.tier)} priority</span>
      <span class="note" style="margin:0">#${num(d.rank)} of ${num(N_UNITS())} ranking units in India · #${num(d.state_rank)} of ${num(st?.ranking_units)} in ${esc(d.state)}</span></div>
    ${d.unit_shared ? `<div class="card unit-card"><b>Counted together.</b> ${sharedLine(d)} (${esc(unitTitle(d.rank_unit, d.state))}, ${d.unit_districts.length} districts).
      The installs, applications, rank, tier and advice below are for all of them together; the potential is ${esc(d.name)}'s own.</div>` : ""}`;
}
function showDistrictSheet(a) {
  const name = a.district, d = S.district(name), meta = S.meta, st = ST[d.state] || {}, tr = st.tracker || {}, P = S.P;
  const conv = Math.max(0, Math.min(100, d.conversion_pct || 0)), u = d.unit_shared ? " (unit)" : "";
  const adoption = d.rank_unit ? `
      <div class="stat"><div class="v">${num(d.installs)}</div><div class="l">rooftop systems installed${u} (${num(d.capacity_mw, 1)} MW, tracker)</div></div>
      <div class="stat"><div class="v">${pct(d.conversion_pct, 0)}</div><div class="l">of ${num(d.applications)} applications installed${u}</div><div class="bar"><i style="width:${conv}%"></i></div></div>
      <div class="stat sun"><div class="v">${pct(d.penetration_pct, 2)}</div><div class="l">of ${d.unit_shared ? "the unit's " : ""}rooftop potential used so far</div></div>` : `
      <div class="stat"><div class="v">–</div><div class="l">rooftop systems installed: not listed by the tracker (unknown, not zero)</div></div>`;
  const gap = d.rank_unit && d.gap_pct !== null
    ? `<div class="stat"><div class="v">${d.gap_pct > 0 ? "+" : ""}${pct(d.gap_pct, 0)}</div><div class="l">installs vs ${d.unit_shared ? "ranking units" : "districts"} with a similar building stock</div></div>` : "";
  let html = `${rankBlock(d)}
    <div class="hero"><div class="big" style="color:var(--sun)">${num(d.potential_mw)} <small>MW possible on rooftops</small></div>
      <div class="sub">${num(d.candidates)} candidate roofs (${num(a.roofs.home)} home-size, ${num(a.roofs.larger)} larger) · about ${kwh(d.potential_gwh * 1e6)} a year · upper bound</div></div>
    <div class="hero"><div class="big" style="color:var(--farm)">${num(d.farm_mw)} <small>MW possible as solar farms</small></div>
      <div class="sub">${num(d.farm_patches)} of ${num(d.farm_patches_all)} open-land patches pass the screening (${num(d.farm_ha)} ha) · about ${kwh(d.farm_gwh * 1e6)} a year</div></div>
    ${drawCTA()}
    <div class="note">Two separate possibilities on different land, so they are not added together. Both are drawn on the map: click any spot,
      roof or site for its exact coordinates; click a farm site to zoom in and draw your own solar area.</div>
    <div class="grid2">
      ${a.home.system_kw !== null ? `<div class="stat sun"><div class="v">${num(a.home.system_kw, 1)} kW</div><div class="l">typical home system here (${num(a.home.avg_roof_m2)} m² roof) → ${kwh(a.home.kwh_year)} a year</div></div>` : ""}
      <div class="stat"><div class="v">${num(a.big.length)}</div><div class="l">listed large roofs (≥ ${meta.grid.big_min_m2} m²), ${num(a.big_free)} with no solar mapped</div></div>
      <div class="stat solar"><div class="v">${a.osm_panels + a.osm_plants}</div><div class="l">solar already mapped in OSM (${a.osm_panels} panel arrays, ${a.osm_plants} plants)</div></div>
      ${adoption}
      <div class="stat"><div class="v">${num(d.ghi, 2)}</div><div class="l">kWh/m²/day of sunshine (NASA POWER) → ${num(d.yield)} kWh per kW a year</div></div>
      ${gap}</div>`;
  if (a.farms.length) {
    html += `<div class="sect">Solar farm candidate sites (click to zoom)</div><div class="list">` +
      a.farms.slice(0, 8).map((p) => `<button class="item" data-farm="${p.id}"><span><span class="t">${num(p.ha, 1)} ha</span>${p.priv > 0 ? ` <b class="own-priv">· private (OSM)</b>` : ""}<br><span class="s">${p.lat.toFixed(5)}, ${p.lon.toFixed(5)} · ${num(p.sub_km, 1)} km to substation</span></span>
        <span class="r"><b>${num(p.mw, 1)} MW</b><br><span class="s">${kwh(p.gwh * 1e6)}/yr</span></span></button>`).join("") + "</div>";
  }
  if (a.big.length) {
    html += `<div class="sect">Largest roofs (click to zoom)</div><div class="list">` +
      a.big.slice(0, 6).map((b, i) => `<button class="item" data-roof="${i}"><span><span class="t">${num(b.a)} m² roof</span><br><span class="s">${b.lat.toFixed(5)}, ${b.lon.toFixed(5)} · ${b.k ? "solar mapped (OSM)" : "no solar mapped"}</span></span>
        <span class="r"><b>${num(b.kwp)} kW</b><br><span class="s">${kwh(b.mwh * 1000)}/yr</span></span></button>`).join("") + "</div>";
  }
  html += `${d.recs?.length ? `<div class="sect">Suggested focus (rules of thumb, not validated)</div><ul class="recs">${d.recs.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
    ${d.coverage_flag ? '<div class="warn">Building outlines look incomplete here: check coverage before acting on roof numbers.</div>' : ""}
    <div class="warn">Possibilities, not surveys: rooftop numbers are an upper bound from building outlines (roof material, shading and strength are not
      in the data), and farm sites are screening candidates to check on imagery and in the state land records.</div>
    <div class="src">Installs, applications, MW installed: ${TRACKER}; it reads pmsuryaghar.gov.in; ${dateTxt(tr.as_on || meta.as_on.tracker)}.
      Official figure for ${esc(d.state)}: ${num(st.official?.installs)} installs on ${dateTxt(st.official?.as_on || meta.as_on.official)} (Lok Sabha USQ 1698 annexure, MNRE).
      Potential: default assumptions (${num(P.usable_fraction * 100)}% of a roof usable, ${num(P.m2_per_kwp)} m² per kW; ${S.F.ha_per_mw} ha of land per MW; performance ratio ${P.performance_ratio}).
      Buildings: Google-Microsoft Open Buildings by VIDA (ODbL); land cover ESA WorldCover 2021 (CC BY 4.0); OSM (ODbL).</div>`;
  openSheet("district", `District · all solar · ${d.state}`, esc(d.name), html);
  const body = $("sh-body");
  body.querySelectorAll("[data-farm]").forEach((el) => el.addEventListener("click", () => zoomToFarm(a.farms.find((x) => x.id === +el.dataset.farm))));
  body.querySelectorAll("[data-roof]").forEach((el) => el.addEventListener("click", () => {
    const b = a.big[+el.dataset.roof]; map.flyTo([b.lat, b.lon], 18, { duration: 0.8 });
  }));
  body.querySelector("[data-draw]")?.addEventListener("click", startDraw);
}

// ---------------------------------------------------------------- India and its states and union territories
/** One ranking unit as a list item: a district the tracker lists alone opens on click; a shared unit lists its districts. */
function unitItem(u, stateName, showState) {
  const keys = u.ds.map((d) => S.names[d]), first = S.district(keys[0]);
  const where = showState ? `${esc(stateName)} · ` : "";
  const adoption = `${num(first.installs)} installed · ${pct(first.penetration_pct, 2)} of potential used`;
  const chip = `<span class="r">${u.tier ? `<span class="chip ${esc(u.tier)}">${esc(u.tier)}</span>` : ""}</span>`;
  const rankTxt = showState ? `#${num(u.rank)}` : `#${num(u.srank)}`;
  const natTxt = showState ? "" : ` · #${num(u.rank)} in India`;
  if (keys.length === 1) {
    return `<button class="item" data-dist="${esc(keys[0])}"><span><span class="t">${rankTxt} ${esc(first.name)}</span><br>
      <span class="s">${where}${adoption}${natTxt}</span></span>${chip}</button>`;
  }
  const max = 8, more = keys.length - max;
  return `<div class="item unit"><span><span class="t">${rankTxt} ${esc(unitTitle(u.name, stateName))}</span>
      <span class="s">· ${keys.length} districts the tracker counts as one</span><br>
      <span class="s">${where}${adoption}${natTxt}</span>
      <span class="members">${keys.slice(0, max).map((k) => `<button class="mchip" data-dist="${esc(k)}">${esc(dName(k))}</button>`).join("")}${
        more > 0 ? `<button class="mchip more" data-state="${esc(stateName)}">+${more} more</button>` : ""}</span></span>${chip}</div>`;
}
const unitsOf = (stateName) => (ST[stateName]?.units || []).map(([name, ds, rank, srank, tier, score]) => ({ name, ds, rank, srank, tier, score }));
const STATE_COLS = [["name", "State / UT"], ["official", "Official installs"], ["tracker", "Tracker installs"], ["roof", "Rooftop MW"], ["farm", "Farm MW"]];
let stateSort = { key: "name", dir: 1 };
function stateTableHTML() {   // the table only (re-drawn when sorted); stateKeyHTML() explains its columns
  const rows = S.meta.states.map(({ code, name }) => {
    const b = ST[name] || {};
    return { name, code, official: b.official?.installs ?? null, tracker: b.tracker?.installs ?? null, roof: b.potential_mw ?? null, farm: b.farm_mw ?? null };
  });
  const { key, dir } = stateSort;
  rows.sort((p, q) => {
    if (key === "name") return dir * p.name.localeCompare(q.name);
    if (p[key] === null || q[key] === null) return (p[key] === null) - (q[key] === null);   // missing last
    return dir * (p[key] - q[key]);
  });
  const I = S.meta.india, sum = (k) => rows.reduce((s, r) => s + (r[k] || 0), 0);
  const th = ([k, t]) => `<th scope="col" aria-sort="${key === k ? (dir > 0 ? "ascending" : "descending") : "none"}"><button data-sort="${k}">${t}${key === k ? (dir > 0 ? " ▲" : " ▼") : ""}</button></th>`;
  return `<div class="st-wrap"><table class="st-table">
    <thead><tr>${STATE_COLS.map(th).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr data-state="${esc(r.name)}"><th scope="row"><button class="st-go" data-state="${esc(r.name)}">${esc(r.name)}</button></th>
      <td>${num(r.official)}</td><td>${num(r.tracker)}</td><td class="sun">${num(r.roof)}</td><td class="farm">${num(r.farm)}</td></tr>`).join("")}</tbody>
    <tfoot><tr><th scope="row">${rows.length === S.meta.states_and_uts ? "India" : `These ${rows.length}`}</th><td>${num(sum("official"))}</td><td>${num(sum("tracker"))}</td>
      <td class="sun">${num(I.potential_mw)}</td><td class="farm">${num(I.farm_mw)}</td></tr></tfoot></table></div>`;
}
function stateKeyHTML() {
  return `<div class="note st-key">Official: Lok Sabha USQ 1698 annexure (MNRE), installations as on ${dateTxt(S.meta.as_on.official)}. Tracker: ${TRACKER}, ${dateTxt(S.meta.as_on.tracker)}.
      Rooftop: technical potential (upper bound). Farm: land passing the default screening. Rooftop and farm MW are never added together.</div>`;
}
function bindStateTable(body) {
  body.querySelectorAll("[data-sort]").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.sort;
    stateSort = stateSort.key === k ? { key: k, dir: -stateSort.dir } : { key: k, dir: k === "name" ? 1 : -1 };
    body.querySelector(".st-wrap").outerHTML = stateTableHTML();
    bindStateTable(body);
    body.querySelector(`[data-sort="${k}"]`)?.focus();
  }));
  body.querySelectorAll(".st-table tbody tr").forEach((tr) => tr.addEventListener("click", () => showStatePanel(tr.dataset.state)));
}
function bindUnits(body) {
  body.querySelectorAll("[data-dist]").forEach((el) => el.addEventListener("click", (e) => { e.stopPropagation(); showDistrictSolar(el.dataset.dist); }));
  body.querySelectorAll(".mchip.more[data-state]").forEach((el) => el.addEventListener("click", (e) => { e.stopPropagation(); showStatePanel(el.dataset.state); }));
}
function solarCountWarn(b, where) {
  const mapped = b.osm_panels + b.osm_plants, inst = b.tracker?.installs;
  return `<div class="warn">Only ${num(mapped)} solar sites are mapped in OpenStreetMap ${where}, against ${num(inst)} rooftop installations (tracker), so most real
    panels are not on this map. Nobody publishes where each rooftop system is.</div>`;
}
function showIndia() {
  const m = S.meta, I = m.india, tr = I.tracker || {}, of = I.official || {}, nS = m.states.length, all = nS === m.states_and_uts;
  clearAnalysis(); clearPin(); selectDistrict(null);
  map.flyToBounds(indiaBounds, { ...FIT_PAD(0.5), duration: 0.8 });
  const cover = all ? `all ${nS} states and union territories` : `${nS} of the ${m.states_and_uts} states and union territories (this build of the data)`;
  const top = Object.keys(ST).flatMap((s) => unitsOf(s).map((u) => ({ ...u, state: s }))).filter((u) => u.rank !== null)
    .sort((p, q) => p.rank - q.rank).slice(0, 10);
  const notListed = I.districts_not_listed ? `; ${num(I.districts_not_listed)} districts the tracker does not list (no numbers, not zero)` : "";
  const html = `<div class="note">${num(I.districts)} districts in ${cover}: ${num(I.ranking_units)} ranking units with tracker numbers
      (${num(I.districts_in_shared_units)} districts the tracker counts together with others)${notListed}.</div>
    <div class="hero"><div class="big">${num(tr.installs)} <small>rooftop systems installed</small></div>
      <div class="sub">${num(tr.capacity_mw, 1)} MW · ${num(tr.applications)} applications · ${TRACKER}, ${dateTxt(tr.as_on)}</div></div>
    <div class="card">Official figure: <b>${num(of.installs)}</b> installations as on ${dateTxt(of.as_on)} (Lok Sabha USQ 1698 annexure, MNRE)${all ? "" : `, summed over these ${nS}`}.
      The tracker is newer but third-party.</div>
    <div class="grid2">
      <div class="stat sun"><div class="v">${num(I.potential_mw)} MW</div><div class="l">rooftop potential on ${num(I.candidates)} roofs (upper bound)</div></div>
      <div class="stat sun"><div class="v">${pct(I.penetration_pct, 2)}</div><div class="l">of rooftop potential used so far (where the tracker has numbers)</div></div>
      <div class="stat farm"><div class="v">${num(I.farm_mw)} MW</div><div class="l">solar farm land passing the screening (${num(I.farm_patches)} of ${num(I.farm_patches_all)} patches)</div></div>
      <div class="stat farm"><div class="v">${kwh(I.farm_gwh * 1e6).replace(" kWh", "")}</div><div class="l">kWh a year from that land (${num(I.farm_gwh)} GWh)</div></div>
      <div class="stat"><div class="v">${num(I.large_roofs)}</div><div class="l">listed large roofs (≥ ${m.grid.big_min_m2} m²), ${num(I.large_roofs_free)} with no solar mapped</div></div>
      <div class="stat solar"><div class="v">${num(I.osm_panels + I.osm_plants)}</div><div class="l">solar sites mapped in OSM (${num(I.osm_panels)} panel arrays, ${num(I.osm_plants)} plants)</div></div></div>
    <div class="note">Rooftop and solar-farm potential are two possibilities on different land: never added together.</div>
    <div class="sect">States and union territories (click one)</div>
    ${stateTableHTML()}${stateKeyHTML()}
    <div class="sect">Ranking units to focus on first, all of India (click one)</div><div class="list">${top.map((u) => unitItem(u, u.state, true)).join("")}</div>
    ${solarCountWarn({ ...I, tracker: tr }, "in this map's data")}
    <div class="warn">${FARM_CAVEAT}</div>
    <div class="src">Priority: a weighted rank of four signals (adoption gap, low use of potential, low conversion, untapped MW), default weights, over the
      ranking units of India: a district the tracker lists on its own, or the districts it counts as one. District numbers: ${TRACKER}; the official anchor
      is the state-wise Lok Sabha USQ 1698 annexure (MNRE, as on ${dateTxt(m.as_on.official)}).</div>`;
  openSheet("india", "All of India", "India", html);
  const body = $("sh-body");
  bindStateTable(body); bindUnits(body);
}
function showStatePanel(name) {
  const b = ST[name];
  if (!b) return;
  clearAnalysis(); clearPin(); selectDistrict(null);
  if (b.bbox) {
    map.flyToBounds([[b.bbox[1], b.bbox[0]], [b.bbox[3], b.bbox[2]]], { ...FIT_PAD(0.55), duration: 0.8, maxZoom: 10 });
  }
  const tr = b.tracker || {}, of = b.official || {};
  const units = unitsOf(name);
  const unlisted = S.names.filter((k) => { const d = S.district(k); return d.state === name && !d.rank_unit; });
  const placed = b.installs !== null && tr.installs ? Math.abs(b.installs - tr.installs) / tr.installs : 0;
  const html = `<button class="btn back" data-back="1">‹ All of India</button>
    <div class="hero"><div class="big">${num(tr.installs)} <small>rooftop systems installed</small></div>
      <div class="sub">${num(tr.capacity_mw, 1)} MW · ${num(tr.applications)} applications · ${TRACKER}, ${dateTxt(tr.as_on)}</div></div>
    ${placed > 0.005 ? `<div class="note">The tracker's district rows add up to ${num(b.installs)}: the rest it does not place on a district.</div>` : ""}
    <div class="card">Official figure: <b>${num(of.installs)}</b> installations as on ${dateTxt(of.as_on)} (Lok Sabha USQ 1698 annexure, MNRE${of.annexure_name && of.annexure_name !== name ? `, listed as "${esc(of.annexure_name)}"` : ""}).
      ${tr.state_level_only ? "The tracker gives only a state-level figure here." : "The tracker is newer but third-party."}</div>
    <div class="grid2">
      <div class="stat sun"><div class="v">${num(b.potential_mw)} MW</div><div class="l">rooftop potential on ${num(b.candidates)} roofs (upper bound)</div></div>
      <div class="stat sun"><div class="v">${pct(b.penetration_pct, 2)}</div><div class="l">of rooftop potential used so far</div></div>
      <div class="stat farm"><div class="v">${num(b.farm_mw)} MW</div><div class="l">solar farm land passing the screening (${num(b.farm_patches)} of ${num(b.farm_patches_all)} patches)</div></div>
      <div class="stat farm"><div class="v">${kwh(b.farm_gwh * 1e6).replace(" kWh", "")}</div><div class="l">kWh a year from that land (${num(b.farm_gwh)} GWh)</div></div>
      <div class="stat"><div class="v">${num(b.large_roofs)}</div><div class="l">listed large roofs (≥ ${S.meta.grid.big_min_m2} m²), ${num(b.large_roofs_free)} with no solar mapped</div></div>
      <div class="stat solar"><div class="v">${num(b.osm_panels + b.osm_plants)}</div><div class="l">solar sites mapped in OSM (${num(b.osm_panels)} panel arrays, ${num(b.osm_plants)} plants)</div></div></div>
    <div class="sect">${num(b.districts)} districts, ranked (best first; click one)</div>
    <div class="note" style="margin-top:0">#n = rank in ${esc(name)} among its ${num(b.ranking_units)} ranking ${b.ranking_units === 1 ? "unit" : "units"}; the tracker counts some districts together, and those are ranked as one.</div>
    <div class="list">${units.map((u) => unitItem(u, name, false)).join("")}</div>
    ${unlisted.length ? `<div class="sect">Not listed by the tracker</div><div class="note" style="margin-top:0">No adoption numbers for these districts (unknown, not zero), so no rank:</div>
      <div class="members">${unlisted.map((k) => `<button class="mchip" data-dist="${esc(k)}">${esc(dName(k))}</button>`).join("")}</div>` : ""}
    ${b.coverage_flagged?.length ? `<div class="warn">Building outlines look incomplete in ${esc(listNames(b.coverage_flagged, 6))}: check coverage before acting on roof numbers there.</div>` : ""}
    ${solarCountWarn(b, `in ${esc(name)}`)}
    <div class="src">Priority: a weighted rank of four signals (adoption gap, low use of potential, low conversion, untapped MW), default weights,
      national percentiles. Districts: OpenStreetMap boundaries (ODbL), for analysis only.</div>`;
  openSheet("state", `State or union territory · ${b.code}`, esc(name), html);
  highlightState(name);
  const body = $("sh-body");
  body.querySelector("[data-back]").addEventListener("click", showIndia);
  bindUnits(body);
}

function showAbout() {
  const m = S.meta, I = m.india, nS = m.states.length, all = nS === m.states_and_uts, src = m.sources || {};
  const v = m.validation;
  const val = v ? ["roofs", "farms"].filter((k) => v[k]).map((k) => `${num(v[k].n_drawn)} ${k === "roofs" ? "large roofs" : "solar farm sites"} (${esc(String(v[k].status).replace(/_/g, " "))})`).join(" and ") : "";
  openSheet("about", "About", "What this map shows", `
    <div class="note">Solar Eyes is the India Solar Map inside Earth Eyes: the same data, analyses and numbers, in the Earth Eyes layout.</div>
    <div class="note" style="color:var(--text)">Where solar is in India today, and where more could go: on rooftops and on open land, for
      ${num(I.districts)} districts in ${all ? `all ${nS} states and union territories` : `${nS} of the ${m.states_and_uts} states and union territories (this build of the data)`}.</div>
    <div class="sect">How to use it</div>
    <ul class="recs"><li><b>Hover</b> a district or a city to see its name, rank and solar numbers.</li>
      <li><b>Click</b> (tap) a spot, or search a place, for its exact coordinates (with a Copy button), then choose <b>Rooftop solar</b> or <b>Solar farm</b> around it.</li>
      <li><b>Double-click</b> (double-tap) a district to see all of its solar possibilities at once: rooftops and solar farm sites, with the district's numbers.</li>
      <li>Click a <b>solar farm site</b> to zoom in to it, then <b>Custom solar area</b>: draw rectangles or free shapes on the land to get its area, the panel area and the electricity it could make. Press <b>Done</b> when finished.</li>
      <li><b>India &amp; State Totals</b> shows India's totals and every state and union territory; click a state for its districts, ranked. <b>Esc</b> or × closes and clears. Only one panel shows at a time.</li>
      <li>The left panel does the same as the map: search a place or enter coordinates, set the radius, then <b>Analyse Rooftop Solar</b> or <b>Find Solar Farm Land</b> for the pin.
        The <b>Map layers</b> bar switches the satellite view, mapped solar, cities and substations.</li>
      <li>The heavy layers load in map tiles when you ask for them, so a first analysis in a new area takes a moment.</li></ul>
    <div class="sect">On the map</div>
    <ul class="recs"><li><span style="color:var(--solar)">Blue dots</span>: solar mapped in OpenStreetMap. Plants show from a moderate zoom, every panel array closer in, and
      names, outlines and links when you zoom in further. Only ${num(I.osm_panels + I.osm_plants)} are mapped, against ${num(I.tracker?.installs)} installations
      (tracker), so most panels are not shown. Nobody publishes where each rooftop system is.</li>
      <li>Rooftop numbers come from ${num(I.all_footprints)} building outlines (Google-Microsoft Open Buildings by VIDA), counted on a 1.1 km grid.</li>
      <li>Solar farm land comes from ESA WorldCover land cover, Copernicus DEM slope and OSM grid, water and protected areas.</li></ul>
    <div class="sect">Limits</div>
    <ul class="recs">
      <li>Boundaries: districts and states are OpenStreetMap boundaries (ODbL); the national outline is the DataMeet Census-2011 union (CC BY 4.0).
        They are used for analysis and are not an authoritative depiction of India's borders. Land outside every district of the data has no numbers.</li>
      <li>Rooftop potential is an upper bound: roof material, shading and strength are not in the data.</li>
      <li>${FARM_CAVEAT}</li>
      <li>District installation numbers come from a third-party tracker of PM Surya Ghar (Solentra). The official anchor is the state-wise
        Lok Sabha USQ 1698 annexure (MNRE, as on ${dateTxt(m.as_on.official)}), shown next to them. Districts the tracker counts together are ranked as one
        unit; districts it does not list have no numbers (not zero).</li>
      <li>Numbers use the default assumptions; each is a named parameter of the project's model (app/model.py, app/farms.py).</li>
      ${val ? `<li>Accuracy check: random samples of ${val} are labelled by hand on satellite imagery (Review mode).</li>` : ""}</ul>
    <div class="src">Data: building footprints © Google-Microsoft Open Buildings by VIDA (ODbL 1.0); © OpenStreetMap contributors (ODbL 1.0), extract of
      ${dateTxt(m.as_on.osm)} (districts, states, solar, substations, places); national outline: ${esc(src.boundaries?.outline || "DataMeet Census-2011 districts, union (CC BY 4.0)")};
      NASA Langley Research Center POWER Project; Lok Sabha USQ 1698 (MNRE); Solentra PM Surya Ghar tracker (third-party, ${dateTxt(m.as_on.tracker)});
      land cover ${esc(src.worldcover?.attribution || "© ESA WorldCover project 2021")} (CC BY 4.0), Zanaga et al. 2022, doi:10.5281/zenodo.7254221; slope
      ${esc(src.dem?.notice || "produced using Copernicus WorldDEM™-90")}. ${esc(src.dem?.disclaimer || "")} Neither ESA nor Copernicus endorses this tool.
      Satellite base map © Esri and partners. Map library: Leaflet (BSD-2-Clause).
      <br><br><a href="${REPO_URL}" target="_blank" rel="noopener">Source code</a> (with the full data log, DATA.md)</div>`);
}

// ---------------------------------------------------------------- tools
const loadingToast = () => toast("The map data are still loading. Try again in a moment.");
$("t-state").addEventListener("click", () => { firstUse(); setDrawer(false); if (state.sheet === "india" || state.sheet === "state") closeSheet(); else if (S) showIndia(); else loadingToast(); });
$("t-about").addEventListener("click", () => { setDrawer(false); if (state.sheet === "about") closeSheet(); else if (S) showAbout(); else loadingToast(); });
$("t-review").addEventListener("click", () => { firstUse(); setDrawer(false); if (state.sheet === "review") closeSheet(); else if (review) { closeSheet(); review.enter(); } else loadingToast(); });
$("t-layers").addEventListener("click", () => setLayers());
function setBase(which) {
  document.querySelectorAll("[data-base]").forEach((x) => x.setAttribute("aria-checked", String(x.dataset.base === which)));
  $("se-sat").checked = which === "sat";
  baseShown = true; clearTimeout(baseWait);
  if (which === "sat") { map.removeLayer(baseMap); baseSat.addTo(map); } else { map.removeLayer(baseSat); baseMap.addTo(map); }
}
document.querySelectorAll("[data-base]").forEach((b) => b.addEventListener("click", () => setBase(b.dataset.base)));
$("se-sat").addEventListener("change", () => setBase($("se-sat").checked ? "sat" : "map"));
$("l-solar").addEventListener("change", () => { zoomHints(); refreshSolar(); });
$("l-cities").addEventListener("change", () => { refreshCities(); });
$("l-subs").addEventListener("change", () => { refreshSubs(); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || document.activeElement === $("q")) return;
  if ($("control-panel").classList.contains("open")) { setDrawer(false); $("se-menu").focus(); return; }
  if (state.draw) { if (state.draw.drag) cancelDrag(); else if (state.draw.pts.length) cancelShape(); else endDraw(true); return; }
  if (state.popupOpen) { map.closePopup(); return; }   // (a closing popup stays in the DOM while it fades, so track it)
  if (state.review) { review.escape(); return; }       // Esc cancels the current review step, never the whole review
  if (state.sheet) closeSheet();
});

// ---------------------------------------------------------------- the left panel: analyse the pin, draw, coordinates, radius
/** Rooftop or solar-farm analysis of the circle around the pin: the same as the pin popup's two buttons. */
let pendingGo = null;                                     // a search or coordinates flight whose pin is not down yet (goTo)
let goSeq = 0;                                            // goTo flights: only the newest one drops its pin
const COORDS_HELP = "Enter a latitude and a longitude, for example 28.6139 and 77.2090.";
/** The coordinates in the left panel's fields: null (both empty), "bad" (one missing) or {lat, lon}. */
function typedCoords() {
  const la = $("se-lat").value.trim(), lo = $("se-lon").value.trim(), lat = +la, lon = +lo;
  if (!la && !lo) return null;
  return la && lo && Number.isFinite(lat) && Number.isFinite(lon) ? { lat, lon } : "bad";
}
/** Do the fields' coordinates name this pin? (they show it to 6 decimals) */
function samePoint(c, pin) { return !!(c && c !== "bad" && pin && Math.abs(c.lat - pin.lat) < 1e-6 && Math.abs(c.lon - pin.lon) < 1e-6); }
function analysePin(mode) {
  firstUse();
  if (!S) { loadingToast(); return; }
  if (state.review) { toast("Review mode is on: close its panel (×) first."); return; }
  if (pendingGo && Date.now() - pendingGo.t < 4000) { pendingGo.mode = mode; setDrawer(false); return; }   // runs when the pin is down
  // coordinates typed in the fields but not dropped yet (search button): the buttons analyse what the fields show, so go there first and
  // analyse when the pin is down (the same way as the search button: India's grid, the district check, the outside-India message)
  const c = typedCoords();
  if (c === "bad") { toast(COORDS_HELP); return; }
  if (c && !samePoint(c, state.pin)) {
    setDrawer(false);
    if (state.draw || state.custom) closeSheet();
    goToCoords(c.lat, c.lon, mode);
    return;
  }
  if (!state.pin) { toast("Pick a spot first: click the map, search a place or enter coordinates.", 4500); return; }
  setDrawer(false);
  runAnalysis(mode);
}
$("se-rooftop").addEventListener("click", () => analysePin("rooftop"));
$("se-farm").addEventListener("click", () => analysePin("farm"));
// the custom solar area tool, as from the "Draw your own solar area" button of the farm and district panels; with a pin it
// starts there
$("se-draw").addEventListener("click", () => {
  firstUse();
  if (!S) { loadingToast(); return; }
  if (state.review) { toast("Review mode is on: close its panel (×) first."); return; }
  setDrawer(false);
  if (state.pin && !state.draw && map.getZoom() < DRAW_MIN_ZOOM) map.setView([state.pin.lat, state.pin.lon], DRAW_MIN_ZOOM, { animate: false });
  startDraw();
});
// coordinates: the same way as "lat, lon" typed in the search (India's grid, the district check, the outside-India message)
$("se-coords").addEventListener("submit", (e) => {
  e.preventDefault();
  firstUse();
  const la = $("se-lat").value.trim(), lo = $("se-lon").value.trim(), lat = +la, lon = +lo;
  if (!la || !lo || !Number.isFinite(lat) || !Number.isFinite(lon)) { toast(COORDS_HELP); return; }
  if (!S) { loadingToast(); return; }
  setDrawer(false);
  goToCoords(lat, lon);
});
/** Go to a point and drop the pin there; with mode, analyse it once the pin is down. */
function goToCoords(lat, lon, mode = null) { goTo({ name: `${lat}, ${lon}`, lat, lon, kind: "coordinates", d: null }, mode); }
for (const id of ["se-lat", "se-lon"]) $(id).addEventListener("input", coordPrefixes);
$("se-radius").addEventListener("input", (e) => setRadius(+e.target.value));

// ---------------------------------------------------------------- search: place names (OSM, site/data/places/) or "lat, lon"
const q = $("q"), sugg = $("sugg");
const places = createPlaceSearch(tracked, { limit: 8 });
let shown = [], shownFor = null, shownComplete = false, active = -1, searchTok = 0;
const KIND_TXT = { state: "State / UT", district: "District", city: "City", town: "Town", suburb: "Suburb", village: "Village",
                   neighbourhood: "Neighbourhood", hamlet: "Hamlet" };
function coords(text) {
  const m = text.match(/^\s*(-?\d{1,2}(?:\.\d+)?)\s*°?\s*[NnSs]?\s*[,;\s]\s*(-?\d{2,3}(?:\.\d+)?)\s*°?\s*[EeWw]?\s*$/);
  return m ? { lat: +m[1], lon: +m[2] } : null;
}
const inGrid = (lat, lon) => lat >= INDIA_GRID.lat[0] && lat <= INDIA_GRID.lat[1] && lon >= INDIA_GRID.lon[0] && lon <= INDIA_GRID.lon[1];
function placeWhere(it) {
  if (it.kind === "coordinates") return "Go to point";
  if (it.kind === "state") return KIND_TXT.state;
  const dd = it.d === null || it.d === undefined ? null : S?.district(S.names[it.d]);
  if (it.kind === "district") return dd ? `District · ${dd.state}` : "District";
  return `${KIND_TXT[it.kind] || it.kind}${dd ? ` · ${dd.name}, ${dd.state}` : ""}`;
}
/** Show the suggestions for text: the index first (states, districts, cities, towns), then the shard of smaller places. */
async function render(text) {
  const tok = ++searchTok;
  const c = coords(text);
  if (c) { shown = [{ name: `${c.lat}, ${c.lon}`, lat: c.lat, lon: c.lon, kind: "coordinates", d: null }]; paint(text, true); return; }
  if (normPlace(text).length < 2) { closeSugg(); return; }
  let r = places.search(text);
  shown = r.results; paint(text, r.complete);
  if (r.complete) return;
  try { await places.prepare(text); } catch {
    if (tok === searchTok) { paint(text, true); toast("Place names could not load. You can still click the map or type coordinates."); }
    return;
  }
  if (tok !== searchTok) return;
  r = places.search(text); shown = r.results; paint(text, r.complete);
}
function paint(text, complete) {
  shownFor = text; shownComplete = complete;
  active = shown.length ? 0 : -1; sugg.innerHTML = "";
  if (!shown.length) {
    const li = document.createElement("li"); li.className = "empty";
    const m = S?.meta, part = m && m.states.length < m.states_and_uts ? ` (this build covers ${m.states.length} of the ${m.states_and_uts} states and union territories)` : "";
    li.textContent = complete ? `No place in India matches${part}. Try another spelling, or type lat, lon.` : "Loading place names…";
    sugg.appendChild(li);
  }
  shown.forEach((it, i) => {
    const li = document.createElement("li"); li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(i === active));
    const nm = document.createElement("span"); nm.className = "nm";
    const t = text.trim().toLowerCase(), at = it.name.toLowerCase().indexOf(t);
    if (at >= 0 && t) nm.innerHTML = `${esc(it.name.slice(0, at))}<mark>${esc(it.name.slice(at, at + t.length))}</mark>${esc(it.name.slice(at + t.length))}`; else nm.textContent = it.name;
    const meta = document.createElement("span"); meta.className = "meta";
    meta.textContent = placeWhere(it);
    li.append(nm, meta); li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(it); }); sugg.appendChild(li);
  });
  sugg.classList.add("open"); q.setAttribute("aria-expanded", "true");
}
function closeSugg() { sugg.classList.remove("open"); q.setAttribute("aria-expanded", "false"); active = -1; }
function choose(it) {
  closeSugg(); q.blur(); firstUse();
  if (!S) return;
  q.value = it.name;
  setDrawer(false);
  goTo(it);
}
/** Go to a place or a point and drop the pin there (a state opens its panel); with mode, analyse it once the pin is down. */
function goTo(it, mode = null) {
  if (it.kind === "state" && ST[it.name]) { goSeq++; pendingGo = null; showStatePanel(it.name); return; }
  if (!inGrid(it.lat, it.lon)) { toast(`That point is outside India (the map covers about ${INDIA_GRID.lat.join("–")} °N, ${INDIA_GRID.lon.join("–")} °E).`); return; }
  const seq = ++goSeq;                                    // this flight replaces an earlier one: that one drops no pin
  pendingGo = null;                                       // (nor runs an analysis asked for meanwhile)
  const district = districtAt(it.lat, it.lon), dd = district && S.district(district);
  const label = it.kind === "district" ? `${it.name} district` : it.kind === "coordinates" ? `Point ${it.name}`
    : `${it.name} (${it.kind}${dd ? ", " + dd.name : ""})`;
  let z = it.kind === "district" ? 9 : it.kind === "city" ? 11 : 12;
  if (state.draw) {                  // while drawing, a search only moves the map, and not below the drawing zoom limit
    if (z < map.getMinZoom()) { z = map.getMinZoom(); warnZoom(); }
    map.flyTo([it.lat, it.lon], z, { duration: 0.9 });
    return;
  }
  if (!district) { map.flyTo([it.lat, it.lon], Math.max(map.getZoom(), 8), { duration: 0.9 }); toast(outsideMessage(S.meta), 6000); return; }
  if (it.kind === "district" && dd?.bbox) {
    const b = dd.bbox;
    map.flyToBounds([[b[1], b[0]], [b[3], b[2]]], { ...FIT_PAD(0), duration: 0.9, maxZoom: 11 });
  } else map.flyTo([it.lat, it.lon], z, { duration: 0.9 });
  // the pin drops when the flight ends; an analysis asked for meanwhile (left panel) runs on that pin
  const go = pendingGo = { mode, t: Date.now() };
  map.once("moveend", () => {
    if (pendingGo === go) pendingGo = null;
    if (seq !== goSeq) return;                            // a newer search or coordinates took over while this one flew
    pickPoint(it.lat, it.lon, label);
    if (go.mode && state.pin && state.pin.lat === it.lat && state.pin.lon === it.lon) runAnalysis(go.mode);
  });
}
let searchTimer = null;
q.addEventListener("focus", () => { places.load().then(() => { if (document.activeElement === q && q.value) render(q.value); })
  .catch(() => toast("Place names could not load. You can still click the map or type coordinates.")); });
q.addEventListener("input", () => {
  clearTimeout(searchTimer);
  if (normPlace(q.value).length < 2 && !coords(q.value)) { searchTok++; closeSugg(); return; }
  searchTimer = setTimeout(() => render(q.value), 80);
});
q.addEventListener("keydown", async (e) => {
  const move = (k) => { if (!shown.length) return; active = (active + k + shown.length) % shown.length; [...sugg.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === active))); };
  if (e.key === "ArrowDown") { e.preventDefault(); if (sugg.classList.contains("open")) move(1); else render(q.value); }
  else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
  else if (e.key === "Enter") {
    e.preventDefault();
    clearTimeout(searchTimer);
    // the list on screen is for this text and complete: take the highlighted row; otherwise search first, then take the best
    if (!(shownFor === q.value && shownComplete && sugg.classList.contains("open"))) { await places.load().catch(() => {}); await render(q.value); }
    if (shown.length) choose(shown[Math.max(active, 0)]);
  } else if (e.key === "Escape") { closeSugg(); q.blur(); }
});
q.addEventListener("blur", () => setTimeout(closeSugg, 120));

// ---------------------------------------------------------------- the empty results panel: India at a glance (meta.json only)
function showGlance() {
  const m = S.meta, I = m.india, tr = I.tracker || {}, of = I.official || {}, nS = m.states.length, all = nS === m.states_and_uts;
  $("se-glance").innerHTML = `<div class="grid2">
      <div class="stat sun"><div class="v">${num(I.potential_mw)} MW</div><div class="l">rooftop potential on ${num(I.candidates)} roofs (upper bound)</div></div>
      <div class="stat farm"><div class="v">${num(I.farm_mw)} MW</div><div class="l">solar farm land passing the screening (${num(I.farm_patches)} patches)</div></div>
      <div class="stat"><div class="v">${num(tr.installs)}</div><div class="l">rooftop systems installed: ${TRACKER}, ${dateTxt(tr.as_on)}</div></div>
      <div class="stat"><div class="v">${num(of.installs)}</div><div class="l">installations, official: Lok Sabha USQ 1698 (MNRE), as on ${dateTxt(of.as_on)}</div></div></div>
    <div class="note">${num(I.districts)} districts in ${all ? `all ${nS} states and union territories` : `${nS} of the ${m.states_and_uts} states and union territories (this build of the data)`}.
      Rooftop and solar-farm potential are two possibilities on different land: never added together.</div>
    <button class="btn-tool" type="button" data-glance="india">India &amp; State Totals</button>`;
  $("se-glance").querySelector("[data-glance]").addEventListener("click", () => $("t-state").click());
}

// ---------------------------------------------------------------- start
const perf = { scriptMs: performance.now() };            // timings for the browser check: script start, first paint, last analysis
let indiaBounds = L.latLngBounds(INDIA_VIEW);
(async () => {
  let india;
  try {
    [S, ST, india] = await Promise.all([openStore(tracked, { maxTiles: MAX_TILES }), getJSON("states.json"), getJSON("india.geojson")]);
  } catch (err) {
    if (location.protocol === "file:") return;           // index.html already says how to open the page (no data on file://)
    $("loader").innerHTML = `<span>The map data could not load (${esc(err.message)}). Please reload the page.</span>`;
    $("se-status").dataset.state = "error"; $("se-status-text").textContent = "Map data could not load";
    return;
  }
  indiaBounds = drawMask(india);
  map.fitBounds(indiaBounds, { ...FIT_PAD(0), animate: false });
  fitWhenShown = !map.getSize().x || !map.getSize().y;
  drawDistricts();
  // the left panel's radius slider: the same range as the pin popup's (meta.json max_radius_km)
  const rs = $("se-radius");
  rs.max = S.meta.max_radius_km; rs.disabled = false; $("se-rmax").textContent = `${S.meta.max_radius_km} km`;
  setRadius(Math.min(state.radius, S.meta.max_radius_km));
  showGlance();
  review = initReview({ map, state, $, esc, toast, openSheet, closeSheet, setBase, getJSON: once, tip,
                        detailZoom: ZOOM.detail, grid: INDIA_GRID,
                        showSolar: (on) => { state.solarHidden = !on; refreshSolar(); } });
  $("loader").classList.add("done");
  updateStatus();
  perf.firstPaintMs = performance.now();                  // since the page was opened (performance.timeOrigin)
  refreshView();
  // after the first paint: state borders (a light file the India panel also uses)
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 300));
  idle(() => { drawStates().catch(() => {}); });
  window.__solarMap = { map, state, solarMarkers, perf, store: () => S, view, ready: () => Promise.resolve(S), hiddenRoofs: () => hiddenRoofs,
                        districtLayer: () => districtLayer, solarOn: () => map.hasLayer(solarLayer), zoom: ZOOM };   // for tools/check_site.py
})();
