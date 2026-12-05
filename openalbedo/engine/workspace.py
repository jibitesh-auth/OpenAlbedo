"""
Deep Explorer workspace logic: area summaries and budget plans over analysed buildings.

Everything here works on the per-building results returned by /api/v1/explore/area
(one GeoJSON feature per roof). It adds no new physics; it organises the engine's
output into the decisions a city or consultant has to make:

* summarise_area   - how many people are exposed, how hot, what a coating changes
* plan_budget      - which roofs to coat first for a given budget, and what that buys

Occupancy is an explicit, documented assumption (only the room under the roof is
affected by a roof coating), so every figure can be traced back.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional

from openalbedo.core.numeric import finite_float
from openalbedo.engine.planetary_scale import allocate_pareto_municipal_budget

# Floor area per person on the top floor (m2/person). Census-style planning values;
# informal housing is far denser than offices. Used only to weight plans by people.
FLOOR_AREA_PER_PERSON_M2 = {
    "Slum/Informal": 6.0,
    "Residential": 12.0,
    "Commercial/Office": 15.0,
    "Industrial": 40.0,
    "Institutional": 10.0,
}
DEFAULT_FLOOR_AREA_PER_PERSON_M2 = 12.0
# Rule of thumb used throughout OpenAlbedo reports: area-mean near-surface air cooling
# of about 4 C per unit increase in area-mean albedo (Akbari et al.; see Science page).
OUTDOOR_COOLING_PER_ALBEDO_C = 4.0
HEAT_RISK_WET_BULB_C = 32.0


def estimate_top_floor_occupants(area_m2: float, typology: Optional[str] = None) -> int:
    """People in the room(s) directly under the roof. At least 1, at most 400."""
    per_person = FLOOR_AREA_PER_PERSON_M2.get(str(typology or ""), DEFAULT_FLOOR_AREA_PER_PERSON_M2)
    area = max(0.0, finite_float(area_m2, 0.0))
    return int(max(1, min(400, round(area / per_person))))


def _props(item: Dict[str, Any]) -> Dict[str, Any]:
    return item.get("properties", item) if isinstance(item, dict) else {}


def normalise_building(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Map a feature (or its properties) from /explore/area to the fields planning needs."""
    p = _props(item)
    b_id = str(p.get("building_id") or "").strip()
    if not b_id:
        return None
    area = max(0.0, finite_float(p.get("area_m2"), 0.0))
    alb_base = finite_float(p.get("albedo_base"), 0.2)
    alb_cool = finite_float(p.get("albedo_cool"), alb_base)
    blocked = bool(p.get("is_paint_blocked", False))
    eff_cool = 0.0 if blocked else area * max(0.0, alb_cool - alb_base)
    typology = p.get("typology")
    occupants = p.get("occupants")
    if occupants is None:
        occupants = estimate_top_floor_occupants(area, typology)
    return {
        "building_id": b_id,
        "typology": typology,
        "area_m2": area,
        "albedo_base": alb_base,
        "albedo_cool": alb_cool,
        "is_paint_blocked": blocked,
        "effective_cool_area_m2": eff_cool,
        "t_in_base": finite_float(p.get("t_in_base"), float("nan")),
        "t_wb_base": finite_float(p.get("t_wb_base"), float("nan")),
        "relief_t_in": max(0.0, finite_float(p.get("relief_t_in"), 0.0)),
        "relief_t_wb": max(0.0, finite_float(p.get("relief_t_wb"), 0.0)),
        "exceedance": max(0.0, finite_float(p.get("t_wb_base"), 0.0) - HEAT_RISK_WET_BULB_C),
        "occupants": int(max(1, finite_float(occupants, 1))),
    }


def _mean(values: List[float]) -> Optional[float]:
    vals = [v for v in values if math.isfinite(v)]
    return round(sum(vals) / len(vals), 2) if vals else None


