"""Model quantization, thermal infrared fusion, comfort standards, alerts and carbon ledgers."""

import math
import pytest
from pathlib import Path

from openalbedo.models.quantization import export_model_to_int8_onnx, QuantizationExportResult
from openalbedo.ingestion.thermal_tir import fetch_orbital_thermal_infrared_pass, SpaceborneTIRResult
from openalbedo.core.thermal_standards import calculate_international_thermal_standards, ThermalStandardsComplianceResult
from openalbedo.api.notifications import dispatch_emergency_heatwave_broadcast, EmergencyBroadcastResult
from openalbedo.engine.carbon_ledger import export_verra_vm0042_carbon_ledger, CarbonLedgerExportResult


def test_export_model_to_int8_onnx(tmp_path: Path):
    """Verify INT8 model quantization export for Android AICore on-device NPU runtime."""
    res = export_model_to_int8_onnx(backbone="mobilenet_v3_small", output_dir=tmp_path)

    assert isinstance(res, QuantizationExportResult)
    assert res.export_format in {"onnx_int8", "torchscript_int8"}
    assert res.quantized_size_mb > 0.0
    assert Path(res.output_path).exists()


def test_fetch_orbital_thermal_infrared_pass():
    """Verify spaceborne Thermal Infrared (TIR) ECOSTRESS / Landsat-9 LST cross-calibration."""
    tir = fetch_orbital_thermal_infrared_pass(
        latitude=20.296,
        longitude=85.824,
        simulated_roof_temp_c=52.0,
        observed_lst_celsius=50.1,
    )

    assert isinstance(tir, SpaceborneTIRResult)
    assert tir.satellite_mission == "NASA_ECOSTRESS"
    assert tir.observed_lst_celsius == pytest.approx(50.1)
    assert tir.is_tir_calibrated is True


def test_calculate_international_thermal_standards():
    """Verify ASHRAE 55 PMV/PPD and ISO 7243 WBGT heat stress compliance metrics."""
    std = calculate_international_thermal_standards(t_in_c=42.0, rh_in_pct=50.0)

    assert isinstance(std, ThermalStandardsComplianceResult)
    assert std.ashrae_55_pmv > 0.0
    assert std.iso_7243_wbgt_c > 30.0
    assert std.iso_7243_risk_category in {"HIGH", "EXTREME_HEAT_STRESS"}


def test_dispatch_emergency_heatwave_broadcast():
    """Verify automated emergency WebPush / FCM alert broadcast queue."""
    bc = dispatch_emergency_heatwave_broadcast(
        ward_id="WARD_12_BHUBANESWAR",
        warning_level="CRITICAL_HEATWAVE_EMERGENCY",
        recipient_tokens=["fcm_token_01", "fcm_token_02"],
    )

    assert isinstance(bc, EmergencyBroadcastResult)
    assert bc.recipients_count == 2
    assert bc.broadcast_status == "DISPATCHED"


def test_export_verra_vm0042_carbon_ledger():
    """Verify Verra VM0042 & Paris Agreement Article 6.2 carbon asset ledger generation."""
    buildings = [
        {"roof_area_m2": 100.0, "baseline_albedo": 0.20, "target_albedo": 0.75},
        {"roof_area_m2": 200.0, "baseline_albedo": 0.18, "target_albedo": 0.70},
    ]
    ledger = export_verra_vm0042_carbon_ledger(city_name="Bhubaneswar", building_assessments=buildings)

    assert isinstance(ledger, CarbonLedgerExportResult)
    assert ledger.standard_methodology == "VERRA_VM0042"
    assert ledger.total_buildings_retrofitted == 2
    assert ledger.annual_tco2e_offsets > 0.0
    assert ledger.ledger_hash.startswith("vm0042_")
