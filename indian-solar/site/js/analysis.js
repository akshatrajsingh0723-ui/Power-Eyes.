// Area analysis and place search for the India Solar Map. No DOM code: the browser (app.js) and Node (tests/*.mjs) both
// import it.
//
// Every per-roof, per-patch and per-district number in site/data/ was written by the project's tested Python
// (src/build_site.py -> app/model.py, app/farms.py, default assumptions). This module only keeps what lies inside a circle,
// district or drawn shape and adds it up, the same way app/site_analysis.py:analyse_area does; tests/test_site_parity.py
// checks that the two agree. Rooftop and farm numbers are kept separate and never added together.
//
// The heavy data come in 1-degree tiles (site/data/tiles/, src/build_site.py), each in two files: tiles/<key>.json (rooftop
// grid cells, large roofs, farm patches) and tiles/solar/<key>.json (mapped solar and its outlines). A store (openStore /
// createStore) loads them on demand: the map draws mapped solar from the solar files alone (ensureSolar), an analysis
// loads both files of each tile it needs (ensureTiles). The synchronous analyses use only what is already loaded and refuse
// ({ok: false, need}) when either file of a tile they need is missing, so a partial sum is never shown. The async helpers
// (analyseAreaAt, analyseDistrictNamed) load what they need first. Districts are numbered by meta.json "districts"
// (index d, Uint16Array: India has 788).

export const EARTH_R_KM = 6371.0088;          // app/site_analysis.py
const RAD = Math.PI / 180;

export function haversineKm(lat0, lon0, lat, lon) {
  const la0 = lat0 * RAD, la = lat * RAD;
  const a = Math.sin((la - la0) / 2) ** 2 + Math.cos(la0) * Math.cos(la) * Math.sin((lon * RAD - lon0 * RAD) / 2) ** 2;
  return 2 * EARTH_R_KM * Math.asin(Math.sqrt(Math.min(Math.max(a, 0), 1)));
}

// ---------- point in polygon (even-odd ray casting, as site_analysis._ring_contains) ----------
function ringContains(ring, x, y) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
    if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
function polygonContains(poly, x, y) {
  if (!ringContains(poly[0], x, y)) return false;
  for (let h = 1; h < poly.length; h++) if (ringContains(poly[h], x, y)) return false;
  return true;
}
function polysOf(geometry) { return geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates; }

/** Is the point inside a GeoJSON Polygon or MultiPolygon (holes respected)? */
export function geometryContains(geometry, lat, lon) {
  return polysOf(geometry).some((poly) => polygonContains(poly, lon, lat));
}

const POLY_INDEX = new WeakMap();   // geojson -> {boxes, polys, names}, built once (= site_analysis._polygon_index)
function polygonIndex(geojson) {
  let ix = POLY_INDEX.get(geojson);
  if (ix) return ix;
  const boxes = [], polys = [], names = [];
  for (const f of geojson.features) {
    for (const poly of polysOf(f.geometry)) {
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (const [x, y] of poly[0]) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
      boxes.push(x0, y0, x1, y1); polys.push(poly); names.push(f.properties.district);
    }
  }
  ix = { boxes: Float64Array.from(boxes), polys, names };
  POLY_INDEX.set(geojson, ix);
  return ix;
}

/** Key of the district (OpenStreetMap boundaries, site/data/districts.geojson) containing the point, or null when it is in
 *  no district of the data. The first feature in file order whose polygon holds the point wins (as app/site_analysis.py). */
export function locateDistrict(geojson, lat, lon) {
  const { boxes, polys, names } = polygonIndex(geojson);
  for (let i = 0; i < polys.length; i++) {
    const b = 4 * i;
    if (!(boxes[b] <= lon && lon <= boxes[b + 2] && boxes[b + 1] <= lat && lat <= boxes[b + 3])) continue;
    if (polygonContains(polys[i], lon, lat)) return names[i];
  }
  return null;
}

