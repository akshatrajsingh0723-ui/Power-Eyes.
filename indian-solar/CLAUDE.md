# Project rules for Claude (and humans)

India Solar Map: rooftop and solar-farm potential, mapped solar and PM Surya Ghar adoption for every district of India.
It extends the Odisha Solar Map (github.com/akshatrajsingh0723-ui/Odisha-Solar-, Odisha Energy Innovathon 2027) from one
state to the whole country, with the same method. The decisions as built, the file contracts and the status are in
`docs/INDIA_PLAN.md`; provenance and open items in `DATA.md`; run and rebuild in `README.md`.

## Non-negotiables
- **Authentic data only.** Never invent, estimate-and-hide, or simulate data. Every dataset needs a row in `DATA.md`
  with source URL, licence read from the primary source, access date, and SHA-256 for saved files (or, for files read in
  place over HTTP, the object key, byte size, ETag and Last-Modified).
- Third-party data must be labelled as such everywhere it appears.
- Keep **technical potential** and **adoption opportunity** as separate metrics. Never add farm MW to rooftop MW.
- Every assumption is a named parameter (`app/model.py::Params`, `app/farms.py::FarmParams`). No magic constants.
- The official adoption anchor is Lok Sabha USQ 1698 (MNRE annexure, state-wise, as on 27-07-2026). District numbers come
  from the Solentra tracker snapshots (third-party). Do not mix them silently.
- Do not quote PM-KUSUM rules, hectares per MW, slope limits or substation distances from memory: cite a saved, hashed
  primary document, or make the value a parameter labelled "assumption".
- Do not use WDPA (its licence forbids this use); use OSM protected areas.

## Layout
- `site/` is the published product: a static map website (GitHub Pages / Render static site). It reads only `site/data/`.
- `app/` holds the tested Python model the website numbers come from (`model.py`, `farms.py`, `site_analysis.py`). The
  Streamlit UI was removed upstream; `app/data/` holds the model inputs (large files are git-ignored).
- `src/` is the pipeline (`python src/fetch_data.py`, `--list` for the steps). `data/raw` and `data/processed` are
  git-ignored, except small evidence and the provenance files (manifests, `.sha256`/`.md5`, the VIDA file lists,
  `data/processed/osm/manifest.json`). `data/corrections/` holds the hand-curated files (district crosswalk, boundary
  decisions, solar corrections). `docs/` holds the plan, the validation samples and `input_sha256.txt`.
- Tests: `.venv/bin/python -m pytest -q` (383 tests, about 5.5 min on the national data; it also runs the
  three Node scripts `tests/site_parity.mjs`, `site_district.mjs`, `site_custom_area.mjs`, which also run alone with
  `node`), and the browser check
  `.venv/bin/python tools/check_site.py SHOT_DIR` (Playwright).

## Working notes
- Use the venv: `.venv/bin/python` (macOS).
- Memory is 16 GB and disk is limited: stream large files, process the farm layer state by state, never load all
  footprints or all of India at 10 m at once. Footprints are read in place over HTTP, never downloaded whole.
  `src/build_site.py` peaks at about 5.6 GB on the national data.
- Footprint licence is ODbL. Keep the attribution lines in the website's About panel and in README.
- Nothing is committed or pushed unless the owner asks.
