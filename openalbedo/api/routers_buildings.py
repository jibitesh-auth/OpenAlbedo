"""
Building Intelligence, Live Satellite Calibration & Homeowner Portfolio Routes.

Both homeowners and municipal officers read from the exact same indexed building catalog,
real physics/CRIMS simulator, and persisted analysis ledger.
"""

import math
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from shapely.geometry import shape

from openalbedo.api.deps import (
    enforce_jurisdiction,
    get_client_ip,
    get_current_user_optional,
    get_platform_store,
    get_shared_pipeline,
    require_authenticated_user,
)
from openalbedo.api.schemas import (
    BuildingAnalyzeRequest,
    BuildingInspectUpsertRequest,
    SaveBuildingRequest,
)
from openalbedo.core.crims import simulate_building_thermodynamics
from openalbedo.core.geometry import compute_polygon_area_m2, _extract_largest_polygon
from openalbedo.core.numeric import finite_float
from openalbedo.engine import privacy as spatial_privacy
from openalbedo.core.glint import compute_solar_position
from openalbedo.engine.policy import screen_municipal_intervention
from openalbedo.ingestion.fusion import LiveSatelliteFusionEngine
from openalbedo.models.cnn import MATERIAL_PRIORS, RooftopMaterial
from openalbedo.storage.auth import AuthenticatedUser, JURISDICTION_LABELS, can_access_jurisdiction
from openalbedo.storage.db import assign_bmc_jurisdiction

router = APIRouter(tags=["Building Intelligence & Homeowner"])

# These columns are joined into search results for municipal workflow screens.
# The public catalog must never expose them; the profile route applies the same
# role/jurisdiction rule before attaching `municipal_case`.
_MUNICIPAL_CASE_SEARCH_FIELDS = (
    "verification_status",
    "inspection_status",
    "assigned_officer_name",
    "latest_remark",
)


def _may_see_restricted_parcel_fields(
    user: Optional[AuthenticatedUser],
    jurisdiction: Optional[str],
) -> bool:
    """Exact coordinates and municipal case fields need a scoped municipal caller."""
    return bool(
        user is not None
        and user.is_municipal
        and can_access_jurisdiction(user, jurisdiction)
    )


def _shape_spatial_fields(
    rec: Dict[str, Any],
    user: Optional[AuthenticatedUser],
) -> Dict[str, Any]:
    """Perturb public coordinates and drop the exact footprint for non-municipal callers."""
    shaped = dict(rec)
    if _may_see_restricted_parcel_fields(user, rec.get("jurisdiction")):
        shaped["location_perturbed"] = False
        return shaped

    latitude, longitude, perturbed = spatial_privacy.apply_differential_spatial_privacy(
        finite_float(rec.get("centroid_lat"), 0.0),
        finite_float(rec.get("centroid_lon"), 0.0),
        is_authenticated_municipal=False,
    )
    shaped["centroid_lat"] = latitude
    shaped["centroid_lon"] = longitude
    if "geometry" in shaped:
        shaped["geometry"] = None
    shaped["location_perturbed"] = bool(perturbed)
    return shaped


def _shape_public_search_results(
    payload: Dict[str, Any],
    user: Optional[AuthenticatedUser],
) -> Dict[str, Any]:
    """Apply the same field-level privacy rule to every public search row."""
    shaped_items = []
    for item in payload.get("items", []):
        shaped = _shape_spatial_fields(item, user)
        if not _may_see_restricted_parcel_fields(user, item.get("jurisdiction")):
            for key in _MUNICIPAL_CASE_SEARCH_FIELDS:
                shaped.pop(key, None)
        shaped_items.append(shaped)
    payload["items"] = shaped_items
    return payload


def _resolve_mat_enum(name: Optional[str]) -> Optional[RooftopMaterial]:
    if not name:
        return None
    clean = name.strip().lower()
    for m in RooftopMaterial:
        if m.value.lower() == clean or m.name.lower() == clean:
            return m
    return None


