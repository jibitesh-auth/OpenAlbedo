"""
FastAPI Router for Planetary-Scale Optimization, CUDA Acceleration & Grid/Fleet Planning.
"""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from openalbedo.api.deps import require_permission
from openalbedo.cuda import get_cuda_accelerator
from openalbedo.engine.fleet_grid import (
    calculate_grid_megawatt_peak_shaving,
    get_digital_twin_hardware_status,
    optimize_autonomous_spray_fleet,
)
from openalbedo.engine.jobs import get_scale_job_queue
from openalbedo.engine.planetary_scale import allocate_pareto_municipal_budget
from openalbedo.storage.auth import AuthenticatedUser
from openalbedo.storage.cache import get_spatial_cache

router = APIRouter(prefix="/api/v1/scale", tags=["Planetary Scale & CUDA Engine"])


class CudaBatchBuildingItem(BaseModel):
    albedo: float = Field(0.20, ge=0.0, le=1.0, allow_inf_nan=False)
    u_mat: float = Field(3.2, gt=0.0, le=200.0, allow_inf_nan=False)
    svf: float = Field(0.85, ge=0.0, le=1.0, allow_inf_nan=False)
    a_roof: float = Field(50.0, ge=1.0, le=1_000_000.0, allow_inf_nan=False)
    height: float = Field(3.0, ge=2.0, le=300.0, allow_inf_nan=False)
    ach: float = Field(3.0, ge=0.0, le=30.0, allow_inf_nan=False)


class CudaBatchSimRequest(BaseModel):
    buildings: List[CudaBatchBuildingItem] = Field(..., min_length=1, max_length=10000)
    t_amb: float = Field(41.5, ge=-50.0, le=70.0, allow_inf_nan=False)
    rh_amb: float = Field(55.0, ge=1.0, le=100.0, allow_inf_nan=False)
    i_solar: float = Field(920.0, ge=0.0, le=1500.0, allow_inf_nan=False)
    cos_theta_z: float = Field(0.95, ge=0.0, le=1.0, allow_inf_nan=False)


class ParetoBudgetItem(BaseModel):
    building_id: str = Field(..., min_length=1, max_length=120)
    roof_area_m2: float = Field(..., ge=0.0, le=5_000_000.0, allow_inf_nan=False)
    effective_cool_area_m2: float = Field(..., ge=0.0, le=5_000_000.0, allow_inf_nan=False)
    indoor_wet_bulb_relief_c: float = Field(0.0, ge=0.0, le=30.0, allow_inf_nan=False)
    indoor_wet_bulb_exceedance_c: float = Field(0.0, ge=0.0, le=30.0, allow_inf_nan=False)
    is_paint_blocked: bool = False
    s2_cell_token: str = Field("s2_14_default", max_length=64)
    estimated_occupants: int = Field(5, ge=1, le=50000)