/** Why a point gets no analysis (= app/site_analysis.outside_message). */
export function outsideMessage(meta) {
  const n = meta.states.length, total = meta.states_and_uts;
  const where = n === total ? `all ${n}` : `${n} of the ${total}`;
  return `This point is not inside any district in this map's data: ${meta.districts.length.toLocaleString("en-US")} districts in ${where} `
    + "states and union territories of India (OpenStreetMap boundaries). Land outside them has no data here.";
}

/** {cols, rows} -> array of objects. */
export function rowsToObjects(t) { return t.rows.map((r) => Object.fromEntries(t.cols.map((k, i) => [k, r[i]]))); }

/** Identity of a listed large roof (= app/model.py roof_key): district | lat, lon to 6 decimals | area to 0.1 m2. */
export const roofKey = (district, lat, lon, a) => `${district}|${(+lat).toFixed(6)}|${(+lon).toFixed(6)}|${(+a).toFixed(1)}`;

// ---------------------------------------------------------------- the tile store
const tileOf = (v0, v, step) => Math.floor((v - v0) / step);

const EMPTY_CELLS = { id: [], d: [], n: [], h: [], a: [], ha: [] };
/** The heavy file of one tile (tiles/<key>.json) as arrays the analysis scans quickly; raw null: the tile has no such file
 *  (no cells, roofs or farms). */
function prepareTile(raw, key, g) {
  const c = raw ? raw.cells : EMPTY_CELLS, n = c.id.length, s = g.id_stride;
  const cells = { n, id: Int32Array.from(c.id), d: Uint16Array.from(c.d), cand: Int32Array.from(c.n), home: Int32Array.from(c.h),
                  area: Float64Array.from(c.a), harea: Float64Array.from(c.ha), lat: new Float64Array(n), lon: new Float64Array(n) };
  for (let i = 0; i < n; i++) {
    const id = cells.id[i];
    // cell centre exactly as site_analysis.cells_in_circle computes it: origin + (index + 0.5) * size
    cells.lon[i] = g.lon0 + ((id % s) + 0.5) * g.grid_deg;
    cells.lat[i] = g.lat0 + (Math.floor(id / s) + 0.5) * g.grid_deg;
  }
  return { key, cells, roofs: raw ? rowsToObjects(raw.roofs) : [], farms: raw ? rowsToObjects(raw.farms) : [] };
}
/** The solar file of one tile (tiles/solar/<key>.json): mapped solar rows and their outlines; raw null: none mapped there. */
function prepareSolar(raw, key) {
  return { key, solar: raw ? rowsToObjects(raw.solar) : [],
           solarGeom: raw ? raw.solar_geom : { type: "FeatureCollection", features: [] } };
}

/**
 * The website's data store. base: {meta (meta.json), districts (districts.json), geojson (districts.geojson),
 * tileIndex (tiles/index.json)}; loadJSON(path) -> Promise of the parsed file, path relative to site/data/.
 * Each tile has two parts, loaded and kept apart: "heavy" (tiles/<key>.json, the store's `tiles`) and "solar"
 * (tiles/solar/<key>.json, `solarTiles`). A part whose file the index lists with 0 bytes has no file and is kept as empty
 * without a request. opts.maxTiles: tiles kept per part (least recently used ones are dropped beyond it; default 96).
 */