def compute_real_improvement_tiers(
    rec: Dict[str, Any],
    t_amb: float = 41.5,
    rh_amb: float = 55.0,
    i_solar: float = 920.0,
) -> List[Dict[str, Any]]:
    """
    Computes physically rigorous CRIMS improvement scenarios for a specific building
    rather than hardcoded deltas.
    """
    mat_enum = _resolve_mat_enum(rec.get("material")) or RooftopMaterial.REINFORCED_CONCRETE
    prior = MATERIAL_PRIORS[mat_enum]
    area = max(12.0, finite_float(rec.get("area_m2"), 50.0))
    height = max(2.4, finite_float(rec.get("height_m"), 6.0))
    svf = finite_float(rec.get("svf"), 1.0)  # roof sky view; unknown neighbours => open sky
    lat = finite_float(rec.get("centroid_lat"), 20.29)
    alpha_base = finite_float(rec.get("albedo_surface"), 0.22)
    is_canyon = bool(rec.get("is_canyon_gated"))

    zen_deg, _, _ = compute_solar_position(lat, 135, 14.0)
    cos_z = max(0.15, math.cos(math.radians(zen_deg)))
    story_h = height if height <= 3.5 else min(4.0, max(2.4, height / max(1.0, round(height / 3.0))))
    a_wall = 4.0 * math.sqrt(area) * story_h

    base_sim = simulate_building_thermodynamics(
        albedo=alpha_base,
        u_mat=prior.u_mat,
        t_amb=t_amb,
        rh_amb=rh_amb,
        i_solar=i_solar,
        cos_theta_z=cos_z,
        a_roof=area,
        height=story_h,
        a_wall=a_wall,
        a_floor=area,
        svf=svf,
    )

    tiers_spec = [
        (
            "tier_1",
            "Essential Cool Coating",
            "High-albedo elastomeric acrylic (concrete/masonry) or anti-rust reflective primer (metal)",
            0.72,
            False,
        ),
        (
            "tier_2",
            "High-SRI Durable Barrier",
            "Aliphatic polyurethane high-SRI membrane or NIR-reflective ceramic glaze (heritage tiles)",
            0.80,
            False,
        ),
        (
            "tier_3",
            "Canopy Shade / Vegetated Terrace",
            "Elevated solar PV pergola or vegetative terrace shading (safe even in narrow street canyons)",
            0.86,
            True,
        ),
    ]

    options: List[Dict[str, Any]] = []
    for tier_id, title, spec_text, target_alb, canyon_safe in tiers_spec:
        if mat_enum == RooftopMaterial.GREEN_ROOF and not canyon_safe:
            status_val = "not_applicable"
            reason = "Living vegetated roofs must never be coated with reflective paint."
            eff_alb = alpha_base
        elif is_canyon and not canyon_safe:
            status_val = "blocked_canyon_trap"
            reason = f"Blocked because Sky View Factor ({svf:.2f} < 0.35) would scatter heat into adjacent walls and pedestrians."
            eff_alb = alpha_base
        elif alpha_base >= target_alb and not canyon_safe:
            status_val = "already_met"
            reason = f"Measured surface albedo ({alpha_base:.2f}) already meets or exceeds target ({target_alb:.2f})."
            eff_alb = alpha_base
        else:
            status_val = "recommended"
            reason = "Compatible with substrate thermal/chemical profile and open-sky radiative clearance."
            eff_alb = max(alpha_base, target_alb)

        tier_sim = simulate_building_thermodynamics(
            albedo=eff_alb,
            u_mat=prior.u_mat,
            t_amb=t_amb,
            rh_amb=rh_amb,
            i_solar=i_solar,
            cos_theta_z=cos_z,
            a_roof=area,
            height=story_h,
            a_wall=a_wall,
            a_floor=area,
            svf=svf,
        )
        t_in_drop = round(max(0.0, base_sim.t_in - tier_sim.t_in), 2)
        t_wb_drop = round(max(0.0, base_sim.t_wb_in - tier_sim.t_wb_in), 2)
        flux_rej_wm2 = round(max(0.0, eff_alb - alpha_base) * i_solar * cos_z, 1)
        est_kwh_yr = round(max(0.0, eff_alb - alpha_base) * area * 180.0, 1)

        options.append({
            "tier_id": tier_id,
            "title": title,
            "specification": spec_text,
            "status": status_val,
            "rationale": reason,
            "target_albedo": round(eff_alb, 2),
            "projected_indoor_temp_c": round(tier_sim.t_in, 1),
            "projected_wet_bulb_c": round(tier_sim.t_wb_in, 1),
            "indoor_temp_drop_c": t_in_drop,
            "wet_bulb_drop_c": t_wb_drop,
            "peak_flux_rejected_wm2": flux_rej_wm2,
            "estimated_annual_cooling_kwh": est_kwh_yr,
        })
    return options


