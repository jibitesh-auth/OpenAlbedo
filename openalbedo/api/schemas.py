"""
Pydantic API Schemas and Data Transfer Objects for OpenAlbedo.

Defines strict type contracts for:
1. Single parcel building simulation requests and responses
2. Municipal batch portfolio evaluations (GeoJSON compatible)
3. Cool-roof deployment scenario analysis (Scenarios I, II, III)
"""

from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field


class GeoJSONPolygonGeometry(BaseModel):
    type: str = Field(default="Polygon", description="Geometry type")
    coordinates: List[List[List[float]]] = Field(
        ...,
        description="GeoJSON polygon coordinate rings: [[[lon, lat], ...]] or metric [[[x, y], ...]]",
    )


class BuildingSimulationRequest(BaseModel):
    building_id: str = Field(default="BLD_001", description="Unique parcel identifier")
    geometry: GeoJSONPolygonGeometry = Field(..., description="Building polygon footprint boundary")
    height_m: float = Field(default=6.0, ge=1.0, le=300.0, description="Building height in meters")
    street_width_m: float = Field(default=14.0, ge=1.0, le=100.0, description="Corridor street width in meters")
    observed_albedo: float = Field(default=0.18, ge=0.01, le=1.0, description="Observed satellite rooftop albedo")
    override_material: Optional[str] = Field(
        default=None,
        description="Optional manual substrate override: 'Reinforced Concrete Slab', 'Corrugated Industrial Metal', etc.",
    )
    t_amb: float = Field(default=41.5, ge=-40.0, le=65.0, description="Ambient outdoor air dry-bulb temperature (C)")
    rh_amb: float = Field(default=55.0, ge=1.0, le=100.0, description="Ambient outdoor relative humidity (%)")
    i_solar: float = Field(default=920.0, ge=100.0, le=1400.0, description="Peak incident solar irradiance (W/m2)")
    ach: float = Field(default=3.0, ge=0.1, le=30.0, description="Passive natural ventilation air changes per hour")


class BuildingSimulationResponse(BaseModel):
    building_id: str
    material: str
    material_confidence: float
    roof_area_m2: float
    svf: float
    baseline_albedo: float
    surface_albedo: float
    is_specular_glint_removed: bool
    baseline_indoor_temp_c: float
    baseline_indoor_wet_bulb_c: float
    indoor_wet_bulb_exceedance_c: float
    recommended_intervention: str
    target_albedo: float
    post_retrofit_indoor_temp_c: float
    post_retrofit_indoor_wet_bulb_c: float
    indoor_dry_bulb_relief_c: float
    indoor_wet_bulb_relief_c: float
    effective_cool_area_m2: float
    priority_equity_rank_score: float


class BatchSimulationRequest(BaseModel):
    buildings: List[BuildingSimulationRequest] = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="List of building parcels to evaluate (max 1000 per batch)",
    )
    city_area_m2: Optional[float] = Field(
        default=None,
        description="Total urban boundary area in m2 for calculating citywide ambient air cooling (ACE)",
    )


class ScenarioSummary(BaseModel):
    scenario_id: str
    name: str
    description: str
    buildings_retrofitted_count: int
    total_effective_cool_area_m2: float
    citywide_albedo_increase: float
    citywide_ambient_cooling_c: float
    target_buildings_ids: List[str]


class BatchSimulationResponse(BaseModel):
    total_buildings: int
    results: List[BuildingSimulationResponse]
    citywide_summary: Dict[str, Any]
    scenarios: Dict[str, ScenarioSummary]


class MaterialPriorInfo(BaseModel):
    material: str
    class_id: int
    u_mat_w_m2k: float
    is_specular: bool
    roughness_m: float
    ks: float
    kd: float
    blocks_white_paint: bool
    recommended_intervention: str


class GlobalExploreRequest(BaseModel):
    min_lon: float = Field(..., ge=-180.0, le=180.0)
    min_lat: float = Field(..., ge=-85.0, le=85.0)
    max_lon: float = Field(..., ge=-180.0, le=180.0)
    max_lat: float = Field(..., ge=-85.0, le=85.0)
    t_amb: float = Field(default=41.5, ge=-10.0, le=60.0)
    rh_amb: float = Field(default=55.0, ge=1.0, le=100.0)
    i_solar: float = Field(default=920.0, ge=100.0, le=1400.0)
    target_albedo: float = Field(default=0.72, ge=0.40, le=0.90)
    day_of_year: int = Field(default=135, ge=1, le=366)
    solar_hour: float = Field(default=14.0, ge=5.5, le=19.5)
    max_buildings: int = Field(default=600, ge=1, le=2000)
    source: str = Field(default="auto", description="'auto' | 'overture' | 'osm'")
    use_live_sentinel2: bool = Field(default=True, description="Sample live Sentinel-2 L2A reflectance across viewport")


class VectorBuildingItem(BaseModel):
    building_id: str
    geometry: Dict[str, Any]
    height_m: float = Field(default=6.2, ge=2.0, le=300.0)
    name: Optional[str] = None


class VectorBatchExploreRequest(BaseModel):
    features: List[VectorBuildingItem] = Field(..., max_length=800)
    t_amb: float = Field(default=41.5, ge=-10.0, le=60.0)
    rh_amb: float = Field(default=55.0, ge=1.0, le=100.0)
    i_solar: float = Field(default=920.0, ge=100.0, le=1400.0)
    target_albedo: float = Field(default=0.72, ge=0.40, le=0.90)
    day_of_year: int = Field(default=135, ge=1, le=366)
    solar_hour: float = Field(default=14.0, ge=5.5, le=19.5)
    use_live_sentinel2: bool = Field(default=True, description="Sample live Sentinel-2 L2A reflectance across viewport")


class GlobalGeocodeResponse(BaseModel):
    query: str
    display_name: str
    lat: float
    lon: float
    bbox: List[float]


class LiveCalibrationRequest(BaseModel):
    building_id: str = Field(default="BLD_001")
    geometry: GeoJSONPolygonGeometry
    height_m: float = Field(default=6.0, ge=1.0, le=300.0)
    street_width_m: float = Field(default=14.0, ge=1.0, le=100.0)
    override_material: Optional[str] = Field(default=None)
    t_amb: float = Field(default=41.5, ge=-40.0, le=65.0)
    rh_amb: float = Field(default=55.0, ge=1.0, le=100.0)
    i_solar: float = Field(default=920.0, ge=100.0, le=1400.0)
    lookback_days: int = Field(default=45, ge=5, le=180)
    attempt_sentinel2_cog: bool = Field(default=True)


class LiveCalibrationResponse(BaseModel):
    building_id: str
    calibration_mode: str
    sentinel2_available: bool
    calibrated_albedo: float
    uncalibrated_rgb_luminance: float
    sentinel2_care_albedo: Optional[float]
    shadow_fraction: float
    sentinel2_scenes: List[Dict[str, Any]]
    diagnostic_note: str
    patch_png_base64: str
    simulation: BuildingSimulationResponse


class CommunityPlaceCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    category: str = Field(default="Store / Shop", max_length=60)
    lat: float = Field(..., ge=-85.0, le=85.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    roof_material: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=240)
