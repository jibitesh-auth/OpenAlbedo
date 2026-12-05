"""
Authentication, Password Security & Role-Based Access Control (RBAC) for OpenAlbedo.

Roles:
- public_homeowner: General public / property owner access to residential dashboards,
  building search, calibration, saved properties, and support inquiries.
- municipal_readonly: Municipal observer access to municipal analytics, building dossiers,
  investigation history, and permitted CSV/print exports within assigned jurisdiction.
- municipal_officer: Authorized field/desk municipal officer able to inspect, verify,
  add administrative remarks, assign cases, flag data quality, and request lawful
  property registry reads (audit-logged).
- municipal_admin: Municipal administrator with cross-jurisdiction oversight, officer
  account provisioning, audit log inspection, community moderation, and registry governance.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from enum import Enum
from typing import FrozenSet, Optional, Set


class UserRole(str, Enum):
    PUBLIC_HOMEOWNER = "public_homeowner"
    MUNICIPAL_READONLY = "municipal_readonly"
    MUNICIPAL_OFFICER = "municipal_officer"
    MUNICIPAL_ADMIN = "municipal_admin"


VALID_ROLES: FrozenSet[str] = frozenset(r.value for r in UserRole)
MUNICIPAL_ROLES: FrozenSet[str] = frozenset({
    UserRole.MUNICIPAL_READONLY.value,
    UserRole.MUNICIPAL_OFFICER.value,
    UserRole.MUNICIPAL_ADMIN.value,
})

JURISDICTION_LABELS = {
    "BMC-ALL": "Bhubaneswar Municipal Corporation (All Zones)",
    "BMC-NORTH": "BMC North Zone (Mancheswar / Chandrasekharpur / Patia)",
    "BMC-SW": "BMC South-West Zone (Khandagiri / Nayapalli / Unit-8)",
    "BMC-SE": "BMC South-East Zone (Saheed Nagar / Janpath / Old Town)",
    "GLOBAL": "Global / Public Explorer",
}
VALID_JURISDICTIONS: FrozenSet[str] = frozenset(JURISDICTION_LABELS.keys())

# Explicit backend permission matrix
ROLE_PERMISSIONS: dict[str, FrozenSet[str]] = {
    UserRole.PUBLIC_HOMEOWNER.value: frozenset({
        "building:read",
        "building:analyze",
        "homeowner:portfolio",
        "community:submit",
    }),
    UserRole.MUNICIPAL_READONLY.value: frozenset({
        "building:read",
        "building:analyze",
        "municipal:read",
        "municipal:export",
    }),
    UserRole.MUNICIPAL_OFFICER.value: frozenset({
        "building:read",
        "building:analyze",
        "municipal:read",
        "municipal:export",
        "municipal:write",
        "municipal:moderate",
        "registry:read",
    }),
    UserRole.MUNICIPAL_ADMIN.value: frozenset({
        "building:read",
        "building:analyze",
        "municipal:read",
        "municipal:export",
        "municipal:write",
        "municipal:moderate",
        "registry:read",
        "registry:write",
        "municipal:admin_users",
        "municipal:audit_logs",
    }),
}

# OWASP Password Storage Cheat Sheet (2023+): PBKDF2-HMAC-SHA256 with at least 600,000
# iterations. Older hashes stay valid and are upgraded on the next successful sign-in.
_PBKDF2_ITERATIONS = 600_000
_PBKDF2_ALGO = "sha256"
SESSION_COOKIE_NAME = "openalbedo_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    email: str
    full_name: str
    role: str
    jurisdiction: str
    department: str
    designation: str
    employee_id: str
    is_active: bool

    @property
    def is_municipal(self) -> bool:
        return self.role in MUNICIPAL_ROLES

    @property
    def permissions(self) -> FrozenSet[str]:
        return ROLE_PERMISSIONS.get(self.role, frozenset())

    def has_permission(self, perm: str) -> bool:
        return perm in self.permissions

    def to_public_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "email": self.email,
            "full_name": self.full_name,
            "role": self.role,
            "jurisdiction": self.jurisdiction,
            "jurisdiction_label": JURISDICTION_LABELS.get(self.jurisdiction, self.jurisdiction),
            "department": self.department,
            "designation": self.designation,
            "employee_id": self.employee_id,
            "is_municipal": self.is_municipal,
            "permissions": sorted(self.permissions),
        }


# Passwords seen most often in public breach corpora; rejected outright.
_COMMON_PASSWORDS = frozenset("""
password password1 password12 password123 password1234 passw0rd p@ssword p@ssw0rd 12345678 123456789
1234567890 12341234 11111111 00000000 88888888 87654321 qwerty123 qwertyuiop qwerty12 1q2w3e4r 1qaz2wsx
iloveyou abc12345 abcd1234 admin123 administrator welcome1 welcome123 letmein1 sunshine princess
football baseball dragon123 monkey123 trustno1 superman starwars changeme changeme1 default1 india123
india@123 bharat123 openalbedo openalbedo1 openalbedo123
""".split())


def password_problem(password: str) -> str:
    """Return why a new password is unacceptable, or an empty string."""
    if not password or len(password) < 8:
        return "Password must be at least 8 characters long."
    if len(password) > 128:
        return "Password must be at most 128 characters long."
    if password.strip().lower() in _COMMON_PASSWORDS:
        return "This password is too common. Choose one that is harder to guess."
    if len(set(password)) < 4:
        return "Password is too repetitive. Use a longer mix of characters."
    return ""


def hash_password(password: str) -> str:
    """Derives a salted PBKDF2-HMAC-SHA256 password digest."""
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_{_PBKDF2_ALGO}${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification against a stored PBKDF2-HMAC-SHA256 digest."""
    if not password or not stored_hash:
        return False
    try:
        scheme, iter_s, salt_hex, dk_hex = stored_hash.split("$", 3)
        if scheme != f"pbkdf2_{_PBKDF2_ALGO}":
            return False
        iterations = int(iter_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def needs_rehash(stored_hash: str) -> bool:
    """True when a stored digest uses fewer iterations than the current policy."""
    try:
        return int(stored_hash.split("$", 3)[1]) < _PBKDF2_ITERATIONS
    except (ValueError, IndexError, AttributeError):
        return False


# Verified against when an email is unknown, so a failed sign-in takes the same time
# whether or not the account exists (no account enumeration by timing).
_DUMMY_HASH = None


def burn_password_check(password: str) -> None:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        salt = secrets.token_bytes(16)
        _DUMMY_HASH = f"pbkdf2_{_PBKDF2_ALGO}${_PBKDF2_ITERATIONS}${salt.hex()}${'00' * 32}"
    verify_password(password or "x", _DUMMY_HASH)


def hash_secret_phrase(phrase: str) -> str:
    """Hashes a user recovery phrase using PBKDF2-HMAC-SHA256 after normalizing whitespace."""
    normalized = " ".join((phrase or "").strip().lower().split())
    if len(normalized) < 12:
        raise ValueError("Recovery phrase must be at least 12 characters, for example three or four words.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, normalized.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_{_PBKDF2_ALGO}${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_secret_phrase(phrase: str, stored_hash: str) -> bool:
    normalized = " ".join((phrase or "").strip().lower().split())
    if not normalized or not stored_hash:
        return False
    return verify_password(normalized, stored_hash)


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def role_has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def can_access_jurisdiction(user: AuthenticatedUser, target_jurisdiction: Optional[str]) -> bool:
    """
    Enforces municipal jurisdiction boundaries:
    - municipal_admin or BMC-ALL officers can access any BMC zone.
    - Zone-scoped officers can only mutate records in their assigned zone (plus GLOBAL unzoned buildings).
    """
    if user.role == UserRole.MUNICIPAL_ADMIN.value or user.jurisdiction == "BMC-ALL":
        return True
    if not target_jurisdiction or target_jurisdiction == "GLOBAL":
        return True
    return user.jurisdiction == target_jurisdiction