def build_building_profile_payload(
    rec: Dict[str, Any],
    user: Optional[AuthenticatedUser],
) -> Dict[str, Any]:
    store = get_platform_store()
    bid = rec["building_id"]
    analyses = store.get_building_analyses(bid, limit=20)

    missing_fields: List[str] = []
    if not rec.get("has_observed_height"):
        missing_fields.append("Observed building height / floor count (currently using footprint-area morphological estimate)")
    if not rec.get("has_observed_material_tag") and rec.get("material_source") != "mobilenet_v3_cnn":
        missing_fields.append("Verified roof material (awaiting 30cm CNN classification or field verification)")
    if rec.get("analysis_status") not in ("esri_calibrated", "sentinel2_shcc_calibrated"):
        missing_fields.append("Direct satellite radiometric calibration (ESRI 30cm + Sentinel-2 L2A)")
    if not rec.get("has_observed_name"):
        missing_fields.append("Registered building name / street address")

    is_calibrated = rec.get("analysis_status") in ("esri_calibrated", "sentinel2_shcc_calibrated")
    conf = rec.get("material_confidence")
    uncertainty = {
        "albedo_is_satellite_measured": is_calibrated,
        "albedo_uncertainty_note": (
            f"Calibrated via {rec.get('albedo_source')}."
            if is_calibrated
            else "Morphological prior baseline only — run live satellite calibration to measure true rooftop reflectance."
        ),
        "material_confidence": round(float(conf), 4) if conf is not None else None,
        "material_uncertainty_note": (
            f"MobileNetV3-Small CNN prediction ({float(conf) * 100:.1f}% softmax confidence)."
            if conf is not None
            else (
                "Sourced from Overture/OSM attribute tag."
                if rec.get("has_observed_material_tag")
                else "Inferred from footprint geometry prior; not yet classified from 30cm rooftop imagery."
            )
        ),
        "geometry_note": (
            "Observed height present in source cadastre."
            if rec.get("has_observed_height")
            else "Height and street canyon width estimated from South Asian urban morphology priors; field verification recommended for canyon-border parcels."
        ),
    }

    plain_summary = {
        "roof_heat_level": (
            "Severe Heat Gain"
            if (rec.get("t_wb_base_c") or 0) >= 34.0 or (rec.get("t_in_base_c") or 0) >= 52.0
            else ("Moderate Heat Gain" if (rec.get("t_in_base_c") or 0) >= 44.0 else "Lower Heat Gain")
        ),
        "what_it_means": (
            f"During peak summer conditions (41.5 °C outdoor benchmark), this {float(rec['area_m2']):.0f} m² roof "
            f"absorbs solar heat that can elevate top-floor indoor temperatures to ~{rec.get('t_in_base_c', 0):.1f} °C."
            if rec.get("t_in_base_c") is not None
            else "Run satellite analysis to calculate peak indoor temperature impacts."
        ),
        "can_apply_cool_coating": not bool(rec.get("is_paint_blocked")),
        "canyon_safety_explanation": (
            "Deep street canyon detected: reflective white paint is blocked so sunlight does not bounce onto neighboring walls or street pedestrians. Use shaded greenery or solar canopies instead."
            if rec.get("is_canyon_gated")
            else "Open sky exposure allows reflected sunlight to escape upward safely."
        ),
    }

    latest_patch_b64 = ""
    if analyses and analyses[0].get("patch_png_base64"):
        latest_patch_b64 = analyses[0]["patch_png_base64"]

    profile: Dict[str, Any] = {
        "building": {
            **_shape_spatial_fields(rec, user),
            "jurisdiction_label": JURISDICTION_LABELS.get(rec.get("jurisdiction", "GLOBAL"), rec.get("jurisdiction", "GLOBAL")),
        },
        "data_quality": {
            "completeness_pct": rec.get("data_completeness_pct", 25.0),
            "missing_or_estimated_fields": missing_fields,
            "source_dataset": rec.get("source_dataset"),
            "observation_date": rec.get("observation_date") or None,
        },
        "uncertainty": uncertainty,
        "plain_summary": plain_summary,
        "improvement_options": compute_real_improvement_tiers(rec),
        "latest_satellite_patch_png_base64": latest_patch_b64,
        "analysis_history": [
            {k: v for k, v in a.items() if k != "patch_png_base64"}
            for a in analyses
        ],
    }

    if user is not None:
        profile["is_saved_by_user"] = store.is_building_saved(user.user_id, bid)
        # Municipal case data is jurisdiction-restricted even on the public profile route.
        if _may_see_restricted_parcel_fields(user, rec.get("jurisdiction")):
            profile["municipal_case"] = store.get_municipal_case(bid)

    return profile