export function createStore(base, loadJSON, { maxTiles = 96 } = {}) {
  const meta = base.meta, g = meta.grid, names = meta.districts;
  const dIndex = new Map(names.map((n, i) => [n, i]));
  const index = base.tileIndex.tiles, col = Object.fromEntries(base.tileIndex.cols.map((c, i) => [c, i]));
  const tiles = new Map(), solarTiles = new Map(), info = new Map();
  const PARTS = {
    heavy: { map: tiles, pending: new Map(), dir: meta.tiles.dir, bytes: col.bytes, prepare: (raw, k) => prepareTile(raw, k, g) },
    solar: { map: solarTiles, pending: new Map(), dir: meta.tiles.solar_dir, bytes: col.solar_bytes, prepare: prepareSolar },
  };
  /** Load one part of the tiles (each once; concurrent calls share the request), then drop that part's least recently
   *  used tiles beyond maxTiles (never those just asked for). */
  async function ensure(part, keys) {
    const P = PARTS[part];
    await Promise.all(keys.filter((k) => !P.map.has(k)).map((k) => {
      if (!P.pending.has(k)) {
        const file = index[k]?.[P.bytes] === 0 ? Promise.resolve(null) : loadJSON(`${P.dir}${k}.json`);
        P.pending.set(k, file.then((raw) => { P.map.set(k, P.prepare(raw, k)); }).finally(() => P.pending.delete(k)));
      }
      return P.pending.get(k);
    }));
    for (const k of keys) { const t = P.map.get(k); if (t) { P.map.delete(k); P.map.set(k, t); } }   // most recent last
    const keep = new Set(keys);
    for (const k of P.map.keys()) { if (P.map.size <= Math.max(maxTiles, keys.length)) break; if (!keep.has(k)) P.map.delete(k); }
  }
  /** Bytes still to download for these parts of the keys (tiles/index.json "bytes" and "solar_bytes"). */
  function toLoad(keys, parts) {
    let n = 0;
    for (const k of keys) for (const p of parts) if (!PARTS[p].map.has(k)) n += index[k]?.[PARTS[p].bytes] || 0;
    return n;
  }
  let subs = null, subsP = null;
  const S = {
    meta, P: meta.params, F: meta.farm_params, grid: g, names, dIndex, ghi: meta.ghi, geojson: base.geojson,
    tileIndex: index, tiles, solarTiles, districtTable: base.districts,
    get subs() { return subs; },
    /** One district's row of districts.json as an object (null if unknown). */
    district(name) {
      const d = dIndex.get(name);
      if (d === undefined) return null;
      if (!info.has(d)) { const t = base.districts; info.set(d, Object.fromEntries(t.cols.map((k, i) => [k, t.rows[d][i]]))); }
      return info.get(d);
    },
    /** Tiles (that exist) touched by the box south, west, north, east (degrees). */
    tilesForBox(s, w, n, e) {
      const td = g.tile_deg, out = [];
      const y0 = tileOf(g.lat0, s, td), y1 = tileOf(g.lat0, n, td), x0 = tileOf(g.lon0, w, td), x1 = tileOf(g.lon0, e, td);
      for (let ty = y0; ty <= y1; ty++) for (let tx = x0; tx <= x1; tx++) { const k = `${ty}_${tx}`; if (k in S.tileIndex) out.push(k); }
      return out;
    },
    /** Tiles holding every feature within rKm of the point: its bounding box (a little wider than the analysis' own box,
     *  so no tile is ever missed) plus one grid cell. */
    tilesForCircle(lat, lon, rKm) {
      const dLat = rKm / 110 + g.grid_deg;
      const dLon = rKm / (110 * Math.max(Math.cos(Math.min(Math.abs(lat) + dLat, 89) * RAD), 0.01)) + g.grid_deg;
      return S.tilesForBox(lat - dLat, lon - dLon, lat + dLat, lon + dLon);
    },
    /** Every tile holding any of the district's cells, roofs, farm patches or mapped solar (districts.json "tiles"). */
    tilesForDistrict(name) { const d = S.district(name); return d ? d.tiles.slice() : []; },
    /** The keys among keys whose heavy or solar part is not loaded (what an analysis still needs). */
    missingTiles(keys) { return keys.filter((k) => !tiles.has(k) || !solarTiles.has(k)); },
    /** Are both parts of every tile loaded (what an analysis needs)? */
    hasTiles(keys) { return keys.every((k) => tiles.has(k) && solarTiles.has(k)); },
    /** Is the solar part of every tile loaded (what drawing mapped solar needs)? */
    hasSolar(keys) { return keys.every((k) => solarTiles.has(k)); },
    /** Keys whose two parts are both loaded; loaded("heavy") or loaded("solar"): keys with that part loaded. */
    loadedTiles() { return [...tiles.keys()].filter((k) => solarTiles.has(k)); },
    loaded(part) { return [...PARTS[part].map.keys()]; },
    tile(key) { return tiles.get(key); },
    solarTile(key) { return solarTiles.get(key); },
    /** Bytes still to download: both parts of the keys, or their solar parts only (solarOnly). */
    bytesToLoad(keys, solarOnly = false) { return toLoad(keys, solarOnly ? ["solar"] : ["heavy", "solar"]); },
    /** Load both parts of the tiles (an analysis: circle, district). */
    async ensureTiles(keys) { await Promise.all([ensure("heavy", keys), ensure("solar", keys)]); },
    /** Load the solar part of the tiles only (drawing mapped solar in view: names, outlines, links). */
    async ensureSolar(keys) { await ensure("solar", keys); },
    /** Drop loaded tiles, both parts (all, or all but keep). */
    evict(keep = []) {
      const k2 = new Set(keep);
      for (const m of [tiles, solarTiles]) for (const k of [...m.keys()]) if (!k2.has(k)) m.delete(k);
    },
    /** subs.json (every OSM substation the farm screening uses), once. */
    async ensureSubs() {
      if (!subsP) subsP = loadJSON("subs.json").then((t) => { subs = rowsToObjects(t); }).catch((e) => { subsP = null; throw e; });
      return subsP;
    },
    /** Rows of one section (roofs, farms: heavy part; solar: solar part) of the loaded tiles among keys (all loaded by default). */
    rows(section, keys = null) {
      const m = section === "solar" ? solarTiles : tiles;
      return (keys || [...m.keys()]).flatMap((k) => (m.has(k) ? m.get(k)[section] : []));
    },
    /** Outline features (FeatureCollection) of the mapped solar of the loaded solar parts among keys. */
    solarOutlines(keys = null) {
      return { type: "FeatureCollection",
               features: (keys || [...solarTiles.keys()]).flatMap((k) => (solarTiles.has(k) ? solarTiles.get(k).solarGeom.features : [])) };
    },
  };
  return S;
}

