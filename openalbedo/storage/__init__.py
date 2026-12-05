"""
OpenAlbedo Persistent Storage, Authentication & RBAC Package.
"""

from .auth import (
    UserRole,
    VALID_ROLES,
    MUNICIPAL_ROLES,
    VALID_JURISDICTIONS,
    JURISDICTION_LABELS,
    AuthenticatedUser,
    hash_password,
    verify_password,
    hash_token,
    generate_session_token,
    role_has_permission,
    can_access_jurisdiction,
)
from .db import (
    PlatformStore,
    DEFAULT_PLATFORM_DB,
    assign_bmc_jurisdiction,
)

__all__ = [
    "UserRole",
    "VALID_ROLES",
    "MUNICIPAL_ROLES",
    "VALID_JURISDICTIONS",
    "JURISDICTION_LABELS",
    "AuthenticatedUser",
    "hash_password",
    "verify_password",
    "hash_token",
    "generate_session_token",
    "role_has_permission",
    "can_access_jurisdiction",
    "PlatformStore",
    "DEFAULT_PLATFORM_DB",
    "assign_bmc_jurisdiction",
]
