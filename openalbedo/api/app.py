"""
OpenAlbedo FastAPI Production Service.

Exposes RESTful endpoints for:
1. Parcel-level satellite-to-indoor thermodynamic simulations
2. Municipal portfolio batch processing (GeoJSON)
3. Cool-roof deployment scenario generation (Scenarios I, II, III)
4. Material prior and optical parameter registry
"""

import hmac
import json
import logging
import math
import os
import re
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
import numpy as np
import requests
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from shapely.geometry import Polygon, mapping, shape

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
)
from openalbedo.core.geometry import compute_polygon_area_m2, _extract_largest_polygon, get_pole_of_inaccessibility
from openalbedo.core.glint import compute_solar_position
from openalbedo.engine.pipeline import OpenAlbedoPipeline, BuildingAssessment
from openalbedo.engine.policy import screen_municipal_intervention
from openalbedo.ingestion.basemap import ESRIBasemapStreamer
from openalbedo.ingestion.community import CommunityMapStore
from openalbedo.ingestion.fusion import LiveSatelliteFusionEngine
from openalbedo.ingestion.gee import generate_sentinel2_gee_script
from openalbedo.ingestion.geonames import GeoNamesStore
from openalbedo.ingestion.osm import GlobalOSMClient, OSMBuildingFootprint
from openalbedo.ingestion.overture import (
    BHUBANESWAR_BBOX,
    query_local_bhubaneswar_footprints,
    fetch_remote_overture_footprints,
    get_or_build_world_tile_footprints,
    _classify_overture_row,
)
from openalbedo.models.cnn import RooftopMaterial, MATERIAL_PRIORS


app = FastAPI(
    title="OpenAlbedo API",
    description=(
        "High-Resolution Urban Reflection Explorer & Microclimate Simulator. "
        "Democratizing sub-meter rooftop albedo, non-Lambertian glint inversion, "
        "and CRIMS indoor wet-bulb heat stress simulation."
    ),
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ARCHIVE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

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

# Sliding-window IP rate limiter for heavy compute/write endpoints
_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_BUCKETS: Dict[str, deque] = {}
_RATE_LIMITED_PATHS = {
    "/api/v1/explore/area",
    "/api/v1/simulate/batch",
    "/api/v1/community/places",
    "/api/v1/calibrate/building",
    "/api/v1/explore/vector-batch",
}
_RATE_LIMIT_MAX_REQ = int(os.environ.get("OPENALBEDO_RATE_LIMIT_MAX", "30"))
_RATE_LIMIT_WINDOW_S = 60.0
_RATE_LIMIT_MAX_BUCKETS = 10000


@app.middleware("http")
async def _rate_limit_middleware(request: Request, call_next):
    if request.method == "POST" and request.url.path in _RATE_LIMITED_PATHS:
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        client_ip = fwd or (request.client.host if request.client else "unknown")
        key = f"{client_ip}:{request.url.path}"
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
            if len(bucket) >= _RATE_LIMIT_MAX_REQ:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please retry in 60 seconds."},
                    headers={"Retry-After": "60"},
                )
            bucket.append(now)
    return await call_next(request)

# Mount Web UI static assets and templates
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
STATIC_DIR = WEB_DIR / "static"
TEMPLATES_DIR = WEB_DIR / "templates"

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# Thread-safe lazy singletons
_SINGLETON_LOCK = threading.Lock()
_pipeline: Optional[OpenAlbedoPipeline] = None


def get_pipeline() -> OpenAlbedoPipeline:
    global _pipeline
    if _pipeline is None:
        with _SINGLETON_LOCK:
            if _pipeline is None:
                _pipeline = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    return _pipeline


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


@app.get("/", tags=["General"])
def root():
    return {
        "platform": "OpenAlbedo",
        "tagline": "Building Intelligence for Cooler Cities",
        "version": "0.1.0",
        "founders": ["Ankita Singh", "Jibitesh Kumar Mishra", "Antigravity"],
        "docs": "/docs",
        "dashboard": "/dashboard",
    }


