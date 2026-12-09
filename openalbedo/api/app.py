"""
OpenAlbedo FastAPI Production Service.

Exposes RESTful endpoints for:
1. Parcel-level satellite-to-indoor thermodynamic simulations
2. Municipal portfolio batch processing (GeoJSON)
3. Cool-roof deployment scenario generation (Scenarios I, II, III)
4. Material prior and optical parameter registry
"""

import json
from functools import lru_cache
import hashlib
import logging
import math
import os
import re
import uuid
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape as xml_escape
import numpy as np
import requests
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from shapely.geometry import Polygon, mapping, shape

from openalbedo.api import deps as api_deps
from openalbedo.api import security as api_security
from openalbedo.learning import get_learning_store
from pydantic import BaseModel, Field
from openalbedo.api import routers_admin, routers_auth, routers_buildings, routers_municipal, routers_scale, routers_work_orders, routers_workspace
from openalbedo.storage.auth import AuthenticatedUser, SESSION_COOKIE_NAME

from openalbedo.api.schemas import (
    BuildingSimulationRequest,
    BuildingSimulationResponse,
    BatchSimulationRequest,
    BatchSimulationResponse,
    ScenarioSummary,
    MaterialPriorInfo,
    GlobalExploreRequest,
    GlobalGeocodeResponse,
    VectorBatchExploreRequest,
    LiveCalibrationRequest,
    LiveCalibrationResponse,
    CommunityPlaceCreate,
    MapGameAnswer,
)
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

from openalbedo.core.geometry import (
    compute_polygon_area_m2,
    _extract_largest_polygon,
    estimate_neighbour_heights,
    measure_street_gaps,
    get_pole_of_inaccessibility,
    is_wgs84_polygon,
)
from openalbedo.core.glint import compute_solar_position, invert_specular_glint
from openalbedo.core.thermal_standards import calculate_international_thermal_standards
from openalbedo.core.outdoor import roof_outdoor_heat
from openalbedo.ingestion.climate import local_design_afternoon
from openalbedo.core import heat_dose
from openalbedo.cuda import get_cuda_accelerator
from openalbedo.engine import batch_calibration as batch_cal
from openalbedo.engine import map_lookup, place_resolution, pmtiles_index, search_intent, world_map
from openalbedo.engine.economics import AC_COP, AC_HOURS_PER_DAY, COATING_USD_PER_M2, cool_roof_economics, calculate_carbon_and_economic_roi
from openalbedo.engine.pipeline import OpenAlbedoPipeline, BuildingAssessment
from openalbedo.engine.policy import screen_municipal_intervention
from openalbedo.ingestion.basemap import ESRIBasemapStreamer
from openalbedo.ingestion.community import CommunityMapStore
from openalbedo.ingestion.fusion import LiveSatelliteFusionEngine
from openalbedo.storage.cache import get_spatial_cache
from openalbedo.ingestion.gee import generate_sentinel2_gee_script
from openalbedo.ingestion.geonames import GeoNamesStore
from openalbedo.ingestion.places_index import get_places_index
from openalbedo.ingestion.map_game import get_map_game
from openalbedo.ingestion.osm import GlobalOSMClient, OSMBuildingFootprint
from openalbedo.ingestion.overture import (
    BHUBANESWAR_BBOX,
    query_local_bhubaneswar_footprints,
    fetch_remote_overture_footprints,
    get_or_build_world_tile_footprints,
    _classify_overture_row,
)
from openalbedo.models.cnn import RooftopMaterial, MATERIAL_PRIORS


logger = logging.getLogger(__name__)


from contextlib import asynccontextmanager


@asynccontextmanager
async def _lifespan(app):
    try:
        store = api_deps.get_platform_store()
        if store.count_indexed_buildings() == 0:
            logger.warning(
                "OpenAlbedo: buildings_index is empty. Municipal dashboards will show 0 buildings "
                "until data/*.parquet is mounted and hydrated (see README Deployment section)."
            )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("OpenAlbedo: startup index check failed: %s", exc)
    if not os.environ.get("OPENALBEDO_ADMIN_KEY", "").strip():
        logger.warning(
            "OpenAlbedo: OPENALBEDO_ADMIN_KEY is not set; /admin and bootstrap endpoints are disabled. "
            "Set it to enable municipal administration."
        )
    if not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("OPENALBEDO_NO_PREFETCH"):
        # Open the search sources now, so the first search does not wait for them.
        threading.Thread(target=_warm_search, name="warm-search", daemon=True).start()
        # Read every map file's header and root directory, so no visitor waits for them.
        threading.Thread(target=_warm_map_files, name="warm-map-files", daemon=True).start()
    yield


def _warm_map_files() -> None:
    try:
        files = sorted(_map_files().items())
        leaves = os.environ.get("OPENALBEDO_WARM_LEAF_DIRS", "1").lower() not in ("0", "false", "no")
        done = pmtiles_index.get_cache().warm(files, leaves=leaves)
        logger.info("Map file index ready for %d of %d files", done, len(files))
    except Exception as exc:  # warming is only a speed-up
        logger.info("Map file index warm-up skipped: %s", exc)


def _warm_search() -> None:
    try:
        get_places_index().search("bhubaneswar", limit=1, lat=20.3, lon=85.8)
        get_geonames_store().search_localities("bhubaneswar", limit=1)
        get_community_store().search_places("bhubaneswar", limit=1)
    except Exception as exc:  # warming is only a speed-up
        logger.info("Search warm-up skipped: %s", exc)


app = FastAPI(
    title="OpenAlbedo Maps API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=_lifespan,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ARCHIVE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_ANALYZE_PATH_RE = re.compile(r"^/api/v1/buildings/[^/]+/analyze$")

# Enable CORS for browser dashboards and external SafeMesh/mobile clients
_cors_raw = os.environ.get("OPENALBEDO_CORS_ORIGINS", "*").strip()
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()] or ["*"]
_allow_credentials = "*" not in _cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Sliding-window IP rate limiter for heavy compute/write endpoints
_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_BUCKETS: Dict[str, deque] = {}
_RATE_LIMITED_PATHS = {
    "/api/v1/explore/area",
    "/api/v1/workspace/plan",
    "/api/v1/map/search",
    "/api/v1/simulate/batch",
    "/api/v1/community/places",
    "/api/v1/calibrate/building",
    "/api/v1/explore/vector-batch",
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/password-reset/phrase",
    "/api/v1/auth/password-reset/confirm",
    "/api/v1/auth/municipal/bootstrap",
    "/api/v1/support/contact",
    "/api/v1/feedback/roof",
    "/api/v1/contribute/map-report",
    "/api/v1/contribute/me",
    "/api/v1/buildings/inspect-point",
    "/api/v1/simulate/building",
    "/api/v1/roi/building",
    "/api/v1/telemetry/ingest",
    "/api/v1/municipal/calibration/iot-fleet",
    "/api/v1/work-orders/dispatch",
    "/api/v1/scale/cuda-batch-crims",
    "/api/v1/scale/cuda-batch-24h",
    "/api/v1/scale/jobs/batch-24h",
    "/api/v1/scale/pareto-budget",
    "/api/v1/scale/fleet-route",
    "/api/v1/map/game/answer",
}
# Public lookups that call out to other services or scan large indexes. They are
# GET requests, so they get their own, larger per-IP budget.
_RATE_LIMITED_GET_PATHS = {
    "/api/v1/map/search",
    "/api/v1/explore/suggest",
    "/api/v1/explore/geocode",
    "/api/v1/explore/weather",
    "/api/v1/explore/climate",
    "/api/v1/explore/streetview",
    "/api/v1/map/regions/at",
    "/api/v1/map/where",
    "/api/v1/map/nearby",
    "/api/v1/map/game/task",
}
_RATE_LIMIT_GET_MAX_REQ = int(os.environ.get("OPENALBEDO_RATE_LIMIT_GET_MAX", "120"))
# Largest request body accepted (bytes). Analysis payloads are small JSON documents.
_MAX_BODY_BYTES = int(os.environ.get("OPENALBEDO_MAX_BODY_BYTES", str(2 * 1024 * 1024)))
_CSRF_EXEMPT_PATHS = {
    # Unauthenticated entry points: a stale session cookie must not prevent
    # a user from logging in again or recovering an account.
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/password-reset/phrase",
    "/api/v1/auth/password-reset/confirm",
    "/api/v1/auth/municipal/bootstrap",
}
_RATE_LIMIT_MAX_REQ = int(os.environ.get("OPENALBEDO_RATE_LIMIT_MAX", "30"))
_RATE_LIMIT_WINDOW_S = 60.0
_RATE_LIMIT_MAX_BUCKETS = 10000


def _is_rate_limited(request: Request) -> bool:
    """Rate-limit heavy POST endpoints (including building analysis) and public lookups."""
    path = request.url.path
    if request.method == "GET":
        return path in _RATE_LIMITED_GET_PATHS
    if request.method != "POST":
        return False
    return path in _RATE_LIMITED_PATHS or bool(_ANALYZE_PATH_RE.match(path))


def _rate_limit_route_key(path: str) -> str:
    """Collapse dynamic IDs so one client cannot get a fresh bucket per building."""
    if _ANALYZE_PATH_RE.match(path):
        return "/api/v1/buildings/*/analyze"
    return path


def _canonical_public_origin(request: Request) -> str:
    """Return a crawlable origin from config or a sanitized request host."""
    configured = os.environ.get("OPENALBEDO_PUBLIC_ORIGIN", "").strip()
    if configured:
        parsed = urlsplit(configured)
        if (
            parsed.scheme in ("http", "https")
            and parsed.netloc
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
        ):
            return f"{parsed.scheme}://{parsed.netloc}"

    scheme = request.url.scheme
    raw_host = request.headers.get("host", "")
    parsed_host = urlsplit(f"{scheme}://{raw_host}")
    hostname = parsed_host.hostname or request.url.hostname or "localhost"
    # Reject header characters that cannot appear in a DNS name or IP literal.
    if not re.fullmatch(r"[A-Za-z0-9.-]+", hostname) and not re.fullmatch(r"[0-9A-Fa-f:.]+", hostname):
        hostname = "localhost"
    if ":" in hostname:
        hostname = f"[{hostname}]"
    try:
        port = parsed_host.port
    except ValueError:
        port = None
    netloc = hostname
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}"


@app.middleware("http")
async def _reject_nonfinite_json_middleware(request: Request, call_next):
    """Cap request size, and reject NaN/Infinity JSON literals before FastAPI echoes them in a 422."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "Request body is too large."})
    if request.method in {"POST", "PUT", "PATCH"} and "json" in request.headers.get("content-type", "").lower():
        body = await request.body()
        if len(body) > _MAX_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "Request body is too large."})
        if body:
            non_finite: List[str] = []

            def _note_constant(token: str) -> None:
                non_finite.append(token)

            try:
                # parse_constant only fires for bare NaN/Infinity tokens, never for
                # those words inside a JSON string. Malformed JSON is left to
                # FastAPI's normal validation handler.
                json.loads(body, parse_constant=_note_constant)
            except (ValueError, UnicodeDecodeError):
                pass
            if non_finite:
                return JSONResponse(
                    status_code=422,
                    content={"detail": "Non-finite numeric values are not allowed."},
                )
    return await call_next(request)


# The public API is the world map, and only the world map. Everything else under /api/
# (the heat and roof model, Deep Explorer, accounts, councils) serves this website's own
# pages: a request from another website, or from a script with no account, is refused.
# Councils and other signed-in accounts can still script against their own data with a
# bearer token, and server-side review scripts with X-Admin-Key.
_PUBLIC_API_PREFIXES = ("/api/v1/map/", "/tiles/", "/sdk/")
_PUBLIC_API_GET_PATHS = {"/api/v1/community/places"}


def _is_public_api(request: Request) -> bool:
    path = request.url.path
    return path.startswith(_PUBLIC_API_PREFIXES) or (request.method in ("GET", "HEAD") and path in _PUBLIC_API_GET_PATHS)


def _same_site_request(request: Request) -> bool:
    site = request.headers.get("sec-fetch-site", "").strip().lower()
    origin = request.headers.get("origin", "").strip()
    if origin:
        from urllib.parse import urlparse
        if urlparse(origin).netloc.lower() != request.headers.get("host", "").lower():
            return False
    # Every current browser sends Sec-Fetch-Site; "none" is an address typed by hand.
    return site in ("same-origin", "none")


@app.middleware("http")
async def _site_only_api_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and not _is_public_api(request):
        authorised_script = (
            request.headers.get("authorization", "").strip().lower().startswith("bearer ")
            or bool(request.headers.get("x-admin-key", "").strip())
        )
        if not authorised_script and not _same_site_request(request):
            return JSONResponse(
                status_code=403,
                content={"detail": "This part of OpenAlbedo is available on the OpenAlbedo website only. "
                                   "The public API is the world map: see /maps#developers."},
            )
    return await call_next(request)


def _public_openapi():
    """API docs list the world map API only."""
    if app.openapi_schema is None:
        from fastapi.openapi.utils import get_openapi
        routes = [r for r in app.routes if getattr(r, "path", "").startswith(_PUBLIC_API_PREFIXES)]
        app.openapi_schema = get_openapi(
            title="OpenAlbedo Maps API",
            version="1.0.0",
            description=("A free map of the whole world. No key, no fees. Tiles stream from Hugging Face. "
                         "Credit “OpenAlbedo Maps · © OpenStreetMap contributors” wherever the map appears."),
            routes=routes,
        )
    return app.openapi_schema


app.openapi = _public_openapi


# Browser security headers on every response. Pages may only run our own scripts and
# integrity-pinned libraries, cannot be framed by other sites, and never leak full URLs.
_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net",
    "style-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net https://fonts.googleapis.com",
    "font-src 'self' data: https://fonts.gstatic.com",
    "img-src 'self' data: blob: https:",
    "connect-src 'self' https:",
    "worker-src 'self' blob:",
    "child-src 'self' blob:",
    "frame-src https://www.youtube-nocookie.com",
    "frame-ancestors 'none'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
])


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=(), payment=(), usb=()")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    h.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    path = request.url.path
    if not path.startswith(("/api/", "/tiles/", "/open-data/")):
        h.setdefault("Content-Security-Policy", _CSP)
        h.setdefault("X-Frame-Options", "DENY")
    if path.startswith(("/api/v1/auth/", "/api/v1/workspace/", "/api/v1/municipal/", "/api/v1/homeowner/", "/api/v1/admin/")):
        # Account and private project data must never be stored by browsers or proxies.
        h["Cache-Control"] = "no-store"
    if api_deps.is_secure_request(request):
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.middleware("http")
async def _rate_limit_middleware(request: Request, call_next):
    if _is_rate_limited(request):
        if os.environ.get("OPENALBEDO_TRUST_PROXY", "").lower() in ("1", "true", "yes"):
            fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            client_ip = fwd or (request.client.host if request.client else "unknown")
        else:
            client_ip = request.client.host if request.client else "unknown"
        key = f"{client_ip}:{request.method}:{_rate_limit_route_key(request.url.path)}"
        limit = _RATE_LIMIT_GET_MAX_REQ if request.method == "GET" else _RATE_LIMIT_MAX_REQ
        now = time.monotonic()
        with _RATE_LIMIT_LOCK:
            if len(_RATE_LIMIT_BUCKETS) > _RATE_LIMIT_MAX_BUCKETS:
                stale_keys = [
                    k for k, b in _RATE_LIMIT_BUCKETS.items()
                    if not b or (now - b[-1]) > _RATE_LIMIT_WINDOW_S
                ]
                for k in stale_keys:
                    del _RATE_LIMIT_BUCKETS[k]
                while len(_RATE_LIMIT_BUCKETS) > _RATE_LIMIT_MAX_BUCKETS:
                    _RATE_LIMIT_BUCKETS.pop(next(iter(_RATE_LIMIT_BUCKETS)))
            bucket = _RATE_LIMIT_BUCKETS.setdefault(key, deque())
            while bucket and (now - bucket[0]) > _RATE_LIMIT_WINDOW_S:
                bucket.popleft()
            if len(bucket) >= limit:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please retry in 60 seconds."},
                    headers={"Retry-After": "60"},
                )
            bucket.append(now)
    # Lightweight CSRF guard for cookie-authenticated browser mutations.
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        has_cookie = SESSION_COOKIE_NAME in (request.cookies or {})
        auth_hdr = request.headers.get("authorization", "").strip().lower()
        bearer = auth_hdr.startswith("bearer ")
        if has_cookie and not bearer and request.url.path not in _CSRF_EXEMPT_PATHS:
            origin = request.headers.get("origin")
            if not origin:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Origin header required for cookie-authenticated requests."},
                )
            try:
                from urllib.parse import urlparse
                parsed = urlparse(origin)
                expected_scheme = "https" if api_deps.is_secure_request(request) else "http"
                req_host = request.headers.get("host", "")
                if (
                    parsed.scheme.lower() != expected_scheme
                    or not parsed.netloc
                    or parsed.netloc.lower() != req_host.lower()
                ):
                    return JSONResponse(status_code=403, content={"detail": "Cross-origin request blocked."})
            except Exception:
                return JSONResponse(status_code=403, content={"detail": "Invalid Origin header."})
    return await call_next(request)


@app.middleware("http")
async def add_static_cache_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/static/") and "v" in request.query_params:
        # Versioned URL (?v=…): the file behind it never changes, so browsers keep it a year.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif path.startswith(("/static/video/", "/static/img/")):
        # Media rarely changes; a week, refreshed quietly in the background after that.
        response.headers["Cache-Control"] = "public, max-age=604800, stale-while-revalidate=86400"
    elif path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    elif path.endswith(".pmtiles") or path.endswith(".geojson"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        response.headers["Accept-Ranges"] = "bytes"
    return response


_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


@app.middleware("http")
async def _request_id_middleware(request: Request, call_next):
    """Tag every request with an ID (kept from a trusted gateway, else generated) for
    support and incident tracing. It is returned as X-Request-ID and written to logs."""
    incoming = request.headers.get("x-request-id", "")
    rid = incoming if _REQUEST_ID_RE.match(incoming or "") else uuid.uuid4().hex
    request.state.request_id = rid
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    return response


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Never send stack traces or internal messages to clients; log them with the request ID."""
    rid = getattr(request.state, "request_id", "") or uuid.uuid4().hex
    logger.exception("Unhandled error on %s %s [request_id=%s]", request.method, request.url.path, rid)
    return JSONResponse(
        status_code=500,
        content={"detail": "Something went wrong on our side. Please try again.", "request_id": rid},
        headers={"X-Request-ID": rid, "Cache-Control": "no-store"},
    )


@app.get("/.well-known/security.txt", include_in_schema=False)
def security_txt():
    """RFC 9116 security contact, so researchers know how to report a vulnerability."""
    body = "\n".join([
        "Contact: https://github.com/jibitesh-auth/OpenAlbedo/security/advisories/new",
        "Policy: https://github.com/jibitesh-auth/OpenAlbedo/blob/main/SECURITY.md",
        "Preferred-Languages: en, hi",
        "Expires: 2027-12-31T00:00:00.000Z",
        "",
    ])
    return Response(content=body, media_type="text/plain; charset=utf-8")


# Mount Web UI static assets and templates
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
STATIC_DIR = WEB_DIR / "static"
TEMPLATES_DIR = WEB_DIR / "templates"

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


@lru_cache(maxsize=512)
def _asset_version(rel: str, mtime_ns: int) -> str:
    return hashlib.sha256((STATIC_DIR / rel).read_bytes()).hexdigest()[:10]


def asset(rel: str) -> str:
    """URL for a static file with its content hash, so browsers may keep it for a year and
    still pick up every change the moment the file changes."""
    rel = rel.lstrip("/")
    try:
        version = _asset_version(rel, (STATIC_DIR / rel).stat().st_mtime_ns)
    except OSError:
        return f"/static/{rel}"
    return f"/static/{rel}?v={version}"


