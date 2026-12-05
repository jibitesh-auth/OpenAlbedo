"""Separate SQLite store for training signals. Kept apart from account data on purpose:
it holds no personal data, so it can be exported, shared with researchers and retained
without touching user records."""
from __future__ import annotations

import hashlib
import logging
import math
import os
import queue
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "learning.db"
DEMAND_ZOOM = 12            # ~10 km tiles: coarse enough that no household is identifiable
ROOF_MATERIALS = (
    "metal", "concrete", "clay_tile", "asphalt_shingle", "white_coated", "solar_panels",
    "green_roof", "thatch", "glass", "other",
)
MAP_PROBLEMS = (
    "missing_road", "missing_building", "missing_place", "wrong_name", "closed_or_gone", "other",
)
POINTS_SENT = 1        # every report from a signed-in person
POINTS_APPROVED = 5    # extra, once a reviewer accepts it
LEVELS = ((0, "Newcomer"), (10, "Mapper"), (50, "Surveyor"), (200, "Cartographer"), (1000, "Pathfinder"))


def level_for(points: int) -> str:
    name = LEVELS[0][1]
    for floor, label in LEVELS:
        if points >= floor:
            name = label
    return name


def _day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def demand_tile(lon: float, lat: float, z: int = DEMAND_ZOOM) -> str:
    lat = max(-85.0511, min(85.0511, lat))
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return f"{z}/{min(n - 1, max(0, x))}/{min(n - 1, max(0, y))}"


def building_key(lon: float, lat: float) -> str:
    """Stable, source-independent key for a roof: its centroid rounded to ~1 m."""
    return f"{round(lon, 5):.5f},{round(lat, 5):.5f}"


def anonymous_reporter(user_id: str) -> str:
    """One-way hash so repeat reports from one account can be weighed without knowing who."""
    if not user_id:
        return "anonymous"
    salt = os.environ.get("OPENALBEDO_LEARNING_SALT", "openalbedo-learning-v1")
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:16]


class LearningStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or os.environ.get("OPENALBEDO_LEARNING_DB", DEFAULT_PATH))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init()
        self._q: "queue.Queue" = queue.Queue(maxsize=200)
        self._worker = threading.Thread(target=self._drain, name="openalbedo-learning", daemon=True)
        self._worker.start()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _init(self) -> None:
        with self._lock, self._conn() as c:
            c.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS roof_observations (
                    building_key TEXT NOT NULL,
                    lon REAL NOT NULL, lat REAL NOT NULL,
                    albedo REAL NOT NULL,
                    material TEXT, albedo_source TEXT, confidence TEXT,
                    footprint_source TEXT,
                    observed_day TEXT NOT NULL,
                    PRIMARY KEY (building_key, albedo_source, observed_day)
                );
                CREATE INDEX IF NOT EXISTS ix_obs_loc ON roof_observations (lat, lon);
                CREATE TABLE IF NOT EXISTS area_demand (
                    tile TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (tile, day)
                );
                CREATE TABLE IF NOT EXISTS roof_reports (
                    report_id TEXT PRIMARY KEY,
                    building_key TEXT NOT NULL,
                    lon REAL NOT NULL, lat REAL NOT NULL,
                    reported_material TEXT NOT NULL,
                    model_material TEXT, model_albedo REAL,
                    note TEXT,
                    reporter TEXT NOT NULL,
                    created_day TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                );
                CREATE TABLE IF NOT EXISTS map_reports (
                    report_id TEXT PRIMARY KEY,
                    lon REAL NOT NULL, lat REAL NOT NULL,
                    kind TEXT NOT NULL,
                    name TEXT, note TEXT,
                    reporter TEXT NOT NULL,
                    created_day TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                );
                CREATE TABLE IF NOT EXISTS contributors (
                    reporter TEXT PRIMARY KEY,
                    points INTEGER NOT NULL DEFAULT 0,
                    reports INTEGER NOT NULL DEFAULT 0,
                    approved INTEGER NOT NULL DEFAULT 0,
                    public_name TEXT
                );
                """
            )

    # ---------------------------------------------------------------- writes (async)
    def _submit(self, job) -> None:
        try:
            self._q.put_nowait(job)
        except queue.Full:  # never slow down or fail a user request for training data
            logger.debug("learning queue full; signal dropped")

    def _drain(self) -> None:
        while True:
            job = self._q.get()
            try:
                job()
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("learning write failed: %s", exc)
            finally:
                self._q.task_done()

    def flush(self, timeout: float = 5.0) -> None:
        """Wait for queued writes (tests and exports)."""
        end = time.monotonic() + timeout
        while self._q.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.02)

    def record_area(self, bbox: List[float], features: Iterable[Dict[str, Any]], footprint_source: str) -> None:
        """Record one analysed area: a demand count for its tile, and every roof estimate."""
        try:
            cx, cy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
        except (TypeError, IndexError):
            return
        rows = []
        day = _day()
        for f in features or []:
            p = f.get("properties") or {}
            c = _centroid(f.get("geometry"))
            alb = p.get("albedo_base")
            if c is None or alb is None:
                continue
            try:
                alb = float(alb)
            except (TypeError, ValueError):
                continue
            if not (0.0 < alb < 1.0):
                continue
            rows.append((building_key(*c), c[0], c[1], alb, str(p.get("material") or ""),
                         str(p.get("albedo_source") or ""), str(p.get("confidence_label") or p.get("confidence") or ""),
                         footprint_source, day))
        tile = demand_tile(cx, cy)

        def job():
            with self._lock, self._conn() as c:
                c.execute("INSERT INTO area_demand (tile, day, n) VALUES (?, ?, 1) "
                          "ON CONFLICT(tile, day) DO UPDATE SET n = n + 1", (tile, day))
                c.executemany("INSERT OR REPLACE INTO roof_observations VALUES (?,?,?,?,?,?,?,?,?)", rows)
        self._submit(job)

    # ---------------------------------------------------------------- writes (sync)
    def add_roof_report(self, *, lon: float, lat: float, reported_material: str, model_material: str = "",
                        model_albedo: Optional[float] = None, note: str = "", user_id: str = "") -> str:
        if reported_material not in ROOF_MATERIALS:
            raise ValueError("Unknown roof type.")
        rid = uuid.uuid4().hex
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT INTO roof_reports VALUES (?,?,?,?,?,?,?,?,?,?, 'pending')",
                (rid, building_key(lon, lat), lon, lat, reported_material, model_material[:40],
                 model_albedo, (note or "")[:280], anonymous_reporter(user_id), _day()),
            )
            self._credit(c, user_id, POINTS_SENT, sent=1)
        return rid

    def add_map_report(self, *, lon: float, lat: float, kind: str, name: str = "", note: str = "",
                       user_id: str = "") -> str:
        if kind not in MAP_PROBLEMS:
            raise ValueError("Unknown kind of map problem.")
        rid = uuid.uuid4().hex
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT INTO map_reports VALUES (?,?,?,?,?,?,?,?, 'pending')",
                (rid, round(lon, 6), round(lat, 6), kind, (name or "")[:120], (note or "")[:280],
                 anonymous_reporter(user_id), _day()),
            )
            self._credit(c, user_id, POINTS_SENT, sent=1)
        return rid

    def review(self, table: str, report_id: str, approve: bool) -> bool:
        """Accept or reject a pending report. Accepting gives its sender extra points."""
        if table not in ("map_reports", "roof_reports"):
            raise ValueError("Unknown report type.")
        with self._lock, self._conn() as c:
            row = c.execute(f"SELECT reporter, status FROM {table} WHERE report_id = ?", (report_id,)).fetchone()
            if row is None or row["status"] != "pending":
                return False
            c.execute(f"UPDATE {table} SET status = ? WHERE report_id = ?",
                      ("approved" if approve else "rejected", report_id))
            if approve and row["reporter"] != "anonymous":
                c.execute("UPDATE contributors SET points = points + ?, approved = approved + 1 WHERE reporter = ?",
                          (POINTS_APPROVED, row["reporter"]))
        return True

    def approved_roofs_in(self, min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> List[Dict[str, Any]]:
        """Roof types people reported and a reviewer accepted, inside a box. These replace
        the assumed roof type for those buildings."""
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT lon, lat, reported_material FROM roof_reports WHERE status = 'approved' "
                "AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?", (min_lon, max_lon, min_lat, max_lat))]

    def pending(self, table: str, limit: int = 100) -> List[Dict[str, Any]]:
        if table not in ("map_reports", "roof_reports"):
            raise ValueError("Unknown report type.")
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                f"SELECT * FROM {table} WHERE status = 'pending' ORDER BY created_day LIMIT ?", (limit,))]

    @staticmethod
    def _credit(c: sqlite3.Connection, user_id: str, points: int, sent: int = 0) -> None:
        if not user_id:
            return
        c.execute(
            "INSERT INTO contributors (reporter, points, reports) VALUES (?, ?, ?) "
            "ON CONFLICT(reporter) DO UPDATE SET points = points + excluded.points, reports = reports + excluded.reports",
            (anonymous_reporter(user_id), points, sent),
        )

    # ---------------------------------------------------------------- contributors
    def contributor(self, user_id: str) -> Dict[str, Any]:
        key = anonymous_reporter(user_id)
        with self._conn() as c:
            row = c.execute("SELECT * FROM contributors WHERE reporter = ?", (key,)).fetchone()
            points = row["points"] if row else 0
            rank = c.execute("SELECT COUNT(*) FROM contributors WHERE points > ?", (points,)).fetchone()[0] + 1
        return {
            "points": points, "reports": row["reports"] if row else 0, "approved": row["approved"] if row else 0,
            "level": level_for(points), "rank": rank if row else None,
            "public_name": row["public_name"] if row else None,
        }

    def set_public_name(self, user_id: str, public_name: Optional[str]) -> None:
        """Show this name on the public leaderboard, or None to stay hidden (the default)."""
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT INTO contributors (reporter, public_name) VALUES (?, ?) "
                "ON CONFLICT(reporter) DO UPDATE SET public_name = excluded.public_name",
                (anonymous_reporter(user_id), public_name),
            )

    def leaderboard(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT public_name, points, approved FROM contributors "
                "WHERE public_name IS NOT NULL AND points > 0 ORDER BY points DESC, approved DESC LIMIT ?", (limit,))
            return [{"name": r["public_name"], "points": r["points"], "approved": r["approved"],
                     "level": level_for(r["points"])} for r in rows]

    # ---------------------------------------------------------------- reads
    def stats(self) -> Dict[str, int]:
        with self._conn() as c:
            return {
                "roofs_observed": c.execute("SELECT COUNT(DISTINCT building_key) FROM roof_observations").fetchone()[0],
                "tiles_requested": c.execute("SELECT COUNT(DISTINCT tile) FROM area_demand").fetchone()[0],
                "roof_reports": c.execute("SELECT COUNT(*) FROM roof_reports").fetchone()[0],
                "map_reports": c.execute("SELECT COUNT(*) FROM map_reports").fetchone()[0],
                "contributors": c.execute("SELECT COUNT(*) FROM contributors WHERE points > 0").fetchone()[0],
            }

    def top_demand(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT tile, SUM(n) AS requests FROM area_demand GROUP BY tile ORDER BY requests DESC LIMIT ?", (limit,))]


def _centroid(geom: Optional[Dict[str, Any]]):
    try:
        ring = geom["coordinates"][0] if geom["type"] == "Polygon" else geom["coordinates"][0][0]
        xs = [float(p[0]) for p in ring]
        ys = [float(p[1]) for p in ring]
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    except (KeyError, TypeError, IndexError, ValueError, ZeroDivisionError):
        return None


_store: Optional[LearningStore] = None
_store_lock = threading.Lock()


def get_learning_store() -> LearningStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = LearningStore()
    return _store
