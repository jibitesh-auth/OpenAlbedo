"""A local index of named places (shops, colleges, clinics, hotels...) for instant search.

Built from Overture Maps places (CDLA Permissive 2.0, from Meta, Microsoft and others), which
lists many more local businesses than OpenStreetMap does in India. One SQLite file per area,
full-text searched in a few milliseconds, so search does not wait on an outside service for
places we already know.

    python scripts/build_places_index.py --name odisha --bbox 81.3 17.7 87.6 22.7

The rest of the world is published on our Hugging Face dataset in 10-degree squares
(places/places_n20e080.db.gz). A square is downloaded the first time someone searches
inside it, in the background, so a server only keeps the parts of the world people use.
"""
from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

PLACES_DIR = Path(os.environ.get("OPENALBEDO_PLACES_DIR") or Path(__file__).resolve().parents[2] / "data" / "places")
CREDIT = "Overture Maps Foundation (CDLA Permissive 2.0)"
CELL_DEG = 10
MAX_NAME_REGIONS = 4  # names files read around one point: its region and border neighbours
HF_REPO = os.environ.get("OPENALBEDO_HF_DATASET_REPO", os.environ.get("HF_DATASET_REPO", "openalbedo/openalbedo-world-map")).strip()


def cell_name(lat: float, lon: float) -> str:
    """The 10-degree square holding a point: 20.3 N, 85.8 E -> 'n20e080'."""
    la = int(math.floor(lat / CELL_DEG) * CELL_DEG)
    lo = int(math.floor(lon / CELL_DEG) * CELL_DEG)
    return f"{'n' if la >= 0 else 's'}{abs(la):02d}{'e' if lo >= 0 else 'w'}{abs(lo):03d}"


def _download_from_hub() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("OPENALBEDO_PLACES_FROM_HF", "1") == "0":
        return False
    return bool(HF_REPO)

# Overture basic categories to the kinds our search ranking already understands.
_KIND = {
    "college_university": "amenity=university", "school": "amenity=school", "hospital": "amenity=hospital",
    "clinic": "amenity=clinic", "religious_organization": "amenity=place_of_worship",
    "hindu_temple": "amenity=place_of_worship", "mosque": "amenity=place_of_worship", "church": "amenity=place_of_worship",
    "park": "leisure=park", "airport": "aeroway=aerodrome", "train_station": "railway=station",
    "museum": "tourism=museum", "landmark_and_historical_building": "historic=monument", "stadium_arena": "leisure=stadium",
}


def fold(text: str) -> str:
    """Lower case, accents removed, punctuation to spaces."""
    t = "".join(c for c in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^\w]+", " ", t).strip()


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.execute("PRAGMA query_only = 0")
    return conn


