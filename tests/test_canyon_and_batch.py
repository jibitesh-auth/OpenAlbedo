"""Street-canyon radiation, retro-reflective coatings and batch assessment."""

import pytest
import numpy as np
from shapely.geometry import Polygon

from openalbedo.core.radiometry import calculate_dynamic_soiling_and_monsoon_washoff
from openalbedo.core.geometry import (
    calculate_sky_view_factor,
    calculate_canyon_3d_radiation_bounces,
    evaluate_retroreflective_canyon_override,
)
from openalbedo.core.crims import simulate_building_thermodynamics
from openalbedo.core.sensor_fusion import fuse_iot_ground_sensor_telemetry
from openalbedo.models.inference import RooftopMaterialPredictor
from openalbedo.engine.work_orders import (
    generate_building_work_order,
    generate_municipal_fleet_dispatch,
)
from openalbedo.engine.pipeline import OpenAlbedoPipeline


def test_dynamic_soiling_and_monsoon_washoff():
    a_clean = 0.85
    # Day 0: Clean
    a_day0 = calculate_dynamic_soiling_and_monsoon_washoff(a_clean, days_since_application=0)
    assert pytest.approx(a_day0, abs=1e-3) == 0.85

    # Day 180 (No rain): Dust accumulation degrades albedo
    a_day180 = calculate_dynamic_soiling_and_monsoon_washoff(a_clean, days_since_application=180, rainfall_mm=0.0)
    assert a_day180 < a_day0
    assert a_day180 >= 0.50

    # Day 180 (Monsoon Rain 50mm): Washoff restores albedo
    a_washed = calculate_dynamic_soiling_and_monsoon_washoff(a_clean, days_since_application=180, rainfall_mm=50.0)
    assert a_washed > a_day180
    assert a_washed <= a_clean


def test_canyon_3d_radiation_and_retroreflective():
    # Deep canyon (height 20m, street width 10m -> SVF < 0.35)
    svf = calculate_sky_view_factor(building_height_meters=20.0, street_width_meters=10.0)
    assert svf < 0.35

    # 3D multi-bounce radiative exchange
    escaped, trapped = calculate_canyon_3d_radiation_bounces(
        building_height_m=20.0,
        street_width_m=10.0,
        roof_albedo=0.85,
    )
    assert escaped > 0.0
    assert trapped >= 0.0

    # Retro-reflective override for a low roof facing 20 m-taller buildings
    gating = evaluate_retroreflective_canyon_override(
        building_height_m=3.0,
        street_width_m=10.0,
        use_retroreflective=True,
        neighbour_height_m=23.0,
    )
    assert gating.is_open_sky is False  # canyon geometry is unchanged by a coating
    assert "Retro-Reflective" in gating.recommended_intervention
    assert gating.svf < 0.35
    assert "escape efficiency" in gating.rationale


def test_gpu_predict_batch():
    predictor = RooftopMaterialPredictor()
    poly1 = Polygon([(85.80, 20.25), (85.8001, 20.25), (85.8001, 20.2501), (85.80, 20.2501)])
    poly2 = Polygon([(85.81, 20.26), (85.8101, 20.26), (85.8101, 20.2601), (85.81, 20.2601)])

    results = predictor.predict_batch(building_polygons=[poly1, poly2], batch_size=2)
    assert len(results) == 2
    assert results[0].confidence > 0.0
    assert results[1].confidence > 0.0


def test_iot_ground_telemetry_ekf():
    fusion = fuse_iot_ground_sensor_telemetry(
        prior_pi_ms=0.33,
        prior_ach=3.0,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        sensor_t_in_c=36.0,
        sensor_rh_in_pct=60.0,
    )
    assert 0.01 <= fusion.calibrated_pi_ms <= 0.99
    assert fusion.calibrated_t_in > 0.0
    assert fusion.calibrated_t_wb_in > 0.0
    assert abs(fusion.measurement_residual_c) >= 0.0


def test_autonomous_work_orders():
    wo = generate_building_work_order(
        building_id="bld_test_101",
        roof_area_m2=100.0,
        recommended_intervention="Directional Retro-Reflective Coating",
        indoor_wet_bulb_relief_c=2.50,
        indoor_wet_bulb_exceedance_c=3.10,
    )
    assert wo.building_id == "bld_test_101"
    assert wo.priority_level == "CRITICAL_EQUITY_URGENT"
    assert wo.coating_volume_liters > 0.0
    assert wo.estimated_material_cost_usd > 0.0
    assert wo.drone_spray_flight_time_minutes > 0.0

    summary = generate_municipal_fleet_dispatch(assessments=[])
    assert summary.total_buildings == 0


def test_unified_pipeline_upgrades():
    pipeline = OpenAlbedoPipeline()
    poly = Polygon([(85.82, 20.27), (85.8201, 20.27), (85.8201, 20.2701), (85.82, 20.2701)])

    assessment = pipeline.evaluate_building(
        building_id="bld_bhubaneswar_test",
        footprint_polygon=poly,
        height_m=3.0,
        neighbour_height_m=21.0,
        street_width_m=8.0,
        observed_albedo=0.20,
        days_soiled=90.0,
        rainfall_mm=25.0,
        use_retroreflective=True,
    )
    assert assessment.building_id == "bld_bhubaneswar_test"
    assert assessment.indoor_dry_bulb_relief_c > 0.0
    assert assessment.indoor_wet_bulb_relief_c > 0.0
    assert assessment.soiling_degradation_factor < 1.0
    assert "Retro-Reflective" in assessment.recommended_intervention
