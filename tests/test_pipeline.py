"""
End-to-End Municipal Pipeline Verification Tests.

Verifies:
1. Full parcel simulation through Tiers 1-4
2. Street canyon heat trap overrides (SVF < 0.35)
3. Metallic glint detection and thermal admittance
4. Living green roof preservation
"""

import pytest
import numpy as np
from shapely.geometry import Polygon

from openalbedo.engine.pipeline import OpenAlbedoPipeline
from openalbedo.models.cnn import RooftopMaterial


def test_pipeline_open_sky_concrete_building():
    """
    Verifies that a flat concrete slab with wide street (SVF >= 0.35)
    is approved for elastomeric cool roof coatings and yields significant cooling.
    """
    pipeline = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    
    # Force mock predictor to return concrete
    poly = Polygon([(0, 0), (20, 0), (20, 15), (0, 15)])  # 300 m2
    
    result = pipeline.evaluate_building(
        building_id="BLD_001",
        footprint_polygon=poly,
        height_m=5.0,
        street_width_m=20.0,  # Wide street -> SVF >= 0.35
        observed_albedo=0.18,
        override_material=RooftopMaterial.REINFORCED_CONCRETE,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        ach=3.0,
    )

    assert result.building_id == "BLD_001"
    assert result.svf >= 0.35
    assert result.indoor_dry_bulb_relief_c > 0.0
    assert result.indoor_wet_bulb_relief_c > 0.0
    assert result.effective_cool_area_m2 > 0.0
    assert result.priority_equity_rank_score > 0.0


def test_pipeline_deep_canyon_override():
    """
    Verifies that a building in a deep canyon (SVF < 0.35)
    has white paint overridden to prevent pedestrian alley heating.
    """
    pipeline = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    poly = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])

    # Low roof facing 25 m-taller buildings across a 5 m street -> roof sky view ~ 0.10
    result = pipeline.evaluate_building(
        building_id="BLD_CANYON",
        footprint_polygon=poly,
        height_m=3.0,
        neighbour_height_m=28.0,
        street_width_m=5.0,
        observed_albedo=0.20,
        override_material=RooftopMaterial.REINFORCED_CONCRETE,
    )

    assert result.svf < 0.35
    assert "Terrace Garden" in result.recommended_intervention or "Solar" in result.recommended_intervention


def test_glint_inversion_before_policy_prevents_false_cool_classification():
    """
    Verifies Bug Fix #3: A corrugated metal roof with high glint-inflated observed_albedo
    (e.g. 0.72 due to midday solar specular flash) has glint subtracted FIRST so the
    true diffuse albedo (< 0.65) reaches policy screening rather than falsely returning 'Already Cool'.
    """
    pipeline = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    poly = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])

    result = pipeline.evaluate_building(
        building_id="BLD_SHINY_TIN",
        footprint_polygon=poly,
        height_m=3.0,
        street_width_m=14.0,
        observed_albedo=0.72,  # Inflated by specular sun glint on shiny tin
        override_material=RooftopMaterial.CORRUGATED_METAL,
    )

    assert result.is_specular_glint_removed is True
    assert result.surface_albedo < 0.65
    assert "Anti-Rust Solar Reflective Primer" in result.recommended_intervention
    assert result.effective_cool_area_m2 > 0.0


def test_wgs84_core_erosion_converts_meters_to_degrees():
    """
    Verifies Bug Fix #1: erode_building_core converts 1.0 m into local degrees on WGS84
    footprints instead of eroding by 1.0 degree (~111 km) and wiping out the polygon.
    """
    from openalbedo.core.geometry import erode_building_core

    # ~22m x 22m building footprint in Bhubaneswar WGS84
    poly = Polygon([
        (85.8350, 20.2950),
        (85.8352, 20.2950),
        (85.8352, 20.2952),
        (85.8350, 20.2952),
        (85.8350, 20.2950),
    ])
    eroded = erode_building_core(poly, erosion_distance_meters=1.0)
    assert eroded is not None
    assert not eroded.is_empty
    assert 0.5 * poly.area < eroded.area < poly.area
