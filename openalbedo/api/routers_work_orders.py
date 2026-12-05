"""
FastAPI Router for Work Orders & IoT Ground Telemetry Ingestion.
"""

from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Body
from pydantic import BaseModel, Field

from openalbedo.api.deps import (
    enforce_jurisdiction,
    get_client_ip,
    get_platform_store,
    require_permission,
)
from openalbedo.core.numeric import finite_float
from openalbedo.engine.work_orders import generate_building_work_order, generate_municipal_fleet_dispatch
from openalbedo.core.sensor_fusion import fuse_iot_ground_sensor_telemetry, IoTTelemetryRecord
from openalbedo.storage.auth import AuthenticatedUser

router = APIRouter(prefix="/api/v1", tags=["Physical Execution & IoT Telemetry"])


class TelemetryIngestPayload(BaseModel):
    home_id: str = Field(..., min_length=2, max_length=120, json_schema_extra={"example": "home-bhubaneswar-102"})
    typology: str = Field("INFORMAL_SHEET_METAL", max_length=120, json_schema_extra={"example": "INFORMAL_SHEET_METAL"})
    t_amb: float = Field(41.5, ge=-50.0, le=70.0, allow_inf_nan=False, json_schema_extra={"example": 41.5})
    rh_amb: float = Field(55.0, ge=0.0, le=100.0, allow_inf_nan=False, json_schema_extra={"example": 55.0})
    i_solar: float = Field(920.0, ge=0.0, le=1500.0, allow_inf_nan=False, json_schema_extra={"example": 920.0})
    sensor_t_in_c: float = Field(38.2, ge=-20.0, le=80.0, allow_inf_nan=False, json_schema_extra={"example": 38.2})
    sensor_rh_in_pct: Optional[float] = Field(
        62.0, ge=0.0, le=100.0, allow_inf_nan=False, json_schema_extra={"example": 62.0}
    )
    albedo: float = Field(0.20, ge=0.0, le=1.0, allow_inf_nan=False, json_schema_extra={"example": 0.20})


class WorkOrderRequestPayload(BaseModel):
    building_id: str = Field(..., min_length=2, max_length=120, json_schema_extra={"example": "bld-23104"})
    roof_area_m2: float = Field(
        75.0, gt=0.0, le=5_000_000.0, allow_inf_nan=False,
        json_schema_extra={"example": 75.0},
    )
    recommended_intervention: str = Field(
        "High-Albedo Cool Coating", max_length=160,
        json_schema_extra={"example": "High-Albedo Cool Coating"},
    )
    indoor_wet_bulb_relief_c: float = Field(
        2.17, ge=0.0, le=30.0, allow_inf_nan=False, json_schema_extra={"example": 2.17}
    )
    indoor_wet_bulb_exceedance_c: float = Field(
        2.50, ge=0.0, le=30.0, allow_inf_nan=False, json_schema_extra={"example": 2.50}
    )


@router.post("/telemetry/ingest")
def ingest_iot_telemetry(
    payload: TelemetryIngestPayload,
    _user=Depends(require_permission("building:analyze")),
):
    """
    Ingests live ground IoT temperature and relative humidity telemetry.
    Calibrates building thermal admittance (Pi_MS) via Extended Kalman Filtering in real time.
    """
    try:
        fusion_result = fuse_iot_ground_sensor_telemetry(
            prior_pi_ms=0.33,
            prior_ach=3.0,
            t_amb=payload.t_amb,
            rh_amb=payload.rh_amb,
            i_solar=payload.i_solar,
            sensor_t_in_c=payload.sensor_t_in_c,
            sensor_rh_in_pct=payload.sensor_rh_in_pct,
            albedo=payload.albedo,
        )
        return {
            "status": "SUCCESS",
            "home_id": payload.home_id,
            "calibrated_pi_ms": fusion_result.calibrated_pi_ms,
            "calibrated_t_in_c": fusion_result.calibrated_t_in,
            "calibrated_t_wb_in_c": fusion_result.calibrated_t_wb_in,
            "measurement_residual_c": fusion_result.measurement_residual_c,
            "kalman_gain": fusion_result.kalman_gain,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/work-orders/dispatch")
def dispatch_work_order(
    request: Request,
    payload: WorkOrderRequestPayload,
    user: AuthenticatedUser = Depends(require_permission("municipal:write")),
):
    """
    Dispatches a physical work order for a scoped, catalogued parcel.

    Client-supplied numbers are advisory only: roof area, relief and the approved
    intervention come from the authoritative catalog so a caller cannot inflate
    cost/urgency or order paint on a policy-blocked roof.
    """
    store = get_platform_store()
    rec = store.get_building_record(payload.building_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Building '{payload.building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))

    roof_area_m2 = finite_float(rec.get("area_m2"), payload.roof_area_m2)
    if roof_area_m2 <= 0.0:
        raise HTTPException(
            status_code=422,
            detail="Catalogued parcel has no positive roof area; cannot dispatch a work order.",
        )
    relief_c = max(
        0.0, finite_float(rec.get("relief_t_wb_c"), payload.indoor_wet_bulb_relief_c)
    )
    catalog_action = str(rec.get("recommended_action") or "").strip()
    if not catalog_action:
        raise HTTPException(
            status_code=422,
            detail="Catalogued parcel has no approved intervention; dispatch requires a server-screened action.",
        )

    try:
        wo = generate_building_work_order(
            building_id=rec["building_id"],
            roof_area_m2=roof_area_m2,
            recommended_intervention=catalog_action,
            indoor_wet_bulb_relief_c=relief_c,
            # Exceedance is not stored in the catalog; use the verified relief as
            # the equity signal instead of trusting a caller-supplied number.
            indoor_wet_bulb_exceedance_c=relief_c,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    store.record_audit(
        "work_order_dispatched",
        "work_order",
        rec["building_id"],
        actor=user,
        details={
            "jurisdiction": rec.get("jurisdiction", ""),
            "authoritative_roof_area_m2": roof_area_m2,
            "requested_roof_area_m2": payload.roof_area_m2,
            "priority_level": wo.priority_level,
        },
        ip_address=get_client_ip(request),
    )
    return wo._asdict()