/** Load meta.json, districts.json, districts.geojson and tiles/index.json, then make the store. */
export async function openStore(loadJSON, opts = {}) {
  const [meta, districts, geojson, tileIndex] = await Promise.all(
    ["meta.json", "districts.json", "districts.geojson", "tiles/index.json"].map((f) => loadJSON(f)));
  return createStore({ meta, districts, geojson, tileIndex }, loadJSON, opts);
}

const kwpOf = (P, m2) => m2 * P.usable_fraction / P.m2_per_kwp;                 // model.rooftop_cells / big_roofs
const yieldOf = (P, ghi) => ghi * 365 * P.performance_ratio;                    // kWh per kWp per year (model.compute)
const newRoofs = () => ({ candidates: 0, home: 0, larger: 0, roof_area_m2: 0, home_area_m2: 0, potential_kwp: 0, potential_mwh: 0 });
function finishRoofs(roofs, P, ghi) {
  roofs.potential_mw = roofs.potential_kwp / 1000;
  roofs.potential_gwh = roofs.potential_mwh / 1000;
  // a typical home-size roof here, and the system it could hold (the district's sunshine, default assumptions)
  const avg = roofs.home ? roofs.home_area_m2 / roofs.home : null;
  const kw = avg === null ? null : kwpOf(P, avg);
  return { avg_roof_m2: avg, system_kw: kw, kwh_year: kw === null ? null : kw * yieldOf(P, ghi) };
}
function farmSummary(D, rows) {
  const P = D.P, F = D.F;
  const all = rows.sort((a, b) => b.ha - a.ha).map((f) => {
    const mw = f.ha / F.ha_per_mw;
    return { ...f, mw, gwh: mw * D.ghi[f.d] * 365 * P.performance_ratio / 1000 };
  });
  const ok = all.filter((f) => f.ok);
  const sum = (rs, k) => rs.reduce((s, r) => s + r[k], 0);
  return { farm: { patches_any: all.length, area_any_ha: sum(all, "ha"), patches: ok.length, area_ha: sum(ok, "ha"),
                   mw: sum(ok, "mw"), gwh: sum(ok, "gwh") }, farms: ok, farms_all: all };
}
function bigRoofs(D, rows, hidden) {
  const P = D.P;
  return rows.filter((b) => !(hidden && hidden.size && hidden.has(roofKey(D.names[b.d], b.lat, b.lon, b.a))))
    .sort((a, b) => b.a - a.a)
    .map((b) => ({ ...b, kwp: kwpOf(P, b.a), mwh: kwpOf(P, b.a) * D.ghi[b.d] * 365 * P.performance_ratio / 1000 }));
}
const LOADING = "The map data for this area are not loaded yet.";

