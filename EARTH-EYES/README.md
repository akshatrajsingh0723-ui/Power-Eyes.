# Earth Intelligence Platform & Odisha Solar Map

This repository combines two projects:

1. **Earth Intelligence Platform** (`frontend/`, `backend/`): **Forest Eyes** (deforestation) + **River Eyes** (rivers, water quality, hydropower siting) + **Solar Eyes** (the India Solar Map: rooftop and solar-farm potential of every district of India) + **Hazard Lens** (Gemma 4 reads a satellite image together with live river, flood, terrain, rain, soil and forest data), plus planting leaderboard, tree shop, and `/admin27` site administration.
2. **Odisha Solar Map** (`site/`): interactive map of rooftop and solar farm potential in Odisha — mapped solar, district adoption, and area analysis from open data.

---

## 1. Earth Intelligence Platform

### Project structure

```
frontend/                 everything the browser loads (served as-is)
  index.html              shell: Forest ⇄ River switch, Hazard Lens toggle, transition animation
  transition.css/.js      the water / forest transition
  forest-eyes/            Forest Eyes app (map, 3D globe, Treeko assistant, "Which trees can grow here?" planner, leaderboard, tree shop)
  river-eyes/             River Eyes app (river network, site conditions, water quality, City Power Planner, River Dam Atlas)
  solar-eyes/             Solar Eyes: the India Solar Map (indian-solar/site) in the Earth Eyes style. data/, vendor/,
                          js/analysis.js and js/review.js are copies; refresh them with `npm run sync-solar -- ../indian-solar`
  hazard/                 Hazard Lens page
  admin27/                Site configuration, leaderboard, and tree shop admin console
backend/                  Node.js server, no npm packages needed (Node 22+)
  server.js               HTTP server: serves frontend/ and every /api route
  gemma.js                shared Gemma 4 client (Amazon Bedrock → Google AI Studio → backup model)
  hazard.js               Hazard Lens: gathers data + satellite image, asks Gemma 4
  dam.js                  hydropower screening: one river, a whole river (atlas), or a city's demand
  rivers.js               HydroRIVERS network: nearest river, tracing, map layer
  water-snap.js           centres close-up river lines on the real water (JRC Global Surface Water)
  water.js                water quality (turbidity, chlorophyll) from Sentinel-2 images
  site.js                 site conditions: soil, earthquakes, river flow
  soil.js                 instant India soil lookups (SoilGrids grid)
  elevation.js            elevation from AWS Terrain Tiles
  forest-api.js           Forest Eyes API: Treeko chat + Global Forest Watch proxy
  forest-extent.js        tree cover in 2000 inside the analysis box (for the annual deforestation rate)
  trees.js                Forest Eyes tree planner: climate (ERA5), soil, air (CAMS) and per-tree reports
  tree-traits.js          team-sourced tree data (data/tree-traits/): validation and merge
  tdwg.js                 botanical region of a point, for Kew's native / introduced records
  rainfall.js             long-term annual rainfall (CHPclim grid, data/rain_chpclim.bin)
  leaderboard.js          planting leaderboard persistence
  shop.js                 tree shop catalog and order persistence
  site-config.js          live site configuration persistence (/admin27)
  data/                   river network (HydroRIVERS), India soil grid (SoilGrids) and tree requirements (FAO ECOCROP), prebuilt
  datasets/               real data exports for the demo places (CSV) + sources and licences
  scripts/                rebuild data/ and datasets/ from the original sources
```

### Run locally

```
copy .env.example .env      # then add your keys to .env (never commit it)
npm start                   # or: node backend/server.js
```
Open http://localhost:8080 — useful links: `#river` (opens River Eyes), `#solar` (opens Solar Eyes), `#lens` (opens the Hazard Lens),
`river-eyes/index.html#plan` (runs the City Power Planner demo), `/admin27` (admin console).

### Deploy (Render, free)

`render.yaml` describes the service. Push this folder to GitHub, then on render.com:
**New → Blueprint →** pick the repository, paste the secret keys when asked, **Apply**.

### Keys (`.env`, or the host's environment settings)

| Variable | Needed for |
|---|---|
| `GEMINI_API_KEY` | Gemma 4 via Google AI Studio (Treeko, Aqua, Hazard Lens) |
| `GEMINI_API_KEYS` | optional: several Google AI keys, comma-separated. Every AI request is sent with all of them at once and the first good answer is used; a key that hits its quota or is rejected is skipped for a while. Faster and more reliable, but each request uses quota on every key |
| `GFW_API_KEY` | Global Forest Watch tree-loss analysis in Forest Eyes (without it, Global Nature Watch is used) |
| `ADMIN_TOKEN` | the admin console (`/admin27`) on a public server: a long random secret, entered once per browser tab. Without it the admin API is turned off, except for requests made directly on your own computer (local development) |
| `STATIC_CACHE_MB` | optional: memory for page and map files kept by the server (default 24, counting raw + gzip). Solar Eyes has ~170 MB of map data, so the cache keeps only the most recently used files |
| `BEDROCK_API_KEY`, `BEDROCK_MODEL_ID`, `BEDROCK_REGION` | optional: Gemma 4 on Amazon Bedrock, tried first |

**AI misuse protection.** Keys stay on the server and are never sent to the browser. The AI routes only accept JSON
from this site's own pages (other websites are refused) and are rate-limited per visitor and site-wide, per 10 minutes
and per day (`CHAT_MAX_*`, `AI_MAX_*`, `AI_MAX_PER_DAY`, `AI_MAX_SITE_PER_DAY`). Treeko and Aqua answer only questions
about the project: code requests, attempts to change or read their rules or the keys, and clearly unrelated tasks are
refused before the model is called, and an answer the model marks as off-topic is replaced by the refusal
(`frontend/forest-eyes/ai-guard.js`).

### Data sources

HydroRIVERS / HydroSHEDS (Lehner & Grill 2013) · GloFAS v4 via Open-Meteo · ISRIC SoilGrids 2.0 ·
ESA Sentinel-2 (Microsoft Planetary Computer) · JRC Global Surface Water (Pekel et al. 2016) ·
UMD / Hansen tree cover loss via Global Forest Watch / Global Nature Watch · USGS earthquake catalogue ·
AWS Terrain Tiles · Esri World Imagery · Open-Meteo weather · ERA5 reanalysis · NASA POWER (MERRA-2) · WorldClim 2.1 ·
CHPclim rainfall · CAMS air quality ·
Kew WCVP native ranges ·
FAO ECOCROP tree requirements (via Recocrop) · UNECE critical levels for vegetation. Details and citations: `backend/datasets/README.md`.

All results are screening estimates, not engineering or official hazard assessments.

---

## 2. Odisha Solar Map (`site/`)

Interactive map of rooftop and solar farm potential in Odisha: mapped solar, district adoption and area analysis from open data.

### Run locally

    python -m http.server 8000 --directory site

Then open http://localhost:8000/

### Deploy

`.github/workflows/pages.yml` deploys `site/` to GitHub Pages when `site/**` changes on `main`.

### Data and licences

OpenStreetMap (ODbL), Google-Microsoft Open Buildings by VIDA (ODbL), ESA WorldCover 2021 (CC BY 4.0), Copernicus DEM, NASA POWER, DataMeet (CC BY 4.0). Leaflet 1.9.4 (BSD-2-Clause). See `DATA-LICENCES.md`.
