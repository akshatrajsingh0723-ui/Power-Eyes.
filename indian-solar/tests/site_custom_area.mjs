// Runs the custom-solar-area maths of the website (site/js/analysis.js) in Node.
// Usage: node tests/site_custom_area.mjs [cases.json] [data_dir]
//   cases: {rings: [[[lat, lon], ...], ...], pairs: [[i, j], ...], district}
//   prints {areas, selfx, overlaps, solar, outside, module}. Called by tests/test_site_parity.py.
// Without a cases file it measures a 0.01 x 0.01 degree square in the first district of meta.json.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const A = await import(pathToFileURL(join(root, "site", "js", "analysis.js")).href);
const dataDir = process.argv[3] || join(root, "site", "data");
const loadJSON = async (f) => JSON.parse(readFileSync(join(dataDir, f), "utf-8"));
const D = await A.openStore(loadJSON);
const c = process.argv[2] ? JSON.parse(readFileSync(process.argv[2], "utf-8"))
  : { rings: [[[20.30, 85.80], [20.30, 85.81], [20.31, 85.81], [20.31, 85.80]]], pairs: [], district: D.names[0] };
process.stdout.write(JSON.stringify({
  areas: c.rings.map((r) => A.polygonAreaM2(r)),
  selfx: c.rings.map((r) => A.ringSelfIntersects(r)),
  overlaps: c.pairs.map(([i, j]) => A.ringsOverlap(c.rings[i], c.rings[j])),
  solar: A.customSolar(D, c.district, 100000),
  outside: A.customSolar(D, "Atlantis", 100000),
  module: A.MODULE,
}));