/**
 * Everything the data say about the circle (sync; both parts of the tiles of tilesForCircle and subs.json must be loaded).
 * Returns {ok:false, reason} outside every district or for a bad radius, and {ok:false, reason, need: {tiles, subs}} when
 * data are missing. opts.hidden: a Set of roofKey()s to leave out (roofs hidden in this browser, not yet in the file).
 */
export function analyseArea(D, lat, lon, rKm, opts = {}) {
  lat = +lat; lon = +lon; rKm = +rKm;
  if (![lat, lon, rKm].every(Number.isFinite) || Math.abs(lat) > 90 || Math.abs(lon) > 180)
    return { ok: false, reason: "Those coordinates are not valid latitude and longitude." };
  if (rKm < 0.5 || rKm > D.meta.max_radius_km)
    return { ok: false, reason: `The radius must be between 0.5 and ${D.meta.max_radius_km} km.` };
  const district = locateDistrict(D.geojson, lat, lon);
  if (district === null) return { ok: false, reason: outsideMessage(D.meta) };
  const keys = D.tilesForCircle(lat, lon, rKm), missing = D.missingTiles(keys);
  if (missing.length || !D.subs) return { ok: false, reason: LOADING, need: { tiles: missing, subs: !D.subs } };
  const P = D.P, di = D.dIndex.get(district), ghi = D.ghi[di];

  // rooftop grid cells whose centre is inside the circle (one row per cell and district); same box as cells_in_circle
  const dLat = rKm / 111.32 + D.grid.grid_deg, dLon = rKm / (111.32 * Math.max(Math.cos(lat * RAD), 0.1)) + D.grid.grid_deg;
  const cells = [], inDist = new Set(), roofs = newRoofs(), big = [], osm = [], farmRows = [];
  for (const k of keys) {
    const T = D.tiles.get(k), C = T.cells;
    for (let i = 0; i < C.n; i++) {
      if (Math.abs(C.lat[i] - lat) > dLat || Math.abs(C.lon[i] - lon) > dLon) continue;
      const dist = haversineKm(lat, lon, C.lat[i], C.lon[i]);
      if (dist > rKm) continue;
      const kwp = kwpOf(P, C.area[i]), mwh = kwp * D.ghi[C.d[i]] * 365 * P.performance_ratio / 1000;
      roofs.candidates += C.cand[i]; roofs.home += C.home[i]; roofs.larger += C.cand[i] - C.home[i];
      roofs.roof_area_m2 += C.area[i]; roofs.home_area_m2 += C.harea[i]; roofs.potential_kwp += kwp; roofs.potential_mwh += mwh;
      inDist.add(D.names[C.d[i]]);
      cells.push({ id: C.id[i], d: C.d[i], lat: C.lat[i], lon: C.lon[i], cand: C.cand[i], home: C.home[i], area: C.area[i], kwp, mwh, dist });
    }
    const within = (rows, out) => { for (const r of rows) { const dist = haversineKm(lat, lon, r.lat, r.lon); if (dist <= rKm) out.push({ ...r, dist }); } };
    within(T.roofs, big); within(D.solarTiles.get(k).solar, osm); within(T.farms, farmRows);
  }
  const home = finishRoofs(roofs, P, ghi);
  const bigList = bigRoofs(D, big, opts.hidden);
  const { farm, farms, farms_all } = farmSummary(D, farmRows);
  let substation = null;
  for (const s of D.subs) {
    const d = haversineKm(lat, lon, s.lat, s.lon);
    if (!substation || d < substation.dist_km) substation = { dist_km: d, name: s.name, kv: s.kv, lat: s.lat, lon: s.lon };
  }
  return { ok: true, lat, lon, r_km: rKm, district, district_index: di, state: D.meta.states[D.meta.district_state[di]].name,
           districts_in_circle: [...inDist].sort(), circle_km2: Math.PI * rKm ** 2, ghi, yield_kwh_per_kwp: yieldOf(P, ghi),
           roofs, home, cells, big: bigList, big_free: bigList.filter((b) => !b.k).length, osm,
           farm, farms, farms_all, substation, tiles: keys };
}

