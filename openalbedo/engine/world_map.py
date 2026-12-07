"""
OpenAlbedo Maps: a free world vector map built from OpenStreetMap.

The GitHub Action ``expand_world_map.yml`` compiles one PMTiles archive per
Geofabrik region every day with Planetiler (OpenMapTiles schema) and publishes it
to a public Hugging Face dataset. This module keeps a small index of those
archives (id, URL, bounds, zoom range, size) so a browser or an app can find the
archive for any place and read it straight from the CDN with HTTP range requests.
Nothing is proxied through our servers, so the map costs nothing to serve.

Bounds come from each archive's 127-byte PMTiles v3 header.

Buildings: OpenStreetMap misses most buildings in India and much of Africa and Asia, so a
second file per region, ``openalbedo-buildings-<slug>.pmtiles``, holds Overture Maps building
footprints (OpenStreetMap joined with Microsoft and Google Open Buildings; ODbL). It is built by
``scripts/build_overture_buildings_tiles.py``. Where a region has one, the index gives its
``buildings_url`` and the style draws buildings from it from zoom 13 instead of from the base map.
"""

from __future__ import annotations

import json
import logging
import os
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

HF_DATASET_REPO = os.environ.get(
    "OPENALBEDO_HF_DATASET_REPO", os.environ.get("HF_DATASET_REPO", "openalbedo/openalbedo-world-map")
).strip()
MANIFEST_PATH = Path(__file__).resolve().parents[2] / "data" / "map_regions.json"
MANIFEST_MAX_AGE_S = 24 * 3600
HEADER_BYTES = 127
BUILDINGS_PREFIX = "openalbedo-buildings-"
BUILDINGS_LAYER = "buildings"  # the one layer in a buildings file
ROADS_PREFIX = "openalbedo-roads-"  # road network for directions (scripts/build_road_graph.py)
LOCAL_TILES_DIR = MANIFEST_PATH.parent / "sovereign_tiles"
CREDIT = "OpenAlbedo Maps · © OpenStreetMap contributors"
CREDIT_WITH_BUILDINGS = "OpenAlbedo Maps · © OpenStreetMap contributors · Overture Maps Foundation"
# Base map files named before the continent prefix: region id -> full slug of its buildings file.
_LEGACY_BUILDINGS_SLUG = {"openalbedo-eastern-zone": "asia-india-eastern-zone"}
_LOCK = threading.Lock()
_MEMO: Dict[str, Any] = {"manifest": None, "loaded_at": 0.0}


def archive_url(path: str, repo: str = HF_DATASET_REPO) -> str:
    return f"https://huggingface.co/datasets/{repo}/resolve/main/{path}"


def parse_pmtiles_header(raw: bytes) -> Optional[Dict[str, Any]]:
    """Reads zoom range, bounds and centre from a PMTiles v3 header."""
    if len(raw) < HEADER_BYTES or raw[:7] != b"PMTiles" or raw[7] != 3:
        return None
    min_zoom, max_zoom = raw[100], raw[101]
    min_lon, min_lat, max_lon, max_lat = (v / 1e7 for v in struct.unpack_from("<iiii", raw, 102))
    center_zoom = raw[118]
    c_lon, c_lat = (v / 1e7 for v in struct.unpack_from("<ii", raw, 119))
    if not (-180 <= min_lon < max_lon <= 180 and -90 <= min_lat < max_lat <= 90):
        return None
    return {
        "minzoom": int(min_zoom),
        "maxzoom": int(max_zoom),
        "bounds": [round(min_lon, 5), round(min_lat, 5), round(max_lon, 5), round(max_lat, 5)],
        "center": [round(c_lon, 5), round(c_lat, 5), int(center_zoom)],
    }


def is_buildings_file(path: str) -> bool:
    return Path(path).name.startswith(BUILDINGS_PREFIX)


def buildings_file_for(region_id: str) -> str:
    """'openalbedo-europe-malta' -> 'openalbedo-buildings-europe-malta.pmtiles'."""
    slug = _LEGACY_BUILDINGS_SLUG.get(region_id) or (
        region_id[len("openalbedo-"):] if region_id.startswith("openalbedo-") else region_id)
    return f"{BUILDINGS_PREFIX}{slug}.pmtiles"


def roads_file_for(region_id: str) -> str:
    """'openalbedo-europe-malta' -> 'openalbedo-roads-europe-malta.bin'."""
    return buildings_file_for(region_id).replace(BUILDINGS_PREFIX, ROADS_PREFIX, 1).replace(".pmtiles", ".bin")


