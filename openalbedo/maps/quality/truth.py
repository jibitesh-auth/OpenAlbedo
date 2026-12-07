"""The answer key for the search test: well-known places and where they really are.

From Wikidata (CC0): places with a position within RADIUS_KM of each test city that have
articles in at least MIN_SITELINKS Wikipedias, so people actually look for them. Towns,
districts and other areas, and rivers and lakes, are left out: they have no single right
spot. What remains are landmarks (LANDMARK_WORDS): stations, airports, universities,
hospitals, temples, stadiums, museums, parks.

The key is saved in data/benchmark/search_truth.json and kept in the repository, so every
week is scored against the same questions. Refresh it on purpose (scripts/map_benchmark.py
--refresh-truth), never as a side effect of scoring.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from openalbedo.maps.quality.cities import CITIES, City

TRUTH_PATH = Path(__file__).resolve().parents[3] / "data" / "benchmark" / "search_truth.json"
SPARQL_URL = "https://query.wikidata.org/sparql"
USER_AGENT = "OpenAlbedoMapBenchmark/1.0 (https://github.com/jibitesh-auth/OpenAlbedo)"
RADIUS_KM = 12
MIN_SITELINKS = 5
PER_CITY = 25

# Only landmarks: they have one right spot. Matched against the English names of what
# Wikidata says the place is ("railway station", "Hindu temple", "public university").
# Towns, districts, rivers and lakes are left out: no single right spot.
LANDMARK_WORDS = (
    "station", "airport", "aerodrome", "university", "college", "school", "hospital", "temple",
    "mosque", "church", "cathedral", "basilica", "shrine", "monastery", "synagogue", "stadium",
    "arena", "museum", "gallery", "park", "garden", "zoo", "palace", "fort", "castle", "tower",
    "skyscraper", "bridge", "monument", "memorial", "mausoleum", "tomb", "square", "plaza",
    "library", "market", "mall", "theatre", "theater", "opera", "cave", "building", "hotel",
    "embassy", "parliament", "court", "headquarters", "gate", "lighthouse", "observatory",
)

_QUERY = """
SELECT ?item ?itemLabel ?coord ?links (GROUP_CONCAT(DISTINCT ?kindLabel; separator="; ") AS ?kind) WHERE {{
  SERVICE wikibase:around {{
    ?item wdt:P625 ?coord .
    bd:serviceParam wikibase:center "Point({lon} {lat})"^^geo:wktLiteral .
    bd:serviceParam wikibase:radius "{radius}" .
  }}
  ?item wikibase:sitelinks ?links .
  FILTER(?links >= {min_links})
  OPTIONAL {{ ?item wdt:P31 ?k . ?k rdfs:label ?kindLabel . FILTER(LANG(?kindLabel) = "en") }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
GROUP BY ?item ?itemLabel ?coord ?links
ORDER BY DESC(?links)
LIMIT {limit}
"""


def is_landmark(kind: str) -> bool:
    k = kind.casefold()
    return any(w in k for w in LANDMARK_WORDS)


def _point(wkt: str) -> Optional[tuple]:
    m = re.match(r"Point\(([-\d.eE]+) ([-\d.eE]+)\)", wkt or "")
    return (float(m.group(2)), float(m.group(1))) if m else None


def parse(bindings: Iterable[Dict[str, Any]], city: City, per_city: int = PER_CITY) -> List[Dict[str, Any]]:
    """Wikidata's answer to questions: name, true position, why it counts."""
    out, seen = [], set()
    for b in bindings:
        label = b.get("itemLabel", {}).get("value", "")
        qid = b.get("item", {}).get("value", "").rsplit("/", 1)[-1]
        pt = _point(b.get("coord", {}).get("value", ""))
        if not pt or not label or re.fullmatch(r"Q\d+", label) or label.casefold() == city.name.casefold():
            continue
        kind = b.get("kind", {}).get("value", "")
        if qid in seen or not is_landmark(kind):
            continue
        seen.add(qid)
        out.append({"city": city.name, "continent": city.continent, "query": label, "qid": qid,
                    "lat": round(pt[0], 6), "lon": round(pt[1], 6),
                    "kind": kind, "sitelinks": int(b.get("links", {}).get("value", 0))})
        if len(out) >= per_city:
            break
    return out


def fetch_city(city: City, session=None) -> List[Dict[str, Any]]:
    import requests

    s = session or requests.Session()
    q = _QUERY.format(lat=city.lat, lon=city.lon, radius=RADIUS_KM, min_links=MIN_SITELINKS,
                      limit=PER_CITY * 6)
    for attempt in range(4):
        try:
            r = s.get(SPARQL_URL, params={"query": q}, timeout=90,
                      headers={"Accept": "application/sparql-results+json", "User-Agent": USER_AGENT})
        except requests.RequestException:  # a dense city sometimes takes longer than one try
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(10 * (attempt + 1))
            continue
        r.raise_for_status()
        return parse(r.json()["results"]["bindings"], city)
    raise RuntimeError(f"Wikidata did not answer for {city.name}")


def refresh(cities: Iterable[City] = CITIES, path: Path = TRUTH_PATH, log=print) -> Dict[str, Any]:
    import requests

    s = requests.Session()
    questions: List[Dict[str, Any]] = []
    for city in cities:
        try:
            got = fetch_city(city, s)
        except Exception as e:  # one city must not stop the rest; the report shows it is missing
            log(f"  {city.name}: {e}")
            got = []
        log(f"  {city.name}: {len(got)} places")
        questions += got
        time.sleep(1.0)  # Wikidata asks for one query at a time
    key = {"source": "Wikidata (CC0)", "saved": time.strftime("%Y-%m-%d"), "radius_km": RADIUS_KM,
           "min_sitelinks": MIN_SITELINKS, "questions": questions}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    return key


def load(path: Path = TRUTH_PATH) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def osm_lookup(folder: Path):
    """A function (Wikidata id) -> (lat, lon) of the OpenStreetMap place linked to it, read from
    the names files in a folder (places_osm_*.db, built with the wikidata column)."""
    import sqlite3

    conns = []
    for p in sorted(folder.glob("places_osm_*.db")):
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        if any(r[1] == "wikidata" for r in c.execute("PRAGMA table_info(places)")):
            conns.append(c)

    def find(qid: str):
        for c in conns:
            row = c.execute("SELECT lat, lon FROM places WHERE wikidata = ? LIMIT 1", (qid,)).fetchone()
            if row:
                return row
        return None

    return find


def link_osm(questions: List[Dict[str, Any]], find, max_km: float = 5.0) -> int:
    """Give each question the exact spot of the OpenStreetMap place linked to the same Wikidata
    item, kept beside Wikidata's own (often rough) point. A link more than max_km from
    Wikidata's point is left out: one of the two is wrong, and we cannot tell which."""
    from openalbedo.maps.quality.search_score import distance_m

    n = 0
    for q in questions:
        q.pop("osm_lat", None)
        q.pop("osm_lon", None)
        got = find(q["qid"]) if q.get("qid") else None
        if got and distance_m(q["lat"], q["lon"], got[0], got[1]) <= max_km * 1000:
            q["osm_lat"], q["osm_lon"] = round(got[0], 6), round(got[1], 6)
            n += 1
    return n


def spot(q: Dict[str, Any]) -> tuple:
    """Where the place really is: OpenStreetMap's exact spot when linked, else Wikidata's."""
    return (q["osm_lat"], q["osm_lon"]) if "osm_lat" in q else (q["lat"], q["lon"])
