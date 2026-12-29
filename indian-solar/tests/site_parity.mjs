// Runs the website's analysis module (site/js/analysis.js) in Node on site/data/ (or another built folder).
// Usage: node tests/site_parity.mjs [job.json] [data_dir]
//   job: {points: [[lat, lon, r_km], ...], names: [text, ...], queries: [text, ...]}
//   prints {points: [summary per point], norm: [normPlace(name)], shard: [placeShard(first word)], fnv: [fnv1a32(name)],
//           search: [[result, ...] per query], max_ms_25km, refused_without_tiles, refused_with_solar_only}
// Without a job file it analyses the centre of every district's bounding box at 10 km (a quick self-check).
// Called by tests/test_site_parity.py, which compares the output with app/site_analysis.py and src/build_places.py.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { performance } from "node:perf_hooks";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const A = await import(pathToFileURL(join(root, "site", "js", "analysis.js")).href);
const dataDir = process.argv[3] || join(root, "site", "data");
const loadJSON = async (f) => JSON.parse(readFileSync(join(dataDir, f), "utf-8"));
const D = await A.openStore(loadJSON, { maxTiles: 64 });
let job = process.argv[2] ? JSON.parse(readFileSync(process.argv[2], "utf-8")) : null;
if (!job) {
  job = { points: D.names.map((n) => { const b = D.district(n).bbox; return [(b[1] + b[3]) / 2, (b[0] + b[2]) / 2, 10]; }) };
}
let maxMs25 = 0;
const points = [];
for (const [lat, lon, r] of job.points || []) {
  await D.ensureTiles(D.tilesForCircle(lat, lon, r)); await D.ensureSubs();
  const t0 = performance.now();
  const a = A.analyseArea(D, lat, lon, r);
  const ms = performance.now() - t0;
  if (r >= 25) maxMs25 = Math.max(maxMs25, ms);
  if (!a.ok) { points.push({ ok: false, reason: a.reason, need: a.need || null }); continue; }
  points.push({ ok: true, district: a.district, state: a.state, districts_in_circle: a.districts_in_circle, ghi: a.ghi,
                yield: a.yield_kwh_per_kwp, n_cells: a.cells.length, roofs: a.roofs, home: a.home, big: a.big.length,
                big_free: a.big_free, big_kwp: a.big.reduce((s, b) => s + b.kwp, 0), osm: a.osm.length, farm: a.farm,
                substation_km: a.substation ? a.substation.dist_km : null, tiles: a.tiles, ms });
}
// a circle whose tiles are not loaded must refuse, never give a partial sum; so must one with only the tiles' solar files
// loaded (what the map draws mapped solar from)
D.evict();
const firstOk = points.findIndex((p) => p.ok);
const refused = firstOk >= 0 ? A.analyseArea(D, ...job.points[firstOk]) : null;
let solarOnly = null;
if (firstOk >= 0) {
  const [lat, lon, r] = job.points[firstOk], keys = D.tilesForCircle(lat, lon, r);
  await D.ensureSolar(keys);
  const a = A.analyseArea(D, lat, lon, r);
  solarOnly = { ok: a.ok, need: a.need || null, solar_loaded: D.hasSolar(keys) && D.loaded("heavy").length === 0 };
  D.evict();
}
const out = { points, max_ms_25km: maxMs25, refused_without_tiles: refused ? { ok: refused.ok, need: refused.need || null } : null,
              refused_with_solar_only: solarOnly,
              norm: (job.names || []).map(A.normPlace), fnv: (job.names || []).map((n) => A.fnv1a32(n)), search: [] };
if (job.queries && job.queries.length) {
  const P = A.createPlaceSearch(loadJSON, { limit: 8 });
  await P.load();
  out.shards = P.index.shards.n;
  out.shard = (job.names || []).map((n) => { const w = A.normPlace(n).split(" ")[0]; return w ? A.placeShard(w, P.index.shards.n, P.index.shards.prefix_chars) : null; });
  for (const q of job.queries) out.search.push(await P.find(q));
}
process.stdout.write(JSON.stringify(out));
if (!process.argv[2]) process.stderr.write(`analysed ${points.length} points (${points.filter((p) => p.ok).length} inside a district)\n`);