@router.get("/api/v1/buildings/search")
def search_indexed_buildings(
    q: str = "",
    jurisdiction: Optional[str] = None,
    locality: Optional[str] = None,
    material: Optional[str] = None,
    analysis_status: Optional[str] = None,
    incomplete_only: bool = False,
    min_area: Optional[float] = Query(default=None, ge=0.0),
    min_twb: Optional[float] = Query(default=None),
    sort_by: str = "priority",
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: Optional[AuthenticatedUser] = Depends(get_current_user_optional),
):
    store = get_platform_store()
    result = store.search_buildings(
        q=q,
        jurisdiction=jurisdiction,
        locality=locality,
        material=material,
        analysis_status=analysis_status,
        incomplete_only=incomplete_only,
        min_area=min_area,
        min_twb=min_twb,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )
    return _shape_public_search_results(result, user)


@router.post("/api/v1/buildings/inspect-point")
def upsert_explored_building(
    payload: BuildingInspectUpsertRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    """
    Registers a building footprint discovered via global OSM/OpenFreeMap tiles into the
    shared building catalog so homeowners and municipal officers can open its full profile,
    run live calibration, and persist history.

    Authentication is required: anonymous submissions would otherwise poison the shared
    catalog, public search, and municipal exports.
    """
    try:
        geom = shape(payload.geometry)
        poly = _extract_largest_polygon(geom if geom.is_valid else geom.buffer(0))
        if poly is None or poly.is_empty:
            raise ValueError("Invalid building polygon geometry.")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    store = get_platform_store()
    existing = store.get_building_record(payload.building_id)
    if existing is not None:
        # Catalogued parcels are authoritative. `inspect-point` discovers new
        # parcels; it must never be used to repoint or overwrite an existing
        # record (including by a scoped officer from another jurisdiction).
        if user.is_municipal:
            enforce_jurisdiction(user, existing.get("jurisdiction"))
        return {
            "building_id": existing["building_id"],
            "profile_url": f"/buildings/{existing['building_id']}",
        }
    if user.is_municipal:
        enforce_jurisdiction(user, assign_bmc_jurisdiction(poly.centroid.y, poly.centroid.x))

    area_m2 = payload.area_m2 or compute_polygon_area_m2(poly)
    mat_enum = _resolve_mat_enum(payload.material) or RooftopMaterial.REINFORCED_CONCRETE
    pipeline = get_shared_pipeline()
    assessment = pipeline.evaluate_building(
        building_id=payload.building_id,
        footprint_polygon=poly,
        height_m=payload.height_m,
        street_width_m=payload.street_width_m,
        observed_albedo=payload.albedo_surface,
        override_material=mat_enum,
        roof_area_m2=area_m2,
    )
    policy = screen_municipal_intervention(
        building_id=payload.building_id,
        material=mat_enum,
        building_height_m=payload.height_m,
        street_width_m=payload.street_width_m,
        current_albedo=assessment.surface_albedo,
    )
    rec = store.upsert_building_from_feature(
        building_id=payload.building_id,
        geometry=payload.geometry,
        name=payload.name,
        city=payload.city,
        typology=payload.typology,
        area_m2=area_m2,
        height_m=payload.height_m,
        street_width_m=payload.street_width_m,
        svf=assessment.svf,
        material=assessment.material.value,
        albedo_surface=assessment.surface_albedo,
        albedo_target=assessment.target_albedo,
        albedo_source="morphological_prior",
        t_in_base_c=assessment.baseline_indoor_temp_c,
        t_in_cool_c=assessment.post_retrofit_indoor_temp_c,
        t_wb_base_c=assessment.baseline_indoor_wet_bulb_c,
        t_wb_cool_c=assessment.post_retrofit_indoor_wet_bulb_c,
        relief_t_in_c=assessment.indoor_dry_bulb_relief_c,
        relief_t_wb_c=assessment.indoor_wet_bulb_relief_c,
        recommended_action=policy.approved_coating,
        source_dataset=payload.source_dataset,
        is_canyon_gated=policy.is_canyon_trap,
        is_paint_blocked=policy.is_paint_blocked,
    )
    return {"building_id": rec["building_id"], "profile_url": f"/buildings/{rec['building_id']}"}


@router.get("/api/v1/buildings/{building_id}")
def get_building_profile(
    building_id: str,
    user: Optional[AuthenticatedUser] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    return build_building_profile_payload(rec, user)


@router.post("/api/v1/buildings/{building_id}/analyze")
def analyze_building_live(
    building_id: str,
    payload: BuildingAnalyzeRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    """
    Runs live multi-sensor calibration (30cm ESRI World Imagery + Sentinel-2 L2A CARE + SH-CC
    + MobileNetV3 CNN + Cook-Torrance glint + CRIMS) for an indexed building and persists
    the real observation in `building_analyses`.

    Authentication is required because this endpoint writes to the shared catalog and
    triggers expensive external imagery fetches. Municipal users are jurisdiction-scoped.
    """
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None or not rec.get("geometry"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' geometry not found.")
    if user.is_municipal:
        enforce_jurisdiction(user, rec.get("jurisdiction"))

    try:
        geom = shape(rec["geometry"])
        poly = _extract_largest_polygon(geom if geom.is_valid else geom.buffer(0))
        if poly is None or poly.is_empty:
            raise ValueError("Building footprint polygon is invalid.")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    fusion = LiveSatelliteFusionEngine()
    try:
        cal = fusion.calibrate_building(
            polygon=poly,
            lookback_days=payload.lookback_days,
            attempt_sentinel2_cog=payload.attempt_sentinel2_cog,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Live satellite calibration could not retrieve imagery for {building_id}: {exc}. "
                "Existing measurements were preserved without fabricating observations."
            ),
        )

    pipeline = get_shared_pipeline()
    override_mat = _resolve_mat_enum(payload.override_material)
    if payload.override_material and override_mat is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown material '{payload.override_material}'.")

    if override_mat is None:
        pred = pipeline.predictor.predict(building_polygon=poly, image_source=cal.patch_rgb_uint8)
        eff_mat = pred.material
        mat_conf = float(pred.confidence)
        mat_probs = pred.probabilities
    else:
        eff_mat = override_mat
        mat_conf = 1.0
        mat_probs = {override_mat.value: 1.0}

    assessment = pipeline.evaluate_building(
        building_id=rec["building_id"],
        footprint_polygon=poly,
        height_m=float(rec.get("height_m") or 6.0),
        street_width_m=float(rec.get("street_width_m") or 12.0),
        observed_albedo=cal.calibrated_albedo,
        image_source=cal.patch_rgb_uint8,
        override_material=eff_mat,
        t_amb=payload.t_amb,
        rh_amb=payload.rh_amb,
        i_solar=payload.i_solar,
        roof_area_m2=float(rec.get("area_m2") or compute_polygon_area_m2(poly)),
        material_source="user_override" if override_mat is not None else "mobilenet_v3_cnn",
    )
    obs_date = ""
    if cal.sentinel2_scenes:
        obs_date = str(cal.sentinel2_scenes[0].get("datetime", ""))[:10]
    if not obs_date:
        from datetime import datetime, timezone
        obs_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    analysis_id = store.record_building_analysis(
        building_id=rec["building_id"],
        user_id=user.user_id if user else None,
        analysis_type="live_satellite_calibration",
        calibration_mode=cal.calibration_mode,
        sentinel2_available=cal.sentinel2_available,
        sentinel2_scenes=cal.sentinel2_scenes,
        observation_date=obs_date,
        material=assessment.material.value,
        material_confidence=mat_conf,
        material_probabilities=mat_probs,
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
        t_amb_c=payload.t_amb,
        rh_amb_pct=payload.rh_amb,
        i_solar_wm2=payload.i_solar,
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
    if user and user.is_municipal:
        store.record_audit("building_live_calibrated", "building", rec["building_id"], actor=user, details={"analysis_id": analysis_id}, ip_address=get_client_ip(request))

    updated_rec = store.get_building_record(rec["building_id"]) or rec
    profile = build_building_profile_payload(updated_rec, user)
    profile["latest_analysis_id"] = analysis_id
    return profile


@router.get("/api/v1/homeowner/saved-buildings")
def list_homeowner_saved_buildings(
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    return {"items": store.list_saved_buildings(user.user_id)}


@router.post("/api/v1/homeowner/saved-buildings")
def save_homeowner_building(
    payload: SaveBuildingRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    # A bookmark is private to the user. It must never create or mutate the
    # shared building catalog: that path requires inspect-point validation,
    # authentication, jurisdiction checks and policy screening.
    if store.get_building_record(payload.building_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Building '{payload.building_id}' is not in the shared catalog.",
        )
    saved = store.save_building_for_user(
        user_id=user.user_id,
        building_id=payload.building_id,
        custom_label=payload.custom_label,
        notes=payload.notes,
        snapshot=payload.snapshot,
    )
    return saved


@router.delete("/api/v1/homeowner/saved-buildings/{building_id}")
def remove_homeowner_saved_building(
    building_id: str,
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    deleted = store.delete_saved_building(user.user_id, building_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved building not found for this account.")
    return {"deleted": True, "building_id": building_id}


@router.get("/api/v1/homeowner/history")
def get_homeowner_history(
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    return {"items": store.get_user_analysis_history(user.user_id)}
