// Runs the website's whole-district view (site/js/analysis.js analyseDistrictNamed) in Node for every district.
// Usage: node tests/site_district.mjs [data_dir]   prints {district: summary}. Called by tests/test_site_parity.py, which
// compares the totals with site/data/districts.json (written by Python from app/model.py and app/farms.py).
// Tiles are dropped as it goes (store.evict), so memory stays bounded for all of India.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const A = await import(pathToFileURL(join(root, "site", "js", "analysis.js")).href);
const dataDir = process.argv[2] || join(root, "site", "data");
const loadJSON = async (f) => JSON.parse(readFileSync(join(dataDir, f), "utf-8"));
const D = await A.openStore(loadJSON, { maxTiles: 48 });
const out = {};
for (const name of D.names) {
  const a = await A.analyseDistrictNamed(D, name);
  out[name] = { ok: a.ok, reason: a.reason || null, candidates: a.roofs?.candidates, home: a.roofs?.home,
                roof_area_m2: a.roofs?.roof_area_m2, potential_mw: a.roofs?.potential_mw, potential_gwh: a.roofs?.potential_gwh,
                big: a.big?.length, big_free: a.big_free, farm_patches: a.farm?.patches, farm_patches_all: a.farm?.patches_any,
                farm_ha: a.farm?.area_ha, farm_mw: a.farm?.mw, farm_gwh: a.farm?.gwh, osm_panels: a.osm_panels,
                osm_plants: a.osm_plants, n_cells: a.cells?.length, tiles: a.tiles };
}
out.__bad = A.analyseDistrict(D, "Atlantis");
D.evict();
out.__refused = A.analyseDistrict(D, D.names[0]);
process.stdout.write(JSON.stringify(out));
if (!process.argv[2]) process.stderr.write(`analysed ${D.names.length} districts\n`);