def summarise_area(items: Iterable[Dict[str, Any]], study_area_m2: Optional[float] = None) -> Dict[str, Any]:
    rows = [b for b in (normalise_building(i) for i in items) if b is not None]
    eligible = [b for b in rows if not b["is_paint_blocked"] and b["relief_t_in"] > 0.0]
    at_risk = [b for b in rows if math.isfinite(b["t_wb_base"]) and b["t_wb_base"] >= HEAT_RISK_WET_BULB_C]
    total_roof = sum(b["area_m2"] for b in rows)
    eff_cool = sum(b["effective_cool_area_m2"] for b in eligible)
    out: Dict[str, Any] = {
        "buildings": len(rows),
        "eligible_buildings": len(eligible),
        "excluded_buildings": len(rows) - len(eligible),
        "buildings_at_risk": len(at_risk),
        "people_under_roofs": sum(b["occupants"] for b in rows),
        "people_at_risk": sum(b["occupants"] for b in at_risk),
        "roof_area_m2": round(total_roof, 1),
        "mean_t_in_base_c": _mean([b["t_in_base"] for b in rows]),
        "mean_t_wb_base_c": _mean([b["t_wb_base"] for b in rows]),
        "mean_relief_t_in_c": _mean([b["relief_t_in"] for b in eligible]),
        "mean_relief_t_wb_c": _mean([b["relief_t_wb"] for b in eligible]),
        "effective_cool_area_m2": round(eff_cool, 1),
        "heat_risk_threshold_wet_bulb_c": HEAT_RISK_WET_BULB_C,
    }
    if study_area_m2 and study_area_m2 > 0:
        out["study_area_m2"] = round(float(study_area_m2), 1)
        out["outdoor_cooling_all_eligible_c"] = round(OUTDOOR_COOLING_PER_ALBEDO_C * eff_cool / study_area_m2, 3)
    return out


PLAN_STRATEGIES = ("people", "all", "largest", "darkest")
SCENARIO_SHARE = 0.10


def _eligible(b: Dict[str, Any], excluded: set) -> bool:
    return (
        not b["is_paint_blocked"]
        and b["building_id"] not in excluded
        and b["relief_t_in"] > 0.0
        and b["effective_cool_area_m2"] > 0.0
    )


def _scenario_roofs(
    rows: List[Dict[str, Any]], excluded: set, strategy: str, budget: float, cost_per_m2: float
) -> List[Dict[str, Any]]:
    """Scenario I/II/III selection (research plan), optionally capped by a budget."""
    pool = [b for b in rows if _eligible(b, excluded)]
    if strategy == "largest":
        pool.sort(key=lambda b: -b["area_m2"])
        pool = pool[: max(1, math.ceil(SCENARIO_SHARE * len(pool)))] if pool else []
    elif strategy == "darkest":
        pool.sort(key=lambda b: (b["albedo_base"], -b["area_m2"]))
        pool = pool[: max(1, math.ceil(SCENARIO_SHARE * len(pool)))] if pool else []
    if strategy == "all" or budget <= 0:
        return pool
    chosen, spend = [], 0.0
    for b in pool:
        cost = b["area_m2"] * cost_per_m2
        if spend + cost <= budget:
            chosen.append(b)
            spend += cost
    return chosen


