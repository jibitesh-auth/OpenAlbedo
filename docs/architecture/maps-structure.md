# OpenAlbedo Maps: structure plan

Status: plan. No code has moved yet; `openalbedo/maps/quality/` is the first new package in this layout. Written 2026-12-07 against `main` at `a2be8e4`
(baseline: `python -m pytest -q` → 438 passed, 1 skipped, 2 min 34 s).

OpenAlbedo Maps is the core product. Open Explorer and Deep Explorer (the heat and roof
model) are apps built on top of it. Today the code does not show that order: map search,
ranking, the climate explorer, the roof model, website pages and one city's leftovers
share one 3,746-line file (`openalbedo/api/app.py`), and map logic is spread over
`engine/`, `ingestion/`, `scripts/` and `web/static/js/`.

This document sets the target layout, says where every current file goes, names the dead
and one-city files, and gives an order of small pull requests that keep
`python -m pytest -q` green at every step.

Fixed constraints, unchanged by this plan:

- Running cost stays at ₹0. Builds run in free GitHub Actions; map data lives only on the
  Hugging Face dataset `openalbedo/openalbedo-world-map`; browsers read it directly by
  HTTP range request. Our server never proxies the world.
- The public API is the world map only (see "Endpoints that must not change").
- World-scale first. Bhubaneswar is a test case, never a code path.

---

## 1. The six layers

Each layer may use the layers below it, never the ones above. A layer is a Python
package with one job; the API routes for it live in that package, not in `app.py`.

```
 6  Apps         Maps (web + SDK) · Open Explorer · Deep Explorer
 5  Routing      road graph per region, routes in the browser
 4  Search       forward search, reverse lookup ("where am I"), nearby, Plus Codes
 3  Tiles        base map, buildings, names, roads files; manifest; style
 2  Place graph  one record per real place: stable id, names, kind, location,
                 admin chain, sources, confidence
 1  Sources      OSM, Overture, GeoNames, Wikidata, government open data
```

### Layer 1: sources

One adapter per open source. An adapter only reads and normalises: it knows the
source's format, licence, release date and credit line, and returns plain records. It
does not rank, merge or serve.

| Source | What we take | Licence | Today |
|---|---|---|---|
| OpenStreetMap (Geofabrik extracts) | base map, roads, names, POIs | ODbL | Planetiler, `build_road_graph.py`, `build_osm_names.py` |
| OpenStreetMap live services (Photon, Nominatim, Overpass) | fallback search, Explorer footprints | ODbL; fair-use limits | `ingestion/osm.py` |
| Overture Maps | places (CDLA Permissive 2.0), buildings (ODbL) | as listed | `ingestion/overture.py`, `build_places_*`, `build_overture_buildings_tiles.py` |
| GeoNames | every town and admin area, population, admin codes | CC BY 4.0 | `ingestion/geonames.py`, `ingest_geonames.py` |
| Wikidata | cross-ids (OSM, GeoNames, Overture), names in all languages, importance | CC0 | not yet |
| Government open data | official admin units and codes (for India, LGD codes; census towns), per country | per country (e.g. India GODL), checked before use | not yet |

Rule: every record carries `source`, `source_id`, `source_release` and the source's credit
line. Credit strings live in one module, not in three (`world_map.CREDIT`,
`places_index.CREDIT`, JS literals).

Licence note: the place graph mixes OSM-derived data, so the graph as a database is
published under ODbL with attribution to every source. Overture places alone would allow
more, but one licence for the whole graph is simpler and honest.

### Layer 2: world place graph

Today there is no place identity. The same landmark exists as an Overture place, an OSM
name, a GeoNames entry and maybe a community place, and search merges them per query
(`engine/place_resolution.py`). The graph does that merge once, at build time, and gives
the result a stable id.

- **Entity id.** `oa:` plus a short hash of the first source id that created the entity
  (Overture GERS id preferred, then OSM `n/w/r` id, then GeoNames id). The id never
  changes once issued; later merges keep the oldest id and record the others as aliases.
