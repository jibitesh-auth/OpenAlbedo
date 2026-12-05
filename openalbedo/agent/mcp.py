"""
Model Context Protocol (MCP) Server & AI Agent Tool Schema.
Exposes semantic tool definitions and execution handlers following the Model Context Protocol
(MCP) specification, enabling AI agents (such as Google Gemini, Claude, and Android System AI)
to natively query building microclimates, calculate carbon ROIs, and issue early warnings.
"""

import json
from typing import Dict, Any, List
from shapely.geometry import Polygon

from openalbedo.core.numeric import finite_float
from openalbedo.engine.pipeline import OpenAlbedoPipeline
from openalbedo.engine.economics import calculate_carbon_and_economic_roi
from openalbedo.ingestion.weather import fetch_7day_heatwave_forecast
from openalbedo.models.cnn import RooftopMaterial


_MCP_PIPELINE: OpenAlbedoPipeline | None = None


def _get_mcp_pipeline() -> OpenAlbedoPipeline:
    global _MCP_PIPELINE
    if _MCP_PIPELINE is None:
        _MCP_PIPELINE = OpenAlbedoPipeline(backbone="mobilenet_v3_small")
    return _MCP_PIPELINE


_MATERIAL_ALIASES = {
    "concrete": RooftopMaterial.REINFORCED_CONCRETE,
    "metal": RooftopMaterial.CORRUGATED_METAL,
    "tile": RooftopMaterial.CLAY_TILE,
    "green": RooftopMaterial.GREEN_ROOF,
    "green roof": RooftopMaterial.GREEN_ROOF,
    "cool": RooftopMaterial.COOL_MEMBRANE,
    "pv": RooftopMaterial.SOLAR_PV_ARRAY,
    "solar": RooftopMaterial.SOLAR_PV_ARRAY,
}


def resolve_material(material: Any) -> RooftopMaterial:
    """Resolve an agent-supplied material to a RooftopMaterial.

    Accepts exact enum values, enum names, case-insensitive matches and a small
    alias table. Unknown strings raise ValueError so the caller can return an
    explicit error rather than silently evaluating the wrong substrate.
    """
    if isinstance(material, RooftopMaterial):
        return material
    raw = str(material).strip()
    lowered = raw.lower()
    for member in RooftopMaterial:
        if raw == member.value or lowered == member.value.lower() or lowered == member.name.lower():
            return member
    if lowered in _MATERIAL_ALIASES:
        return _MATERIAL_ALIASES[lowered]
    valid = ", ".join(m.value for m in RooftopMaterial)
    raise ValueError(f"Unknown material '{material}'. Valid values: {valid}")


def get_mcp_tool_definitions() -> List[Dict[str, Any]]:
    """
    Returns MCP-compliant JSON schema tool definitions for AI agents.
    """
    return [
        {
            "name": "evaluate_building_heat_risk",
            "description": "Simulates indoor wet-bulb temperature stress and dry-bulb relief for a building footprint.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "building_id": {"type": "string"},
                    "coordinates": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}},
                        "description": "List of [longitude, latitude] coordinate pairs forming the building polygon.",
                    },
                    "height_m": {"type": "number", "default": 6.0},
                    "street_width_m": {"type": "number", "default": 12.0},
                    "observed_albedo": {"type": "number", "default": 0.20},
                    "material": {
                        "type": "string",
                        "default": "Reinforced Concrete Slab",
                        "enum": [m.value for m in RooftopMaterial],
                        "description": "Rooftop substrate. Unknown values are rejected, never silently mapped to concrete.",
                    },
                },
                "required": ["building_id", "coordinates"],
            },
        },
        {
            "name": "calculate_carbon_and_economic_roi",
            "description": "Computes Paris Agreement Article 6.4 carbon credits (tCO2e), kWh grid savings, and payback period.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "roof_area_m2": {"type": "number", "exclusiveMinimum": 0},
                    "baseline_albedo": {"type": "number", "default": 0.20, "minimum": 0.0, "maximum": 1.0},
                    "target_albedo": {"type": "number", "default": 0.75, "minimum": 0.0, "maximum": 1.0},
                    "wet_bulb_relief_c": {"type": "number", "default": 2.5},
                },
                "required": ["roof_area_m2"],
            },
        },
        {
            "name": "generate_heatwave_early_warning",
            "description": "Fetches 7-day multi-day heatwave forecast and calculates compound risk scores.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "latitude": {"type": "number"},
                    "longitude": {"type": "number"},
                },
                "required": ["latitude", "longitude"],
            },
        },
    ]


