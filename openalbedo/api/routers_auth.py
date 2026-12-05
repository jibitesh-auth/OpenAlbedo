"""
Authentication, Session Management, Password Recovery & Support Routes.
"""

import os
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from openalbedo.api.deps import (
    constant_time_compare,
    extract_session_token,
    get_client_ip,
    get_current_user_optional,
    get_platform_store,
    is_secure_request,
    require_authenticated_user,
)
from openalbedo.api.schemas import (
    BootstrapMunicipalAdminRequest,
    LoginRequest,
    PasswordResetConfirmRequest,
    PasswordResetPhraseRequest,
    ProfileUpdateRequest,
    RegisterHomeownerRequest,
    SupportContactRequest,
)
from openalbedo.storage.auth import (
    AuthenticatedUser,
    MUNICIPAL_ROLES,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    UserRole,
)
from openalbedo.storage.db import BootstrapConflictError
from openalbedo.api import security

# Officer sessions carry write access to municipal records, so they expire sooner.
MUNICIPAL_SESSION_TTL_SECONDS = 12 * 3600

router = APIRouter(tags=["Authentication & Accounts"])


def _set_session_cookie(response: Response, request: Request, token: str, max_age: int = SESSION_TTL_SECONDS) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=is_secure_request(request),
        path="/",
    )


