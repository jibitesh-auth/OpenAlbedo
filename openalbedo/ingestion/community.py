"""
OpenAlbedo Community Live Map Store (Engine A).

Persistent local SQLite store powering OpenAlbedo's own self-evolving layer of
stores, schools, colonies, landmarks, and newly added roofs worldwide.
Places added here are immediately searchable (#1 priority) and rendered live.
"""

import contextlib
import logging
import math
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import requests

logger = logging.getLogger(__name__)
_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_COMMUNITY_DB = _REPO_ROOT / "data" / "openalbedo_community.db"


class CommunityMapStore:
    """Thread-safe SQLite repository for user-contributed stores, colonies, and buildings."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_COMMUNITY_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.isolation_level = None
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=10000")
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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS community_places (
                    place_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    roof_material TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    status TEXT DEFAULT 'approved',
                    confirmations INTEGER DEFAULT 1,
                    verification_source TEXT DEFAULT 'auto'
                )
                """
            )
            for col_ddl in (
                "ALTER TABLE community_places ADD COLUMN status TEXT DEFAULT 'approved'",
                "ALTER TABLE community_places ADD COLUMN confirmations INTEGER DEFAULT 1",
                "ALTER TABLE community_places ADD COLUMN verification_source TEXT DEFAULT 'auto'",
                "ALTER TABLE community_places ADD COLUMN confirmers TEXT DEFAULT ''",
                "ALTER TABLE community_places ADD COLUMN ground_albedo_measured REAL DEFAULT NULL",
                "ALTER TABLE community_places ADD COLUMN thermal_camera_temp_c REAL DEFAULT NULL",
            ):
                try:
                    conn.execute(col_ddl)
                except sqlite3.OperationalError:
                    pass
            conn.execute("CREATE INDEX IF NOT EXISTS idx_comm_name ON community_places(name)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_comm_latlon ON community_places(lat, lon)")
            conn.commit()

    @staticmethod
    def _verify_via_open_osm(name: str, lat: float, lon: float) -> tuple[bool, str]:
        """Cross-checks a submitted place against free OSM/Photon within ~500 m (no paid APIs)."""
        if abs(lat) < 1e-4 and abs(lon) < 1e-4:
            return False, "invalid_null_island"
        try:
            r = requests.get(
                "https://photon.komoot.io/api/",
                params={"q": name, "lat": round(lat, 5), "lon": round(lon, 5), "limit": 3},
                timeout=4,
            )
            if r.status_code == 200:
                for feat in r.json().get("features", []):
                    coords = feat.get("geometry", {}).get("coordinates") or []
                    if len(coords) >= 2:
                        d_lat = (float(coords[1]) - lat) * 111.0
                        d_lon = (float(coords[0]) - lon) * 111.0 * max(0.2, math.cos(math.radians(lat)))
                        if math.hypot(d_lat, d_lon) <= 0.8:
                            return True, "osm_photon_verified"
        except Exception as exc:
            logger.debug("OSM Photon verification skipped: %s", exc)
        return False, "pending_community_confirm"

    def add_place(
        self,
        name: str,
        category: str,
        lat: float,
        lon: float,
        roof_material: str = "",
        notes: str = "",
        submitter_id: str = "anon",
        ground_albedo_measured: Optional[float] = None,
        thermal_camera_temp_c: Optional[float] = None,
    ) -> Dict[str, Any]:
        clean_name = name.strip()
        clean_cat = category.strip()
        sub_id = (submitter_id or "anon").strip()[:32]
        now = time.time()

        # Check for nearby duplicate (~150 m) -> only unique submitters increment confirmations
        with self._lock, self._connect() as conn:
            dup = conn.execute(
                """
                SELECT place_id, confirmations, status, COALESCE(confirmers, '') AS confirmers,
                       lat, lon, roof_material, notes, verification_source,
                       ground_albedo_measured, thermal_camera_temp_c
                FROM community_places
                WHERE LOWER(name) = LOWER(?) AND ABS(lat - ?) < 0.0015 AND ABS(lon - ?) < 0.0015
                LIMIT 1
                """,
                (clean_name, float(lat), float(lon)),
            ).fetchone()
            if dup is not None:
                existing_ids = {x for x in str(dup["confirmers"]).split(",") if x}
                new_conf = int(dup["confirmations"] or 1) + 1 if sub_id not in existing_ids else int(dup["confirmations"] or 1)
                if sub_id not in existing_ids:
                    existing_ids.add(sub_id)
                cur_status = dup["status"] or "pending"
                effective_albedo = dup["ground_albedo_measured"]
                if effective_albedo is None:
                    effective_albedo = ground_albedo_measured
                effective_temp = dup["thermal_camera_temp_c"]
                if effective_temp is None:
                    effective_temp = thermal_camera_temp_c
                conn.execute(
                    """
                    UPDATE community_places
                    SET confirmations = ?, confirmers = ?, ground_albedo_measured = ?, thermal_camera_temp_c = ?
                    WHERE place_id = ?
                    """,
                    (
                        new_conf,
                        ",".join(sorted(existing_ids)),
                        effective_albedo,
                        effective_temp,
                        dup["place_id"],
                    ),
                )
                conn.commit()
                return {
                    "type": "Feature",
                    "id": dup["place_id"],
                    "geometry": {"type": "Point", "coordinates": [float(dup["lon"]), float(dup["lat"])]},
                    "properties": {
                        "place_id": dup["place_id"],
                        "name": clean_name,
                        "category": clean_cat,
                        "roof_material": dup["roof_material"],
                        "notes": dup["notes"],
                        "status": cur_status,
                        "confirmations": new_conf,
                        "verification_source": dup["verification_source"],
                        "ground_albedo_measured": effective_albedo,
                        "thermal_camera_temp_c": effective_temp,
                        "source": "openalbedo_community",
                    },
                }

        status_val = "pending"
        ver_src = "manual_admin_review"
        place_id = f"OA_{uuid.uuid4().hex[:10].upper()}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO community_places
                (place_id, name, category, lat, lon, roof_material, notes, created_at, status, confirmations,
                 verification_source, confirmers, ground_albedo_measured, thermal_camera_temp_c)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    place_id, clean_name, clean_cat, float(lat), float(lon), roof_material.strip(), notes.strip(),
                    now, status_val, 1, ver_src, sub_id, ground_albedo_measured, thermal_camera_temp_c,
                ),
            )
            conn.commit()
        return {
            "type": "Feature",
            "id": place_id,
            "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
            "properties": {
                "place_id": place_id,
                "name": clean_name,
                "category": clean_cat,
                "roof_material": roof_material.strip(),
                "notes": notes.strip(),
                "created_at": now,
                "status": status_val,
                "confirmations": 1,
                "verification_source": ver_src,
                "ground_albedo_measured": ground_albedo_measured,
                "thermal_camera_temp_c": thermal_camera_temp_c,
                "source": "openalbedo_community",
            },
        }

    def count_places(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM community_places").fetchone()
            return int(row["cnt"]) if row else 0

    def list_all_for_admin(self, status_filter: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(1000, int(limit)))
        sql = "SELECT * FROM community_places"
        params: List[Any] = []
        if status_filter in {"pending", "approved"}:
            sql += " WHERE COALESCE(status, 'approved') = ?"
            params.append(status_filter)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(safe_limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def approve_place(self, place_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE community_places SET status = 'approved', verification_source = 'admin_approved' WHERE place_id = ?",
                (place_id,),
            )
            conn.commit()
            return cur.rowcount > 0

    def reject_place(self, place_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM community_places WHERE place_id = ?", (place_id,))
            conn.commit()
            return cur.rowcount > 0

    def list_places(
        self,
        min_lon: Optional[float] = None,
        min_lat: Optional[float] = None,
        max_lon: Optional[float] = None,
        max_lat: Optional[float] = None,
        limit: int = 500,
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(2000, int(limit)))
        sql = "SELECT * FROM community_places WHERE COALESCE(status, 'approved') = 'approved'"
        params: List[Any] = []
        if None not in (min_lon, min_lat, max_lon, max_lat):
            sql += " AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?"
            params.extend([min_lon, max_lon, min_lat, max_lat])
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(safe_limit)

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        features = [
            {
                "type": "Feature",
                "id": r["place_id"],
                "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
                "properties": {
                    "place_id": r["place_id"],
                    "name": r["name"],
                    "category": r["category"],
                    "roof_material": r["roof_material"],
                    "notes": r["notes"],
                    "created_at": r["created_at"],
                    "status": r["status"] or "approved",
                    "confirmations": int(r["confirmations"] or 1),
                    "verification_source": r["verification_source"],
                    "ground_albedo_measured": r["ground_albedo_measured"],
                    "thermal_camera_temp_c": r["thermal_camera_temp_c"],
                    "source": "openalbedo_community",
                },
            }
            for r in rows
        ]
        return {"type": "FeatureCollection", "features": features}

    def search_places(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        safe_limit = max(1, min(50, int(limit)))
        tokens = [t for t in q.split() if len(t) >= 2] or [q]
        escaped = [t.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for t in tokens[:6]]
        like_clauses = " AND ".join("LOWER(name || ' ' || category || ' ' || notes) LIKE ? ESCAPE '\\'" for _ in escaped)
        params: List[Any] = [f"%{t}%" for t in escaped]
        params.append(safe_limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM community_places WHERE COALESCE(status, 'approved') = 'approved' AND {like_clauses} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            {
                "place_id": r["place_id"],
                "display_name": f"{r['name']} ({r['category']}) · OpenAlbedo Map",
                "name": r["name"],
                "category": r["category"],
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "country": "OpenAlbedo Community",
            }
            for r in rows
        ]