- **Crosswalk.** `(entity_id, source, source_id, first_seen, last_seen)`. Wikidata links
  (OSM `wikidata=` tag, GeoNames P1566, Overture sources) fill this in for free.
- **Record.** names (with language), kind (one kind table for the whole codebase), point,
  optional footprint id, admin chain (country → state → district → town, from GeoNames
  and government codes), phone and website, `sources[]`, `confidence`.
- **Confidence.** From agreement between sources (the rule already in
  `place_resolution.py`: records of a landmark kind that agree on location), source
  priors, and community answers (`map_game`, `community` places).
- **Storage.** Parquet per 10° cell on Hugging Face (`graph/places_n20e080.parquet`),
  built by an Action. The current search files (`places/*.db.gz`, SQLite FTS) become a
  derived index of the graph, built from it, not from Overture directly.

The graph is new work and comes after the restructure (PR 8 onward). Until then the
existing places index plays its part.

### Layer 3: tiles

Four kinds of file per Geofabrik region, all on Hugging Face, listed in one manifest
(`data/map_regions.json`):

| File | Built by | Read by |
|---|---|---|
| `openalbedo-<region>.pmtiles` (base map, OpenMapTiles schema, z0–14) | `infrastructure/sovereign_tiles/build_sovereign_map.py` (Planetiler) | MapLibre in the browser |
| `openalbedo-buildings-<region>.pmtiles` | `scripts/build_overture_buildings_tiles.py` | MapLibre (3D from z15) |
| `openalbedo-names-<region>…` | `scripts/build_osm_names.py` | search |
| `openalbedo-roads-<region>.bin` | `scripts/build_road_graph.py` | routing, reverse lookup |

Known gaps (from the 2026-12-07 dataset audit): no low-zoom world overview file (z0–6),
parent and child regions overlap in three places, zoom stops at 14. Those are data jobs for
this layer, not code moves.

### Layer 4: search

Forward search (`/api/v1/map/search`, `/api/v1/explore/suggest`), reverse lookup
(`/where`), nearby, Plus Codes. Today the search core (`_suggest`, `_rank_suggestions`,
`_kind_weight`, `_landmark_evidence`, `_fold`, `_zoom_for`, `_plus_code_place`, the Photon
circuit breaker) is ~400 lines inside `app.py`, while `search_intent.py`,
`place_resolution.py` and `map_lookup.py` sit in `engine/`. They become one package with one
entry point that both endpoints call.

### Layer 5: routing

Directions run in the browser (`openalbedo-routing.js`) on the per-region road graph. The
server only serves the `.bin` files for self-hosting. The Python side is the graph builder.
Open items: routes across region borders, turn arrows, speeds without traffic data.

### Layer 6: apps

- **Maps**: the `/maps` page, `maps.js`, the SDK `openalbedo-maps.js`, the offline worker.
- **Open Explorer / Deep Explorer**: the heat and roof model (`core/`, `models/`,
  `cuda/`, most of `engine/`, `ingestion/` satellite and weather code). They use the map
  for the base layer and search; the map never imports them.
- **Website and accounts**: pages, auth, municipal portal, admin. Not a map layer; its own
  package so it stops sharing a file with the map.

---

## 2. Target layout

