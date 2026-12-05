"""Spectral unmixing, soiling decay, vision backbones, the 24-hour indoor model and S2 cells."""

import math
import numpy as np
import pytest
import torch
from shapely.geometry import Polygon

from openalbedo.core.radiometry import (
    spectral_unmixing_albedo,
    care_soiling_and_aod_decay,
)
from openalbedo.core.crims import (
    simulate_24h_transient_indoor_microclimate,
    CRIMS24HourResult,
)
from openalbedo.models.cnn import (
    FoundationVisionClassifier,
    MATERIAL_PRIORS,
    create_material_classifier,
    _normalize_backbone_name,
)
from openalbedo.engine.pipeline import (
    OpenAlbedoPipeline,
    compute_s2_cell_token,
)


def test_spectral_unmixing_albedo():
    """Verify spectral-spatial unmixing prevents false NIR/SWIR hallucinations."""
    rgb = np.ones((10, 10, 3), dtype=np.float64) * 0.5
    lo_albedo = np.ones((10, 10), dtype=np.float64) * 0.20

    unmixed = spectral_unmixing_albedo(rgb, lo_albedo)
    assert unmixed.shape == (10, 10)
    assert np.all(unmixed >= 0.0) and np.all(unmixed <= 1.0)
    # Average unmixed reflectance should closely match low-res energy budget
    assert math.isclose(float(np.mean(unmixed)), 0.20, abs_tol=0.05)


def test_care_soiling_and_aod_decay():
    """Verify CARE soiling degradation and AOD atmospheric extinction decay."""
    delta_days = [0.0, 30.0, 60.0, 90.0]
    aods = [0.1, 0.4, 0.8, 1.2]
    sars = [0.0, 0.2, 0.5, 0.8]

    norm_weights, soiling_factors = care_soiling_and_aod_decay(
        delta_days_list=delta_days,
        aod_list=aods,
        sar_moisture_list=sars,
        k_soiling=0.003,
    )

    assert len(norm_weights) == 4
    assert len(soiling_factors) == 4
    # Weights must sum to 1.0
    assert math.isclose(float(np.sum(norm_weights)), 1.0, abs_tol=1e-5)
    # Day 0 weight must exceed Day 90 weight (causal recency)
    assert norm_weights[0] > norm_weights[3]
    # Soiling factor must decay over time
    assert soiling_factors[0] > soiling_factors[3]


def test_foundation_vision_classifier():
    """Verify Foundation Vision Classifier (GeoSAM / ViT backbone)."""
    model = create_material_classifier(backbone="foundation_vit", pretrained=False)
    assert isinstance(model, FoundationVisionClassifier)

    dummy_patch = torch.randn(2, 3, 256, 256)
    out = model(dummy_patch)
    assert out.shape[1] == len(MATERIAL_PRIORS)



def test_simulate_24h_transient_indoor_microclimate():
    """Verify 24-hour transient RC network indoor microclimate simulation."""
    res = simulate_24h_transient_indoor_microclimate(
        albedo=0.18,
        u_mat=50.0,  # Corrugated tin
        t_amb_peak=41.5,
        rh_amb_peak=55.0,
        i_solar_peak=950.0,
        ach_day=3.0,
        ach_night=0.8,
    )

    assert isinstance(res, CRIMS24HourResult)
    assert len(res.hourly_t_in) == 24
    assert len(res.hourly_t_wb_in) == 24
    assert res.t_in_peak_day > 40.0
    assert res.t_wb_in_nocturnal_11pm > 0.0
    assert res.nocturnal_wet_bulb_stress_exceedance >= 0.0


def test_s2_cell_token_and_pipeline_integration():
    """Verify S2 spatial indexing token calculation and pipeline evaluation."""
    poly = Polygon([(85.82, 20.29), (85.83, 20.29), (85.83, 20.30), (85.82, 20.30)])
    token = compute_s2_cell_token(poly, level=14)
    assert token.startswith("s2_14_")

    pipeline = OpenAlbedoPipeline(backbone="mobilenet_v3_small")
    assessment = pipeline.evaluate_building(
        building_id="BLD_TEST_001",
        footprint_polygon=poly,
        observed_albedo=0.18,
    )

    assert assessment.s2_cell_token.startswith("s2_14_")
    assert assessment.nocturnal_11pm_wet_bulb_c >= 0.0
    assert assessment.soiling_degradation_factor == 1.0