templates.env.globals["asset"] = asset


app.include_router(routers_admin.router)
app.include_router(routers_auth.router)
app.include_router(routers_buildings.router)
app.include_router(routers_municipal.router)
app.include_router(routers_work_orders.router)
app.include_router(routers_scale.router)
app.include_router(routers_workspace.router)

# Thread-safe lazy singletons
_SINGLETON_LOCK = threading.Lock()


def get_pipeline() -> OpenAlbedoPipeline:
    return api_deps.get_shared_pipeline()


def _resolve_override_material(name: Optional[str]) -> Optional[RooftopMaterial]:
    if not name:
        return None
    for m in RooftopMaterial:
        if m.value.lower() == name.strip().lower():
            return m
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Unknown override_material '{name}'. Valid options: {[m.value for m in RooftopMaterial]}",
    )


def _sanitize_archive_name(archive_name: str) -> str:
    clean = archive_name.strip()
    if clean.endswith(".pmtiles"):
        clean = clean[:-len(".pmtiles")]
    if not clean or ".." in clean or not _ARCHIVE_NAME_RE.match(clean):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid PMTiles archive name.")
    return clean


def _render_page(
    request: Request,
    name: str,
    *,
    protected: bool = False,
    no_store: bool = True,
    **context: Any,
) -> Response:
    """Render a shared-layout page, redirecting guests away from account-only routes."""
    user = api_deps.get_current_user_optional(request)
    if protected and user is None:
        next_path = quote(request.url.path, safe="")
        return RedirectResponse(url=f"/signin?next={next_path}", status_code=302)
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"} if no_store else {}
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={"user": user, **context},
        headers=headers,
    )


_CITY_REPORT_PATH = PROJECT_ROOT / "data" / "bhubaneswar_citywide_report.json"


def _world_coverage() -> Dict[str, Any]:
    """Region count, size and footprint rectangles (equirectangular, 360 x 180 viewBox)
    for the landing page's world coverage figure. Never blocks on a manifest build."""
    try:
        m = world_map.get_manifest()
    except Exception:  # pragma: no cover - defensive
        m = {}
    rects = []
    for r in m.get("regions", []) or []:
        b = r.get("bounds") or []
        if len(b) != 4:
            continue
        w, h = b[2] - b[0], b[3] - b[1]
        if w <= 0 or h <= 0 or w > 120:
            continue
        rects.append({"x": round(b[0] + 180, 2), "y": round(90 - b[3], 2), "w": round(w, 2), "h": round(h, 2)})
    rects.sort(key=lambda q: -(q["w"] * q["h"]))
    return {"regions": int(m.get("region_count", 0) or 0), "size_gb": m.get("total_size_gb", 0) or 0, "rects": rects}