```
openalbedo/
  config.py                 one place for HF repo, data paths, credits, env vars
  maps/                     layers 1-5 and the Maps API
    sources/                layer 1
      osm_live.py           Photon / Nominatim / Overpass client (from ingestion/osm.py)
      overture.py           places + buildings readers (map half of ingestion/overture.py)
      geonames.py           GeoNamesStore (from ingestion/geonames.py)
      wikidata.py           later
      government/           later, one module per country
    places/                 layer 2
      kinds.py              one kind table (today in 4 places)
      resolution.py         from engine/place_resolution.py
      index.py              from ingestion/places_index.py
      community.py          from ingestion/community.py
      contributions.py      from ingestion/map_game.py (Help the map)
      graph/                later: ids, crosswalk, build
    tiles/                  layer 3
      manifest.py           manifest, regions_at, file naming (from engine/world_map.py)
      style.py              MapLibre style (from engine/world_map.py)
      serve.py              byte-range serving, HF proxy (from app.py)
    search/                 layer 4
      service.py            suggest + rank (from app.py)
      intent.py             from engine/search_intent.py
      external.py           Photon circuit breaker (from app.py)
      lookup.py             where / nearby (from engine/map_lookup.py)
      pluscodes.py          Plus Codes (from engine/map_lookup.py)
    routing/                layer 5: graph build library; scripts stay thin CLIs
    quality/                how good the map is, measured across the world (built first,
                            2026-12-07): search answer key from Wikidata, town coverage,
                            report; CLI scripts/map_benchmark.py, weekly map_benchmark.yml
    stores.py               the lazy singletons: places index, gazetteer, community, OSM client
    api.py                  APIRouter: /api/v1/map/*, /tiles/*, /sdk/maps.js, community places
  explorer/                 layer 6: Open + Deep Explorer
    api.py                  /api/v1/explore/*, simulate, roi, calibrate, materials, gee, feedback
    (core/, models/, cuda/, engine/ heat code move here later, one PR each)
  site/                     website pages, open-data downloads, reports, contribute
    pages.py
  api/
    app.py                  app factory, middleware, include_router; target under 400 lines
    routers_*.py            unchanged for now (accounts, municipal, admin, scale, workspace)
  web/                      templates and static files stay where they are
scripts/                    workflow entry points, paths unchanged until a workflow PR
research/scripts/           one-city and model-training scripts
data/
  map_regions.json, map_region_shapes.json, geofabrik_regions.json   world, unchanged paths
  cities/bhubaneswar/       the one-city files
  validation/               unchanged
```

Why `scripts/` and the world files under `data/` do not move early: the daily
`expand_world_map` workflow and three build workflows call them by path. Moving them is a
workflow change, done last and run once by manual dispatch.

---

## 3. Where every current file goes

Legend: **M** map layer, **X** explorer, **S** site/accounts, **D** dead or unused by the
app, **C** one-city leftover, **K** keep as is.

### `openalbedo/api/app.py` (3,746 lines)

| Lines (approx.) | Content | Goes to |
|---|---|---|
| 1–145 | imports, lifespan, search warm-up | `api/app.py` (warm-up calls `maps.search`); the warm-up query is the literal `"bhubaneswar"` (C): use a neutral query |
| 145–525 | rate limits, CSRF, public-API gate, CSP, security headers, request id | `api/app.py` K (later `api/middleware.py`) |
| 525–720 | templates, asset versioning, singletons, `_render_page`, city headline, world coverage | `site/pages.py`; `_world_coverage` reads `maps.tiles.manifest` |
| 720–1185 | website pages, redirects, open-data downloads, auth and account pages, health, robots, sitemap | `site/pages.py` S |
| 945–967 | `/open-data/bhubaneswar/*` | `site/pages.py`, paths unchanged, files read from `data/cities/bhubaneswar/` C |
| 1126–1145 | `/api/v1/science/cnn-benchmark`, `/api/v1/reports/bhubaneswar` | `explorer/api.py` X/C |
| 1185–1544 | materials, simulate building/batch, ROI | `explorer/api.py` X |
| 1544–1706 | HF settings, store singletons, sovereign status, HF PMTiles proxy | `maps/stores.py`, `maps/tiles/serve.py` M |
| 1706–2130 | SDK, regions, search endpoint, where, nearby, Plus Codes, regions/at, game, layers, style, tile and road serving | `maps/api.py` M |
| 2130–2160 | community places GET/POST | `maps/api.py` M |
| 2160–2480 | Photon breaker, `_suggest`, ranking, kind weights | `maps/search/` M |
| 2480–2620 | climate, weather, street photo, geocode | `explorer/api.py` X |
| 2617–2960 | explore area, heat dose, learning, roof feedback, contribute | `explorer/api.py` X; contribute → `site/` |
| 2960–3575 | footprint evaluation, reported roofs, anchors, vector batch | `explorer/` X |
| 3575–3746 | GEE script, calibrate building | `explorer/api.py` X |

