"""Directions, tested the same way everywhere: 200 trips between real towns on every continent.

Each trip is worked out by the browser router itself (openalbedo-routing.js, run by Node.js through
route_runner.js) from the road files on the dataset, as the maps page does it: only the region files
along the way, read by range requests, starting with nothing saved. Scored per trip:

  found      a route came back
  ratio      route length / straight-line distance (about 1.2 to 1.5 on a good road network; far
             above that means a detour, or a missing road on the map)
  seconds    time from asking to having the route, downloads included
  MB         how much of the road files was read

The trips are fixed (data/benchmark/route_pairs.json) so that weeks compare. They were made once from
GeoNames towns of 15,000 people or more by make_pairs(): for each test city of cities.py, a trip
across town, one to the next city, one long trip in the same country, one across a border where a
road crosses it, and walks of 2 to 6 km to fill up to 200. A trip whose end has no road file yet
counts as not found, and is shown apart: that is coverage, not the router.
"""
from __future__ import annotations

import json
import math
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from openalbedo.maps.quality import cities

ROOT = Path(__file__).resolve().parents[3]
PAIRS_PATH = ROOT / "data" / "benchmark" / "route_pairs.json"
ROUTER_JS = ROOT / "openalbedo" / "web" / "static" / "js" / "openalbedo-routing.js"
RUNNER_JS = Path(__file__).resolve().with_name("route_runner.js")
TIMEOUT_S = 180
NO_FILE = "No road file covers one of the ends."

# (kind, nearest km, farthest km, same country, mode), most important first: past the total, trips of
# the last kind are left out first.
KINDS = [("across town", 8, 30, True, "car"), ("next city", 40, 150, True, "car"), ("long trip", 150, 600, True, "car"),
         ("across a border", 30, 400, False, "car"), ("on foot", 2, 6, True, "foot")]
# Countries with no road to a neighbour (islands, or only a car ferry or train): no border trip.
NO_LAND_BORDER = {"AU", "CU", "GB", "ID", "JP", "LK", "NZ", "PG", "PH", "TW", "MG", "IS", "IE"}
# Trips left out, and why: the towns in the band are over the sea or past a closed border (ferries
# and car trains are not in the road files). Buenos Aires → Montevideo is skipped for the next town
# in its band, Salto, over the river bridge.
NO_ROAD = {"Buenos Aires → Montevideo": "river mouth"}
SKIP = {
    ("Dar es Salaam", "next city"): "Zanzibar, an island",
    ("Manila", "long trip"): "the other islands",
    ("Jakarta", "long trip"): "Sumatra, over a strait",
    ("Port Moresby", "next city"): "no road", ("Port Moresby", "long trip"): "no road",
    ("Seoul", "across a border"): "closed border", ("Cairo", "across a border"): "closed border",
    ("Casablanca", "across a border"): "sea", ("Rome", "across a border"): "sea",
    ("Stockholm", "across a border"): "sea", ("Athens", "across a border"): "sea",
}


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = math.pi / 180
    a = math.sin((lat2 - lat1) * r / 2) ** 2 + math.cos(lat1 * r) * math.cos(lat2 * r) * math.sin((lon2 - lon1) * r / 2) ** 2
    return 6371008.8 * 2 * math.asin(math.sqrt(min(1.0, a)))


