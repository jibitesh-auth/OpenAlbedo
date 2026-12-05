"""
Shared FastAPI Dependencies: PlatformStore singleton, Auth extraction, and RBAC enforcement.
"""

import hmac
import os
import threading
from typing import Optional
from fastapi import Depends, HTTPException, Request, status

from openalbedo.engine.pipeline import OpenAlbedoPipeline
from openalbedo.storage import PlatformStore
from openalbedo.storage.auth import (
    AuthenticatedUser,
    MUNICIPAL_ROLES,
    SESSION_COOKIE_NAME,
    can_access_jurisdiction,
)

_STORE_LOCK = threading.Lock()
_platform_store: Optional[PlatformStore] = None
_pipeline_lock = threading.Lock()
_shared_pipeline: Optional[OpenAlbedoPipeline] = None


def constant_time_compare(a: str, b: str) -> bool:
    """Constant-time comparison of arbitrary unicode strings.

    `hmac.compare_digest` only accepts str containing ASCII; user-supplied keys can
    contain non-ASCII characters, which would otherwise raise TypeError (HTTP 500).
    """
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def get_platform_store() -> PlatformStore:
    global _platform_store
    if _platform_store is None:
        with _STORE_LOCK:
            if _platform_store is None:
                store = PlatformStore()
                store.ensure_bhubaneswar_indexed()
                _platform_store = store
    return _platform_store


def get_shared_pipeline() -> OpenAlbedoPipeline:
    global _shared_pipeline
    if _shared_pipeline is None:
        with _pipeline_lock:
            if _shared_pipeline is None:
                _shared_pipeline = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    return _shared_pipeline


def is_secure_request(request: Request) -> bool:
    """True for HTTPS, including a trusted TLS-terminating proxy hop."""
    if request.url.scheme == "https":
        return True
    if os.environ.get("OPENALBEDO_TRUST_PROXY", "").lower() in ("1", "true", "yes"):
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        return proto == "https"
    return False


def get_client_ip(request: Request) -> str:
    # Only honor X-Forwarded-For when explicitly trusted (e.g., behind a known proxy).
    if os.environ.get("OPENALBEDO_TRUST_PROXY", "").lower() in ("1", "true", "yes"):
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if fwd:
            return fwd
    return request.client.host if request.client else "unknown"


def extract_session_token(request: Request) -> str:
    auth_hdr = request.headers.get("authorization", "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return request.cookies.get(SESSION_COOKIE_NAME, "").strip()


def get_current_user_optional(request: Request) -> Optional[AuthenticatedUser]:
    tok = extract_session_token(request)
    if not tok:
        return None
    return get_platform_store().get_user_by_session_token(tok)


def require_authenticated_user(
    user: Optional[AuthenticatedUser] = Depends(get_current_user_optional),
) -> AuthenticatedUser:
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in to continue.",
        )
    return user


def require_municipal_user(
    user: AuthenticatedUser = Depends(require_authenticated_user),
) -> AuthenticatedUser:
    if user.role not in MUNICIPAL_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Municipal authorization required. Public/homeowner accounts cannot access municipal governance routes.",
        )
    return user


def require_permission(perm: str):
    def _dep(user: AuthenticatedUser = Depends(require_authenticated_user)) -> AuthenticatedUser:
        if not user.has_permission(perm):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions: '{perm}' is required for this action.",
            )
        return user
    return _dep


def enforce_jurisdiction(user: AuthenticatedUser, target_jurisdiction: Optional[str]) -> None:
    if not can_access_jurisdiction(user, target_jurisdiction):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Access denied outside assigned municipal jurisdiction '{user.jurisdiction}'. "
                f"Target parcel belongs to '{target_jurisdiction}'."
            ),
        )
