"""Help the map: people look at satellite imagery and answer short questions about one spot.

Is there a building here? If so, what is its roof made of? Each spot is a 10-digit Plus Code
(about 14 metres); everyone answers about the same pin at its centre. Several people answer the same spot; once at least AGREE_MIN people have answered and
two thirds of them agree, the answer counts and is published as open data. Spots that already
have answers are offered first, so they reach agreement quickly.

Answers are anonymous: a player is a hash of their address, never stored as is. Points: one
for each answer, and two more for each answer that matches what the others agreed on.
"""
from __future__ import annotations

import math
import random
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openalbedo.engine import map_lookup

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "map_game.db"
AGREE_MIN = 3                         # answers needed before a spot can be agreed
AGREE_SHARE = 2 / 3

QUESTIONS: Dict[str, Tuple[str, ...]] = {
    "building": ("yes", "no", "unsure"),
    "roof": ("concrete", "metal", "tiles", "thatch", "other", "unsure"),
}
PROMPTS = {
    "building": "Is there a building at the pin?",
    "roof": "What is this roof made of?",
}


class MapGame:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with closing(self._connect()) as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS answers (
                    code TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
                    player TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, created REAL NOT NULL,
                    PRIMARY KEY (code, question, player)
                );
                CREATE INDEX IF NOT EXISTS answers_place ON answers (lat, lon);
                CREATE INDEX IF NOT EXISTS answers_player ON answers (player);
                """
            )
            c.commit()

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
        c.execute("PRAGMA journal_mode=WAL")
        return c

    # ------------------------------------------------------------------ tasks

    def task(self, player: str, west: float, south: float, east: float, north: float,
             rng: Optional[random.Random] = None) -> Dict[str, Any]:
        """The next spot for this player in the box: one others started on, else a new one."""
        rng = rng or random.Random()
        with closing(self._connect()) as c:
            # Spots with answers but no agreement yet, that this player has not answered.
            rows = c.execute(
                """
                SELECT code, question, lat, lon, COUNT(*) AS n FROM answers a
                WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                  AND NOT EXISTS (SELECT 1 FROM answers b WHERE b.code = a.code AND b.question = a.question AND b.player = ?)
                GROUP BY code, question HAVING n < ? ORDER BY n DESC LIMIT 20
                """, (south, north, west, east, player, AGREE_MIN + 2)).fetchall()
            for code, question, lat, lon, _ in rows:
                if self.result(code, question, c) is None:
                    return self._task(code, question)
        lat = rng.uniform(south, north)
        lon = rng.uniform(west, east)
        return self._task(map_lookup.encode(lat, lon), "building")

    @staticmethod
    def _task(code: str, question: str) -> Dict[str, Any]:
        cell = map_lookup.decode(code)
        return {"code": code, "lat": round(cell["lat"], 7), "lon": round(cell["lon"], 7), "question": question,
                "prompt": PROMPTS[question], "answers": list(QUESTIONS[question])}

    # ------------------------------------------------------------------ answers

    def answer(self, player: str, code: str, question: str, answer: str) -> Dict[str, Any]:
        code = code.strip().upper()
        if question not in QUESTIONS or answer not in QUESTIONS[question]:
            raise ValueError("Unknown question or answer.")
        if not map_lookup.is_full(code) or len(code) != 11 or "0" in code:
            raise ValueError("A spot is a 10-digit Plus Code, for example 7MJC9QX2+QX.")
        cell = map_lookup.decode(code)
        with self._lock, closing(self._connect()) as c:
            c.execute("INSERT OR REPLACE INTO answers VALUES (?,?,?,?,?,?,?)",
                      (code, question, answer, player, cell["lat"], cell["lon"], time.time()))
            c.commit()
            agreed = self.result(code, question, c)
        out: Dict[str, Any] = {"saved": True, "agreed": agreed, "points": self.points(player)}
        # A building: ask about its roof next, at the same spot.
        if question == "building" and answer == "yes":
            out["next"] = self._task(code, "roof")
        return out

    @staticmethod
    def result(code: str, question: str, conn: sqlite3.Connection) -> Optional[str]:
        """The agreed answer for a spot, or None while people still disagree or too few answered."""
        rows = conn.execute("SELECT answer, COUNT(*) FROM answers WHERE code = ? AND question = ? GROUP BY answer",
                            (code, question)).fetchall()
        total = sum(n for _, n in rows)
        if total < AGREE_MIN:
            return None
        top, n = max(rows, key=lambda r: r[1])
        return top if n >= math.ceil(total * AGREE_SHARE) and top != "unsure" else None

    def points(self, player: str) -> int:
        with closing(self._connect()) as c:
            mine = c.execute("SELECT code, question, answer FROM answers WHERE player = ?", (player,)).fetchall()
            bonus = sum(2 for code, q, a in mine if self.result(code, q, c) == a)
        return len(mine) + bonus

    # ------------------------------------------------------------------ open data

    def results(self, west: float, south: float, east: float, north: float, limit: int = 5000) -> Dict[str, Any]:
        """Agreed answers in a box, as GeoJSON points."""
        feats: List[Dict[str, Any]] = []
        with closing(self._connect()) as c:
            spots = c.execute(
                "SELECT code, question, lat, lon, COUNT(*) FROM answers WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? "
                "GROUP BY code, question HAVING COUNT(*) >= ? LIMIT ?",
                (south, north, west, east, AGREE_MIN, limit)).fetchall()
            for code, q, lat, lon, n in spots:
                agreed = self.result(code, q, c)
                if agreed is not None:
                    feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                  "properties": {"plus_code": code, "question": q, "answer": agreed, "answers": n}})
        return {"type": "FeatureCollection", "features": feats,
                "licence": "ODbL 1.0, OpenAlbedo Maps contributors"}


_game: Optional[MapGame] = None
_game_lock = threading.Lock()


def get_map_game() -> MapGame:
    global _game
    if _game is None:
        with _game_lock:
            if _game is None:
                _game = MapGame()
    return _game