def _city_headline() -> Dict[str, Any]:
    """Headline Bhubaneswar figures for public pages, read from the generated report so the
    copy can never drift from the data. Falls back to dashes if the report is missing."""
    try:
        r = json.loads(_CITY_REPORT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        r = {}
    sv = r.get("safety_and_vulnerability", {})
    perf = r.get("performance", {})
    s2 = r.get("scenarios", {}).get("Scenario_II_Top10_Largest_Roofs", {})
    met = r.get("meteorological_conditions", {})

    def num(v: Any, fmt: str) -> str:
        try:
            return format(float(v), fmt)
        except (TypeError, ValueError):
            return "—"

    return {
        "buildings": num(r.get("total_buildings"), ",.0f"),
        "seconds": num(perf.get("processing_seconds"), ".1f"),
        "mean_relief_c": num(sv.get("mean_indoor_dry_bulb_relief_c"), ".1f"),
        "mean_wb_relief_c": num(sv.get("mean_indoor_wet_bulb_relief_c"), ".2f"),
        "metal_relief_c": num(sv.get("metal_roof_mean_dry_bulb_relief_c"), ".2f"),
        "t_amb_c": num(met.get("t_amb_c"), ".1f"),
        "rh_amb": num(met.get("rh_amb_percent"), ".0f"),
        "room_base_c": num(sv.get("mean_baseline_t_in_c"), ".1f"),
        "room_cool_c": num(sv.get("mean_cooled_t_in_c"), ".1f"),
        "room_night_c": num(sv.get("mean_night_min_t_in_c"), ".1f"),
        "canyon_gated": num(sv.get("canyon_gated_buildings"), ",.0f"),
        "largest_share_pct": num(s2.get("share_of_total_cooling_percent"), ".1f"),
    }


_TYPOLOGY_LABELS = {
    "Slum/Informal": "Informal home",
    "Commercial/Office": "Shop or office",
    "Residential": "House",
    "Industrial": "Shed or workshop",
    "School/Hospital": "School or hospital",
}


def _project_report_context(project: Dict[str, Any]) -> Dict[str, Any]:
    """Rows for the printable Deep Explorer project report."""
    feats = ((project.get("results") or {}).get("features")) or []
    notes = project.get("annotations") or {}
    plan = project.get("plan") or {}
    chosen = set(plan.get("selected_building_ids") or [])
    rows = []
    for f in feats:
        p = f.get("properties") or {}
        b_id = str(p.get("building_id", ""))
        ann = notes.get(b_id) or {}
        raw_name = str(p.get("name") or "").strip()
        kind = _TYPOLOGY_LABELS.get(str(p.get("typology") or ""), p.get("typology") or "Building")
        rows.append({
            "id": b_id,
            "name": kind if not raw_name or raw_name.startswith(("Overture ", "OSM ")) else raw_name,
            "material": p.get("material") or "",
            "area": p.get("area_m2"),
            "t_in": p.get("t_in_base"),
            "t_wb": p.get("t_wb_base"),
            "relief_t_in": p.get("relief_t_in"),
            "relief_t_wb": p.get("relief_t_wb"),
            "excluded": bool(p.get("is_paint_blocked") or p.get("is_canyon_gated")) or ann.get("status") == "exclude",
            "selected": b_id in chosen,
            "note": ann.get("note", ""),
            "confidence": p.get("confidence_label") or "",
        })
    rows.sort(key=lambda r: (not r["selected"], -(r["t_wb"] or 0)))
    return {
        "project": project,
        "plan": plan,
        "summary": project.get("summary") or {},
        "rows": rows[:300],
        "rows_total": len(rows),
        "calibration": ((project.get("results") or {}).get("meta") or {}).get("calibration") or {},
        "notes": [(k, v) for k, v in notes.items() if (v or {}).get("note")][:200],
    }


# --- Public routes -----------------------------------------------------------

@app.get("/", tags=["General"])
def root(request: Request):
    accept = request.headers.get("accept", "").lower()
    if "text/html" in accept:
        return _render_page(request, "public/home.html", city=_city_headline(), world=_world_coverage())
    return {
        "platform": "OpenAlbedo",
        "tagline": "Building Intelligence for Cooler Cities",
        "version": "0.1.0",
        "founders": ["Jibitesh Kumar Mishra", "Ankita Singh"],
        "docs": "/docs",
        "explorer": "/explorer",
        "dashboard": "/explorer",
    }


@app.get("/explorer", response_class=HTMLResponse, tags=["Public Website"])
def explorer_page(request: Request):
    """Area analysis workspace: search, analyse the visible area, rank, inspect, export."""
    return _render_page(request, "public/explorer.html")


@app.get("/explorer/deep", response_class=HTMLResponse, tags=["Deep Explorer"])
def deep_explorer_page(request: Request):
    """The full product. Guests see what it does and are asked to create an account."""
    if api_deps.get_current_user_optional(request) is None:
        return _render_page(request, "public/deep_gate.html", city=_city_headline())
    return _render_page(request, "app/deep_explorer.html")


@app.get("/explorer/deep/projects/{project_id}/report", response_class=HTMLResponse, tags=["Deep Explorer"])
def deep_project_report_page(request: Request, project_id: str):
    """Printable project report. Owner only."""
    user = api_deps.get_current_user_optional(request)
    if user is None:
        return RedirectResponse(url=f"/signin?next={quote(request.url.path, safe='')}", status_code=302)
    project = api_deps.get_platform_store().get_project(user.user_id, project_id, include_results=True)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _render_page(request, "app/project_report.html", **_project_report_context(project))


@app.get("/explorer/advanced", tags=["Deep Explorer"])
def explorer_advanced_redirect():
    return RedirectResponse(url="/explorer/deep", status_code=301)


@app.get("/explorer/legacy", response_class=HTMLResponse, tags=["Deep Explorer"])
def explorer_legacy_page(request: Request):
    """Previous research console (every experimental layer). Account only, unlisted."""
    return _render_page(request, "index.html", protected=True)


@app.get("/science", response_class=HTMLResponse, tags=["Public Website"])
def science_page(request: Request):
    return _render_page(request, "public/science.html", city=_city_headline())


@app.get("/reports", response_class=HTMLResponse, tags=["Public Website"])
def reports_catalog_page(request: Request):
    reports = [
        {
            "id": "bhubaneswar",
            "title": "Bhubaneswar Citywide Heat Relief",
            "summary": "232,140 Overture building footprints simulated under a May heatwave, with three intervention scenarios.",
            "city": "Bhubaneswar, India",
            "date": "2026-11-18",
            "status": "Modeled",
            "buildings": 232140,
            "href": "/reports/bhubaneswar",
        }
    ]
    return _render_page(request, "public/reports.html", reports=reports, city=_city_headline())


_LAB_CONTENT_PATH = Path(__file__).resolve().parents[1] / "web" / "content" / "lab.json"
_LAB_SECTIONS = ("papers", "reports", "videos", "guides", "notes", "journey")


def _load_lab_content() -> dict[str, list[dict[str, Any]]]:
    """Read the editable Lab manifest; a missing or broken file renders an empty Lab, never a 500."""
    try:
        raw = json.loads(_LAB_CONTENT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Lab content unavailable: %s", exc)
        raw = {}
    return {key: [item for item in raw.get(key, []) if isinstance(item, dict)] for key in _LAB_SECTIONS}


@app.get("/lab", response_class=HTMLResponse, tags=["Public Website"])
def lab_page(request: Request):
    return _render_page(request, "public/lab.html", lab=_load_lab_content())


@app.get("/cities", include_in_schema=False)
def cities_redirect():
    return RedirectResponse(url="/explorer", status_code=301)


@app.get("/homes", include_in_schema=False)
def homes_redirect():
    return RedirectResponse(url="/explorer", status_code=301)


@app.get("/developers", include_in_schema=False)
def developers_redirect():
    return RedirectResponse(url="/maps#developers", status_code=301)


@app.get("/contribute", response_class=HTMLResponse, tags=["Public Website"])
def contribute_page(request: Request):
    return _render_page(request, "public/contribute.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(PROJECT_ROOT / "openalbedo" / "web" / "static" / "img" / "logo-icon.png",
                        media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/maps-sw.js", include_in_schema=False)
def maps_service_worker():
    """The offline helper for the /maps page (served from the root so it may look after /maps)."""
    return FileResponse(PROJECT_ROOT / "openalbedo" / "web" / "static" / "js" / "maps-sw.js",
                        media_type="text/javascript", headers={"Cache-Control": "no-cache"})


# The Android app (apps/android) opens /maps full screen only if this site names the app and the
# key it is signed with. The debug key is in the repository (apps/android/debug.keystore) and is
# not secret; add a release key's SHA-256 in OPENALBEDO_ANDROID_CERT_SHA256 (comma-separated).
ANDROID_APP_ID = "org.openalbedo.maps"
ANDROID_DEBUG_CERT_SHA256 = "3C:A6:40:88:39:10:47:1A:DB:DB:CF:48:37:8C:7E:C0:E6:A2:F1:43:B3:FD:8B:EC:3A:59:27:9E:EB:FC:86:13"


@app.get("/.well-known/assetlinks.json", include_in_schema=False)
def android_asset_links():
    extra = [f.strip().upper() for f in os.environ.get("OPENALBEDO_ANDROID_CERT_SHA256", "").split(",")]
    prints = [ANDROID_DEBUG_CERT_SHA256] + [f for f in extra if re.fullmatch(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}", f)]
    return JSONResponse([{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {"namespace": "android_app", "package_name": ANDROID_APP_ID,
                   "sha256_cert_fingerprints": list(dict.fromkeys(prints))},
    }], headers={"Cache-Control": "public, max-age=3600"})


@app.get("/maps.webmanifest", include_in_schema=False)
def maps_web_manifest():
    """The install file for OpenAlbedo Maps as a phone or desktop app (scope /maps)."""
    return FileResponse(STATIC_DIR / "maps.webmanifest", media_type="application/manifest+json",
                        headers={"Cache-Control": "public, max-age=3600"})


@app.get("/maps", response_class=HTMLResponse, tags=["Public Website"])
def maps_page(request: Request):
    m = world_map.get_manifest()
    return _render_page(request, "public/maps.html", no_store=False, origin=_canonical_public_origin(request),
                        regions=int(m.get("region_count", 0)), size_gb=m.get("total_size_gb", 0),
                        dataset_url=f"https://huggingface.co/datasets/{world_map.HF_DATASET_REPO}")


@app.get("/about", response_class=HTMLResponse, tags=["Public Website"])
def about_page(request: Request):
    return _render_page(request, "public/about.html")


# --- Open data (free downloads, ODbL) ------------------------------------------

_OPEN_DATA_DIR = PROJECT_ROOT / "data" / "exports"
_ENRICHED_PARQUET = PROJECT_ROOT / "data" / "bhubaneswar_overture_enriched.parquet"
_OPEN_DATA_CSV = _OPEN_DATA_DIR / "openalbedo_bhubaneswar_buildings.csv.gz"
_OPEN_DATA_LOCK = threading.Lock()


def _human_size(path: Path) -> str:
    try:
        n = float(path.stat().st_size)
    except OSError:
        return "made on first download"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return "—"


def _open_data_csv() -> Optional[Path]:
    """Gzipped CSV of the citywide results, rebuilt when the model output is newer."""
    if not _ENRICHED_PARQUET.exists():
        return None
    with _OPEN_DATA_LOCK:
        if _OPEN_DATA_CSV.exists() and _OPEN_DATA_CSV.stat().st_mtime >= _ENRICHED_PARQUET.stat().st_mtime:
            return _OPEN_DATA_CSV
        import gzip
        import pyarrow.csv as pacsv
        import pyarrow.parquet as pq

        _OPEN_DATA_DIR.mkdir(parents=True, exist_ok=True)
        import pyarrow as pa
        import pyarrow.compute as pc

        table = pq.read_table(_ENRICHED_PARQUET)
        # Round to useful precision: 6 decimals for coordinates (~0.1 m), 3 elsewhere.
        cols = []
        for name, col in zip(table.column_names, table.columns):
            if pa.types.is_floating(col.type):
                col = pc.round(col, ndigits=6 if name.startswith("centroid_") else 3)
            cols.append(col)
        table = pa.table(cols, names=table.column_names)
        tmp = _OPEN_DATA_CSV.with_suffix(".tmp")
        with gzip.open(tmp, "wb", compresslevel=6) as fh:
            pacsv.write_csv(table, fh)
        tmp.replace(_OPEN_DATA_CSV)
        return _OPEN_DATA_CSV


@app.get("/open-data", response_class=HTMLResponse, tags=["Public Website"])
def open_data_page(request: Request):
    try:
        r = json.loads(_CITY_REPORT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        r = {}
    met = r.get("meteorological_conditions", {})
    def _g(v: Any) -> str:
        try:
            return format(float(v), "g")
        except (TypeError, ValueError):
            return "—"

    city = {**_city_headline(), "t_amb": _g(met.get("t_amb_c")), "rh": _g(met.get("rh_amb_percent"))}
    files = [
        {"label": "All buildings, table", "note": "One row per building, with its centre point. Opens in any spreadsheet.",
         "format": "CSV (gzip)", "size": _human_size(_OPEN_DATA_CSV), "href": "/open-data/bhubaneswar/buildings.csv.gz"},
        {"label": "All buildings, analysis-ready", "note": "Same columns, typed and compressed, for Python, R or DuckDB.",
         "format": "Parquet", "size": _human_size(_ENRICHED_PARQUET), "href": "/open-data/bhubaneswar/buildings.parquet"},
        {"label": "City summary", "note": "Headline figures and the three coating scenarios.",
         "format": "JSON", "size": _human_size(_CITY_REPORT_PATH), "href": "/open-data/bhubaneswar/summary.json"},
    ]
    world = _world_coverage()
    return _render_page(request, "public/open_data.html", no_store=False, city=city, files=files,
                        world_regions=world["regions"], world_size_gb=world["size_gb"],
                        dataset_url=f"https://huggingface.co/datasets/{world_map.HF_DATASET_REPO}")


_OPEN_DATA_HEADERS = {
    "X-License": "ODbL-1.0; (c) OpenAlbedo contributors, OpenStreetMap contributors, Overture Maps Foundation",
    "Cache-Control": "public, max-age=3600",
}


@app.get("/open-data/bhubaneswar/buildings.csv.gz", tags=["Open Data"])
def open_data_csv():
    path = _open_data_csv()
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The citywide results have not been generated on this server.")
    return FileResponse(path, media_type="application/gzip", filename=path.name, headers=_OPEN_DATA_HEADERS)


@app.get("/open-data/bhubaneswar/buildings.parquet", tags=["Open Data"])
def open_data_parquet():
    if not _ENRICHED_PARQUET.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The citywide results have not been generated on this server.")
    return FileResponse(_ENRICHED_PARQUET, media_type="application/vnd.apache.parquet",
                        filename="openalbedo_bhubaneswar_buildings.parquet", headers=_OPEN_DATA_HEADERS)


@app.get("/open-data/bhubaneswar/summary.json", tags=["Open Data"])
def open_data_summary():
    if not _CITY_REPORT_PATH.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The citywide summary has not been generated on this server.")
    return FileResponse(_CITY_REPORT_PATH, media_type="application/json",
                        filename="openalbedo_bhubaneswar_summary.json", headers=_OPEN_DATA_HEADERS)


# --- Authentication routes (separate from public navigation) ----------------

@app.get("/signin", response_class=HTMLResponse, tags=["Authentication UI"])
def signin_page(request: Request):
    return _render_page(request, "auth/signin.html")


@app.get("/signup", response_class=HTMLResponse, tags=["Authentication UI"])
def signup_page(request: Request):
    return _render_page(request, "auth/signup.html")


@app.get("/forgot-password", response_class=HTMLResponse, tags=["Authentication UI"])
def forgot_password_page(request: Request):
    return _render_page(request, "auth/forgot_password.html")


@app.get("/reset-password", response_class=HTMLResponse, tags=["Authentication UI"])
def reset_password_page(request: Request):
    return _render_page(request, "auth/reset_password.html")


@app.get("/verify-email", response_class=HTMLResponse, tags=["Authentication UI"])
def verify_email_page(request: Request):
    return _render_page(request, "auth/verify_email.html")


# --- Account routes (protected) ---------------------------------------------

@app.get("/account", response_class=HTMLResponse, tags=["Account"])
def account_page(request: Request):
    return _render_page(request, "account/overview.html", protected=True)


@app.get("/account/settings", response_class=HTMLResponse, tags=["Account"])
def account_settings_page(request: Request):
    return _render_page(request, "account/settings.html", protected=True)


@app.get("/account/saved", response_class=HTMLResponse, tags=["Account"])
def account_saved_page(request: Request):
    return _render_page(request, "account/saved.html", protected=True)


# --- Existing UI routes preserved for backwards compatibility ---------------

@app.get("/dashboard", tags=["Public Website"])
def dashboard():
    return RedirectResponse(url="/explorer", status_code=301)


@app.get("/reports/{city_slug}", response_class=HTMLResponse, tags=["Reports"])
def city_report_page(request: Request, city_slug: str):
    if city_slug.lower() != "bhubaneswar":
        raise HTTPException(status_code=404, detail=f"City report for '{city_slug}' not found.")
    report_path = PROJECT_ROOT / "data" / "bhubaneswar_citywide_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    return _render_page(
        request,
        "public/city_report.html",
        city_slug=city_slug,
        city_name=report.get("city", "Bhubaneswar"),
        report=report,
    )


@app.get("/report", tags=["Reports"])
def legacy_report_redirect():
    return RedirectResponse(url="/reports/bhubaneswar", status_code=301)


@app.get("/buildings/{building_id}", response_class=HTMLResponse, tags=["Building Intelligence"])
def building_profile_page(request: Request, building_id: str):
    record = api_deps.get_platform_store().get_building_record(building_id)
    profile = (
        routers_buildings.build_building_profile_payload(
            record, api_deps.get_current_user_optional(request)
        )
        if record
        else {}
    )
    building = profile.get("building", {"building_id": building_id})
    return _render_page(
        request,
        "public/building_profile.html",
        building_id=building_id,
        building=building,
        profile=profile,
        building_json=building,
    )


@app.get("/contact", tags=["Public Website"])
def contact_page():
    return RedirectResponse(url="/about#contact", status_code=301)


@app.get("/terms", response_class=HTMLResponse, tags=["Public Website"])
def terms_page(request: Request):
    return _render_page(request, "public/legal.html", no_store=False, section="terms")


@app.get("/privacy", response_class=HTMLResponse, tags=["Public Website"])
def privacy_page(request: Request):
    return _render_page(request, "public/legal.html", no_store=False, section="privacy")


@app.get("/how-it-works", tags=["Public Website"])
def how_it_works_page():
    return RedirectResponse(url="/science#workflows", status_code=301)


@app.get("/technology", tags=["Public Website"])
def technology_page():
    return RedirectResponse(url="/science#technology", status_code=301)


@app.get("/residential", tags=["Public Website"])
def residential_overview_page():
    return RedirectResponse(url="/portal/homeowner", status_code=301)


@app.get("/municipal", tags=["Public Website"])
def municipal_overview_page():
    return RedirectResponse(url="/portal/municipal", status_code=301)


@app.get("/login", tags=["Authentication UI"])
def legacy_login_redirect():
    return RedirectResponse(url="/signin", status_code=301)


@app.get("/register", tags=["Authentication UI"])
def legacy_register_redirect():
    return RedirectResponse(url="/signup", status_code=301)


@app.get("/portal/homeowner", response_class=HTMLResponse, tags=["Account"])
def homeowner_portal_page(request: Request):
    return _render_page(request, "account/homeowner.html", protected=True)


@app.get("/portal/municipal", response_class=HTMLResponse, tags=["Account"])
def municipal_portal_page(request: Request):
    user = api_deps.get_current_user_optional(request)
    if user is None:
        return RedirectResponse(url="/signin?next=/portal/municipal", status_code=302)
    if not user.is_municipal:
        return templates.TemplateResponse(
            request=request,
            name="account/forbidden.html",
            context={"user": user},
            status_code=403,
        )
    return _render_page(request, "account/municipal.html", protected=True)


@app.get("/api/v1/science/cnn-benchmark", tags=["Reports"])
def get_cnn_benchmark_report():
    report_path = PROJECT_ROOT / "data" / "cnn_training_report.json"
    if not report_path.exists():
        raise HTTPException(status_code=404, detail="CNN training report not found.")
    return json.loads(report_path.read_text(encoding="utf-8"))


@app.get("/api/v1/reports/bhubaneswar", tags=["Reports"])
def get_bhubaneswar_report():
    """Returns structured JSON analytics for the full Bhubaneswar Overture GeoParquet run."""
    report_path = PROJECT_ROOT / "data" / "bhubaneswar_citywide_report.json"
    if not report_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Citywide report JSON not generated yet. Run scripts/ingest_overture_bhubaneswar.py first.",
        )
    return json.loads(report_path.read_text(encoding="utf-8"))


@app.get("/health", tags=["General"])
def health():
    return {
        "status": "healthy",
        "engine": "OpenAlbedo Core & CRIMS",
        "version": "0.1.0",
    }


@app.get("/robots.txt", include_in_schema=False)
def robots_txt(request: Request):
    sitemap_url = f"{_canonical_public_origin(request)}/sitemap.xml"
    return Response(
        content=(
            "User-agent: *\n"
            "Allow: /\n"
            "Disallow: /docs\n"
            "Disallow: /portal/\n"
            "Disallow: /account\n"
            f"Sitemap: {sitemap_url}\n"
        ),
        media_type="text/plain",
    )


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml(request: Request):
    base = _canonical_public_origin(request)
    paths = ["/", "/explorer", "/science", "/lab", "/reports/bhubaneswar", "/about"]
    def _loc(path: str) -> str:
        return xml_escape(base + path, {'"': "&quot;"})

    entries = "".join(f"<url><loc>{_loc(path)}</loc></url>" for path in paths)
    return Response(
        content=f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>',
        media_type="application/xml",
    )


@app.get("/api/v1/materials", response_model=List[MaterialPriorInfo], tags=["Materials"])
async def list_materials():
    """Returns the registered rooftop substrates and their physical thermodynamic priors."""
    result = []
    for material, prior in MATERIAL_PRIORS.items():
        result.append(
            MaterialPriorInfo(
                material=material.value,
                class_id=prior.class_id,
                u_mat_w_m2k=prior.u_mat,
                is_specular=prior.is_specular,
                roughness_m=prior.roughness_m,
                ks=prior.ks,
                kd=prior.kd,
                blocks_white_paint=prior.blocks_white_paint,
                recommended_intervention=prior.recommended_intervention,
            )
        )
    return result


def parse_geojson_polygon(coords: List[List[List[float]]]) -> Polygon:
    """Parses GeoJSON coordinate rings into a valid Shapely Polygon."""
    if not coords or len(coords[0]) < 3:
        raise ValueError("Polygon must contain at least 3 vertices in outer ring.")
    
    for pt in coords[0]:
        if not pt or len(pt) < 2:
            raise ValueError("Each coordinate vertex must contain at least [lon, lat].")
        if not (math.isfinite(float(pt[0])) and math.isfinite(float(pt[1]))):
            raise ValueError("Polygon vertices must contain finite numeric coordinates.")

    outer_ring = [(float(pt[0]), float(pt[1])) for pt in coords[0]]
    holes = []
    if len(coords) > 1:
        for hole in coords[1:]:
            if len(hole) >= 3:
                valid_hole = [
                    (float(pt[0]), float(pt[1]))
                    for pt in hole
                    if pt and len(pt) >= 2 and math.isfinite(float(pt[0])) and math.isfinite(float(pt[1]))
                ]
                if len(valid_hole) >= 3:
                    holes.append(valid_hole)

    poly = Polygon(outer_ring, holes)
    if not poly.is_valid:
        poly = poly.buffer(0)
    largest = _extract_largest_polygon(poly)
    if largest is None or largest.is_empty:
        raise ValueError("Parsed geometry is empty or invalid.")
    return largest


def map_assessment_to_response(
    assessment: BuildingAssessment,
    roof_area: float,
) -> BuildingSimulationResponse:
    return BuildingSimulationResponse(
        building_id=assessment.building_id,
        material=assessment.material.value,
        material_confidence=float(assessment.material_confidence),
        roof_area_m2=float(roof_area),
        svf=float(assessment.svf),
        baseline_albedo=float(assessment.baseline_albedo),
        surface_albedo=float(assessment.surface_albedo),
        is_specular_glint_removed=bool(assessment.is_specular_glint_removed),
        baseline_indoor_temp_c=float(assessment.baseline_indoor_temp_c),
        baseline_indoor_wet_bulb_c=float(assessment.baseline_indoor_wet_bulb_c),
        indoor_wet_bulb_exceedance_c=float(assessment.indoor_wet_bulb_exceedance_c),
        recommended_intervention=assessment.recommended_intervention,
        target_albedo=float(assessment.target_albedo),
        post_retrofit_indoor_temp_c=float(assessment.post_retrofit_indoor_temp_c),
        post_retrofit_indoor_wet_bulb_c=float(assessment.post_retrofit_indoor_wet_bulb_c),
        indoor_dry_bulb_relief_c=float(assessment.indoor_dry_bulb_relief_c),
        indoor_wet_bulb_relief_c=float(assessment.indoor_wet_bulb_relief_c),
        effective_cool_area_m2=float(assessment.effective_cool_area_m2),
        priority_equity_rank_score=float(assessment.priority_equity_rank_score),
    )


_RESPONSE_CACHE_LOCK = threading.Lock()
_RESPONSE_CACHE: OrderedDict = OrderedDict()
_RESPONSE_CACHE_MAX = 256
_RESPONSE_CACHE_TTL_S = 900.0


def _cache_get(key: Any) -> Optional[Any]:
    now = time.monotonic()
    with _RESPONSE_CACHE_LOCK:
        entry = _RESPONSE_CACHE.get(key)
        if entry is None:
            return None
        ts, val = entry
        if (now - ts) > _RESPONSE_CACHE_TTL_S:
            _RESPONSE_CACHE.pop(key, None)
            return None
        _RESPONSE_CACHE.move_to_end(key)
        return val


def _cache_set(key: Any, val: Any) -> None:
    now = time.monotonic()
    with _RESPONSE_CACHE_LOCK:
        _RESPONSE_CACHE[key] = (now, val)
        _RESPONSE_CACHE.move_to_end(key)
        while len(_RESPONSE_CACHE) > _RESPONSE_CACHE_MAX:
            _RESPONSE_CACHE.popitem(last=False)


@app.post(
    "/api/v1/simulate/building",
    response_model=BuildingSimulationResponse,
    tags=["Simulation"],
)
def simulate_single_building(request: BuildingSimulationRequest):
    """
    Evaluates a single building footprint through Tiers 1-4:
    Rooftop material CNN, canyon gating, glint removal, and CRIMS thermodynamics.
    """
    try:
        polygon = parse_geojson_polygon(request.geometry.coordinates)
        override_mat = _resolve_override_material(request.override_material)
        pipeline = get_pipeline()
        assessment = pipeline.evaluate_building(
            building_id=request.building_id,
            footprint_polygon=polygon,
            height_m=request.height_m,
            street_width_m=request.street_width_m,
            neighbour_height_m=getattr(request, "neighbour_height_m", None),
            observed_albedo=request.observed_albedo,
            override_material=override_mat,
            t_amb=request.t_amb,
            rh_amb=request.rh_amb,
            i_solar=request.i_solar,
            ach=request.ach,
        )
        return map_assessment_to_response(assessment, compute_polygon_area_m2(polygon))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Simulation evaluation failed: {str(e)}",
        )


@app.post("/api/v1/roi/building", tags=["Simulation"])
def building_cool_roof_roi(request: BuildingSimulationRequest) -> Dict[str, Any]:
    """
    Computes before/after cool-roof ROI: indoor dry-bulb drop, wet-bulb stress
    reduction, estimated annual cooling kWh saved, and SVF canyon gate status.
    """
    try:
        polygon = parse_geojson_polygon(request.geometry.coordinates)
        area_m2 = compute_polygon_area_m2(polygon)
        override_mat = _resolve_override_material(request.override_material)
        pipeline = get_pipeline()

        base = pipeline.evaluate_building(
            building_id=request.building_id,
            footprint_polygon=polygon,
            height_m=request.height_m,
            street_width_m=request.street_width_m,
            neighbour_height_m=getattr(request, "neighbour_height_m", None),
            observed_albedo=request.observed_albedo,
            override_material=override_mat,
            t_amb=request.t_amb,
            rh_amb=request.rh_amb,
            i_solar=request.i_solar,
            ach=request.ach,
        )

        canyon_gate_passed = float(base.svf) >= 0.35
        base_resp = map_assessment_to_response(base, area_m2)
        target_albedo = float(base_resp.target_albedo)
        t_in_drop = round(max(0.0, float(base_resp.indoor_dry_bulb_relief_c)), 2)
        t_wb_drop = round(max(0.0, float(base_resp.indoor_wet_bulb_relief_c)), 2)
        kwh_saved = round(max(0.0, target_albedo - float(base_resp.surface_albedo)) * area_m2 * 180.0, 1)

        return {
            "building_id": request.building_id,
            "area_m2": round(area_m2, 2),
            "canyon_gate_passed": canyon_gate_passed,
            "material": base_resp.material,
            "svf": round(float(base_resp.svf), 3),
            "recommended_intervention": base_resp.recommended_intervention,
            "baseline": {
                "albedo": round(float(base_resp.surface_albedo), 3),
                "indoor_temp_c": round(float(base_resp.baseline_indoor_temp_c), 2),
                "indoor_wet_bulb_c": round(float(base_resp.baseline_indoor_wet_bulb_c), 2),
                "indoor_dry_bulb_relief_c": round(float(base_resp.indoor_dry_bulb_relief_c), 2),
                "indoor_wet_bulb_relief_c": round(float(base_resp.indoor_wet_bulb_relief_c), 2),
            },
            "after_cool_roof": {
                "albedo": round(target_albedo, 3),
                "indoor_temp_c": round(float(base_resp.post_retrofit_indoor_temp_c), 2),
                "indoor_wet_bulb_c": round(float(base_resp.post_retrofit_indoor_wet_bulb_c), 2),
                "indoor_dry_bulb_relief_c": 0.0,
                "indoor_wet_bulb_relief_c": 0.0,
            },
            "impact": {
                "indoor_temp_drop_c": t_in_drop,
                "indoor_wet_bulb_drop_c": t_wb_drop,
                "estimated_annual_kwh_saved": kwh_saved,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("ROI evaluation upstream failure: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ROI evaluation failed for this input.",
        )


@app.post(
    "/api/v1/simulate/batch",
    response_model=BatchSimulationResponse,
    tags=["Simulation"],
)
def simulate_batch_portfolio(request: BatchSimulationRequest):
    """
    Evaluates a collection of building footprints and generates the 3 global cool roof scenarios:
    - Scenario I: All eligible buildings converted
    - Scenario II: Top 10% largest buildings (Commercial / Large industrial)
    - Scenario III: Top 10% highest indoor wet-bulb stress (Climate Equity Priority)
    """
    if not request.buildings:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Buildings list cannot be empty.",
        )

    pipeline = get_pipeline()
    results: List[BuildingSimulationResponse] = []

    polys = []
    for req in request.buildings:
        try:
            polys.append(parse_geojson_polygon(req.geometry.coordinates))
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid GeoJSON polygon in building '{req.building_id}': {exc}",
            )

    # Facing-building heights for the roof sky view factor, estimated from the batch
    # itself unless the caller supplied them. Only meaningful for WGS84 footprints.
    estimated_neighbours = [None] * len(polys)
    if len(polys) > 1 and all(is_wgs84_polygon(p) for p in polys):
        est = estimate_neighbour_heights(
            [p.centroid.x for p in polys],
            [p.centroid.y for p in polys],
            [r.height_m for r in request.buildings],
            [r.street_width_m for r in request.buildings],
            [compute_polygon_area_m2(p) for p in polys],
        )
        estimated_neighbours = [float(v) for v in est]

    for idx, (req, poly) in enumerate(zip(request.buildings, polys)):
        override_mat = _resolve_override_material(req.override_material)
        neighbour_h = req.neighbour_height_m if req.neighbour_height_m is not None else estimated_neighbours[idx]

        assessment = pipeline.evaluate_building(
            building_id=req.building_id,
            footprint_polygon=poly,
            height_m=req.height_m,
            street_width_m=req.street_width_m,
            neighbour_height_m=neighbour_h,
            observed_albedo=req.observed_albedo,
            override_material=override_mat,
            t_amb=req.t_amb,
            rh_amb=req.rh_amb,
            i_solar=req.i_solar,
            ach=req.ach,
        )
        res = map_assessment_to_response(assessment, compute_polygon_area_m2(poly))
        results.append(res)

    total_buildings = len(results)
    city_area = max(1.0, float(request.city_area_m2 or (sum(b.roof_area_m2 for b in results) * 5.0)))  # Default ~20% roof fraction

    # Scenario I: All ELIGIBLE buildings (canyon-gated / already-cool / paint-blocked roofs
    # contribute zero effective cool area and are excluded from the retrofit count).
    eligible_results = [b for b in results if b.effective_cool_area_m2 > 0.0]
    scen_1_eff_area = sum(b.effective_cool_area_m2 for b in eligible_results)
    scen_1_delta_albedo = scen_1_eff_area / city_area
    scen_1_cooling = 4.0 * scen_1_delta_albedo

    top_10_count = max(1, int(math.ceil(total_buildings * 0.10)))

    # Scenario II: Top 10% Largest buildings among those a coating can actually improve.
    sorted_by_area = sorted(eligible_results, key=lambda b: b.roof_area_m2, reverse=True)
    scen_2_buildings = sorted_by_area[:top_10_count]
    scen_2_eff_area = sum(b.effective_cool_area_m2 for b in scen_2_buildings)
    scen_2_delta_albedo = scen_2_eff_area / city_area
    scen_2_cooling = 4.0 * scen_2_delta_albedo

    # Scenario III: Top 10% Highest Wet-Bulb Stress (Heat Equity) among eligible roofs.
    sorted_by_equity = sorted(eligible_results, key=lambda b: b.indoor_wet_bulb_exceedance_c, reverse=True)
    scen_3_buildings = sorted_by_equity[:top_10_count]
    scen_3_eff_area = sum(b.effective_cool_area_m2 for b in scen_3_buildings)
    scen_3_delta_albedo = scen_3_eff_area / city_area
    scen_3_cooling = 4.0 * scen_3_delta_albedo

    scenarios = {
        "Scenario_I": ScenarioSummary(
            scenario_id="Scenario_I",
            name="Universal Adoption",
            description="All eligible rooftops converted to optimal cool coatings.",
            buildings_retrofitted_count=len(eligible_results),
            total_effective_cool_area_m2=float(scen_1_eff_area),
            citywide_albedo_increase=float(scen_1_delta_albedo),
            citywide_ambient_cooling_c=float(scen_1_cooling),
            target_buildings_ids=[b.building_id for b in eligible_results],
        ),
        "Scenario_II": ScenarioSummary(
            scenario_id="Scenario_II",
            name="Large Footprint Prioritization",
            description="Focuses solely on the top 10% largest buildings (high cost-effectiveness).",
            buildings_retrofitted_count=len(scen_2_buildings),
            total_effective_cool_area_m2=float(scen_2_eff_area),
            citywide_albedo_increase=float(scen_2_delta_albedo),
            citywide_ambient_cooling_c=float(scen_2_cooling),
            target_buildings_ids=[b.building_id for b in scen_2_buildings],
        ),
        "Scenario_III": ScenarioSummary(
            scenario_id="Scenario_III",
            name="Climate Equity & Human Survival",
            description="Prioritizes dwellings with the highest indoor wet-bulb stress exceedance.",
            buildings_retrofitted_count=len(scen_3_buildings),
            total_effective_cool_area_m2=float(scen_3_eff_area),
            citywide_albedo_increase=float(scen_3_delta_albedo),
            citywide_ambient_cooling_c=float(scen_3_cooling),
            target_buildings_ids=[b.building_id for b in scen_3_buildings],
        ),
    }

    citywide_summary = {
        "total_evaluated_buildings": total_buildings,
        "total_city_area_m2": float(city_area),
        "average_baseline_indoor_dry_bulb_c": float(np.mean([b.baseline_indoor_temp_c for b in results])),
        "average_baseline_indoor_wet_bulb_c": float(np.mean([b.baseline_indoor_wet_bulb_c for b in results])),
        "max_indoor_wet_bulb_exceedance_c": float(np.max([b.indoor_wet_bulb_exceedance_c for b in results])),
    }

    return BatchSimulationResponse(
        total_buildings=total_buildings,
        results=results,
        citywide_summary=citywide_summary,
        scenarios=scenarios,
    )


_community_store: Optional[CommunityMapStore] = None
_geonames_store: Optional[GeoNamesStore] = None
_osm_client: Optional[GlobalOSMClient] = None
SOVEREIGN_TILES_DIR = PROJECT_ROOT / "data" / "sovereign_tiles"
HF_DATASET_REPO = os.environ.get(
    "OPENALBEDO_HF_DATASET_REPO",
    os.environ.get("HF_DATASET_REPO", "openalbedo/openalbedo-world-map"),
).strip()
HF_DEFAULT_PMTILES = os.environ.get("OPENALBEDO_HF_PMTILES", "openalbedo-eastern-zone.pmtiles").strip()
_HF_LIST_LOCK = threading.Lock()
_HF_LIST_CACHE: Dict[str, Any] = {"archives": [], "fetched_at": 0.0}


def _list_hf_pmtiles_cached() -> List[str]:
    if not HF_DATASET_REPO:
        return []
    import time
    now = time.time()
    with _HF_LIST_LOCK:
        if _HF_LIST_CACHE["archives"] and (now - float(_HF_LIST_CACHE["fetched_at"])) < 300.0:
            return list(_HF_LIST_CACHE["archives"])
    headers = {}
    tok = os.environ.get("HF_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        from openalbedo.engine.world_map import list_dataset
        archives = sorted(
            item["path"] for item in list_dataset(HF_DATASET_REPO, timeout=8, headers=headers)
            if str(item.get("path", "")).endswith(".pmtiles")
        )
        with _HF_LIST_LOCK:
            _HF_LIST_CACHE["archives"] = archives
            _HF_LIST_CACHE["fetched_at"] = time.time()
        return archives
    except Exception as exc:
        logger.debug("HF dataset listing skipped: %s", exc)
    return []


def get_community_store() -> CommunityMapStore:
    global _community_store
    if _community_store is None:
        with _SINGLETON_LOCK:
            if _community_store is None:
                _community_store = CommunityMapStore()
    return _community_store


def _add_world_cities_quietly(store: GeoNamesStore) -> None:
    try:
        logger.info("World cities added to the gazetteer: %s", store.add_world_cities())
    except Exception as exc:  # search still works on what is there
        logger.warning("Could not add world cities to the gazetteer: %s", exc)


def get_geonames_store() -> GeoNamesStore:
    global _geonames_store
    if _geonames_store is None:
        with _SINGLETON_LOCK:
            if _geonames_store is None:
                store = GeoNamesStore()
                if store.count_places() == 0 and os.environ.get("OPENALBEDO_AUTO_HYDRATE_HF", "false").lower() in ("1", "true", "yes"):
                    store.hydrate_from_huggingface(HF_DATASET_REPO, token=os.environ.get("HF_TOKEN", "").strip())
                if store.count_places() > 0 and not store.has_world_cities() and not os.environ.get("PYTEST_CURRENT_TEST"):
                    # Every city in the world, so search is not India-only (one 3 MB GeoNames file).
                    threading.Thread(target=_add_world_cities_quietly, args=(store,), daemon=True).start()
                _geonames_store = store
    return _geonames_store


def get_osm_client() -> GlobalOSMClient:
    global _osm_client
    if _osm_client is None:
        with _SINGLETON_LOCK:
            if _osm_client is None:
                _osm_client = GlobalOSMClient()
    return _osm_client


@app.get("/api/v1/map/sovereign-status", tags=["OpenAlbedo Sovereign Map"])
def get_sovereign_map_status():
    """Reports self-hosted OpenAlbedo map data inventory (GeoNames, Community Atlas, World Tiles, PMTiles)."""
    SOVEREIGN_TILES_DIR.mkdir(parents=True, exist_ok=True)
    pmtiles_list = [
        {"name": p.name, "size_mb": round(p.stat().st_size / (1024 * 1024), 2)}
        for p in sorted(SOVEREIGN_TILES_DIR.glob("*.pmtiles"))
    ]
    world_tiles_dir = PROJECT_ROOT / "data" / "world_tiles"
    wt_count = len(list(world_tiles_dir.glob("tile_*.parquet"))) if world_tiles_dir.exists() else 0
    hf_proxy_enabled = bool(HF_DATASET_REPO and (os.environ.get("HF_TOKEN", "").strip() or os.environ.get("OPENALBEDO_ENABLE_HF_PROXY", "").lower() in ("1", "true", "yes")))
    default_slug = HF_DEFAULT_PMTILES if HF_DEFAULT_PMTILES.endswith(".pmtiles") else f"{HF_DEFAULT_PMTILES}.pmtiles"
    hf_proxy_url = f"/tiles/hf/{default_slug}" if hf_proxy_enabled else ""
    hf_archives = _list_hf_pmtiles_cached() if hf_proxy_enabled else []
    return {
        "cloud_only_mode": os.environ.get("OPENALBEDO_CLOUD_ONLY", "false").lower() in ("1", "true", "yes"),
        "remote_pmtiles_url": os.environ.get("OPENALBEDO_REMOTE_PMTILES_URL", "").strip(),
        "hf_dataset_repo": HF_DATASET_REPO,
        "hf_pmtiles_proxy_url": hf_proxy_url,
        "hf_pmtiles_archives": hf_archives,
        "geonames_places": get_geonames_store().count_places(),
        "community_places": get_community_store().count_places(),
        "world_tiles_count": wt_count,
        "pmtiles_archives": pmtiles_list,
    }


@app.get("/tiles/hf/{archive_name}.pmtiles", tags=["OpenAlbedo Sovereign Map"])
@app.head("/tiles/hf/{archive_name}.pmtiles", include_in_schema=False)
def proxy_hf_sovereign_pmtiles(archive_name: str, request: Request):
    """Streaming HTTP 206 Range proxy backed by Hugging Face Datasets (supports private repos via HF_TOKEN)."""
    if not HF_DATASET_REPO:
        raise HTTPException(status_code=404, detail="HF_DATASET_REPO is not configured.")
    safe_name = _sanitize_archive_name(archive_name)
    hf_url = f"https://huggingface.co/datasets/{HF_DATASET_REPO}/resolve/main/{safe_name}.pmtiles"

    fwd_headers = {}
    if request.headers.get("range"):
        fwd_headers["Range"] = request.headers["range"]
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    if hf_token:
        fwd_headers["Authorization"] = f"Bearer {hf_token}"

    try:
        upstream = requests.request(
            method=request.method,
            url=hf_url,
            headers=fwd_headers,
            allow_redirects=True,
            stream=(request.method != "HEAD"),
            timeout=(10, 60),
        )
    except requests.RequestException as exc:
        logger.warning("HF upstream proxy error for %s: %s", safe_name, exc)
        raise HTTPException(status_code=502, detail="The map file host is not reachable right now. Try again shortly.")

    if upstream.status_code >= 400:
        upstream.close()
        raise HTTPException(status_code=upstream.status_code, detail=f"Hugging Face returned HTTP {upstream.status_code} for {safe_name}.pmtiles")

    resp_headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": "application/vnd.pmtiles",
        "Cache-Control": "public, max-age=86400",
    }
    for hdr in ("Content-Range", "Content-Length"):
        if hdr in upstream.headers:
            resp_headers[hdr] = upstream.headers[hdr]

    if request.method == "HEAD":
        upstream.close()
        return Response(status_code=upstream.status_code, headers=resp_headers)

    def _stream_upstream():
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    return StreamingResponse(_stream_upstream(), status_code=upstream.status_code, headers=resp_headers)


# --- OpenAlbedo Maps: free public world map API (no key, no cost) ----------------

_MAP_PUBLIC_HEADERS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "public, max-age=3600"}


@app.get("/sdk/maps.js", tags=["OpenAlbedo Maps"])
def map_sdk():
    """The whole world map in one script: loads the regions in view from Hugging Face as the
    map moves. Add it after MapLibre GL and PMTiles, then call OpenAlbedoMaps.map({...})."""
    return FileResponse(STATIC_DIR / "js" / "openalbedo-maps.js", media_type="text/javascript",
                        headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "public, max-age=3600"})


