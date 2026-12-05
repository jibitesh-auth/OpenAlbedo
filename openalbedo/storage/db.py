"""
OpenAlbedo Platform SQLite Store (`data/openalbedo_platform.db`).

Manages:
1. User accounts, salted PBKDF2 credentials, session tokens & password reset tokens
2. Indexed building catalog (`buildings_index`) hydrated from Overture GeoParquet (232,140+ footprints)
3. Historical building analyses ledger (`building_analyses`)
4. Homeowner saved properties (`saved_buildings`)
5. Municipal investigation cases, verification/inspection workflow & immutable history (`municipal_cases`, `municipal_case_history`)
6. Separated restricted property registry (`authorized_property_records`) with mandatory audit logging
7. Security & administrative audit trail (`audit_logs`) & support inquiries (`support_inquiries`)
"""

import contextlib
import json
import logging
import math
import os
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import numpy as np

from .auth import (
    AuthenticatedUser,
    JURISDICTION_LABELS,
    MUNICIPAL_ROLES,
    SESSION_TTL_SECONDS,
    UserRole,
    VALID_JURISDICTIONS,
    VALID_ROLES,
    burn_password_check,
    generate_session_token,
    hash_password,
    hash_secret_phrase,
    hash_token,
    needs_rehash,
    verify_password,
    verify_secret_phrase,
)

logger = logging.getLogger(__name__)


class BootstrapConflictError(RuntimeError):
    """Raised when an atomic one-role-only user creation finds that role already occupied."""


_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PLATFORM_DB = _REPO_ROOT / "data" / "openalbedo_platform.db"
DEFAULT_RAW_PARQUET = _REPO_ROOT / "data" / "bhubaneswar_overture_buildings.parquet"
DEFAULT_ENRICHED_PARQUET = _REPO_ROOT / "data" / "bhubaneswar_overture_enriched.parquet"

# Reference localities within Bhubaneswar Municipal Corporation (from GeoNames & Overture)
_BMC_LOCALITY_ANCHORS: List[Tuple[str, float, float]] = [
    ("Mancheswar", 20.3218, 85.8449),
    ("Chandrasekharpur / Patia", 20.3350, 85.8180),
    ("Khandagiri", 20.2597, 85.7899),
    ("Sijua / Patrapada", 20.2296, 85.7744),
    ("Biju Patnaik Airport / Unit-8", 20.2444, 85.8178),
    ("Nayapalli / Jayadev Vihar", 20.2945, 85.8166),
    ("Janpath / Unit-3 / Central", 20.2724, 85.8339),
    ("Saheed Nagar", 20.2895, 85.8450),
    ("Lingaraj / Old Town", 20.2350, 85.8159),
    ("Sarkantra / Pokhariput", 20.2283, 85.7962),
    ("Rasulgarh / Endrapal", 20.2850, 85.8750),
    ("Umadeibrahmpur / East", 20.2404, 85.8876),
]

VALID_VERIFICATION_STATUSES = frozenset({
    "unreviewed",
    "pending_inspection",
    "field_verified",
    "subsidy_approved",
    "intervention_completed",
    "data_incomplete_flagged",
})

VALID_INSPECTION_STATUSES = frozenset({
    "not_scheduled",
    "scheduled",
    "inspected",
    "recheck_required",
})


def assign_bmc_jurisdiction(lat: float, lon: float) -> str:
    """Maps WGS84 coordinates inside greater Bhubaneswar to BMC administrative zones."""
    if not (20.18 <= lat <= 20.40 and 85.72 <= lon <= 85.94):
        return "GLOBAL"
    if lat >= 20.305:
        return "BMC-NORTH"
    if lon < 85.825:
        return "BMC-SW"
    return "BMC-SE"


def _assign_nearest_locality_vectorized(lats: np.ndarray, lons: np.ndarray) -> List[str]:
    a_lats = np.array([a[1] for a in _BMC_LOCALITY_ANCHORS], dtype=np.float64)
    a_lons = np.array([a[2] for a in _BMC_LOCALITY_ANCHORS], dtype=np.float64)
    names = [a[0] for a in _BMC_LOCALITY_ANCHORS]

    # Cos-weighted squared distance at ~20.28N
    cos_lat = math.cos(math.radians(20.28))
    dlat = lats[:, None] - a_lats[None, :]
    dlon = (lons[:, None] - a_lons[None, :]) * cos_lat
    dist2 = dlat * dlat + dlon * dlon
    nearest_idx = np.argmin(dist2, axis=1)
    return [names[int(i)] for i in nearest_idx]


def _nearest_locality_single(lat: float, lon: float) -> str:
    if assign_bmc_jurisdiction(lat, lon) == "GLOBAL":
        return "Global Explorer"
    cos_lat = math.cos(math.radians(lat))
    best_name = _BMC_LOCALITY_ANCHORS[0][0]
    best_d2 = float("inf")
    for name, alat, alon in _BMC_LOCALITY_ANCHORS:
        d2 = (lat - alat) ** 2 + ((lon - alon) * cos_lat) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_name = name
    return best_name


def compute_completeness_pct(
    has_observed_height: bool,
    has_observed_material_tag: bool,
    has_observed_name: bool,
    has_satellite_calibration: bool,
    has_cnn_material: bool,
) -> float:
    """
    Computes transparent 0-100% data completeness score for a building footprint:
    - Footprint polygon & geodesic area (always present once indexed): 25%
    - Observed height or floors from cadastre/Overture: 20%
    - Observed building name or typology tag: 15%
    - Verified roof material (tag or CNN inference): 20%
    - Calibrated radiometric albedo (30cm ESRI or Sentinel-2 SH-CC): 20%
    """
    score = 25.0
    if has_observed_height:
        score += 20.0
    if has_observed_name:
        score += 15.0
    if has_observed_material_tag or has_cnn_material:
        score += 20.0
    if has_satellite_calibration:
        score += 20.0
    return min(100.0, score)