def make_pairs(towns: List[Dict[str, Any]], total: int = 200) -> List[Dict[str, Any]]:
    """The fixed trips, from GeoNames towns ({name, country, lat, lon, population}). For each test
    city and kind: the most populous town in the distance band (the same country, or for a border
    trip another one) that a road reaches. Past `total`, the last trips across town of the continent
    with the most trips are left out."""
    def country_of(c: cities.City) -> Optional[str]:
        near = min(towns, key=lambda t: distance_m(c.lat, c.lon, t["lat"], t["lon"]), default=None)
        return near["country"] if near and distance_m(c.lat, c.lon, near["lat"], near["lon"]) < 30_000 else None

    home = {c.name: country_of(c) for c in cities.CITIES}
    out: List[Dict[str, Any]] = []
    for kind, lo, hi, same, mode in KINDS:
        for c in cities.CITIES:
            cc = home[c.name]
            if cc is None or (not same and cc in NO_LAND_BORDER) or (c.name, kind) in SKIP:
                continue
            band = [t for t in towns if lo * 1000 <= distance_m(c.lat, c.lon, t["lat"], t["lon"]) <= hi * 1000
                    and (t["country"] == cc) == same and t["country"] not in (set() if same else NO_LAND_BORDER)]
            band = [t for t in band if t["name"] != c.name and f"{c.name} → {t['name']}" not in NO_ROAD]
            if not band:
                continue
            t = max(band, key=lambda x: (x["population"], -x.get("id", 0)))
            out.append({"id": f"{c.name} → {t['name']}" + (" on foot" if mode == "foot" else ""), "kind": kind,
                        "mode": mode, "continent": c.continent, "country": cc,
                        "from": {"name": c.name, "lat": c.lat, "lon": c.lon},
                        "to": {"name": t["name"], "country": t["country"], "lat": t["lat"], "lon": t["lon"]},
                        "straight_km": round(distance_m(c.lat, c.lon, t["lat"], t["lon"]) / 1000, 1)})
    order = [k[0] for k in KINDS]
    while len(out) > total:
        last = max(order.index(p["kind"]) for p in out)
        per: Dict[str, int] = {}
        for p in out:
            per[p["continent"]] = per.get(p["continent"], 0) + 1
        pool = [i for i, p in enumerate(out) if order.index(p["kind"]) == last]
        out.pop(max(pool, key=lambda i: (per[out[i]["continent"]], i)))
    return out


def load_pairs() -> List[Dict[str, Any]]:
    return json.loads(PAIRS_PATH.read_text(encoding="utf-8"))["pairs"]


def save_pairs(pairs: List[Dict[str, Any]], source: str) -> None:
    PAIRS_PATH.parent.mkdir(parents=True, exist_ok=True)
    PAIRS_PATH.write_text(json.dumps({"source": source, "pairs": pairs}, ensure_ascii=False, indent=1), encoding="utf-8")


def node_path() -> Optional[str]:
    return shutil.which("node")


def run(pairs: List[Dict[str, Any]], regions: List[Dict[str, Any]], timeout_s: int = TIMEOUT_S,
        log=print) -> List[Dict[str, Any]]:
    """Works out every trip with the browser router. Rows: the trip, plus found, distance_m,
    duration_s, ratio, seconds, mb, error."""
    node = node_path()
    if node is None:
        raise RuntimeError("The routing test needs Node.js (node) on the PATH.")
    trips = [{"id": p["id"], "from": {"lat": p["from"]["lat"], "lon": p["from"]["lon"]},
              "to": {"lat": p["to"]["lat"], "lon": p["to"]["lon"]}, "mode": p.get("mode", "car")} for p in pairs]
    keep = ("id", "bounds", "cells", "roads_url")
    with tempfile.TemporaryDirectory() as tmp:
        inp = Path(tmp) / "input.json"
        inp.write_text(json.dumps({"regions": [{k: r[k] for k in keep if k in r} for r in regions],
                                   "trips": trips, "timeout_s": timeout_s}), encoding="utf-8")
        proc = subprocess.Popen([node, str(RUNNER_JS), str(ROUTER_JS), str(inp)], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8")
        got: Dict[str, Dict[str, Any]] = {}
        assert proc.stdout is not None
        for line in proc.stdout:
            row = json.loads(line)
            got[row["id"]] = row
            if len(got) % 20 == 0:
                log(f"  {len(got)}/{len(trips)} routes")
        err = proc.stderr.read() if proc.stderr else ""
        proc.wait()
        if proc.returncode != 0 and not got:
            raise RuntimeError(f"The router stopped: {err.strip()[-500:]}")
    return [score_one(p, got.get(p["id"], {"error": "The router stopped before this trip."})) for p in pairs]


def score_one(pair: Dict[str, Any], res: Dict[str, Any]) -> Dict[str, Any]:
    straight = distance_m(pair["from"]["lat"], pair["from"]["lon"], pair["to"]["lat"], pair["to"]["lon"])
    found = bool(res.get("found"))
    row = {"id": pair["id"], "kind": pair["kind"], "continent": pair["continent"], "country": pair.get("country"),
           "straight_km": round(straight / 1000, 1), "found": found,
           "covered": res.get("error") != NO_FILE,
           "seconds": round(res.get("ms", 0) / 1000, 2), "mb": round(res.get("bytes", 0) / 1e6, 1)}
    if found:
        row.update({"route_km": round(res["distance_m"] / 1000, 1), "minutes": round(res["duration_s"] / 60),
                    "ratio": round(res["distance_m"] / straight, 2) if straight > 0 else None,
                    "files": res.get("files")})
    else:
        row["error"] = res.get("error")
    return row


def _q(xs: List[float], q: float) -> Optional[float]:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 2)