@app.get("/api/v1/map/regions", tags=["OpenAlbedo Maps"])
def list_map_regions():
    """Every published map region: id, name, archive URL, bounds, zoom range and size. Free, no key."""
    return JSONResponse(world_map.with_public_fields(world_map.get_manifest()), headers=_MAP_PUBLIC_HEADERS)


@app.get("/api/v1/map/regions/{region_id}/download", tags=["OpenAlbedo Maps"])
def download_map_region(region_id: str):
    """Redirects to the region's .pmtiles file on the open data CDN (ODbL)."""
    region = world_map.find_region(world_map.get_manifest(), region_id)
    if region is None:
        raise HTTPException(status_code=404, detail="No map region with that id. See /api/v1/map/regions.")
    return RedirectResponse(region["url"], status_code=302, headers=_MAP_PUBLIC_HEADERS)


_MAP_FILES_MEMO: Dict[str, Any] = {"at": None, "files": {}}


def _map_files() -> Dict[str, str]:
    """Every map file the index lists (base maps and buildings), by name without .pmtiles."""
    manifest = world_map.get_manifest()
    if _MAP_FILES_MEMO["at"] != (id(manifest), manifest.get("updated_at")):
        files: Dict[str, str] = {}
        extra = [manifest[k] for k in ("overview", "landcover") if manifest.get(k)]
        for r in manifest.get("regions", []) + extra:
            for key in ("url", "buildings_url"):
                url = r.get(key) or ""
                if url.startswith("https://huggingface.co/") and url.endswith(".pmtiles"):
                    files[url.rsplit("/", 1)[-1][:-len(".pmtiles")]] = url
        _MAP_FILES_MEMO.update(at=(id(manifest), manifest.get("updated_at")), files=files)
    return _MAP_FILES_MEMO["files"]


