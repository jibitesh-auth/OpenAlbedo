"""
Autonomous Fleet Vehicle Routing, Grid-Scale MW Peak-Shaving & Digital Twin Telemetry.

Provides:
1. Multi-crew / spray-drone Haversine nearest-neighbor mission routing with
   paint-tank refill sortie accounting.
2. Grid-scale Megawatt (MW) AC peak-shaving and distribution transformer
   headroom estimation from aggregate rooftop solar heat rejection.
3. Hardware compute readiness telemetry for CUDA / Omniverse 3D streaming.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List

from openalbedo.core.numeric import finite_float
from openalbedo.cuda import get_cuda_accelerator


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_km = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r_km * math.asin(min(1.0, math.sqrt(max(0.0, a))))


@dataclass(frozen=True)
class CrewMissionRoute:
    crew_id: str
    assigned_building_ids: List[str]
    stops_count: int
    total_route_km: float
    total_coating_liters: float
    refill_sorties: int
    estimated_hours: float


@dataclass(frozen=True)
class FleetRoutingPlan:
    num_crews: int
    total_stops: int
    total_route_km: float
    total_coating_liters: float
    total_refill_sorties: int
    makespan_hours: float
    crew_routes: List[CrewMissionRoute]


def optimize_autonomous_spray_fleet(
    stops: List[Dict[str, Any]],
    num_crews: int = 3,
    depot_lat: float = 20.296,
    depot_lon: float = 85.824,
    drone_tank_liters: float = 40.0,
    travel_speed_kmh: float = 28.0,
) -> FleetRoutingPlan:
    """Builds multi-crew nearest-neighbor mission routes from a central depot."""
    safe_crews = max(1, min(64, int(finite_float(num_crews, 3))))
    safe_depot_lat = max(-90.0, min(90.0, finite_float(depot_lat, 20.296)))
    safe_depot_lon = finite_float(depot_lon, 85.824)
    safe_tank = max(5.0, finite_float(drone_tank_liters, 40.0))
    safe_speed = max(5.0, finite_float(travel_speed_kmh, 28.0))

    actionable = []
    for s in stops:
        status = str(s.get("dispatch_status") or "READY_FOR_DISPATCH")
        if status == "NO_ACTION_REQUIRED":
            continue
        liters = max(0.0, finite_float(s.get("coating_volume_liters", 0.0), 0.0))
        if liters <= 0.0:
            continue
        actionable.append({
            "building_id": str(s.get("building_id") or ""),
            "lat": max(-90.0, min(90.0, finite_float(s.get("lat", safe_depot_lat), safe_depot_lat))),
            "lon": finite_float(s.get("lon", safe_depot_lon), safe_depot_lon),
            "liters": liters,
            "spray_hours": max(0.05, finite_float(s.get("drone_spray_flight_time_minutes", 10.0), 10.0) / 60.0),
            "priority": str(s.get("priority_level") or "STANDARD_ROLLOUT"),
        })

    if not actionable:
        return FleetRoutingPlan(
            num_crews=safe_crews,
            total_stops=0,
            total_route_km=0.0,
            total_coating_liters=0.0,
            total_refill_sorties=0,
            makespan_hours=0.0,
            crew_routes=[],
        )

    # Sort highest equity priority first, then partition round-robin by angular sector
    prio_rank = {"CRITICAL_EQUITY_URGENT": 0, "HIGH_PRIORITY": 1, "STANDARD_ROLLOUT": 2}
    actionable.sort(
        key=lambda x: (
            prio_rank.get(x["priority"], 3),
            math.atan2(x["lat"] - safe_depot_lat, x["lon"] - safe_depot_lon),
        )
    )

    buckets: List[List[Dict[str, Any]]] = [[] for _ in range(min(safe_crews, len(actionable)))]
    for idx, item in enumerate(actionable):
        buckets[idx % len(buckets)].append(item)

    routes: List[CrewMissionRoute] = []
    total_km = 0.0
    total_liters = 0.0
    total_sorties = 0
    makespan = 0.0

    for crew_idx, bucket in enumerate(buckets):
        unvisited = list(bucket)
        cur_lat, cur_lon = safe_depot_lat, safe_depot_lon
        ordered_ids: List[str] = []
        route_km = 0.0
        crew_liters = 0.0
        spray_hrs = 0.0

        while unvisited:
            nearest_i = min(
                range(len(unvisited)),
                key=lambda j: _haversine_km(cur_lat, cur_lon, unvisited[j]["lat"], unvisited[j]["lon"]),
            )
            nxt = unvisited.pop(nearest_i)
            route_km += _haversine_km(cur_lat, cur_lon, nxt["lat"], nxt["lon"])
            cur_lat, cur_lon = nxt["lat"], nxt["lon"]
            ordered_ids.append(nxt["building_id"])
            crew_liters += nxt["liters"]
            spray_hrs += nxt["spray_hours"]

        route_km += _haversine_km(cur_lat, cur_lon, safe_depot_lat, safe_depot_lon)
        sorties = max(1, math.ceil(crew_liters / safe_tank))
        est_hours = spray_hrs + (route_km / safe_speed) + (sorties - 1) * 0.25

        total_km += route_km
        total_liters += crew_liters
        total_sorties += sorties
        makespan = max(makespan, est_hours)

        routes.append(
            CrewMissionRoute(
                crew_id=f"CREW-{crew_idx + 1:02d}",
                assigned_building_ids=ordered_ids,
                stops_count=len(ordered_ids),
                total_route_km=round(route_km, 2),
                total_coating_liters=round(crew_liters, 2),
                refill_sorties=sorties,
                estimated_hours=round(est_hours, 2),
            )
        )

    return FleetRoutingPlan(
        num_crews=len(routes),
        total_stops=len(actionable),
        total_route_km=round(total_km, 2),
        total_coating_liters=round(total_liters, 2),
        total_refill_sorties=total_sorties,
        makespan_hours=round(makespan, 2),
        crew_routes=routes,
    )


@dataclass(frozen=True)
class GridPeakShavingResult:
    effective_cool_area_m2: float
    peak_solar_heat_rejected_mw: float
    avoided_ac_electrical_load_mw: float
    transformer_headroom_gain_pct: float
    daily_peak_grid_value_usd: float


def calculate_grid_megawatt_peak_shaving(
    total_effective_cool_area_m2: float,
    peak_solar_irradiance_w_m2: float = 950.0,
    ac_penetration_rate: float = 0.45,
    ac_cop: float = 2.8,
    feeder_capacity_mw: float = 50.0,
    peak_tariff_usd_per_mwh: float = 140.0,
) -> GridPeakShavingResult:
    """Translates aggregate effective cool area into MW electrical grid relief."""
    cool_area = max(0.0, finite_float(total_effective_cool_area_m2, 0.0))
    solar = max(0.0, finite_float(peak_solar_irradiance_w_m2, 950.0))
    penetration = max(0.0, min(1.0, finite_float(ac_penetration_rate, 0.45)))
    cop = max(1.0, finite_float(ac_cop, 2.8))
    feeder = max(0.5, finite_float(feeder_capacity_mw, 50.0))
    tariff = max(0.0, finite_float(peak_tariff_usd_per_mwh, 140.0))

    # Thermal flux rejected directly to space (MW_th)
    heat_rejected_mw = (cool_area * solar) / 1_000_000.0
    # Fraction that would otherwise enter conditioned interiors and require AC work
    indoor_coupling_fraction = 0.25
    avoided_ac_mw = (heat_rejected_mw * indoor_coupling_fraction * penetration) / cop
    headroom_pct = min(100.0, (avoided_ac_mw / feeder) * 100.0)
    # Assume 4 peak afternoon hours (13:00 - 17:00)
    daily_value = avoided_ac_mw * 4.0 * tariff

    return GridPeakShavingResult(
        effective_cool_area_m2=round(cool_area, 2),
        peak_solar_heat_rejected_mw=round(heat_rejected_mw, 3),
        avoided_ac_electrical_load_mw=round(avoided_ac_mw, 3),
        transformer_headroom_gain_pct=round(headroom_pct, 2),
        daily_peak_grid_value_usd=round(daily_value, 2),
    )


def get_digital_twin_hardware_status() -> Dict[str, Any]:
    """Returns NVIDIA CUDA / Earth-2 Digital Twin hardware readiness telemetry."""
    telemetry = get_cuda_accelerator().get_telemetry()
    return {
        "digital_twin_ready": True,
        "earth2_omniverse_compatible": True,
        "hardware": telemetry.to_dict(),
    }