/** analyseArea after loading the tiles (both parts) and substations it needs. */
export async function analyseAreaAt(D, lat, lon, rKm, opts = {}) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const a = analyseArea(D, lat, lon, rKm, opts);
    if (a.ok || !a.need) return a;
    await Promise.all([D.ensureTiles(D.tilesForCircle(+lat, +lon, +rKm)), D.ensureSubs()]);
  }
  return analyseArea(D, lat, lon, rKm, opts);
}

/**
 * Everything the data hold for one whole district (sync; both parts of its tiles must be loaded): its rooftop grid cells,
 * listed large roofs, open-land farm patches and mapped solar. Per-item numbers are worked out as in analyseArea; the totals equal the
 * district's row in districts.json (tests/test_site_parity.py checks every district). opts.hidden as analyseArea.
 */
export function analyseDistrict(D, name, opts = {}) {
  const di = D.dIndex.get(name);
  if (di === undefined) return { ok: false, reason: `${name} is not a district in this map's data.` };
  const keys = D.tilesForDistrict(name), missing = D.missingTiles(keys);
  if (missing.length) return { ok: false, reason: LOADING, need: { tiles: missing, subs: false } };
  const P = D.P, ghi = D.ghi[di], cells = [], roofs = newRoofs(), big = [], osm = [], farmRows = [];
  for (const k of keys) {
    const T = D.tiles.get(k), C = T.cells;
    for (let i = 0; i < C.n; i++) {
      if (C.d[i] !== di) continue;
      const kwp = kwpOf(P, C.area[i]), mwh = kwp * ghi * 365 * P.performance_ratio / 1000;
      roofs.candidates += C.cand[i]; roofs.home += C.home[i]; roofs.larger += C.cand[i] - C.home[i];
      roofs.roof_area_m2 += C.area[i]; roofs.home_area_m2 += C.harea[i]; roofs.potential_kwp += kwp; roofs.potential_mwh += mwh;
      cells.push({ id: C.id[i], d: di, lat: C.lat[i], lon: C.lon[i], cand: C.cand[i], home: C.home[i], area: C.area[i], kwp, mwh });
    }
    for (const r of T.roofs) if (r.d === di) big.push(r);
    for (const r of D.solarTiles.get(k).solar) if (r.d === di) osm.push(r);
    for (const r of T.farms) if (r.d === di) farmRows.push(r);
  }
  const home = finishRoofs(roofs, P, ghi);
  const bigList = bigRoofs(D, big, opts.hidden);
  const { farm, farms, farms_all } = farmSummary(D, farmRows);
  return { ok: true, district: name, district_index: di, state: D.meta.states[D.meta.district_state[di]].name, ghi,
           yield_kwh_per_kwp: yieldOf(P, ghi), roofs, home, cells, big: bigList, big_free: bigList.filter((b) => !b.k).length,
           osm, osm_panels: osm.filter((s) => s.kind !== "plant").length, osm_plants: osm.filter((s) => s.kind === "plant").length,
           farm, farms, farms_all, tiles: keys };
}

/** analyseDistrict after loading the district's tiles (both parts). */
export async function analyseDistrictNamed(D, name, opts = {}) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const a = analyseDistrict(D, name, opts);
    if (a.ok || !a.need) return a;
    await D.ensureTiles(D.tilesForDistrict(name));
  }
  return analyseDistrict(D, name, opts);
}

// ---------- custom solar area (shapes the user draws on the map) ----------