### Python packages

| File | Lines | Layer | Goes to | Note |
|---|---|---|---|---|
| `engine/world_map.py` | 598 | M3 | `maps/tiles/manifest.py` + `maps/tiles/style.py` | split manifest from style |
| `engine/map_lookup.py` | 559 | M4 | `maps/search/lookup.py` + `maps/search/pluscodes.py` | |
| `engine/place_resolution.py` | 154 | M2 | `maps/places/resolution.py` | the seed of graph merging |
| `engine/search_intent.py` | 154 | M4 | `maps/search/intent.py` | kind lists → `places/kinds.py` |
| `ingestion/places_index.py` | 351 | M2 | `maps/places/index.py` | `_KIND` → `places/kinds.py` |
| `ingestion/geonames.py` | 389 | M1 | `maps/sources/geonames.py` | |
| `ingestion/community.py` | 326 | M2 | `maps/places/community.py` | |
| `ingestion/map_game.py` | 156 | M2 | `maps/places/contributions.py` | |
| `ingestion/osm.py` | 683 | M1 + X | Photon/Nominatim → `maps/sources/osm_live.py`; Overpass footprints → `explorer/` | split |
| `ingestion/overture.py` | 1,180 | M1 + X | readers → `maps/sources/overture.py`; microclimate engine → `explorer/` | split; `query_local_bhubaneswar_footprints` is C |
| `ingestion/country_names.json` | — | M1 | `maps/sources/` | |
| `ingestion/basemap.py` | 264 | X | `explorer/` | Esri imagery for roof analysis, not our map |
| `ingestion/fusion.py`, `stac.py`, `gee.py`, `climate.py`, `weather.py`, `change_detection.py` | | X | `explorer/` | |
| `ingestion/drone.py`, `thermal_tir.py`, `sovereign.py` | | D | decide: `explorer/` or delete | imported only by tests |
| `agent/mcp.py`, `community/verification.py` | | D | decide: `explorer/` or delete | imported only by tests |
| `engine/pipeline.py`, `policy.py`, `economics.py`, `batch_calibration.py`, `carbon_ledger.py`, `gis_export.py`, `privacy.py`, `planetary_scale.py`, `fleet_grid.py`, `jobs.py`, `work_orders.py`, `workspace.py` | | X | `explorer/` (later) | |
| `core/*`, `models/*`, `cuda/*`, `learning/*` | | X | `explorer/` (later) | |
| `storage/db.py` | 2,217 | S/X | K for now | `DEFAULT_*_PARQUET` and `ensure_bhubaneswar_indexed` are C |
| `storage/auth.py`, `storage/cache.py` | | S | K | |
| `api/routers_*.py`, `deps.py`, `security.py`, `schemas.py`, `notifications.py` | | S/X | K | `deps.py` seeds the Bhubaneswar index (C) |

### Front end (`openalbedo/web/static/js`)

| File | Lines | Layer | Note |
|---|---|---|---|
| `maps.js` | 485 | Maps app | K |
| `openalbedo-maps.js` | 196 | Maps SDK | K; public at `/sdk/maps.js` |
| `openalbedo-routing.js` | 257 | M5 | K |
| `maps-sw.js` | 90 | Maps app | K; must stay served at `/maps-sw.js` (worker scope) |
| `explorer.js`, `deep_explorer.js`, `oa_think.js` | | X | K |
| `site.js`, `oa_site.js`, `platform.js`, `home_hero.js`, `oa_home.js`, `live_city.js`, `contribute.js`, `admin.js` | | S | K |
| `dashboard.js` (2,978), `bhubaneswar_data.js` (3,064), `css/style.css`, `templates/index.html` | | D + C | only used by `/explorer/legacy`; remove, redirect to `/explorer` |