class ParetoBudgetRequest(BaseModel):
    budget_usd: float = Field(..., ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    cost_per_m2_usd: float = Field(2.50, gt=0.0, le=500.0, allow_inf_nan=False)
    buildings: List[ParetoBudgetItem] = Field(..., min_length=1, max_length=5000)


class GridPeakShavingRequest(BaseModel):
    total_effective_cool_area_m2: float = Field(..., ge=0.0, le=1e10, allow_inf_nan=False)
    peak_solar_irradiance_w_m2: float = Field(950.0, ge=0.0, le=1500.0, allow_inf_nan=False)
    ac_penetration_rate: float = Field(0.45, ge=0.0, le=1.0, allow_inf_nan=False)
    ac_cop: float = Field(2.8, ge=1.0, le=10.0, allow_inf_nan=False)
    feeder_capacity_mw: float = Field(50.0, gt=0.0, le=100_000.0, allow_inf_nan=False)


class FleetStopItem(BaseModel):
    building_id: str = Field(..., min_length=1, max_length=120)
    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    coating_volume_liters: float = Field(..., ge=0.0, le=1_000_000.0, allow_inf_nan=False)
    drone_spray_flight_time_minutes: float = Field(10.0, ge=0.0, le=10_000.0, allow_inf_nan=False)
    priority_level: str = Field("STANDARD_ROLLOUT", max_length=64)
    dispatch_status: str = Field("READY_FOR_DISPATCH", max_length=64)


class FleetRouteRequest(BaseModel):
    num_crews: int = Field(3, ge=1, le=64)
    depot_lat: float = Field(20.296, ge=-90.0, le=90.0, allow_inf_nan=False)
    depot_lon: float = Field(85.824, ge=-180.0, le=180.0, allow_inf_nan=False)
    stops: List[FleetStopItem] = Field(..., min_length=1, max_length=2000)


class CudaBatch24hItem(BaseModel):
    albedo: float = Field(0.20, ge=0.0, le=1.0, allow_inf_nan=False)
    u_mat: float = Field(3.2, gt=0.0, le=200.0, allow_inf_nan=False)


class CudaBatch24hRequest(BaseModel):
    buildings: List[CudaBatch24hItem] = Field(..., min_length=1, max_length=10000)
    t_amb_peak: float = Field(41.5, ge=-50.0, le=70.0, allow_inf_nan=False)
    rh_amb_peak: float = Field(55.0, ge=1.0, le=100.0, allow_inf_nan=False)
    i_solar_peak: float = Field(950.0, ge=0.0, le=1500.0, allow_inf_nan=False)
    ach_day: float = Field(3.0, ge=0.0, le=30.0, allow_inf_nan=False)
    ach_night: float = Field(0.8, ge=0.0, le=30.0, allow_inf_nan=False)
    c_thermal_mass: float = Field(120000.0, ge=1000.0, le=10_000_000.0, allow_inf_nan=False)


@router.get("/hardware")
def scale_hardware_telemetry():
    """Returns NVIDIA CUDA & parallel physics acceleration telemetry."""
    return get_digital_twin_hardware_status()


@router.get("/cache-stats")
def scale_cache_stats():
    """Returns S2-cell spatial & weather TTL cache hit/miss telemetry."""
    return get_spatial_cache().stats()


@router.post("/cuda-batch-crims")
def run_cuda_batch_crims(
    payload: CudaBatchSimRequest,
    _user: AuthenticatedUser = Depends(require_permission("building:analyze")),
):
    """Runs high-throughput CUDA/Numba-accelerated CRIMS across a batch of buildings."""
    import numpy as np

    acc = get_cuda_accelerator()
    n = len(payload.buildings)
    res = acc.batch_crims(
        albedo=np.array([b.albedo for b in payload.buildings], dtype=np.float64),
        u_mat=np.array([b.u_mat for b in payload.buildings], dtype=np.float64),
        svf=np.array([b.svf for b in payload.buildings], dtype=np.float64),
        a_roof=np.array([b.a_roof for b in payload.buildings], dtype=np.float64),
        height=np.array([b.height for b in payload.buildings], dtype=np.float64),
        ach=np.array([b.ach for b in payload.buildings], dtype=np.float64),
        t_amb=payload.t_amb,
        rh_amb=payload.rh_amb,
        i_solar=payload.i_solar,
        cos_theta_z=payload.cos_theta_z,
    )
    return {
        "backend": res["backend"],
        "count": n,
        "elapsed_ms": res["elapsed_ms"],
        "mean_t_in_c": round(float(np.mean(res["t_in"])), 2),
        "mean_t_wb_in_c": round(float(np.mean(res["t_wb_in"])), 2),
        "max_t_wb_in_c": round(float(np.max(res["t_wb_in"])), 2),
        "results": [
            {
                "pi_ms": round(float(res["pi_ms"][i]), 4),
                "t_in_c": round(float(res["t_in"][i]), 2),
                "rh_in_pct": round(float(res["rh_in"][i]), 2),
                "t_wb_in_c": round(float(res["t_wb_in"][i]), 2),
                "delta_t_wb_in_c": round(float(res["delta_t_wb_in"][i]), 2),
            }
            for i in range(n)
        ],
    }


@router.post("/pareto-budget")
def run_pareto_budget_allocation(
    payload: ParetoBudgetRequest,
    _user: AuthenticatedUser = Depends(require_permission("municipal:read")),
):
    """Computes Pareto-optimal cool-roof budget allocation across S2 cells."""
    res = allocate_pareto_municipal_budget(
        buildings=[b.model_dump() for b in payload.buildings],
        budget_usd=payload.budget_usd,
        cost_per_m2_usd=payload.cost_per_m2_usd,
    )
    return {
        "budget_usd": res.budget_usd,
        "allocated_spend_usd": res.allocated_spend_usd,
        "budget_utilization_pct": res.budget_utilization_pct,
        "buildings_evaluated": res.buildings_evaluated,
        "buildings_selected": res.buildings_selected,
        "total_roof_area_selected_m2": res.total_roof_area_selected_m2,
        "total_effective_cool_area_m2": res.total_effective_cool_area_m2,
        "total_occupants_protected": res.total_occupants_protected,
        "total_person_degree_relief": res.total_person_degree_relief,
        "selected_building_ids": res.selected_building_ids,
        "s2_cell_hotspots": res.s2_cell_hotspots,
    }


@router.post("/grid-peak-shaving")
def run_grid_peak_shaving(payload: GridPeakShavingRequest):
    """Computes citywide MW electrical peak-shaving & transformer headroom relief."""
    res = calculate_grid_megawatt_peak_shaving(
        total_effective_cool_area_m2=payload.total_effective_cool_area_m2,
        peak_solar_irradiance_w_m2=payload.peak_solar_irradiance_w_m2,
        ac_penetration_rate=payload.ac_penetration_rate,
        ac_cop=payload.ac_cop,
        feeder_capacity_mw=payload.feeder_capacity_mw,
    )
    return {
        "effective_cool_area_m2": res.effective_cool_area_m2,
        "peak_solar_heat_rejected_mw": res.peak_solar_heat_rejected_mw,
        "avoided_ac_electrical_load_mw": res.avoided_ac_electrical_load_mw,
        "transformer_headroom_gain_pct": res.transformer_headroom_gain_pct,
        "daily_peak_grid_value_usd": res.daily_peak_grid_value_usd,
    }


@router.post("/fleet-route")
def run_fleet_route_optimizer(
    payload: FleetRouteRequest,
    _user: AuthenticatedUser = Depends(require_permission("municipal:write")),
):
    """Optimizes multi-crew autonomous spray-drone / paint-crew routes."""
    plan = optimize_autonomous_spray_fleet(
        stops=[s.model_dump() for s in payload.stops],
        num_crews=payload.num_crews,
        depot_lat=payload.depot_lat,
        depot_lon=payload.depot_lon,
    )
    return {
        "num_crews": plan.num_crews,
        "total_stops": plan.total_stops,
        "total_route_km": plan.total_route_km,
        "total_coating_liters": plan.total_coating_liters,
        "total_refill_sorties": plan.total_refill_sorties,
        "makespan_hours": plan.makespan_hours,
        "crew_routes": [
            {
                "crew_id": r.crew_id,
                "assigned_building_ids": r.assigned_building_ids,
                "stops_count": r.stops_count,
                "total_route_km": r.total_route_km,
                "total_coating_liters": r.total_coating_liters,
                "refill_sorties": r.refill_sorties,
                "estimated_hours": r.estimated_hours,
            }
            for r in plan.crew_routes
        ],
    }


@router.post("/cuda-batch-24h")
def run_cuda_batch_24h(
    payload: CudaBatch24hRequest,
    _user: AuthenticatedUser = Depends(require_permission("building:analyze")),
):
    """Runs GPU/Numba-accelerated 24-hour diurnal RC thermal mass simulation across N buildings."""
    import numpy as np

    acc = get_cuda_accelerator()
    n = len(payload.buildings)
    res = acc.batch_crims_24h_transient(
        albedo=np.array([b.albedo for b in payload.buildings], dtype=np.float64),
        u_mat=np.array([b.u_mat for b in payload.buildings], dtype=np.float64),
        t_amb_peak=payload.t_amb_peak,
        rh_amb_peak=payload.rh_amb_peak,
        i_solar_peak=payload.i_solar_peak,
        ach_day=payload.ach_day,
        ach_night=payload.ach_night,
        c_thermal_mass=payload.c_thermal_mass,
    )
    return {
        "backend": res["backend"],
        "count": n,
        "elapsed_ms": res["elapsed_ms"],
        "mean_t_wb_peak_c": round(float(np.mean(res["t_wb_in_peak_day"])), 2),
        "mean_t_wb_11pm_c": round(float(np.mean(res["t_wb_in_nocturnal_11pm"])), 2),
        "results": [
            {
                "t_in_peak_day_c": round(float(res["t_in_peak_day"][i]), 2),
                "t_wb_in_peak_day_c": round(float(res["t_wb_in_peak_day"][i]), 2),
                "t_wb_in_nocturnal_11pm_c": round(float(res["t_wb_in_nocturnal_11pm"][i]), 2),
                "nocturnal_exceedance_c": round(float(res["nocturnal_exceedance"][i]), 2),
            }
            for i in range(n)
        ],
    }


@router.post("/jobs/batch-24h")
def enqueue_cuda_batch_24h_job(
    payload: CudaBatch24hRequest,
    _user: AuthenticatedUser = Depends(require_permission("building:analyze")),
):
    """Enqueues an asynchronous 24-hour diurnal RC batch simulation job."""
    import numpy as np

    def _run() -> dict:
        acc = get_cuda_accelerator()
        res = acc.batch_crims_24h_transient(
            albedo=np.array([b.albedo for b in payload.buildings], dtype=np.float64),
            u_mat=np.array([b.u_mat for b in payload.buildings], dtype=np.float64),
            t_amb_peak=payload.t_amb_peak,
            rh_amb_peak=payload.rh_amb_peak,
            i_solar_peak=payload.i_solar_peak,
            ach_day=payload.ach_day,
            ach_night=payload.ach_night,
            c_thermal_mass=payload.c_thermal_mass,
        )
        return {
            "backend": res["backend"],
            "count": res["count"],
            "elapsed_ms": res["elapsed_ms"],
            "mean_t_wb_peak_c": round(float(np.mean(res["t_wb_in_peak_day"])), 2),
            "mean_t_wb_11pm_c": round(float(np.mean(res["t_wb_in_nocturnal_11pm"])), 2),
        }

    job = get_scale_job_queue().submit("cuda_batch_24h", _run)
    return job.to_dict()


@router.get("/jobs/{job_id}")
def get_scale_job_status(
    job_id: str,
    _user: AuthenticatedUser = Depends(require_permission("building:analyze")),
):
    """Polls status and summary results for an asynchronous scale simulation job."""
    job = get_scale_job_queue().get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job.to_dict()
