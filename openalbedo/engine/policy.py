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

from typing import NamedTuple
from openalbedo.models.cnn import RooftopMaterial
from openalbedo.core.geometry import calculate_sky_view_factor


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
) -> InterventionRecommendation:
    """
    Evaluates whether a building parcel is chemically, structurally,
    and geometrically safe for high-albedo coatings.
    """
    svf = calculate_sky_view_factor(building_height_m, street_width_m)
    safe_albedo = max(0.0, min(1.0, float(current_albedo)))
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

    # Rule 2: Deep Urban Canyon Heat Trap (SVF < 0.35)
    # Gated before cool coatings because diffuse reflections trap heat in narrow corridors
    if is_canyon:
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
                f"SVF ({svf:.2f}) < {canyon_svf_threshold:.2f}: Diffuse white paint would bounce "
                "shortwave solar rays into opposing facades, overheating pedestrians at street level."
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
        rationale=f"Flat concrete slab under open sky (SVF={svf:.2f}). Highly cost-effective cool-roof candidate.",
    )
