"""
Autonomous Work Order & Paint Fleet Dispatch Engine.

Closes the loop between satellite software simulations and real-world physical execution:
Calculates required coating volume (liters), paint supply-chain cost, labor hours,
autonomous spray drone flight plans, and priority dispatch schedules based on
indoor wet-bulb equity rankings.
"""

import math
from typing import NamedTuple, List, Optional, Dict, Any

from openalbedo.core.numeric import finite_float


class WorkOrder(NamedTuple):
    work_order_id: str
    building_id: str
    priority_level: str                # "CRITICAL_EQUITY_URGENT" | "HIGH_PRIORITY" | "STANDARD_ROLLOUT"
    recommended_coating_type: str       # "Elastomeric_High_Albedo" | "Mosaic_Tiles" | "Directional_RetroReflective"
    roof_area_m2: float
    coating_volume_liters: float
    estimated_material_cost_usd: float
    estimated_labor_hours: float
    drone_spray_flight_time_minutes: float
    indoor_wet_bulb_relief_c: float
    dispatch_status: str                # "READY_FOR_DISPATCH" | "DISPATCHED" | "COMPLETED"


class MunicipalFleetDispatchSummary(NamedTuple):
    total_buildings: int
    total_roof_area_m2: float
    total_coating_liters: float
    total_cost_usd: float
    total_drone_flight_hours: float
    total_wet_bulb_relief_person_degrees: float
    work_orders: List[WorkOrder]


def generate_building_work_order(
    building_id: str,
    roof_area_m2: float,
    recommended_intervention: str,
    indoor_wet_bulb_relief_c: float,
    indoor_wet_bulb_exceedance_c: float,
    coating_coverage_m2_per_liter: float = 3.5,
    cost_per_liter_usd: float = 4.50,
    drone_spray_rate_m2_per_min: float = 12.0,
) -> WorkOrder:
    """
    Generates an actionable physical work order for a single building parcel.
    """
    area = max(5.0, finite_float(roof_area_m2, 20.0))
    relief = finite_float(indoor_wet_bulb_relief_c, 0.0)
    exceedance = finite_float(indoor_wet_bulb_exceedance_c, 0.0)

    intervention_l = recommended_intervention.lower()
    no_action = (
        not intervention_l.strip()
        or intervention_l.strip().startswith("none")
        or "preserve" in intervention_l
        or "maintain" in intervention_l
        or "already cool" in intervention_l
    )
    if no_action:
        # Policy has explicitly blocked coatings (PV arrays, living roofs,
        # already-reflective membranes). Ordering paint or drone time here
        # would damage the asset and waste municipal budget.
        total_liters = 0.0
        material_cost = 0.0
        labor_hours = 0.0
        drone_mins = 0.0
        dispatch_status = "NO_ACTION_REQUIRED"
        coating_type = "None"
        priority = "NO_ACTION_REQUIRED"
    else:
        # 2 coats required for optimal albedo retention
        total_liters = round((area * 2.0) / max(0.5, coating_coverage_m2_per_liter), 2)
        material_cost = round(total_liters * max(0.1, cost_per_liter_usd), 2)
        labor_hours = round(area / 15.0, 2)  # ~15 m2/hour manual application
        drone_mins = round(area / max(1.0, drone_spray_rate_m2_per_min), 2)
        dispatch_status = "READY_FOR_DISPATCH"
        if exceedance >= 2.0 or relief >= 2.0:
            priority = "CRITICAL_EQUITY_URGENT"
        elif exceedance >= 1.0 or relief >= 1.0:
            priority = "HIGH_PRIORITY"
        else:
            priority = "STANDARD_ROLLOUT"

    if not no_action:
        if "Retro-Reflective" in recommended_intervention or "Retroreflective" in recommended_intervention:
            coating_type = "Directional_RetroReflective"
        elif "Mosaic" in recommended_intervention:
            coating_type = "Mosaic_Tiles"
        else:
            coating_type = "Elastomeric_High_Albedo"

    work_order_id = f"WO-{building_id[:12]}-{int(area)}"

    return WorkOrder(
        work_order_id=work_order_id,
        building_id=building_id,
        priority_level=priority,
        recommended_coating_type=coating_type,
        roof_area_m2=round(area, 2),
        coating_volume_liters=total_liters,
        estimated_material_cost_usd=material_cost,
        estimated_labor_hours=labor_hours,
        drone_spray_flight_time_minutes=drone_mins,
        indoor_wet_bulb_relief_c=round(relief, 2),
        dispatch_status=dispatch_status,
    )


def generate_municipal_fleet_dispatch(
    assessments: List[Any],
    cost_per_liter_usd: float = 4.50,
) -> MunicipalFleetDispatchSummary:
    """
    Generates a full municipal batch work order dispatch payload across an entire building index.
    """
    work_orders = []
    total_area = 0.0
    total_liters = 0.0
    total_cost = 0.0
    total_drone_mins = 0.0
    total_person_relief = 0.0

    for a in assessments:
        b_id = getattr(a, "building_id", "bld_unknown")
        # Physical roof area drives paint/labor/drone quantities. effective_cool_area_m2
        # is a benefit metric (area × albedo delta) and would under-order materials.
        area = getattr(a, "roof_area_m2", None)
        if area is None or float(area) <= 0:
            area = getattr(a, "effective_cool_area_m2", 50.0)
        area = float(area)
        interv = getattr(a, "recommended_intervention", "High-Albedo Cool Coating")
        wb_relief = getattr(a, "indoor_wet_bulb_relief_c", 1.5)
        wb_exc = getattr(a, "indoor_wet_bulb_exceedance_c", 1.5)

        wo = generate_building_work_order(
            building_id=b_id,
            roof_area_m2=area,
            recommended_intervention=interv,
            indoor_wet_bulb_relief_c=wb_relief,
            indoor_wet_bulb_exceedance_c=wb_exc,
            cost_per_liter_usd=cost_per_liter_usd,
        )
        work_orders.append(wo)

        total_area += wo.roof_area_m2
        total_liters += wo.coating_volume_liters
        total_cost += wo.estimated_material_cost_usd
        total_drone_mins += wo.drone_spray_flight_time_minutes
        total_person_relief += wo.indoor_wet_bulb_relief_c

    # Sort work orders so CRITICAL_EQUITY_URGENT comes first
    priority_map = {"CRITICAL_EQUITY_URGENT": 0, "HIGH_PRIORITY": 1, "STANDARD_ROLLOUT": 2}
    work_orders.sort(key=lambda w: (priority_map.get(w.priority_level, 3), -w.indoor_wet_bulb_relief_c))

    return MunicipalFleetDispatchSummary(
        total_buildings=len(work_orders),
        total_roof_area_m2=round(total_area, 2),
        total_coating_liters=round(total_liters, 2),
        total_cost_usd=round(total_cost, 2),
        total_drone_flight_hours=round(total_drone_mins / 60.0, 2),
        total_wet_bulb_relief_person_degrees=round(total_person_relief, 2),
        work_orders=work_orders,
    )