def plan_budget(
    items: Iterable[Dict[str, Any]],
    budget: float,
    cost_per_m2: float,
    study_area_m2: Optional[float] = None,
    excluded_ids: Optional[Iterable[str]] = None,
    curve_points: int = 24,
    strategy: str = "people",
) -> Dict[str, Any]:
    """
    Choose roofs for a budget, ranked by people-weighted wet-bulb relief per unit cost
    (allocate_pareto_municipal_budget). Roofs the user excluded, paint-blocked roofs and
    roofs with no benefit are never chosen. `budget` and `cost_per_m2` share one currency.

    Also returns a spend-vs-benefit curve so planners can see diminishing returns.

    ``strategy`` picks the roofs:
      people   - people-weighted relief per cost, up to the budget (default)
      all      - scenario I: every suitable roof (budget ignored)
      largest  - scenario II: the largest 10% of suitable roofs by area
      darkest  - scenario III: the 10% of suitable roofs with the lowest reflectance
    For II and III a budget above zero still caps the spend, in the scenario's order.
    """
    excluded = {str(x) for x in (excluded_ids or [])}
    rows = [b for b in (normalise_building(i) for i in items) if b is not None]
    by_id = {b["building_id"]: b for b in rows}
    candidates = [
        {
            "building_id": b["building_id"],
            "roof_area_m2": b["area_m2"],
            "effective_cool_area_m2": b["effective_cool_area_m2"],
            "indoor_wet_bulb_relief_c": b["relief_t_wb"],
            "indoor_wet_bulb_exceedance_c": b["exceedance"],
            "estimated_occupants": b["occupants"],
            "is_paint_blocked": b["is_paint_blocked"] or b["building_id"] in excluded,
        }
        for b in rows
    ]
    safe_budget = max(0.0, finite_float(budget, 0.0))
    safe_cost = max(0.10, finite_float(cost_per_m2, 2.5))
    strategy = strategy if strategy in PLAN_STRATEGIES else "people"
    if strategy == "people":
        res = allocate_pareto_municipal_budget(candidates, budget_usd=safe_budget, cost_per_m2_usd=safe_cost)
        chosen = [by_id[i] for i in res.selected_building_ids if i in by_id]
        spent = res.allocated_spend_usd
    else:
        chosen = _scenario_roofs(rows, excluded, strategy, safe_budget, safe_cost)
        spent = sum(b["area_m2"] * safe_cost for b in chosen)

    people = sum(b["occupants"] for b in chosen)
    eff = sum(b["effective_cool_area_m2"] for b in chosen)
    plan: Dict[str, Any] = {
        "budget": round(safe_budget, 2),
        "cost_per_m2": round(safe_cost, 2),
        "strategy": strategy,
        "spend": round(spent, 2),
        "budget_used_pct": round(100.0 * spent / safe_budget, 1) if safe_budget > 0 else None,
        "buildings_considered": len(rows),
        "buildings_eligible": sum(1 for c in candidates if not c["is_paint_blocked"] and c["indoor_wet_bulb_relief_c"] > 0 and c["effective_cool_area_m2"] > 0),
        "buildings_selected": len(chosen),
        "selected_building_ids": [b["building_id"] for b in chosen],
        "roof_area_m2": round(sum(b["area_m2"] for b in chosen), 1),
        "people_protected": people,
        "person_degree_relief_wet_bulb": round(sum(b["relief_t_wb"] * b["occupants"] for b in chosen), 1),
        "mean_relief_t_in_c": _mean([b["relief_t_in"] for b in chosen]),
        "mean_relief_t_wb_c": _mean([b["relief_t_wb"] for b in chosen]),
        "effective_cool_area_m2": round(eff, 1),
        "cost_per_person": round(spent / people, 2) if people else None,
    }
    if study_area_m2 and study_area_m2 > 0:
        plan["outdoor_cooling_c"] = round(OUTDOOR_COOLING_PER_ALBEDO_C * eff / study_area_m2, 3)

    # Spend-vs-benefit curve over the full ranked eligible list (ignores the budget cap).
    full = allocate_pareto_municipal_budget(candidates, budget_usd=1e15, cost_per_m2_usd=safe_cost)
    ranked = [by_id[i] for i in full.selected_building_ids if i in by_id]
    curve: List[Dict[str, float]] = []
    if ranked:
        total_cost = sum(b["area_m2"] * safe_cost for b in ranked)
        step = max(1, len(ranked) // max(1, curve_points))
        spend = benefit = 0.0
        ppl = 0
        for idx, b in enumerate(ranked, start=1):
            spend += b["area_m2"] * safe_cost
            benefit += b["relief_t_wb"] * b["occupants"]
            ppl += b["occupants"]
            if idx % step == 0 or idx == len(ranked):
                curve.append({"spend": round(spend, 2), "person_degree_relief": round(benefit, 1), "people": ppl})
        plan["full_programme_cost"] = round(total_cost, 2)
    plan["curve"] = curve
    return plan
