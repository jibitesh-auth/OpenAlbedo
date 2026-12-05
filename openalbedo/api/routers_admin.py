"""The founders' console: /admin and /api/v1/admin/*.

Only the people named in OPENALBEDO_OWNER_EMAILS (comma separated) can use it, and only
while signed in. To everyone else the page does not exist: it answers 404, is never linked,
is left out of the API docs and is never indexed or cached. Scripts on the server may still
call the review endpoints with the X-Admin-Key header (OPENALBEDO_ADMIN_KEY), which is
locked out after repeated wrong guesses.

Council (municipal) accounts manage their own officers in their own workspace; they have no
access here.
"""
from __future__ import annotations

import importlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from openalbedo.api import deps as api_deps
from openalbedo.api import security as api_security
from openalbedo.learning.store import get_learning_store
from openalbedo.storage.auth import AuthenticatedUser

router = APIRouter(include_in_schema=False)

_REPO = Path(__file__).resolve().parents[2]
_PRIVATE_HEADERS = {
    "Cache-Control": "no-store, max-age=0",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Referrer-Policy": "no-referrer",
}
_NOT_FOUND = "Not Found"  # word for word what any unknown address returns


def owner_emails() -> frozenset:
    raw = os.environ.get("OPENALBEDO_OWNER_EMAILS", "")
    return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())


def is_owner(user: Optional[AuthenticatedUser]) -> bool:
    return bool(user and user.is_active and user.email.strip().lower() in owner_emails())


def current_owner(request: Request) -> Optional[AuthenticatedUser]:
    user = api_deps.get_current_user_optional(request)
    return user if is_owner(user) else None


def require_owner(request: Request) -> AuthenticatedUser:
    """Signed-in founder, or a plain 404 so nobody learns the console exists."""
    user = current_owner(request)
    if user is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return user


def require_owner_or_key(request: Request) -> Optional[AuthenticatedUser]:
    """For the review endpoints: a signed-in founder, or a server script holding the admin key."""
    user = current_owner(request)
    if user is not None:
        return user
    expected = os.environ.get("OPENALBEDO_ADMIN_KEY", "").strip()
    provided = request.headers.get("x-admin-key", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="OPENALBEDO_ADMIN_KEY is not configured on the server.")
    ip_key = f"adminkey:{api_deps.get_client_ip(request)}"
    api_security.ensure_not_locked(ip_key)
    if not api_deps.constant_time_compare(provided, expected):
        api_security.record_failure(ip_key)
        raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header.")
    return None


def audit(request: Request, actor: Optional[AuthenticatedUser], action: str, kind: str, rid: str, **details: Any) -> None:
    try:
        api_deps.get_platform_store().record_audit(
            action, kind, rid, actor=actor, details=details or None, ip_address=api_deps.get_client_ip(request))
    except Exception:  # the decision stands even if the log write fails; never block on it
        pass


def _app():
    return importlib.import_module("openalbedo.api.app")


# --- Page ---------------------------------------------------------------------

@router.get("/admin", response_class=HTMLResponse)
def console_page(request: Request):
    require_owner(request)
    resp = _app()._render_page(request, "admin.html")
    resp.headers.update(_PRIVATE_HEADERS)
    return resp


# --- Overview ------------------------------------------------------------------

_PLACES = {
    ("85.8338", "20.2382"): "Bhubaneswar, Old Town",
    ("77.2300", "28.6560"): "Delhi, Chandni Chowk",
    ("-112.0740", "33.4490"): "Phoenix, downtown",
}


