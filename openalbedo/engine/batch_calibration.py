"""
Batch roof reflectance calibration for many buildings at once.

The single-building path (``LiveSatelliteFusionEngine.calibrate_building``) runs
Shadow-Harmonised Convolutional Calibration (SH-CC) on one 76.8 m patch. That is
too slow for a district. This module runs the same method once per map tile and
then reads every roof out of the calibrated tiles:

1. ESRI World Imagery tiles (about 0.28 m/px at zoom 19 in Bhubaneswar) are
   linearised from sRGB. The result h is *relative brightness*, not albedo.
2. A Sentinel-2 L2A anchor l is built over the study area at its native 10 m,
   from up to three recent low-cloud passes combined with CARE recency weights
   w = exp(-0.05 dt). l is Bonafoni-Sekertekin broadband albedo.
3. SH-CC rescales h so that, inside every 10 m circular kernel, the lit part of
   the fine image has the same mean as the Sentinel-2 albedo. Rayleigh shadow
   pixels ((B-R)/(B+R) > 0.15) are left out of the kernel mean.
4. Each roof's value is the median of calibrated, lit pixels inside its footprint
   eroded by 1 m (0.5 m below 40 m2, no erosion below 15 m2).

Every roof also gets a confidence score from its data source, how many clean
pixels it had, how much of it was in shadow and how uneven it was.

Licensing: ESRI imagery is read on demand and only per-building summary values
are kept. Nothing derived from the tiles is stored as imagery. Sentinel-2 data
is open (Copernicus licence).
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from shapely.geometry import Polygon

from openalbedo.core.radiometry import (
    care_exponential_weights,
    circular_averaging_kernel,
    detect_rayleigh_shadows,
    inverse_srgb_linearization,
    rgb_to_relative_luminance,
    shadow_harmonized_calibration,
)
from openalbedo.ingestion.basemap import meters_per_pixel_at_lat

ZOOM = 19
TILE = 256
KERNEL_DIAMETER_M = 10.0
S2_PIXEL_M = 10.0
ANCHOR_PAD_M = 30.0
ANCHOR_MAX_SIDE = 400
ANCHOR_VALID = (0.02, 0.70)

SOURCE_CALIBRATED = "Satellite, calibrated (ESRI 30 cm + Sentinel-2 SH-CC)"
SOURCE_S2_ONLY = "Satellite, Sentinel-2 10 m only"
SOURCE_PRIOR_TAGGED = "Roof material from map tags"
SOURCE_PRIOR = "Roof material estimate (no satellite calibration)"


# --------------------------------------------------------------------------- #
# Web Mercator helpers (vectorised)
# --------------------------------------------------------------------------- #
def _lonlat_to_px(lon: np.ndarray, lat: np.ndarray, zoom: int = ZOOM) -> Tuple[np.ndarray, np.ndarray]:
    size = TILE * (2.0 ** zoom)
    lat = np.clip(lat, -85.05112878, 85.05112878)
    s = np.sin(np.radians(lat))
    px = (np.asarray(lon) + 180.0) / 360.0 * size
    py = (0.5 - np.log((1.0 + s) / (1.0 - s)) / (4.0 * math.pi)) * size
    return px, py


def _px_to_lonlat(px: np.ndarray, py: np.ndarray, zoom: int = ZOOM) -> Tuple[np.ndarray, np.ndarray]:
    size = TILE * (2.0 ** zoom)
    lon = np.asarray(px) / size * 360.0 - 180.0
    y = 0.5 - np.asarray(py) / size
    lat = 90.0 - 360.0 * np.arctan(np.exp(-y * 2.0 * math.pi)) / math.pi
    return lon, lat


def kernel_radius_px(lat_deg: float, zoom: int = ZOOM) -> int:
    """Radius in tile pixels of the 10 m circular SH-CC kernel at this latitude."""
    mpp = max(0.05, meters_per_pixel_at_lat(lat_deg, zoom))
    return max(2, int(round((KERNEL_DIAMETER_M * 0.5) / mpp)))


# --------------------------------------------------------------------------- #
# Sentinel-2 CARE anchor
# --------------------------------------------------------------------------- #
@dataclass
class CareAnchor:
    """Sentinel-2 broadband albedo over a bbox at native ~10 m, CARE-weighted."""

    grid: np.ndarray  # rows north -> south, cols west -> east; NaN where no clean pass
    bbox: Tuple[float, float, float, float]
    scenes: List[Dict[str, Any]] = field(default_factory=list)

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """Bilinear sample; NaN outside the grid or where no clean pass exists."""
        min_lon, min_lat, max_lon, max_lat = self.bbox
        h, w = self.grid.shape
        lon = np.asarray(lon, dtype=np.float64)
        lat = np.asarray(lat, dtype=np.float64)
        # Pixel centres: col c covers [min_lon + c*dx, min_lon + (c+1)*dx].
        fx = (lon - min_lon) / max(1e-12, max_lon - min_lon) * w - 0.5
        fy = (max_lat - lat) / max(1e-12, max_lat - min_lat) * h - 0.5
        inside = (fx >= -0.5) & (fx <= w - 0.5) & (fy >= -0.5) & (fy <= h - 0.5)
        fx = np.clip(fx, 0.0, w - 1.0)
        fy = np.clip(fy, 0.0, h - 1.0)
        x0 = np.floor(fx).astype(int)
        y0 = np.floor(fy).astype(int)
        x1 = np.minimum(x0 + 1, w - 1)
        y1 = np.minimum(y0 + 1, h - 1)
        ax = fx - x0
        ay = fy - y0
        g = self.grid
        v = (
            g[y0, x0] * (1 - ax) * (1 - ay)
            + g[y0, x1] * ax * (1 - ay)
            + g[y1, x0] * (1 - ax) * ay
            + g[y1, x1] * ax * ay
        )
        return np.where(inside, v, np.nan)

    @property
    def scene_count(self) -> int:
        return len(self.scenes)


def anchor_shape_for_bbox(bbox: Sequence[float]) -> Tuple[Tuple[float, float, float, float], Tuple[int, int]]:
    """Pads the bbox by 30 m and returns it with a grid shape at ~10 m per pixel."""
    min_lon, min_lat, max_lon, max_lat = (float(v) for v in bbox)
    mid_lat = 0.5 * (min_lat + max_lat)
    m_per_deg_lat = 110574.0
    m_per_deg_lon = max(1.0, 111320.0 * math.cos(math.radians(mid_lat)))
    pad_lon = ANCHOR_PAD_M / m_per_deg_lon
    pad_lat = ANCHOR_PAD_M / m_per_deg_lat
    padded = (min_lon - pad_lon, min_lat - pad_lat, max_lon + pad_lon, max_lat + pad_lat)
    w_m = (padded[2] - padded[0]) * m_per_deg_lon
    h_m = (padded[3] - padded[1]) * m_per_deg_lat
    cols = int(np.clip(math.ceil(w_m / S2_PIXEL_M), 8, ANCHOR_MAX_SIDE))
    rows = int(np.clip(math.ceil(h_m / S2_PIXEL_M), 8, ANCHOR_MAX_SIDE))
    return padded, (rows, cols)


def combine_care_passes(grids: Sequence[np.ndarray], weights: Sequence[float]) -> np.ndarray:
    """
    Per-pixel CARE-weighted mean of several passes. Values outside 0.02-0.70 are
    treated as cloud, haze or no-data for that pass and left out at that pixel.
    """
    stack = np.stack([np.asarray(g, dtype=np.float64) for g in grids])
    w = np.asarray(weights, dtype=np.float64).reshape(-1, 1, 1)
    valid = (stack > ANCHOR_VALID[0]) & (stack < ANCHOR_VALID[1])
    ww = np.where(valid, w, 0.0)
    total = ww.sum(axis=0)
    out = np.where(total > 0, (ww * np.where(valid, stack, 0.0)).sum(axis=0) / np.maximum(total, 1e-12), np.nan)
    return out


def build_care_anchor(
    bbox: Sequence[float],
    lookback_days: int = 60,
    max_scenes: int = 3,
    engine: Any = None,
    reference_date: Optional[str] = None,
) -> Optional[CareAnchor]:
    """
    Searches recent low-cloud Sentinel-2 L2A passes and returns a CARE anchor grid.
    Returns None when no pass can be read (offline, no rasterio, all cloudy).
    """
    from openalbedo.ingestion.fusion import LiveSatelliteFusionEngine, read_sentinel2_cog_window
    from openalbedo.ingestion.stac import STACSearchQuery

    padded, shape = anchor_shape_for_bbox(bbox)
    eng = engine or LiveSatelliteFusionEngine()
    end_dt = datetime.fromisoformat(reference_date) if reference_date else datetime.now(timezone.utc)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)
    query = STACSearchQuery(
        min_lon=padded[0],
        min_lat=padded[1],
        max_lon=padded[2],
        max_lat=padded[3],
        start_date=(end_dt - timedelta(days=lookback_days)).strftime("%Y-%m-%d"),
        end_date=end_dt.strftime("%Y-%m-%d"),
        max_cloud_cover=25.0,
        limit=max_scenes + 1,
    )
    try:
        items = eng._search_cached_stac(query) or []
    except Exception:
        return None
    items = list(items)[: max_scenes]
    if not items:
        return None

    def _read(it):
        try:
            return it, read_sentinel2_cog_window(it, padded, out_shape=shape)
        except Exception:
            return it, None

    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        results = [(it, arr) for it, arr in pool.map(_read, items) if arr is not None and float(np.nanmean(arr)) > 0.01]
    if not results:
        return None

    deltas = []
    for it, _ in results:
        try:
            dt = datetime.fromisoformat(it.datetime_str.replace("Z", "+00:00"))
            deltas.append(max(0.0, (end_dt - dt).total_seconds() / 86400.0))
        except Exception:
            deltas.append(float(lookback_days))
    weights = care_exponential_weights(deltas, lambda_decay=0.05)
    grid = combine_care_passes([arr for _, arr in results], weights)
    if not np.isfinite(grid).any():
        return None
    scenes = [
        {
            "scene_id": it.item_id,
            "datetime": it.datetime_str,
            "cloud_cover_percent": round(float(it.cloud_cover_percent), 1),
            "care_weight": round(float(w), 3),
        }
        for (it, _), w in zip(results, weights)
    ]
    return CareAnchor(grid=grid, bbox=padded, scenes=scenes)


# --------------------------------------------------------------------------- #
# Per-tile calibration
# --------------------------------------------------------------------------- #
@dataclass
class _TileLayers:
    relative: np.ndarray          # linearised luminance, 0-1 (not albedo)
    shadow: np.ndarray            # 1 = Rayleigh shadow
    calibrated: Optional[np.ndarray]  # SH-CC albedo, or None without an anchor


def calibrate_tile(
    tile_img: Any,
    tx: int,
    ty: int,
    anchor: Optional[CareAnchor],
    kernel: np.ndarray,
    zoom: int = ZOOM,
) -> _TileLayers:
    rgb = np.asarray(tile_img.convert("RGB") if hasattr(tile_img, "convert") else tile_img, dtype=np.float64)
    lin = inverse_srgb_linearization(rgb, gamma=2.2)
    red, green, blue = lin[:, :, 0], lin[:, :, 1], lin[:, :, 2]
    rel = rgb_to_relative_luminance(red, green, blue)
    shadow = detect_rayleigh_shadows(blue, red, tau_shadow=0.15)
    if anchor is None:
        return _TileLayers(rel, shadow, None)

    rows, cols = rel.shape
    jj, ii = np.meshgrid(np.arange(cols) + 0.5, np.arange(rows) + 0.5)
    lon, lat = _px_to_lonlat(tx * TILE + jj, ty * TILE + ii, zoom)
    low = anchor.sample(lon, lat)
    have = np.isfinite(low)
    if have.mean() < 0.5:
        return _TileLayers(rel, shadow, None)
    if not have.all():
        low = np.where(have, low, float(np.nanmedian(low)))

    # Reflect-pad by the kernel radius so the 10 m kernel never averages in zeros
    # at tile edges (fftconvolve "same" pads with zeros).
    pad = kernel.shape[0] // 2
    padded = [np.pad(a, pad, mode="reflect") for a in (rel, low, blue, red)]
    cal = shadow_harmonized_calibration(padded[0], padded[1], padded[2], padded[3], kernel, tau_shadow=0.15)
    cal = cal[pad:-pad, pad:-pad] if pad > 0 else cal
    cal = np.where(have, cal, np.nan)
    return _TileLayers(rel, shadow, cal)


# --------------------------------------------------------------------------- #
# Per-building read-out and confidence
# --------------------------------------------------------------------------- #
@dataclass
class RoofReading:
    albedo: Optional[float]
    source: str
    confidence: float
    confidence_label: str
    reasons: List[str]
    core_pixels: int = 0
    shadow_fraction: Optional[float] = None
    spread: Optional[float] = None
    erosion_m: Optional[float] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "albedo": None if self.albedo is None else round(float(self.albedo), 4),
            "source": self.source,
            "confidence": round(float(self.confidence), 2),
            "confidence_label": self.confidence_label,
            "reasons": list(self.reasons),
            "core_pixels": int(self.core_pixels),
            "shadow_fraction": None if self.shadow_fraction is None else round(float(self.shadow_fraction), 3),
            "spread": None if self.spread is None else round(float(self.spread), 3),
            "erosion_m": self.erosion_m,
        }


def erosion_for_area(area_m2: float) -> float:
    """Research decision: 1 m core; 0.5 m below ~40 m2; whole outline below ~15 m2."""
    if area_m2 < 15.0:
        return 0.0
    if area_m2 < 40.0:
        return 0.5
    return 1.0


def confidence_label(score: float) -> str:
    if score >= 0.7:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


def score_confidence(
    source: str,
    core_pixels: int = 0,
    shadow_fraction: Optional[float] = None,
    spread: Optional[float] = None,
    erosion_m: Optional[float] = None,
    anchor_scenes: int = 0,
    height_known: bool = True,
    material_tagged: bool = False,
) -> Tuple[float, List[str]]:
    """
    0-1 confidence in a roof's reflectance and the indoor result built on it.
    Starts from the data source, then subtracts for thin evidence. Reasons are
    short plain-language notes for the UI.
    """
    reasons: List[str] = []
    if source == SOURCE_CALIBRATED:
        score = 0.85
        reasons.append("calibrated against Sentinel-2")
    elif source == SOURCE_S2_ONLY:
        score = 0.55
        reasons.append("10 m satellite pixel, may mix roof and street")
    elif source == SOURCE_PRIOR_TAGGED:
        score = 0.45
        reasons.append("typical value for the mapped roof material")
    else:
        score = 0.25 if material_tagged else 0.2
        reasons.append("no satellite reading; typical value for this building type")

    if source == SOURCE_CALIBRATED:
        if core_pixels < 30:
            score -= 0.2
            reasons.append("very few clean roof pixels")
        elif core_pixels < 100:
            score -= 0.1
            reasons.append("few clean roof pixels")
        if shadow_fraction is not None:
            if shadow_fraction > 0.5:
                score -= 0.15
                reasons.append("mostly in shadow on the image")
            elif shadow_fraction > 0.25:
                score -= 0.05
                reasons.append("partly in shadow on the image")
        if spread is not None and spread > 1.2:
            score -= 0.1
            reasons.append("uneven roof (mixed surfaces)")
        if erosion_m == 0.0:
            score -= 0.1
            reasons.append("small roof, edges not trimmed")
        if anchor_scenes == 1:
            score -= 0.05
            reasons.append("one satellite pass")
    if not height_known:
        score -= 0.05
        reasons.append("height estimated")
    score = float(np.clip(score, 0.05, 0.95))
    return score, reasons


def _core_polygon_px(polygon: Polygon, erosion_m: float, mpp: float, zoom: int = ZOOM) -> Optional[Polygon]:
    def _to_px(coords: np.ndarray) -> np.ndarray:
        px, py = _lonlat_to_px(coords[:, 0], coords[:, 1], zoom)
        return np.column_stack([px, py])

    try:
        poly_px = shapely.transform(polygon, _to_px)
        if not poly_px.is_valid:
            poly_px = poly_px.buffer(0)
    except Exception:
        return None
    if erosion_m > 0:
        core = poly_px.buffer(-erosion_m / mpp)
        if core.is_empty or core.area < 4.0:
            core = poly_px.buffer(-0.5 / mpp) if erosion_m > 0.5 else core
        if core.is_empty or core.area < 4.0:
            return None
        return core
    return poly_px


def read_roof(
    polygon: Polygon,
    area_m2: float,
    layers_for: Any,
    anchor: Optional[CareAnchor],
    zoom: int = ZOOM,
) -> Tuple[Optional[float], Dict[str, Any]]:
    """
    Reads one roof from calibrated tiles. ``layers_for(tx, ty)`` returns the
    tile's _TileLayers or None. Returns (calibrated albedo or None, stats).
    """
    lat = polygon.centroid.y
    mpp = max(0.05, meters_per_pixel_at_lat(lat, zoom))
    erosion = erosion_for_area(area_m2)
    core = _core_polygon_px(polygon, erosion, mpp, zoom)
    if core is None:
        erosion = 0.0
        core = _core_polygon_px(polygon, 0.0, mpp, zoom)
    stats: Dict[str, Any] = {"erosion_m": erosion, "core_pixels": 0, "shadow_fraction": None, "spread": None}
    if core is None or core.is_empty:
        return None, stats

    minx, miny, maxx, maxy = core.bounds
    x0, x1 = int(math.floor(minx)), int(math.ceil(maxx))
    y0, y1 = int(math.floor(miny)), int(math.ceil(maxy))
    if (x1 - x0) * (y1 - y0) > 4_000_000:
        return None, stats
    vals: List[np.ndarray] = []
    total = 0
    shadowed = 0
    for tx in range(x0 // TILE, (x1 - 1) // TILE + 1):
        for ty in range(y0 // TILE, (y1 - 1) // TILE + 1):
            layers = layers_for(tx, ty)
            if layers is None or layers.calibrated is None:
                continue
            gx0, gx1 = max(x0, tx * TILE), min(x1, (tx + 1) * TILE)
            gy0, gy1 = max(y0, ty * TILE), min(y1, (ty + 1) * TILE)
            if gx0 >= gx1 or gy0 >= gy1:
                continue
            xs = np.arange(gx0, gx1) + 0.5
            ys = np.arange(gy0, gy1) + 0.5
            gx, gy = np.meshgrid(xs, ys)
            inside = shapely.contains_xy(core, gx, gy)
            if not inside.any():
                continue
            sl = (slice(gy0 - ty * TILE, gy1 - ty * TILE), slice(gx0 - tx * TILE, gx1 - tx * TILE))
            cal = layers.calibrated[sl]
            shd = layers.shadow[sl] > 0.5
            ok = inside & np.isfinite(cal)
            total += int(ok.sum())
            shadowed += int((ok & shd).sum())
            lit = ok & ~shd
            if lit.any():
                vals.append(cal[lit])
    stats["core_pixels"] = total - shadowed
    if total == 0:
        return None, stats
    stats["shadow_fraction"] = shadowed / float(total)
    if not vals or stats["core_pixels"] < 4:
        return None, stats
    v = np.concatenate(vals)
    q25, q50, q75 = np.percentile(v, [25, 50, 75])
    # Relative spread (IQR / median): roofs at 30 cm are naturally textured
    # (tanks, parapets, stains), so only a very wide spread flags mixed surfaces.
    stats["spread"] = float((q75 - q25) / max(q50, 0.03))
    return float(np.clip(q50, 0.03, 0.95)), stats


def calibrate_roofs(
    polygons: Sequence[Polygon],
    areas_m2: Sequence[float],
    tile_map: Dict[Tuple[int, int], Any],
    anchor: Optional[CareAnchor],
    zoom: int = ZOOM,
) -> List[Tuple[Optional[float], Dict[str, Any]]]:
    """
    Calibrates every fetched tile once (lazily) and reads every roof from them.
    Returns, per polygon, (calibrated albedo or None, stats). With no anchor every
    albedo is None: linearised imagery alone is relative brightness, not albedo.
    """
    if anchor is None or not tile_map or not polygons:
        return [(None, {"erosion_m": erosion_for_area(a), "core_pixels": 0, "shadow_fraction": None, "spread": None}) for a in areas_m2]

    mean_lat = float(np.mean([p.centroid.y for p in polygons]))
    kernel = circular_averaging_kernel(kernel_radius_px(mean_lat, zoom))
    cache: Dict[Tuple[int, int], Optional[_TileLayers]] = {}

    def layers_for(tx: int, ty: int) -> Optional[_TileLayers]:
        key = (tx, ty)
        if key not in cache:
            img = tile_map.get(key)
            try:
                cache[key] = calibrate_tile(img, tx, ty, anchor, kernel, zoom) if img is not None else None
            except Exception:
                cache[key] = None
        return cache[key]

    return [read_roof(p, float(a), layers_for, anchor, zoom) for p, a in zip(polygons, areas_m2)]


def fetch_tiles(streamer: Any, keys: Sequence[Tuple[int, int]], zoom: int = ZOOM, workers: int = 16) -> Dict[Tuple[int, int], Any]:
    """Fetches the given tiles in parallel; missing tiles are left out."""
    if not keys:
        return {}

    def _one(key):
        try:
            return key, streamer.fetch_tile(key[0], key[1], zoom=zoom)
        except Exception:
            return key, None

    out: Dict[Tuple[int, int], Any] = {}
    with ThreadPoolExecutor(max_workers=min(workers, len(keys))) as pool:
        for key, img in pool.map(_one, list(keys)):
            if img is not None:
                out[key] = img
    return out


def tile_keys_for_polygons(polygons: Sequence[Polygon], zoom: int = ZOOM, max_tiles: int = 900) -> List[Tuple[int, int]]:
    """All z19 tiles that any footprint touches (not just its centre point)."""
    keys = set()
    for p in polygons:
        minx, miny, maxx, maxy = p.bounds
        px0, py1 = _lonlat_to_px(np.array([minx]), np.array([miny]), zoom)
        px1, py0 = _lonlat_to_px(np.array([maxx]), np.array([maxy]), zoom)
        for tx in range(int(px0[0] // TILE), int(px1[0] // TILE) + 1):
            for ty in range(int(py0[0] // TILE), int(py1[0] // TILE) + 1):
                keys.add((tx, ty))
                if len(keys) >= max_tiles:
                    return sorted(keys)
    return sorted(keys)