def _execute_mcp_tool_call_impl(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """
    Executes requested MCP tool call and returns structured result payload for the AI agent.
    """
    if tool_name == "evaluate_building_heat_risk":
        b_id = str(arguments.get("building_id") or "AGENT_BLD_01")
        coords = arguments.get("coordinates", [[85.82, 20.29], [85.83, 20.29], [85.83, 20.30], [85.82, 20.30]])
        height = max(1.0, finite_float(arguments.get("height_m"), 6.0))
        width = max(1.0, finite_float(arguments.get("street_width_m"), 12.0))
        albedo = max(0.0, min(1.0, finite_float(arguments.get("observed_albedo"), 0.20)))
        mat_str = arguments.get("material", "Reinforced Concrete Slab")

        try:
            mat_enum = resolve_material(mat_str)
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}

        try:
            poly = Polygon(coords)
            if poly.is_empty or poly.area <= 0.0:
                return {"status": "error", "message": "Invalid or degenerate building polygon coordinates."}
        except Exception as exc:
            return {"status": "error", "message": f"Invalid building polygon coordinates: {exc}"}
        pipeline = _get_mcp_pipeline()
        assessment = pipeline.evaluate_building(
            building_id=b_id,
            footprint_polygon=poly,
            height_m=height,
            street_width_m=width,
            observed_albedo=albedo,
            override_material=mat_enum,
        )

        return {
            "status": "success",
            "building_id": assessment.building_id,
            "material": assessment.material.value,
            "baseline_indoor_temp_c": assessment.baseline_indoor_temp_c,
            "baseline_indoor_wet_bulb_c": assessment.baseline_indoor_wet_bulb_c,
            "recommended_intervention": assessment.recommended_intervention,
            "indoor_dry_bulb_relief_c": assessment.indoor_dry_bulb_relief_c,
            "s2_cell_token": assessment.s2_cell_token,
        }

    elif tool_name == "calculate_carbon_and_economic_roi":
        area = float(arguments.get("roof_area_m2", 100.0))
        b_alb = float(arguments.get("baseline_albedo", 0.20))
        t_alb = float(arguments.get("target_albedo", 0.75))
        relief = float(arguments.get("wet_bulb_relief_c", 2.5))

        roi = calculate_carbon_and_economic_roi(
            roof_area_m2=area,
            baseline_albedo=b_alb,
            target_albedo=t_alb,
            wet_bulb_relief_c=relief,
        )
        return {
            "status": "success",
            "roof_area_m2": roi.roof_area_m2,
            "annual_carbon_offset_tco2e": roi.annual_carbon_offset_tco2e,
            "annual_kwh_energy_saved": roi.annual_kwh_energy_saved,
            "ten_year_carbon_credits_usd": roi.ten_year_carbon_credits_usd,
            "payback_period_years": roi.payback_period_years,
        }

    elif tool_name == "generate_heatwave_early_warning":
        lat = float(arguments.get("latitude", 20.296))
        lon = float(arguments.get("longitude", 85.824))
        fc = fetch_7day_heatwave_forecast(latitude=lat, longitude=lon)
        return {
            "status": "success",
            "latitude": fc.latitude,
            "longitude": fc.longitude,
            "peak_dry_bulb_c": fc.peak_dry_bulb_c,
            "peak_wet_bulb_c": fc.peak_wet_bulb_c,
            "compound_heat_risk_score": fc.compound_heat_risk_score,
            "early_warning_level": fc.early_warning_level,
        }

    else:
        return {"status": "error", "message": f"Unknown tool: '{tool_name}'"}


def execute_mcp_tool_call(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Public MCP boundary: invalid numeric arguments become structured errors."""
    try:
        return _execute_mcp_tool_call_impl(tool_name, arguments)
    except (TypeError, ValueError, OverflowError) as exc:
        return {"status": "error", "message": f"Invalid arguments for {tool_name}: {exc}"}
