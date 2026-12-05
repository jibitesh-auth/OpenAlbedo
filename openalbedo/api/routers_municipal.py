"""
Municipal Government Intelligence, Investigation, Governance & Export Routes.

Every route enforces RBAC permissions and jurisdiction scope strictly on the server.
"""

import csv
import html
import io
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, StreamingResponse

from openalbedo.api.deps import (
    enforce_jurisdiction,
    get_client_ip,
    get_platform_store,
    require_municipal_user,
    require_permission,
)
from openalbedo.api.routers_buildings import build_building_profile_payload
from openalbedo.api.schemas import (
    MunicipalAssignRequest,
    MunicipalCaseUpdateRequest,
    MunicipalChangeDetectionRequest,
    MunicipalCreateUserRequest,
    MunicipalFleetTelemetryRecord,
    MunicipalRebateDossierRequest,
    MunicipalRemarkRequest,
    MunicipalUpdateUserRequest,
    PropertyRegistryUpsertRequest,
)
from openalbedo.storage.auth import (
    AuthenticatedUser,
    JURISDICTION_LABELS,
    MUNICIPAL_ROLES,
    UserRole,
    VALID_JURISDICTIONS,
    can_access_jurisdiction,
)

router = APIRouter(tags=["Municipal Government Portal"])


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula injection from user-controlled catalog fields."""
    text = "" if value is None else str(value)
    if text[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + text
    return text


def _admin_managed_user(store, actor: AuthenticatedUser, target_user_id: str) -> Dict[str, Any]:
    """Resolve a municipal account that an admin is allowed to manage."""
    target = next(
        (u for u in store.list_municipal_users() if u.get("user_id") == target_user_id),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Municipal user not found.",
        )
    enforce_jurisdiction(actor, target.get("jurisdiction"))
    return target


def _enforce_assignee_jurisdiction(
    store,
    assigned_officer_id: Optional[str],
    target_jurisdiction: Optional[str],
) -> None:
    """A case may only be assigned to personnel allowed to work in its zone."""
    if not assigned_officer_id:
        return
    row = next(
        (u for u in store.list_municipal_users() if u.get("user_id") == assigned_officer_id),
        None,
    )
    if row is None or not row.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned officer must be an active municipal account.",
        )
    assignee = AuthenticatedUser(
        user_id=row["user_id"],
        email=row["email"],
        full_name=row["full_name"],
        role=row["role"],
        jurisdiction=row["jurisdiction"],
        department=row.get("department") or "",
        designation=row.get("designation") or "",
        employee_id=row.get("employee_id") or "",
        is_active=bool(row.get("is_active")),
    )
    if not can_access_jurisdiction(assignee, target_jurisdiction):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Assigned officer jurisdiction '{assignee.jurisdiction}' does not cover "
                f"case jurisdiction '{target_jurisdiction}'."
            ),
        )


def _effective_jurisdiction(user: AuthenticatedUser, requested: Optional[str]) -> str:
    if requested and requested not in VALID_JURISDICTIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown jurisdiction '{requested}'.",
        )
    if user.role == UserRole.MUNICIPAL_ADMIN.value or user.jurisdiction == "BMC-ALL":
        return requested or "BMC-ALL"
    if requested and requested != user.jurisdiction:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Jurisdiction '{requested}' is outside your assigned jurisdiction '{user.jurisdiction}'.",
        )
    return user.jurisdiction


@router.get("/api/v1/municipal/overview")
def municipal_overview(
    jurisdiction: Optional[str] = None,
    user: AuthenticatedUser = Depends(require_municipal_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    eff_jur = _effective_jurisdiction(user, jurisdiction)
    overview = store.get_municipal_overview(jurisdiction=eff_jur)
    overview["available_jurisdictions"] = (
        [{"code": k, "label": v} for k, v in JURISDICTION_LABELS.items() if k != "GLOBAL"]
        if (user.role == UserRole.MUNICIPAL_ADMIN.value or user.jurisdiction == "BMC-ALL")
        else [{"code": user.jurisdiction, "label": JURISDICTION_LABELS.get(user.jurisdiction, user.jurisdiction)}]
    )
    return overview


@router.get("/api/v1/municipal/buildings")
def municipal_list_buildings(
    q: str = "",
    jurisdiction: Optional[str] = None,
    locality: Optional[str] = None,
    material: Optional[str] = None,
    analysis_status: Optional[str] = None,
    verification_status: Optional[str] = None,
    inspection_status: Optional[str] = None,
    incomplete_only: bool = False,
    canyon_only: bool = False,
    min_twb: Optional[float] = None,
    min_area: Optional[float] = None,
    sort_by: str = "priority",
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthenticatedUser = Depends(require_municipal_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    eff_jur = _effective_jurisdiction(user, jurisdiction)
    return store.search_buildings(
        q=q,
        jurisdiction=eff_jur,
        locality=locality,
        material=material,
        analysis_status=analysis_status,
        verification_status=verification_status,
        inspection_status=inspection_status,
        incomplete_only=incomplete_only,
        canyon_only=canyon_only,
        min_twb=min_twb,
        min_area=min_area,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )


@router.post("/api/v1/municipal/buildings/{building_id}/verify")
def municipal_verify_building(
    building_id: str,
    payload: MunicipalCaseUpdateRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:write")),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))
    _enforce_assignee_jurisdiction(store, payload.assigned_officer_id, rec.get("jurisdiction"))

    try:
        case = store.update_municipal_case(
            building_id=rec["building_id"],
            jurisdiction=rec.get("jurisdiction", "BMC-SE"),
            actor=user,
            verification_status=payload.verification_status,
            inspection_status=payload.inspection_status,
            priority_tier=payload.priority_tier,
            assigned_officer_id=payload.assigned_officer_id,
            data_quality_flags=payload.data_quality_flags,
            remark=payload.remark,
            action_label="verification_updated",
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    store.record_audit(
        "municipal_case_updated",
        "municipal_case",
        rec["building_id"],
        actor=user,
        details={
            "verification_status": case["verification_status"],
            "inspection_status": case["inspection_status"],
        },
        ip_address=get_client_ip(request),
    )
    return case


@router.post("/api/v1/municipal/buildings/{building_id}/remarks")
def municipal_add_remark(
    building_id: str,
    payload: MunicipalRemarkRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:write")),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))

    case = store.update_municipal_case(
        building_id=rec["building_id"],
        jurisdiction=rec.get("jurisdiction", "BMC-SE"),
        actor=user,
        remark=payload.remark,
        action_label="remark_added",
    )
    store.record_audit("municipal_remark_added", "municipal_case", rec["building_id"], actor=user, ip_address=get_client_ip(request))
    return case


@router.post("/api/v1/municipal/buildings/{building_id}/assign")
def municipal_assign_officer(
    building_id: str,
    payload: MunicipalAssignRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:write")),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))
    _enforce_assignee_jurisdiction(store, payload.assigned_officer_id, rec.get("jurisdiction"))

    try:
        case = store.update_municipal_case(
            building_id=rec["building_id"],
            jurisdiction=rec.get("jurisdiction", "BMC-SE"),
            actor=user,
            assigned_officer_id=payload.assigned_officer_id,
            remark=payload.remark or "Assigned officer for field review.",
            action_label="officer_assigned",
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    store.record_audit(
        "municipal_officer_assigned",
        "municipal_case",
        rec["building_id"],
        actor=user,
        details={"assigned_officer_id": payload.assigned_officer_id},
        ip_address=get_client_ip(request),
    )
    return case


@router.get("/api/v1/municipal/buildings/{building_id}/history")
def municipal_building_history(
    building_id: str,
    user: AuthenticatedUser = Depends(require_municipal_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))
    return {
        "building_id": rec["building_id"],
        "case": store.get_municipal_case(rec["building_id"]),
        "analyses": [
            {k: v for k, v in a.items() if k != "patch_png_base64"}
            for a in store.get_building_analyses(rec["building_id"], limit=30)
        ],
    }


@router.get("/api/v1/municipal/export/csv")
def municipal_export_csv(
    request: Request,
    q: str = "",
    jurisdiction: Optional[str] = None,
    locality: Optional[str] = None,
    material: Optional[str] = None,
    analysis_status: Optional[str] = None,
    verification_status: Optional[str] = None,
    incomplete_only: bool = False,
    limit: int = Query(default=200, ge=1, le=200),
    user: AuthenticatedUser = Depends(require_permission("municipal:export")),
):
    store = get_platform_store()
    eff_jur = _effective_jurisdiction(user, jurisdiction)
    res = store.search_buildings(
        q=q,
        jurisdiction=eff_jur,
        locality=locality,
        material=material,
        analysis_status=analysis_status,
        verification_status=verification_status,
        incomplete_only=incomplete_only,
        limit=limit,
        offset=0,
    )
    store.record_audit(
        "municipal_csv_export",
        "building_export",
        eff_jur,
        actor=user,
        details={"exported_rows": len(res["items"]), "query": q},
        ip_address=get_client_ip(request),
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "building_id", "name", "jurisdiction", "locality", "typology",
        "centroid_lat", "centroid_lon", "area_m2", "height_m", "svf",
        "material", "material_source", "material_confidence",
        "albedo_surface", "albedo_target", "albedo_source",
        "t_in_base_c", "t_in_cool_c", "t_wb_base_c", "t_wb_cool_c",
        "relief_t_in_c", "relief_t_wb_c", "is_canyon_gated",
        "analysis_status", "data_completeness_pct",
        "verification_status", "inspection_status", "assigned_officer_name", "latest_remark",
    ])
    for item in res["items"]:
        writer.writerow([
            _csv_safe(item["building_id"]), _csv_safe(item["name"]), _csv_safe(item["jurisdiction"]),
            _csv_safe(item["locality"]), _csv_safe(item["typology"]),
            item["centroid_lat"], item["centroid_lon"], item["area_m2"], item["height_m"], item["svf"],
            _csv_safe(item["material"]), _csv_safe(item["material_source"]),
            item["material_confidence"] if item["material_confidence"] is not None else "",
            item["albedo_surface"], item["albedo_target"], _csv_safe(item["albedo_source"]),
            item["t_in_base_c"], item["t_in_cool_c"], item["t_wb_base_c"], item["t_wb_cool_c"],
            item["relief_t_in_c"], item["relief_t_wb_c"], bool(item["is_canyon_gated"]),
            _csv_safe(item["analysis_status"]), item["data_completeness_pct"],
            _csv_safe(item["verification_status"]), _csv_safe(item["inspection_status"]),
            _csv_safe(item["assigned_officer_name"]), _csv_safe(item["latest_remark"]),
        ])

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="openalbedo_municipal_{eff_jur.lower()}.csv"'},
    )


@router.get("/api/v1/municipal/buildings/{building_id}/report", response_class=HTMLResponse)
def municipal_building_printable_report(
    building_id: str,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:export")),
):
    """Generates a print/PDF-ready official municipal building intelligence dossier."""
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))

    profile = build_building_profile_payload(rec, user)
    b = profile["building"]
    mc = profile.get("municipal_case", {})
    dq = profile["data_quality"]
    unc = profile["uncertainty"]
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    store.record_audit("municipal_building_dossier_exported", "building", b["building_id"], actor=user, ip_address=get_client_ip(request))

    esc = html.escape
    missing_li = "".join(f"<li>{esc(m)}</li>" for m in dq["missing_or_estimated_fields"]) or "<li>All primary attributes verified.</li>"
    hist_rows = "".join(
        f"<tr><td>{datetime.fromtimestamp(h['created_at'], tz=timezone.utc).strftime('%Y-%m-%d %H:%M')}</td>"
        f"<td>{esc(h['actor_name'])}</td><td>{esc(h['action'])}</td>"
        f"<td>{esc(h['new_status'])}</td><td>{esc(h['remark'] or '—')}</td></tr>"
        for h in mc.get("history", [])[:15]
    ) or "<tr><td colspan='5'>No municipal investigation actions recorded yet.</td></tr>"

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Municipal Building Dossier — {esc(b['building_id'])}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #0f172a; margin: 32px; line-height: 1.5; }}
  .hdr {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0b1f3a; padding-bottom: 14px; margin-bottom: 20px; }}
  h1 {{ font-size: 20px; margin: 0 0 4px 0; color: #0b1f3a; }}
  .meta {{ font-size: 12px; color: #475569; }}
  .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-bottom: 20px; }}
  .box {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 12px; background: #f8fafc; }}
  .lbl {{ font-size: 11px; text-transform: uppercase; color: #475569; font-weight: 700; }}
  .val {{ font-size: 16px; font-weight: 700; margin-top: 4px; color: #0b1f3a; }}
  h2 {{ font-size: 14px; text-transform: uppercase; letter-spacing: 0.5px; color: #0b1f3a; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px; margin-top: 22px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 8px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px; text-align: left; }}
  th {{ background: #f1f5f9; }}
  .btn {{ padding: 8px 14px; background: #0b1f3a; color: #fff; border: none; border-radius: 4px; cursor: pointer; font-size: 12px; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 12px; }} }}
</style>
</head>
<body>
  <div class="hdr">
    <div>
      <h1>OpenAlbedo Municipal Building Intelligence Dossier</h1>
      <div class="meta">Parcel ID: <strong>{esc(b['building_id'])}</strong>{f" &middot; Parcel Name: <strong>{esc(b['name'])}</strong>" if b.get('name') else ""} &middot; Generated {now_str} &middot; Officer: {esc(user.full_name)} ({esc(user.role)})</div>
    </div>
    <button class="btn no-print" onclick="window.print()">Print / Save PDF</button>
  </div>
  <div class="grid">
    <div class="box"><div class="lbl">Locality &amp; Zone</div><div class="val">{esc(b['locality'])} ({esc(b['jurisdiction'])})</div></div>
    <div class="box"><div class="lbl">Footprint Area &amp; Coords</div><div class="val">{b['area_m2']:.1f} m&sup2; ({b['centroid_lat']:.5f}, {b['centroid_lon']:.5f})</div></div>
    <div class="box"><div class="lbl">Verification Status</div><div class="val">{esc(mc.get('verification_status', 'unreviewed'))}</div></div>
    <div class="box"><div class="lbl">Rooftop Material</div><div class="val">{esc(b['material'])}</div></div>
    <div class="box"><div class="lbl">Surface Albedo</div><div class="val">{b['albedo_surface']:.3f} ({esc(b['albedo_source'])})</div></div>
    <div class="box"><div class="lbl">Data Completeness</div><div class="val">{dq['completeness_pct']:.0f}%</div></div>
  </div>
  <h2>Thermal &amp; Policy Evaluation (CRIMS Benchmark)</h2>
  <p>Baseline Indoor Peak: <strong>{b.get('t_in_base_c', '—')} &deg;C</strong> (Wet-Bulb {b.get('t_wb_base_c', '—')} &deg;C) &rarr;
     Post-Intervention: <strong>{b.get('t_in_cool_c', '—')} &deg;C</strong> (Relief -{b.get('relief_t_in_c', '—')} &deg;C).
     Sky View Factor: <strong>{b.get('svf', '—')}</strong>. Recommended Action: <strong>{esc(b.get('recommended_action', ''))}</strong>.</p>
  <h2>Uncertainty &amp; Missing Information</h2>
  <p>{esc(unc['albedo_uncertainty_note'])} {esc(unc['material_uncertainty_note'])}</p>
  <ul>{missing_li}</ul>
  <h2>Administrative Investigation Log</h2>
  <table><thead><tr><th>Timestamp</th><th>Officer</th><th>Action</th><th>Status</th><th>Remark</th></tr></thead><tbody>{hist_rows}</tbody></table>
</body></html>"""
    return HTMLResponse(content=html_doc)