def _region_name(path: str) -> str:
    slug = Path(path).name[len("openalbedo-"):-len(".pmtiles")] if path.startswith("openalbedo-") else Path(path).stem
    parts = slug.split("-")
    continents = {"africa", "asia", "europe", "australia", "russia"}
    if parts and parts[0] in continents:
        parts = parts[1:]
    elif len(parts) > 1 and parts[0] in {"north", "south", "central"} and parts[1] == "america":
        parts = parts[2:]
    return " ".join(p.capitalize() for p in parts) or slug


_CONTINENTS = [
    ("north-america", "North America"), ("south-america", "South America"), ("central-america", "Central America"),
    ("africa", "Africa"), ("asia", "Asia"), ("europe", "Europe"), ("australia-oceania", "Australia & Oceania"),
    ("russia", "Russia"), ("antarctica", "Antarctica"),
]


def continent_of(region_id: str) -> str:
    slug = region_id[len("openalbedo-"):] if region_id.startswith("openalbedo-") else region_id
    for prefix, label in _CONTINENTS:
        if slug.startswith(prefix):
            return label
    return "Other"


def _local_buildings() -> Dict[str, str]:
    """Buildings and road files on this server (data/sovereign_tiles), name -> /tiles/ URL. Self-hosting and testing."""
    try:
        files = list(LOCAL_TILES_DIR.glob(f"{BUILDINGS_PREFIX}*.pmtiles")) + list(LOCAL_TILES_DIR.glob(f"{ROADS_PREFIX}*.bin"))
        return {f.name: f"/tiles/{f.name}" for f in files}
    except OSError:
        return {}


