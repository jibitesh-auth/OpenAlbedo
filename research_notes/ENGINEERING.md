# OpenAlbedo engineering guide

Read this before changing code. Updated 4 December 2026.

## What it is

One FastAPI app (`openalbedo/api/app.py`) with Jinja pages and MapLibre maps. It turns open
satellite and map data into, for every building:

- **Inside the roof**: room temperature and wet-bulb on a hot afternoon, with and without a
  reflective roof (`core/crims.py`).
- **Outside the roof**: roof surface temperature and the heat it gives to the street air
  (`core/outdoor.py`), and whether a bright roof would glare into taller neighbours (`engine/policy.py`).

Plus **OpenAlbedo Maps**, a free world vector map: one PMTiles file per region on Hugging Face
(`openalbedo/openalbedo-world-map`), built by `.github/workflows/expand_world_map.yml`.

Everything runs at zero cost: Hugging Face hosts the map, GitHub Actions builds it, and every data
source is free (Sentinel-2, Overture, OpenStreetMap, GeoNames, Open-Meteo, Esri World Imagery for display).

## Run and test

    python -m uvicorn openalbedo.api.app:app --host 127.0.0.1 --port 8050
    python -m pytest -q tests

## Where things are

| Area | Files |
|---|---|
| Pages | `web/templates/public/*.html`, `web/static/{css,js}` (one CSS and JS file per page) |
| Map API | `/api/v1/map/*` in `api/app.py`, `engine/world_map.py` |
| Area analysis | `POST /api/v1/explore/area` in `api/app.py` |
| Accounts | `api/routers_auth.py`, `storage/auth.py`, `storage/db.py`, `api/security.py` (lockout) |
| City tools | `api/routers_municipal.py`, `routers_work_orders.py`, `routers_workspace.py` |
| Learning and contributions | `learning/store.py`, `/api/v1/feedback/roof`, `/api/v1/contribute/*` |
| Training export | `scripts/export_training_set.py` |
| Hugging Face card | `scripts/hf_dataset_card.py` (writes `data/hf/`, `--push` uploads) |

## Rules that must hold

### Science
- Air temperature peaks at 14:00 and is lowest near 02:00. Use the same hour's humidity for that hour's wet-bulb.
- Peak daytime wet-bulb comes from hours 06:00 to 18:00 only.
- `effective_cool_area_m2 = area * (target_albedo - albedo)` is a benefit measure, not a paint area.
- Retroreflective coatings change absorbed sunlight only, not sky view or roof conductance.
- Solar and green roofs are never recommended for white coating.
- An albedo floor is `max(floor, x)`, never `min`.
- Use `core/numeric.finite_float()`; `x or default` erases valid zeros (equator, dark roofs).

### Security and privacy
- Anonymous callers read public data only; they never write to building or municipal records.
- Municipal reads and writes go through `enforce_jurisdiction`. Public views never show case fields or exact parcel geometry.
- `X-Forwarded-For` is trusted only with `OPENALBEDO_TRUST_PROXY=1`.
- Passwords: PBKDF2-SHA256, 600,000 rounds, rehashed on login. Five failed sign-ins lock the email for 15 minutes.
- Errors from other services are logged, never returned to the user. Every response has `X-Request-ID`.
- The learning database (`data/learning.db`) holds no personal data: no user id, email, IP or key.
  Reporters are a salted hash. Leaderboard names appear only when a person sets one.
- Rate limits are per process. Behind several workers, rate-limit at the proxy as well.

### Data
- Overture tiles are filtered by bbox intersection, and `max_buildings` is applied once after merging.
- A missing imagery tile or band fails the reading; it is never treated as a black roof.
- Map credit must stay on every map: "OpenAlbedo Maps · © OpenStreetMap contributors" (ODbL).
  Esri imagery needs "Esri, Maxar, Earthstar Geographics and the GIS User Community".

## Contributions

People report map problems (`/maps`, Suggest an edit) and roof corrections (Explorer).
Each report from a signed-in person earns 1 point; approval earns 5 more. Review queue:

    GET  /api/v1/admin/contributions/map          (X-Admin-Key or a municipal moderator)
    POST /api/v1/admin/contributions/map/{id}/approve | reject

Approved map reports should be applied upstream in OpenStreetMap by a reviewer, so they reach the
next map build.
