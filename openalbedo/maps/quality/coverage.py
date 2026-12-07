"""Holes in the map: towns where our published map has no roads or no buildings.

Towns come from GeoNames' list of places with 15,000 people or more (cities15000, CC BY 4.0):
the largest town of every country and a fixed sample of others, PER_COUNTRY in all. At each
town centre the zoom-14 square (about 2.4 km across) is read from our own published map file,
the same bytes a browser reads, and its features counted. A town of 15,000 people with no
road in its centre square is a hole, wherever it is.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import math
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable, List, Optional

GEONAMES_URL = "https://download.geonames.org/export/dump/cities15000.zip"
PER_COUNTRY = 5
ZOOM = 14
THIN_ROADS = 5  # fewer road pieces than this in a town centre: mapped, but barely
ROAD_LAYERS = ("transportation",)
BUILDING_LAYERS = ("building",)

_local = threading.local()


def _session():
    import requests

    if not hasattr(_local, "s"):
        _local.s = requests.Session()
    return _local.s


def towns(raw_zip: Optional[bytes] = None, per_country: int = PER_COUNTRY) -> List[Dict[str, Any]]:
    """A fixed sample: each country's largest town, then others in an order set by their id."""
    if raw_zip is None:
        raw_zip = _session().get(GEONAMES_URL, timeout=120).content
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as z:
        text = z.read("cities15000.txt").decode("utf-8")
    by_country: Dict[str, List[Dict[str, Any]]] = {}
    for line in text.splitlines():
        f = line.split("\t")
        if len(f) < 15:
            continue
        by_country.setdefault(f[8], []).append({"id": int(f[0]), "name": f[1], "country": f[8],
                                                 "lat": float(f[4]), "lon": float(f[5]), "population": int(f[14] or 0)})
    out = []
    for country in sorted(by_country):
        ts = by_country[country]
        largest = max(ts, key=lambda t: t["population"])
        rest = sorted((t for t in ts if t is not largest), key=lambda t: hashlib.sha1(str(t["id"]).encode()).hexdigest())
        out += [largest] + rest[: per_country - 1]
    return out


def tile_xy(lat: float, lon: float, z: int = ZOOM) -> tuple:
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(max(-85.05, min(85.05, lat)))
    y = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return x, y


class _Remote:
    """Byte ranges of one published file; directories are read once and kept."""

    def __init__(self, url: str):
        self.url = url
        self.cache: Dict[tuple, bytes] = {}
        self.lock = threading.Lock()

    def get(self, offset: int, length: int) -> bytes:
        key = (offset, length)
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        for _ in range(3):
            r = _session().get(self.url, headers={"Range": f"bytes={offset}-{offset + length - 1}"}, timeout=60)
            if r.status_code in (200, 206):
                break
        r.raise_for_status()
        data = r.content
        if length < 64 * 1024:  # headers and directories, not tiles
            with self.lock:
                self.cache[key] = data
        return data


def count_features(tile: bytes) -> Dict[str, int]:
    import mapbox_vector_tile

    if tile[:2] == b"\x1f\x8b":
        tile = gzip.decompress(tile)
    layers = mapbox_vector_tile.decode(tile)
    return {name: len(layer.get("features", [])) for name, layer in layers.items()}


def check_town(t: Dict[str, Any], regions: List[Dict[str, Any]], remotes: Dict[str, "_Remote"]) -> Dict[str, Any]:
    """Read the town's square from each region whose outline holds it, smallest first, as the
    browser draws them all: the town is mapped if any of them has its roads."""
    row = {**t, "region": None, "roads": 0, "buildings": 0, "error": None}
    if not regions:
        row["error"] = "no region covers it"
        return row
    from pmtiles.reader import Reader

    x, y = tile_xy(t["lat"], t["lon"])
    errors = []
    for region in regions:
        try:
            tile = Reader(remotes[region["url"]].get).get(ZOOM, x, y)
            counts = count_features(tile) if tile else {}
        except Exception as e:  # reported, counted as not checked rather than as a hole
            errors.append(f"{region['id']}: {type(e).__name__}: {e}"[:160])
            continue
        roads = sum(counts.get(n, 0) for n in ROAD_LAYERS)
        buildings = sum(counts.get(n, 0) for n in BUILDING_LAYERS)
        if roads > row["roads"] or row["region"] is None:
            row.update(region=region["id"], roads=roads, buildings=max(buildings, row["buildings"]))
        if roads >= THIN_ROADS:
            break
    if row["region"] is None:
        row["error"] = "; ".join(errors) or "not read"
    return row


def run(sample: Iterable[Dict[str, Any]], manifest: Dict[str, Any], workers: int = 12, log=print) -> List[Dict[str, Any]]:
    from openalbedo.engine import world_map

    jobs = []
    remotes: Dict[str, _Remote] = {}
    for t in sample:
        found = sorted(world_map.regions_at(manifest, t["lon"], t["lat"]),
                       key=lambda r: (r["bounds"][2] - r["bounds"][0]) * (r["bounds"][3] - r["bounds"][1]))
        for r in found:
            remotes.setdefault(r["url"], _Remote(r["url"]))
        jobs.append((t, found))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(lambda j: check_town(j[0], j[1], remotes), jobs))
    log(f"  {len(rows)} towns read from {len(remotes)} map files")
    return rows


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    checked = [r for r in rows if r["error"] is None]
    holes = sorted((r for r in checked if r["roads"] == 0), key=lambda r: -r["population"])
    no_buildings = [r for r in checked if r["roads"] > 0 and r["buildings"] == 0]
    n = max(1, len(checked))
    return {"towns": len(rows), "checked": len(checked),
            "with_roads": round(sum(r["roads"] > 0 for r in checked) / n, 3),
            "with_buildings": round(sum(r["buildings"] > 0 for r in checked) / n, 3),
            "thin": round(sum(0 < r["roads"] < THIN_ROADS for r in checked) / n, 3),
            "holes": [{k: r[k] for k in ("name", "country", "population", "lat", "lon", "region")} for r in holes],
            "no_buildings": len(no_buildings),
            # No map file of ours holds these towns: whole countries or islands missing.
            "uncovered_countries": sorted({r["country"] for r in rows if r["error"] == "no region covers it"}),
            "not_checked": [{k: r[k] for k in ("name", "country", "error")} for r in rows if r["error"]][:50]}
