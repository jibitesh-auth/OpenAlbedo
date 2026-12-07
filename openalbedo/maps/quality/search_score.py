"""Score search against the answer key (truth.py).

Each question is searched by name, as a person in the city centre would, through the same
function the map's search box calls. The city's place files are loaded first (warm): this
measures our data and ranking, not how long a fresh server takes to download them. The
outside search service (Photon) is switched off: this measures our own data, which is what
we can improve.

    right first   the first answer is within HIT_M of the true spot
    in top five   one of the first five is
    error         how far the first answer is from the true spot
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Any, Callable, Dict, List, Optional

HIT_M = 1000.0  # a campus or an airport is about this big; a wrong place is usually much further
TOP = 5


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * math.asin(min(1.0, math.sqrt(a)))


def map_search() -> Callable[[str, float, float], List[Dict[str, Any]]]:
    """The map's own search, without the outside service, as a function (query, lat, lon).
    Its .prepare(lat, lon) loads the place files around a point and waits."""
    import importlib

    app = importlib.import_module("openalbedo.api.app")
    app._PHOTON_DOWN_UNTIL = float("inf")

    def search(q: str, lat: float, lon: float) -> List[Dict[str, Any]]:
        with app._RESPONSE_CACHE_LOCK:
            app._RESPONSE_CACHE.clear()
        return app._suggest(q, TOP, lat, lon, False, budget_s=1.2).get("suggestions") or []

    search.prepare = lambda lat, lon: app.get_places_index().prepare(lat, lon)  # type: ignore[attr-defined]
    return search


def score_one(q: Dict[str, Any], answers: List[Dict[str, Any]], ms: float) -> Dict[str, Any]:
    from openalbedo.maps.quality.truth import spot

    t_lat, t_lon = spot(q)
    errs = []
    for a in answers[:TOP]:
        try:
            errs.append(distance_m(t_lat, t_lon, float(a["lat"]), float(a["lon"])))
        except (KeyError, TypeError, ValueError):
            errs.append(float("inf"))
    first = errs[0] if errs else float("inf")
    return {"city": q["city"], "continent": q["continent"], "query": q["query"], "qid": q.get("qid"),
            "first": answers[0].get("name") if answers else None,
            "error_m": None if math.isinf(first) else round(first),
            "right_first": first <= HIT_M, "in_top": any(e <= HIT_M for e in errs), "ms": round(ms),
            "spot": "openstreetmap" if "osm_lat" in q else "wikidata"}


def run(questions: List[Dict[str, Any]], city_centre: Dict[str, tuple],
        search: Optional[Callable] = None, log=print) -> List[Dict[str, Any]]:
    search = search or map_search()
    out = []
    ready = set()
    for i, q in enumerate(questions):
        lat, lon = city_centre[q["city"]]
        if q["city"] not in ready and hasattr(search, "prepare"):
            ready.add(q["city"])
            t = time.perf_counter()
            search.prepare(lat, lon)
            log(f"  {q['city']}: place files ready in {time.perf_counter() - t:.0f} s")
        t = time.perf_counter()
        try:
            answers = search(q["query"], lat, lon)
        except Exception as e:  # counted as a miss, and said why
            log(f"  {q['city']} / {q['query']}: {e}")
            answers = []
        out.append(score_one(q, answers, (time.perf_counter() - t) * 1000))
        if (i + 1) % 100 == 0:
            log(f"  {i + 1}/{len(questions)} searched")
    return out


def summarise(rows: List[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    """Per city or per continent: share right first, share in top five, median error, median time."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r[key], []).append(r)
    out = {}
    for name, rs in groups.items():
        errs = [r["error_m"] for r in rs if r["error_m"] is not None]
        out[name] = {"questions": len(rs),
                     "right_first": round(sum(r["right_first"] for r in rs) / len(rs), 3),
                     "in_top": round(sum(r["in_top"] for r in rs) / len(rs), 3),
                     "median_error_m": round(statistics.median(errs)) if errs else None,
                     "median_ms": round(statistics.median(r["ms"] for r in rs))}
    return out
