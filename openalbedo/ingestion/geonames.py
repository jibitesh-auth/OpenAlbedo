"""
OpenAlbedo Self-Hosted Global Locality Database (GeoNames + SQLite FTS5).

Ingests official free GeoNames dumps (`IN.zip` ~12 MB for 600k+ Indian places, or
`allCountries.zip` ~380 MB for 12M+ populated places across every country on Earth)
into a single indexed SQLite FTS5 store (`data/openalbedo_geonames.db`) for <10 ms
self-hosted search with zero external API dependencies.
"""

from contextlib import closing
import gzip
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)
_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GEONAMES_DB = _REPO_ROOT / "data" / "openalbedo_geonames.db"
GEONAMES_BASE_URL = "https://download.geonames.org/export/dump"


def _http_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(total=4, backoff_factor=1.0, status_forcelist=[429, 500, 502, 503, 504])
    sess.mount("https://", HTTPAdapter(max_retries=retry))
    return sess


_COUNTRY_NAMES: Optional[Dict[str, str]] = None


def _country_names() -> Dict[str, str]:
    """ISO code to English country name, from GeoNames countryInfo.txt (CC BY 4.0)."""
    global _COUNTRY_NAMES
    if _COUNTRY_NAMES is None:
        import json
        try:
            _COUNTRY_NAMES = json.loads((Path(__file__).with_name("country_names.json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _COUNTRY_NAMES = {}
    return _COUNTRY_NAMES

class GeoNamesStore:
    """Thread-safe SQLite FTS5 global locality & settlement search engine."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_GEONAMES_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema(self.db_path)

    def _connect(self, target_path: Optional[Path] = None) -> sqlite3.Connection:
        p = target_path or self.db_path
        conn = sqlite3.connect(str(p), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def _init_schema(self, target_path: Optional[Path] = None) -> None:
        with self._lock, closing(self._connect(target_path)) as conn:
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
                    population INTEGER DEFAULT 0,
                    admin2_code TEXT DEFAULT ''
                )
                """
            )
            # Databases built before districts were kept get the column, empty until rebuilt.
            cols = {r[1] for r in conn.execute("PRAGMA table_info(geonames_places)")}
            if "admin2_code" not in cols:
                conn.execute("ALTER TABLE geonames_places ADD COLUMN admin2_code TEXT DEFAULT ''")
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
        try:
            with closing(self._connect()) as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM geonames_places").fetchone()
                return int(row["cnt"]) if row else 0
        except sqlite3.Error as exc:
            logger.warning("GeoNames count failed: %s", exc)
            return 0

    def has_world_cities(self) -> bool:
        try:
            with closing(self._connect()) as conn:
                return conn.execute("SELECT 1 FROM geonames_places WHERE country_code != 'IN' LIMIT 1").fetchone() is not None
        except sqlite3.Error:
            return False

    def ingest_tsv_lines(self, lines_iter, batch_size: int = 10000, target_path: Optional[Path] = None,
                         alt_chars: int = 240) -> int:
        """Streams GeoNames tab-separated lines into SQLite + FTS5 using bulk staging without blocking live searches."""
        inserted = 0
        batch = []
        dest = target_path or self.db_path
        with closing(self._connect(dest)) as conn:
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
                    altnames = parts[3][:alt_chars]
                    lat = float(parts[4])
                    lon = float(parts[5])
                    fclass = parts[6]
                    fcode = parts[7]
                    cc = parts[8]
                    a1 = parts[10]
                    a2 = parts[11]
                    pop = int(parts[14]) if parts[14] else 0
                except (ValueError, IndexError):
                    continue

                if fclass not in {"P", "S", "A", "L", "T"}:
                    continue

                batch.append((gid, name, asciiname, altnames, lat, lon, fclass, fcode, cc, a1, pop, a2))
                if len(batch) >= batch_size:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO geonames_places
                        (geonameid, name, asciiname, alternatenames, lat, lon, feature_class, feature_code, country_code, admin1_code, population, admin2_code)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        batch,
                    )
                    inserted += len(batch)
                    batch.clear()

            if batch:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO geonames_places
                    (geonameid, name, asciiname, alternatenames, lat, lon, feature_class, feature_code, country_code, admin1_code, population, admin2_code)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch,
                )
                inserted += len(batch)

            conn.execute("INSERT INTO geonames_fts(geonames_fts) VALUES('rebuild')")
            conn.commit()
        return inserted

    def add_world_cities(self, dump: str = "cities15000") -> Dict[str, Any]:
        """Adds every town and city in the world above 15,000 people (GeoNames, about 33,000
        places) to the existing database, without removing what is there. Alternate names are
        kept in full, so a city can be found in its own script (भुवनेश्वर, 東京, القاهرة)."""
        if dump not in {"cities500", "cities1000", "cities5000", "cities15000"}:
            raise ValueError("Use one of cities500, cities1000, cities5000, cities15000.")
        import shutil
        t0 = time.time()
        url = f"{GEONAMES_BASE_URL}/{dump}.zip"
        tmp_zip = self.db_path.parent / f".tmp_{dump}.zip"
        tmp_db = self.db_path.parent / f".tmp_merge_{self.db_path.name}"
        try:
            with _http_session().get(url, stream=True, timeout=(15, 120)) as r:
                r.raise_for_status()
                with open(tmp_zip, "wb") as fh:
                    for chunk in r.iter_content(chunk_size=131072):
                        fh.write(chunk)
            if self.db_path.exists():
                shutil.copyfile(self.db_path, tmp_db)
            else:
                self._init_schema(tmp_db)
            with zipfile.ZipFile(tmp_zip, "r") as zf, zf.open(f"{dump}.txt", "r") as member:
                count = self.ingest_tsv_lines(member, target_path=tmp_db, alt_chars=4000)
            if count <= 0:
                raise ValueError(f"No places read from {url}")
            with self._lock:
                os.replace(tmp_db, self.db_path)
        finally:
            tmp_zip.unlink(missing_ok=True)
            tmp_db.unlink(missing_ok=True)
        return {"source": url, "indexed_places": count, "total_places_in_db": self.count_places(),
                "elapsed_seconds": round(time.time() - t0, 2)}

    def ingest_country_dump(self, country_code: str = "IN") -> Dict[str, Any]:
        """Downloads and ingests a GeoNames country dump atomically via a temporary DB."""
        t0 = time.time()
        cc = str(country_code).strip()
        if cc.lower() == "allcountries":
            filename = "allCountries"
        elif re.fullmatch(r"[A-Za-z]{2,3}", cc):
            filename = cc.upper()
        else:
            raise ValueError(
                f"Invalid GeoNames country code {country_code!r}; expected a 2-3 letter code or 'allCountries'."
            )
        url = f"{GEONAMES_BASE_URL}/{filename}.zip"

        tmp_zip = self.db_path.parent / f".tmp_{filename}.zip"
        tmp_db = self.db_path.parent / f".tmp_{self.db_path.name}"
        try:
            sess = _http_session()
            with sess.get(url, stream=True, timeout=(15, 120)) as r:
                r.raise_for_status()
                expected_len = int(r.headers.get("Content-Length") or 0)
                with open(tmp_zip, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
                if expected_len > 0 and tmp_zip.stat().st_size != expected_len:
                    raise IOError(f"Incomplete GeoNames download: got {tmp_zip.stat().st_size} vs {expected_len} bytes.")

            if tmp_db.exists():
                tmp_db.unlink()
            self._init_schema(tmp_db)
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                txt_name = f"{filename}.txt"
                if txt_name not in zf.namelist():
                    txt_name = zf.namelist()[0]
                with zf.open(txt_name, "r") as member:
                    count = self.ingest_tsv_lines(member, target_path=tmp_db)
            if count <= 0:
                raise ValueError(f"GeoNames ingestion yielded 0 records from {url}")
            with self._lock:
                os.replace(tmp_db, self.db_path)
        finally:
            tmp_zip.unlink(missing_ok=True)
            tmp_db.unlink(missing_ok=True)

        return {
            "source": url,
            "indexed_places": count,
            "total_places_in_db": self.count_places(),
            "elapsed_seconds": round(time.time() - t0, 2),
        }

    def hydrate_from_huggingface(self, repo_id: str, token: str = "") -> bool:
        """Downloads compressed openalbedo_geonames.db.gz from HF Dataset atomically if local DB is empty."""
        if not repo_id or self.count_places() > 0:
            return self.count_places() > 0
        url = f"https://huggingface.co/datasets/{repo_id}/resolve/main/openalbedo_geonames.db.gz"
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        tmp_gz = self.db_path.parent / f".tmp_{self.db_path.name}.gz"
        tmp_db = self.db_path.parent / f".tmp_{self.db_path.name}"
        try:
            sess = _http_session()
            with sess.get(url, headers=headers, stream=True, timeout=(15, 120)) as r:
                if r.status_code != 200:
                    return False
                with open(tmp_gz, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
            with gzip.open(tmp_gz, "rb") as gz_in, open(tmp_db, "wb") as out_f:
                shutil.copyfileobj(gz_in, out_f)
            with self._lock:
                os.replace(tmp_db, self.db_path)
            logger.info("Hydrated GeoNames DB from Hugging Face (%s): %d places", repo_id, self.count_places())
            return True
        except Exception as exc:
            logger.warning("GeoNames HF hydration skipped/failed: %s", exc)
            return False
        finally:
            tmp_gz.unlink(missing_ok=True)
            tmp_db.unlink(missing_ok=True)

    def locate(self, lat: float, lon: float) -> Dict[str, Any]:
        """The places a point is in: nearest village or neighbourhood, the town or city it belongs
        to, the district, the state and the country. Missing parts are left out."""
        import math

        def km(r) -> float:
            return math.hypot((r["lon"] - lon) * 111.32 * math.cos(math.radians(lat)), (r["lat"] - lat) * 110.57)

        cols = "name, lat, lon, feature_code, country_code, admin1_code, admin2_code, population"
        try:
            with closing(self._connect()) as conn:
                near = conn.execute(
                    f"SELECT {cols} FROM geonames_places WHERE feature_class = 'P' AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                    (lat - 0.3, lat + 0.3, lon - 0.3, lon + 0.3)).fetchall()
                if not near:
                    return {}
                near = sorted(near, key=km)
                local = near[0]
                # The town: the biggest place close enough to be the one people name.
                towns = [r for r in near if r["population"] >= 10000 and km(r) <= 8 + 10 * math.log10(max(r["population"], 1) / 10000 + 1)]
                town = max(towns, key=lambda r: r["population"]) if towns else None
                state = conn.execute(
                    "SELECT name FROM geonames_places WHERE feature_code = 'ADM1' AND country_code = ? AND admin1_code = ? LIMIT 1",
                    ((town or local)["country_code"], (town or local)["admin1_code"])).fetchone()
                # The district of the nearest place (GeoNames admin2), when the data has it.
                district = None
                if local["admin2_code"]:
                    district = conn.execute(
                        "SELECT name FROM geonames_places WHERE feature_code = 'ADM2' AND country_code = ? "
                        "AND admin1_code = ? AND admin2_code = ? LIMIT 1",
                        (local["country_code"], local["admin1_code"], local["admin2_code"])).fetchone()
        except sqlite3.Error as exc:
            logger.debug("GeoNames locate failed: %s", exc)
            return {}
        cc = (town or local)["country_code"]
        out: Dict[str, Any] = {"country_code": cc, "country": _country_names().get(cc, cc) or None}
        if state:
            out["state"] = re.sub(r"^(State|Province|Region|Republic) of ", "", state["name"])
        if district:
            out["district"] = re.sub(r"\s+(District|Zila|Zilla)$", "", district["name"])
        if km(local) <= 5 and (town is None or local["name"] != town["name"]):
            out["locality"] = {"name": local["name"], "lat": local["lat"], "lon": local["lon"]}
        if town is not None:
            out["city"] = {"name": town["name"], "lat": town["lat"], "lon": town["lon"]}
        return out

    def search_localities(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """Sub-10 ms Unicode-safe FTS5 prefix & multi-token locality search."""
        safe_limit = max(1, min(50, int(limit)))
        tokens = [t.replace('"', '') for t in re.findall(r"[^\W_]+", (query or "").strip(), flags=re.UNICODE) if len(t) >= 2]
        if not tokens:
            return []

        fts_expr = " AND ".join(f'"{t}"*' for t in tokens[:5])
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    """
                    SELECT p.geonameid, p.name, p.asciiname, p.lat, p.lon, p.country_code, p.feature_code, p.population
                    FROM geonames_fts f
                    JOIN geonames_places p ON p.geonameid = f.rowid
                    WHERE geonames_fts MATCH ?
                    ORDER BY p.population DESC, bm25(geonames_fts)
                    LIMIT ?
                    """,
                    (fts_expr, safe_limit),
                ).fetchall()
        except sqlite3.OperationalError as exc:
            logger.debug("GeoNames FTS query error for %r: %s", query, exc)
            return []

        names = _country_names()
        return [
            {
                "geonameid": int(r["geonameid"]),
                "display_name": f"{r['name']}, {names.get(r['country_code'], r['country_code'])}",
                "name": r["name"],
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "country": names.get(r["country_code"], r["country_code"]),
                "country_code": r["country_code"],
                "population": int(r["population"]),
                "feature_code": r["feature_code"],
            }
            for r in rows
        ]