/** Area of a polygon on the sphere in m² (spherical excess, mean Earth radius as haversineKm). ring: [[lat, lon], ...], open. */
export function polygonAreaM2(ring) {
  let s = 0;
  for (let i = 0, n = ring.length; i < n; i++) {
    const [la1, lo1] = ring[i], [la2, lo2] = ring[(i + 1) % n];
    s += (lo2 - lo1) * RAD * (2 + Math.sin(la1 * RAD) + Math.sin(la2 * RAD));
  }
  return Math.abs(s * (EARTH_R_KM * 1000) ** 2 / 2);
}

const orient = (a, b, c) => Math.sign((b[1] - a[1]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[1] - a[1]));
/** Do segments p1-p2 and q1-q2 cross (touching at an end does not count)? Points are [lat, lon]. */
function segmentsCross(p1, p2, q1, q2) {
  const o1 = orient(p1, p2, q1), o2 = orient(p1, p2, q2), o3 = orient(q1, q2, p1), o4 = orient(q1, q2, p2);
  return o1 * o2 < 0 && o3 * o4 < 0;
}
/** A free shape whose edges cross itself has no meaningful area. */
export function ringSelfIntersects(ring) {
  const n = ring.length;
  for (let i = 0; i < n; i++) {
    for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;   // neighbours through the closing edge
      if (segmentsCross(ring[i], ring[(i + 1) % n], ring[j], ring[(j + 1) % n])) return true;
    }
  }
  return false;
}
const ringHas = (ring, [lat, lon]) => ringContains(ring.map(([la, lo]) => [lo, la]), lon, lat);
/** Do two drawn shapes share any land? (Overlapping land would be counted twice.) */
export function ringsOverlap(a, b) {
  for (let i = 0; i < a.length; i++)
    for (let j = 0; j < b.length; j++)
      if (segmentsCross(a[i], a[(i + 1) % a.length], b[j], b[(j + 1) % b.length])) return true;
  return ringHas(b, a[0]) || ringHas(a, b[0]);
}

/**
 * The module used to turn capacity into panel area: 540 Wp, 2.278 m x 1.134 m. Same module as the 6 Dec 2026 home-solar data
 * (homes_meta.json -> layout_sources: Vikram Solar PARADEA 540-565 Wp DCR datasheet). An assumption shown to the user.
 */
export const MODULE = { wp: 540, length_m: 2.278, width_m: 1.134 };
/**
 * A drawn piece of land as a ground-mounted solar plant, with the farm screening's own assumptions: capacity from the land
 * (F.ha_per_mw, MNRE), yearly kWh from the district's sunshine (NASA POWER) x 365 x performance ratio, as farm patches.
 */
export function customSolar(D, district, areaM2) {
  const di = D.dIndex.get(district);
  if (di === undefined) return { ok: false, reason: "This shape is outside every district in this map's data." };
  const ha = areaM2 / 1e4, mw = ha / D.F.ha_per_mw, kwp = mw * 1000, y = yieldOf(D.P, D.ghi[di]);
  const modules = Math.floor(kwp * 1000 / MODULE.wp);
  return { ok: true, district, area_m2: areaM2, ha, mw, kwp, modules, panel_m2: modules * MODULE.length_m * MODULE.width_m,
           yield_kwh_per_kwp: y, kwh_year: kwp * y };
}

/** OSM-mapped solar within rKm of a point, from the loaded solar parts of the tiles: {panels, plants, complete}
 *  (complete: the solar part of every tile the circle needs was loaded). */
export function solarNear(D, lat, lon, rKm) {
  const keys = D.tilesForCircle(lat, lon, rKm);
  let panels = 0, plants = 0;
  for (const k of keys) {
    const T = D.solarTiles.get(k);
    if (T) for (const s of T.solar) if (haversineKm(lat, lon, s.lat, s.lon) <= rKm) s.kind === "plant" ? plants++ : panels++;
  }
  return { panels, plants, complete: D.hasSolar(keys) };
}

// ---------------------------------------------------------------- place search (site/data/places/, src/build_places.py)

/** Searchable form of a place name, all scripts (= build_places.norm_place): NFKD, lower case, Latin accents
 *  (U+0300-U+036F) dropped, anything but letters, marks and numbers to spaces, spaces collapsed. */