@app.get("/api/v1/map/file-index/{name}", tags=["OpenAlbedo Maps"])
def map_file_index(name: str, offset: int = Query(..., ge=0), length: int = Query(..., ge=1)):
    """The header and directories of a map file, kept here so a map square costs one read from
    Hugging Face instead of four. Only the header, metadata and directories are served; the squares
    themselves always come from Hugging Face. X-OA-Version is the file's version on Hugging Face."""
    url = _map_files().get(name)
    if url is None:
        raise HTTPException(status_code=404, detail="No map file with that name. See /api/v1/map/regions.")
    try:
        data, version = pmtiles_index.get_cache().read(name, url, offset, length)
    except PermissionError as exc:
        raise HTTPException(status_code=416, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # Hugging Face unreachable: the browser reads it there itself
        logger.info("Map file index %s not available: %s", name, exc)
        raise HTTPException(status_code=502, detail="This map file could not be read right now.")
    return Response(content=data, media_type="application/octet-stream", headers={
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Expose-Headers": "X-OA-Version",
        "X-OA-Version": version,
        # The URL carries no version, so a rebuilt file must be seen within the hour.
        "Cache-Control": "public, max-age=3600",
    })


@app.get("/api/v1/map/search", tags=["OpenAlbedo Maps"])
def map_place_search(
    q: str = Query(..., min_length=2, max_length=120),
    limit: int = Query(default=8, ge=1, le=20),
    lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
):
    """Place search for the map: name, coordinates and context. Free, no key.

    Plus Codes work too: a full code (7MG77RWF+CR), or a short one with a town (7RWF+CR Bhubaneswar)
    or near the lat and lon you pass.
    """
    code = _plus_code_place(q, lat, lon)
    if code is not None:
        return JSONResponse({"query": q, "places": [code]}, headers=_MAP_PUBLIC_HEADERS)
    # The map answers as you type: our own data at once, OpenStreetMap only if it is quick.
    res = _suggest(q, limit, lat, lon, commercial_fallback=False, budget_s=1.2)
    note = res.get("note")
    places = [
        {"name": s.get("name"), "label": str(s.get("display_name") or s.get("name") or "").replace(" · OpenAlbedo Atlas", ""),
         "lat": s.get("lat"), "lon": s.get("lon"), "country": s.get("country"), "zoom": _zoom_for(s)}
        for s in res.get("suggestions", [])
    ]
    body: Dict[str, Any] = {"query": q, "places": places}
    if note:
        body["note"] = note
    return JSONResponse(body, headers=_MAP_PUBLIC_HEADERS)


def _zoom_for(h: Dict[str, Any]) -> int:
    """How close to show a search result: a country whole, a city at city size, a shop up close."""
    code = str(h.get("feature_code") or "")
    kind = str(h.get("kind") or "")
    pop = float(h.get("population") or 0)
    if code.startswith("PCL") or kind == "place=country":
        return 5
    if code == "ADM1" or kind == "place=state":
        return 7
    if code.startswith("ADM") or kind == "boundary=administrative":
        return 9
    if code in ("PPLC", "PPLA") or pop >= 500_000 or kind == "place=city":
        return 11
    if kind in ("place=town", "place=municipality") or (code.startswith("PPL") and pop >= 20_000):
        return 13
    if code.startswith("PPL"):
        return 14
    if kind in ("place=suburb", "place=quarter", "place=neighbourhood", "place=village", "place=borough",
                "aeroway=aerodrome", "leisure=park", "amenity=university"):
        return 15
    return 17


def _plus_code_place(q: str, lat: Optional[float], lon: Optional[float]) -> Optional[Dict[str, Any]]:
    """A search result for a Plus Code, or None when the text is not one."""
    first, _, rest = q.strip().partition(" ")
    try:
        if map_lookup.is_full(first) and not rest:
            full = first.upper()
        elif map_lookup.is_short(first):
            ref = None
            if rest.strip():
                towns = get_geonames_store().search_localities(rest.strip(), limit=1)
                ref = (towns[0]["lat"], towns[0]["lon"]) if towns else None
            if ref is None and lat is not None and lon is not None:
                ref = (lat, lon)
            if ref is None:
                return None
            full = map_lookup.recover(first, *ref)
        else:
            return None
        cell = map_lookup.decode(full)
    except ValueError:
        return None
    return {"name": full, "label": f"Plus Code {full}" + (f" ({rest.strip()})" if rest.strip() else ""),
            "lat": cell["lat"], "lon": cell["lon"], "country": None}


@app.get("/api/v1/map/where", tags=["OpenAlbedo Maps"])
def map_where(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
):
    """Where a point is: nearest road, a landmark, area, town, state, country, and a Plus Code.

    One line of text in "text", to read out or send by SMS. Free, no key.
    """
    hits = world_map.regions_at(world_map.get_manifest(), lon, lat)
    body = map_lookup.where(lat, lon, places=get_places_index(), gazetteer=get_geonames_store(),
                            map_url=hits[0]["url"] if hits else None)
    return JSONResponse(body, headers=_MAP_PUBLIC_HEADERS)


@app.get("/api/v1/map/nearby", tags=["OpenAlbedo Maps"])
def map_nearby(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    type: Optional[str] = Query(default=None, pattern="^(" + "|".join(map_lookup.NEARBY_KINDS) + ")$"),
    radius_km: float = Query(default=5.0, gt=0.0, le=25.0),
    limit: int = Query(default=10, ge=1, le=50),
):
    """Places around a point, closest first: hospitals, police, fuel, pharmacies and more. Free, no key.

    Each place has its distance in metres, the direction to it and its Plus Code.
    """
    places = map_lookup.nearby(get_places_index(), lat, lon, type, radius_km, limit)
    return JSONResponse({"lat": lat, "lon": lon, "type": type, "radius_km": radius_km, "places": places,
                         "kinds": list(map_lookup.NEARBY_KINDS), "credit": "Overture Maps Foundation"},
                        headers=_MAP_PUBLIC_HEADERS)


@app.get("/api/v1/map/code", tags=["OpenAlbedo Maps"])
def map_plus_code(
    code: Optional[str] = Query(default=None, max_length=32),
    lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
):
    """Plus Codes both ways: ?lat=&lon= gives the code; ?code= gives the place (a short code also needs lat and lon)."""
    try:
        if code:
            full = code.strip().upper()
            if not map_lookup.is_full(full):
                if lat is None or lon is None:
                    raise ValueError("A short code needs lat and lon of a place near it.")
                full = map_lookup.recover(full, lat, lon)
            cell = map_lookup.decode(full)
            return JSONResponse({"code": full, "lat": cell["lat"], "lon": cell["lon"], "size_deg": cell["size"]},
                                headers=_MAP_PUBLIC_HEADERS)
        if lat is None or lon is None:
            raise ValueError("Pass code, or lat and lon.")
        return JSONResponse({"code": map_lookup.encode(lat, lon), "lat": lat, "lon": lon}, headers=_MAP_PUBLIC_HEADERS)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/v1/map/regions/at", tags=["OpenAlbedo Maps"])
def map_regions_at(
    lon: float = Query(..., ge=-180.0, le=180.0),
    lat: float = Query(..., ge=-90.0, le=90.0),
):
    """Map archives that cover a point, most detailed first."""
    hits = world_map.regions_at(world_map.with_public_fields(world_map.get_manifest()), lon, lat)
    return JSONResponse({"lon": lon, "lat": lat, "regions": hits[:5]}, headers=_MAP_PUBLIC_HEADERS)


def _game_player(request: Request) -> str:
    """An anonymous player id: a hash of the address, never the address itself."""
    import hashlib
    return hashlib.sha256(("map-game:" + api_deps.get_client_ip(request)).encode("utf-8")).hexdigest()[:16]


def _game_box(west: float, south: float, east: float, north: float):
    if not (west < east and south < north) or (east - west) * (north - south) > 1.0:
        raise HTTPException(status_code=422, detail="Zoom in: play in an area of at most one square degree.")


@app.get("/api/v1/map/game/task", tags=["OpenAlbedo Maps"])
def map_game_task(
    request: Request,
    west: float = Query(..., ge=-180.0, le=180.0), south: float = Query(..., ge=-85.0, le=85.0),
    east: float = Query(..., ge=-180.0, le=180.0), north: float = Query(..., ge=-85.0, le=85.0),
):
    """Help the map: the next spot to look at in this area, and the question about it."""
    _game_box(west, south, east, north)
    return JSONResponse(get_map_game().task(_game_player(request), west, south, east, north),
                        headers={"Cache-Control": "no-store"})


@app.post("/api/v1/map/game/answer", tags=["OpenAlbedo Maps"])
def map_game_answer(payload: MapGameAnswer, request: Request):
    """Saves one answer. Gives the player's points, the agreed answer once people agree, and the
    roof question when the answer was that there is a building."""
    try:
        return get_map_game().answer(_game_player(request), payload.code, payload.question, payload.answer)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/v1/map/game/results", tags=["OpenAlbedo Maps"])
def map_game_results(
    west: float = Query(..., ge=-180.0, le=180.0), south: float = Query(..., ge=-85.0, le=85.0),
    east: float = Query(..., ge=-180.0, le=180.0), north: float = Query(..., ge=-85.0, le=85.0),
):
    """Answers people agreed on in an area (is there a building, what is its roof), as GeoJSON. ODbL."""
    _game_box(west, south, east, north)
    return JSONResponse(get_map_game().results(west, south, east, north), headers=_MAP_PUBLIC_HEADERS)


@app.get("/api/v1/map/layers", tags=["OpenAlbedo Maps"])
def map_layers(
    theme: str = Query(default="light", pattern="^(light|dark)$"),
    source: str = Query(default="openalbedo", pattern="^[A-Za-z0-9_-]{1,64}$"),
    buildings: Optional[str] = Query(default=None, pattern="^[A-Za-z0-9_-]{1,64}$"),
    landcover: Optional[str] = Query(default=None, pattern="^[A-Za-z0-9_-]{1,64}$"),
):
    """MapLibre layers (OpenMapTiles schema) for one archive source, to add to your own style.

    Pass buildings=<source id> when the region has an Overture buildings file (its buildings_url
    in /api/v1/map/regions): buildings are then drawn from that source from zoom 13.
    Pass landcover=<source id> for the land-cover file (landcover.url in /api/v1/map/regions):
    its fill comes first, to go under everything else.
    """
    layers = world_map.style_layers(source, theme, buildings)
    if landcover:
        layers = world_map.landcover_layers(landcover, theme) + layers
    return JSONResponse({"layers": layers}, headers=_MAP_PUBLIC_HEADERS)


@app.get("/api/v1/map/style.json", tags=["OpenAlbedo Maps"])
async def get_maplibre_style(
    request: Request,
    theme: str = "dark",
    archive: Optional[str] = None,
    lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
    lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
):
    """
    Public MapLibre GL Style v8 endpoint for external apps (web, mobile, SafeMesh).
    Pass ?lon=&lat= to get the style for the map region at that place; tiles are read
    straight from the open CDN with the pmtiles protocol. No API key, no cost.
    """
    if lon is not None and lat is not None:
        hits = world_map.regions_at(world_map.with_public_fields(world_map.get_manifest()), lon, lat)
        region = dict(hits[0]) if hits else None
        if region and str(region.get("buildings_url", "")).startswith("/"):
            region["buildings_url"] = _canonical_public_origin(request) + region["buildings_url"]
        style = world_map.build_style(region, "dark" if theme.strip().lower() == "dark" else "light")
        return JSONResponse(style, headers=_MAP_PUBLIC_HEADERS)
    base_url = _canonical_public_origin(request)
    is_light = theme.strip().lower() == "light"

    if archive:
        slug = Path(archive.strip()).name
        if not slug.endswith(".pmtiles"):
            slug = f"{slug}.pmtiles"
        local_candidate = SOVEREIGN_TILES_DIR / slug
        tile_url = f"{base_url}/tiles/{slug}" if local_candidate.exists() else f"{base_url}/tiles/hf/{slug}"
    else:
        remote_url = os.environ.get("OPENALBEDO_REMOTE_PMTILES_URL", "").strip()
        local_files = sorted(SOVEREIGN_TILES_DIR.glob("*.pmtiles")) if SOVEREIGN_TILES_DIR.exists() else []
        if remote_url:
            tile_url = remote_url
        elif local_files:
            tile_url = f"{base_url}/tiles/{local_files[0].name}"
        else:
            default_slug = HF_DEFAULT_PMTILES if HF_DEFAULT_PMTILES.endswith(".pmtiles") else f"{HF_DEFAULT_PMTILES}.pmtiles"
            tile_url = f"{base_url}/tiles/hf/{default_slug}"

    bg_color = "#f8fafc" if is_light else "#0b1120"
    water_color = "#bae6fd" if is_light else "#0c2d48"
    park_color = "#bbf7d0" if is_light else "#0f2e24"
    bldg_color = "#cbd5e1" if is_light else "#1e293b"
    road_color = "#94a3b8" if is_light else "#334155"
    text_color = "#0f172a" if is_light else "#e2e8f0"
    halo_color = "#ffffff" if is_light else "#0b1120"

    return {
        "version": 8,
        "name": f"OpenAlbedo Sovereign ({'Light' if is_light else 'Dark'})",
        "sources": {
            "openalbedo": {
                "type": "vector",
                "url": f"pmtiles://{tile_url}",
            }
        },
        "layers": [
            {"id": "background", "type": "background", "paint": {"background-color": bg_color}},
            {"id": "water", "type": "fill", "source": "openalbedo", "source-layer": "water", "paint": {"fill-color": water_color}},
            {"id": "park", "type": "fill", "source": "openalbedo", "source-layer": "park", "minzoom": 10, "paint": {"fill-color": park_color}},
            {
                "id": "buildings",
                "type": "fill-extrusion",
                "source": "openalbedo",
                "source-layer": "building",
                "minzoom": 13,
                "paint": {
                    "fill-extrusion-color": bldg_color,
                    "fill-extrusion-height": ["coalesce", ["get", "render_height"], 8],
                    "fill-extrusion-opacity": 0.85,
                },
            },
            {
                "id": "roads",
                "type": "line",
                "source": "openalbedo",
                "source-layer": "transportation",
                "minzoom": 8,
                "paint": {
                    "line-color": road_color,
                    "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.5, 16, 2.5],
                },
            },
            {
                "id": "places",
                "type": "symbol",
                "source": "openalbedo",
                "source-layer": "place",
                "minzoom": 4,
                "layout": {
                    "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]],
                    "text-size": ["interpolate", ["linear"], ["zoom"], 4, 10, 14, 15],
                    "text-max-width": 8,
                },
                "paint": {
                    "text-color": text_color,
                    "text-halo-color": halo_color,
                    "text-halo-width": 1.2,
                },
            },
        ],
    }


@app.get("/tiles/{archive_name}.pmtiles", tags=["OpenAlbedo Sovereign Map"])
@app.head("/tiles/{archive_name}.pmtiles", include_in_schema=False)
def serve_sovereign_pmtiles(archive_name: str, request: Request):
    """Streaming HTTP 206 Partial Content Range Server for self-hosted OpenAlbedo .pmtiles vector maps."""
    safe_name = _sanitize_archive_name(archive_name)
    tile_file = SOVEREIGN_TILES_DIR / f"{safe_name}.pmtiles"
    if not tile_file.exists() or not tile_file.is_file():
        raise HTTPException(status_code=404, detail=f"Sovereign archive '{safe_name}.pmtiles' not found.")
    return _serve_byte_ranges(tile_file, request, "application/vnd.pmtiles")


@app.get("/tiles/{archive_name}.bin", tags=["OpenAlbedo Maps"])
@app.head("/tiles/{archive_name}.bin", include_in_schema=False)
def serve_road_network(archive_name: str, request: Request):
    """A region's road network file (openalbedo-roads-<slug>.bin) on this server, by byte range, for directions."""
    safe_name = _sanitize_archive_name(archive_name)
    road_file = SOVEREIGN_TILES_DIR / f"{safe_name}.bin"
    if not safe_name.startswith("openalbedo-roads-") or not road_file.is_file():
        raise HTTPException(status_code=404, detail=f"Road file '{safe_name}.bin' not found.")
    return _serve_byte_ranges(road_file, request, "application/octet-stream")


def _serve_byte_ranges(tile_file: Path, request: Request, content_type: str):
    """The whole file, or the byte range the request asks for (HTTP 206)."""
    file_size = tile_file.stat().st_size
    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": content_type,
        "Cache-Control": "public, max-age=86400",
        "Access-Control-Allow-Origin": "*",
    }

    if request.method == "HEAD":
        base_headers["Content-Length"] = str(file_size)
        return Response(status_code=200, headers=base_headers)

    range_header = request.headers.get("range")
    if range_header and range_header.lower().startswith("bytes="):
        if file_size == 0:
            raise HTTPException(status_code=416, detail="Cannot serve byte range on empty archive.")
        try:
            spec = range_header[6:].split(",")[0].strip()
            start_s, end_s = spec.split("-", 1)
            if not start_s and not end_s:
                raise ValueError("Empty range bounds")
            if not start_s:
                suffix_len = int(end_s)
                if suffix_len <= 0:
                    raise ValueError("Non-positive suffix range")
                start = max(0, file_size - suffix_len)
                end = file_size - 1
            else:
                start = int(start_s)
                end = int(end_s) if end_s else file_size - 1
                if start < 0 or start >= file_size or end < start:
                    raise ValueError("Out-of-range byte offsets")
                end = min(end, file_size - 1)
        except ValueError:
            raise HTTPException(status_code=416, detail="Invalid Range header.")

        length = end - start + 1
        base_headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        base_headers["Content-Length"] = str(length)

        def _stream_slice():
            with open(tile_file, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(_stream_slice(), status_code=206, headers=base_headers)

    base_headers["Content-Length"] = str(file_size)

    def _stream_full():
        with open(tile_file, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                yield chunk

    return StreamingResponse(_stream_full(), status_code=200, headers=base_headers)


@app.get("/api/v1/community/places", tags=["OpenAlbedo Community Map"])
def list_community_places(
    min_lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
    min_lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    max_lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
    max_lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
):
    """Returns GeoJSON FeatureCollection of dynamic community-mapped stores, colonies, and roofs."""
    return get_community_store().list_places(min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat)


@app.post("/api/v1/community/places", tags=["OpenAlbedo Community Map"])
def create_community_place(payload: CommunityPlaceCreate, request: Request):
    """Adds a new store, school, colony, or cool roof with anti-spam IP deduplication."""
    import hashlib
    # Honor X-Forwarded-For only when the deployment explicitly trusts proxies.
    client_ip = api_deps.get_client_ip(request)
    sub_hash = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()[:16]
    return get_community_store().add_place(
        name=payload.name,
        category=payload.category,
        lat=payload.lat,
        lon=payload.lon,
        roof_material=payload.roof_material,
        notes=payload.notes,
        submitter_id=sub_hash,
        ground_albedo_measured=payload.ground_albedo_measured,
        thermal_camera_temp_c=payload.thermal_camera_temp_c,
    )


# OpenStreetMap names come from Photon, a free service run by others. It can be slow or
# unreachable; a search must never wait on it for long. Each lookup runs in the background
# and its answer is kept, so the next letter typed (or the same search again) has it.
_PHOTON_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="photon")
_PHOTON_LOCK = threading.Lock()
_PHOTON_PENDING: Dict[Any, Any] = {}
_PHOTON_DOWN_UNTIL = 0.0
_PHOTON_SLOW_S = 5.0     # an empty answer this slow means Photon is not answering
_PHOTON_REST_S = 300.0   # then searches go on without it for five minutes


def _external_places(text: str, kwargs: Dict[str, Any], budget_s: float) -> Tuple[List[Dict[str, Any]], bool]:
    """(OpenStreetMap places from Photon, whether that answer is complete), within budget_s."""
    global _PHOTON_DOWN_UNTIL
    key = ("photon", _fold(text), kwargs.get("limit"), kwargs.get("commercial_fallback", True),
           None if kwargs.get("lat") is None else round(kwargs["lat"], 1),
           None if kwargs.get("lon") is None else round(kwargs["lon"], 1))
    cached = _cache_get(key)
    if cached is not None:
        return cached, True
    if time.monotonic() < _PHOTON_DOWN_UNTIL:
        return [], False

    def run() -> List[Dict[str, Any]]:
        global _PHOTON_DOWN_UNTIL
        started = time.monotonic()
        try:
            hits = get_osm_client().autocomplete_places(text, **kwargs)
        except Exception:
            hits = []
        took = time.monotonic() - started
        if hits or took < _PHOTON_SLOW_S:
            _cache_set(key, hits)
        else:
            _PHOTON_DOWN_UNTIL = time.monotonic() + _PHOTON_REST_S
            logger.warning("Photon did not answer in %.0f s; searching without it for %.0f s", took, _PHOTON_REST_S)
        with _PHOTON_LOCK:
            _PHOTON_PENDING.pop(key, None)
        return hits

    with _PHOTON_LOCK:
        fut = _PHOTON_PENDING.get(key)
        if fut is None:
            fut = _PHOTON_PENDING[key] = _PHOTON_POOL.submit(run)
    try:
        return fut.result(timeout=max(0.0, budget_s)), True
    except FuturesTimeoutError:
        return [], False


@app.get("/api/v1/explore/suggest", tags=["Global Explorer"])
def suggest_global_places(
    q: str,
    limit: int = Query(default=6, ge=1, le=50),
    lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
    commercial_fallback: bool = True,
):
    """Place suggestions from three sources at once: places people added to our map, our own
    gazetteer (every city in the world, every Indian village) and OpenStreetMap via Photon."""
    return _suggest(q, limit, lat, lon, commercial_fallback, budget_s=4.0)


def _suggest(q: str, limit: int, lat: Optional[float], lon: Optional[float], commercial_fallback: bool,
             budget_s: float) -> Dict[str, Any]:
    """The search behind both endpoints. Our own data answers in milliseconds; OpenStreetMap
    (Photon) is waited for at most budget_s in all."""
    if not q or len(q.strip()) < 2:
        return {"suggestions": []}
    clean_q = q.strip()
    deadline = time.monotonic() + budget_s
    key = ("suggest", _fold(clean_q), limit, None if lat is None else round(lat, 1),
           None if lon is None else round(lon, 1), commercial_fallback)
    cached = _cache_get(key)
    if cached is not None:
        return cached
    sub_limit = min(4, limit)
    kwargs: Dict[str, Any] = {"limit": min(10, max(limit, 6)), "keyword_fallback": False}
    if lat is not None and lon is not None:
        kwargs["lat"], kwargs["lon"] = lat, lon
    if not commercial_fallback:
        kwargs["commercial_fallback"] = False

    def local(text: str) -> List[Dict[str, Any]]:
        """Our own sources, all on this machine: a few milliseconds."""
        hits = get_community_store().search_places(text, limit=sub_limit)
        hits += get_geonames_store().search_localities(text, limit=max(sub_limit, 6))
        try:
            idx = get_places_index()
            found = idx.search(text, limit=max(sub_limit, 6), lat=lat, lon=lon)
            hits += found
            hits += _landmark_evidence(idx, found, lat, lon)
        except Exception:
            pass
        return hits

    def complete(hits: List[Dict[str, Any]], text: str) -> bool:
        words = _fold(text).replace(",", " ").split()
        return any(all(w in _fold(f"{h.get('name', '')} {h.get('display_name', '')}") for w in words) for h in hits)

    # "airport", "hospital near me": the nearest of that kind, not a place named so.
    if lat is not None and lon is not None:
        try:
            nearest = search_intent.nearest_of_kind(get_places_index(), clean_q, lat, lon, limit)
        except Exception:
            nearest = None
        if nearest:
            result = {"suggestions": nearest}
            _cache_set(key, result)
            return result

    local_hits = local(clean_q)
    ranked_local = _rank_suggestions(clean_q, local_hits, lat, lon)
    # "bhubaneswar railway station": the station named Bhubaneswar, from OpenStreetMap first.
    named: List[Dict[str, Any]] = []
    if lat is not None and lon is not None:
        try:
            named = search_intent.named_of_kind(get_places_index(), clean_q, lat, lon)
        except Exception:
            named = []
    if named:
        rest = [h for h in ranked_local if not any(
            abs(h["lat"] - n["lat"]) < 0.01 and abs(h["lon"] - n["lon"]) < 0.01 for n in named)]
        result = {"suggestions": (named[:1] + rest + named[1:])[:limit]}
        _cache_set(key, result)
        return result
    def strong(h: Dict[str, Any]) -> bool:
        """The name is exactly what was typed and it is a place people look for (a town,
        temple, college), not a shop or hotel. A longer name is not enough: "Lingaraj Temple
        Road railway station" is not the temple, so those still ask OpenStreetMap."""
        return _fold(h.get("name", "")) == _fold(clean_q) and _kind_weight(h) >= 2.0

    # Fast path: when our own data already has the place itself, answer now.
    if ranked_local and strong(ranked_local[0]):
        result = {"suggestions": ranked_local[:limit]}
        _cache_set(key, result)
        return result

    ext_hits, ext_done = _external_places(clean_q, kwargs, deadline - time.monotonic())
    hits = local_hits + ext_hits
    note = None
    if not complete(hits, clean_q):
        # Nothing has every word ("ITER SOA C block": the block is not mapped). Drop words
        # from the end until something does, and say the answer is the nearest we know.
        words = clean_q.split()
        while len(words) > 1:
            words = words[:-1]
            while len(words) > 1 and len(words[-1]) < 2:  # "c" in "C block" alone matches anything
                words = words[:-1]
            shorter = " ".join(words)
            more = local(shorter)
            if not complete(more, shorter):
                extra, done = _external_places(shorter, kwargs, deadline - time.monotonic())
                more += extra
                ext_done = ext_done and done
            if complete(more, shorter):
                hits, note = more, f"No exact match for \"{clean_q}\". Showing \"{shorter}\"."
                clean_q = shorter
                break
    result = {"suggestions": _rank_suggestions(clean_q, hits, lat, lon)[:limit]}
    if note:
        result["note"] = note
    if ext_done and (ext_hits or note):  # only keep complete answers
        _cache_set(key, result)
    return result


def _fold(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(c)).casefold().strip()


# How likely someone typing a name means this kind of place. Towns, landmarks and airports
# beat the bus depot, office or railway halt that happens to carry the same words.
_KIND_WEIGHT = {
    "place=city": 3.0, "place=town": 3.0, "place=municipality": 2.6, "place=borough": 2.4,
    "place=suburb": 2.2, "place=quarter": 2.0, "place=neighbourhood": 2.0, "place=village": 2.0,
    "place=island": 2.4, "place=state": 2.6, "place=country": 3.0, "boundary=administrative": 2.4,
    "aeroway=aerodrome": 2.6, "amenity=place_of_worship": 2.5, "amenity=university": 2.4,
    "amenity=hospital": 2.2, "amenity=college": 2.0, "amenity=school": 1.6,
    "tourism=attraction": 2.6, "tourism=museum": 2.4, "tourism=viewpoint": 2.0, "tourism=zoo": 2.2,
    "historic=monument": 2.4, "historic=castle": 2.4, "historic=memorial": 2.0, "man_made=tower": 2.3,
    "leisure=park": 2.0, "leisure=stadium": 2.2, "railway=station": 2.0, "building=train_station": 1.8,
    "natural=peak": 2.0, "waterway=river": 2.0, "natural=water": 1.8,
}
_GEONAMES_KIND = {
    "AIRP": 2.6, "TMPL": 2.5, "CH": 2.4, "MSQE": 2.4, "SHRN": 2.3, "MNMT": 2.4, "CSTL": 2.4, "MUS": 2.4,
    "UNIV": 2.4, "HSP": 2.2, "SCH": 1.6, "PRK": 2.0, "STDM": 2.2, "RSTN": 0.8, "RSTP": 0.6, "BUSTN": 0.6,
}
_LOW_KINDS = ("highway=", "railway=halt", "railway=stop", "railway=tram_stop", "highway=bus_stop", "landuse=",
              "office=", "shop=", "building=yes", "amenity=bus_station", "craft=")


def _kind_weight(h: Dict[str, Any]) -> float:
    if h.get("geonameid"):
        code = str(h.get("feature_code") or "")
        if code.startswith("PPL"):
            return 3.0 if code in ("PPLC", "PPLA") or (h.get("population") or 0) >= 15000 else 2.0
        if code.startswith("ADM"):
            return 2.0
        return _GEONAMES_KIND.get(code, 1.2)
    kind = str(h.get("kind") or "")
    if kind in _KIND_WEIGHT:
        return _KIND_WEIGHT[kind]
    if kind.startswith(_LOW_KINDS):
        return 0.5
    return 1.2 if kind else 1.5  # community places and other sources carry no kind


def _landmark_evidence(idx: Any, found: List[Dict[str, Any]], lat: Optional[float], lon: Optional[float]) -> List[Dict[str, Any]]:
    """Other records of the landmarks just found, to tell where each really is.

    "ITER SOA university" matches only the records with all three words; the records named
    "ITER" or "ITER , S.O.A University - I.E.T" are what show that one of them is 4 km off.
    They are found by the landmark's most distinctive word and used as evidence; the ranking
    still shows only what matches the search."""
    out: List[Dict[str, Any]] = []
    asked: set = set()
    for h in found:
        if len(asked) >= 2 or not place_resolution.is_landmark(h):
            continue
        words = sorted(place_resolution.core_words(h.get("name") or ""), key=len, reverse=True)
        if not words or words[0] in asked or len(words[0]) < 3:
            continue
        asked.add(words[0])
        out += idx.search(words[0], limit=20, lat=h.get("lat", lat), lon=h.get("lon", lon))
    return out


def _rank_suggestions(query: str, hits: List[Dict[str, Any]], lat: Optional[float], lon: Optional[float]) -> List[Dict[str, Any]]:
    """
    One ranked list from all sources. A score adds up how well the name matches what was
    typed, what kind of place it is, how many people live there and how near it is; ties keep
    the order the source gave. So "Lingaraj Temple" finds the temple, not the railway halt
    named after it, and "Paris" is the city, not a village whose old name contains it.
    """
    q = _fold(query)
    q_words = [w for w in q.replace(",", " ").split() if w]
    scored = []
    seen: set = set()
    # Records of the same landmark agree on where it is; one far from the rest is moved there.
    hits = place_resolution.resolve(hits)
    for order, h in enumerate(hits):
        try:
            h_lat, h_lon = float(h.get("lat")), float(h.get("lon"))
        except (TypeError, ValueError):
            continue
        display = str(h.get("display_name") or "")
        name = str(h.get("name") or display.split(",")[0]).strip().strip("​‌‍﻿")
        if not name or not any(ch.isalnum() for ch in name):
            continue
        n = _fold(name)
        if any(n == sn and abs(h_lat - sl) < 0.1 and abs(h_lon - so) < 0.1 for sn, sl, so in seen):
            continue
        seen.add((n, h_lat, h_lon))
        context = _fold(display)

        def name_match(n: str) -> float:
            if n == q:
                return 3.0
            if n.startswith(q) or f" {q}" in f" {n}":
                # Each extra word makes it less likely to be the place itself: "Lord Lingaraj
                # Temple" over "Lingaraj Temple Road railway station".
                extra = max(0, len(n.split()) - len(q_words))
                return max(1.5, 2.0 - 0.15 * extra) if n.startswith(q) else max(1.2, 1.8 - 0.15 * extra)
            if q in n or any(w.startswith(q) for w in n.split()):
                return 1.5
            return 0.0

        # Its other names count almost as much: "ITER" is the short name of the institute.
        match = max([name_match(n)] + [0.95 * name_match(_fold(a)) for a in h.get("alt_names") or []])
        if match > 0:
            pass
        elif q_words and all(w in context for w in q_words):
            match = 1.0  # "Mumbai airport" -> the airport, whose name lacks "Mumbai"
        elif h.get("geonameid") and not all(ord(c) < 0x250 for c in q):
            match = 2.5  # matched one of its names in another script (भुवनेश्वर, 東京)
        elif h.get("geonameid"):
            match = 0.5  # matched an old or nickname only: Warsaw is not what "Paris" means
        else:
            match = 0.0
        if " near " in f" {n} " and " near " not in f" {q} ":
            match = min(match, 0.5)  # "Stay near Lingaraj Temple" is a hotel, not the temple
        pop = float(h.get("population") or 0)
        near = 0.0
        size = math.log10(pop + 1) / 2.0
        if lat is not None and lon is not None:
            km = 111.0 * math.hypot(h_lat - lat, (h_lon - lon) * math.cos(math.radians(lat)))
            # What is close counts for a lot: "ite" near Bhubaneswar is ITER, not Iten in Kenya.
            # A big, exact match far away still wins ("Paris" from India is the city).
            near = 4.0 / (1.0 + km / 20.0)
            if km > 500 and pop < 300_000:
                size /= 2.0  # a small town far away is rarely what someone means
            far = 2.0 if km > 1000 and pop < 300_000 else 0.0  # "Patia" is the one here, not in Colombia
        else:
            far = 0.0
        score = 2.0 * match + _kind_weight(h) + size + near - far
        scored.append((score, -order, match, {**h, "name": name, "lat": h_lat, "lon": h_lon}))
    if any(t[2] > 0 for t in scored):  # never pad good answers with places that share no word
        scored = [t for t in scored if t[2] > 0]
    if any(t[2] >= 1.0 for t in scored):
        # A town that matched only an old or foreign name ("Uetersen" for "iter") is noise
        # once anything matches what was actually typed.
        scored = [t for t in scored if t[2] >= 1.0]
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    # One landmark, one result: the best-named of its records.
    out, entities = [], set()
    for t in scored:
        e = t[3].get("_entity")
        if e is not None:
            if e in entities:
                continue
            entities.add(e)
        out.append({k: v for k, v in t[3].items() if k != "_entity"})
    return out


@app.get("/api/v1/explore/climate", tags=["Global Explorer"])
def get_local_design_afternoon(
    lat: float = Query(..., ge=-85.0, le=85.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
):
    """Local design afternoons from 2021-2025 ERA5: the hottest and the most humid 2% of afternoons."""
    try:
        result = local_design_afternoon(lat, lon)
    except requests.RequestException as exc:
        logger.warning("climate lookup failed: %s", exc)
        raise HTTPException(status_code=502, detail="Local climate is not available right now. Typical heatwave values are used instead.")
    if result is None:
        raise HTTPException(status_code=404, detail="Not enough weather history for this place.")
    body = dict(result)
    if body.get("spell"):
        # The hour-by-hour series feeds the dose model on the server; clients get the summary.
        body["spell"] = {k: v for k, v in body["spell"].items() if k not in ("t", "rh", "ghi")}
    return JSONResponse(body, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/v1/explore/weather", tags=["Global Explorer"])
def get_live_location_weather(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
):
    """Fetches real-time air temperature, humidity, and solar irradiance for any point on Earth."""
    # Weather changes slowly; sharing results within ~1 km keeps the upstream free service
    # from being hammered by repeated map moves.
    key = ("weather", round(lat, 2), round(lon, 2))
    w = _cache_get(key)
    if w is None:
        w = get_osm_client().fetch_live_weather(lat=lat, lon=lon)
        if w is not None:
            _cache_set(key, w)
    if w is None:
        return {"t_amb": 32.0, "rh_amb": 55.0, "i_solar": 550.0, "source": "fallback"}
    return w


@app.get("/api/v1/explore/streetview", tags=["Global Explorer"])
def get_nearby_street_photo(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
):
    """Fetches open zero-key ground/street context imagery (Panoramax / Wikimedia Commons)."""
    return get_osm_client().fetch_nearby_street_photo(lat=lat, lon=lon)


@app.get(
    "/api/v1/explore/geocode",
    response_model=GlobalGeocodeResponse,
    tags=["Global Explorer"],
)
def geocode_global_city(
    q: str,
    lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
):
    """
    Geocodes any city, neighborhood, or landmark worldwide via OpenStreetMap Nominatim + Photon
    and returns coordinates plus an exploration bounding box.
    """
    if not q or not q.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Query parameter 'q' cannot be empty.",
        )

    clean_q = q.strip()
    comm_hits = get_community_store().search_places(clean_q, limit=1)
    if comm_hits:
        hit = comm_hits[0]
        d_lat = 0.0020
        d_lon = 0.0020 / max(0.2, math.cos(math.radians(hit["lat"])))
        return GlobalGeocodeResponse(
            query=clean_q,
            display_name=hit["display_name"],
            lat=hit["lat"],
            lon=hit["lon"],
            bbox=[
                round(hit["lon"] - d_lon, 6),
                round(hit["lat"] - d_lat, 6),
                round(hit["lon"] + d_lon, 6),
                round(hit["lat"] + d_lat, 6),
            ],
        )

    # Check OpenAlbedo self-hosted GeoNames FTS5 store for exact settlement/town/village names
    if "," not in clean_q:
        gn_hits = get_geonames_store().search_localities(clean_q, limit=1)
        if gn_hits and gn_hits[0]["name"].lower() == clean_q.lower():
            gh = gn_hits[0]
            d_lat = 0.0025
            d_lon = 0.0025 / max(0.2, math.cos(math.radians(gh["lat"])))
            return GlobalGeocodeResponse(
                query=clean_q,
                display_name=gh["display_name"],
                lat=gh["lat"],
                lon=gh["lon"],
                bbox=[
                    round(gh["lon"] - d_lon, 6),
                    round(gh["lat"] - d_lat, 6),
                    round(gh["lon"] + d_lon, 6),
                    round(gh["lat"] + d_lat, 6),
                ],
            )

    client = GlobalOSMClient()
    try:
        if lat is not None and lon is not None:
            loc = client.geocode_city(q.strip(), lat=lat, lon=lon)
        else:
            loc = client.geocode_city(q.strip())
    except Exception as exc:
        logger.warning("Place search upstream failure: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Place search is temporarily unavailable. Try again shortly.",
        )

    if loc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No location matched '{q}'.",
        )

    return GlobalGeocodeResponse(
        query=loc.query,
        display_name=loc.display_name,
        lat=loc.lat,
        lon=loc.lon,
        bbox=list(loc.bbox),
    )


ANON_MAX_BUILDINGS = 400


@app.post("/api/v1/explore/area", tags=["Global Explorer"])
def explore_global_area(request: GlobalExploreRequest, http_request: Request):
    """
    Live Global Mode: Zero-credential building footprint streaming for ANY bounding box
    on Earth (using local Bhubaneswar 232k Overture Parquet when in BMC, or global
    Overture Maps Azure Blob GeoParquet + OpenStreetMap Overpass fallback).
    Runs Tier 1-4 OpenAlbedo physics + CRIMS indoor wet-bulb simulation and returns GeoJSON.
    """
    if request.min_lon >= request.max_lon or request.min_lat >= request.max_lat:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid bounding box: require min_lon < max_lon and min_lat < max_lat.",
        )
    # Start the weather download now; it runs while outlines and imagery are fetched.
    _prefetch_weather(0.5 * (request.min_lat + request.max_lat), 0.5 * (request.min_lon + request.max_lon))
    # The open Explorer is a demo: guests get a neighbourhood-sized sample. Signed-in
    # users (Deep Explorer) get the full request.
    signed_in = api_deps.get_current_user_optional(http_request) is not None
    if not signed_in and request.max_buildings > ANON_MAX_BUILDINGS:
        request = request.model_copy(update={"max_buildings": ANON_MAX_BUILDINGS})

    # Cache results by the exact viewport. Rounding bbox coordinates (e.g. to
    # 4 decimals) lets adjacent viewports share the wrong GeoJSON.
    area_key = (
        "area",
        request.min_lon,
        request.min_lat,
        request.max_lon,
        request.max_lat,
        request.source,
        request.t_amb,
        request.rh_amb,
        request.i_solar,
        request.target_albedo,
        request.day_of_year,
        request.solar_hour,
        request.max_buildings,
        request.use_live_sentinel2,
    )
    cached_area = _cache_get(area_key)
    if cached_area is not None:
        return _with_access(cached_area, signed_in)

    footprints = []
    source_used = request.source

    # 1. Instant (<150ms) local query if viewport is inside our cached Bhubaneswar Overture Parquet
    in_bbsr = (
        request.min_lon >= BHUBANESWAR_BBOX[0] - 0.02
        and request.max_lon <= BHUBANESWAR_BBOX[2] + 0.02
        and request.min_lat >= BHUBANESWAR_BBOX[1] - 0.02
        and request.max_lat <= BHUBANESWAR_BBOX[3] + 0.02
    )
    if in_bbsr and request.source in {"auto", "overture"}:
        footprints = query_local_bhubaneswar_footprints(
            min_lon=request.min_lon,
            min_lat=request.min_lat,
            max_lon=request.max_lon,
            max_lat=request.max_lat,
            max_buildings=request.max_buildings,
        )
        if footprints:
            source_used = "overture_local_bhubaneswar"

    # 2. Persistent Global World Tile Engine (Google Open Buildings + Microsoft + OSM via Overture Azure)
    if not footprints and request.source in {"auto", "overture"}:
        try:
            footprints = get_or_build_world_tile_footprints(
                min_lon=request.min_lon,
                min_lat=request.min_lat,
                max_lon=request.max_lon,
                max_lat=request.max_lat,
                max_buildings=request.max_buildings,
            )
            if footprints:
                source_used = "openalbedo_world_tile"
        except Exception:
            footprints = []

    # 3. OpenStreetMap Overpass API (with automatic Overture fallback on timeout)
    if not footprints:
        client = GlobalOSMClient()
        try:
            footprints = client.fetch_buildings_in_bbox(
                min_lon=request.min_lon,
                min_lat=request.min_lat,
                max_lon=request.max_lon,
                max_lat=request.max_lat,
                max_buildings=request.max_buildings,
            )
            source_used = "osm_overpass"
        except Exception as exc:
            logger.warning("Building outlines upstream failure: %s", exc)
            if request.source == "osm":
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Building outlines could not be fetched for this area right now. Try again shortly.",
                )
            try:
                footprints = fetch_remote_overture_footprints(
                    min_lon=request.min_lon,
                    min_lat=request.min_lat,
                    max_lon=request.max_lon,
                    max_lat=request.max_lat,
                    max_buildings=min(300, request.max_buildings),
                )
                source_used = "overture_global_fallback"
            except Exception as ovt_exc:
                logger.warning("Overture fallback upstream failure: %s", ovt_exc)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Building outlines could not be fetched for this area right now. Try again shortly.",
                )

    if not footprints:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No mapped building footprints found in this viewport. Try zooming into an urban neighborhood.",
        )

    result = _evaluate_footprints_to_geojson(
        footprints=footprints,
        t_amb=request.t_amb,
        rh_amb=request.rh_amb,
        i_solar=request.i_solar,
        target_albedo=request.target_albedo,
        day_of_year=request.day_of_year,
        source_used=source_used,
        bbox=[request.min_lon, request.min_lat, request.max_lon, request.max_lat],
        use_live_sentinel2=request.use_live_sentinel2,
        solar_hour=request.solar_hour,
    )
    result.setdefault("meta", {})["max_buildings"] = request.max_buildings
    _add_heat_dose(result, [request.min_lon, request.min_lat, request.max_lon, request.max_lat], request.target_albedo,
                   t_amb=request.t_amb, rh_amb=request.rh_amb)
    _cache_set(area_key, result)
    _learn_from_area(result, [request.min_lon, request.min_lat, request.max_lon, request.max_lat], source_used)
    return _with_access(result, signed_in)


