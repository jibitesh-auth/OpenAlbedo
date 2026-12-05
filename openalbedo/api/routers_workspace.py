"""
Deep Explorer workspace API.

* /api/v1/workspace/*   signed-in users only; every project is private to its owner.
* /api/v1/model/roof    public, one-room roof model used by the landing-page calculator.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator

from openalbedo.api.deps import get_platform_store, require_authenticated_user
from openalbedo.core.crims import simulate_building_thermodynamics
from openalbedo.core.glint import compute_solar_position
from openalbedo.engine.workspace import plan_budget, summarise_area
from openalbedo.models.cnn import MATERIAL_PRIORS, RooftopMaterial
from openalbedo.storage.auth import AuthenticatedUser

router = APIRouter(tags=["Deep Explorer Workspace"])

MAX_FEATURES = 2000
MAX_ANNOTATIONS = 4000
ANNOTATION_STATUSES = {"", "include", "exclude", "visited", "done"}


# --- Schemas -----------------------------------------------------------------

def _clean_bbox(v: Optional[List[float]]) -> Optional[List[float]]:
    if v is None:
        return None
    if len(v) != 4 or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in v):
        raise ValueError("bbox must be [min_lon, min_lat, max_lon, max_lat]")
    if not (-180 <= v[0] < v[2] <= 180 and -85 <= v[1] < v[3] <= 85):
        raise ValueError("bbox is outside the world or inverted")
    return [float(x) for x in v]


class Annotation(BaseModel):
    status: str = Field(default="", max_length=16)
    note: str = Field(default="", max_length=1000)

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in ANNOTATION_STATUSES:
            raise ValueError(f"status must be one of {sorted(ANNOTATION_STATUSES - {''})}")
        return v


class ProjectBody(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    bbox: Optional[List[float]] = None
    conditions: Optional[Dict[str, Any]] = None
    plan: Optional[Dict[str, Any]] = None
    annotations: Optional[Dict[str, Annotation]] = None
    results: Optional[Dict[str, Any]] = None

    @field_validator("bbox")
    @classmethod
    def _bbox(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        return _clean_bbox(v)

    @field_validator("annotations")
    @classmethod
    def _ann(cls, v: Optional[Dict[str, Annotation]]) -> Optional[Dict[str, Annotation]]:
        if v is not None and len(v) > MAX_ANNOTATIONS:
            raise ValueError(f"at most {MAX_ANNOTATIONS} building notes per project")
        return v

    @field_validator("results")
    @classmethod
    def _results(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return v
        feats = v.get("features")
        if v.get("type") != "FeatureCollection" or not isinstance(feats, list):
            raise ValueError("results must be a GeoJSON FeatureCollection")
        if len(feats) > MAX_FEATURES:
            raise ValueError(f"results may hold at most {MAX_FEATURES} buildings")
        return v


class PlanRequest(BaseModel):
    features: List[Dict[str, Any]] = Field(..., max_length=MAX_FEATURES)
    budget: float = Field(..., ge=0, le=1e12)
    cost_per_m2: float = Field(default=2.5, gt=0, le=1e6)
    study_area_m2: Optional[float] = Field(default=None, gt=0, le=1e11)
    excluded_ids: List[str] = Field(default_factory=list, max_length=MAX_FEATURES)
    strategy: str = Field(default="people", pattern="^(people|all|largest|darkest)$")


# --- Helpers -----------------------------------------------------------------

def _bbox_area_m2(bbox: Optional[List[float]]) -> Optional[float]:
    if not bbox:
        return None
    w, s, e, n = bbox
    lat = math.radians((s + n) / 2.0)
    return abs(e - w) * 111_320.0 * math.cos(lat) * abs(n - s) * 110_540.0


def _excluded(annotations: Optional[Dict[str, Any]]) -> List[str]:
    out = []
    for b_id, a in (annotations or {}).items():
        st = a.status if isinstance(a, Annotation) else (a or {}).get("status")
        if st == "exclude":
            out.append(b_id)
    return out


def _dump(body: ProjectBody) -> Dict[str, Any]:
    data = body.model_dump(exclude_unset=True)
    if "annotations" in data and data["annotations"] is not None:
        # Drop empty notes so the store stays small.
        data["annotations"] = {k: v for k, v in data["annotations"].items() if v.get("status") or v.get("note")}
    if data.get("results") is not None:
        data["summary"] = summarise_area(data["results"]["features"], _bbox_area_m2(data.get("bbox")))
    return data


# --- Projects ----------------------------------------------------------------

@router.get("/api/v1/workspace/projects")
def list_projects(user: AuthenticatedUser = Depends(require_authenticated_user)) -> Dict[str, Any]:
    return {"projects": get_platform_store().list_projects(user.user_id)}


@router.post("/api/v1/workspace/projects", status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectBody, user: AuthenticatedUser = Depends(require_authenticated_user)) -> Dict[str, Any]:
    store = get_platform_store()
    if store.count_projects(user.user_id) >= store.MAX_PROJECTS_PER_USER:
        raise HTTPException(status.HTTP_409_CONFLICT, "Project limit reached. Delete an old project first.")
    data = _dump(body)
    name = (data.pop("name", None) or "Untitled project").strip()
    return store.create_project(user.user_id, name, **data)


@router.get("/api/v1/workspace/projects/{project_id}")
def get_project(
    project_id: str,
    include_results: bool = Query(default=True),
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    proj = get_platform_store().get_project(user.user_id, project_id, include_results=include_results)
    if proj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found.")
    return proj


@router.patch("/api/v1/workspace/projects/{project_id}")
def update_project(
    project_id: str, body: ProjectBody, user: AuthenticatedUser = Depends(require_authenticated_user)
) -> Dict[str, Any]:
    proj = get_platform_store().update_project(user.user_id, project_id, **_dump(body))
    if proj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found.")
    return proj


@router.delete("/api/v1/workspace/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, user: AuthenticatedUser = Depends(require_authenticated_user)) -> None:
    if not get_platform_store().delete_project(user.user_id, project_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found.")


# --- Planning ----------------------------------------------------------------

@router.post("/api/v1/workspace/plan")
def make_plan(body: PlanRequest, user: AuthenticatedUser = Depends(require_authenticated_user)) -> Dict[str, Any]:
    """Rank the analysed roofs and choose which to coat for a budget."""
    return {
        "plan": plan_budget(
            body.features,
            budget=body.budget,
            cost_per_m2=body.cost_per_m2,
            study_area_m2=body.study_area_m2,
            excluded_ids=body.excluded_ids,
            strategy=body.strategy,
        ),
        "summary": summarise_area(body.features, body.study_area_m2),
    }


# --- Public one-room roof model (landing calculator) --------------------------

ROOF_PRESETS: Dict[str, Dict[str, Any]] = {
    "metal": {"material": RooftopMaterial.CORRUGATED_METAL, "albedo": 0.25, "label": "Metal sheet"},
    "concrete": {"material": RooftopMaterial.REINFORCED_CONCRETE, "albedo": 0.22, "label": "Concrete slab"},
    "tile": {"material": RooftopMaterial.CLAY_TILE, "albedo": 0.30, "label": "Clay tile"},
}
COOL_ALBEDO = 0.72


@router.get("/api/v1/model/roof", tags=["Public Model"])
def model_roof(
    roof: Literal["metal", "concrete", "tile"] = "metal",
    t_amb: float = Query(default=41.5, ge=25.0, le=50.0),
    rh: float = Query(default=55.0, ge=10.0, le=95.0),
    lat: float = Query(default=20.3, ge=-60.0, le=60.0),
) -> Dict[str, Any]:
    """
    One top-floor room (40 m2, 3 m high) under a sunlit roof at 2 pm in mid-May,
    today and with a reflective coating. Same equations as the city runs.
    """
    preset = ROOF_PRESETS[roof]
    prior = MATERIAL_PRIORS[preset["material"]]
    zen_deg, _, _ = compute_solar_position(lat, 135, 14.0)
    cos_z = max(0.15, math.cos(math.radians(zen_deg)))
    area, h = 40.0, 3.0
    kw = dict(
        u_mat=prior.u_mat, t_amb=t_amb, rh_amb=rh, i_solar=920.0, cos_theta_z=cos_z,
        a_roof=area, height=h, a_wall=4.0 * math.sqrt(area) * h, a_floor=area, svf=1.0,
    )
    base = simulate_building_thermodynamics(albedo=preset["albedo"], **kw)
    cool = simulate_building_thermodynamics(albedo=COOL_ALBEDO, **kw)
    return {
        "roof": roof,
        "roof_label": preset["label"],
        "conditions": {"t_amb": t_amb, "rh": rh, "lat": lat, "hour": 14, "day_of_year": 135},
        "outdoor_wet_bulb_c": round(base.t_wb_amb, 1),
        "today": {"albedo": preset["albedo"], "t_in_c": round(base.t_in, 1), "t_wb_in_c": round(base.t_wb_in, 1)},
        "cool_roof": {"albedo": COOL_ALBEDO, "t_in_c": round(cool.t_in, 1), "t_wb_in_c": round(cool.t_wb_in, 1)},
        "relief_t_in_c": round(base.t_in - cool.t_in, 1),
        "relief_t_wb_c": round(base.t_wb_in - cool.t_wb_in, 1),
        "note": "Modeled for one top-floor room at 2 pm. Not a measurement.",
    }
