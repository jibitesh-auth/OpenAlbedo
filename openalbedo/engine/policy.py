"""
Municipal Decision Router & Intervention Compatibility Engine.

This module implements the municipal intervention screening rules
derived by Ankita Singh and Jibitesh Kumar Mishra in Research Update #14:
- Chemical and structural surface compatibility
- Sky View Factor (SVF) canyon heat trapping overrides
- Human survivability triage (Indoor Wet-Bulb Stress Exceedance)
- Scenario prioritization:
  - Scenario I: Full implementation across all buildings
  - Scenario II: Efficiency implementation (Top 10% largest buildings)
  - Scenario III: Equity implementation (Top 10% highest wet-bulb stress)
"""

from typing import NamedTuple, Optional
from openalbedo.models.cnn import RooftopMaterial
from openalbedo.core.geometry import calculate_roof_sky_view_factor
from openalbedo.core.numeric import finite_float


class InterventionRecommendation(NamedTuple):
    building_id: str
    material: RooftopMaterial
    svf: float
    is_canyon_trap: bool
    approved_coating: str
    target_albedo: float
    is_paint_blocked: bool
    policy_action: str
    rationale: str


def screen_municipal_intervention(
    building_id: str,
    material: RooftopMaterial,
    building_height_m: float,
    street_width_m: float,
    current_albedo: float,
    canyon_svf_threshold: float = 0.35,
    allow_retroreflective_in_canyon: bool = False,
    neighbour_height_m: Optional[float] = None,
) -> InterventionRecommendation:
    """
    Evaluates whether a building parcel is chemically, structurally,
    and geometrically safe for high-albedo coatings.
    Where SVF < 0.35 in deep urban canyons, diffuse white paint is blocked.
    When allow_retroreflective_in_canyon is enabled, directional retroreflective micro-prisms
    (which bounce rays skyward along the incident vector) are approved.

    `svf` is the ROOF sky view factor (equation review, Dec 2026): what the roof itself
    sees, from its height, the facing buildings' height and the street width. It feeds
    both the canyon gate and the roof's longwave loss in CRIMS. When neighbour heights
    are unknown the neighbours are taken as level with the roof, so svf = 1.
    """
    neighbour = building_height_m if neighbour_height_m is None else neighbour_height_m
    svf = calculate_roof_sky_view_factor(building_height_m, neighbour, street_width_m)
    safe_albedo = max(0.0, min(1.0, finite_float(current_albedo, 0.20)))
    is_canyon = svf < canyon_svf_threshold

    # Rule 1: Living Green Roofs / Existing Gardens
    if material == RooftopMaterial.GREEN_ROOF:
        return InterventionRecommendation(
            building_id=building_id,
            material=material,
            svf=svf,
            is_canyon_trap=is_canyon,
            approved_coating="None (Preserve Living Plants)",
            target_albedo=safe_albedo,
            is_paint_blocked=True,
            policy_action="Credit Existing Passive Evapotranspiration",
            rationale="Substrate is living vegetation. White paint strictly blocked to prevent destroying plant canopy.",
        )

    # Rule 1b: Solar PV arrays generate electricity and must never be coated/painted,
    # including under the canyon retroreflective exception.
    if material == RooftopMaterial.SOLAR_PV_ARRAY:
        return InterventionRecommendation(
            building_id=building_id,
            material=material,
            svf=svf,
            is_canyon_trap=is_canyon,
            approved_coating="None (Preserve Solar PV Array)",
            target_albedo=safe_albedo,
            is_paint_blocked=True,
            policy_action="Credit Existing Renewable Generation",
            rationale="Surface is a photovoltaic array. Coating would damage generation capacity; preserve the asset.",
        )

    # Rule 2: Deep Urban Canyon Heat Trap (SVF < 0.35)
    if is_canyon:
        if allow_retroreflective_in_canyon:
            target_a = max(safe_albedo, 0.68)
            return InterventionRecommendation(
                building_id=building_id,
                material=material,
                svf=svf,
                is_canyon_trap=True,
                approved_coating="Retroreflective Micro-Prism Coating (Directional Sky Bounce)",
                target_albedo=target_a,
                is_paint_blocked=False,
                policy_action="Deploy Directional Retroreflective Coating",
                rationale=(
                    f"Roof sky view {svf:.2f} < {canyon_svf_threshold:.2f}: diffuse white paint blocked, "
                    "retroreflective micro-prisms approved to send sunlight back toward the sky."
                ),
            )
        else:
            return InterventionRecommendation(
                building_id=building_id,
                material=material,
                svf=svf,
                is_canyon_trap=True,
                approved_coating="Terrace Garden / Solar PV Pergola / Retroreflective Micro-Prisms",
                target_albedo=safe_albedo,
                is_paint_blocked=True,
                policy_action="Redirect to Non-Scattering Heat Mitigation",
                rationale=(
                    f"Roof sky view {svf:.2f} < {canyon_svf_threshold:.2f}: taller buildings across the "
                    "street would receive sunlight reflected by white paint."
                ),
            )



    # Rule 3a: Already High-Albedo Roof (>= 0.65)
    if safe_albedo >= 0.65:
        return InterventionRecommendation(
            building_id=building_id,
            material=material,
            svf=svf,
            is_canyon_trap=False,
            approved_coating="None (Already Cool)",
            target_albedo=safe_albedo,
            is_paint_blocked=True,
            policy_action="Maintenance & Inspection",
            rationale="Current albedo is already high (>=0.65). No intervention required.",
        )

    # Rule 3b: Weathered / Soiled Cool Membrane (< 0.65) -> Recoat / Clean
    if material == RooftopMaterial.COOL_MEMBRANE:
        return InterventionRecommendation(
            building_id=building_id,
            material=material,
            svf=svf,
            is_canyon_trap=False,
            approved_coating="Clean / Recoat Cool Elastomeric Membrane",
            target_albedo=max(safe_albedo, 0.85),
            is_paint_blocked=False,
            policy_action="Restore Weathered Cool Membrane",
            rationale=f"Cool membrane has weathered (albedo={safe_albedo:.2f} < 0.65). Recoating restores high reflectance.",
        )

    # Rule 4: Corrugated Industrial Metal / Tin
    if material == RooftopMaterial.CORRUGATED_METAL:
        return InterventionRecommendation(
            building_id=building_id,
            material=material,
            svf=svf,
            is_canyon_trap=False,
            approved_coating="Anti-Rust Solar Reflective Primer or Solar PV Canopy",
            target_albedo=max(safe_albedo, 0.70),
            is_paint_blocked=False,
            policy_action="Deploy Anti-Corrosive Cool Coating",
            rationale="Water-based latex paint blocked (causes rust/peeling). Prescribed anti-rust reflective primer.",
        )

    # Rule 5: Clay / Terracotta Tile
    if material == RooftopMaterial.CLAY_TILE:
        return InterventionRecommendation(
            building_id=building_id,
            material=material,
            svf=svf,
            is_canyon_trap=False,
            approved_coating="NIR-Reflective Transparent Cool Glaze",
            target_albedo=max(safe_albedo, 0.60),
            is_paint_blocked=False,
            policy_action="Apply Heritage-Preserving Infrared Glaze",
            rationale="Standard white paint blocked to protect architectural heritage. Prescribed NIR-reflective glaze.",
        )

    # Rule 6: Reinforced Concrete Slab (Open Sky)
    return InterventionRecommendation(
        building_id=building_id,
        material=material,
        svf=svf,
        is_canyon_trap=False,
        approved_coating="Elastomeric Acrylic Reflective Coating / Broken China Mosaic",
        target_albedo=max(safe_albedo, 0.75),
        is_paint_blocked=False,
        policy_action="Priority Cool Roof Intervention",
        rationale=f"Flat concrete roof with open sky view ({svf:.2f}). Cost-effective cool-roof candidate.",
    )