def _add_heat_dose(result: Dict[str, Any], bbox: List[float], target_albedo: float,
                   t_amb: Optional[float] = None, rh_amb: Optional[float] = None) -> None:
    """Every room number, day and night, from one model: the four-node heat network
    (core/heat_dose.py), calibrated to indoor loggers in real homes.

    The weather is the place's worst recorded spell (ERA5), moved so its hottest hour is the
    afternoon the user chose. Without a record (archive down, or values typed by hand) a
    spell is built from that afternoon. The steady afternoon balance computed earlier stays
    only if the network itself fails."""
    feats = result.get("features") or []
    if not feats:
        return
    props = [f["properties"] for f in feats]
    lat, lon = (bbox[1] + bbox[3]) / 2.0, (bbox[0] + bbox[2]) / 2.0
    recorded = None
    local = None
    try:
        local = local_design_afternoon(lat, lon, timeout=8.0)
        recorded = (local or {}).get("spell")
    except Exception as exc:  # weather archive slow or down
        logger.info("Recorded spell unavailable: %s", exc)
    if recorded and t_amb is not None and rh_amb is not None:
        spell = heat_dose.shift_spell(recorded, float(t_amb), float(rh_amb))
    elif recorded:
        spell = recorded
    else:
        spell = heat_dose.design_spell(float(t_amb if t_amb is not None else 41.5), float(rh_amb if rh_amb is not None else 55.0))
    clim = local if isinstance(local, dict) else {}
    cooling_days = float(clim.get("cooling_days_per_year") or 150.0)
    cooling_ghi = float(clim.get("cooling_days_mean_ghi") or 220.0)
    try:
        mats = [p.get("material", "") for p in props]
        svf = [p.get("svf", 1.0) for p in props]
        base_alb = [p.get("albedo_base", 0.3) for p in props]
        base = heat_dose.simulate(spell, base_alb, mats, svf)
        cool = heat_dose.simulate(spell, [p.get("albedo_cool", target_albedo) for p in props], mats, svf, coated=True)
        alt = alt_cool = None
        if any(p.get("alt_material") for p in props):
            alt_mats = [p.get("alt_material") or m for p, m in zip(props, mats)]
            alt = heat_dose.simulate(spell, base_alb, alt_mats, svf)
            alt_cool = heat_dose.simulate(spell, [p.get("albedo_cool", target_albedo) for p in props], alt_mats, svf, coated=True)
    except Exception as exc:  # numeric trouble: keep the afternoon results
        logger.warning("Heat network skipped: %s", exc)
        return
    r1 = lambda a, i: round(float(a[i]), 1)  # noqa: E731
    for i, p in enumerate(props):
        blocked = bool(p.get("is_canyon_gated") or p.get("is_paint_blocked"))
        src = base if blocked else cool
        p["t_in_base"] = r1(base["t_peak"], i)
        p["t_in_cool"] = r1(src["t_peak"], i)
        p["t_wb_base"] = r1(base["wb_peak"], i)
        p["t_wb_cool"] = r1(src["wb_peak"], i)
        p["relief_t_in"] = round(max(0.0, p["t_in_base"] - p["t_in_cool"]), 1)
        p["relief_t_wb"] = round(max(0.0, p["t_wb_base"] - p["t_wb_cool"]), 1)
        p["exceedance_base"] = p["t_wb_base"] > 32.0
        p["exceedance_cool"] = p["t_wb_cool"] > 32.0
        std = calculate_international_thermal_standards(t_in_c=float(base["t_air_peak"][i]), rh_in_pct=float(base["rh_at_peak"][i]))
        p["ashrae_compliance_status"] = std.ashrae_compliance_status
        p["iso_7243_risk_category"] = std.iso_7243_risk_category
        p["dose_base"] = r1(base["dose"], i)
        p["dose_cool"] = r1(src["dose"], i)
        p["hours_wb32_base"] = r1(base["hours_wb32"], i)
        p["hours_wb32_cool"] = r1(src["hours_wb32"], i)
        p["t_night_min_base"] = r1(base["t_night_min"], i)
        p["t_night_min_cool"] = r1(src["t_night_min"], i)
        if alt is not None and p.get("alt_material"):
            p["t_in_base_alt"] = r1(alt["t_peak"], i)
            p["t_wb_base_alt"] = r1(alt["wb_peak"], i)
            p["t_in_cool_alt"] = r1((alt if blocked else alt_cool)["t_peak"], i)
            p["t_wb_cool_alt"] = r1((alt if blocked else alt_cool)["wb_peak"], i)
            p["dose_base_alt"] = r1(alt["dose"], i)
            p["t_night_min_base_alt"] = r1(alt["t_night_min"], i)
        # Roof surface and heat to the street: the outer node matched Landsat surface
        # temperature (research_notes/RESEARCH_PROGRAMME.md, project 1).
        area = float(p.get("area_m2") or 0.0)
        p["t_roof_base"] = r1(base["t_roof_peak"], i)
        p["t_roof_cool"] = r1(src["t_roof_peak"], i)
        p["air_heat_base_kw"] = round(float(base["heat_to_air_peak"][i]) * area / 1000.0, 1)
        p["air_heat_cool_kw"] = round(float(src["heat_to_air_peak"][i]) * area / 1000.0, 1)
        # Cost and return from the same room model and this place's own weather.
        build = heat_dose.BUILDS.get(mats[i], heat_dose.DEFAULT_BUILD)
        econ = cool_roof_economics(
            roof_area_m2=area, delta_albedo=0.0 if blocked else float(p.get("albedo_cool", target_albedo)) - float(base_alb[i]),
            room_relief_c=p["relief_t_in"], k_roof=build.k_roof, eps_under=build.eps_under,
            cooling_days=cooling_days, mean_ghi_w_m2=cooling_ghi,
        )
        p.update(econ)
        p["carbon_credits_tco2e"] = econ["co2_t_if_ac"]
    meta = result.setdefault("meta", {})
    meta["economics"] = {
        "cooling_days_per_year": cooling_days, "mean_sunshine_w_m2": cooling_ghi,
        "basis": "Heat the coating keeps out of a room held cool, on this place's days at or above 30 °C, "
                 f"air conditioner COP {AC_COP:g} run {AC_HOURS_PER_DAY:g} h a day; coating ${COATING_USD_PER_M2:g}/m²; grid 0.71 kg CO2/kWh. "
                 "Savings, CO2 and payback apply only to homes that run an air conditioner.",
    }
    meta["air_heat_base_kw"] = round(sum(p["air_heat_base_kw"] for p in props), 1)
    meta["air_heat_cool_kw"] = round(sum(p["air_heat_cool_kw"] for p in props), 1)
    meta["roof_model"] = "four-node day-and-night network, calibrated to indoor loggers"
    meta["room_temperature"] = "operative (air and surfaces), peak over the spell"
    meta["heat_spell"] = {
        "start": spell.get("start"), "days": spell.get("days"),
        "mean_peak_wet_bulb": spell.get("mean_peak_wet_bulb"),
        "source": "recorded" if recorded else "built from the chosen afternoon",
        "dose_base": round(sum(p["dose_base"] for p in props), 0),
        "dose_cool": round(sum(p["dose_cool"] for p in props), 0),
    }


