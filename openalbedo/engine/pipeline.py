"""
OpenAlbedo End-to-End Building Assessment Pipeline.

Integrates Tiers 1-4 into a unified, high-performance building simulation pipeline:
1. Sub-meter patch extraction (PIA centering, inward 1m erosion)
2. CNN substrate classification (MobileNetV3 / ResNet-18)
3. 3-Tier geometry and Sky View Factor canyon gating
4. Cook-Torrance specular glint inversion
5. CRIMS thermodynamic indoor dry-bulb and wet-bulb simulation
6. Pre- and post-retrofit climate and health impact accounting
"""

import math
from typing import Optional, NamedTuple, List
import numpy as np
from shapely.geometry import Polygon

from openalbedo.models.cnn import RooftopMaterial, MATERIAL_PRIORS
from openalbedo.models.inference import RooftopMaterialPredictor
from openalbedo.core.crims import simulate_building_thermodynamics
from openalbedo.core.glint import invert_specular_glint, compute_solar_position
from openalbedo.core.geometry import (
    compute_polygon_area_m2,
    is_wgs84_polygon,
)
from openalbedo.core.numeric import finite_float
from openalbedo.engine.policy import screen_municipal_intervention


class BuildingAssessment(NamedTuple):
    building_id: str
    material: RooftopMaterial
    material_confidence: float
    svf: float
    baseline_albedo: float
    surface_albedo: float
    is_specular_glint_removed: bool
    baseline_indoor_temp_c: float
    baseline_indoor_wet_bulb_c: float
    indoor_wet_bulb_exceedance_c: float
    recommended_intervention: str
    target_albedo: float
    post_retrofit_indoor_temp_c: float
    post_retrofit_indoor_wet_bulb_c: float
    indoor_dry_bulb_relief_c: float
    indoor_wet_bulb_relief_c: float
    effective_cool_area_m2: float
    roof_area_m2: float  # Physical roof area (paint/labor ordering must use this)
    priority_equity_rank_score: float  # Weighted by wet-bulb exceedance
    s2_cell_token: str = "s2_14_default"
    nocturnal_11pm_wet_bulb_c: float = 0.0
    soiling_degradation_factor: float = 1.0
    material_source: str = "mobilenet_v3_cnn"


def compute_s2_cell_token(footprint_polygon: Polygon, level: int = 14) -> str:
    """
    Computes S2 cell token for cloud-native geospatial tile indexing (STAC / PMTiles).
    """
    if not is_wgs84_polygon(footprint_polygon):
        return "non_wgs84"
    centroid = footprint_polygon.centroid
    lat, lng = centroid.y, centroid.x
    lat_idx = int((lat + 90.0) / 180.0 * (1 << level))
    lng_idx = int((lng + 180.0) / 360.0 * (1 << level))
    return f"s2_{level}_{lat_idx:x}_{lng_idx:x}"



