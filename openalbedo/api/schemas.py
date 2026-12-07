"""
Pydantic API Schemas and Data Transfer Objects for OpenAlbedo.

Defines strict type contracts for:
1. Single parcel building simulation requests and responses
2. Municipal batch portfolio evaluations (GeoJSON compatible)
3. Cool-roof deployment scenario analysis (Scenarios I, II, III)
4. Authentication, RBAC, Building Intelligence, Homeowner & Municipal APIs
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
    neighbour_height_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=500.0,
        description=(
            "Height of the buildings facing this one across the street (m). Sets the roof sky "
            "view factor. Omit if unknown: single requests then assume level neighbours (open sky); "
            "batch requests estimate it from the other footprints."
        ),
    )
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
    ground_albedo_measured: Optional[float] = Field(default=None, ge=0.01, le=1.0)
    thermal_camera_temp_c: Optional[float] = Field(default=None, ge=-20.0, le=100.0)


class MapGameAnswer(BaseModel):
    """One answer in Help the map: a spot (10-digit Plus Code), the question and the answer."""
    code: str = Field(..., min_length=11, max_length=11)
    question: str = Field(..., max_length=16)
    answer: str = Field(..., max_length=16)


class RegisterHomeownerRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    recovery_phrase: Optional[str] = Field(default=None, max_length=160)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)
    portal_type: Optional[str] = Field(default=None, description="'homeowner' | 'municipal'")


class BootstrapMunicipalAdminRequest(BaseModel):
    admin_key: str = Field(..., min_length=1)
    email: str = Field(..., min_length=5, max_length=160)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    department: str = Field(default="Bhubaneswar Municipal Corporation", max_length=140)
    designation: str = Field(default="Municipal Administrator", max_length=100)
    employee_id: str = Field(default="BMC-ADMIN-001", max_length=60)


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    department: Optional[str] = Field(default=None, max_length=140)
    designation: Optional[str] = Field(default=None, max_length=100)
    current_password: Optional[str] = Field(default=None)
    new_password: Optional[str] = Field(default=None, min_length=8, max_length=128)


class PasswordResetPhraseRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    recovery_phrase: str = Field(..., min_length=4, max_length=160)
    new_password: str = Field(..., min_length=8, max_length=128)


class PasswordResetConfirmRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    reset_token: str = Field(..., min_length=8, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=128)


class BuildingAnalyzeRequest(BaseModel):
    t_amb: float = Field(default=41.5, ge=-40.0, le=65.0)
    rh_amb: float = Field(default=55.0, ge=1.0, le=100.0)
    i_solar: float = Field(default=920.0, ge=100.0, le=1400.0)
    lookback_days: int = Field(default=45, ge=5, le=180)
    attempt_sentinel2_cog: bool = Field(default=True)
    override_material: Optional[str] = Field(default=None)


class BuildingInspectUpsertRequest(BaseModel):
    building_id: str = Field(..., min_length=2, max_length=120)
    geometry: Dict[str, Any]
    name: str = Field(default="", max_length=160)
    city: str = Field(default="Global", max_length=100)
    typology: str = Field(default="Residential", max_length=60)
    area_m2: Optional[float] = Field(default=None, ge=1.0, le=500000.0)
    height_m: float = Field(default=6.2, ge=1.0, le=300.0)
    street_width_m: float = Field(default=12.0, ge=1.0, le=100.0)
    material: str = Field(default="Reinforced Concrete Slab", max_length=80)
    albedo_surface: float = Field(default=0.23, ge=0.01, le=1.0)
    source_dataset: str = Field(default="openfreemap_vector", max_length=60)


class SaveBuildingRequest(BaseModel):
    building_id: str = Field(..., min_length=2, max_length=120)
    custom_label: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=500)
    snapshot: Optional[Dict[str, Any]] = Field(default=None)


class MunicipalCaseUpdateRequest(BaseModel):
    verification_status: Optional[str] = Field(default=None)
    inspection_status: Optional[str] = Field(default=None)
    priority_tier: Optional[str] = Field(default=None)
    assigned_officer_id: Optional[str] = Field(default=None)
    data_quality_flags: Optional[List[str]] = Field(default=None)
    remark: str = Field(default="", max_length=1000)


class MunicipalRemarkRequest(BaseModel):
    remark: str = Field(..., min_length=2, max_length=1000)


class MunicipalAssignRequest(BaseModel):
    assigned_officer_id: str = Field(..., max_length=64)
    remark: str = Field(default="", max_length=500)


class MunicipalFleetTelemetryRecord(BaseModel):
    home_id: str = Field(..., min_length=2, max_length=120)
    typology: str = Field(default="INFORMAL_SHEET_METAL", max_length=120)
    t_amb: float = Field(default=41.5, ge=-50.0, le=70.0, allow_inf_nan=False)
    rh_amb: float = Field(default=50.0, ge=0.0, le=100.0, allow_inf_nan=False)
    i_solar: float = Field(default=920.0, ge=0.0, le=1500.0, allow_inf_nan=False)
    sensor_t_in_c: float = Field(default=45.0, ge=-20.0, le=80.0, allow_inf_nan=False)
    sensor_rh_in_pct: Optional[float] = Field(
        default=None, ge=0.0, le=100.0, allow_inf_nan=False
    )
    has_air_conditioning: bool = False
    albedo: float = Field(default=0.20, ge=0.0, le=1.0, allow_inf_nan=False)
    u_mat: float = Field(default=4.5, ge=0.5, le=20.0, allow_inf_nan=False)


class MunicipalCreateUserRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(..., description="'municipal_admin' | 'municipal_officer' | 'municipal_readonly'")
    jurisdiction: str = Field(default="BMC-ALL")
    department: str = Field(default="Bhubaneswar Municipal Corporation", max_length=140)
    designation: str = Field(default="Municipal Officer", max_length=100)
    employee_id: str = Field(default="", max_length=60)


class MunicipalUpdateUserRequest(BaseModel):
    role: Optional[str] = Field(default=None)
    jurisdiction: Optional[str] = Field(default=None)
    is_active: Optional[bool] = Field(default=None)


class PropertyRegistryUpsertRequest(BaseModel):
    municipal_holding_no: str = Field(default="", max_length=80)
    verified_owner_name: str = Field(default="", max_length=160)
    lawful_contact_ref: str = Field(default="", max_length=160)
    verified_postal_address: str = Field(default="", max_length=280)
    source_registry: str = Field(..., min_length=3, max_length=160)
    consent_or_legal_basis: str = Field(..., min_length=5, max_length=240)


class MunicipalRebateDossierRequest(BaseModel):
    building_id: str = Field(..., min_length=2, max_length=120)
    photo_proof_hash: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
        description="SHA-256 digest of the underlying Proof-of-Cooling attestation photo.",
    )
    claimed_area_m2: float = Field(..., gt=0.0, le=5_000_000.0)
    verified_albedo: float = Field(..., ge=0.0, le=1.0)
    verified_area_m2: Optional[float] = Field(default=None, gt=0.0, le=5_000_000.0)
    baseline_albedo: float = Field(default=0.20, ge=0.0, le=1.0)


class MunicipalChangeDetectionRequest(BaseModel):
    building_id: str = Field(..., min_length=2, max_length=120)
    basemap_albedo: float = Field(..., ge=0.0, le=1.0)
    basemap_acquisition_date: str = Field(default="2023-01-01", max_length=40)
    photo_attestation_albedo: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    photo_attestation_date: Optional[str] = Field(default=None, max_length=40)
    photo_proof_hash: Optional[str] = Field(
        default=None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
    )


class SupportContactRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    organization: str = Field(default="", max_length=140)
    category: str = Field(default="general", max_length=60)
    message: str = Field(..., min_length=10, max_length=2000)
