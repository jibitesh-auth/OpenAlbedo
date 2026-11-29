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
from typing import Optional, NamedTuple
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
    priority_equity_rank_score: float  # Weighted by wet-bulb exceedance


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
    ) -> BuildingAssessment:
        """
        Executes end-to-end evaluation for a single building polygon globally.
        """
        # 1. Deep Learning Material Prediction
        if override_material is not None:
            material = override_material
            prior = MATERIAL_PRIORS[override_material]
            confidence = 1.0
        else:
            pred = self.predictor.predict(
                building_polygon=footprint_polygon,
                image_source=image_source,
            )
            material = pred.material
            prior = pred.prior
            confidence = pred.confidence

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
        # Prevents shiny galvanized tin roofs with midday solar flash from falsely triggering "Already Cool"
        safe_observed_albedo = max(0.0, min(1.0, float(observed_albedo)))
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

        # 3. Geometric Canyon Screening (evaluated on glint-corrected true surface albedo)
        intervention = screen_municipal_intervention(
            building_id=building_id,
            material=material,
            building_height_m=height_m,
            street_width_m=street_width_m,
            current_albedo=surface_albedo,
        )
        svf = intervention.svf

        # 4. Baseline & Post-Retrofit CRIMS Simulations (geodesic area & scaled envelope)
        if roof_area_m2 is not None and roof_area_m2 > 0:
            roof_area = float(roof_area_m2)
        else:
            roof_area = compute_polygon_area_m2(footprint_polygon)
        if roof_area <= 0:
            raise ValueError(f"Building '{building_id}' has zero or empty footprint area.")

        sim_roof_area = max(1.0, roof_area)
        safe_height = max(2.4, float(height_m))
        story_height = safe_height if safe_height <= 3.5 else min(4.0, max(2.4, safe_height / max(1.0, round(safe_height / 3.0))))
        scaled_a_floor = sim_roof_area
        scaled_a_wall = 4.0 * math.sqrt(sim_roof_area) * story_height

        def _run_crims(albedo_val: float):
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
            )

        baseline_crims = _run_crims(surface_albedo)

        # 5. Post-Intervention CRIMS Simulation
        if target_albedo_override is not None and not intervention.is_paint_blocked:
            target_albedo = max(0.0, min(1.0, float(target_albedo_override)))
        else:
            target_albedo = intervention.target_albedo

        post_crims = _run_crims(target_albedo)

        # 6. Benefits and Policy Prioritization
        dry_bulb_relief = baseline_crims.t_in - post_crims.t_in
        wet_bulb_relief = baseline_crims.t_wb_in - post_crims.t_wb_in
        effective_cool_area = roof_area * max(0.0, target_albedo - surface_albedo)

        # Equity score: Combines indoor wet-bulb exceedance with building roof area
        equity_score = max(0.0, float(baseline_crims.delta_t_wb_in)) * math.sqrt(roof_area)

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
            recommended_intervention=intervention.approved_coating,
            target_albedo=target_albedo,
            post_retrofit_indoor_temp_c=post_crims.t_in,
            post_retrofit_indoor_wet_bulb_c=post_crims.t_wb_in,
            indoor_dry_bulb_relief_c=dry_bulb_relief,
            indoor_wet_bulb_relief_c=wet_bulb_relief,
            effective_cool_area_m2=effective_cool_area,
            priority_equity_rank_score=equity_score,
        )