def summarise(rows: List[Dict[str, Any]], key: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Per group (all, kind or continent): trips, share found, share found where both ends have
    road files, median and 90th-percentile ratio and seconds, median MB read."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r[key] if key else "world", []).append(r)
    out = {}
    for name, rs in groups.items():
        ok = [r for r in rs if r["found"]]
        covered = [r for r in rs if r["covered"]]
        ratios = [r["ratio"] for r in ok if r.get("ratio")]
        secs = [r["seconds"] for r in ok]
        out[name] = {"trips": len(rs), "found": round(len(ok) / len(rs), 3),
                     "covered": len(covered),
                     "found_where_covered": round(sum(r["found"] for r in covered) / len(covered), 3) if covered else None,
                     "median_ratio": round(statistics.median(ratios), 2) if ratios else None,
                     "p90_ratio": _q(ratios, 0.9),
                     "median_seconds": round(statistics.median(secs), 1) if secs else None,
                     "p90_seconds": _q(secs, 0.9),
                     "median_mb": round(statistics.median(r["mb"] for r in ok), 1) if ok else None}
    return out


def report(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"timeout_s": TIMEOUT_S, "world": summarise(rows)["world"], "kinds": summarise(rows, "kind"),
            "continents": summarise(rows, "continent"),
            "failures": [r for r in rows if not r["found"]],
            "detours": sorted((r for r in rows if r["found"] and (r.get("ratio") or 0) > 2.0),
                              key=lambda r: -r["ratio"])}


def score(world: Dict[str, Any]) -> Optional[float]:
    """One number out of 100: found where covered (60), routes no longer than needed (25: ratio 1.3
    or less scores full, 2.5 or more none), quick (15: a median of 5 s or less scores full, 60 s none)."""
    if not world.get("found_where_covered") and world.get("found_where_covered") != 0:
        return None
    ratio = world.get("median_ratio") or 2.5
    secs = world.get("median_seconds") or 60
    s = 60 * world["found_where_covered"] + 25 * min(1, max(0, (2.5 - ratio) / 1.2)) + 15 * min(1, max(0, (60 - secs) / 55))
    return round(s, 1)


def towns_for_pairs(lines: Iterable[str]) -> List[Dict[str, Any]]:
    """All GeoNames towns from cities15000.txt lines (make_pairs needs every town, not a sample)."""
    out = []
    for line in lines:
        f = line.split("\t")
        if len(f) < 15:
            continue
        out.append({"id": int(f[0]), "name": f[1], "country": f[8], "lat": float(f[4]), "lon": float(f[5]),
                    "population": int(f[14] or 0)})
    return out
