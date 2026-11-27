"""
OpenAlbedo Self-Hosted Global Locality Database (GeoNames + SQLite FTS5).

Ingests official free GeoNames dumps (`IN.zip` ~12 MB for 600k+ Indian places, or
`allCountries.zip` ~380 MB for 12M+ populated places across every country on Earth)
into a single indexed SQLite FTS5 store (`data/openalbedo_geonames.db`) for <10 ms
self-hosted search with zero external API dependencies.
"""

import io
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

DEFAULT_GEONAMES_DB = Path("data/openalbedo_geonames.db")
GEONAMES_BASE_URL = "https://download.geonames.org/export/dump"


class GeoNamesStore:
    """Thread-safe SQLite FTS5 global locality & settlement search engine."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_GEONAMES_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS geonames_places (
                    geonameid INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    asciiname TEXT NOT NULL,
                    alternatenames TEXT DEFAULT '',
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    feature_class TEXT DEFAULT '',
                    feature_code TEXT DEFAULT '',
                    country_code TEXT DEFAULT '',
                    admin1_code TEXT DEFAULT '',
                    population INTEGER DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS geonames_fts USING fts5(
                    name,
                    asciiname,
                    alternatenames,
                    content='geonames_places',
                    content_rowid='geonameid',
                    tokenize='unicode61'
                )
                """
            )
            conn.commit()

    def count_places(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM geonames_places").fetchone()
            return int(row["cnt"]) if row else 0

    def ingest_tsv_lines(self, lines_iter, batch_size: int = 10000) -> int:
        """Streams GeoNames tab-separated lines directly into SQLite + FTS5."""
        inserted = 0
        batch = []
        with self._lock, self._connect() as conn:
            for raw_line in lines_iter:
                if isinstance(raw_line, bytes):
                    line = raw_line.decode("utf-8", errors="replace")
                else:
                    line = raw_line
                if not line or line.startswith("#"):
                    continue
                parts = line.rstrip("\r\n").split("\t")
                if len(parts) < 15:
                    continue
                try:
                    gid = int(parts[0])
                    name = parts[1].strip()
                    asciiname = parts[2].strip() or name
                    altnames = parts[3][:240]  # Keep index compact & fast
                    lat = float(parts[4])
                    lon = float(parts[5])
                    fclass = parts[6]
                    fcode = parts[7]
                    cc = parts[8]
                    a1 = parts[10]
                    pop = int(parts[14]) if parts[14] else 0
                except (ValueError, IndexError):
                    continue

                # Focus on populated settlements, localities, landmarks, and institutions (P, S, A, L)
                if fclass not in {"P", "S", "A", "L", "T"}:
                    continue

                batch.append((gid, name, asciiname, altnames, lat, lon, fclass, fcode, cc, a1, pop))
                if len(batch) >= batch_size:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO geonames_places
                        (geonameid, name, asciiname, alternatenames, lat, lon, feature_class, feature_code, country_code, admin1_code, population)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        batch,
                    )
                    inserted += len(batch)
                    batch.clear()

            if batch:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO geonames_places
                    (geonameid, name, asciiname, alternatenames, lat, lon, feature_class, feature_code, country_code, admin1_code, population)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch,
                )
                inserted += len(batch)

            conn.execute("INSERT INTO geonames_fts(geonames_fts) VALUES('rebuild')")
            conn.commit()
        return inserted

    def ingest_country_dump(self, country_code: str = "IN") -> Dict[str, Any]:
        """Downloads and ingests a GeoNames country dump (e.g. 'IN' or 'allCountries') into SQLite FTS5."""
        t0 = time.time()
        cc = country_code.strip()
        filename = "allCountries" if cc.lower() == "allcountries" else cc.upper()
        url = f"{GEONAMES_BASE_URL}/{filename}.zip"

        tmp_zip = self.db_path.parent / f".tmp_{filename}.zip"
        try:
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp_zip, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        f.write(chunk)

            with zipfile.ZipFile(tmp_zip, "r") as zf:
                txt_name = f"{filename}.txt"
                if txt_name not in zf.namelist():
                    txt_name = zf.namelist()[0]
                with zf.open(txt_name, "r") as member:
                    count = self.ingest_tsv_lines(member)
        finally:
            if tmp_zip.exists():
                tmp_zip.unlink(missing_ok=True)

        return {
            "source": url,
            "indexed_places": count,
            "total_places_in_db": self.count_places(),
            "elapsed_seconds": round(time.time() - t0, 2),
        }

    def search_localities(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """Sub-10 ms FTS5 prefix & multi-token locality search from OpenAlbedo's own database."""
        import re
        tokens = [t for t in re.findall(r"[a-zA-Z0-9]+", (query or "").strip()) if len(t) >= 2]
        if not tokens:
            return []

        fts_expr = " AND ".join(f"{t}*" for t in tokens[:5])
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT p.geonameid, p.name, p.asciiname, p.lat, p.lon, p.country_code, p.feature_code, p.population
                    FROM geonames_fts f
                    JOIN geonames_places p ON p.geonameid = f.rowid
                    WHERE geonames_fts MATCH ?
                    ORDER BY p.population DESC, bm25(geonames_fts)
                    LIMIT ?
                    """,
                    (fts_expr, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                return []

        return [
            {
                "geonameid": int(r["geonameid"]),
                "display_name": f"{r['name']}, {r['country_code']} · OpenAlbedo Atlas",
                "name": r["name"],
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "country": r["country_code"],
                "population": int(r["population"]),
                "feature_code": r["feature_code"],
            }
            for r in rows
        ]
