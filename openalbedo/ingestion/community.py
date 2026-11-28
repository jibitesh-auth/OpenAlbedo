"""
OpenAlbedo Community Live Map Store (Engine A).

Persistent local SQLite store powering OpenAlbedo's own self-evolving layer of
stores, schools, colonies, landmarks, and newly added roofs worldwide.
Places added here are immediately searchable (#1 priority) and rendered live.
"""

import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_COMMUNITY_DB = _REPO_ROOT / "data" / "openalbedo_community.db"


class CommunityMapStore:
    """Thread-safe SQLite repository for user-contributed stores, colonies, and buildings."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_COMMUNITY_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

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
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_comm_name ON community_places(name)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_comm_latlon ON community_places(lat, lon)")
            conn.commit()

    def add_place(
        self,
        name: str,
        category: str,
        lat: float,
        lon: float,
        roof_material: str = "",
        notes: str = "",
    ) -> Dict[str, Any]:
        place_id = f"OA_{uuid.uuid4().hex[:10].upper()}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO community_places (place_id, name, category, lat, lon, roof_material, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (place_id, name.strip(), category.strip(), float(lat), float(lon), roof_material.strip(), notes.strip(), now),
            )
            conn.commit()
        return {
            "type": "Feature",
            "id": place_id,
            "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
            "properties": {
                "place_id": place_id,
                "name": name.strip(),
                "category": category.strip(),
                "roof_material": roof_material.strip(),
                "notes": notes.strip(),
                "created_at": now,
                "source": "openalbedo_community",
            },
        }

    def count_places(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM community_places").fetchone()
            return int(row["cnt"]) if row else 0

    def list_places(
        self,
        min_lon: Optional[float] = None,
        min_lat: Optional[float] = None,
        max_lon: Optional[float] = None,
        max_lat: Optional[float] = None,
        limit: int = 500,
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(2000, int(limit)))
        sql = "SELECT * FROM community_places"
        params: List[Any] = []
        if None not in (min_lon, min_lat, max_lon, max_lat):
            sql += " WHERE lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?"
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
                f"SELECT * FROM community_places WHERE {like_clauses} ORDER BY created_at DESC LIMIT ?",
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