@router.post("/api/v1/auth/register")
def register_homeowner(payload: RegisterHomeownerRequest, request: Request, response: Response) -> Dict[str, Any]:
    """
    Public registration endpoint strictly locked to `public_homeowner` role.
    Prevents privilege escalation regardless of payload fields.
    """
    store = get_platform_store()
    try:
        user = store.create_user(
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            role=UserRole.PUBLIC_HOMEOWNER.value,
            jurisdiction="GLOBAL",
            recovery_phrase=payload.recovery_phrase,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    token = store.create_session(
        user,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    _set_session_cookie(response, request, token)
    store.record_audit("homeowner_registered", "user", user.user_id, actor=user, ip_address=get_client_ip(request))
    # Token is delivered only via the HttpOnly cookie; echoing it in JSON would
    # allow any script on the page to steal the session.
    return {
        "user": user.to_public_dict(),
        "redirect_to": "/portal/homeowner",
    }


@router.post("/api/v1/auth/login")
def login(payload: LoginRequest, request: Request, response: Response) -> Dict[str, Any]:
    store = get_platform_store()
    ip = get_client_ip(request)
    email_key = f"login:{payload.email}"
    security.ensure_not_locked(email_key)
    user = store.authenticate_user(payload.email, payload.password)
    if user is None:
        # Per-account lockout stops password guessing spread across many IPs. One IP
        # spraying many accounts is capped by the per-IP rate limit on this route.
        security.record_failure(email_key)
        store.record_audit(
            "login_failed",
            "auth",
            payload.email.strip().lower(),
            details={"portal_type": payload.portal_type or ""},
            ip_address=ip,
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")

    if payload.portal_type == "municipal" and not user.is_municipal:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is a Homeowner/Public user and is not authorized for the Municipal Government Portal.",
        )

    security.record_success(email_key)
    ttl = MUNICIPAL_SESSION_TTL_SECONDS if user.is_municipal else SESSION_TTL_SECONDS
    token = store.create_session(user, ip_address=ip, user_agent=request.headers.get("user-agent", ""), ttl_seconds=ttl)
    _set_session_cookie(response, request, token, max_age=ttl)
    store.record_audit("login_success", "auth", user.user_id, actor=user, ip_address=ip)
    redirect_to = "/portal/municipal" if user.is_municipal else "/portal/homeowner"
    # Token is delivered only via the HttpOnly cookie; echoing it in JSON would
    # allow any script on the page to steal the session.
    return {
        "user": user.to_public_dict(),
        "redirect_to": redirect_to,
    }


@router.post("/api/v1/auth/logout")
def logout(request: Request, response: Response) -> Dict[str, str]:
    tok = extract_session_token(request)
    if tok:
        store = get_platform_store()
        user = store.get_user_by_session_token(tok)
        store.delete_session(tok)
        if user:
            store.record_audit("logout", "auth", user.user_id, actor=user, ip_address=get_client_ip(request))
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/api/v1/auth/me")
def auth_me(user: Optional[AuthenticatedUser] = Depends(get_current_user_optional)) -> Dict[str, Any]:
    if user is None:
        return {"authenticated": False, "user": None}
    return {"authenticated": True, "user": user.to_public_dict()}


@router.patch("/api/v1/auth/profile")
def update_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    store = get_platform_store()
    try:
        updated = store.update_user_profile(
            user_id=user.user_id,
            full_name=payload.full_name,
            department=payload.department if user.is_municipal else None,
            designation=payload.designation if user.is_municipal else None,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    store.record_audit("profile_updated", "user", user.user_id, actor=updated, ip_address=get_client_ip(request))
    return {"user": updated.to_public_dict()}


@router.post("/api/v1/auth/password-reset/phrase")
def reset_password_via_phrase(payload: PasswordResetPhraseRequest, request: Request) -> Dict[str, str]:
    store = get_platform_store()
    key = f"phrase:{payload.email}"
    security.ensure_not_locked(key)
    try:
        ok = store.reset_password_with_recovery_phrase(payload.email, payload.recovery_phrase, payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not ok:
        security.record_failure(key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email or recovery phrase did not match an active account with recovery enabled.",
        )
    store.record_audit("password_reset_phrase", "user", payload.email.strip().lower(), ip_address=get_client_ip(request))
    return {"status": "password_updated"}


@router.post("/api/v1/auth/password-reset/confirm")
def confirm_password_reset_token(payload: PasswordResetConfirmRequest, request: Request) -> Dict[str, str]:
    store = get_platform_store()
    key = f"reset:{payload.email}"
    security.ensure_not_locked(key)
    try:
        ok = store.confirm_password_reset_token(payload.email, payload.reset_token, payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not ok:
        security.record_failure(key)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired password reset token.")
    store.record_audit("password_reset_token_confirmed", "user", payload.email.strip().lower(), ip_address=get_client_ip(request))
    return {"status": "password_updated"}


@router.get("/api/v1/auth/municipal/bootstrap-status")
def municipal_bootstrap_status() -> Dict[str, Any]:
    store = get_platform_store()
    return {
        "has_municipal_admin": store.count_users(UserRole.MUNICIPAL_ADMIN.value) > 0,
        "bootstrap_enabled": bool(os.environ.get("OPENALBEDO_ADMIN_KEY", "").strip()),
    }


@router.post("/api/v1/auth/municipal/bootstrap")
def bootstrap_municipal_admin(
    payload: BootstrapMunicipalAdminRequest,
    request: Request,
    response: Response,
) -> Dict[str, Any]:
    """
    One-time initialization of the first `municipal_admin` account using `OPENALBEDO_ADMIN_KEY`.
    Blocked permanently once at least one municipal_admin exists.
    """
    store = get_platform_store()
    expected_key = os.environ.get("OPENALBEDO_ADMIN_KEY", "").strip()
    if not expected_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OPENALBEDO_ADMIN_KEY is not configured on the server; provision via scripts/provision_municipal_accounts.py.",
        )
    ip_key = f"adminkey:{get_client_ip(request)}"
    security.ensure_not_locked(ip_key)
    if not constant_time_compare(payload.admin_key.strip(), expected_key):
        security.record_failure(ip_key)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid OPENALBEDO_ADMIN_KEY.")

    try:
        admin_user = store.create_user(
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            role=UserRole.MUNICIPAL_ADMIN.value,
            jurisdiction="BMC-ALL",
            department=payload.department,
            designation=payload.designation,
            employee_id=payload.employee_id,
            only_role_if_empty=UserRole.MUNICIPAL_ADMIN.value,
        )
    except BootstrapConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A municipal administrator already exists. Contact your administrator to provision additional officer accounts.",
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    token = store.create_session(admin_user, ip_address=get_client_ip(request), user_agent=request.headers.get("user-agent", ""),
                                 ttl_seconds=MUNICIPAL_SESSION_TTL_SECONDS)
    _set_session_cookie(response, request, token, max_age=MUNICIPAL_SESSION_TTL_SECONDS)
    store.record_audit("municipal_admin_bootstrapped", "user", admin_user.user_id, actor=admin_user, ip_address=get_client_ip(request))
    return {"user": admin_user.to_public_dict(), "redirect_to": "/portal/municipal"}


@router.post("/api/v1/support/contact")
def submit_support_inquiry(
    payload: SupportContactRequest,
    request: Request,
    user: Optional[AuthenticatedUser] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    store = get_platform_store()
    res = store.create_support_inquiry(
        name=payload.name,
        email=payload.email,
        organization=payload.organization,
        category=payload.category,
        message=payload.message,
        user_id=user.user_id if user else "",
    )
    store.record_audit("support_inquiry_submitted", "support", res["inquiry_id"], actor=user, ip_address=get_client_ip(request))
    return res
