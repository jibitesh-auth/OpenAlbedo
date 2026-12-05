"""
Planetary-Scale S2 Heat-Health Equity & Pareto Municipal Budget Allocator.

Solves constrained municipal climate budget allocation across large building
portfolios (1M+ parcels), ranking eligible rooftops by marginal wet-bulb
survivability relief per dollar spent and aggregating hotspots by S2 cell.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

from openalbedo.core.numeric import finite_float


@dataclass(frozen=True)
class ParetoBudgetAllocationResult:
    budget_usd: float
    allocated_spend_usd: float
    budget_utilization_pct: float
    buildings_evaluated: int
    buildings_selected: int
    total_roof_area_selected_m2: float
    total_effective_cool_area_m2: float
    total_occupants_protected: int
    total_person_degree_relief: float
    selected_building_ids: List[str]
    s2_cell_hotspots: List[Dict[str, Any]]


def allocate_pareto_municipal_budget(
    buildings: List[Dict[str, Any]],
    budget_usd: float,
    cost_per_m2_usd: float = 2.50,
    default_occupants_per_building: int = 5,
) -> ParetoBudgetAllocationResult:
    """Selects the Pareto-optimal subset of eligible buildings under a budget cap.

    Ranks candidates by marginal human wet-bulb relief per dollar:
        utility_per_dollar = (wet_bulb_relief_c * (1 + max(0, exceedance_c)) * occupants) / cost_usd

    Paint-blocked roofs and zero-benefit roofs (effective_cool_area_m2 <= 0) are
    strictly excluded so municipal funds are never wasted on PV/green/already-cool roofs.
    """
    safe_budget = max(0.0, finite_float(budget_usd, 0.0))
    safe_cost_m2 = max(0.10, finite_float(cost_per_m2_usd, 2.50))

    candidates = []
    s2_agg: Dict[str, Dict[str, Any]] = {}

    for b in buildings:
        b_id = str(b.get("building_id") or "")
        if not b_id:
            continue
        is_blocked = bool(b.get("is_paint_blocked", False))
        roof_area = max(0.0, finite_float(b.get("roof_area_m2", 0.0), 0.0))
        eff_cool = max(0.0, finite_float(b.get("effective_cool_area_m2", 0.0), 0.0))
        wb_relief = max(0.0, finite_float(b.get("indoor_wet_bulb_relief_c", 0.0), 0.0))
        wb_exc = max(0.0, finite_float(b.get("indoor_wet_bulb_exceedance_c", 0.0), 0.0))
        occupants = max(1, int(finite_float(b.get("estimated_occupants", default_occupants_per_building), default_occupants_per_building)))
        s2_token = str(b.get("s2_cell_token") or "s2_14_default")

        cell = s2_agg.setdefault(
            s2_token,
            {
                "s2_cell_token": s2_token,
                "building_count": 0,
                "eligible_count": 0,
                "total_effective_cool_area_m2": 0.0,
                "max_wet_bulb_exceedance_c": 0.0,
                "selected_count": 0,
            },
        )
        cell["building_count"] += 1
        cell["max_wet_bulb_exceedance_c"] = max(cell["max_wet_bulb_exceedance_c"], round(wb_exc, 2))

        if is_blocked or roof_area <= 0.0 or eff_cool <= 0.0 or wb_relief <= 0.0:
            continue

        cell["eligible_count"] += 1
        cell["total_effective_cool_area_m2"] += eff_cool

        cost = roof_area * safe_cost_m2
        person_degree_relief = wb_relief * occupants
        equity_weighted_utility = person_degree_relief * (1.0 + wb_exc)
        efficiency = equity_weighted_utility / max(1e-6, cost)

        candidates.append({
            "building_id": b_id,
            "s2_cell_token": s2_token,
            "roof_area_m2": roof_area,
            "effective_cool_area_m2": eff_cool,
            "cost_usd": cost,
            "occupants": occupants,
            "person_degree_relief": person_degree_relief,
            "efficiency": efficiency,
        })

    # Sort descending by marginal equity relief per dollar
    candidates.sort(key=lambda c: (-c["efficiency"], c["cost_usd"], c["building_id"]))

    remaining = safe_budget
    selected_ids: List[str] = []
    total_spend = 0.0
    total_area = 0.0
    total_eff_cool = 0.0
    total_occ = 0
    total_pdr = 0.0

    for c in candidates:
        if c["cost_usd"] <= remaining + 1e-9:
            remaining -= c["cost_usd"]
            total_spend += c["cost_usd"]
            total_area += c["roof_area_m2"]
            total_eff_cool += c["effective_cool_area_m2"]
            total_occ += c["occupants"]
            total_pdr += c["person_degree_relief"]
            selected_ids.append(c["building_id"])
            s2_agg[c["s2_cell_token"]]["selected_count"] += 1

    hotspots = sorted(
        (
            {
                **v,
                "total_effective_cool_area_m2": round(v["total_effective_cool_area_m2"], 2),
            }
            for v in s2_agg.values()
        ),
        key=lambda x: (-x["max_wet_bulb_exceedance_c"], -x["total_effective_cool_area_m2"]),
    )

    utilization = (total_spend / safe_budget * 100.0) if safe_budget > 0.0 else 0.0
    return ParetoBudgetAllocationResult(
        budget_usd=round(safe_budget, 2),
        allocated_spend_usd=round(total_spend, 2),
        budget_utilization_pct=round(min(100.0, utilization), 2),
        buildings_evaluated=len(buildings),
        buildings_selected=len(selected_ids),
        total_roof_area_selected_m2=round(total_area, 2),
        total_effective_cool_area_m2=round(total_eff_cool, 2),
        total_occupants_protected=total_occ,
        total_person_degree_relief=round(total_pdr, 2),
        selected_building_ids=selected_ids,
        s2_cell_hotspots=hotspots,
    )