### Scripts

| Script | Used by | Goes to |
|---|---|---|
| `discover_geofabrik_regions.py`, `cloud_publish_hf.py`, `build_road_graph.py`, `build_osm_names.py`, `build_overture_buildings_tiles.py`, `build_places_cells.py`, `build_places_index.py`, `ingest_geonames.py`, `hf_dataset_card.py`, `hf_remove_duplicates.py`, `map_quality.py`, `build_region_shapes.py` | workflows / map | K (`scripts/`); logic moves into `maps/` over time, scripts become thin CLIs |
| `infrastructure/sovereign_tiles/build_sovereign_map.py` | `build_map_regions.yml`, `build_roads_regions.yml` | K |
| `benchmark_cuda_scale.py`, `evaluate_benchmarks.py` | `ci.yml` | K |
| `provision_municipal_accounts.py` | accounts | K |
| `generate_bhubaneswar_data.py` | nothing | C, delete with `/explorer/legacy` |
| `rebuild_city_with_room_model.py` | nothing | C → `research/scripts/` or delete |
| `process_bhubaneswar.py`, `ingest_overture_bhubaneswar.py`, `build_landing_city.py` | research log, README | C → `research/scripts/`, take `--city` |
| `warm_city_anchors.py`, `prewarm_cities.py` | research log | X → `research/scripts/` |
| `train_rooftop_cnn.py`, `harvest_rooftop_dataset.py`, `export_training_set.py`, `check_against_landsat.py`, `check_against_field_loggers.py`, `estimate_metal_share.py` | research | X → `research/scripts/` |

### Data

| Path | Tracked | Goes to |
|---|---|---|
| `data/map_regions.json`, `map_region_shapes.json`, `geofabrik_regions.json` | yes | K (workflow paths) |
| `data/bhubaneswar_citywide_report.json`, `bhubaneswar_summary.json`, `bhubaneswar_processed.geojson` | yes | `data/cities/bhubaneswar/` C |
| `data/bhubaneswar_overture_*.parquet`, `data/exports/` | no | `data/cities/bhubaneswar/` C |
| `data/cnn_training_report.json` | yes | `data/research/` X |
| `data/cnn_dataset/` | no | `data/research/` X |
| `data/validation/` | yes | K |
| `data/places/`, `places_cells/`, `sovereign_tiles/`, `world_tiles/`, `hf/`, `sources/`, `cache/`, `*.db` | no | K (local caches of HF data, git-ignored) |

### Repeated code to fold into one place

- `HF_DATASET_REPO` is read from the environment in three modules (`app.py`,
  `world_map.py`, `places_index.py`) → `openalbedo/config.py`.
- Text folding: `app._fold` and `places_index.fold` → one function in `maps/places/kinds.py`.
- Kind tables: `app._KIND_WEIGHT`, `app._GEONAMES_KIND`, `app._LOW_KINDS`,
  `places_index._KIND`, `search_intent` kind lists → `maps/places/kinds.py`.
- `from concurrent.futures import ThreadPoolExecutor` is imported twice in `app.py`.

---

## 4. Endpoints that must not change

### Public API (outside callers, no key; `_PUBLIC_API_PREFIXES` in `app.py`)

Path, method, query parameters and response shape stay as they are. New fields may be
added; none removed or renamed.

| Method | Path |
|---|---|
| GET | `/api/v1/map/regions` |
| GET | `/api/v1/map/regions/{region_id}/download` |
| GET | `/api/v1/map/regions/at` |
| GET | `/api/v1/map/search` |
| GET | `/api/v1/map/where` |
| GET | `/api/v1/map/nearby` |
| GET | `/api/v1/map/code` |
| GET | `/api/v1/map/layers` |
| GET | `/api/v1/map/style.json` |
| GET | `/api/v1/map/sovereign-status` |
| GET | `/api/v1/map/game/task` |
| POST | `/api/v1/map/game/answer` |
| GET | `/api/v1/map/game/results` |
| GET | `/api/v1/community/places` |
| GET | `/tiles/{archive_name}.pmtiles` |
| GET | `/tiles/{archive_name}.bin` |
| GET | `/tiles/hf/{archive_name}.pmtiles` |
| GET | `/sdk/maps.js` |