def _validation_runs() -> List[Dict[str, Any]]:
    out = []
    for f in sorted((_REPO / "data" / "validation").glob("landsat_*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        dn = d.get("day_night_model") or {}
        af = d.get("afternoon_model") or {}
        _, lon, lat, start = (f.stem.split("_") + ["", "", ""])[:4]
        out.append({
            "file": f.name, "place": _PLACES.get((lon, lat), f"{lat}, {lon}"), "from": start,
            "passes": len(d.get("passes") or []),
            "rmse_day_night": dn.get("mean_rmse_c"), "bias_day_night": dn.get("mean_bias_c"),
            "rmse_afternoon": af.get("mean_rmse_c"),
        })
    return out


@router.get("/api/v1/admin/overview")
def overview(request: Request):
    require_owner(request)
    store = api_deps.get_platform_store()
    learning = get_learning_store()
    community = _app().get_community_store()
    people = store.admin_people()
    for u in people["recent"]:
        u["is_owner"] = u["email"].strip().lower() in owner_emails()
    data = {
        "generated_at": time.time(),
        "people": people,
        "queue": {
            "roof": learning.pending("roof_reports", limit=200),
            "map": learning.pending("map_reports", limit=200),
            "places": community.list_all_for_admin(status_filter="pending", limit=200),
        },
        "learning": learning.stats(),
        "demand": learning.top_demand(limit=20),
        "leaderboard": learning.leaderboard(limit=10),
        "inquiries": store.list_support_inquiries(limit=50),
        "audit": store.list_audit_logs(limit=60),
        "validation": _validation_runs(),
        "system": {
            "buildings_indexed": store.count_indexed_buildings(),
            "community_places": community.count_places(),
        },
    }
    return _private_json(data)


def _private_json(data: Dict[str, Any]):
    from fastapi.responses import JSONResponse
    return JSONResponse(data, headers=_PRIVATE_HEADERS)


# --- Review queue ---------------------------------------------------------------

_REPORT_TABLES = {"map": "map_reports", "roof": "roof_reports"}


@router.get("/api/v1/admin/contributions/{kind}")
def pending_contributions(kind: str, request: Request):
    require_owner_or_key(request)
    table = _REPORT_TABLES.get(kind)
    if table is None:
        raise HTTPException(status_code=404, detail="Use map or roof.")
    return {"pending": get_learning_store().pending(table)}


@router.post("/api/v1/admin/contributions/{kind}/{report_id}/{decision}")
def review_contribution(kind: str, report_id: str, decision: str, request: Request):
    actor = require_owner_or_key(request)
    table = _REPORT_TABLES.get(kind)
    if table is None or decision not in ("approve", "reject"):
        raise HTTPException(status_code=404, detail="Use /map|roof/{id}/approve|reject.")
    if not get_learning_store().review(table, report_id, decision == "approve"):
        raise HTTPException(status_code=404, detail="No pending report with that id.")
    audit(request, actor, f"{kind}_report_{decision}d", table, report_id)
    return {"status": decision + "d", "report_id": report_id}


@router.get("/api/v1/admin/community/places")
def list_places(request: Request, status_filter: Optional[str] = None):
    require_owner_or_key(request)
    return {"places": _app().get_community_store().list_all_for_admin(status_filter=status_filter)}


@router.post("/api/v1/admin/community/places/{place_id}/approve")
def approve_place(place_id: str, request: Request):
    actor = require_owner_or_key(request)
    if not _app().get_community_store().approve_place(place_id):
        raise HTTPException(status_code=404, detail=f"Place '{place_id}' not found.")
    audit(request, actor, "place_approved", "community_places", place_id)
    return {"status": "approved", "place_id": place_id}


@router.delete("/api/v1/admin/community/places/{place_id}")
def reject_place(place_id: str, request: Request):
    actor = require_owner_or_key(request)
    if not _app().get_community_store().reject_place(place_id):
        raise HTTPException(status_code=404, detail=f"Place '{place_id}' not found.")
    audit(request, actor, "place_rejected", "community_places", place_id)
    return {"status": "deleted", "place_id": place_id}


# --- People ----------------------------------------------------------------------

class ActiveUpdate(BaseModel):
    is_active: bool


@router.post("/api/v1/admin/people/{user_id}/active")
def set_active(user_id: str, payload: ActiveUpdate, request: Request):
    actor = require_owner(request)
    if user_id == actor.user_id:
        raise HTTPException(status_code=400, detail="You cannot suspend your own account.")
    store = api_deps.get_platform_store()
    target = next((u for u in store.admin_people(limit=1000)["recent"] if u["user_id"] == user_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="No such account.")
    if target["email"].strip().lower() in owner_emails():
        raise HTTPException(status_code=400, detail="Founder accounts cannot be suspended here.")
    store.set_user_active(user_id, payload.is_active)
    audit(request, actor, "account_restored" if payload.is_active else "account_suspended", "users", user_id)
    return {"user_id": user_id, "is_active": payload.is_active}
