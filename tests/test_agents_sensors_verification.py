"""Agent tools (MCP), sensor fusion, spectral libraries, drone imagery and photo verification."""

import io
import math
import numpy as np
import pytest
from PIL import Image

from openalbedo.agent.mcp import get_mcp_tool_definitions, execute_mcp_tool_call
from openalbedo.core.sensor_fusion import fuse_iot_ground_sensor_telemetry, EKFSensorFusionResult
from openalbedo.core.spectral_priors import get_probabilistic_material_prior, ProbabilisticMaterialPrior
from openalbedo.ingestion.drone import process_drone_orthomosaic_patch
from openalbedo.community.verification import verify_cool_roof_photo_attestation, ProofOfCoolingResult


def test_mcp_tool_definitions_and_execution():
    """Verify Model Context Protocol (MCP) tool schema definitions and execution."""
    defs = get_mcp_tool_definitions()
    assert len(defs) >= 3

    tool_names = [d["name"] for d in defs]
    assert "evaluate_building_heat_risk" in tool_names
    assert "calculate_carbon_and_economic_roi" in tool_names
    assert "generate_heatwave_early_warning" in tool_names

    # Test MCP tool call execution
    res = execute_mcp_tool_call(
        tool_name="evaluate_building_heat_risk",
        arguments={
            "building_id": "MCP_BLD_101",
            "coordinates": [[85.82, 20.29], [85.83, 20.29], [85.83, 20.30], [85.82, 20.30]],
            "observed_albedo": 0.20,
        },
    )
    assert res["status"] == "success"
    assert res["building_id"] == "MCP_BLD_101"
    assert res["baseline_indoor_temp_c"] > 30.0


def test_fuse_iot_ground_sensor_telemetry():
    """Verify Extended Kalman Filter (EKF) in-situ IoT ground sensor fusion."""
    ekf = fuse_iot_ground_sensor_telemetry(
        prior_pi_ms=0.33,
        prior_ach=3.0,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        sensor_t_in_c=60.0,  # Sensor reads higher than prior model prediction (~56.9 C)
    )

    assert isinstance(ekf, EKFSensorFusionResult)
    assert ekf.calibrated_pi_ms > 0.33  # EKF adjusted thermal admittance upward
    assert ekf.kalman_gain > 0.0
    assert ekf.calibrated_t_wb_in > 0.0



def test_get_probabilistic_material_prior():
    """Verify ECOSTRESS / USGS spectral material priors and Monte Carlo confidence bounds."""
    prior = get_probabilistic_material_prior("Reinforced Concrete Slab")

    assert isinstance(prior, ProbabilisticMaterialPrior)
    assert prior.u_mat_mean == 3.2
    assert len(prior.confidence_interval_95_u_mat) == 2
    assert prior.confidence_interval_95_u_mat[0] < prior.u_mat_mean < prior.confidence_interval_95_u_mat[1]


def test_process_drone_orthomosaic_patch():
    """Verify 5cm UAV drone orthomosaic image patch ingestion."""
    dummy_img = Image.new("RGB", (256, 256), color=(200, 200, 200))
    buf = io.BytesIO()
    dummy_img.save(buf, format="PNG")
    raw_bytes = buf.getvalue()

    res = process_drone_orthomosaic_patch(raw_bytes, target_gsd_cm=5.0)
    assert res.gsd_cm == 5.0
    assert res.patch_width_px == 256
    assert res.patch_height_px == 256
    assert res.mean_linear_luminance > 0.0


def test_verify_cool_roof_photo_attestation():
    """Verify smartphone photo attestation and Proof-of-Cooling hash generation."""
    white_img = Image.new("RGB", (200, 200), color=(240, 240, 240))  # High-albedo white surface
    buf = io.BytesIO()
    white_img.save(buf, format="JPEG")
    raw_bytes = buf.getvalue()

    proof = verify_cool_roof_photo_attestation(raw_bytes, claimed_albedo=0.80)

    assert isinstance(proof, ProofOfCoolingResult)
    assert proof.verification_status == "VERIFIED_HIGH_ALBEDO"
    assert proof.proof_of_cooling_hash.startswith("poc_")
    assert proof.confidence_score >= 0.50