Also fixed: the CORS header `Access-Control-Allow-Origin: *` on these, the OpenAPI document
listing only these prefixes (`tests/test_public_api_scope.py`), and the rate-limit budgets.

### Fixed URLs that are not under `/api/`

`/maps`, `/maps-sw.js` (service-worker scope), `/open-data/bhubaneswar/buildings.csv.gz`,
`/open-data/bhubaneswar/buildings.parquet`, `/open-data/bhubaneswar/summary.json`
(published download links), `/health`, `/robots.txt`, `/sitemap.xml`,
`/.well-known/security.txt`.

### Website-only API (our own pages call these)

These may change in a later, deliberate PR together with the JS that calls them, but not
as a side effect of moving code: `/api/v1/explore/*`, `/api/v1/simulate/*`,
`/api/v1/roi/building`, `/api/v1/calibrate/building`, `/api/v1/materials`,
`/api/v1/feedback/roof`, `/api/v1/contribute/*`, `/api/v1/gee/script`,
`/api/v1/science/cnn-benchmark`, `/api/v1/reports/bhubaneswar`, `POST
/api/v1/community/places`, and every route in `routers_*.py`.

---

## 5. Rules for every restructure PR

1. **Route table frozen.** PR 1 adds a test that lists every `(method, path)` the app
   serves; a move that drops or renames a route fails it.
2. **Moves and import changes only.** No behaviour change, no renamed public field, no new
   feature in the same PR. A reviewer should be able to read the diff as "cut here, paste
   there".
3. **No compatibility shims for internal modules.** Tests monkeypatch module attributes
   (`app_mod.get_places_index`, `app_mod._PHOTON_DOWN_UNTIL`, `world_map.get_manifest`
   …). A re-export shim would make those patches silently miss. Each PR updates the patch
   targets in the same commit.
4. **Call singletons through the module**, `stores.get_places_index()`, never
   `from …stores import get_places_index`, so one patch target works everywhere.
5. **Workflow paths last.** Anything a workflow calls by path keeps its path until a PR that
   changes the workflow and is run once by manual dispatch.
6. `python -m pytest -q` green before and after. Authors are the two founders; PR opening
   and merging alternate between them.

---

## 6. Pull requests, in order

### PR 1: config, skeleton and route freeze

- Add `openalbedo/config.py` with `HF_DATASET_REPO`, data paths and credit strings; make
  `app.py`, `engine/world_map.py` and `ingestion/places_index.py` read from it.
- Add empty packages `openalbedo/maps/` (with `sources/`, `places/`, `tiles/`, `search/`,
  `routing/`), `openalbedo/explorer/`, `openalbedo/site/`, each with a one-paragraph
  docstring saying what belongs there.
- Add `tests/test_route_table.py`: the full `(method, path)` set as it is today, and the
  public list from section 4 with its CORS header.
- Add this document.
- Touches: 3 modules (constant reads only), new files. No route moves.

### PR 2: Maps API out of `app.py`

- New `openalbedo/maps/stores.py`: `get_places_index`, `get_geonames_store`,
  `get_community_store`, `get_osm_client`, `_list_hf_pmtiles_cached`, with their locks.
- New `openalbedo/maps/api.py` (`APIRouter`): every route in the public table in
  section 4, plus `POST /api/v1/community/places`, the HF proxy and the byte-range helper
  (`_serve_byte_ranges`, `_sanitize_archive_name`).
- `app.py` includes the router; `/maps` and `/maps-sw.js` stay in `app.py` until PR 7.
  Search endpoints call `app._suggest` for now through a small import; PR 3 moves it.