def _learning_enabled() -> bool:
    return os.environ.get("OPENALBEDO_LEARNING", "1").lower() not in ("0", "false", "no")


def _learn_from_area(result: Dict[str, Any], bbox: List[float], source_used: str) -> None:
    """Feed the world albedo map: each analysed area adds its roof estimates and one demand
    count. Non-personal, queued in the background, never blocks or fails the response."""
    if not _learning_enabled():
        return
    try:
        get_learning_store().record_area(bbox, result.get("features") or [], source_used)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("learning record skipped: %s", exc)


class RoofReportRequest(BaseModel):
    lon: float = Field(..., ge=-180.0, le=180.0)
    lat: float = Field(..., ge=-90.0, le=90.0)
    reported_material: str = Field(..., max_length=40)
    model_material: str = Field(default="", max_length=40)
    model_albedo: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    note: str = Field(default="", max_length=280)


@app.post("/api/v1/feedback/roof", tags=["Global Explorer"])
def report_roof(payload: RoofReportRequest, http_request: Request):
    """Someone who knows a roof tells us what it really is. Reviewed before it trains anything."""
    if not _learning_enabled():
        raise HTTPException(status_code=503, detail="Roof reports are turned off on this server.")
    user = api_deps.get_current_user_optional(http_request)
    try:
        rid = get_learning_store().add_roof_report(
            lon=payload.lon, lat=payload.lat, reported_material=payload.reported_material,
            model_material=payload.model_material, model_albedo=payload.model_albedo,
            note=payload.note, user_id=user.user_id if user else "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"status": "received", "report_id": rid}


class MapReportRequest(BaseModel):
    lon: float = Field(..., ge=-180.0, le=180.0)
    lat: float = Field(..., ge=-90.0, le=90.0)
    kind: str = Field(..., max_length=40)
    name: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=280)


class ContributorProfileRequest(BaseModel):
    public_name: Optional[str] = Field(default=None, min_length=2, max_length=40)


_PUBLIC_NAME_RE = re.compile(r"^[\w .'-]{2,40}$", re.UNICODE)