def with_public_fields(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Adds continent and download URL to each region (works on older saved indexes too).

    A buildings file on this server is used for a region the published index has none for.
    """
    local = _local_buildings()
    regions = []
    for r in manifest.get("regions", []):
        extra: Dict[str, Any] = {"continent": continent_of(r["id"]), "download_url": f"/api/v1/map/regions/{r['id']}/download"}
        if not r.get("buildings_url") and buildings_file_for(r["id"]) in local:
            extra["buildings_url"] = local[buildings_file_for(r["id"])]
        if not r.get("roads_url") and roads_file_for(r["id"]) in local:
            extra["roads_url"] = local[roads_file_for(r["id"])]
        regions.append({**r, **extra})
    return {**manifest, "regions": regions}


def find_region(manifest: Dict[str, Any], region_id: str) -> Optional[Dict[str, Any]]:
    for r in manifest.get("regions", []):
        if r["id"] == region_id:
            return r
    return None


def build_manifest(repo: str = HF_DATASET_REPO, workers: int = 24, timeout: float = 15.0) -> Dict[str, Any]:
    """Lists the dataset and reads every archive header. Takes about a minute."""
    sess = requests.Session()
    listing = sess.get(f"https://huggingface.co/api/datasets/{repo}/tree/main", timeout=timeout)
    listing.raise_for_status()
    every = [f for f in listing.json() if isinstance(f, dict)]
    roads = {Path(str(f.get("path", ""))).name: f for f in every if Path(str(f.get("path", ""))).name.startswith(ROADS_PREFIX)}
    files = [f for f in every if str(f.get("path", "")).endswith(".pmtiles")]
    buildings = {Path(f["path"]).name: f for f in files if is_buildings_file(f["path"])}
    files = [f for f in files if not is_buildings_file(f["path"])]

    def _one(f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        path = f["path"]
        try:
            r = sess.get(archive_url(path, repo), headers={"Range": f"bytes=0-{HEADER_BYTES - 1}"}, timeout=timeout)
            head = parse_pmtiles_header(r.content[:HEADER_BYTES]) if r.status_code in (200, 206) else None
        except requests.RequestException:
            head = None
        if head is None:
            return None
        region = {
            "id": Path(path).stem,
            "name": _region_name(path),
            "url": archive_url(path, repo),
            "size_mb": round(float(f.get("size", 0)) / 1e6, 1),
            **head,
        }
        b = buildings.get(buildings_file_for(region["id"]))
        if b is not None:
            region["buildings_url"] = archive_url(b["path"], repo)
            region["buildings_size_mb"] = round(float(b.get("size", 0)) / 1e6, 1)
        rd = roads.get(roads_file_for(region["id"]))
        if rd is not None:
            region["roads_url"] = archive_url(rd["path"], repo)
            region["roads_size_mb"] = round(float(rd.get("size", 0)) / 1e6, 1)
        return region

    with ThreadPoolExecutor(max_workers=workers) as pool:
        regions = [r for r in pool.map(_one, files) if r is not None]
    regions.sort(key=lambda r: r["id"])
    return {
        "name": "OpenAlbedo Maps",
        "licence": "ODbL 1.0, © OpenStreetMap contributors; buildings © Overture Maps Foundation",
        "schema": "OpenMapTiles (Planetiler); buildings: Overture Maps, layer 'buildings'",
        "source": f"https://huggingface.co/datasets/{repo}",
        "updated_at": int(time.time()),
        "region_count": len(regions),
        "buildings_count": sum(1 for r in regions if r.get("buildings_url")),
        "roads_count": sum(1 for r in regions if r.get("roads_url")),
        "total_size_gb": round(sum(r["size_mb"] + r.get("buildings_size_mb", 0) + r.get("roads_size_mb", 0)
                                   for r in regions) / 1000.0, 1),
        "regions": regions,
    }


def get_manifest(refresh: bool = False) -> Dict[str, Any]:
    """Cached index: memory, then disk (refreshed daily in the background), then a live build."""
    now = time.time()
    with _LOCK:
        memo = _MEMO["manifest"]
        if memo is not None and not refresh and now - _MEMO["loaded_at"] < 600:
            return memo
    manifest = None
    if MANIFEST_PATH.exists() and not refresh:
        try:
            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
    stale = manifest is None or now - float(manifest.get("updated_at", 0)) > MANIFEST_MAX_AGE_S
    if refresh:
        manifest = _rebuild()
    elif manifest is None:
        # First run on a new server: build in the background and answer now.
        threading.Thread(target=_rebuild, daemon=True).start()
        return {"name": "OpenAlbedo Maps", "regions": [], "region_count": 0, "updated_at": 0, "building": True}
    elif stale:
        threading.Thread(target=_rebuild, daemon=True).start()
    with _LOCK:
        _MEMO["manifest"] = manifest
        _MEMO["loaded_at"] = now
    return manifest


_REBUILD_LOCK = threading.Lock()


def _rebuild() -> Dict[str, Any]:
    if not _REBUILD_LOCK.acquire(blocking=False):
        # Someone else is rebuilding; serve what is on disk (or an empty index).
        try:
            return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"name": "OpenAlbedo Maps", "regions": [], "region_count": 0, "updated_at": 0}
    try:
        manifest = build_manifest()
        if manifest["regions"]:
            MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = MANIFEST_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
            tmp.replace(MANIFEST_PATH)
            with _LOCK:
                _MEMO["manifest"] = manifest
                _MEMO["loaded_at"] = time.time()
        return manifest
    except Exception as exc:  # network down: keep serving the old index
        logger.warning("World map index rebuild failed: %s", exc)
        try:
            return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"name": "OpenAlbedo Maps", "regions": [], "region_count": 0, "updated_at": 0}
    finally:
        _REBUILD_LOCK.release()


SHAPES_PATH = MANIFEST_PATH.with_name("map_region_shapes.json")
_SHAPES: Optional[Dict[str, Any]] = None


def _region_shapes() -> Dict[str, Any]:
    """True region outlines (scripts/build_region_shapes.py), loaded once. Empty if the file is missing."""
    global _SHAPES
    if _SHAPES is None:
        try:
            from shapely.geometry import shape
            from shapely.prepared import prep
            raw = json.loads(SHAPES_PATH.read_text(encoding="utf-8"))
            _SHAPES = {rid: prep(shape(g)) for rid, g in raw.items()}
        except (OSError, ValueError, ImportError) as exc:
            logger.warning("Region outlines unavailable, using bounding boxes: %s", exc)
            _SHAPES = {}
    return _SHAPES


def regions_at(manifest: Dict[str, Any], lon: float, lat: float) -> List[Dict[str, Any]]:
    """Archives that cover the point, smallest (most detailed) first.

    Bounding boxes overlap (Manhattan is inside New Jersey's box), so a region with a known
    outline must actually contain the point; the box is only a quick first filter.
    """
    shapes = _region_shapes()
    point = None
    hits = []
    for r in manifest.get("regions", []):
        b = r["bounds"]
        if not (b[0] <= lon <= b[2] and b[1] <= lat <= b[3]):
            continue
        outline = shapes.get(r["id"])
        if outline is not None:
            if point is None:
                from shapely.geometry import Point
                point = Point(lon, lat)
            if not outline.contains(point):
                continue
        hits.append(r)
    hits.sort(key=lambda r: (r["bounds"][2] - r["bounds"][0]) * (r["bounds"][3] - r["bounds"][1]))
    return hits


# Free icon sprite (OpenFreeMap, OpenMapTiles icon names). Icons only; our tiles carry the data.
SPRITE = "https://tiles.openfreemap.org/sprites/ofm_f384/ofm"


# Building height in metres: Overture's height, or 3 m a floor, or OpenMapTiles' render_height, or 6 m.
BUILDING_HEIGHT = ["case",
                   ["has", "height"], ["to-number", ["get", "height"], 6],
                   ["has", "num_floors"], ["*", 3, ["to-number", ["get", "num_floors"], 2]],
                   ["has", "render_height"], ["to-number", ["get", "render_height"], 6],
                   6]


def style_layers(source: str, theme: str = "light", buildings_source: Optional[str] = None) -> List[Dict[str, Any]]:
    """OpenMapTiles-schema layers for one archive source (used by the style and the web page).

    With ``buildings_source`` (a region's Overture buildings file) buildings come from that file
    from zoom 13; the base map's own, sparser OpenStreetMap buildings are not drawn.
    """
    dark = theme == "dark"
    bsrc = ({"source": buildings_source, "source-layer": BUILDINGS_LAYER} if buildings_source
            else {"source": source, "source-layer": "building"})
    # Light is a full-colour general map. Dark is neutral grey, for heat overlays and night use.
    c = {
        "water": "#1b2a36" if dark else "#9ccff2",
        "land": "#161719" if dark else "#f6f4ef",
        "park": "#1a261c" if dark else "#c4e6b4",
        "wood": "#18241a" if dark else "#b3d9a0",
        "residential": "#1c1d20" if dark else "#efece5",
        "commercial": "#211f1f" if dark else "#f6e8e0",
        "industrial": "#1f1f22" if dark else "#ebe7ee",
        "civic": "#221d1f" if dark else "#f7e1e4",
        "school": "#22211b" if dark else "#f6efd6",
        "sand": "#22211c" if dark else "#f3ead0",
        "building": "#2a2b2f" if dark else "#e4ded4",
        "building_line": "#36373c" if dark else "#d2cabd",
        "road_major": "#4a4c52" if dark else "#fdd66e",
        "road_major_case": "#26272b" if dark else "#e3ad3e",
        "road_minor": "#34353a" if dark else "#ffffff",
        "rail": "#55575d" if dark else "#b6b0a6",
        "boundary": "#6b6d73" if dark else "#a79fbd",
        "text": "#ececec" if dark else "#2b2b2e",
        "text_soft": "#a1a1a6" if dark else "#5f5f66",
        "halo": "#161719" if dark else "#ffffff",
        "poi": "#b4b4ba" if dark else "#5b5b63",
        "transit": "#8fb3d9" if dark else "#2e5a80",
        "water_text": "#6f8fa8" if dark else "#3f6a96",
    }
    s = source
    pre = f"{s}-"
    major = ["match", ["get", "class"], ["motorway", "trunk", "primary"], True, False]
    name = ["coalesce", ["get", "name:en"], ["get", "name_en"], ["get", "name"]]

    def poi(minzoom: int, ranks: List[int]) -> Dict[str, Any]:
        return {
            "id": f"{pre}poi-{minzoom}", "type": "symbol", "source": s, "source-layer": "poi", "minzoom": minzoom,
            "filter": ["all", ["has", "name"], [">=", ["coalesce", ["get", "rank"], 99], ranks[0]],
                       ["<", ["coalesce", ["get", "rank"], 99], ranks[1]],
                       ["!", ["match", ["get", "class"], ["bus", "rail", "railway"], True, False]]],
            "layout": {"icon-image": ["match", ["get", "subclass"], ["florist", "furniture"], ["get", "subclass"], ["get", "class"]],
                       "text-field": name, "text-font": ["Noto Sans Regular"], "text-size": 11, "text-anchor": "top",
                       "text-offset": [0, 0.7], "text-optional": True, "text-max-width": 9},
            "paint": {"text-color": c["poi"], "text-halo-color": c["halo"], "text-halo-width": 1.2},
        }

    return [
        {"id": pre + "landcover-wood", "type": "fill", "source": s, "source-layer": "landcover",
         "filter": ["match", ["get", "class"], ["wood", "forest"], True, False], "paint": {"fill-color": c["wood"], "fill-opacity": 0.7}},
        {"id": pre + "landuse-res", "type": "fill", "source": s, "source-layer": "landuse", "minzoom": 10,
         "filter": ["match", ["get", "class"], ["residential", "suburb", "neighbourhood"], True, False], "paint": {"fill-color": c["residential"]}},
        {"id": pre + "landuse-other", "type": "fill", "source": s, "source-layer": "landuse", "minzoom": 11,
         "filter": ["match", ["get", "class"], ["commercial", "retail", "industrial", "railway", "hospital", "school", "college", "university"], True, False],
         "paint": {"fill-color": ["match", ["get", "class"],
                                  ["commercial", "retail"], c["commercial"],
                                  ["industrial", "railway"], c["industrial"],
                                  ["hospital"], c["civic"],
                                  c["school"]]}},
        {"id": pre + "landcover-sand", "type": "fill", "source": s, "source-layer": "landcover",
         "filter": ["match", ["get", "class"], ["sand", "beach"], True, False], "paint": {"fill-color": c["sand"]}},
        {"id": pre + "park", "type": "fill", "source": s, "source-layer": "park", "paint": {"fill-color": c["park"]}},
        {"id": pre + "water", "type": "fill", "source": s, "source-layer": "water", "paint": {"fill-color": c["water"]}},
        {"id": pre + "waterway", "type": "line", "source": s, "source-layer": "waterway", "minzoom": 8,
         "paint": {"line-color": c["water"], "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.5, 16, 3]}},
        {"id": pre + "building", "type": "fill", "minzoom": 13, "maxzoom": 15,
         **bsrc,
         "paint": {"fill-color": c["building"], "fill-outline-color": c["building_line"]}},
        # From zoom 15 buildings stand up to their height (flat seen from above, 3D when the map
        # is tilted): the height in metres, else 3 m a floor, else 6 m.
        {"id": pre + "building-3d", "type": "fill-extrusion", "minzoom": 15,
         **bsrc,
         "paint": {"fill-extrusion-color": c["building"],
                   "fill-extrusion-height": ["interpolate", ["linear"], ["zoom"], 15, 0, 16, BUILDING_HEIGHT],
                   "fill-extrusion-opacity": 0.85}},
        {"id": pre + "road-case", "type": "line", "source": s, "source-layer": "transportation", "minzoom": 6, "filter": major,
         "layout": {"line-cap": "round", "line-join": "round"},
         "paint": {"line-color": c["road_major_case"], "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 6, 1, 18, 22]}},
        {"id": pre + "road-minor", "type": "line", "source": s, "source-layer": "transportation", "minzoom": 12,
         "filter": ["match", ["get", "class"], ["minor", "service", "tertiary", "secondary", "track", "path"], True, False],
         "layout": {"line-cap": "round", "line-join": "round"},
         "paint": {"line-color": c["road_minor"], "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 12, 0.6, 18, 12]}},
        {"id": pre + "road-major", "type": "line", "source": s, "source-layer": "transportation", "minzoom": 6, "filter": major,
         "layout": {"line-cap": "round", "line-join": "round"},
         "paint": {"line-color": c["road_major"], "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 6, 0.6, 18, 18]}},
        {"id": pre + "rail", "type": "line", "source": s, "source-layer": "transportation", "minzoom": 10,
         "filter": ["==", ["get", "class"], "rail"], "paint": {"line-color": c["rail"], "line-width": 1, "line-dasharray": [3, 2]}},
        {"id": pre + "boundary", "type": "line", "source": s, "source-layer": "boundary",
         "filter": ["<=", ["get", "admin_level"], 4], "paint": {"line-color": c["boundary"], "line-width": 1, "line-dasharray": [4, 2]}},
        {"id": pre + "road-label", "type": "symbol", "source": s, "source-layer": "transportation_name", "minzoom": 13,
         "layout": {"symbol-placement": "line", "text-field": name, "text-size": 11, "text-font": ["Noto Sans Regular"]},
         "paint": {"text-color": c["text_soft"], "text-halo-color": c["halo"], "text-halo-width": 1.2}},
        {"id": pre + "water-name", "type": "symbol", "source": s, "source-layer": "water_name", "minzoom": 7,
         "filter": ["match", ["geometry-type"], ["Point", "MultiPoint"], True, False],
         "layout": {"text-field": name, "text-font": ["Noto Sans Italic"], "text-size": 12, "text-max-width": 6},
         "paint": {"text-color": c["water_text"], "text-halo-color": c["halo"], "text-halo-width": 1.2}},
        {"id": pre + "water-name-line", "type": "symbol", "source": s, "source-layer": "water_name", "minzoom": 7,
         "filter": ["match", ["geometry-type"], ["LineString", "MultiLineString"], True, False],
         "layout": {"symbol-placement": "line", "text-field": name, "text-font": ["Noto Sans Italic"], "text-size": 12},
         "paint": {"text-color": c["water_text"], "text-halo-color": c["halo"], "text-halo-width": 1.2}},
        {"id": pre + "housenumber", "type": "symbol", "source": s, "source-layer": "housenumber", "minzoom": 17,
         "layout": {"text-field": ["get", "housenumber"], "text-font": ["Noto Sans Regular"], "text-size": 10},
         "paint": {"text-color": c["text_soft"], "text-halo-color": c["halo"], "text-halo-width": 1}},
        # Places people look for: shops, schools, hospitals, temples, stations. Busier places
        # (lower rank) appear first as you zoom in. Icons come from the free OpenFreeMap sprite.
        poi(15, [1, 7]), poi(16, [7, 20]), poi(17, [20, 9999]),
        {"id": pre + "poi-transit", "type": "symbol", "source": s, "source-layer": "poi", "minzoom": 13,
         "filter": ["match", ["get", "class"], ["bus", "rail", "railway"], True, False],
         "layout": {"icon-image": ["to-string", ["get", "class"]], "icon-size": 0.8, "text-field": name,
                    "text-font": ["Noto Sans Regular"], "text-size": 11, "text-anchor": "left", "text-offset": [0.9, 0],
                    "text-optional": True, "text-max-width": 9},
         "paint": {"text-color": c["transit"], "text-halo-color": c["halo"], "text-halo-width": 1.2}},
        {"id": pre + "airport", "type": "symbol", "source": s, "source-layer": "aerodrome_label", "minzoom": 9,
         "layout": {"icon-image": "airport_11", "text-field": name, "text-font": ["Noto Sans Regular"], "text-size": 12,
                    "text-anchor": "top", "text-offset": [0, 0.7], "text-optional": True, "text-max-width": 9},
         "paint": {"text-color": c["transit"], "text-halo-color": c["halo"], "text-halo-width": 1.2}},
        {"id": pre + "place", "type": "symbol", "source": s, "source-layer": "place",
         "layout": {"text-field": name, "text-font": ["Noto Sans Regular"], "text-max-width": 8,
                    "text-size": ["match", ["get", "class"], ["city"], 16, ["town"], 14, ["village", "suburb"], 12, 11]},
         "paint": {"text-color": c["text"], "text-halo-color": c["halo"], "text-halo-width": 1.4}},
    ]


def build_style(region: Optional[Dict[str, Any]], theme: str = "light") -> Dict[str, Any]:
    """A complete MapLibre style v8 for one region archive (pmtiles:// protocol)."""
    dark = theme == "dark"
    style: Dict[str, Any] = {
        "version": 8,
        "name": f"OpenAlbedo Maps ({'dark' if dark else 'light'})",
        "glyphs": "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
        "sprite": SPRITE,
        "sources": {},
        "layers": [{"id": "background", "type": "background", "paint": {"background-color": "#161719" if dark else "#f6f4ef"}}],
        "metadata": {"openalbedo:licence": "ODbL 1.0, © OpenStreetMap contributors"},
    }
    if region is not None:
        buildings = region.get("buildings_url")
        style["sources"]["openalbedo"] = {
            "type": "vector",
            "url": f"pmtiles://{region['url']}",
            "attribution": CREDIT_WITH_BUILDINGS if buildings else CREDIT,
        }
        if buildings:
            style["sources"]["openalbedo-buildings"] = {"type": "vector", "url": f"pmtiles://{buildings}"}
            style["metadata"]["openalbedo:licence"] = "ODbL 1.0, © OpenStreetMap contributors, Overture Maps Foundation"
        style["layers"] += style_layers("openalbedo", theme, "openalbedo-buildings" if buildings else None)
        style["center"] = region["center"][:2]
        style["zoom"] = max(region["minzoom"], min(region["center"][2], 12))
    return style