- Update tests that patch `app_mod.get_places_index`, `get_geonames_store`,
  `_geonames_store`, `_community_store`, `get_osm_client`, `SOVEREIGN_TILES_DIR`,
  `HF_DATASET_REPO` to patch `maps.stores` / `maps.api`.
- Expected size: about 600 lines out of `app.py`, no logic change.

### PR 3: one search package

- Move `_suggest`, `_rank_suggestions`, `_kind_weight`, `_landmark_evidence`, `_fold`,
  `_zoom_for`, `_plus_code_place`, the Photon breaker (`_external_places`,
  `_PHOTON_*`) into `openalbedo/maps/search/` (`service.py`, `external.py`).
- Move `engine/search_intent.py` → `maps/search/intent.py` and
  `engine/place_resolution.py` → `maps/places/resolution.py`.
- The shared response cache (`_cache_get` / `_cache_set`) moves to
  `openalbedo/api/response_cache.py`, used by search and by the explorer.
- `/api/v1/map/search` and `/api/v1/explore/suggest` both call
  `maps.search.service.suggest(...)`; their responses do not change.
- Update `tests/test_search_intent.py`, `test_place_resolution.py`,
  `test_map_search_fast.py`, `test_search_speed_and_physics.py` and the `app_mod._suggest`
  / `_rank_suggestions` / `_zoom_for` / `_PHOTON_*` patches.

### Later PRs (one each, same rules)

4. **Tiles:** split `engine/world_map.py` into `maps/tiles/manifest.py` and
   `maps/tiles/style.py`; byte-range serving into `maps/tiles/serve.py`.
5. **Places and sources:** `places_index` → `maps/places/index.py`; `geonames`,
   `community`, `map_game` into `maps/`; one kind table in `maps/places/kinds.py`;
   `map_lookup` → `maps/search/lookup.py` + `pluscodes.py`; split the Photon/Nominatim part of
   `ingestion/osm.py` into `maps/sources/osm_live.py`.
6. **One-city cleanup:** remove `/explorer/legacy` (`index.html`, `dashboard.js`,
   `bhubaneswar_data.js`, `style.css`, `generate_bhubaneswar_data.py`; the route redirects
   to `/explorer`); move `data/bhubaneswar_*` into `data/cities/bhubaneswar/` behind one
   path constant; one-city and research scripts into `research/scripts/`; decide
   keep-or-delete for `drone.py`, `thermal_tir.py`, `sovereign.py`, `agent/mcp.py`,
   `community/verification.py`.
7. **Explorer and site out of `app.py`:** `explorer/api.py` and `site/pages.py`;
   `app.py` keeps the factory, middleware and `include_router` calls, under 400 lines.
8. **Place graph v0:** stable `oa:` ids and the crosswalk, built per 10° cell from the
   sources the places index already uses; the search files are rebuilt from the graph.
9. **Wikidata adapter:** cross-ids and multilingual names into the crosswalk.
10. **Government data, first country:** India LGD admin codes into the admin chain.
11. **World overview tiles (z0–6)** and the parent/child region overlap fix.
12. **Workflow paths:** move map build scripts under `maps/` as `python -m` entry points,
    one workflow per PR, each run once by manual dispatch.
13. **Explorer internals:** `core/`, `models/`, `cuda/`, heat parts of `engine/` and
    `ingestion/` under `explorer/`, a package per PR.

---

## 7. Tests by layer (for reviewers)

| Layer | Test files |
|---|---|
| Sources / places | `test_place_resolution.py`, `test_osm_names.py`, `test_ingestion.py` (parts), `test_map_game.py` |
| Tiles | `test_world_map_layers.py`, `test_overture_buildings.py`, `test_map_quality.py` |
| Search | `test_map_search_fast.py`, `test_search_intent.py`, `test_map_lookup.py`, `test_search_speed_and_physics.py` (search half) |
| Routing | `test_road_graph.py` |
| API scope | `test_public_api_scope.py`, `test_security_hardening.py`, `test_route_table.py` (PR 1) |
| Explorer, site | all others |