class OpenAlbedoPipeline:
    """
    Unified evaluation engine processing municipal building portfolios.
    """
    def __init__(
        self,
        backbone: str = "mobilenet_v3_small",
        device: Optional[str] = None,
        pretrained: bool = False,
    ):
        self.predictor = RooftopMaterialPredictor(
            backbone=backbone,
            device=device,
            pretrained=pretrained,
        )

    def evaluate_building(
        self,
        building_id: str,
        footprint_polygon: Polygon,
        height_m: float = 6.0,
        street_width_m: float = 14.0,
        observed_albedo: float = 0.20,
        image_source: Optional[np.ndarray] = None,
        override_material: Optional[RooftopMaterial] = None,
        t_amb: float = 40.0,
        rh_amb: float = 50.0,
        i_solar: float = 950.0,
        cos_theta_z: Optional[float] = None,
        ach: float = 3.0,
        roof_area_m2: Optional[float] = None,
        day_of_year: int = 135,
        solar_hour: float = 14.0,
        target_albedo_override: Optional[float] = None,
        days_soiled: float = 0.0,
        rainfall_mm: float = 0.0,
        use_retroreflective: bool = False,
        material_source: Optional[str] = None,
        neighbour_height_m: Optional[float] = None,
    ) -> BuildingAssessment:
        """
        Executes end-to-end evaluation for a single building polygon globally.
        Integrates dynamic soiling kinetics, 3D canyon optics & retro-reflective overrides.
        """
        # 1. Deep Learning Material Prediction
        if override_material is not None:
            material = override_material
            prior = MATERIAL_PRIORS[override_material]
            confidence = 1.0
            source = material_source or "user_override"
        else:
            pred = self.predictor.predict(
                building_polygon=footprint_polygon,
                image_source=image_source,
            )
            material = pred.material
            prior = pred.prior
            confidence = pred.confidence
            source = material_source or "mobilenet_v3_cnn"

        # Determine local solar zenith and unit vector from centroid latitude if WGS84
        if is_wgs84_polygon(footprint_polygon):
            zenith_deg, _, solar_vec = compute_solar_position(
                latitude_deg=footprint_polygon.centroid.y,
                day_of_year=day_of_year,
                solar_hour=solar_hour,
            )
            effective_cos_theta_z = (
                cos_theta_z
                if cos_theta_z is not None
                else max(0.15, math.cos(math.radians(zenith_deg)))
            )
        else:
            default_vec = np.array([0.0, 0.3, 0.95], dtype=np.float64)
            solar_vec = default_vec / np.linalg.norm(default_vec)
            effective_cos_theta_z = cos_theta_z if cos_theta_z is not None else 0.95

        # 2. Specular Glint Inversion for Metallic Substrates BEFORE Policy Screening
        safe_observed_albedo = max(0.0, min(1.0, finite_float(observed_albedo, 0.20)))
        is_glint_removed = False
        if prior.is_specular:
            view_vec = np.array([0.0, 0.0, 1.0])
            normal_vec = np.array([0.0, 0.0, 1.0])

            glint_res = invert_specular_glint(
                observed_intensity=safe_observed_albedo,
                alpha_base=safe_observed_albedo,
                normal=normal_vec,
                solar_vector=solar_vec,
                view_vector=view_vec,
                roughness_m=prior.roughness_m,
                ks=prior.ks,
                refractive_index_n=prior.refractive_index_n,
            )
            surface_albedo = glint_res.alpha_surface
            is_glint_removed = glint_res.is_glint_flagged
        else:
            surface_albedo = safe_observed_albedo

        # 3. Geometric Canyon Screening
        intervention = screen_municipal_intervention(
            building_id=building_id,
            material=material,
            building_height_m=height_m,
            street_width_m=street_width_m,
            current_albedo=surface_albedo,
            allow_retroreflective_in_canyon=use_retroreflective,
            neighbour_height_m=neighbour_height_m,
        )
        svf = intervention.svf

        if roof_area_m2 is not None and roof_area_m2 > 0:
            roof_area = float(roof_area_m2)
        else:
            roof_area = compute_polygon_area_m2(footprint_polygon)
        if roof_area <= 0:
            raise ValueError(f"Building '{building_id}' has zero or empty footprint area.")

        sim_roof_area = max(1.0, roof_area)
        safe_height = max(2.4, finite_float(height_m, 6.0))
        safe_days_soiled = max(0.0, finite_float(days_soiled, 0.0))
        story_height = safe_height if safe_height <= 3.5 else min(4.0, max(2.4, safe_height / max(1.0, round(safe_height / 3.0))))
        scaled_a_floor = sim_roof_area
        scaled_a_wall = 4.0 * math.sqrt(sim_roof_area) * story_height

        def _run_crims(albedo_val: float, apply_retro: bool = False):
            return simulate_building_thermodynamics(
                albedo=albedo_val,
                u_mat=prior.u_mat,
                t_amb=t_amb,
                rh_amb=rh_amb,
                i_solar=i_solar,
                cos_theta_z=effective_cos_theta_z,
                a_roof=sim_roof_area,
                height=story_height,
                a_wall=scaled_a_wall,
                a_floor=scaled_a_floor,
                ach=ach,
                svf=svf,
                days_soiled=days_soiled,
                rainfall_mm=rainfall_mm,
                use_retroreflective=apply_retro,
            )

        # The baseline describes the roof as it exists today. A proposed
        # retroreflective coating must never be applied to that simulation.
        baseline_crims = _run_crims(surface_albedo, apply_retro=False)

        if target_albedo_override is not None and not intervention.is_paint_blocked:
            target_albedo = max(0.0, min(1.0, float(target_albedo_override)))
        else:
            # Policy decides the target, including the retroreflective canyon rule.
            target_albedo = intervention.target_albedo

        post_crims = _run_crims(
            target_albedo,
            apply_retro=use_retroreflective and not intervention.is_paint_blocked,
        )

        dry_bulb_relief = baseline_crims.t_in - post_crims.t_in
        wet_bulb_relief = baseline_crims.t_wb_in - post_crims.t_wb_in
        effective_cool_area = roof_area * max(0.0, target_albedo - surface_albedo)

        equity_score = max(0.0, float(baseline_crims.delta_t_wb_in)) * math.sqrt(roof_area)
        s2_token = compute_s2_cell_token(footprint_polygon)

        rec_intervention = intervention.approved_coating
        if use_retroreflective and svf < 0.35 and not intervention.is_paint_blocked:
            rec_intervention = "Directional Retro-Reflective Micro-Prismatic Coating"

        return BuildingAssessment(
            building_id=building_id,
            material=material,
            material_confidence=confidence,
            svf=svf,
            baseline_albedo=safe_observed_albedo,
            surface_albedo=surface_albedo,
            is_specular_glint_removed=is_glint_removed,
            baseline_indoor_temp_c=baseline_crims.t_in,
            baseline_indoor_wet_bulb_c=baseline_crims.t_wb_in,
            indoor_wet_bulb_exceedance_c=baseline_crims.delta_t_wb_in,
            recommended_intervention=rec_intervention,
            target_albedo=target_albedo,
            post_retrofit_indoor_temp_c=post_crims.t_in,
            post_retrofit_indoor_wet_bulb_c=post_crims.t_wb_in,
            indoor_dry_bulb_relief_c=dry_bulb_relief,
            indoor_wet_bulb_relief_c=wet_bulb_relief,
            effective_cool_area_m2=effective_cool_area,
            roof_area_m2=roof_area,
            priority_equity_rank_score=equity_score,
            s2_cell_token=s2_token,
            nocturnal_11pm_wet_bulb_c=round(baseline_crims.t_wb_night_11pm, 2),
            soiling_degradation_factor=round(math.exp(-0.005 * safe_days_soiled), 3),
            material_source=source,
        )

    def evaluate_building_batch(
        self,
        building_ids: List[str],
        footprint_polygons: List[Polygon],
        batch_size: int = 64,
        use_fp16: bool = True,
        image_sources: Optional[List[Optional[np.ndarray]]] = None,
        **kwargs,
    ) -> List[BuildingAssessment]:
        """
        Runs GPU-accelerated batch assessment across multiple buildings.
        """
        if not footprint_polygons:
            return []

        # Batch ML inference. Caller-supplied imagery must be forwarded to the
        # batched predictor instead of leaking into evaluate_building() as an
        # unknown keyword (or being silently ignored).
        preds = self.predictor.predict_batch(
            building_polygons=footprint_polygons,
            image_sources=image_sources,
            batch_size=batch_size,
            use_fp16=use_fp16,
        )

        assessments = []
        for i, (b_id, poly) in enumerate(zip(building_ids, footprint_polygons)):
            pred = preds[i] if i < len(preds) else None
            override_mat = pred.material if pred else None

            assessment = self.evaluate_building(
                building_id=b_id,
                footprint_polygon=poly,
                override_material=override_mat,
                **kwargs,
            )
            if pred is not None and getattr(pred, "confidence", None) is not None:
                # Batch predictions are ML outputs, not human overrides; keep
                # their softmax confidence instead of the 1.0 override default.
                assessment = assessment._replace(
                    material_confidence=float(pred.confidence),
                    material_source="mobilenet_v3_cnn",
                )
            assessments.append(assessment)

        return assessments


