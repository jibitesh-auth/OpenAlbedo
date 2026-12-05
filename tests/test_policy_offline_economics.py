"""Canyon coating policy, offline map bundles, economics, heatwave forecasts and location privacy."""

import math
import pytest
from pathlib import Path

from openalbedo.models.cnn import RooftopMaterial
from openalbedo.engine.policy import screen_municipal_intervention
from openalbedo.engine.economics import calculate_carbon_and_economic_roi, EconomicROIResult
from openalbedo.ingestion.sovereign import MobileEdgeExporter
from openalbedo.ingestion.weather import fetch_7day_heatwave_forecast, calculate_compound_heatwave_risk
from openalbedo.engine.privacy import apply_differential_spatial_privacy


def test_retroreflective_microprism_canyon_routing():
    """Verify retroreflective micro-prisms are approved in deep urban canyons (SVF < 0.35)."""
    rec = screen_municipal_intervention(
        building_id="BLD_CANYON_001",
        material=RooftopMaterial.REINFORCED_CONCRETE,
        building_height_m=3.0,
        neighbour_height_m=15.0,
        street_width_m=6.0,  # Faces 12 m-taller buildings: roof sky view < 0.35
        current_albedo=0.20,
        allow_retroreflective_in_canyon=True,
    )

    assert rec.is_canyon_trap is True
    assert rec.is_paint_blocked is False
    assert "Retroreflective Micro-Prism" in rec.approved_coating
    assert rec.target_albedo >= 0.65


def test_calculate_carbon_and_economic_roi():
    """Verify carbon credit calculation, energy peak-shaving, and municipal payback."""
    roi = calculate_carbon_and_economic_roi(
        roof_area_m2=100.0,
        baseline_albedo=0.20,
        target_albedo=0.75,
        wet_bulb_relief_c=2.5,
        coating_cost_per_m2_usd=2.50,
        carbon_credit_price_per_tco2e=35.0,
    )

    assert isinstance(roi, EconomicROIResult)
    assert roi.roof_area_m2 == 100.0
    assert roi.effective_cool_area_m2 == 55.0
    assert roi.annual_kwh_energy_saved > 0.0
    assert roi.annual_carbon_offset_tco2e > 0.0
    assert roi.ten_year_carbon_credits_usd > 0.0
    assert roi.payback_period_years > 0.0 and roi.payback_period_years < 10.0


def test_mobile_edge_exporter(tmp_path: Path):
    """Verify mobile edge export of building portfolios for offline Android ops."""
    exporter = MobileEdgeExporter(data_dir=tmp_path)
    res = exporter.export_offline_bundle(
        city_name="Bhubaneswar",
        building_records=[{"id": "B1", "albedo": 0.20}, {"id": "B2", "albedo": 0.75}],
    )

    assert res["status"] == "success"
    assert res["building_count"] == 2
    assert Path(res["bundle_path"]).exists()


def test_fetch_7day_heatwave_forecast():
    """Verify dynamic 7-day heatwave forecasting and compound risk scores."""
    fc = fetch_7day_heatwave_forecast(latitude=20.296, longitude=85.824, base_temp_c=41.5)

    assert len(fc.daily_forecasts) == 7
    assert fc.peak_dry_bulb_c >= 41.5
    assert fc.compound_heat_risk_score >= 0.0
    assert fc.early_warning_level in {"LOW", "MODERATE", "HIGH", "CRITICAL_HEATWAVE_EMERGENCY"}


def test_apply_differential_spatial_privacy():
    """Verify differential spatial privacy noise perturbation."""
    lat, lng = 20.296123, 85.824456

    # Authenticated municipal scoping returns exact coordinates
    auth_lat, auth_lng, is_perturbed = apply_differential_spatial_privacy(lat, lng, is_authenticated_municipal=True)
    assert auth_lat == lat
    assert auth_lng == lng
    assert is_perturbed is False

    # Unauthenticated public request applies noise perturbation
    pub_lat, pub_lng, is_perturbed = apply_differential_spatial_privacy(lat, lng, is_authenticated_municipal=False)
    assert is_perturbed is True
    assert pub_lat != lat or pub_lng != lng
    # Noise should keep coordinates within local ward neighborhood (~0.05 degrees)
    assert abs(pub_lat - lat) < 0.05
    assert abs(pub_lng - lng) < 0.05