@app.post("/api/v1/contribute/map-report", tags=["Contribute"])
def contribute_map_report(payload: MapReportRequest, http_request: Request):
    """Report a missing road, building or place, or a wrong name. Reviewed before it changes the map."""
    if not _learning_enabled():
        raise HTTPException(status_code=503, detail="Map reports are turned off on this server.")
    user = api_deps.get_current_user_optional(http_request)
    try:
        rid = get_learning_store().add_map_report(
            lon=payload.lon, lat=payload.lat, kind=payload.kind, name=payload.name, note=payload.note,
            user_id=user.user_id if user else "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"status": "received", "report_id": rid, "points_awarded": 1 if user else 0}


@app.get("/api/v1/contribute/leaderboard", tags=["Contribute"])
def contribute_leaderboard():
    """Top contributors who chose to show their name, and community totals."""
    store = get_learning_store()
    return JSONResponse({"leaders": store.leaderboard(), "totals": store.stats()},
                        headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/v1/contribute/me", tags=["Contribute"])
def contribute_me(user: AuthenticatedUser = Depends(api_deps.require_authenticated_user)):
    return get_learning_store().contributor(user.user_id)


@app.post("/api/v1/contribute/me", tags=["Contribute"])
def contribute_set_name(payload: ContributorProfileRequest,
                        user: AuthenticatedUser = Depends(api_deps.require_authenticated_user)):
    """Choose the name shown on the leaderboard, or send null to stay hidden."""
    name = (payload.public_name or "").strip() or None
    if name is not None and not _PUBLIC_NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="Use letters, numbers, spaces, dots, dashes or apostrophes.")
    get_learning_store().set_public_name(user.user_id, name)
    return get_learning_store().contributor(user.user_id)


def _with_access(result: Dict[str, Any], signed_in: bool) -> Dict[str, Any]:
    meta = dict(result.get("meta", {}))
    meta["access"] = "account" if signed_in else "public"
    meta["capped"] = meta.get("buildings_count", 0) >= meta.get("max_buildings", 1 << 30)
    return {**result, "meta": meta}


def _evaluate_footprints_to_geojson(
    footprints: List[OSMBuildingFootprint],
    t_amb: float,
    rh_amb: float,
    i_solar: float,
    target_albedo: float,
    day_of_year: int,
    source_used: str,
    bbox: List[float],
    use_live_sentinel2: bool = True,
    solar_hour: float = 14.0,
) -> Dict[str, Any]:
    """Fast vectorized physics evaluation loop converting building footprints into 3D GeoJSON."""
    spatial_cache = get_spatial_cache()
    basemap_streamer = ESRIBasemapStreamer()

    # 1. Pre-filter valid parcels >= 10 m2 and reuse roofs read in the last 10 minutes
    parsed_parcels = []
    uncached_indices = []

    for b in footprints:
        area_m2 = compute_polygon_area_m2(b.polygon)
        if area_m2 < 10.0:
            continue
        c = b.polygon.centroid
        b_cache_key = f"{b.building_id}:{round(c.x, 5)}:{round(c.y, 5)}:{int(bool(use_live_sentinel2))}"
        cached_obs = spatial_cache.get("roof_reading_v2", b_cache_key)
        idx_p = len(parsed_parcels)
        parsed_parcels.append({
            "b": b,
            "area_m2": area_m2,
            "cx": c.x,
            "cy": c.y,
            "cache_key": b_cache_key,
            "cached_obs": cached_obs,
        })
        if cached_obs is None:
            uncached_indices.append(idx_p)

    if not parsed_parcels:
        return {
            "type": "FeatureCollection",
            "name": "OpenAlbedo_Global_Viewport",
            "features": [],
            "meta": {
                "buildings_count": 0,
                "source": source_used,
                "bbox": bbox,
                "sentinel2_live": False,
                "sentinel2_scene": None,
                "sentinel2_date": None,
                "sentinel2_cloud_percent": None,
                "calibration": {"method": "none", "scenes": []},
            },
        }

    _apply_reported_roofs(parsed_parcels, bbox)

    # 2. Batch calibration: ESRI tiles touching each roof + a CARE Sentinel-2 anchor
    #    over the area, fetched concurrently, then SH-CC once per tile.
    anchor = None
    readings: Dict[int, Tuple[Optional[float], Dict[str, Any]]] = {}
    if uncached_indices:
        unc_polys = [parsed_parcels[i]["b"].polygon for i in uncached_indices]
        unc_areas = [parsed_parcels[i]["area_m2"] for i in uncached_indices]
        tile_map: Dict[Any, Any] = {}
        pool = ThreadPoolExecutor(max_workers=2)
        try:
            anchor_future = pool.submit(_cached_care_anchor, bbox) if (use_live_sentinel2 and bbox) else None
            tile_future = (
                pool.submit(batch_cal.fetch_tiles, basemap_streamer, batch_cal.tile_keys_for_polygons(unc_polys))
                if anchor_future is not None
                else None
            )
            if anchor_future is not None:
                try:
                    anchor = anchor_future.result(timeout=SENTINEL2_ANCHOR_BUDGET_S)
                except Exception:
                    anchor = None
                if anchor is not None:
                    _warm_neighbour_anchors(bbox)
            if tile_future is not None and anchor is not None:
                try:
                    tile_map = tile_future.result(timeout=10.0) or {}
                except Exception:
                    tile_map = {}
        finally:
            pool.shutdown(wait=False)
        if anchor is not None:
            for u_pos, (alb, stats) in enumerate(batch_cal.calibrate_roofs(unc_polys, unc_areas, tile_map, anchor)):
                readings[uncached_indices[u_pos]] = (alb, stats)

    # Sun position for the heat model (afternoon) and, separately, for the
    # Sentinel-2 overpass (about 10:30 local), used only for glint removal.
    mean_lat = sum(p["cy"] for p in parsed_parcels) / float(len(parsed_parcels))
    zenith_deg, _, solar_vec = compute_solar_position(
        latitude_deg=mean_lat,
        day_of_year=day_of_year,
        solar_hour=solar_hour,
    )
    cos_theta_z = max(0.15, math.cos(math.radians(zenith_deg)))
    s2_doy = day_of_year
    if anchor is not None and anchor.scenes:
        try:
            s2_doy = datetime.fromisoformat(anchor.scenes[0]["datetime"].replace("Z", "+00:00")).timetuple().tm_yday
        except Exception:
            pass
    _, _, s2_solar_vec = compute_solar_position(latitude_deg=mean_lat, day_of_year=s2_doy, solar_hour=10.5)
    view_vec = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    normal_vec = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    n = len(parsed_parcels)
    base_albedos = np.empty(n, dtype=np.float64)
    cool_albedos = np.empty(n, dtype=np.float64)
    u_mats = np.empty(n, dtype=np.float64)
    svfs = np.empty(n, dtype=np.float64)
    a_roofs = np.full(n, 20.0, dtype=np.float64)
    heights = np.full(n, 2.6, dtype=np.float64)
    achs = np.full(n, 3.0, dtype=np.float64)
    alb_sources: List[str] = []
    roof_readings: List[Dict[str, Any]] = []
    policies = []
    # Street widths measured from the outlines (was a fixed guess per building type).
    try:
        gaps = measure_street_gaps([p["b"].polygon for p in parsed_parcels])
        for p, g in zip(parsed_parcels, gaps):
            p["b"] = p["b"]._replace(street_width_m=float(g))
    except Exception as exc:
        logger.info("Street widths not measured: %s", exc)
    # Facing-building heights for the roof sky view factor (gate + longwave loss).
    neighbour_heights = estimate_neighbour_heights(
        [p["cx"] for p in parsed_parcels],
        [p["cy"] for p in parsed_parcels],
        [p["b"].height_m for p in parsed_parcels],
        [p["b"].street_width_m for p in parsed_parcels],
        [p["area_m2"] for p in parsed_parcels],
    )
    anchor_scenes = anchor.scene_count if anchor is not None else 0
    s2_points = None
    if anchor is not None:
        s2_points = anchor.sample(
            np.array([p["cx"] for p in parsed_parcels]), np.array([p["cy"] for p in parsed_parcels])
        )

    for i, item in enumerate(parsed_parcels):
        b = item["b"]
        prior = MATERIAL_PRIORS[b.inferred_material]

        if item["cached_obs"] is not None:
            reading = dict(item["cached_obs"])
        else:
            tags = b.tags or {}
            material_tagged = bool(tags.get("roof_material") or tags.get("roof:material"))
            height_known = bool(
                tags.get("height_known") or tags.get("height") or tags.get("building:levels")
            )
            cal_alb, stats = readings.get(i, (None, {}))
            s2_val = float(s2_points[i]) if s2_points is not None and np.isfinite(s2_points[i]) else None
            if cal_alb is not None:
                obs_albedo, alb_source = cal_alb, batch_cal.SOURCE_CALIBRATED
            elif s2_val is not None:
                obs_albedo, alb_source = float(np.clip(s2_val, 0.05, 0.9)), batch_cal.SOURCE_S2_ONLY
            else:
                # Linearised imagery alone is relative brightness, not albedo, so with
                # no Sentinel-2 anchor the roof keeps its material value.
                obs_albedo = float(b.estimated_albedo)
                alb_source = batch_cal.SOURCE_PRIOR_TAGGED if material_tagged else batch_cal.SOURCE_PRIOR
            score, reasons = batch_cal.score_confidence(
                alb_source,
                core_pixels=int(stats.get("core_pixels", 0) or 0),
                shadow_fraction=stats.get("shadow_fraction"),
                spread=stats.get("spread"),
                erosion_m=stats.get("erosion_m"),
                anchor_scenes=anchor_scenes,
                height_known=height_known,
                material_tagged=material_tagged,
            )
            reading = {
                "albedo": float(obs_albedo),
                "source": alb_source,
                "confidence": round(score, 2),
                "confidence_label": batch_cal.confidence_label(score),
                "reasons": reasons,
                "shadow_fraction": stats.get("shadow_fraction"),
                "core_pixels": int(stats.get("core_pixels", 0) or 0),
            }
            spatial_cache.set("roof_reading_v2", item["cache_key"], reading, ttl_seconds=600.0)

        obs_albedo = reading["albedo"]
        alb_source = reading["source"]
        safe_obs = max(0.0, min(1.0, float(obs_albedo)))
        # Glint is removed only from satellite readings, using the Sentinel-2
        # overpass geometry they were calibrated to. Material values need none.
        satellite_read = alb_source in (batch_cal.SOURCE_CALIBRATED, batch_cal.SOURCE_S2_ONLY)
        if prior.is_specular and satellite_read:
            glint_res = invert_specular_glint(
                observed_intensity=safe_obs,
                alpha_base=safe_obs,
                normal=normal_vec,
                solar_vector=s2_solar_vec,
                view_vector=view_vec,
                roughness_m=prior.roughness_m,
                ks=prior.ks,
                refractive_index_n=prior.refractive_index_n,
            )
            surface_albedo = glint_res.alpha_surface
        else:
            surface_albedo = safe_obs

        policy = screen_municipal_intervention(
            building_id=b.building_id,
            material=b.inferred_material,
            building_height_m=b.height_m,
            street_width_m=b.street_width_m,
            current_albedo=surface_albedo,
            neighbour_height_m=float(neighbour_heights[i]),
        )
        t_alb = surface_albedo if policy.is_paint_blocked else max(surface_albedo, float(target_albedo))

        base_albedos[i] = surface_albedo
        cool_albedos[i] = t_alb
        u_mats[i] = prior.u_mat
        svfs[i] = policy.svf
        alb_sources.append(alb_source)
        roof_readings.append(reading)
        policies.append(policy)

    # 4. Vectorized CRIMS simulation across all N buildings in <1ms via CudaAccelerator
    acc = get_cuda_accelerator()
    base_res = acc.batch_crims(
        base_albedos, u_mats, svfs, a_roofs, heights, achs,
        t_amb=t_amb, rh_amb=rh_amb, i_solar=i_solar, cos_theta_z=cos_theta_z,
    )
    cool_res = acc.batch_crims(
        cool_albedos, u_mats, svfs, a_roofs, heights, achs,
        t_amb=t_amb, rh_amb=rh_amb, i_solar=i_solar, cos_theta_z=cos_theta_z,
    )

    # Where the map does not record the roof material, the concrete default is a guess. Run
    # those roofs once more as metal sheet, the other common roof here, so every answer
    # can show the range the guess hides (research_notes/RESEARCH_PROGRAMME.md, project 15).
    tagged = [bool((it["b"].tags or {}).get("roof_material") or (it["b"].tags or {}).get("roof:material"))
              for it in parsed_parcels]
    assumed = np.array([(not tagged[i]) and it["b"].inferred_material == RooftopMaterial.REINFORCED_CONCRETE
                        for i, it in enumerate(parsed_parcels)], dtype=bool)
    alt_base = alt_cool = None
    if assumed.any():
        u_alt = np.where(assumed, MATERIAL_PRIORS[RooftopMaterial.CORRUGATED_METAL].u_mat, u_mats)
        alt_base = acc.batch_crims(base_albedos, u_alt, svfs, a_roofs, heights, achs,
                                   t_amb=t_amb, rh_amb=rh_amb, i_solar=i_solar, cos_theta_z=cos_theta_z)
        alt_cool = acc.batch_crims(cool_albedos, u_alt, svfs, a_roofs, heights, achs,
                                   t_amb=t_amb, rh_amb=rh_amb, i_solar=i_solar, cos_theta_z=cos_theta_z)

    features = []
    for i, item in enumerate(parsed_parcels):
        b = item["b"]
        area_m2 = item["area_m2"]
        policy = policies[i]
        prior = MATERIAL_PRIORS[b.inferred_material]

        t_in_base = float(base_res["t_in"][i])
        rh_in_base = float(base_res["rh_in"][i])
        t_wb_base = float(base_res["t_wb_in"][i])
        delta_wb_base = float(base_res["delta_t_wb_in"][i])
        t_in_cool = float(cool_res["t_in"][i])
        t_wb_cool = float(cool_res["t_wb_in"][i])
        relief_wb = max(0.0, t_wb_base - t_wb_cool)
        out_base = roof_outdoor_heat(float(base_albedos[i]), i_solar, cos_theta_z, t_amb, svf=policy.svf)
        out_cool = roof_outdoor_heat(float(cool_albedos[i]), i_solar, cos_theta_z, t_amb, svf=policy.svf)
        eff_cool_area = max(0.0, area_m2 * (float(cool_albedos[i]) - float(base_albedos[i])))

        roi = calculate_carbon_and_economic_roi(
            roof_area_m2=area_m2,
            baseline_albedo=float(base_albedos[i]),
            target_albedo=float(cool_albedos[i]),
            wet_bulb_relief_c=relief_wb,
        )
        std = calculate_international_thermal_standards(t_in_c=t_in_base, rh_in_pct=rh_in_base)

        features.append(
            {
                "type": "Feature",
                "id": b.building_id,
                "geometry": mapping(b.polygon),
                "properties": {
                    "building_id": b.building_id,
                    "name": b.name,
                    "typology": b.typology,
                    "scenario": b.scenario,
                    "material": b.inferred_material.value,
                    "material_tagged": tagged[i],
                    "u_mat": round(prior.u_mat, 2),
                    "height_m": round(b.height_m, 1),
                    "street_width_m": round(b.street_width_m, 1),
                    "svf": round(policy.svf, 3),
                    "is_canyon_gated": policy.is_canyon_trap,
                    "is_paint_blocked": policy.is_paint_blocked,
                    "area_m2": round(area_m2, 1),
                    "effective_cool_area_m2": round(eff_cool_area, 1),
                    "cos_theta_z": round(cos_theta_z, 3),
                    "albedo_base": round(float(base_albedos[i]), 3),
                    "albedo_cool": round(float(cool_albedos[i]), 3),
                    "albedo_source": alb_sources[i],
                    "confidence": roof_readings[i]["confidence"],
                    "confidence_label": roof_readings[i]["confidence_label"],
                    "confidence_reasons": roof_readings[i]["reasons"],
                    "shadow_fraction": roof_readings[i].get("shadow_fraction"),
                    "core_pixels": roof_readings[i].get("core_pixels", 0),
                    "t_in_base": round(t_in_base, 1),
                    "t_wb_base": round(t_wb_base, 1),
                    "delta_wb_in_base": round(delta_wb_base, 1),
                    "t_in_cool": round(t_in_cool, 1),
                    "t_wb_cool": round(t_wb_cool, 1),
                    "relief_t_in": round(max(0.0, t_in_base - t_in_cool), 1),
                    "relief_t_wb": round(relief_wb, 1),
                    "t_roof_base": round(out_base.t_surface, 1),
                    "t_roof_cool": round(out_cool.t_surface, 1),
                    "air_heat_base_kw": round(out_base.heat_to_air * area_m2 / 1000.0, 1),
                    "air_heat_cool_kw": round(out_cool.heat_to_air * area_m2 / 1000.0, 1),
                    "exceedance_base": t_wb_base > 32.0,
                    "exceedance_cool": t_wb_cool > 32.0,
                    "annual_savings_usd": roi.annual_electricity_cost_saved_usd,
                    "carbon_credits_tco2e": roi.annual_carbon_offset_tco2e,
                    "payback_years": roi.payback_period_years,
                    "ashrae_compliance_status": std.ashrae_compliance_status,
                    "iso_7243_risk_category": std.iso_7243_risk_category,
                    "action_type": policy.policy_action,
                    "recommended_intervention": policy.approved_coating,
                    "action_rationale": policy.rationale,
                },
            }
        )
        if alt_base is not None and assumed[i]:
            features[-1]["properties"].update({
                "alt_material": RooftopMaterial.CORRUGATED_METAL.value,
                "t_in_base_alt": round(float(alt_base["t_in"][i]), 1),
                "t_wb_base_alt": round(float(alt_base["t_wb_in"][i]), 1),
                "t_in_cool_alt": round(float(alt_cool["t_in"][i]), 1),
                "t_wb_cool_alt": round(float(alt_cool["t_wb_in"][i]), 1),
            })

    return {
        "type": "FeatureCollection",
        "name": "OpenAlbedo_Global_Viewport",
        "features": features,
        "meta": {
            "buildings_count": len(features),
            "air_heat_base_kw": round(sum(f["properties"]["air_heat_base_kw"] for f in features), 1),
            "air_heat_cool_kw": round(sum(f["properties"]["air_heat_cool_kw"] for f in features), 1),
            "source": source_used,
            "bbox": bbox,
            "sentinel2_live": anchor is not None,
            "sentinel2_scene": anchor.scenes[0]["scene_id"] if anchor is not None else None,
            "sentinel2_date": anchor.scenes[0]["datetime"] if anchor is not None else None,
            "sentinel2_cloud_percent": anchor.scenes[0]["cloud_cover_percent"] if anchor is not None else None,
            "calibration": _calibration_summary(anchor, roof_readings, bool(uncached_indices)),
        },
    }


SENTINEL2_ANCHOR_BUDGET_S = float(os.environ.get("OPENALBEDO_S2_BUDGET_S", "20"))
_ANCHOR_CACHE: Dict[Tuple[float, ...], Tuple[float, Any]] = {}
_ANCHOR_LOCK = threading.Lock()


_REPORTED_TO_MATERIAL = {
    "metal": RooftopMaterial.CORRUGATED_METAL, "concrete": RooftopMaterial.REINFORCED_CONCRETE,
    "clay_tile": RooftopMaterial.CLAY_TILE, "white_coated": RooftopMaterial.COOL_MEMBRANE,
    "solar_panels": RooftopMaterial.SOLAR_PV_ARRAY, "green_roof": RooftopMaterial.GREEN_ROOF,
}


def _apply_reported_roofs(parsed_parcels: List[Dict[str, Any]], bbox: Optional[List[float]]) -> int:
    """Accepted roof reports replace the assumed roof type of the building they fall on, and
    count as tagged: the answer for that roof is no longer a guess."""
    if not parsed_parcels or not bbox:
        return 0
    try:
        reports = get_learning_store().approved_roofs_in(*[float(v) for v in bbox])
    except Exception:
        return 0
    if not reports:
        return 0
    from shapely.geometry import Point
    from shapely.strtree import STRtree

    polys = [p["b"].polygon for p in parsed_parcels]
    tree = STRtree(polys)
    applied = 0
    for r in reports:
        mat = _REPORTED_TO_MATERIAL.get(str(r.get("reported_material")))
        if mat is None:
            continue
        pt = Point(float(r["lon"]), float(r["lat"]))
        for i in tree.query(pt, predicate="intersects"):
            b = parsed_parcels[int(i)]["b"]
            tags = dict(b.tags or {})
            tags["roof_material"] = r["reported_material"]
            tags["roof_material_source"] = "accepted report"
            parsed_parcels[int(i)]["b"] = b._replace(inferred_material=mat, tags=tags)
            applied += 1
    return applied



def _prefetch_weather(lat: float, lon: float) -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return

    def run():
        try:
            local_design_afternoon(lat, lon, timeout=8.0)
        except Exception:
            pass  # the analysis fetches it again, or falls back to a design day
    threading.Thread(target=run, daemon=True).start()


_ANCHOR_CELL_DEG = 0.02
_ANCHOR_WARMER = ThreadPoolExecutor(max_workers=1)  # one quiet download at a time
_ANCHOR_WARMING: set = set()


def _warm_neighbour_anchors(bbox: List[float]) -> None:
    """After an analysis, fetch the anchors of the cells around it in the background: the
    next area someone pans to is usually next door, and then its anchor is already here."""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("OPENALBEDO_NO_PREFETCH"):
        return
    cell = _ANCHOR_CELL_DEG
    x0, y0 = math.floor(float(bbox[0]) / cell), math.floor(float(bbox[1]) / cell)
    x1, y1 = math.ceil(float(bbox[2]) / cell), math.ceil(float(bbox[3]) / cell)
    for i in range(x0 - 1, x1 + 1):
        for j in range(y0 - 1, y1 + 1):
            if x0 <= i < x1 and y0 <= j < y1:
                continue
            key = (i, j)
            if key in _ANCHOR_WARMING or len(_ANCHOR_WARMING) > 500:
                continue
            _ANCHOR_WARMING.add(key)
            _ANCHOR_WARMER.submit(_quiet_anchor, [i * cell + 1e-6, j * cell + 1e-6, (i + 1) * cell - 1e-6, (j + 1) * cell - 1e-6])


def _quiet_anchor(b: List[float]) -> None:
    try:
        _cached_care_anchor(b)
    except Exception:
        pass
_ANCHOR_DIR = Path(__file__).resolve().parents[2] / "data" / "cache" / "anchors"


def _cached_care_anchor(bbox: List[float]):
    """Sentinel-2 CARE anchor for a bbox, cached for an hour (scenes change every ~5 days)."""
    # One anchor per fixed grid cell (about 4 km), not per view: panning around a city reuses
    # it, and it is kept on disk for three days (Sentinel-2 passes every five).
    cell = _ANCHOR_CELL_DEG
    snapped = [math.floor(float(bbox[0]) / cell) * cell, math.floor(float(bbox[1]) / cell) * cell,
               math.ceil(float(bbox[2]) / cell) * cell, math.ceil(float(bbox[3]) / cell) * cell]
    key = tuple(round(v, 4) for v in snapped)
    now = time.time()
    with _ANCHOR_LOCK:
        hit = _ANCHOR_CACHE.get(key)
        # Keep a good anchor for an hour; retry a failed one after two minutes.
        if hit is not None and now - hit[0] < (3600.0 if hit[1] is not None else 120.0):
            return hit[1]
    disk = _ANCHOR_DIR / ("anchor_" + "_".join(f"{v:.4f}" for v in key) + ".pkl")
    anchor = None
    try:
        if disk.exists() and now - disk.stat().st_mtime < 3 * 86400:
            import pickle

            with disk.open("rb") as fh:
                anchor = pickle.load(fh)
    except Exception:
        anchor = None
    if anchor is None:
        anchor = batch_cal.build_care_anchor(snapped)
        if anchor is not None:
            try:
                import pickle

                _ANCHOR_DIR.mkdir(parents=True, exist_ok=True)
                tmp = disk.with_suffix(".tmp")
                with tmp.open("wb") as fh:
                    pickle.dump(anchor, fh)
                tmp.replace(disk)
            except Exception as exc:
                logger.info("Anchor not saved: %s", exc)
    with _ANCHOR_LOCK:
        if len(_ANCHOR_CACHE) > 64:
            _ANCHOR_CACHE.pop(next(iter(_ANCHOR_CACHE)), None)
        _ANCHOR_CACHE[key] = (now, anchor)
    return anchor


def _calibration_summary(anchor, readings: List[Dict[str, Any]], fresh: bool) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    labels = {"high": 0, "medium": 0, "low": 0}
    for r in readings:
        counts[r["source"]] = counts.get(r["source"], 0) + 1
        labels[r.get("confidence_label", "low")] = labels.get(r.get("confidence_label", "low"), 0) + 1
    return {
        "method": "SH-CC (ESRI 30 cm + Sentinel-2 CARE)" if anchor is not None else ("material values" if fresh else "cached"),
        "scenes": anchor.scenes if anchor is not None else [],
        "by_source": counts,
        "confidence": labels,
    }


@app.post("/api/v1/explore/vector-batch", tags=["Global Explorer"])
def explore_vector_batch(request: VectorBatchExploreRequest):
    """
    Instant zero-wait global simulation endpoint: evaluates building footprints rendered
    directly from OpenFreeMap global vector tiles anywhere on Earth (any town or village).
    """
    footprints: List[OSMBuildingFootprint] = []
    min_lons, min_lats, max_lons, max_lats = [], [], [], []

    for item in request.features[:400]:
        try:
            geom = shape(item.geometry)
            if geom.geom_type == "MultiPolygon" and len(geom.geoms) > 0:
                geom = max(geom.geoms, key=lambda g: g.area)
            if geom.geom_type != "Polygon":
                continue
            if not geom.is_valid:
                geom = geom.buffer(0)
                if geom.geom_type == "MultiPolygon" and len(geom.geoms) > 0:
                    geom = max(geom.geoms, key=lambda g: g.area)
            if geom.geom_type != "Polygon" or geom.is_empty:
                continue

            area_m2 = compute_polygon_area_m2(geom)
            if area_m2 < 12.0:
                continue

            h_val = float(item.height_m) if item.height_m and item.height_m >= 2.5 else None
            mat, alb, h, street_w, typology = _classify_overture_row(
                b_class="",
                subtype="",
                roof_mat="",
                roof_color="",
                area_m2=area_m2,
                height_val=h_val,
                num_floors_val=None,
                centroid_lat=geom.centroid.y,
                centroid_lon=geom.centroid.x,
            )
            footprints.append(
                OSMBuildingFootprint(
                    building_id=item.building_id,
                    name=item.name or f"{typology} Parcel",
                    typology=typology,
                    polygon=geom,
                    height_m=round(h, 1),
                    street_width_m=round(street_w, 1),
                    inferred_material=mat,
                    estimated_albedo=alb,
                    scenario="1" if street_w < 8.0 else "2",
                    tags={"source": "openfreemap_vector"},
                )
            )
            bx0, by0, bx1, by1 = geom.bounds
            min_lons.append(bx0)
            min_lats.append(by0)
            max_lons.append(bx1)
            max_lats.append(by1)
        except Exception as exc:
            logger.debug("Skipping malformed vector-tile feature: %s", exc)
            continue

    if not footprints:
        return {
            "type": "FeatureCollection",
            "name": "OpenAlbedo_Global_Viewport",
            "features": [],
            "meta": {"buildings_count": 0, "source": "openfreemap_vector_3d", "bbox": []},
        }

    bbox = [min(min_lons), min(min_lats), max(max_lons), max(max_lats)]
    import hashlib
    ids_digest = hashlib.sha256("|".join(b.building_id for b in footprints).encode("utf-8")).hexdigest()[:24]
    vec_key = (
        f"{ids_digest}:"
        f"{request.t_amb}:{request.rh_amb}:{request.i_solar}:{request.target_albedo}:"
        f"{request.day_of_year}:{request.solar_hour}:{int(bool(request.use_live_sentinel2))}"
    )
    cached_vec = get_spatial_cache().get("vector_batch", vec_key)
    if cached_vec is not None:
        return cached_vec

    result = _evaluate_footprints_to_geojson(
        footprints=footprints,
        t_amb=request.t_amb,
        rh_amb=request.rh_amb,
        i_solar=request.i_solar,
        target_albedo=request.target_albedo,
        day_of_year=request.day_of_year,
        source_used="openfreemap_vector_3d",
        bbox=bbox,
        use_live_sentinel2=request.use_live_sentinel2,
        solar_hour=request.solar_hour,
    )
    _add_heat_dose(result, bbox, request.target_albedo, t_amb=request.t_amb, rh_amb=request.rh_amb)
    get_spatial_cache().set("vector_batch", vec_key, result, ttl_seconds=300.0)
    return result


@app.get("/api/v1/gee/script", tags=["Google Earth Engine"])
def export_gee_viewport_script(
    min_lon: float = Query(default=85.826, ge=-180.0, le=180.0),
    min_lat: float = Query(default=20.285, ge=-90.0, le=90.0),
    max_lon: float = Query(default=85.837, ge=-180.0, le=180.0),
    max_lat: float = Query(default=20.294, ge=-90.0, le=90.0),
    language: str = "javascript",
):
    """
    Generates a ready-to-run Bring-Your-Own-GEE script (JavaScript or Python) synced
    to the current map viewport so researchers with their own Google Earth Engine
    account can run cloud Sentinel-2 + Cloud Score Plus composites without server quotas.
    """
    if min_lon >= max_lon or min_lat >= max_lat:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid GEE bounding box.")
    norm_lang = "python" if language.strip().lower() == "python" else "javascript"
    script = generate_sentinel2_gee_script(
        min_lon=min_lon,
        min_lat=min_lat,
        max_lon=max_lon,
        max_lat=max_lat,
        language=norm_lang,
    )
    return {
        "language": norm_lang,
        "bbox": [min_lon, min_lat, max_lon, max_lat],
        "code_editor_url": "https://code.earthengine.google.com/",
        "script": script,
    }


@app.post(
    "/api/v1/calibrate/building",
    response_model=LiveCalibrationResponse,
    tags=["Satellite Fusion"],
)
def calibrate_building_from_space(
    request: LiveCalibrationRequest,
    http_request: Request,
    user: AuthenticatedUser = Depends(api_deps.require_authenticated_user),
):
    """
    Live Multi-Sensor Calibration:
    1. Fetches 76.8m x 76.8m (256x256 px @ 30 cm GSD) ESRI World Imagery around PIA.
    2. Runs Inverse-sRGB linearization and Rayleigh cast-shadow detection.
    3. Queries Sentinel-2 L2A COGs via OpenSTAC + CARE recency weights (when reachable)
       and runs Shadow-Harmonized Convolutional Calibration (SH-CC).
    4. Evaluates CNN + Cook-Torrance glint + CRIMS indoor stress on the calibrated albedo.

    This endpoint writes to the shared building catalog, so authentication and
    municipal jurisdiction scoping are mandatory. For catalogued buildings the
    stored parcel geometry is authoritative; a caller-supplied polygon cannot
    overwrite a different parcel's footprint.
    """
    store = api_deps.get_platform_store()
    catalog_record = store.get_building_record(request.building_id)
    if catalog_record is not None and user.is_municipal:
        api_deps.enforce_jurisdiction(user, catalog_record.get("jurisdiction"))

    coords = request.geometry.coordinates
    if catalog_record is not None and catalog_record.get("geometry"):
        coords = catalog_record["geometry"]["coordinates"]
    try:
        polygon = parse_geojson_polygon(coords)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid GeoJSON polygon coordinates: {str(e)}",
        )

    fusion = LiveSatelliteFusionEngine()
    try:
        cal = fusion.calibrate_building(
            polygon=polygon,
            lookback_days=request.lookback_days,
            attempt_sentinel2_cog=request.attempt_sentinel2_cog,
        )
    except Exception as exc:
        logger.warning("Live imagery upstream failure: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live imagery calibration is unavailable for this building right now.",
        )

    override_mat = _resolve_override_material(request.override_material)

    pipeline = get_pipeline()
    assessment = pipeline.evaluate_building(
        building_id=request.building_id,
        footprint_polygon=polygon,
        height_m=request.height_m,
        street_width_m=request.street_width_m,
        neighbour_height_m=getattr(request, "neighbour_height_m", None),
        observed_albedo=cal.calibrated_albedo,
        image_source=cal.patch_rgb_uint8,
        override_material=override_mat,
        t_amb=request.t_amb,
        rh_amb=request.rh_amb,
        i_solar=request.i_solar,
        material_source="user_override" if override_mat is not None else "mobilenet_v3_cnn",
    )

    area_m2 = compute_polygon_area_m2(polygon)
    sim_resp = map_assessment_to_response(assessment, area_m2)

    # Persist real calibration event in PlatformStore if building exists in catalog (or WGS84 parcel)
    try:
        if catalog_record is not None:
            from datetime import datetime, timezone
            obs_dt = str(cal.sentinel2_scenes[0].get("datetime", ""))[:10] if cal.sentinel2_scenes else datetime.now(timezone.utc).strftime("%Y-%m-%d")
            analysis_id = store.record_building_analysis(
                building_id=request.building_id,
                user_id=user.user_id,
                analysis_type="live_satellite_calibration",
                calibration_mode=cal.calibration_mode,
                sentinel2_available=cal.sentinel2_available,
                sentinel2_scenes=cal.sentinel2_scenes,
                observation_date=obs_dt,
                material=assessment.material.value,
                material_confidence=float(assessment.material_confidence),
                material_probabilities={},
                material_source=assessment.material_source,
                observed_albedo=cal.calibrated_albedo,
                surface_albedo=assessment.surface_albedo,
                target_albedo=assessment.target_albedo,
                uncalibrated_rgb_luminance=cal.uncalibrated_rgb_luminance,
                sentinel2_care_albedo=cal.sentinel2_care_albedo,
                shadow_fraction=cal.shadow_fraction,
                svf=assessment.svf,
                is_canyon_gated=assessment.svf < 0.35,
                is_glint_removed=assessment.is_specular_glint_removed,
                t_amb_c=request.t_amb,
                rh_amb_pct=request.rh_amb,
                i_solar_wm2=request.i_solar,
                t_in_base_c=assessment.baseline_indoor_temp_c,
                t_in_cool_c=assessment.post_retrofit_indoor_temp_c,
                t_wb_base_c=assessment.baseline_indoor_wet_bulb_c,
                t_wb_cool_c=assessment.post_retrofit_indoor_wet_bulb_c,
                relief_t_in_c=assessment.indoor_dry_bulb_relief_c,
                relief_t_wb_c=assessment.indoor_wet_bulb_relief_c,
                recommended_intervention=assessment.recommended_intervention,
                diagnostic_note=cal.diagnostic_note,
                patch_png_base64=cal.patch_png_base64,
            )
            store.record_audit(
                "building_live_calibrated",
                "building",
                request.building_id,
                actor=user,
                details={"analysis_id": analysis_id, "route": "calibrate_building"},
                ip_address=api_deps.get_client_ip(http_request),
            )
    except Exception:
        logger.exception("Failed to persist live calibration for %s", request.building_id)

    return LiveCalibrationResponse(
        building_id=request.building_id,
        calibration_mode=cal.calibration_mode,
        sentinel2_available=cal.sentinel2_available,
        calibrated_albedo=cal.calibrated_albedo,
        uncalibrated_rgb_luminance=cal.uncalibrated_rgb_luminance,
        sentinel2_care_albedo=cal.sentinel2_care_albedo,
        shadow_fraction=cal.shadow_fraction,
        sentinel2_scenes=cal.sentinel2_scenes,
        diagnostic_note=cal.diagnostic_note,
        patch_png_base64=cal.patch_png_base64,
        simulation=sim_resp,
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("openalbedo.api.app:app", host="127.0.0.1", port=8050, reload=True)