@router.get("/api/v1/municipal/property-registry/{building_id}")
def get_authorized_property_registry(
    building_id: str,
    request: Request,
    access_purpose: str = Query(..., min_length=5, max_length=240, description="Mandatory lawful municipal purpose"),
    user: AuthenticatedUser = Depends(require_permission("registry:read")),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    enforce_jurisdiction(user, rec.get("jurisdiction"))
    try:
        return store.get_authorized_property_record(
            building_id=rec["building_id"],
            actor=user,
            access_purpose=access_purpose,
            ip_address=get_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.put("/api/v1/municipal/property-registry/{building_id}")
def upsert_authorized_property_registry(
    building_id: str,
    payload: PropertyRegistryUpsertRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("registry:write")),
) -> Dict[str, Any]:
    store = get_platform_store()
    rec = store.get_building_record(building_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Building '{building_id}' not found.")
    # The GET route enforces jurisdiction; writes must be scoped identically.
    enforce_jurisdiction(user, rec.get("jurisdiction"))
    try:
        return store.upsert_authorized_property_record(
            building_id=rec["building_id"],
            actor=user,
            municipal_holding_no=payload.municipal_holding_no,
            verified_owner_name=payload.verified_owner_name,
            lawful_contact_ref=payload.lawful_contact_ref,
            verified_postal_address=payload.verified_postal_address,
            source_registry=payload.source_registry,
            consent_or_legal_basis=payload.consent_or_legal_basis,
            ip_address=get_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/api/v1/municipal/officers")
def list_municipal_officers(
    user: AuthenticatedUser = Depends(require_municipal_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    users = store.list_municipal_users()
    if user.role != UserRole.MUNICIPAL_ADMIN.value and user.jurisdiction != "BMC-ALL":
        # A zone officer's directory is an internal roster, not a cross-jurisdiction
        # enumeration endpoint. BMC-ALL administrators retain the full directory.
        users = [u for u in users if u.get("jurisdiction") == user.jurisdiction]
    return {
        "officers": [
            {
                "user_id": u["user_id"],
                "full_name": u["full_name"],
                "email": u["email"],
                "role": u["role"],
                "jurisdiction": u["jurisdiction"],
                "department": u["department"],
                "designation": u["designation"],
                "employee_id": u["employee_id"],
                "is_active": bool(u["is_active"]),
            }
            for u in users
        ]
    }


@router.post("/api/v1/municipal/admin/users")
def admin_create_municipal_user(
    payload: MunicipalCreateUserRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:admin_users")),
) -> Dict[str, Any]:
    if payload.role not in MUNICIPAL_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Role must be one of {sorted(MUNICIPAL_ROLES)}.")
    store = get_platform_store()
    try:
        created = store.create_user(
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            role=payload.role,
            jurisdiction=payload.jurisdiction,
            department=payload.department,
            designation=payload.designation,
            employee_id=payload.employee_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    store.record_audit(
        "municipal_user_provisioned",
        "user",
        created.user_id,
        actor=user,
        details={"role": created.role, "jurisdiction": created.jurisdiction},
        ip_address=get_client_ip(request),
    )
    return {"user": created.to_public_dict()}


@router.patch("/api/v1/municipal/admin/users/{target_user_id}")
def admin_update_municipal_user(
    target_user_id: str,
    payload: MunicipalUpdateUserRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:admin_users")),
) -> Dict[str, Any]:
    store = get_platform_store()
    _admin_managed_user(store, user, target_user_id)
    try:
        updated = store.update_municipal_user(
            target_user_id=target_user_id,
            role=payload.role,
            jurisdiction=payload.jurisdiction,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    store.record_audit(
        "municipal_user_updated",
        "user",
        target_user_id,
        actor=user,
        details={"role": payload.role, "jurisdiction": payload.jurisdiction, "is_active": payload.is_active},
        ip_address=get_client_ip(request),
    )
    return {"user": updated}


@router.post("/api/v1/municipal/admin/users/{target_user_id}/reset-token")
def admin_issue_reset_token(
    target_user_id: str,
    user: AuthenticatedUser = Depends(require_permission("municipal:admin_users")),
) -> Dict[str, Any]:
    store = get_platform_store()
    _admin_managed_user(store, user, target_user_id)
    try:
        tok = store.issue_admin_password_reset_token(target_user_id, user)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return {"reset_token": tok, "expires_in_seconds": 3600}


@router.get("/api/v1/municipal/audit-logs")
def get_municipal_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    resource_type: Optional[str] = None,
    user: AuthenticatedUser = Depends(require_permission("municipal:audit_logs")),
) -> Dict[str, Any]:
    store = get_platform_store()
    return {"logs": store.list_audit_logs(limit=limit, resource_type=resource_type)}


@router.get("/api/v1/municipal/export/shapefile")
def municipal_export_shapefile(
    request: Request,
    jurisdiction: Optional[str] = None,
    user: AuthenticatedUser = Depends(require_permission("municipal:export")),
):
    """Exports building assessments into a downloadable zipped ESRI Shapefile GIS bundle."""
    from openalbedo.engine.gis_export import export_buildings_to_shapefile

    store = get_platform_store()
    eff_jur = _effective_jurisdiction(user, jurisdiction)
    res = store.search_buildings(jurisdiction=eff_jur, limit=200, offset=0)

    bundle = export_buildings_to_shapefile(city_name=eff_jur, building_records=res["items"])

    store.record_audit(
        "municipal_shapefile_export",
        "building_export",
        eff_jur,
        actor=user,
        details={"exported_buildings": bundle.total_buildings},
        ip_address=get_client_ip(request),
    )

    return StreamingResponse(
        io.BytesIO(bundle.zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{bundle.file_name}"'},
    )


@router.get("/api/v1/municipal/export/geotiff")
def municipal_export_geotiff(
    request: Request,
    jurisdiction: Optional[str] = None,
    user: AuthenticatedUser = Depends(require_permission("municipal:export")),
):
    """Generates thermal risk & optical albedo GeoTIFF raster package."""
    from openalbedo.engine.gis_export import export_buildings_to_geotiff

    store = get_platform_store()
    eff_jur = _effective_jurisdiction(user, jurisdiction)
    res = store.search_buildings(jurisdiction=eff_jur, limit=200, offset=0)

    bundle = export_buildings_to_geotiff(city_name=eff_jur, building_records=res["items"])
    store.record_audit(
        "municipal_geotiff_export",
        "building_export",
        eff_jur,
        actor=user,
        details={"exported_buildings": bundle.total_buildings},
        ip_address=get_client_ip(request),
    )

    return StreamingResponse(
        io.BytesIO(bundle.zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{bundle.file_name}"'},
    )


@router.get("/api/v1/municipal/export/arcgis-toolbox")
def municipal_export_arcgis_toolbox(
    request: Request,
    user: AuthenticatedUser = Depends(require_permission("municipal:export")),
) -> Dict[str, Any]:
    """Generates native ArcGIS Pro Python Toolbox (.pyt) and XML schema."""
    from openalbedo.engine.gis_export import generate_arcgis_pro_toolbox

    city = _effective_jurisdiction(user, None)
    get_platform_store().record_audit(
        "municipal_arcgis_toolbox_export",
        "building_export",
        city,
        actor=user,
        details={"toolbox": "arcgis_pro"},
        ip_address=get_client_ip(request),
    )
    return generate_arcgis_pro_toolbox(city_name=city)


@router.post("/api/v1/municipal/rebates/verification-dossier")
def municipal_create_rebate_dossier(
    request: Request,
    payload: MunicipalRebateDossierRequest,
    user: AuthenticatedUser = Depends(require_permission("municipal:write")),
) -> Dict[str, Any]:
    """Generates a rebate dossier from server-held parcel data within the caller's jurisdiction."""
    from openalbedo.core.numeric import finite_float
    from openalbedo.engine.gis_export import generate_rebate_verification_dossier

    store = get_platform_store()
    record = store.get_building_record(payload.building_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Building not found.")
    enforce_jurisdiction(user, record.get("jurisdiction"))

    # Only the catalog's measured area/albedo may drive a payout or carbon asset.
    # Client-supplied claims stay unsigned and cannot approve a rebate.
    audited_area = max(0.0, finite_float(record.get("area_m2"), 0.0))
    verified_albedo = finite_float(record.get("albedo_surface"), 0.0)
    baseline_albedo = finite_float(record.get("albedo_observed"), 0.20)
    dossier = generate_rebate_verification_dossier(
        building_id=payload.building_id,
        photo_proof_hash=payload.photo_proof_hash,
        claimed_area_m2=audited_area,
        verified_albedo=verified_albedo,
        verified_area_m2=audited_area,
        baseline_albedo=baseline_albedo,
    )
    store.record_audit(
        "municipal_rebate_dossier_generated",
        "building",
        payload.building_id,
        actor=user,
        details={
            "verification_status": dossier.verification_status,
            "verified_albedo": dossier.verified_albedo,
            "payout_usd": dossier.calculated_rebate_payout_usd,
        },
        ip_address=get_client_ip(request),
    )
    return dossier._asdict()


@router.post("/api/v1/municipal/calibration/iot-fleet")
def municipal_calibrate_iot_fleet(
    telemetry_records: List[MunicipalFleetTelemetryRecord] = Body(..., min_length=1, max_length=50),
    user: AuthenticatedUser = Depends(require_permission("municipal:write")),
) -> Dict[str, Any]:
    """Executes fleet-wide IoT ground-truth sensor calibration across N representative homes."""
    from openalbedo.core.sensor_fusion import calibrate_crims_microvariables_from_iot_fleet, IoTTelemetryRecord

    records = [
        IoTTelemetryRecord(
            home_id=r.home_id,
            typology=r.typology,
            t_amb=r.t_amb,
            rh_amb=r.rh_amb,
            i_solar=r.i_solar,
            sensor_t_in_c=r.sensor_t_in_c,
            sensor_rh_in_pct=r.sensor_rh_in_pct,
            has_air_conditioning=r.has_air_conditioning,
            albedo=r.albedo,
            u_mat=r.u_mat,
        )
        for r in telemetry_records
    ]

    res = calibrate_crims_microvariables_from_iot_fleet(records)
    return res._asdict()


@router.post("/api/v1/municipal/change-detection")
def municipal_detect_rooftop_change(
    request: Request,
    payload: MunicipalChangeDetectionRequest,
    user: AuthenticatedUser = Depends(require_municipal_user),
) -> Dict[str, Any]:
    """Detects rooftop change using catalog basemap values and a fresh signed attestation."""
    from openalbedo.core.numeric import finite_float
    from openalbedo.ingestion.change_detection import detect_rooftop_change_and_staleness

    store = get_platform_store()
    record = store.get_building_record(payload.building_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Building not found.")
    enforce_jurisdiction(user, record.get("jurisdiction"))

    attestation_date = None
    if payload.photo_attestation_albedo is not None:
        if not payload.photo_proof_hash or not payload.photo_attestation_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Photo attestation overrides require a date and SHA-256 proof digest.",
            )
        try:
            parsed = datetime.fromisoformat(
                str(payload.photo_attestation_date).replace("Z", "+00:00")
            )
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            else:
                parsed = parsed.astimezone(timezone.utc)
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid attestation date.")
        age_days = (datetime.now(timezone.utc) - parsed).total_seconds() / 86400.0
        if age_days < -1.0 or age_days > 90.0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Photo attestation must be dated within the last 90 days.",
            )
        attestation_date = parsed.date().isoformat()

    basemap_albedo = max(0.0, min(1.0, finite_float(record.get("albedo_surface"), 0.20)))
    basemap_date = str(record.get("observation_date") or "2023-01-01")[:40]
    res = detect_rooftop_change_and_staleness(
        building_id=payload.building_id,
        basemap_albedo=basemap_albedo,
        basemap_acquisition_date=basemap_date,
        photo_attestation_albedo=payload.photo_attestation_albedo,
        photo_attestation_date=attestation_date,
    )
    store.record_audit(
        "municipal_change_detection",
        "building",
        payload.building_id,
        actor=user,
        details={
            "is_recent_retrofit_detected": res.is_recent_retrofit_detected,
            "photo_attestation_date": attestation_date,
        },
        ip_address=get_client_ip(request),
    )
    return res._asdict()

