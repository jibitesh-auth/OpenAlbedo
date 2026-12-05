"""
Tests for:
1. Backend robustness fixes (finite_float guards, ERA5 init, drone/work-order/privacy)
2. NVIDIA CUDA C++ / Numba / NumPy batch CRIMS, canyon, and Cook-Torrance parity
3. Planetary-Scale Pareto Budget Allocator & S2 hotspot aggregation
4. Autonomous Spray-Drone Fleet Routing & Grid-Scale MW Peak-Shaving
5. FastAPI /api/v1/scale/* endpoints
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
from fastapi.testclient import TestClient

from openalbedo.api.app import app
from openalbedo.api import deps as api_deps
from openalbedo.core.crims import (
    calc_effective_exterior_dissipation,
    simulate_building_thermodynamics,
    simulate_era5_diurnal_time_series,
)
from openalbedo.core.geometry import calculate_canyon_3d_radiation_bounces
from openalbedo.core.glint import calc_albedo_cooling_effectiveness, calc_peak_solar_irradiance
from openalbedo.core.radiometry import calculate_dynamic_soiling_and_monsoon_washoff, care_soiling_and_aod_decay
from openalbedo.core.sensor_fusion import fuse_iot_ground_sensor_telemetry
from openalbedo.cuda import get_cuda_accelerator
from openalbedo.engine.fleet_grid import (
    calculate_grid_megawatt_peak_shaving,
    get_digital_twin_hardware_status,
    optimize_autonomous_spray_fleet,
)
from openalbedo.engine.planetary_scale import allocate_pareto_municipal_budget
from openalbedo.engine.privacy import apply_differential_spatial_privacy
from openalbedo.engine.work_orders import generate_building_work_order
from openalbedo.storage.auth import AuthenticatedUser


def test_core_finite_guards_handle_none_and_nan():
    h = calc_effective_exterior_dissipation(svf=None, v_wind="invalid")  # type: ignore[arg-type]
    assert math.isfinite(h) and h > 0.0

    res = simulate_building_thermodynamics(
        albedo=float("nan"),
        u_mat=3.2,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        cos_theta_z=0.95,
        days_soiled=None,  # type: ignore[arg-type]
        rainfall_mm=float("nan"),
        svf=None,  # type: ignore[arg-type]
    )
    assert math.isfinite(res.t_in) and math.isfinite(res.t_wb_in) and math.isfinite(res.t_wb_night_11pm)

    w, s = care_soiling_and_aod_decay([0.0, float("nan"), 10.0], [0.2, None, 0.4])  # type: ignore[list-item]
    assert np.all(np.isfinite(w)) and np.isclose(np.sum(w), 1.0)
    assert np.all(np.isfinite(s))

    soiled = calculate_dynamic_soiling_and_monsoon_washoff(0.75, 30.0, rainfall_mm=float("nan"))
    assert 0.0 < soiled <= 0.75

    assert calc_peak_solar_irradiance(None) == 0.0  # type: ignore[arg-type]
    assert calc_albedo_cooling_effectiveness(100.0, float("nan")) == 0.0

    esc, trap = calculate_canyon_3d_radiation_bounces(10.0, 12.0, float("nan"), float("nan"), float("nan"))
    assert math.isfinite(esc) and math.isfinite(trap)

    ekf = fuse_iot_ground_sensor_telemetry(0.33, 3.0, 41.5, 55.0, 900.0, float("nan"))
    assert math.isfinite(ekf.calibrated_pi_ms) and math.isfinite(ekf.calibrated_t_wb_in)

    lat, lon, perturbed = apply_differential_spatial_privacy(float("nan"), float("nan"))
    assert perturbed is True and math.isfinite(lat) and math.isfinite(lon)

    wo = generate_building_work_order("bld-nan", float("nan"), "High-Albedo Cool Coating", 1.5, 2.0)
    assert math.isfinite(wo.roof_area_m2) and wo.roof_area_m2 >= 5.0


def test_era5_diurnal_initializes_from_first_record():
    cold_records = [
        SimpleNamespace(hour=h, dry_bulb_c=10.0, relative_humidity_pct=60.0, solar_irradiance_w_m2=0.0)
        for h in range(4)
    ]
    res = simulate_era5_diurnal_time_series(0.30, 3.2, cold_records)
    assert res.hourly_t_in[0] < 15.0


def test_cuda_accelerator_batch_crims_matches_scalar_reference():
    acc = get_cuda_accelerator()
    albedos = np.array([0.18, 0.35, 0.75, 0.22], dtype=np.float64)
    u_mats = np.array([50.0, 3.2, 2.5, 2.0], dtype=np.float64)
    svfs = np.array([0.85, 0.70, 0.95, 0.40], dtype=np.float64)
    roofs = np.array([20.0, 120.0, 450.0, 80.0], dtype=np.float64)
    heights = np.array([2.6, 3.0, 3.5, 2.8], dtype=np.float64)
    achs = np.array([3.0, 3.0, 2.5, 3.5], dtype=np.float64)

    batch = acc.batch_crims(
        albedo=albedos,
        u_mat=u_mats,
        svf=svfs,
        a_roof=roofs,
        height=heights,
        ach=achs,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        cos_theta_z=0.95,
    )
    assert batch["count"] == 4
    assert batch["backend"] in {
        "cuda_native",
        "numba_cuda",
        "torch_cuda",
        "numba_cpu_parallel",
        "numpy_vectorized",
    }

    for i in range(4):
        sim_roof = max(1.0, float(roofs[i]))
        a_wall = 4.0 * math.sqrt(sim_roof) * float(heights[i])
        ref = simulate_building_thermodynamics(
            albedo=float(albedos[i]),
            u_mat=float(u_mats[i]),
            t_amb=41.5,
            rh_amb=55.0,
            i_solar=920.0,
            cos_theta_z=0.95,
            a_roof=sim_roof,
            height=float(heights[i]),
            a_wall=a_wall,
            a_floor=sim_roof,
            ach=float(achs[i]),
            svf=float(svfs[i]),
        )
        assert abs(float(batch["pi_ms"][i]) - ref.pi_ms) < 1e-6
        assert abs(float(batch["t_in"][i]) - ref.t_in) < 1e-5
        assert abs(float(batch["t_wb_in"][i]) - ref.t_wb_in) < 1e-5

    empty = acc.batch_crims(
        albedo=np.array([]),
        u_mat=np.array([]),
        svf=np.array([]),
        a_roof=np.array([]),
        height=np.array([]),
        ach=np.array([]),
    )
    assert empty["count"] == 0

    canyon_res = acc.batch_canyon_bounces(
        svf=np.array([0.25, 0.80]),
        roof_albedo=np.array([0.20, 0.75]),
        wall_albedo=np.array([0.30, 0.25]),
        i_solar=950.0,
        max_bounces=4,
    )
    assert canyon_res["count"] == 2
    assert float(canyon_res["escaped_w_m2"][1]) > float(canyon_res["escaped_w_m2"][0])

    glint_res = acc.batch_cook_torrance(
        alpha_base=np.array([0.75, 0.20]),
        roughness_m=np.array([0.15, 0.15]),
        ks=np.array([0.65, 0.65]),
        n_dot_l=np.array([0.92, 0.0]),
        n_dot_v=np.array([0.95, 0.95]),
        n_dot_h=np.array([0.99, 0.99]),
        v_dot_h=np.array([0.99, 0.99]),
    )
    assert glint_res["count"] == 2
    assert float(glint_res["i_spec"][0]) > 0.0
    assert float(glint_res["alpha_surface"][0]) < 0.75
    assert float(glint_res["i_spec"][1]) == 0.0


def test_pareto_budget_allocator_excludes_blocked_and_maximizes_relief():
    buildings = [
        {
            "building_id": "b-pv",
            "roof_area_m2": 100.0,
            "effective_cool_area_m2": 0.0,
            "indoor_wet_bulb_relief_c": 0.0,
            "indoor_wet_bulb_exceedance_c": 2.5,
            "is_paint_blocked": True,
            "s2_cell_token": "s2_14_a",
            "estimated_occupants": 10,
        },
        {
            "building_id": "b-slum-tin",
            "roof_area_m2": 40.0,
            "effective_cool_area_m2": 22.0,
            "indoor_wet_bulb_relief_c": 2.4,
            "indoor_wet_bulb_exceedance_c": 3.1,
            "is_paint_blocked": False,
            "s2_cell_token": "s2_14_a",
            "estimated_occupants": 8,
        },
        {
            "building_id": "b-concrete-large",
            "roof_area_m2": 200.0,
            "effective_cool_area_m2": 80.0,
            "indoor_wet_bulb_relief_c": 0.8,
            "indoor_wet_bulb_exceedance_c": 0.9,
            "is_paint_blocked": False,
            "s2_cell_token": "s2_14_b",
            "estimated_occupants": 6,
        },
    ]
    res = allocate_pareto_municipal_budget(buildings, budget_usd=150.0, cost_per_m2_usd=2.50)
    assert res.selected_building_ids == ["b-slum-tin"]
    assert res.allocated_spend_usd == 100.0
    assert res.total_occupants_protected == 8
    assert res.s2_cell_hotspots[0]["s2_cell_token"] == "s2_14_a"


def test_fleet_routing_and_grid_peak_shaving():
    stops = [
        {
            "building_id": "b-blocked",
            "lat": 20.30,
            "lon": 85.82,
            "coating_volume_liters": 0.0,
            "dispatch_status": "NO_ACTION_REQUIRED",
        },
        {
            "building_id": "b-1",
            "lat": 20.30,
            "lon": 85.82,
            "coating_volume_liters": 50.0,
            "priority_level": "CRITICAL_EQUITY_URGENT",
        },
        {
            "building_id": "b-2",
            "lat": 20.31,
            "lon": 85.83,
            "coating_volume_liters": 30.0,
            "priority_level": "HIGH_PRIORITY",
        },
    ]
    plan = optimize_autonomous_spray_fleet(stops, num_crews=2, drone_tank_liters=40.0)
    assert plan.total_stops == 2
    assert plan.total_coating_liters == 80.0
    assert plan.total_refill_sorties >= 2
    assert plan.makespan_hours > 0.0

    grid = calculate_grid_megawatt_peak_shaving(total_effective_cool_area_m2=1_000_000.0)
    assert grid.peak_solar_heat_rejected_mw == 950.0
    assert grid.avoided_ac_electrical_load_mw > 30.0
    assert grid.daily_peak_grid_value_usd > 0.0

    dt_status = get_digital_twin_hardware_status()
    assert dt_status["digital_twin_ready"] is True
    assert "active_backend" in dt_status["hardware"]


def test_scale_api_endpoints():
    client = TestClient(app)

    hw = client.get("/api/v1/scale/hardware")
    assert hw.status_code == 200
    assert hw.json()["earth2_omniverse_compatible"] is True
    assert hw.json()["hardware"]["crossover_thresholds"]["steady_state_min_buildings"] == 10000
    assert hw.json()["hardware"]["crossover_thresholds"]["transient_24h_min_buildings"] == 2000

    grid = client.post("/api/v1/scale/grid-peak-shaving", json={"total_effective_cool_area_m2": 500000.0})
    assert grid.status_code == 200
    assert grid.json()["peak_solar_heat_rejected_mw"] > 0.0

    # Auth required for compute & municipal scale endpoints
    unauth = client.post(
        "/api/v1/scale/cuda-batch-crims",
        json={"buildings": [{"albedo": 0.2, "u_mat": 50.0}]},
    )
    assert unauth.status_code == 401

    officer = AuthenticatedUser(
        user_id="usr-scale-1",
        email="scale@bmc.gov.in",
        full_name="Scale Officer",
        role="municipal_officer",
        jurisdiction="BMC-ALL",
        department="Climate",
        designation="Officer",
        employee_id="EMP-SCALE-1",
        is_active=True,
    )
    app.dependency_overrides[api_deps.require_authenticated_user] = lambda: officer
    try:
        batch_res = client.post(
            "/api/v1/scale/cuda-batch-crims",
            json={"buildings": [{"albedo": 0.18, "u_mat": 50.0}, {"albedo": 0.75, "u_mat": 2.5}]},
        )
        assert batch_res.status_code == 200
        data = batch_res.json()
        assert data["count"] == 2
        assert data["results"][0]["t_wb_in_c"] > data["results"][1]["t_wb_in_c"]

        pareto_res = client.post(
            "/api/v1/scale/pareto-budget",
            json={
                "budget_usd": 500.0,
                "buildings": [
                    {
                        "building_id": "bld-1",
                        "roof_area_m2": 50.0,
                        "effective_cool_area_m2": 25.0,
                        "indoor_wet_bulb_relief_c": 2.0,
                        "indoor_wet_bulb_exceedance_c": 2.5,
                    }
                ],
            },
        )
        assert pareto_res.status_code == 200
        assert pareto_res.json()["buildings_selected"] == 1

        batch_24h = client.post(
            "/api/v1/scale/cuda-batch-24h",
            json={"buildings": [{"albedo": 0.18, "u_mat": 3.2}, {"albedo": 0.78, "u_mat": 3.2}]},
        )
        assert batch_24h.status_code == 200
        b24_data = batch_24h.json()
        assert b24_data["count"] == 2
        assert b24_data["results"][0]["t_wb_in_peak_day_c"] > b24_data["results"][1]["t_wb_in_peak_day_c"]
    finally:
        app.dependency_overrides.clear()


def test_cuda_24h_transient_parity_counterfactual_and_kernel_source():
    from pathlib import Path
    from types import SimpleNamespace
    import pytest
    from openalbedo.core.crims import (
        calc_assembly_conductance,
        simulate_24h_transient_indoor_microclimate,
        simulate_era5_diurnal_time_series,
    )
    from openalbedo.ingestion.change_detection import detect_rooftop_change_and_staleness
    from openalbedo.ingestion.weather import fetch_7day_heatwave_forecast
    from openalbedo.agent.mcp import execute_mcp_tool_call
    from openalbedo.cuda.accelerator import CudaAccelerator

    acc = CudaAccelerator()

    # 1. Parity between batch_crims_24h_transient and scalar simulate_24h_transient_indoor_microclimate
    scalar_dark = simulate_24h_transient_indoor_microclimate(albedo=0.18, u_mat=3.2)
    scalar_cool = simulate_24h_transient_indoor_microclimate(albedo=0.78, u_mat=3.2)
    batch_24 = acc.batch_crims_24h_transient(
        albedo=np.array([0.18, 0.78]),
        u_mat=np.array([3.2, 3.2]),
    )
    assert batch_24["count"] == 2
    assert abs(float(batch_24["t_in_peak_day"][0]) - scalar_dark.t_in_peak_day) < 0.05
    assert abs(float(batch_24["t_wb_in_nocturnal_11pm"][1]) - scalar_cool.t_wb_in_nocturnal_11pm) < 0.05

    # 2. Counterfactual retrofit relief
    cf = acc.batch_counterfactual_retrofit(
        albedo_baseline=np.array([0.15, 0.80]),
        u_mat=np.array([50.0, 2.5]),
        svf=np.array([0.85, 0.90]),
        a_roof=np.array([40.0, 60.0]),
        height=np.array([3.0, 4.0]),
        ach=np.array([3.0, 3.0]),
        target_albedo=0.75,
    )
    assert float(cf["wet_bulb_relief_c"][0]) > 1.0
    assert float(cf["wet_bulb_relief_c"][1]) == 0.0

    # 3. Regression: inf/nan handling & mismatched lengths in CudaAccelerator
    inf_res = acc.batch_crims(
        albedo=np.array([float("inf"), float("-inf")]),
        u_mat=np.array([3.2, 3.2]),
        svf=np.array([0.85, 0.85]),
        a_roof=np.array([40.0, 40.0]),
        height=np.array([3.0, 3.0]),
        ach=np.array([3.0, 3.0]),
        t_amb=-257.14,
    )
    assert np.all(np.isfinite(inf_res["t_wb_in"]))

    with pytest.raises(ValueError, match="length mismatch"):
        acc.batch_crims(
            albedo=np.array([0.2, 0.3]),
            u_mat=np.array([3.2]),
            svf=np.array([0.85, 0.85]),
            a_roof=np.array([40.0, 40.0]),
            height=np.array([3.0, 3.0]),
            ach=np.array([3.0, 3.0]),
        )

    # 4. Regression: None / NaN / polar edge cases across core, ingestion, fleet, MCP
    assert calc_assembly_conductance(None, 10.0) == 0.0  # type: ignore[arg-type]
    era_res = simulate_era5_diurnal_time_series(
        0.2,
        3.2,
        [SimpleNamespace(hour=None, dry_bulb_c=None, relative_humidity_pct=None, solar_irradiance_w_m2=None)],
    )
    assert len(era_res.hourly_t_in) == 1

    chg = detect_rooftop_change_and_staleness("b1", float("nan"), photo_attestation_albedo=float("nan"))
    assert chg.basemap_observed_albedo == 0.20
    assert chg.photo_attestation_albedo is None

    polar = fetch_7day_heatwave_forecast(80.0, 15.0, base_temp_c=-10.0, base_rh=60.0)
    assert polar.peak_dry_bulb_c < 0.0

    plan = optimize_autonomous_spray_fleet([], num_crews=None)  # type: ignore[arg-type]
    assert plan.num_crews == 3

    mcp_err = execute_mcp_tool_call("evaluate_building_heat_risk", {"building_id": "x", "coordinates": [[0.0, 0.0]]})
    assert mcp_err["status"] == "error"

    # 5. Verify CUDA C++ source has no duplicate d_pi declaration and defines launch_crims_24h_batch
    cu_src = Path("openalbedo/cuda/crims_kernels.cu").read_text(encoding="utf-8")
    assert cu_src.count("*d_pi = nullptr") == 1
    assert "launch_crims_24h_batch" in cu_src
    assert "cudaGetLastError()" in cu_src

    # 6. Verify PCIe crossover threshold logic
    assert acc.should_use_gpu(100, workload="steady") is False
    assert acc.should_use_gpu(100, workload="24h") is False


def test_s2_spatial_cache_and_async_job_queue():
    import time
    from openalbedo.storage.cache import S2SpatialCache, get_spatial_cache
    from openalbedo.ingestion.weather import fetch_7day_heatwave_forecast

    cache = S2SpatialCache(max_entries=32, default_ttl_seconds=60.0)
    cache.set("ns", "k1", {"val": 42})
    assert cache.get("ns", "k1") == {"val": 42}
    assert cache.get("ns", "missing") is None
    stats = cache.stats()
    assert stats["hits"] == 1
    assert stats["misses"] == 1

    # Weather forecast populates global spatial cache
    get_spatial_cache().clear()
    f1 = fetch_7day_heatwave_forecast(20.296, 85.824)
    f2 = fetch_7day_heatwave_forecast(20.296, 85.824)
    assert f1 == f2
    assert get_spatial_cache().stats()["hits"] >= 1

    client = TestClient(app)
    cache_ep = client.get("/api/v1/scale/cache-stats")
    assert cache_ep.status_code == 200
    assert "hit_rate_pct" in cache_ep.json()

    officer = AuthenticatedUser(
        user_id="usr-scale-job",
        email="job@bmc.gov.in",
        full_name="Job Officer",
        role="municipal_officer",
        jurisdiction="BMC-ALL",
        department="Climate",
        designation="Officer",
        employee_id="EMP-JOB-1",
        is_active=True,
    )
    app.dependency_overrides[api_deps.require_authenticated_user] = lambda: officer
    try:
        submit = client.post(
            "/api/v1/scale/jobs/batch-24h",
            json={"buildings": [{"albedo": 0.18, "u_mat": 3.2}, {"albedo": 0.78, "u_mat": 3.2}]},
        )
        assert submit.status_code == 200
        job_id = submit.json()["job_id"]

        polled = None
        for _ in range(30):
            resp = client.get(f"/api/v1/scale/jobs/{job_id}")
            assert resp.status_code == 200
            polled = resp.json()
            if polled["status"] == "completed":
                break
            time.sleep(0.05)

        assert polled is not None
        assert polled["status"] == "completed"
        assert polled["result"]["count"] == 2
        assert client.get("/api/v1/scale/jobs/nonexistent").status_code == 404
    finally:
        app.dependency_overrides.clear()