export function normPlace(s) {
  return String(s ?? "").normalize("NFKD").toLowerCase().replace(/[̀-ͯ]/g, "")
    .replace(/[^\p{L}\p{M}\p{N}]+/gu, " ").trim();
}
const UTF8 = new TextEncoder();
/** 32-bit FNV-1a of the UTF-8 bytes (= build_places.fnv1a32). */
export function fnv1a32(s) {
  let h = 0x811c9dc5;
  for (const b of UTF8.encode(s)) h = Math.imul(h ^ b, 0x01000193) >>> 0;
  return h >>> 0;
}
/** Shard of a normalised word: FNV-1a of its first prefixChars code points, modulo n (a power of two). */
export function placeShard(word, n, prefixChars = 3) { return fnv1a32([...word].slice(0, prefixChars).join("")) & (n - 1); }

/**
 * Place search over site/data/places/. search(text) is synchronous over what is loaded; prepare(text) loads the index
 * and the query's shard; find(text) does both. Ranking: score (0 a name equals the query, 1 starts with it, 2 a word of a
 * name starts with it, 3 contains it), then kind (state, district, city, town, suburb, village, neighbourhood, hamlet),
 * then shorter name. States, districts, cities and towns are always searched with all four scores; smaller places come
 * from the query's shard with scores 0-2 (see src/build_places.py for exactly what sharding changes).
 * A result: {name, alt [other names], lat, lon, kind, d (district index, null for a state), score}.
 */
export function createPlaceSearch(loadJSON, { limit = 8 } = {}) {
  let index = null, indexP = null;
  const shards = new Map(), pending = new Map();
  const entries = (t) => t.rows.map((r) => {
    const alt = r[1] ? r[1].split("|") : [];
    return { name: r[0], alt, lat: r[2], lon: r[3], kind: r[4], d: r[5], keys: [r[0], ...alt].map(normPlace) };
  });
  function load() {
    if (!indexP) indexP = loadJSON("places/index.json").then((j) => { index = { ...j, entries: entries(j) }; })
      .catch((e) => { indexP = null; throw e; });
    return indexP;
  }
  const shardOf = (nq) => { const w = nq.split(" ")[0]; return w ? placeShard(w, index.shards.n, index.shards.prefix_chars) : null; };
  async function prepare(text) {
    await load();
    const b = shardOf(normPlace(text));
    if (b === null || !index.shards.rows[b] || shards.has(b)) return;
    if (!pending.has(b)) {
      pending.set(b, loadJSON(`places/${String(b).padStart(index.shards.width, "0")}.json`)
        .then((t) => { shards.set(b, entries(t)); }).finally(() => pending.delete(b)));
    }
    await pending.get(b);
  }
  const score = (keys, nq, maxScore) => {
    let best = 9;
    for (const k of keys) {
      if (!k) continue;
      const s = k === nq ? 0 : k.startsWith(nq) ? 1 : (" " + k).includes(" " + nq) ? 2 : k.includes(nq) ? 3 : 9;
      if (s < best) best = s;
    }
    return best <= maxScore ? best : 9;
  };
  /** {results, complete}: complete is false while the index or the query's shard is not loaded yet. */
  function search(text) {
    if (!index) return { results: [], complete: false };
    const nq = normPlace(text);
    if (nq.length < 2) return { results: [], complete: true };
    const b = shardOf(nq), needShard = b !== null && index.shards.rows[b] > 0;
    const hits = [];
    for (const it of index.entries) { const s = score(it.keys, nq, 3); if (s < 9) hits.push([s, it]); }
    for (const it of (needShard && shards.get(b)) || []) { const s = score(it.keys, nq, 2); if (s < 9) hits.push([s, it]); }
    hits.sort((a, c) => a[0] - c[0] || a[1].kind - c[1].kind || a[1].name.length - c[1].name.length);
    return { complete: !needShard || shards.has(b),
             results: hits.slice(0, limit).map(([s, it]) => ({ name: it.name, alt: it.alt, lat: it.lat, lon: it.lon,
                                                               kind: index.kinds[it.kind], d: it.d, score: s })) };
  }
  return { load, prepare, search, async find(text) { await prepare(text); return search(text).results; }, get index() { return index; } };
}