class PlatformStore:
    """Thread-safe SQLite repository powering auth, building profiles, homeowner and municipal workflows."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        raw_parquet_path: Optional[Path] = None,
        enriched_parquet_path: Optional[Path] = None,
        auto_hydrate: bool = True,
    ):
        self.db_path = Path(db_path) if db_path else DEFAULT_PLATFORM_DB
        self.raw_parquet_path = Path(raw_parquet_path) if raw_parquet_path else DEFAULT_RAW_PARQUET
        self.enriched_parquet_path = Path(enriched_parquet_path) if enriched_parquet_path else DEFAULT_ENRICHED_PARQUET
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._hydrated = False
        self._overview_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._init_schema()
        if auto_hydrate:
            self.bootstrap_env_admin()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.isolation_level = None
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA foreign_keys=ON")
        except sqlite3.OperationalError:
            pass
        conn.isolation_level = ""
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    recovery_hash TEXT DEFAULT '',
                    role TEXT NOT NULL,
                    jurisdiction TEXT NOT NULL DEFAULT 'GLOBAL',
                    department TEXT DEFAULT '',
                    designation TEXT DEFAULT '',
                    employee_id TEXT DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    last_login_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_users_role ON users(role, jurisdiction);

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    ip_address TEXT DEFAULT '',
                    user_agent TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

                CREATE TABLE IF NOT EXISTS password_reset_tokens (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL,
                    issued_by TEXT DEFAULT 'self'
                );

                CREATE TABLE IF NOT EXISTS buildings_index (
                    building_id TEXT PRIMARY KEY,
                    source_raw_id TEXT DEFAULT '',
                    source_dataset TEXT NOT NULL DEFAULT 'overture_2026-11-18.0',
                    name TEXT DEFAULT '',
                    city TEXT NOT NULL DEFAULT 'Bhubaneswar',
                    jurisdiction TEXT NOT NULL DEFAULT 'BMC-SE',
                    locality TEXT DEFAULT '',
                    typology TEXT NOT NULL DEFAULT 'Residential',
                    centroid_lon REAL NOT NULL,
                    centroid_lat REAL NOT NULL,
                    xmin REAL,
                    ymin REAL,
                    xmax REAL,
                    ymax REAL,
                    area_m2 REAL NOT NULL,
                    height_m REAL NOT NULL,
                    street_width_m REAL NOT NULL DEFAULT 11.5,
                    svf REAL NOT NULL DEFAULT 0.65,
                    has_observed_height INTEGER NOT NULL DEFAULT 0,
                    has_observed_material_tag INTEGER NOT NULL DEFAULT 0,
                    has_observed_name INTEGER NOT NULL DEFAULT 0,
                    data_completeness_pct REAL NOT NULL DEFAULT 25.0,
                    analysis_status TEXT NOT NULL DEFAULT 'prior_screened',
                    material TEXT NOT NULL DEFAULT 'Reinforced Concrete Slab',
                    material_source TEXT NOT NULL DEFAULT 'morphological_prior',
                    material_confidence REAL,
                    albedo_observed REAL NOT NULL DEFAULT 0.23,
                    albedo_surface REAL NOT NULL DEFAULT 0.23,
                    albedo_target REAL NOT NULL DEFAULT 0.72,
                    albedo_source TEXT NOT NULL DEFAULT 'morphological_prior',
                    is_canyon_gated INTEGER NOT NULL DEFAULT 0,
                    is_paint_blocked INTEGER NOT NULL DEFAULT 0,
                    is_glint_removed INTEGER NOT NULL DEFAULT 0,
                    t_in_base_c REAL,
                    t_in_cool_c REAL,
                    t_wb_base_c REAL,
                    t_wb_cool_c REAL,
                    relief_t_in_c REAL,
                    relief_t_wb_c REAL,
                    recommended_action TEXT DEFAULT '',
                    geometry_json TEXT DEFAULT '',
                    observation_date TEXT DEFAULT '',
                    last_analyzed_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_bldg_raw_id ON buildings_index(source_raw_id);
                CREATE INDEX IF NOT EXISTS idx_bldg_jurisdiction ON buildings_index(jurisdiction, analysis_status);
                CREATE INDEX IF NOT EXISTS idx_bldg_locality ON buildings_index(locality);
                CREATE INDEX IF NOT EXISTS idx_bldg_name ON buildings_index(name);
                CREATE INDEX IF NOT EXISTS idx_bldg_coords ON buildings_index(centroid_lat, centroid_lon);
                CREATE INDEX IF NOT EXISTS idx_bldg_material ON buildings_index(material);
                CREATE INDEX IF NOT EXISTS idx_bldg_twb ON buildings_index(t_wb_base_c);
                CREATE INDEX IF NOT EXISTS idx_bldg_area ON buildings_index(area_m2);

                CREATE VIRTUAL TABLE IF NOT EXISTS buildings_fts USING fts5(
                    building_id,
                    source_raw_id,
                    name,
                    locality,
                    content='buildings_index',
                    content_rowid='rowid',
                    tokenize='unicode61'
                );

                CREATE TABLE IF NOT EXISTS building_analyses (
                    analysis_id TEXT PRIMARY KEY,
                    building_id TEXT NOT NULL,
                    user_id TEXT DEFAULT '',
                    analysis_type TEXT NOT NULL,
                    calibration_mode TEXT NOT NULL,
                    sentinel2_available INTEGER NOT NULL DEFAULT 0,
                    sentinel2_scenes_json TEXT DEFAULT '[]',
                    observation_date TEXT DEFAULT '',
                    material TEXT NOT NULL,
                    material_confidence REAL,
                    material_probabilities_json TEXT DEFAULT '{}',
                    observed_albedo REAL NOT NULL,
                    surface_albedo REAL NOT NULL,
                    uncalibrated_rgb_luminance REAL,
                    sentinel2_care_albedo REAL,
                    shadow_fraction REAL,
                    svf REAL NOT NULL,
                    is_canyon_gated INTEGER NOT NULL DEFAULT 0,
                    is_glint_removed INTEGER NOT NULL DEFAULT 0,
                    t_amb_c REAL NOT NULL,
                    rh_amb_pct REAL NOT NULL,
                    i_solar_wm2 REAL NOT NULL,
                    t_in_base_c REAL NOT NULL,
                    t_in_cool_c REAL NOT NULL,
                    t_wb_base_c REAL NOT NULL,
                    t_wb_cool_c REAL NOT NULL,
                    relief_t_in_c REAL NOT NULL,
                    relief_t_wb_c REAL NOT NULL,
                    recommended_intervention TEXT DEFAULT '',
                    diagnostic_note TEXT DEFAULT '',
                    patch_png_base64 TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_analyses_bldg ON building_analyses(building_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_analyses_user ON building_analyses(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS saved_buildings (
                    save_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    building_id TEXT NOT NULL,
                    custom_label TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    snapshot_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(user_id, building_id)
                );
                CREATE INDEX IF NOT EXISTS idx_saved_user ON saved_buildings(user_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS workspace_projects (
                    project_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    bbox_json TEXT DEFAULT '[]',
                    conditions_json TEXT DEFAULT '{}',
                    plan_json TEXT DEFAULT '{}',
                    annotations_json TEXT DEFAULT '{}',
                    results_json TEXT DEFAULT '',
                    summary_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_projects_user ON workspace_projects(user_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS municipal_cases (
                    building_id TEXT PRIMARY KEY,
                    jurisdiction TEXT NOT NULL DEFAULT 'BMC-SE',
                    verification_status TEXT NOT NULL DEFAULT 'unreviewed',
                    inspection_status TEXT NOT NULL DEFAULT 'not_scheduled',
                    priority_tier TEXT NOT NULL DEFAULT 'standard',
                    assigned_officer_id TEXT DEFAULT '',
                    assigned_officer_name TEXT DEFAULT '',
                    data_quality_flags_json TEXT DEFAULT '[]',
                    latest_remark TEXT DEFAULT '',
                    updated_by TEXT DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mcase_status ON municipal_cases(jurisdiction, verification_status, inspection_status);

                CREATE TABLE IF NOT EXISTS municipal_case_history (
                    event_id TEXT PRIMARY KEY,
                    building_id TEXT NOT NULL,
                    actor_user_id TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    previous_status TEXT DEFAULT '',
                    new_status TEXT DEFAULT '',
                    remark TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mhist_bldg ON municipal_case_history(building_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS authorized_property_records (
                    building_id TEXT PRIMARY KEY,
                    municipal_holding_no TEXT DEFAULT '',
                    verified_owner_name TEXT DEFAULT '',
                    lawful_contact_ref TEXT DEFAULT '',
                    verified_postal_address TEXT DEFAULT '',
                    source_registry TEXT NOT NULL DEFAULT '',
                    consent_or_legal_basis TEXT NOT NULL DEFAULT '',
                    verified_by_admin TEXT NOT NULL DEFAULT '',
                    verified_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    log_id TEXT PRIMARY KEY,
                    actor_user_id TEXT DEFAULT '',
                    actor_email TEXT DEFAULT '',
                    actor_role TEXT DEFAULT '',
                    action TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    resource_id TEXT DEFAULT '',
                    details_json TEXT DEFAULT '{}',
                    ip_address TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(created_at DESC);

                CREATE TABLE IF NOT EXISTS support_inquiries (
                    inquiry_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    organization TEXT DEFAULT '',
                    category TEXT DEFAULT 'general',
                    message TEXT NOT NULL,
                    user_id TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS index_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # Self-heal FTS index if buildings_index was populated before buildings_fts existed
            idx_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM buildings_index").fetchone()["c"])
            if idx_cnt > 0:
                try:
                    fts_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM buildings_fts_docsize").fetchone()["c"])
                except sqlite3.OperationalError:
                    fts_cnt = 0
                if fts_cnt == 0:
                    conn.execute("INSERT INTO buildings_fts(buildings_fts) VALUES('rebuild')")
            conn.commit()

    # ------------------------------------------------------------------
    # Audit Logging
    # ------------------------------------------------------------------
    def record_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str = "",
        actor: Optional[AuthenticatedUser] = None,
        details: Optional[Dict[str, Any]] = None,
        ip_address: str = "",
    ) -> str:
        log_id = f"AUD_{uuid.uuid4().hex[:12].upper()}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs
                (log_id, actor_user_id, actor_email, actor_role, action, resource_type, resource_id, details_json, ip_address, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    actor.user_id if actor else "",
                    actor.email if actor else "",
                    actor.role if actor else "system",
                    action,
                    resource_type,
                    resource_id,
                    json.dumps(details or {}, default=str),
                    ip_address,
                    time.time(),
                ),
            )
            conn.commit()
        return log_id

    def list_audit_logs(self, limit: int = 100, resource_type: Optional[str] = None) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(500, int(limit)))
        sql = "SELECT * FROM audit_logs"
        params: List[Any] = []
        if resource_type:
            sql += " WHERE resource_type = ?"
            params.append(resource_type)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(safe_limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
            except Exception:
                d["details"] = {}
            out.append(d)
        return out

    # ------------------------------------------------------------------
    # Users, Authentication & Sessions
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> AuthenticatedUser:
        return AuthenticatedUser(
            user_id=row["user_id"],
            email=row["email"],
            full_name=row["full_name"],
            role=row["role"],
            jurisdiction=row["jurisdiction"],
            department=row["department"] or "",
            designation=row["designation"] or "",
            employee_id=row["employee_id"] or "",
            is_active=bool(row["is_active"]),
        )

    def count_users(self, role: Optional[str] = None) -> int:
        sql = "SELECT COUNT(*) AS cnt FROM users"
        params: List[Any] = []
        if role:
            sql += " WHERE role = ?"
            params.append(role)
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row["cnt"]) if row else 0

    def admin_people(self, limit: int = 200) -> Dict[str, Any]:
        """Everything the founders' console shows about accounts. Never returns secrets."""
        now = time.time()
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            by_role = {r["role"]: r["n"] for r in conn.execute("SELECT role, COUNT(*) AS n FROM users GROUP BY role")}
            new7 = conn.execute("SELECT COUNT(*) FROM users WHERE created_at >= ?", (now - 7 * 86400,)).fetchone()[0]
            new30 = conn.execute("SELECT COUNT(*) FROM users WHERE created_at >= ?", (now - 30 * 86400,)).fetchone()[0]
            active7 = conn.execute("SELECT COUNT(*) FROM users WHERE last_login_at >= ?", (now - 7 * 86400,)).fetchone()[0]
            projects = conn.execute("SELECT COUNT(*) FROM workspace_projects").fetchone()[0]
            analyses = conn.execute("SELECT COUNT(*) FROM building_analyses").fetchone()[0]
            inquiries = conn.execute("SELECT COUNT(*) FROM support_inquiries").fetchone()[0]
            daily = [dict(r) for r in conn.execute(
                "SELECT date(created_at, 'unixepoch') AS day, COUNT(*) AS n FROM users "
                "WHERE created_at >= ? GROUP BY day ORDER BY day", (now - 30 * 86400,))]
            rows = conn.execute(
                "SELECT u.user_id, u.email, u.full_name, u.role, u.is_active, u.created_at, u.last_login_at, "
                "(SELECT COUNT(*) FROM workspace_projects p WHERE p.user_id = u.user_id) AS projects "
                "FROM users u ORDER BY u.created_at DESC LIMIT ?", (max(1, min(1000, int(limit))),)).fetchall()
        return {
            "total": total, "by_role": by_role, "new_7d": new7, "new_30d": new30, "active_7d": active7,
            "projects": projects, "analyses": analyses, "inquiries": inquiries, "signups_by_day": daily,
            "recent": [dict(r) for r in rows],
        }

    def set_user_active(self, user_id: str, active: bool) -> bool:
        """Suspend or restore an account. Suspending also ends every session it has open."""
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE users SET is_active = ? WHERE user_id = ?", (1 if active else 0, user_id))
            if not active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        return cur.rowcount > 0

    def list_support_inquiries(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM support_inquiries ORDER BY created_at DESC LIMIT ?", (max(1, min(500, int(limit))),))]

    def bootstrap_env_admin(self) -> None:
        email = os.environ.get("OPENALBEDO_BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
        pwd = os.environ.get("OPENALBEDO_BOOTSTRAP_ADMIN_PASSWORD", "").strip()
        if not email or not pwd:
            return
        if self.count_users(UserRole.MUNICIPAL_ADMIN.value) > 0:
            return
        try:
            self.create_user(
                email=email,
                full_name=os.environ.get("OPENALBEDO_BOOTSTRAP_ADMIN_NAME", "Municipal System Administrator"),
                password=pwd,
                role=UserRole.MUNICIPAL_ADMIN.value,
                jurisdiction="BMC-ALL",
                department="Bhubaneswar Municipal Corporation",
                designation="System Administrator",
                employee_id="BMC-ADMIN-001",
            )
            logger.info("Bootstrapped initial municipal_admin account: %s", email)
        except Exception as exc:
            logger.warning("Failed bootstrapping env admin: %s", exc)

    def create_user(
        self,
        email: str,
        full_name: str,
        password: str,
        role: str = UserRole.PUBLIC_HOMEOWNER.value,
        jurisdiction: str = "GLOBAL",
        department: str = "",
        designation: str = "",
        employee_id: str = "",
        recovery_phrase: Optional[str] = None,
        only_role_if_empty: Optional[str] = None,
    ) -> AuthenticatedUser:
        """Create a user.

        `only_role_if_empty` atomically enforces singleton roles (e.g. the first
        municipal admin) under the same lock that performs the insert, closing the
        check-then-insert TOCTOU race.
        """
        clean_email = (email or "").strip().lower()
        clean_name = (full_name or "").strip()
        if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
            raise ValueError("Please provide a valid email address.")
        if len(clean_name) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        if role not in VALID_ROLES:
            raise ValueError(f"Unsupported role '{role}'.")
        if jurisdiction not in VALID_JURISDICTIONS:
            raise ValueError(f"Unsupported jurisdiction '{jurisdiction}'.")

        pwd_hash = hash_password(password)
        rec_hash = hash_secret_phrase(recovery_phrase) if recovery_phrase else ""
        user_id = f"USR_{uuid.uuid4().hex[:12].upper()}"
        now = time.time()

        with self._lock, self._connect() as conn:
            if only_role_if_empty is not None:
                occupied = conn.execute(
                    "SELECT 1 FROM users WHERE role = ? LIMIT 1", (only_role_if_empty,)
                ).fetchone()
                if occupied is not None:
                    raise BootstrapConflictError(
                        f"A '{only_role_if_empty}' account already exists; one-time bootstrap is closed."
                    )
            existing = conn.execute("SELECT user_id FROM users WHERE email = ?", (clean_email,)).fetchone()
            if existing is not None:
                raise ValueError("An account with this email already exists.")
            conn.execute(
                """
                INSERT INTO users
                (user_id, email, full_name, password_hash, recovery_hash, role, jurisdiction, department, designation, employee_id, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    user_id,
                    clean_email,
                    clean_name,
                    pwd_hash,
                    rec_hash,
                    role,
                    jurisdiction,
                    (department or "").strip(),
                    (designation or "").strip(),
                    (employee_id or "").strip(),
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return self._row_to_user(row)

    def authenticate_user(self, email: str, password: str) -> Optional[AuthenticatedUser]:
        clean_email = (email or "").strip().lower()
        if not clean_email or not password:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if row is None or not bool(row["is_active"]):
                burn_password_check(password)
                return None
            if not verify_password(password, row["password_hash"]):
                return None
            conn.execute("UPDATE users SET last_login_at = ? WHERE user_id = ?", (time.time(), row["user_id"]))
            if needs_rehash(row["password_hash"]):
                try:
                    conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (hash_password(password), row["user_id"]))
                except ValueError:
                    pass  # an older password that fails today's policy keeps its hash until changed
            conn.commit()
        return self._row_to_user(row)

    def create_session(
        self,
        user: AuthenticatedUser,
        ip_address: str = "",
        user_agent: str = "",
        ttl_seconds: int = SESSION_TTL_SECONDS,
    ) -> str:
        raw_token = generate_session_token()
        tok_hash = hash_token(raw_token)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, role, created_at, expires_at, ip_address, user_agent)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tok_hash, user.user_id, user.role, now, now + ttl_seconds, ip_address[:64], user_agent[:240]),
            )
            conn.commit()
        return raw_token

    def get_user_by_session_token(self, raw_token: str) -> Optional[AuthenticatedUser]:
        if not raw_token:
            return None
        tok_hash = hash_token(raw_token)
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.expires_at
                FROM sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (tok_hash,),
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) < now or not bool(row["is_active"]):
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (tok_hash,))
                conn.commit()
                return None
        return self._row_to_user(row)

    def delete_session(self, raw_token: str) -> None:
        if not raw_token:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw_token),))
            conn.commit()

    def update_user_profile(
        self,
        user_id: str,
        full_name: Optional[str] = None,
        department: Optional[str] = None,
        designation: Optional[str] = None,
        current_password: Optional[str] = None,
        new_password: Optional[str] = None,
    ) -> AuthenticatedUser:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                raise ValueError("User not found.")
            updates: List[str] = []
            params: List[Any] = []
            if full_name is not None:
                clean = full_name.strip()
                if len(clean) < 2:
                    raise ValueError("Full name must be at least 2 characters.")
                updates.append("full_name = ?")
                params.append(clean)
            if department is not None:
                updates.append("department = ?")
                params.append(department.strip())
            if designation is not None:
                updates.append("designation = ?")
                params.append(designation.strip())
            if new_password:
                if not current_password or not verify_password(current_password, row["password_hash"]):
                    raise ValueError("Current password is incorrect.")
                updates.append("password_hash = ?")
                params.append(hash_password(new_password))
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            if updates:
                params.append(user_id)
                conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE user_id = ?", params)
                conn.commit()
            updated = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return self._row_to_user(updated)

    def reset_password_with_recovery_phrase(self, email: str, recovery_phrase: str, new_password: str) -> bool:
        clean_email = (email or "").strip().lower()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ? AND is_active = 1", (clean_email,)).fetchone()
            if row is None or not row["recovery_hash"]:
                return False
            if not verify_secret_phrase(recovery_phrase, row["recovery_hash"]):
                return False
            new_hash = hash_password(new_password)
            conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (new_hash, row["user_id"]))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
            conn.commit()
        return True

    def issue_admin_password_reset_token(self, target_user_id: str, admin_user: AuthenticatedUser) -> str:
        raw_tok = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT user_id FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
            if row is None:
                raise ValueError("Target user not found.")
            conn.execute(
                """
                INSERT INTO password_reset_tokens (token_hash, user_id, created_at, expires_at, issued_by)
                VALUES (?, ?, ?, ?, ?)
                """,
                (hash_token(raw_tok), target_user_id, now, now + 3600.0, admin_user.user_id),
            )
            conn.commit()
        self.record_audit("password_reset_token_issued", "user", target_user_id, actor=admin_user)
        return raw_tok

    def confirm_password_reset_token(self, email: str, reset_token: str, new_password: str) -> bool:
        clean_email = (email or "").strip().lower()
        tok_h = hash_token(reset_token)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT pr.token_hash, pr.user_id, pr.expires_at, pr.used_at
                FROM password_reset_tokens pr
                JOIN users u ON u.user_id = pr.user_id
                WHERE pr.token_hash = ? AND u.email = ? AND u.is_active = 1
                """,
                (tok_h, clean_email),
            ).fetchone()
            if row is None or row["used_at"] is not None or float(row["expires_at"]) < now:
                return False
            new_hash = hash_password(new_password)
            conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (new_hash, row["user_id"]))
            conn.execute("UPDATE password_reset_tokens SET used_at = ? WHERE token_hash = ?", (now, tok_h))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
            conn.commit()
        return True

    def list_municipal_users(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT user_id, email, full_name, role, jurisdiction, department, designation, employee_id, is_active, created_at, last_login_at
                FROM users
                WHERE role IN ('municipal_admin', 'municipal_officer', 'municipal_readonly')
                ORDER BY created_at DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def update_municipal_user(
        self,
        target_user_id: str,
        role: Optional[str] = None,
        jurisdiction: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
            if row is None:
                raise ValueError("User not found.")
            updates, params = [], []
            if role is not None:
                if role not in MUNICIPAL_ROLES:
                    raise ValueError("Invalid municipal role.")
                updates.append("role = ?")
                params.append(role)
            if jurisdiction is not None:
                if jurisdiction not in VALID_JURISDICTIONS:
                    raise ValueError("Invalid jurisdiction.")
                updates.append("jurisdiction = ?")
                params.append(jurisdiction)
            if is_active is not None:
                updates.append("is_active = ?")
                params.append(1 if is_active else 0)
            if updates:
                params.append(target_user_id)
                conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE user_id = ?", params)
                if is_active is False:
                    conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
                conn.commit()
            updated = conn.execute(
                "SELECT user_id, email, full_name, role, jurisdiction, department, designation, employee_id, is_active, created_at, last_login_at FROM users WHERE user_id = ?",
                (target_user_id,),
            ).fetchone()
        return dict(updated)

    # ------------------------------------------------------------------
    # Building Index Hydration & Geospatial Intelligence Queries
    # ------------------------------------------------------------------
    def ensure_bhubaneswar_indexed(self) -> int:
        """
        Hydrates `buildings_index` once from the real 232,140-building Bhubaneswar Overture
        raw + enriched GeoParquet files if the index is currently empty.
        """
        if self._hydrated:
            return self.count_indexed_buildings()
        with self._lock:
            with self._connect() as conn:
                cnt = int(conn.execute("SELECT COUNT(*) AS c FROM buildings_index").fetchone()["c"])
            if cnt > 0:
                self._refresh_results_if_stale()
                self._hydrated = True
                return cnt

            if not self.raw_parquet_path.exists() or not self.enriched_parquet_path.exists():
                self._hydrated = True
                return 0

            import pyarrow.parquet as pq

            t0 = time.time()
            raw_tbl = pq.read_table(
                str(self.raw_parquet_path),
                columns=[
                    "id", "name", "building_class", "height", "num_floors",
                    "roof_material", "roof_color", "xmin", "ymin", "xmax", "ymax",
                ],
            )
            enr_tbl = pq.read_table(
                str(self.enriched_parquet_path),
                columns=[
                    "id", "name", "typology", "material", "centroid_lon", "centroid_lat",
                    "area_m2", "height_m", "svf", "is_canyon_gated", "is_paint_blocked",
                    "albedo_surface", "albedo_target", "t_in_base_c", "t_in_cool_c",
                    "t_wb_base_c", "t_wb_cool_c", "relief_t_in_c", "relief_t_wb_c",
                    "recommended_action",
                ],
            )

            n = min(raw_tbl.num_rows, enr_tbl.num_rows)
            raw_ids = raw_tbl["id"].to_pylist()
            raw_classes = raw_tbl["building_class"].to_pylist()
            raw_heights = raw_tbl["height"].to_pylist()
            raw_floors = raw_tbl["num_floors"].to_pylist()
            raw_rmats = raw_tbl["roof_material"].to_pylist()
            raw_rcols = raw_tbl["roof_color"].to_pylist()
            xmins = raw_tbl["xmin"].to_numpy(zero_copy_only=False)
            ymins = raw_tbl["ymin"].to_numpy(zero_copy_only=False)
            xmaxs = raw_tbl["xmax"].to_numpy(zero_copy_only=False)
            ymaxs = raw_tbl["ymax"].to_numpy(zero_copy_only=False)

            names = enr_tbl["name"].to_pylist()
            typs = enr_tbl["typology"].to_pylist()
            mats = enr_tbl["material"].to_pylist()
            lons = enr_tbl["centroid_lon"].to_numpy(zero_copy_only=False)
            lats = enr_tbl["centroid_lat"].to_numpy(zero_copy_only=False)
            areas = enr_tbl["area_m2"].to_numpy(zero_copy_only=False)
            heights = enr_tbl["height_m"].to_numpy(zero_copy_only=False)
            svfs = enr_tbl["svf"].to_numpy(zero_copy_only=False)
            canyons = enr_tbl["is_canyon_gated"].to_numpy(zero_copy_only=False)
            blocked = enr_tbl["is_paint_blocked"].to_numpy(zero_copy_only=False)
            alb_s = enr_tbl["albedo_surface"].to_numpy(zero_copy_only=False)
            alb_t = enr_tbl["albedo_target"].to_numpy(zero_copy_only=False)
            t_in_b = enr_tbl["t_in_base_c"].to_numpy(zero_copy_only=False)
            t_in_c = enr_tbl["t_in_cool_c"].to_numpy(zero_copy_only=False)
            t_wb_b = enr_tbl["t_wb_base_c"].to_numpy(zero_copy_only=False)
            t_wb_c = enr_tbl["t_wb_cool_c"].to_numpy(zero_copy_only=False)
            rel_tin = enr_tbl["relief_t_in_c"].to_numpy(zero_copy_only=False)
            rel_twb = enr_tbl["relief_t_wb_c"].to_numpy(zero_copy_only=False)
            actions = enr_tbl["recommended_action"].to_pylist()

            localities = _assign_nearest_locality_vectorized(lats[:n], lons[:n])

            rows_batch: List[Tuple[Any, ...]] = []
            with self._connect() as conn:
                for i in range(n):
                    rid = str(raw_ids[i])
                    bid = f"OVT_{rid[:14]}"
                    lat_i = float(lats[i])
                    lon_i = float(lons[i])
                    jur = assign_bmc_jurisdiction(lat_i, lon_i)
                    typ = str(typs[i] or "Residential")
                    street_w = 18.0 if typ == "Commercial/Office" else (6.5 if typ == "Slum/Informal" else 11.5)
                    has_h = 1 if (raw_heights[i] is not None or raw_floors[i] is not None) else 0
                    has_m = 1 if (bool(raw_rmats[i]) or bool(raw_rcols[i])) else 0
                    has_n = 1 if (bool(names[i]) or bool(raw_classes[i])) else 0
                    comp = compute_completeness_pct(bool(has_h), bool(has_m), bool(has_n), False, False)
                    mat_str = str(mats[i] or "Reinforced Concrete Slab")
                    is_glint = 1 if mat_str == "Corrugated Industrial Metal" else 0
                    mat_src = "overture_tag" if has_m else "morphological_prior"

                    rows_batch.append((
                        bid, rid, "overture_2026-11-18.0", str(names[i] or ""),
                        "Bhubaneswar", jur, localities[i], typ,
                        lon_i, lat_i,
                        float(xmins[i]), float(ymins[i]), float(xmaxs[i]), float(ymaxs[i]),
                        round(float(areas[i]), 2), round(float(heights[i]), 2), street_w, round(float(svfs[i]), 4),
                        has_h, has_m, has_n, comp,
                        "prior_screened", mat_str, mat_src, None,
                        round(float(alb_s[i]), 4), round(float(alb_s[i]), 4), round(float(alb_t[i]), 4),
                        "morphological_prior",
                        1 if bool(canyons[i]) else 0,
                        1 if bool(blocked[i]) else 0,
                        is_glint,
                        round(float(t_in_b[i]), 2), round(float(t_in_c[i]), 2),
                        round(float(t_wb_b[i]), 2), round(float(t_wb_c[i]), 2),
                        round(float(rel_tin[i]), 2), round(float(rel_twb[i]), 2),
                        str(actions[i] or ""), "", "2026-11-18", None,
                    ))
                    if len(rows_batch) >= 20000:
                        self._insert_building_batch(conn, rows_batch)
                        rows_batch.clear()
                if rows_batch:
                    self._insert_building_batch(conn, rows_batch)
                conn.execute("INSERT INTO buildings_fts(buildings_fts) VALUES('rebuild')")
                conn.commit()
            self._set_meta("enriched_parquet_mtime", self._enriched_marker())
            self._hydrated = True
            self._overview_cache.clear()
            logger.info("Hydrated %d Bhubaneswar building footprints into %s in %.2fs", n, self.db_path.name, time.time() - t0)
            return n

    def _enriched_marker(self) -> str:
        try:
            st = self.enriched_parquet_path.stat()
            return f"{st.st_mtime_ns}:{st.st_size}"
        except OSError:
            return ""

    def _get_meta(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM index_meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def _set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO index_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()

    def _refresh_results_if_stale(self) -> int:
        """
        Re-apply modeled results from the enriched GeoParquet when it has been regenerated
        (e.g. after an engine change) since the index was hydrated. Only untouched
        prior-screened Overture rows are updated; live analyses and user edits are kept.
        Caller holds self._lock.
        """
        marker = self._enriched_marker()
        if not marker or self._get_meta("enriched_parquet_mtime") == marker:
            return 0
        import pyarrow.parquet as pq

        t0 = time.time()
        cols = [
            "id", "svf", "is_canyon_gated", "is_paint_blocked", "albedo_target",
            "t_in_base_c", "t_in_cool_c", "t_wb_base_c", "t_wb_cool_c",
            "relief_t_in_c", "relief_t_wb_c", "recommended_action",
        ]
        tbl = pq.read_table(str(self.enriched_parquet_path), columns=cols).to_pydict()
        rows = [
            (
                round(float(tbl["svf"][i]), 4),
                1 if tbl["is_canyon_gated"][i] else 0,
                1 if tbl["is_paint_blocked"][i] else 0,
                round(float(tbl["albedo_target"][i]), 4),
                round(float(tbl["t_in_base_c"][i]), 2), round(float(tbl["t_in_cool_c"][i]), 2),
                round(float(tbl["t_wb_base_c"][i]), 2), round(float(tbl["t_wb_cool_c"][i]), 2),
                round(float(tbl["relief_t_in_c"][i]), 2), round(float(tbl["relief_t_wb_c"][i]), 2),
                str(tbl["recommended_action"][i] or ""),
                f"OVT_{str(tbl['id'][i])[:14]}",
            )
            for i in range(len(tbl["id"]))
        ]
        with self._connect() as conn:
            conn.execute("BEGIN")
            conn.executemany(
                """
                UPDATE buildings_index SET
                    svf = ?, is_canyon_gated = ?, is_paint_blocked = ?, albedo_target = ?,
                    t_in_base_c = ?, t_in_cool_c = ?, t_wb_base_c = ?, t_wb_cool_c = ?,
                    relief_t_in_c = ?, relief_t_wb_c = ?, recommended_action = ?
                WHERE building_id = ? AND analysis_status = 'prior_screened'
                  AND source_dataset LIKE 'overture_%'
                """,
                rows,
            )
            conn.execute("COMMIT")
        self._set_meta("enriched_parquet_mtime", marker)
        self._overview_cache.clear()
        logger.info("Refreshed modeled results for %d indexed buildings in %.2fs", len(rows), time.time() - t0)
        return len(rows)

    @staticmethod
    def _insert_building_batch(conn: sqlite3.Connection, rows_batch: List[Tuple[Any, ...]]) -> None:
        conn.executemany(
            """
            INSERT OR IGNORE INTO buildings_index (
                building_id, source_raw_id, source_dataset, name,
                city, jurisdiction, locality, typology,
                centroid_lon, centroid_lat, xmin, ymin, xmax, ymax,
                area_m2, height_m, street_width_m, svf,
                has_observed_height, has_observed_material_tag, has_observed_name,
                data_completeness_pct, analysis_status, material, material_source,
                material_confidence, albedo_observed, albedo_surface, albedo_target,
                albedo_source, is_canyon_gated, is_paint_blocked, is_glint_removed,
                t_in_base_c, t_in_cool_c, t_wb_base_c, t_wb_cool_c,
                relief_t_in_c, relief_t_wb_c, recommended_action, geometry_json,
                observation_date, last_analyzed_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            rows_batch,
        )

    def count_indexed_buildings(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM buildings_index").fetchone()
        return int(row["cnt"]) if row else 0

    def upsert_building_from_feature(
        self,
        building_id: str,
        geometry: Dict[str, Any],
        name: str = "",
        city: str = "Global",
        typology: str = "Residential",
        area_m2: float = 100.0,
        height_m: float = 6.2,
        street_width_m: float = 12.0,
        svf: float = 1.0,
        material: str = "Reinforced Concrete Slab",
        albedo_surface: float = 0.23,
        albedo_target: float = 0.72,
        albedo_source: str = "morphological_prior",
        t_in_base_c: Optional[float] = None,
        t_in_cool_c: Optional[float] = None,
        t_wb_base_c: Optional[float] = None,
        t_wb_cool_c: Optional[float] = None,
        relief_t_in_c: Optional[float] = None,
        relief_t_wb_c: Optional[float] = None,
        recommended_action: str = "",
        source_dataset: str = "openfreemap_vector",
        is_canyon_gated: bool = False,
        is_paint_blocked: bool = False,
    ) -> Dict[str, Any]:
        from shapely.geometry import shape

        geom = shape(geometry)
        c_lon = float(geom.centroid.x)
        c_lat = float(geom.centroid.y)
        xmin, ymin, xmax, ymax = [float(x) for x in geom.bounds]
        jur = assign_bmc_jurisdiction(c_lat, c_lon)
        loc = _nearest_locality_single(c_lat, c_lon)
        eff_city = "Bhubaneswar" if jur != "GLOBAL" else city
        has_name = 1 if (name or "").strip() and not str(name).startswith(("Overture ", "OSM ")) else 0
        comp = compute_completeness_pct(False, False, bool(has_name), albedo_source != "morphological_prior", False)
        status = "esri_calibrated" if "ESRI" in albedo_source else ("sentinel2_shcc_calibrated" if "Sentinel-2" in albedo_source else "prior_screened")

        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT building_id, analysis_status FROM buildings_index WHERE building_id = ?", (building_id,)).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO buildings_index (
                        building_id, source_raw_id, source_dataset, name,
                        city, jurisdiction, locality, typology,
                        centroid_lon, centroid_lat, xmin, ymin, xmax, ymax,
                        area_m2, height_m, street_width_m, svf,
                        has_observed_height, has_observed_material_tag, has_observed_name,
                        data_completeness_pct, analysis_status, material, material_source,
                        material_confidence, albedo_observed, albedo_surface, albedo_target,
                        albedo_source, is_canyon_gated, is_paint_blocked, is_glint_removed,
                        t_in_base_c, t_in_cool_c, t_wb_base_c, t_wb_cool_c,
                        relief_t_in_c, relief_t_wb_c, recommended_action, geometry_json,
                        observation_date, last_analyzed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        building_id, building_id, source_dataset, (name or "").strip(),
                        eff_city, jur, loc, typology,
                        c_lon, c_lat, xmin, ymin, xmax, ymax,
                        round(area_m2, 2), round(height_m, 2), round(street_width_m, 2), round(svf, 4),
                        0, 0, has_name,
                        comp, status, material, "morphological_prior", None,
                        round(albedo_surface, 4), round(albedo_surface, 4), round(albedo_target, 4),
                        albedo_source, 1 if is_canyon_gated else 0, 1 if is_paint_blocked else 0, 0,
                        t_in_base_c, t_in_cool_c, t_wb_base_c, t_wb_cool_c,
                        relief_t_in_c, relief_t_wb_c, recommended_action, json.dumps(geometry),
                        "", None,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE buildings_index SET geometry_json = COALESCE(NULLIF(geometry_json, ''), ?) WHERE building_id = ?",
                    (json.dumps(geometry), building_id),
                )
                # Keep FTS index in sync with mutable text columns on re-upsert.
                row_upd = conn.execute(
                    "SELECT rowid, building_id, source_raw_id, name, locality FROM buildings_index WHERE building_id = ?",
                    (building_id,),
                ).fetchone()
                if row_upd is not None:
                    conn.execute("DELETE FROM buildings_fts WHERE rowid = ?", (row_upd["rowid"],))
                    conn.execute(
                        "INSERT INTO buildings_fts(rowid, building_id, source_raw_id, name, locality) VALUES (?, ?, ?, ?, ?)",
                        (row_upd["rowid"], row_upd["building_id"], row_upd["source_raw_id"], row_upd["name"], row_upd["locality"]),
                    )
            if existing is None:
                row_new = conn.execute(
                    "SELECT rowid, building_id, source_raw_id, name, locality FROM buildings_index WHERE building_id = ?",
                    (building_id,),
                ).fetchone()
                if row_new is not None:
                    conn.execute(
                        "INSERT INTO buildings_fts(rowid, building_id, source_raw_id, name, locality) VALUES (?, ?, ?, ?, ?)",
                        (row_new["rowid"], row_new["building_id"], row_new["source_raw_id"], row_new["name"], row_new["locality"]),
                    )
            conn.commit()
        self._overview_cache.clear()
        return self.get_building_record(building_id) or {}

    def _lookup_parquet_geometry(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if row.get("geometry_json"):
            try:
                return json.loads(row["geometry_json"])
            except (TypeError, ValueError) as exc:
                logger.warning("Corrupt geometry_json for %s: %s", row.get("building_id"), exc)
        raw_id = row.get("source_raw_id")
        if raw_id and self.raw_parquet_path.exists():
            try:
                import pyarrow.parquet as pq
                from shapely import from_wkb
                from shapely.geometry import mapping

                lon = float(row["centroid_lon"])
                lat = float(row["centroid_lat"])
                eps = 0.0005
                tbl = pq.read_table(
                    str(self.raw_parquet_path),
                    columns=["id", "geometry_wkb"],
                    filters=[
                        ("centroid_lon", ">=", lon - eps),
                        ("centroid_lon", "<=", lon + eps),
                        ("centroid_lat", ">=", lat - eps),
                        ("centroid_lat", "<=", lat + eps),
                    ],
                )
                ids = tbl["id"].to_pylist()
                wkbs = tbl["geometry_wkb"].to_pylist()
                for rid, wkb in zip(ids, wkbs):
                    if str(rid) == str(raw_id) and wkb:
                        geom = from_wkb(wkb)
                        geo = mapping(geom)
                        with self._connect() as conn:
                            conn.execute(
                                "UPDATE buildings_index SET geometry_json = ? WHERE building_id = ?",
                                (json.dumps(geo), row["building_id"]),
                            )
                            conn.commit()
                        return geo
            except Exception as exc:
                logger.debug("Parquet geometry lookup failed for %s: %s", raw_id, exc)

        # Fallback rectangle from xmin/ymin/xmax/ymax if polygon WKB unavailable
        if None not in (row.get("xmin"), row.get("ymin"), row.get("xmax"), row.get("ymax")):
            x0, y0, x1, y1 = float(row["xmin"]), float(row["ymin"]), float(row["xmax"]), float(row["ymax"])
            if x1 > x0 and y1 > y0:
                return {
                    "type": "Polygon",
                    "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
                }
        return None

    def get_building_record(self, building_id: str) -> Optional[Dict[str, Any]]:
        clean_id = (building_id or "").strip()
        if not clean_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM buildings_index WHERE building_id = ? OR source_raw_id = ? LIMIT 1",
                (clean_id, clean_id),
            ).fetchone()
        if row is None:
            return None
        rec = dict(row)
        geom = self._lookup_parquet_geometry(rec)
        rec["geometry"] = geom
        rec.pop("geometry_json", None)
        return rec

    def search_buildings(
        self,
        q: str = "",
        jurisdiction: Optional[str] = None,
        locality: Optional[str] = None,
        material: Optional[str] = None,
        analysis_status: Optional[str] = None,
        verification_status: Optional[str] = None,
        inspection_status: Optional[str] = None,
        incomplete_only: bool = False,
        min_twb: Optional[float] = None,
        min_area: Optional[float] = None,
        canyon_only: bool = False,
        bbox: Optional[Tuple[float, float, float, float]] = None,
        sort_by: str = "priority",
        limit: int = 30,
        offset: int = 0,
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(200, int(limit)))
        safe_offset = max(0, int(offset))

        where = ["1=1"]
        params: List[Any] = []
        fts_join = ""

        if q and q.strip():
            qt = q.strip()
            # Support coordinate search "lat, lon"
            if "," in qt:
                parts = [p.strip() for p in qt.split(",")]
                if len(parts) == 2:
                    try:
                        qlat, qlon = float(parts[0]), float(parts[1])
                        where.append("b.centroid_lat BETWEEN ? AND ? AND b.centroid_lon BETWEEN ? AND ?")
                        params.extend([qlat - 0.002, qlat + 0.002, qlon - 0.002, qlon + 0.002])
                        qt = ""
                    except ValueError:
                        pass
            if qt:
                if qt.upper().startswith("OVT_") and len(qt) >= 5:
                    norm_pref = "OVT_" + qt[4:].lower()
                    where.append("(b.building_id >= ? AND b.building_id < ?)")
                    params.extend([norm_pref, norm_pref[:-1] + chr(ord(norm_pref[-1]) + 1)])
                else:
                    import re
                    tokens = [t.replace('"', "") for t in re.findall(r"[^\W_]+", qt, flags=re.UNICODE) if len(t) >= 2]
                    if tokens:
                        fts_expr = " AND ".join(f'"{t}"*' for t in tokens[:5])
                        fts_join = "JOIN buildings_fts f ON f.rowid = b.rowid"
                        where.append("buildings_fts MATCH ?")
                        params.append(fts_expr)
                    else:
                        like = f"%{qt.lower()}%"
                        where.append(
                            "(LOWER(b.building_id) LIKE ? OR LOWER(b.source_raw_id) LIKE ? "
                            "OR LOWER(b.name) LIKE ? OR LOWER(b.locality) LIKE ?)"
                        )
                        params.extend([like, like, like, like])

        if jurisdiction and jurisdiction != "BMC-ALL":
            where.append("b.jurisdiction = ?")
            params.append(jurisdiction)
        if locality:
            where.append("LOWER(b.locality) LIKE ?")
            params.append(f"%{locality.strip().lower()}%")
        if material:
            where.append("b.material = ?")
            params.append(material)
        if analysis_status:
            where.append("b.analysis_status = ?")
            params.append(analysis_status)
        if incomplete_only:
            where.append("(b.has_observed_height = 0 OR b.has_observed_material_tag = 0)")
        if min_twb is not None:
            where.append("b.t_wb_base_c >= ?")
            params.append(float(min_twb))
        if min_area is not None:
            where.append("b.area_m2 >= ?")
            params.append(float(min_area))
        if canyon_only:
            where.append("b.is_canyon_gated = 1")
        if bbox:
            where.append("b.centroid_lat BETWEEN ? AND ? AND b.centroid_lon BETWEEN ? AND ?")
            params.extend([float(bbox[1]), float(bbox[3]), float(bbox[0]), float(bbox[2])])

        if verification_status:
            if verification_status == "unreviewed":
                where.append("COALESCE(m.verification_status, 'unreviewed') = 'unreviewed'")
            else:
                where.append("m.verification_status = ?")
                params.append(verification_status)
        if inspection_status:
            if inspection_status == "not_scheduled":
                where.append("COALESCE(m.inspection_status, 'not_scheduled') = 'not_scheduled'")
            else:
                where.append("m.inspection_status = ?")
                params.append(inspection_status)

        order_map = {
            "priority": "COALESCE(b.t_wb_base_c, 0) DESC, b.area_m2 DESC",
            "area_desc": "b.area_m2 DESC",
            "albedo_asc": "b.albedo_surface ASC",
            "completeness_asc": "b.data_completeness_pct ASC, b.area_m2 DESC",
            "recent_analysis": "COALESCE(b.last_analyzed_at, 0) DESC, b.area_m2 DESC",
            "named_first": "b.has_observed_name DESC, b.area_m2 DESC",
        }
        order_sql = order_map.get(sort_by, order_map["priority"])
        where_sql = " AND ".join(where)

        needs_case_join = bool(verification_status or inspection_status)
        count_case_join = "LEFT JOIN municipal_cases m ON m.building_id = b.building_id" if needs_case_join else ""

        with self._connect() as conn:
            total = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*) AS cnt
                    FROM buildings_index b
                    {fts_join}
                    {count_case_join}
                    WHERE {where_sql}
                    """,
                    params,
                ).fetchone()["cnt"]
            )
            rows = conn.execute(
                f"""
                SELECT b.building_id, b.source_raw_id, b.source_dataset, b.name, b.city,
                       b.jurisdiction, b.locality, b.typology, b.centroid_lon, b.centroid_lat,
                       b.area_m2, b.height_m, b.svf, b.has_observed_height, b.has_observed_material_tag,
                       b.has_observed_name, b.data_completeness_pct, b.analysis_status,
                       b.material, b.material_source, b.material_confidence,
                       b.albedo_observed, b.albedo_surface, b.albedo_target, b.albedo_source,
                       b.is_canyon_gated, b.is_paint_blocked, b.is_glint_removed,
                       b.t_in_base_c, b.t_in_cool_c, b.t_wb_base_c, b.t_wb_cool_c,
                       b.relief_t_in_c, b.relief_t_wb_c, b.recommended_action,
                       b.observation_date, b.last_analyzed_at,
                       COALESCE(m.verification_status, 'unreviewed') AS verification_status,
                       COALESCE(m.inspection_status, 'not_scheduled') AS inspection_status,
                       COALESCE(m.assigned_officer_name, '') AS assigned_officer_name,
                       COALESCE(m.latest_remark, '') AS latest_remark
                FROM buildings_index b
                {fts_join}
                LEFT JOIN municipal_cases m ON m.building_id = b.building_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                params + [safe_limit, safe_offset],
            ).fetchall()
        return {
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": [dict(r) for r in rows],
        }

    # ------------------------------------------------------------------
    # Building Calibration / Analysis History Persistence
    # ------------------------------------------------------------------
    def record_building_analysis(
        self,
        building_id: str,
        user_id: Optional[str],
        analysis_type: str,
        calibration_mode: str,
        sentinel2_available: bool,
        sentinel2_scenes: List[Dict[str, Any]],
        observation_date: str,
        material: str,
        material_confidence: Optional[float],
        material_probabilities: Dict[str, float],
        observed_albedo: float,
        surface_albedo: float,
        target_albedo: float,
        uncalibrated_rgb_luminance: Optional[float],
        sentinel2_care_albedo: Optional[float],
        shadow_fraction: Optional[float],
        svf: float,
        is_canyon_gated: bool,
        is_glint_removed: bool,
        t_amb_c: float,
        rh_amb_pct: float,
        i_solar_wm2: float,
        t_in_base_c: float,
        t_in_cool_c: float,
        t_wb_base_c: float,
        t_wb_cool_c: float,
        relief_t_in_c: float,
        relief_t_wb_c: float,
        recommended_intervention: str,
        diagnostic_note: str,
        patch_png_base64: str = "",
        material_source: Optional[str] = None,
    ) -> str:
        analysis_id = f"ANL_{uuid.uuid4().hex[:12].upper()}"
        now = time.time()
        new_status = "sentinel2_shcc_calibrated" if sentinel2_available else (
            "esri_calibrated" if "esri" in calibration_mode.lower() else "prior_screened"
        )
        albedo_src = "Sentinel-2 L2A + ESRI 30cm SH-CC" if sentinel2_available else (
            "ESRI 30cm Inverse-sRGB Radiometry" if "esri" in calibration_mode.lower() else "User Simulation"
        )
        mat_src = material_source or (
            "mobilenet_v3_cnn" if (material_confidence is not None and material_confidence > 0)
            else "morphological_prior"
        )
        # A human override has no softmax confidence; storing 1.0 would falsely
        # imply a CNN prediction and corrupt uncertainty reporting.
        stored_material_confidence = None if mat_src == "user_override" else material_confidence

        with self._lock, self._connect() as conn:
            # get_building_record() accepts either a canonical id or a source_raw_id.
            # Resolve to the canonical id so the analysis and the catalog update are
            # both attributed to the same parcel (raw-id lookups previously no-op'd).
            canonical_row = conn.execute(
                "SELECT building_id FROM buildings_index WHERE building_id = ? OR source_raw_id = ? LIMIT 1",
                (building_id, building_id),
            ).fetchone()
            canonical_id = canonical_row["building_id"] if canonical_row else building_id

            conn.execute(
                """
                INSERT INTO building_analyses (
                    analysis_id, building_id, user_id, analysis_type, calibration_mode,
                    sentinel2_available, sentinel2_scenes_json, observation_date,
                    material, material_confidence, material_probabilities_json,
                    observed_albedo, surface_albedo, uncalibrated_rgb_luminance,
                    sentinel2_care_albedo, shadow_fraction, svf, is_canyon_gated, is_glint_removed,
                    t_amb_c, rh_amb_pct, i_solar_wm2,
                    t_in_base_c, t_in_cool_c, t_wb_base_c, t_wb_cool_c,
                    relief_t_in_c, relief_t_wb_c, recommended_intervention, diagnostic_note,
                    patch_png_base64, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id, canonical_id, user_id or "", analysis_type, calibration_mode,
                    1 if sentinel2_available else 0, json.dumps(sentinel2_scenes), observation_date,
                    material, stored_material_confidence, json.dumps(material_probabilities),
                    observed_albedo, surface_albedo, uncalibrated_rgb_luminance,
                    sentinel2_care_albedo, shadow_fraction, svf,
                    1 if is_canyon_gated else 0, 1 if is_glint_removed else 0,
                    t_amb_c, rh_amb_pct, i_solar_wm2,
                    t_in_base_c, t_in_cool_c, t_wb_base_c, t_wb_cool_c,
                    relief_t_in_c, relief_t_wb_c, recommended_intervention, diagnostic_note,
                    patch_png_base64, now,
                ),
            )
            # Update buildings_index if row exists
            row = conn.execute(
                "SELECT has_observed_height, has_observed_material_tag, has_observed_name FROM buildings_index WHERE building_id = ?",
                (canonical_id,),
            ).fetchone()
            if row is not None:
                comp = compute_completeness_pct(
                    bool(row["has_observed_height"]),
                    bool(row["has_observed_material_tag"]),
                    bool(row["has_observed_name"]),
                    has_satellite_calibration=True,
                    has_cnn_material=(mat_src == "mobilenet_v3_cnn"),
                )
                conn.execute(
                    """
                    UPDATE buildings_index SET
                        analysis_status = ?, material = ?, material_source = ?, material_confidence = ?,
                        albedo_observed = ?, albedo_surface = ?, albedo_target = ?, albedo_source = ?,
                        is_canyon_gated = ?, is_glint_removed = ?,
                        t_in_base_c = ?, t_in_cool_c = ?, t_wb_base_c = ?, t_wb_cool_c = ?,
                        relief_t_in_c = ?, relief_t_wb_c = ?, recommended_action = ?,
                        data_completeness_pct = ?, observation_date = ?, last_analyzed_at = ?
                    WHERE building_id = ?
                    """,
                    (
                        new_status, material, mat_src, stored_material_confidence,
                        round(observed_albedo, 4), round(surface_albedo, 4), round(target_albedo, 4), albedo_src,
                        1 if is_canyon_gated else 0, 1 if is_glint_removed else 0,
                        round(t_in_base_c, 2), round(t_in_cool_c, 2), round(t_wb_base_c, 2), round(t_wb_cool_c, 2),
                        round(relief_t_in_c, 2), round(relief_t_wb_c, 2), recommended_intervention,
                        comp, observation_date, now, canonical_id,
                    ),
                )
            conn.commit()
        self._overview_cache.clear()
        return analysis_id

    def get_building_analyses(self, building_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT analysis_id, building_id, user_id, analysis_type, calibration_mode,
                       sentinel2_available, sentinel2_scenes_json, observation_date,
                       material, material_confidence, material_probabilities_json,
                       observed_albedo, surface_albedo, uncalibrated_rgb_luminance,
                       sentinel2_care_albedo, shadow_fraction, svf, is_canyon_gated, is_glint_removed,
                       t_amb_c, rh_amb_pct, i_solar_wm2,
                       t_in_base_c, t_in_cool_c, t_wb_base_c, t_wb_cool_c,
                       relief_t_in_c, relief_t_wb_c, recommended_intervention, diagnostic_note,
                       patch_png_base64, created_at
                FROM building_analyses
                WHERE building_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (building_id, safe_limit),
            ).fetchall()
        out = []
        for idx, r in enumerate(rows):
            d = dict(r)
            try:
                d["sentinel2_scenes"] = json.loads(d.pop("sentinel2_scenes_json", "[]") or "[]")
            except Exception:
                d["sentinel2_scenes"] = []
            try:
                d["material_probabilities"] = json.loads(d.pop("material_probabilities_json", "{}") or "{}")
            except Exception:
                d["material_probabilities"] = {}
            d["sentinel2_available"] = bool(d["sentinel2_available"])
            d["is_canyon_gated"] = bool(d["is_canyon_gated"])
            d["is_glint_removed"] = bool(d["is_glint_removed"])
            if idx > 0:
                d["patch_png_base64"] = ""
            out.append(d)
        return out

    def get_user_analysis_history(self, user_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.analysis_id, a.building_id, a.analysis_type, a.calibration_mode,
                       a.sentinel2_available, a.observation_date, a.material, a.material_confidence,
                       a.surface_albedo, a.t_in_base_c, a.t_in_cool_c, a.relief_t_in_c, a.relief_t_wb_c,
                       a.recommended_intervention, a.created_at,
                       COALESCE(b.name, '') AS building_name,
                       COALESCE(b.locality, '') AS locality,
                       COALESCE(b.area_m2, 0) AS area_m2
                FROM building_analyses a
                LEFT JOIN buildings_index b ON b.building_id = a.building_id
                WHERE a.user_id = ?
                ORDER BY a.created_at DESC
                LIMIT ?
                """,
                (user_id, safe_limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Homeowner Saved Buildings
    # ------------------------------------------------------------------
    def list_saved_buildings(self, user_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.save_id, s.building_id, s.custom_label, s.notes, s.snapshot_json, s.created_at, s.updated_at,
                       b.name, b.city, b.locality, b.jurisdiction, b.typology, b.area_m2,
                       b.material, b.material_confidence, b.albedo_surface, b.albedo_target, b.albedo_source,
                       b.analysis_status, b.t_in_base_c, b.t_in_cool_c, b.t_wb_base_c, b.t_wb_cool_c,
                       b.relief_t_in_c, b.relief_t_wb_c, b.recommended_action, b.centroid_lat, b.centroid_lon,
                       b.data_completeness_pct
                FROM saved_buildings s
                LEFT JOIN buildings_index b ON b.building_id = s.building_id
                WHERE s.user_id = ?
                ORDER BY s.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
            except Exception:
                d["snapshot"] = {}
            out.append(d)
        return out

    def save_building_for_user(
        self,
        user_id: str,
        building_id: str,
        custom_label: str = "",
        notes: str = "",
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        save_id = f"SAV_{uuid.uuid4().hex[:12].upper()}"
        now = time.time()
        snap_json = json.dumps(snapshot or {}, default=str)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT save_id, created_at FROM saved_buildings WHERE user_id = ? AND building_id = ?",
                (user_id, building_id),
            ).fetchone()
            if existing is not None:
                save_id = existing["save_id"]
                conn.execute(
                    """
                    UPDATE saved_buildings
                    SET custom_label = ?, notes = ?, snapshot_json = ?, updated_at = ?
                    WHERE save_id = ?
                    """,
                    (custom_label.strip(), notes.strip(), snap_json, now, save_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO saved_buildings (save_id, user_id, building_id, custom_label, notes, snapshot_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (save_id, user_id, building_id, custom_label.strip(), notes.strip(), snap_json, now, now),
                )
            conn.commit()
        return {"save_id": save_id, "building_id": building_id, "custom_label": custom_label.strip(), "updated_at": now}

    def delete_saved_building(self, user_id: str, building_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM saved_buildings WHERE user_id = ? AND building_id = ?",
                (user_id, building_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def is_building_saved(self, user_id: str, building_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM saved_buildings WHERE user_id = ? AND building_id = ?",
                (user_id, building_id),
            ).fetchone()
        return row is not None

    # ------------------------------------------------------------------
    # Deep Explorer workspace projects (owner-only)
    # ------------------------------------------------------------------
    _PROJECT_JSON_FIELDS = ("bbox", "conditions", "plan", "annotations", "results", "summary")
    MAX_PROJECTS_PER_USER = 200

    @staticmethod
    def _project_row(row: sqlite3.Row, include_results: bool) -> Dict[str, Any]:
        def load(col: str, default: Any) -> Any:
            raw = row[col]
            if not raw:
                return default
            try:
                return json.loads(raw)
            except ValueError:
                return default

        out = {
            "project_id": row["project_id"],
            "name": row["name"],
            "description": row["description"] or "",
            "bbox": load("bbox_json", []),
            "conditions": load("conditions_json", {}),
            "plan": load("plan_json", {}),
            "annotations": load("annotations_json", {}),
            "summary": load("summary_json", {}),
            "has_results": bool(row["results_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_results:
            out["results"] = load("results_json", None)
        return out

    def count_projects(self, user_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM workspace_projects WHERE user_id = ?", (user_id,)).fetchone()
        return int(row["n"])

    def create_project(self, user_id: str, name: str, **fields: Any) -> Dict[str, Any]:
        project_id = f"PRJ_{uuid.uuid4().hex[:12].upper()}"
        now = time.time()
        vals = {k: json.dumps(fields.get(k), default=str) if fields.get(k) is not None else "" for k in self._PROJECT_JSON_FIELDS}
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workspace_projects
                (project_id, user_id, name, description, bbox_json, conditions_json, plan_json,
                 annotations_json, results_json, summary_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id, user_id, name.strip(), str(fields.get("description") or "").strip(),
                    vals["bbox"] or "[]", vals["conditions"] or "{}", vals["plan"] or "{}",
                    vals["annotations"] or "{}", vals["results"], vals["summary"] or "{}", now, now,
                ),
            )
        return self.get_project(user_id, project_id, include_results=False)  # type: ignore[return-value]

    def list_projects(self, user_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT project_id, name, description, bbox_json, conditions_json, plan_json,
                       annotations_json, summary_json, created_at, updated_at,
                       CASE WHEN results_json != '' THEN '1' ELSE '' END AS results_json
                FROM workspace_projects WHERE user_id = ? ORDER BY updated_at DESC
                """,
                (user_id,),
            ).fetchall()
        return [self._project_row(r, include_results=False) for r in rows]

    def get_project(self, user_id: str, project_id: str, include_results: bool = True) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM workspace_projects WHERE user_id = ? AND project_id = ?",
                (user_id, project_id),
            ).fetchone()
        return self._project_row(row, include_results) if row is not None else None

    def update_project(self, user_id: str, project_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        sets: List[str] = []
        params: List[Any] = []
        for key in ("name", "description"):
            if fields.get(key) is not None:
                sets.append(f"{key} = ?")
                params.append(str(fields[key]).strip())
        for key in self._PROJECT_JSON_FIELDS:
            if key in fields and fields[key] is not None:
                sets.append(f"{key}_json = ?")
                params.append(json.dumps(fields[key], default=str))
        if not sets:
            return self.get_project(user_id, project_id, include_results=False)
        sets.append("updated_at = ?")
        params.append(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"UPDATE workspace_projects SET {', '.join(sets)} WHERE user_id = ? AND project_id = ?",
                (*params, user_id, project_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_project(user_id, project_id, include_results=False)

    def delete_project(self, user_id: str, project_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM workspace_projects WHERE user_id = ? AND project_id = ?",
                (user_id, project_id),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Municipal Investigation Workflow, Remarks, Overview & Audit
    # ------------------------------------------------------------------
    def get_municipal_overview(self, jurisdiction: Optional[str] = None) -> Dict[str, Any]:
        cache_key = jurisdiction or "BMC-ALL"
        now_mono = time.monotonic()
        cached = self._overview_cache.get(cache_key)
        if cached and (now_mono - cached[0]) < 30.0:
            return cached[1]

        where = "1=1"
        params: List[Any] = []
        if jurisdiction and jurisdiction != "BMC-ALL":
            where = "b.jurisdiction = ?"
            params.append(jurisdiction)

        # Thread-safe overview cache (double-checked under lock).
        cache_key = jurisdiction or "BMC-ALL"
        now_mono = time.monotonic()
        with self._lock:
            cached = self._overview_cache.get(cache_key)
            if cached and (now_mono - cached[0]) < 30.0:
                return cached[1]

        now = time.time()
        day30 = now - 30 * 86400
        day90 = now - 90 * 86400

        with self._connect() as conn:
            agg = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_mapped,
                    SUM(CASE WHEN b.analysis_status IN ('esri_calibrated', 'sentinel2_shcc_calibrated') THEN 1 ELSE 0 END) AS with_satellite_analysis,
                    SUM(CASE WHEN b.analysis_status = 'prior_screened' THEN 1 ELSE 0 END) AS prior_screened_only,
                    SUM(CASE WHEN b.analysis_status = 'awaiting_analysis' THEN 1 ELSE 0 END) AS awaiting_analysis,
                    SUM(CASE WHEN b.has_observed_height = 0 OR b.has_observed_material_tag = 0 THEN 1 ELSE 0 END) AS incomplete_metadata,
                    SUM(CASE WHEN b.is_canyon_gated = 1 THEN 1 ELSE 0 END) AS canyon_gated,
                    SUM(CASE WHEN b.t_wb_base_c >= 32.0 THEN 1 ELSE 0 END) AS high_wetbulb_risk,
                    ROUND(COALESCE(SUM(b.area_m2), 0) / 1000000.0, 3) AS total_roof_area_km2,
                    ROUND(COALESCE(AVG(b.data_completeness_pct), 0), 1) AS mean_data_completeness_pct,
                    ROUND(COALESCE(AVG(b.albedo_surface), 0), 3) AS mean_surface_albedo,
                    ROUND(COALESCE(AVG(b.relief_t_in_c), 0), 2) AS mean_indoor_temp_relief_c,
                    SUM(CASE WHEN b.last_analyzed_at IS NOT NULL AND b.last_analyzed_at >= ? THEN 1 ELSE 0 END) AS fresh_30d,
                    SUM(CASE WHEN b.last_analyzed_at IS NOT NULL AND b.last_analyzed_at < ? AND b.last_analyzed_at >= ? THEN 1 ELSE 0 END) AS aged_31_90d,
                    SUM(CASE WHEN b.last_analyzed_at IS NOT NULL AND b.last_analyzed_at < ? THEN 1 ELSE 0 END) AS stale_90d_plus
                FROM buildings_index b
                WHERE {where}
                """,
                [day30, day30, day90, day90] + params,
            ).fetchone()

            mat_rows = conn.execute(
                f"SELECT b.material, COUNT(*) AS cnt FROM buildings_index b WHERE {where} GROUP BY b.material ORDER BY cnt DESC",
                params,
            ).fetchall()

            jur_rows = conn.execute(
                f"SELECT b.jurisdiction, COUNT(*) AS cnt, ROUND(SUM(b.area_m2)/1e6, 3) AS area_km2 FROM buildings_index b WHERE {where} GROUP BY b.jurisdiction ORDER BY cnt DESC",
                params,
            ).fetchall()

            loc_rows = conn.execute(
                f"""
                SELECT b.locality, COUNT(*) AS cnt,
                       SUM(CASE WHEN b.analysis_status IN ('esri_calibrated', 'sentinel2_shcc_calibrated') THEN 1 ELSE 0 END) AS calibrated_cnt,
                       ROUND(AVG(b.t_wb_base_c), 2) AS mean_twb_c
                FROM buildings_index b
                WHERE {where}
                GROUP BY b.locality
                ORDER BY cnt DESC
                LIMIT 15
                """,
                params,
            ).fetchall()

            ver_rows = conn.execute(
                f"""
                SELECT COALESCE(m.verification_status, 'unreviewed') AS status, COUNT(*) AS cnt
                FROM buildings_index b
                LEFT JOIN municipal_cases m ON m.building_id = b.building_id
                WHERE {where}
                GROUP BY COALESCE(m.verification_status, 'unreviewed')
                """,
                params,
            ).fetchall()

            if jurisdiction and jurisdiction != "BMC-ALL":
                analyses_total = int(conn.execute(
                    """
                    SELECT COUNT(*) AS c
                    FROM building_analyses a
                    JOIN buildings_index b ON b.building_id = a.building_id
                    WHERE b.jurisdiction = ?
                    """,
                    (jurisdiction,),
                ).fetchone()["c"])
            else:
                analyses_total = int(conn.execute("SELECT COUNT(*) AS c FROM building_analyses").fetchone()["c"])

        total_mapped = int(agg["total_mapped"] or 0)
        with_sat = int(agg["with_satellite_analysis"] or 0)
        prior_only = int(agg["prior_screened_only"] or 0)
        awaiting = int(agg["awaiting_analysis"] or 0)

        res = {
            "jurisdiction": jurisdiction or "BMC-ALL",
            "jurisdiction_label": JURISDICTION_LABELS.get(jurisdiction or "BMC-ALL", jurisdiction or "BMC-ALL"),
            "total_mapped_buildings": total_mapped,
            "buildings_with_satellite_analysis": with_sat,
            "buildings_prior_screened_only": prior_only,
            "buildings_awaiting_analysis": awaiting + prior_only,
            "buildings_incomplete_information": int(agg["incomplete_metadata"] or 0),
            "canyon_gated_buildings": int(agg["canyon_gated"] or 0),
            "high_wetbulb_risk_buildings": int(agg["high_wetbulb_risk"] or 0),
            "total_roof_area_km2": float(agg["total_roof_area_km2"] or 0.0),
            "mean_data_completeness_pct": float(agg["mean_data_completeness_pct"] or 0.0),
            "mean_surface_albedo": float(agg["mean_surface_albedo"] or 0.0),
            "mean_indoor_temp_relief_c": float(agg["mean_indoor_temp_relief_c"] or 0.0),
            "total_live_analyses_recorded": analyses_total,
            "analysis_freshness": {
                "calibrated_within_30d": int(agg["fresh_30d"] or 0),
                "calibrated_31_to_90d": int(agg["aged_31_90d"] or 0),
                "calibrated_over_90d": int(agg["stale_90d_plus"] or 0),
                "never_satellite_calibrated": max(0, total_mapped - with_sat),
            },
            "material_distribution": {r["material"]: int(r["cnt"]) for r in mat_rows},
            "jurisdiction_distribution": [
                {
                    "jurisdiction": r["jurisdiction"],
                    "label": JURISDICTION_LABELS.get(r["jurisdiction"], r["jurisdiction"]),
                    "buildings": int(r["cnt"]),
                    "roof_area_km2": float(r["area_km2"] or 0.0),
                }
                for r in jur_rows
            ],
            "locality_distribution": [
                {
                    "locality": r["locality"],
                    "buildings": int(r["cnt"]),
                    "calibrated_count": int(r["calibrated_cnt"] or 0),
                    "mean_twb_c": float(r["mean_twb_c"] or 0.0),
                }
                for r in loc_rows
            ],
            "verification_distribution": {r["status"]: int(r["cnt"]) for r in ver_rows},
        }
        with self._lock:
            self._overview_cache[cache_key] = (time.monotonic(), res)
        return res

    def get_municipal_case(self, building_id: str) -> Dict[str, Any]:
        with self._connect() as conn:
            case_row = conn.execute("SELECT * FROM municipal_cases WHERE building_id = ?", (building_id,)).fetchone()
            hist_rows = conn.execute(
                "SELECT * FROM municipal_case_history WHERE building_id = ? ORDER BY created_at DESC LIMIT 50",
                (building_id,),
            ).fetchall()
        if case_row is None:
            return {
                "building_id": building_id,
                "verification_status": "unreviewed",
                "inspection_status": "not_scheduled",
                "priority_tier": "standard",
                "assigned_officer_id": "",
                "assigned_officer_name": "",
                "data_quality_flags": [],
                "latest_remark": "",
                "updated_by": "",
                "updated_at": None,
                "history": [dict(h) for h in hist_rows],
            }
        d = dict(case_row)
        try:
            d["data_quality_flags"] = json.loads(d.pop("data_quality_flags_json", "[]") or "[]")
        except Exception:
            d["data_quality_flags"] = []
        d["history"] = [dict(h) for h in hist_rows]
        return d

    def update_municipal_case(
        self,
        building_id: str,
        jurisdiction: str,
        actor: AuthenticatedUser,
        verification_status: Optional[str] = None,
        inspection_status: Optional[str] = None,
        priority_tier: Optional[str] = None,
        assigned_officer_id: Optional[str] = None,
        data_quality_flags: Optional[List[str]] = None,
        remark: str = "",
        action_label: str = "case_updated",
    ) -> Dict[str, Any]:
        if verification_status and verification_status not in VALID_VERIFICATION_STATUSES:
            raise ValueError(f"Invalid verification_status '{verification_status}'.")
        if inspection_status and inspection_status not in VALID_INSPECTION_STATUSES:
            raise ValueError(f"Invalid inspection_status '{inspection_status}'.")

        now = time.time()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM municipal_cases WHERE building_id = ?", (building_id,)).fetchone()
            prev_status = existing["verification_status"] if existing else "unreviewed"

            new_ver = verification_status or (existing["verification_status"] if existing else "unreviewed")
            new_insp = inspection_status or (existing["inspection_status"] if existing else "not_scheduled")
            new_prio = priority_tier or (existing["priority_tier"] if existing else "standard")
            new_flags = json.dumps(data_quality_flags) if data_quality_flags is not None else (
                existing["data_quality_flags_json"] if existing else "[]"
            )
            clean_remark = (remark or "").strip()
            new_remark = clean_remark if clean_remark else (existing["latest_remark"] if existing else "")

            off_id = existing["assigned_officer_id"] if existing else ""
            off_name = existing["assigned_officer_name"] if existing else ""
            if assigned_officer_id is not None:
                if assigned_officer_id == "":
                    off_id, off_name = "", ""
                else:
                    u_row = conn.execute(
                        "SELECT user_id, full_name, role FROM users WHERE user_id = ? AND is_active = 1",
                        (assigned_officer_id,),
                    ).fetchone()
                    if u_row is None or u_row["role"] not in MUNICIPAL_ROLES:
                        raise ValueError("Assigned officer must be an active municipal account.")
                    off_id, off_name = u_row["user_id"], u_row["full_name"]

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO municipal_cases (
                        building_id, jurisdiction, verification_status, inspection_status,
                        priority_tier, assigned_officer_id, assigned_officer_name,
                        data_quality_flags_json, latest_remark, updated_by, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        building_id, jurisdiction, new_ver, new_insp,
                        new_prio, off_id, off_name, new_flags, new_remark, actor.full_name, now,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE municipal_cases SET
                        verification_status = ?, inspection_status = ?, priority_tier = ?,
                        assigned_officer_id = ?, assigned_officer_name = ?,
                        data_quality_flags_json = ?, latest_remark = ?, updated_by = ?, updated_at = ?
                    WHERE building_id = ?
                    """,
                    (
                        new_ver, new_insp, new_prio, off_id, off_name,
                        new_flags, new_remark, actor.full_name, now, building_id,
                    ),
                )

            hist_id = f"MCH_{uuid.uuid4().hex[:12].upper()}"
            conn.execute(
                """
                INSERT INTO municipal_case_history (
                    event_id, building_id, actor_user_id, actor_name, actor_role,
                    action, previous_status, new_status, remark, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hist_id, building_id, actor.user_id, actor.full_name, actor.role,
                    action_label, prev_status, new_ver, clean_remark, now,
                ),
            )
            conn.commit()
        self._overview_cache.clear()
        return self.get_municipal_case(building_id)

    # ------------------------------------------------------------------
    # Separated Authorized Property-Owner Registry Module
    # ------------------------------------------------------------------
    def get_authorized_property_record(
        self,
        building_id: str,
        actor: AuthenticatedUser,
        access_purpose: str,
        ip_address: str = "",
    ) -> Dict[str, Any]:
        purpose = (access_purpose or "").strip()
        if len(purpose) < 5:
            raise ValueError("A specific lawful access_purpose (min 5 chars) is required to query property registry.")

        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM authorized_property_records WHERE building_id = ?",
                (building_id,),
            ).fetchone()

        self.record_audit(
            action="property_registry_read",
            resource_type="authorized_property_registry",
            resource_id=building_id,
            actor=actor,
            details={"access_purpose": purpose, "record_found": row is not None},
            ip_address=ip_address,
        )

        if row is None:
            return {
                "building_id": building_id,
                "record_available": False,
                "message": (
                    "No verified municipal property-tax or consent-backed owner record has been registered "
                    "for this building. OpenAlbedo never fabricates or infers personal owner details from satellite imagery."
                ),
            }
        d = dict(row)
        d["record_available"] = True
        return d

    def upsert_authorized_property_record(
        self,
        building_id: str,
        actor: AuthenticatedUser,
        municipal_holding_no: str,
        verified_owner_name: str,
        lawful_contact_ref: str,
        verified_postal_address: str,
        source_registry: str,
        consent_or_legal_basis: str,
        ip_address: str = "",
    ) -> Dict[str, Any]:
        if not source_registry.strip() or not consent_or_legal_basis.strip():
            raise ValueError("source_registry and consent_or_legal_basis are mandatory for storing property registry data.")
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO authorized_property_records (
                    building_id, municipal_holding_no, verified_owner_name,
                    lawful_contact_ref, verified_postal_address, source_registry,
                    consent_or_legal_basis, verified_by_admin, verified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(building_id) DO UPDATE SET
                    municipal_holding_no = excluded.municipal_holding_no,
                    verified_owner_name = excluded.verified_owner_name,
                    lawful_contact_ref = excluded.lawful_contact_ref,
                    verified_postal_address = excluded.verified_postal_address,
                    source_registry = excluded.source_registry,
                    consent_or_legal_basis = excluded.consent_or_legal_basis,
                    verified_by_admin = excluded.verified_by_admin,
                    verified_at = excluded.verified_at
                """,
                (
                    building_id,
                    municipal_holding_no.strip(),
                    verified_owner_name.strip(),
                    lawful_contact_ref.strip(),
                    verified_postal_address.strip(),
                    source_registry.strip(),
                    consent_or_legal_basis.strip(),
                    actor.email,
                    now,
                ),
            )
            conn.commit()
        self.record_audit(
            action="property_registry_upsert",
            resource_type="authorized_property_registry",
            resource_id=building_id,
            actor=actor,
            details={"source_registry": source_registry.strip(), "legal_basis": consent_or_legal_basis.strip()},
            ip_address=ip_address,
        )
        return self.get_authorized_property_record(building_id, actor, access_purpose="admin_registration_verification", ip_address=ip_address)

    # ------------------------------------------------------------------
    # Support Inquiries
    # ------------------------------------------------------------------
    def create_support_inquiry(
        self,
        name: str,
        email: str,
        organization: str,
        category: str,
        message: str,
        user_id: str = "",
    ) -> Dict[str, Any]:
        inq_id = f"INQ_{uuid.uuid4().hex[:10].upper()}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO support_inquiries (inquiry_id, name, email, organization, category, message, user_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (inq_id, name.strip(), email.strip(), organization.strip(), category.strip(), message.strip(), user_id, now),
            )
            conn.commit()
        return {"inquiry_id": inq_id, "status": "open", "created_at": now}