def create(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = _connect(path)
    conn.executescript(
        """
        CREATE TABLE places (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, category TEXT, address TEXT,
                             lat REAL, lon REAL, confidence REAL, phone TEXT, website TEXT);
        CREATE VIRTUAL TABLE places_fts USING fts5(folded, content='', tokenize='unicode61');
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        -- "What is near here?" reads a small box of places, by kind or of any kind.
        CREATE INDEX places_lat ON places (lat, lon);
        CREATE INDEX places_cat ON places (category, lat);
        """
    )
    return conn


def add_rows(conn: sqlite3.Connection, rows: Iterable[Tuple]) -> int:
    """rows: (name, category, address, lat, lon, confidence), optionally followed by phone and website."""
    n = 0
    cur = conn.cursor()
    for name, cat, addr, lat, lon, conf, *contact in rows:
        if not name:
            continue
        phone, website = (list(contact) + [None, None])[:2]
        cur.execute("INSERT INTO places (name, kind, category, address, lat, lon, confidence, phone, website) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (name, _KIND.get(cat or "", f"shop={cat}" if cat else ""), cat, addr, lat, lon, conf, phone, website))
        cur.execute("INSERT INTO places_fts (rowid, folded) VALUES (?, ?)", (cur.lastrowid, fold(f"{name} {addr or ''}")))
        n += 1
    return n


def _has_location_index(path: Path) -> bool:
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return c.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='places_lat'").fetchone() is not None
        finally:
            c.close()
    except sqlite3.Error:
        return True  # unreadable: leave it alone


def add_location_index(paths: Iterable[Path]) -> None:
    """Adds the indexes "what is near here?" needs to files built before they existed. Runs once per file."""
    for path in paths:
        try:
            c = sqlite3.connect(str(path), timeout=60)
            try:
                c.execute("CREATE INDEX IF NOT EXISTS places_lat ON places (lat, lon)")
                c.execute("CREATE INDEX IF NOT EXISTS places_cat ON places (category, lat)")
                c.commit()
            finally:
                c.close()
            logger.info("Places %s: location index added", path.name)
        except sqlite3.Error as exc:
            logger.warning("Places %s: location index not added: %s", path.name, exc)


class PlacesIndex:
    """Every places_*.db file in data/places, searched together."""

    def __init__(self, directory: Path = PLACES_DIR):
        self.directory = directory
        self._lock = threading.Lock()
        self._dbs: Optional[List[Tuple[sqlite3.Connection, Tuple[float, float, float, float]]]] = None
        self._tried: set = set()
        self._inflight: Dict[str, threading.Event] = {}
        self._paths: set = set()  # files open for search, by path
        self._contact: Dict[int, bool] = {}   # files built before phone and website were kept

    def _open(self):
        if self._dbs is not None:
            return self._dbs
        with self._lock:
            if self._dbs is None:
                dbs = []
                for p in sorted(self.directory.glob("places_*.db")):
                    if p.name.endswith(".tmp.db"):
                        continue  # still being built
                    try:
                        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, check_same_thread=False)
                        b = c.execute("SELECT value FROM meta WHERE key='bbox'").fetchone()
                        bbox = tuple(float(x) for x in b[0].split(",")) if b else (-180, -90, 180, 90)
                        dbs.append((c, bbox))
                        self._paths.add(str(p))
                    except sqlite3.Error as exc:
                        logger.warning("Places index %s skipped: %s", p.name, exc)
                self._dbs = dbs
                missing = [p for p in sorted(self.directory.glob("places_*.db"))
                           if not p.name.endswith(".tmp.db") and not _has_location_index(p)]
                if missing and not os.environ.get("PYTEST_CURRENT_TEST"):
                    threading.Thread(target=add_location_index, args=(missing,), name="places-index", daemon=True).start()
        return self._dbs

    def _ensure_cell(self, lat: float, lon: float) -> None:
        """Start downloading the square around a search if no local file covers it."""
        if not _download_from_hub() or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return
        # Its own square's file, not any file whose box reaches here: the India file's box
        # holds Dhaka, Kathmandu and Colombo, and used to keep their squares from loading.
        name = cell_name(lat, lon)
        if (self.directory / f"places_{name}.db").exists():
            return
        with self._lock:
            if name in self._tried:
                return
            self._tried.add(name)
        threading.Thread(target=self._fetch_cell, args=(name,), name=f"places-{name}", daemon=True).start()

    def _ensure_names(self, lat: float, lon: float) -> None:
        """Start downloading the OpenStreetMap names of the region around a search
        (openalbedo-names-<region>.db.gz), once per region, if this server does not have them."""
        if not _download_from_hub() or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return
        try:
            from openalbedo.engine import world_map
            hits = world_map.regions_at(world_map.get_manifest(), lon, lat)
        except Exception:
            return
        # Every region whose box holds the point: boxes overlap at borders (Hanoi lies in
        # Yunnan's box as well as Vietnam's), and the wrong one alone would miss the place.
        for region in hits[:MAX_NAME_REGIONS]:
            local, url = self._names_target(region["id"])
            if (self.directory / f"places_{local}.db").exists():
                continue
            with self._lock:
                if local in self._tried:
                    continue
                self._tried.add(local)
            threading.Thread(target=self._fetch_cell, args=(local, url), name=f"places-{local}", daemon=True).start()

    @staticmethod
    def _names_target(region_id: str) -> Tuple[str, str]:
        from openalbedo.engine import world_map

        remote = world_map.names_file_for(region_id)                          # openalbedo-names-<slug>.db.gz
        local = f"osm_{remote[len(world_map.NAMES_PREFIX):-len('.db.gz')]}"  # places_osm_<slug>.db
        return local, f"https://huggingface.co/datasets/{HF_REPO}/resolve/main/{remote}"

    def prepare(self, lat: float, lon: float) -> None:
        """Download, and wait for, everything search reads around a point: its 10-degree square
        and the OpenStreetMap names of its regions. For warming a server and for the map
        benchmark's warm run; searches themselves never wait for a download."""
        if not _download_from_hub():
            return
        name = cell_name(lat, lon)
        if not (self.directory / f"places_{name}.db").exists():
            self._fetch_cell(name)
        try:
            from openalbedo.engine import world_map

            hits = world_map.regions_at(world_map.get_manifest(), lon, lat)
        except Exception:
            hits = []
        for region in hits[:MAX_NAME_REGIONS]:
            local, url = self._names_target(region["id"])
            if not (self.directory / f"places_{local}.db").exists():
                self._fetch_cell(local, url)

    def _fetch_cell(self, name: str, url: Optional[str] = None) -> None:
        """Download one file and add it to search. Once per file at a time in this process: a
        second caller waits for the first. Temporary files are this process's own, so two
        servers sharing a folder never write the same file; the first to finish wins."""
        with self._lock:
            running = self._inflight.get(name)
            if running is None:
                self._inflight[name] = done = threading.Event()
        if running is not None:
            running.wait(900)
            return
        try:
            self._download(name, url)
        finally:
            with self._lock:
                self._inflight.pop(name, None)
            done.set()

    def _download(self, name: str, url: Optional[str]) -> None:
        import gzip
        import shutil

        import requests

        url = url or f"https://huggingface.co/datasets/{HF_REPO}/resolve/main/places/places_{name}.db.gz"
        final = self.directory / f"places_{name}.db"
        mine = f"{os.getpid()}-{threading.get_ident()}"
        gz = self.directory / f"places_{name}.{mine}.gz.part"
        tmp = self.directory / f"places_{name}.{mine}.db.part"
        try:
            if not final.exists():
                self.directory.mkdir(parents=True, exist_ok=True)
                with requests.get(url, stream=True, timeout=(15, 300)) as r:
                    if r.status_code == 404:
                        return  # no places there (open sea), or not published yet
                    r.raise_for_status()
                    with open(gz, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                with gzip.open(gz, "rb") as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    tmp.replace(final)
                except OSError:
                    if not final.exists():  # not another process finishing first: a real failure
                        raise
            current = list(self._open())  # outside the lock: _open takes it on first use
            if str(final) in self._paths:
                return  # already open for search (it was here when this process started)
            c = sqlite3.connect(f"file:{final}?mode=ro", uri=True, check_same_thread=False)
            b = c.execute("SELECT value FROM meta WHERE key='bbox'").fetchone()
            bbox = tuple(float(x) for x in b[0].split(","))
            with self._lock:
                self._dbs = (self._dbs if self._dbs is not None else current) + [(c, bbox)]
                self._paths.add(str(final))
            logger.info("Places for %s ready (%.0f MB)", name, final.stat().st_size / 1e6)
        except Exception as exc:  # search simply goes on without it
            logger.warning("Places for %s not downloaded: %s", name, exc)
            with self._lock:
                self._tried.discard(name)  # try again on a later search
        finally:
            for part in (gz, tmp):
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass

    def count(self) -> int:
        return sum(c.execute("SELECT COUNT(*) FROM places").fetchone()[0] for c, _ in self._open())

    def near(self, lat: float, lon: float, radius_km: float, categories: Optional[Iterable[str]] = None,
             min_confidence: float = 0.0) -> List[Tuple]:
        """Places in a box around a point: (name, category, address, lat, lon, confidence, phone, website)."""
        self._ensure_cell(lat, lon)
        dlat = radius_km / 111.0
        dlon = radius_km / max(1e-6, 111.0 * math.cos(math.radians(lat)))
        sql = ("SELECT name, category, address, lat, lon, confidence, {contact} FROM places "
               "WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? AND COALESCE(confidence, 0) >= ?")
        args: List[Any] = [lat - dlat, lat + dlat, lon - dlon, lon + dlon, min_confidence]
        cats = list(categories or [])
        if cats:
            sql += f" AND category IN ({','.join('?' * len(cats))})"
            args += cats
        out, seen = [], set()
        for conn, (x0, y0, x1, y1) in self._open():
            if lon + dlon < x0 or lon - dlon > x1 or lat + dlat < y0 or lat - dlat > y1:
                continue
            try:
                if id(conn) not in self._contact:
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(places)")}
                    self._contact[id(conn)] = {"phone", "website"} <= cols
                contact = "phone, website" if self._contact[id(conn)] else "NULL, NULL"
                rows = conn.execute(sql.format(contact=contact) + " LIMIT 5000", args).fetchall()
            except sqlite3.Error:
                continue
            for r in rows:
                key = (fold(r[0]), round(r[3], 4), round(r[4], 4))  # the same place in two files
                if r[0] and key not in seen:
                    seen.add(key)
                    out.append(tuple(r))
        return out

    def search(self, q: str, limit: int = 8, lat: Optional[float] = None, lon: Optional[float] = None) -> List[Dict[str, Any]]:
        words = fold(q).split()
        if not words:
            return []
        # Every word must match; the last one may be half typed.
        match = " ".join(f'"{w}"' for w in words[:-1]) + (" " if len(words) > 1 else "") + f'"{words[-1]}"*'
        sql = ("SELECT p.name, p.kind, p.category, p.address, p.lat, p.lon, p.confidence, {alt} FROM places_fts f "
               "JOIN places p ON p.id = f.rowid WHERE places_fts MATCH ?")
        # A common name ("Apollo Pharmacy") matches thousands of places across India. Look
        # close by first and widen only when too little is found nearby.
        if lat is not None and lon is not None:
            self._ensure_cell(lat, lon)
            self._ensure_names(lat, lon)
        windows = [0.5, 3.0, None] if lat is not None and lon is not None else [None]
        out: List[Dict[str, Any]] = []
        seen: set = set()
        for w in windows:
            for conn, (x0, y0, x1, y1) in self._open():
                if w is not None and (lon + w < x0 or lon - w > x1 or lat + w < y0 or lat - w > y1):
                    continue
                try:
                    # OpenStreetMap names files keep other names ("ITER" for the institute).
                    q_sql = sql.format(alt="p.alt" if self._has_alt(conn) else "NULL")
                    if w is None:
                        rows = conn.execute(q_sql + " LIMIT 200", (match,)).fetchall()
                    else:
                        rows = conn.execute(q_sql + " AND p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ? LIMIT 500",
                                            (match, lat - w, lat + w, lon - w, lon + w)).fetchall()
                except sqlite3.Error:
                    continue
                for name, kind, cat, addr, plat, plon, conf, alt in rows:
                    key = (fold(name), round(plat, 3), round(plon, 3))  # the same place in two files
                    if key in seen:
                        continue
                    seen.add(key)
                    km = 0.0
                    if lat is not None and lon is not None:
                        km = math.hypot((plon - lon) * 111 * math.cos(math.radians(lat)), (plat - lat) * 111)
                    h = {"name": name, "display_name": f"{name}, {addr}" if addr else name, "lat": plat,
                         "lon": plon, "kind": kind, "category": cat, "confidence": conf,
                         "source": "openstreetmap" if alt is not None else "overture",
                         "_km": km}
                    if alt:
                        h["alt_names"] = [a for a in alt.split(";") if a]
                    out.append(h)
            if sum(1 for h in out if min(self._name_tier(n, words) for n in [h["name"], *h.get("alt_names", [])]) < 2) >= limit:
                break
        # Places whose own name matches come before places that only have the words in their
        # address ("KIIT University" before a salon "near KIIT Road"), then the nearest first.
        out.sort(key=lambda h: (min(self._name_tier(n, words) for n in [h["name"], *h.get("alt_names", [])]),
                                h["_km"], -(h["confidence"] or 0)))
        for h in out:
            h.pop("_km", None)
        return out[:limit]

    def _has_alt(self, conn: sqlite3.Connection) -> bool:
        key = ("alt", id(conn))
        if key not in self._contact:
            self._contact[key] = "alt" in {r[1] for r in conn.execute("PRAGMA table_info(places)")}
        return self._contact[key]

    @staticmethod
    def _name_tier(name: str, words: List[str]) -> int:
        """0: the name starts with what was typed; 1: every word typed starts a word of the
        name; 2: the words are only in the address."""
        n = fold(name)
        if n.startswith(" ".join(words)):
            return 0
        name_words = n.replace(",", " ").replace("-", " ").split()
        if all(any(nw.startswith(w) for nw in name_words) for w in words):
            return 1
        return 2


_index: Optional[PlacesIndex] = None


def get_places_index() -> PlacesIndex:
    global _index
    if _index is None:
        _index = PlacesIndex()
    return _index