@app.get("/dashboard", response_class=HTMLResponse, tags=["Visualization"])
def dashboard():
    """Serves the OpenAlbedo 3D GPU Microclimate Simulator & Reflection Explorer."""
    index_file = TEMPLATES_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Dashboard index template not found.")
    return HTMLResponse(
        content=index_file.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/report", response_class=HTMLResponse, tags=["Visualization"])
def citywide_report_page():
    """Serves the Bhubaneswar Full-City Heat Relief & Overture Microclimate Report."""
    report_file = TEMPLATES_DIR / "report.html"
    if not report_file.exists():
        raise HTTPException(status_code=404, detail="Report template not found.")
    return HTMLResponse(content=report_file.read_text(encoding="utf-8"))


@app.get("/admin", response_class=HTMLResponse, tags=["OpenAlbedo Admin"])
def admin_dashboard_page():
    """Serves the OpenAlbedo Admin Moderation Dashboard for reviewing pending community pins."""
    admin_file = TEMPLATES_DIR / "admin.html"
    if not admin_file.exists():
        raise HTTPException(status_code=404, detail="Admin template not found.")
    return HTMLResponse(content=admin_file.read_text(encoding="utf-8"))


def _require_admin_key(request: Request) -> None:
    expected = os.environ.get("OPENALBEDO_ADMIN_KEY", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="OPENALBEDO_ADMIN_KEY is not configured on the server.")
    provided = request.headers.get("x-admin-key", "").strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header.")


@app.get("/api/v1/admin/community/places", tags=["OpenAlbedo Admin"])
def admin_list_community_places(request: Request, status_filter: Optional[str] = None):
    _require_admin_key(request)
    return {"places": get_community_store().list_all_for_admin(status_filter=status_filter)}


@app.post("/api/v1/admin/community/places/{place_id}/approve", tags=["OpenAlbedo Admin"])
def admin_approve_community_place(place_id: str, request: Request):
    _require_admin_key(request)
    if not get_community_store().approve_place(place_id):
        raise HTTPException(status_code=404, detail=f"Place '{place_id}' not found.")
    return {"status": "approved", "place_id": place_id}


@app.delete("/api/v1/admin/community/places/{place_id}", tags=["OpenAlbedo Admin"])
def admin_reject_community_place(place_id: str, request: Request):
    _require_admin_key(request)
    if not get_community_store().reject_place(place_id):
        raise HTTPException(status_code=404, detail=f"Place '{place_id}' not found.")
    return {"status": "deleted", "place_id": place_id}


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
            observed_albedo=request.observed_albedo,
            override_material=override_mat,
            t_amb=request.t_amb,
            rh_amb=request.rh_amb,
            i_solar=request.i_solar,
            ach=request.ach,
        )

        canyon_gate_passed = float(base.svf) >= 0.35
        target_albedo = 0.75 if canyon_gate_passed else float(request.observed_albedo)
        retro = pipeline.evaluate_building(
            building_id=request.building_id,
            footprint_polygon=polygon,
            height_m=request.height_m,
            street_width_m=request.street_width_m,
            observed_albedo=target_albedo,
            override_material=override_mat,
            t_amb=request.t_amb,
            rh_amb=request.rh_amb,
            i_solar=request.i_solar,
            ach=request.ach,
        )

        base_resp = map_assessment_to_response(base, area_m2)
        retro_resp = map_assessment_to_response(retro, area_m2)

        t_in_drop = round(max(0.0, float(base_resp.indoor_dry_bulb_relief_c) - float(retro_resp.indoor_dry_bulb_relief_c)), 2)
        t_wb_drop = round(max(0.0, float(base_resp.indoor_wet_bulb_relief_c) - float(retro_resp.indoor_wet_bulb_relief_c)), 2)
        kwh_saved = round(max(0.0, target_albedo - float(request.observed_albedo)) * area_m2 * 180.0, 1)

        return {
            "building_id": request.building_id,
            "area_m2": round(area_m2, 2),
            "canyon_gate_passed": canyon_gate_passed,
            "recommended_intervention": (
                "Apply High-Albedo Cool-Roof Coating"
                if canyon_gate_passed
                else "Canyon Gate Blocked (SVF < 0.35): Use Terrace Garden or PV Pergola"
            ),
            "baseline": {
                "albedo": round(float(request.observed_albedo), 3),
                "indoor_dry_bulb_relief_c": round(float(base_resp.indoor_dry_bulb_relief_c), 2),
                "indoor_wet_bulb_relief_c": round(float(base_resp.indoor_wet_bulb_relief_c), 2),
            },
            "after_cool_roof": {
                "albedo": round(target_albedo, 3),
                "indoor_dry_bulb_relief_c": round(float(retro_resp.indoor_dry_bulb_relief_c), 2),
                "indoor_wet_bulb_relief_c": round(float(retro_resp.indoor_wet_bulb_relief_c), 2),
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"ROI evaluation failed: {exc}",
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

    for req in request.buildings:
        try:
            poly = parse_geojson_polygon(req.geometry.coordinates)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid GeoJSON polygon in building '{req.building_id}': {exc}",
            )

        override_mat = _resolve_override_material(req.override_material)

        assessment = pipeline.evaluate_building(
            building_id=req.building_id,
            footprint_polygon=poly,
            height_m=req.height_m,
            street_width_m=req.street_width_m,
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

    # Scenario I: All buildings
    scen_1_eff_area = sum(b.effective_cool_area_m2 for b in results)
    scen_1_delta_albedo = scen_1_eff_area / city_area
    scen_1_cooling = 4.0 * scen_1_delta_albedo

    # Scenario II: Top 10% Largest buildings
    sorted_by_area = sorted(results, key=lambda b: b.roof_area_m2, reverse=True)
    top_10_count = max(1, int(math.ceil(total_buildings * 0.10)))
    scen_2_buildings = sorted_by_area[:top_10_count]
    scen_2_eff_area = sum(b.effective_cool_area_m2 for b in scen_2_buildings)
    scen_2_delta_albedo = scen_2_eff_area / city_area
    scen_2_cooling = 4.0 * scen_2_delta_albedo

    # Scenario III: Top 10% Highest Wet-Bulb Stress (Heat Equity)
    sorted_by_equity = sorted(results, key=lambda b: b.indoor_wet_bulb_exceedance_c, reverse=True)
    scen_3_buildings = sorted_by_equity[:top_10_count]
    scen_3_eff_area = sum(b.effective_cool_area_m2 for b in scen_3_buildings)
    scen_3_delta_albedo = scen_3_eff_area / city_area
    scen_3_cooling = 4.0 * scen_3_delta_albedo

    scenarios = {
        "Scenario_I": ScenarioSummary(
            scenario_id="Scenario_I",
            name="Universal Adoption",
            description="All eligible rooftops converted to optimal cool coatings.",
            buildings_retrofitted_count=total_buildings,
            total_effective_cool_area_m2=float(scen_1_eff_area),
            citywide_albedo_increase=float(scen_1_delta_albedo),
            citywide_ambient_cooling_c=float(scen_1_cooling),
            target_buildings_ids=[b.building_id for b in results],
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
        r = requests.get(f"https://huggingface.co/api/datasets/{HF_DATASET_REPO}/tree/main", headers=headers, timeout=8)
        if r.status_code == 200:
            archives = sorted(
                item["path"] for item in r.json()
                if isinstance(item, dict) and str(item.get("path", "")).endswith(".pmtiles")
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


def get_geonames_store() -> GeoNamesStore:
    global _geonames_store
    if _geonames_store is None:
        with _SINGLETON_LOCK:
            if _geonames_store is None:
                store = GeoNamesStore()
                if store.count_places() == 0 and os.environ.get("OPENALBEDO_AUTO_HYDRATE_HF", "false").lower() in ("1", "true", "yes"):
                    store.hydrate_from_huggingface(HF_DATASET_REPO, token=os.environ.get("HF_TOKEN", "").strip())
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


@app.api_route("/tiles/hf/{archive_name}.pmtiles", methods=["GET", "HEAD"], tags=["OpenAlbedo Sovereign Map"])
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
        raise HTTPException(status_code=502, detail=f"Hugging Face upstream error: {exc}")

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


@app.get("/api/v1/map/style.json", tags=["OpenAlbedo Sovereign Map"])
async def get_maplibre_style(request: Request, theme: str = "dark", archive: Optional[str] = None):
    """
    Public MapLibre GL Style v8 endpoint for external apps (e.g., SafeMesh, mobile/web clients).
    Pass this single URL to MapLibre to render OpenAlbedo's sovereign vector map with zero API keys.
    """
    base_url = str(request.base_url).rstrip("/")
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


@app.api_route("/tiles/{archive_name}.pmtiles", methods=["GET", "HEAD"], tags=["OpenAlbedo Sovereign Map"])
def serve_sovereign_pmtiles(archive_name: str, request: Request):
    """Streaming HTTP 206 Partial Content Range Server for self-hosted OpenAlbedo .pmtiles vector maps."""
    safe_name = _sanitize_archive_name(archive_name)
    tile_file = SOVEREIGN_TILES_DIR / f"{safe_name}.pmtiles"
    if not tile_file.exists() or not tile_file.is_file():
        raise HTTPException(status_code=404, detail=f"Sovereign archive '{safe_name}.pmtiles' not found.")

    file_size = tile_file.stat().st_size
    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": "application/vnd.pmtiles",
        "Cache-Control": "public, max-age=86400",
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
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    client_ip = fwd or (request.client.host if request.client else "unknown")
    sub_hash = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()[:16]
    return get_community_store().add_place(
        name=payload.name,
        category=payload.category,
        lat=payload.lat,
        lon=payload.lon,
        roof_material=payload.roof_material,
        notes=payload.notes,
        submitter_id=sub_hash,
    )


@app.get("/api/v1/explore/suggest", tags=["Global Explorer"])
def suggest_global_places(
    q: str,
    limit: int = Query(default=6, ge=1, le=50),
    lat: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    lon: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
):
    """Live Google-Maps-style fuzzy autocomplete suggestions (OpenAlbedo Community #1 + Global Sources)."""
    if not q or len(q.strip()) < 2:
        return {"suggestions": []}
    clean_q = q.strip()
    sub_limit = min(4, limit)
    local_hits = get_community_store().search_places(clean_q, limit=sub_limit)
    geo_hits = get_geonames_store().search_localities(clean_q, limit=sub_limit)
    client = get_osm_client()
    kwargs: Dict[str, Any] = {"limit": min(10, limit)}
    if lat is not None and lon is not None:
        kwargs["lat"] = lat
        kwargs["lon"] = lon
    ext_hits = client.autocomplete_places(clean_q, **kwargs)
    return {"suggestions": (local_hits + geo_hits + ext_hits)[:limit]}


@app.get("/api/v1/explore/weather", tags=["Global Explorer"])
def get_live_location_weather(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
):
    """Fetches real-time air temperature, humidity, and solar irradiance for any point on Earth."""
    w = get_osm_client().fetch_live_weather(lat=lat, lon=lon)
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
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Geocoding service temporarily unavailable: {exc}",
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


@app.post("/api/v1/explore/area", tags=["Global Explorer"])
def explore_global_area(request: GlobalExploreRequest):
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

    area_key = (
        "area",
        round(request.min_lon, 4),
        round(request.min_lat, 4),
        round(request.max_lon, 4),
        round(request.max_lat, 4),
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
        return cached_area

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
            max_buildings=min(1200, request.max_buildings),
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
                max_buildings=min(1200, request.max_buildings),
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
            if request.source == "osm":
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"OpenStreetMap Overpass API failed: {exc}",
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
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Both Overpass and Overture remote fetch failed: {ovt_exc}",
                )

    if not footprints:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No mapped building footprints found in this viewport. Try zooming into an urban neighborhood.",
        )

    return _evaluate_footprints_to_geojson(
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
    """Shared physics evaluation loop converting building footprints into 3D GeoJSON features."""
    pipeline = get_pipeline()
    features = []

    s2_meta: Dict[str, Any] = {"available": False, "albedos": [None] * len(footprints)}
    if use_live_sentinel2 and footprints and bbox:
        try:
            centroids = [(b.polygon.centroid.x, b.polygon.centroid.y) for b in footprints]
            s2_meta = LiveSatelliteFusionEngine().sample_viewport_sentinel2_albedo(
                bbox=bbox,
                centroids=centroids,
                lookback_days=45,
            )
        except Exception:
            s2_meta = {"available": False, "albedos": [None] * len(footprints)}

    s2_albedos = s2_meta.get("albedos", [])
    basemap_streamer = ESRIBasemapStreamer()

    def _extract_patch_albedo(item_tuple: Tuple[int, OSMBuildingFootprint]) -> Tuple[float, str]:
        idx, footprint = item_tuple
        s2_obs = s2_albedos[idx] if idx < len(s2_albedos) else None
        if s2_obs is not None:
            return float(s2_obs), "Sentinel-2 L2A Live"
        try:
            pia = get_pole_of_inaccessibility(footprint.polygon)
            area_m2 = compute_polygon_area_m2(footprint.polygon)
            patch_img = basemap_streamer.fetch_centered_patch(
                center_lon=pia.x,
                center_lat=pia.y,
                patch_meters=min(60.0, max(20.0, math.sqrt(area_m2) * 1.2)),
                zoom=19,
            )
            if patch_img is not None:
                arr = np.array(patch_img, dtype=np.float64) / 255.0
                arr_lin = np.power(arr, 2.2)  # Inverse-sRGB gamma linearization
                lum = 0.2126 * arr_lin[:, :, 0] + 0.7152 * arr_lin[:, :, 1] + 0.0722 * arr_lin[:, :, 2]
                # Solar zenith angle atmospheric gain correction
                zen_deg, _, _ = compute_solar_position(pia.y, day_of_year, solar_hour)
                cos_z = max(0.20, math.cos(math.radians(zen_deg)))
                raw_val = float(np.mean(lum)) / cos_z
                val = float(np.clip(raw_val, 0.06, 0.92))
                return val, "ESRI 30cm Satellite Patch (Inverse-sRGB)"
        except Exception:
            pass
        return footprint.estimated_albedo, "Morphological Prior (Uncalibrated)"

    with ThreadPoolExecutor(max_workers=min(16, max(1, len(footprints)))) as pool:
        patch_results = list(pool.map(_extract_patch_albedo, enumerate(footprints)))

    for idx, b in enumerate(footprints):
        area_m2 = compute_polygon_area_m2(b.polygon)
        if area_m2 < 10.0:
            continue

        obs_albedo, alb_source = patch_results[idx] if idx < len(patch_results) else (b.estimated_albedo, "Morphological Prior (Uncalibrated)")

        assessment = pipeline.evaluate_building(
            building_id=b.building_id,
            footprint_polygon=b.polygon,
            height_m=b.height_m,
            street_width_m=b.street_width_m,
            observed_albedo=obs_albedo,
            override_material=b.inferred_material,
            t_amb=t_amb,
            rh_amb=rh_amb,
            i_solar=i_solar,
            roof_area_m2=area_m2,
            day_of_year=day_of_year,
            solar_hour=solar_hour,
            target_albedo_override=target_albedo,
        )

        policy = screen_municipal_intervention(
            building_id=b.building_id,
            material=b.inferred_material,
            building_height_m=b.height_m,
            street_width_m=b.street_width_m,
            current_albedo=obs_albedo,
        )

        zenith_deg, _, _ = compute_solar_position(
            latitude_deg=b.polygon.centroid.y,
            day_of_year=day_of_year,
            solar_hour=solar_hour,
        )
        cos_theta_z = max(0.15, math.cos(math.radians(zenith_deg)))
        prior = MATERIAL_PRIORS[b.inferred_material]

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
                    "material": assessment.material.value,
                    "u_mat": round(prior.u_mat, 2),
                    "height_m": round(b.height_m, 1),
                    "street_width_m": round(b.street_width_m, 1),
                    "svf": round(assessment.svf, 3),
                    "is_canyon_gated": policy.is_canyon_trap,
                    "area_m2": round(area_m2, 1),
                    "cos_theta_z": round(cos_theta_z, 3),
                    "albedo_base": round(assessment.surface_albedo, 3),
                    "albedo_cool": round(assessment.target_albedo, 3),
                    "albedo_source": alb_source,
                    "t_in_base": round(assessment.baseline_indoor_temp_c, 1),
                    "t_wb_base": round(assessment.baseline_indoor_wet_bulb_c, 1),
                    "delta_wb_in_base": round(assessment.indoor_wet_bulb_exceedance_c, 1),
                    "t_in_cool": round(assessment.post_retrofit_indoor_temp_c, 1),
                    "t_wb_cool": round(assessment.post_retrofit_indoor_wet_bulb_c, 1),
                    "relief_t_in": round(assessment.indoor_dry_bulb_relief_c, 1),
                    "relief_t_wb": round(assessment.indoor_wet_bulb_relief_c, 1),
                    "exceedance_base": assessment.baseline_indoor_wet_bulb_c > 32.0,
                    "exceedance_cool": assessment.post_retrofit_indoor_wet_bulb_c > 32.0,
                    "action_type": policy.policy_action,
                    "recommended_intervention": policy.approved_coating,
                    "action_rationale": policy.rationale,
                },
            }
        )

    return {
        "type": "FeatureCollection",
        "name": "OpenAlbedo_Global_Viewport",
        "features": features,
        "meta": {
            "buildings_count": len(features),
            "source": source_used,
            "bbox": bbox,
            "sentinel2_live": bool(s2_meta.get("available")),
            "sentinel2_scene": s2_meta.get("scene_id"),
            "sentinel2_date": s2_meta.get("datetime"),
            "sentinel2_cloud_percent": s2_meta.get("cloud_cover_percent"),
        },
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
        except Exception:
            continue

    if not footprints:
        return {
            "type": "FeatureCollection",
            "name": "OpenAlbedo_Global_Viewport",
            "features": [],
            "meta": {"buildings_count": 0, "source": "openfreemap_vector_3d", "bbox": []},
        }

    bbox = [min(min_lons), min(min_lats), max(max_lons), max(max_lats)]
    return _evaluate_footprints_to_geojson(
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
def calibrate_building_from_space(request: LiveCalibrationRequest):
    """
    Live Multi-Sensor Calibration:
    1. Fetches 76.8m x 76.8m (256x256 px @ 30 cm GSD) ESRI World Imagery around PIA.
    2. Runs Inverse-sRGB linearization and Rayleigh cast-shadow detection.
    3. Queries Sentinel-2 L2A COGs via OpenSTAC + CARE recency weights (when reachable)
       and runs Shadow-Harmonized Convolutional Calibration (SH-CC).
    4. Evaluates CNN + Cook-Torrance glint + CRIMS indoor stress on the calibrated albedo.
    """
    try:
        polygon = parse_geojson_polygon(request.geometry.coordinates)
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
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Live imagery calibration failed: {exc}",
        )

    override_mat = _resolve_override_material(request.override_material)

    pipeline = get_pipeline()
    assessment = pipeline.evaluate_building(
        building_id=request.building_id,
        footprint_polygon=polygon,
        height_m=request.height_m,
        street_width_m=request.street_width_m,
        observed_albedo=cal.calibrated_albedo,
        image_source=cal.patch_rgb_uint8,
        override_material=override_mat,
        t_amb=request.t_amb,
        rh_amb=request.rh_amb,
        i_solar=request.i_solar,
    )

    sim_resp = map_assessment_to_response(assessment, compute_polygon_area_m2(polygon))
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
