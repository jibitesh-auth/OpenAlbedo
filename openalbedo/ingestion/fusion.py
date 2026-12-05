"""
Live Multi-Sensor Satellite Pixel Fusion Engine (ESRI 30cm RGB + Sentinel-2 L2A COG).

Bridges our radiometric core (`openalbedo/core/radiometry.py`) with real satellite streams:
1. Fetches 76.8m x 76.8m (256 x 256 px @ 30 cm GSD) ESRI World Imagery around each
   building's Pole of Inaccessibility (PIA).
2. Applies Inverse-sRGB Gamma Linearization (h_linear = (DN / 255)^2.2) and ITU-R BT.601
   relative luminance spatial guide decoupling.
3. Detects cast shadows via Rayleigh atmospheric blue-scatter masking.
4. Queries Sentinel-2 L2A Cloud-Optimized GeoTIFFs (COGs) via OpenSTACClient + rasterio
   windowed reading, computes Bonafoni & Sekertekin (2020) broadband albedo, applies CARE
   causal recency weights, and executes Shadow-Harmonized Convolutional Calibration (SH-CC).
5. Isolates the building's eroded interior core (1.0m buffer) to return true surface albedo.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
import io
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple, NamedTuple

import numpy as np
from PIL import Image, ImageDraw
from shapely.geometry import Polygon

from openalbedo.core.geometry import erode_building_core, get_pole_of_inaccessibility
from openalbedo.core.radiometry import (
    inverse_srgb_linearization,
    rgb_to_relative_luminance,
    bonafoni_sekertekin_albedo,
    circular_averaging_kernel,
    detect_rayleigh_shadows,
    shadow_harmonized_calibration,
)
from openalbedo.ingestion.basemap import ESRIBasemapStreamer
from openalbedo.ingestion.stac import (
    OpenSTACClient,
    STACSearchQuery,
    STACItemSummary,
    PLANETARY_COMPUTER_STAC_URL,
    AWS_EARTH_SEARCH_URL,
)


class LiveCalibrationResult(NamedTuple):
    calibrated_albedo: float
    uncalibrated_rgb_luminance: float
    sentinel2_care_albedo: Optional[float]
    shadow_fraction: float
    calibration_mode: str            # "sentinel2_shcc_full" | "esri_linearized_radiometry_only"
    sentinel2_available: bool
    sentinel2_scenes: List[Dict[str, Any]]
    diagnostic_note: str
    patch_rgb_uint8: np.ndarray      # (256, 256, 3) real 30 cm imagery
    patch_png_base64: str            # Base64 PNG for instant UI preview


def _rasterize_building_core_mask(
    polygon: Polygon,
    center_lon: float,
    center_lat: float,
    patch_meters: float = 76.8,
    size_px: int = 256,
) -> np.ndarray:
    """
    Rasterizes the eroded interior core polygon onto the 256x256 metric patch grid
    so core albedo statistics exclude neighboring yards, roads, and roofs.
    """
    eroded = erode_building_core(polygon, erosion_distance_meters=1.0)
    target = eroded if (eroded is not None and not eroded.is_empty) else polygon

    lat_rad = math.radians(center_lat)
    m_per_lat = 111132.92 - 559.82 * math.cos(2.0 * lat_rad) + 1.175 * math.cos(4.0 * lat_rad)
    m_per_lon = 111412.84 * math.cos(lat_rad) - 93.5 * math.cos(3.0 * lat_rad)

    gsd = patch_meters / float(size_px)
    half_m = patch_meters * 0.5

    pts = []
    for lon, lat in target.exterior.coords:
        dx_m = (lon - center_lon) * m_per_lon
        dy_m = (lat - center_lat) * m_per_lat
        px = (dx_m + half_m) / gsd
        py = (half_m - dy_m) / gsd
        pts.append((px, py))

    mask_img = Image.new("L", (size_px, size_px), 0)
    if len(pts) >= 3:
        ImageDraw.Draw(mask_img).polygon(pts, fill=1, outline=1)
    mask = np.array(mask_img, dtype=bool)
    if not np.any(mask):
        # Fallback center pixel block if sub-pixel footprint
        c = size_px // 2
        mask[c - 3 : c + 3, c - 3 : c + 3] = True
    return mask


_CACHE_LOCK = threading.Lock()
_S2_WINDOW_CACHE: Dict[Tuple[str, float, float, float, float, int, int], np.ndarray] = {}
_STAC_SEARCH_CACHE: Dict[Tuple[Any, ...], Tuple[float, List[STACItemSummary]]] = {}


def _read_single_band_window(args: Tuple[str, str, Tuple[float, float, float, float], Tuple[int, int]]) -> Tuple[str, Optional[np.ndarray]]:
    key, href, bbox_wgs84, out_shape = args
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds
    from rasterio.enums import Resampling

    min_lon, min_lat, max_lon, max_lat = bbox_wgs84
    try:
        with rasterio.Env(
            GDAL_HTTP_TIMEOUT="10",
            GDAL_HTTP_MAX_RETRY="2",
            GDAL_HTTP_RETRY_DELAY="0.3",
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
            CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.TIF",
            # Fewer round trips: read the header in one go, merge neighbouring byte ranges.
            GDAL_INGESTED_BYTES_AT_OPEN="32768",
            GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
            GDAL_HTTP_MULTIPLEX="YES",
            VSI_CACHE="TRUE",
        ):
            with rasterio.open(href) as src:
                left, bottom, right, top = transform_bounds(
                    "EPSG:4326", src.crs, min_lon, min_lat, max_lon, max_lat
                )
                win = from_bounds(left, bottom, right, top, transform=src.transform)
                # Boundless reads go through a much slower virtual raster; only use them
                # when the area runs off the edge of the scene.
                inside = (win.col_off >= 0 and win.row_off >= 0
                          and win.col_off + win.width <= src.width and win.row_off + win.height <= src.height)
                arr = src.read(
                    1,
                    window=win,
                    out_shape=out_shape,
                    resampling=Resampling.bilinear,
                    boundless=not inside,
                    fill_value=0,
                ).astype(np.float64)
                arr = np.nan_to_num(arr / 10000.0, nan=0.0, posinf=1.0, neginf=0.0)
                return key, np.clip(arr, 0.0, 1.0)
    except Exception:
        # A transport/decode failure is missing data, not a valid zero-reflectance
        # observation. Callers must discard the whole scene when any band is absent.
        return key, None


def read_sentinel2_cog_window(
    item: STACItemSummary,
    bbox_wgs84: Tuple[float, float, float, float],
    out_shape: Tuple[int, int] = (256, 256),
) -> Optional[np.ndarray]:
    """
    Reads a windowed Sentinel-2 L2A Cloud-Optimized GeoTIFF patch concurrently across
    all 6 Bonafoni shortwave bands and returns the cached broadband albedo array.
    Returns None cleanly if rasterio/remote COG cannot be accessed.
    """
    required = ["blue", "green", "red", "nir", "swir16", "swir22"]
    if not all(k in item.band_urls and item.band_urls[k] for k in required):
        return None

    cache_key = (
        item.item_id,
        round(bbox_wgs84[0], 4),
        round(bbox_wgs84[1], 4),
        round(bbox_wgs84[2], 4),
        round(bbox_wgs84[3], 4),
        out_shape[0],
        out_shape[1],
    )
    with _CACHE_LOCK:
        cached = _S2_WINDOW_CACHE.get(cache_key)
        if cached is not None:
            return cached

    try:
        import rasterio  # noqa: F401
    except ImportError:
        return None

    bands_data: Dict[str, Optional[np.ndarray]] = {}
    tasks = [(k, item.band_urls[k], bbox_wgs84, out_shape) for k in required]

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for key, arr in pool.map(_read_single_band_window, tasks):
                bands_data[key] = arr
    except Exception:
        return None

    if len(bands_data) != len(required) or any(arr is None for arr in bands_data.values()):
        return None

    alb_arr = bonafoni_sekertekin_albedo(
        b2=bands_data["blue"],
        b3=bands_data["green"],
        b4=bands_data["red"],
        b8=bands_data["nir"],
        b11=bands_data["swir16"],
        b12=bands_data["swir22"],
    )
    with _CACHE_LOCK:
        if len(_S2_WINDOW_CACHE) > 96:
            _S2_WINDOW_CACHE.clear()
        _S2_WINDOW_CACHE[cache_key] = alb_arr
    return alb_arr


class LiveSatelliteFusionEngine:
    """
    Couples sub-meter ESRI RGB imagery with Sentinel-2 L2A CARE radiometry.
    """
    def __init__(
        self,
        basemap_streamer: Optional[ESRIBasemapStreamer] = None,
        stac_client: Optional[OpenSTACClient] = None,
    ):
        self.basemap = basemap_streamer or ESRIBasemapStreamer()
        self.stac = stac_client or OpenSTACClient(
            endpoint_url=PLANETARY_COMPUTER_STAC_URL,
            fallback_endpoint_url=AWS_EARTH_SEARCH_URL,
            timeout_seconds=10,
        )

    def _search_cached_stac(self, query: STACSearchQuery) -> List[STACItemSummary]:
        # The exact bbox is part of the identity: rounding to 0.01 degrees lets
        # distinct viewports in the same cell share scene metadata and stale albedo.
        key = (
            query.min_lon,
            query.min_lat,
            query.max_lon,
            query.max_lat,
            query.start_date,
            query.end_date,
            query.max_cloud_cover,
            query.limit,
        )
        now = time.time()
        with _CACHE_LOCK:
            cached = _STAC_SEARCH_CACHE.get(key)
            if cached is not None and (now - cached[0]) < 900.0:
                return cached[1]
        items = self.stac.search_sentinel2_passes(query, lambda_decay=0.05)
        if items:
            with _CACHE_LOCK:
                if len(_STAC_SEARCH_CACHE) >= 64:
                    _STAC_SEARCH_CACHE.pop(next(iter(_STAC_SEARCH_CACHE)), None)
                _STAC_SEARCH_CACHE[key] = (now, items)
        return items

    def sample_viewport_sentinel2_albedo(
        self,
        bbox: List[float],
        centroids: List[Tuple[float, float]],
        lookback_days: int = 45,
        reference_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Single-request live Sentinel-2 L2A viewport sampling: reads one 6-band COG window
        (B02,B03,B04,B08,B11,B12) in parallel covering the whole viewport bbox, and returns
        measured Bonafoni & Sekertekin (2020) broadband albedo per building centroid.
        """
        if not bbox or len(bbox) != 4 or not centroids:
            return {"available": False, "albedos": [None] * len(centroids)}

        min_lon, min_lat, max_lon, max_lat = bbox
        # Pad tiny viewports so rasterio window spans at least a few Sentinel-2 pixels
        if (max_lon - min_lon) < 0.002:
            mid_x = 0.5 * (min_lon + max_lon)
            min_lon, max_lon = mid_x - 0.001, mid_x + 0.001
        if (max_lat - min_lat) < 0.002:
            mid_y = 0.5 * (min_lat + max_lat)
            min_lat, max_lat = mid_y - 0.001, mid_y + 0.001

        end_dt = datetime.fromisoformat(reference_date) if reference_date else datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(days=lookback_days)
        query = STACSearchQuery(
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            start_date=start_dt.strftime("%Y-%m-%d"),
            end_date=end_dt.strftime("%Y-%m-%d"),
            max_cloud_cover=25.0,
            limit=2,
        )
        items = self._search_cached_stac(query)
        if not items:
            return {"available": False, "albedos": [None] * len(centroids)}

        grid: Optional[np.ndarray] = None
        used_item: Optional[STACItemSummary] = None
        for it in items[:2]:
            arr = read_sentinel2_cog_window(it, (min_lon, min_lat, max_lon, max_lat), out_shape=(96, 96))
            if arr is not None and float(np.mean(arr)) > 0.01:
                grid = arr
                used_item = it
                break

        if grid is None or used_item is None:
            return {"available": False, "albedos": [None] * len(centroids)}

        h_px, w_px = grid.shape
        sampled: List[Optional[float]] = []
        span_lon = max(1e-6, max_lon - min_lon)
        span_lat = max(1e-6, max_lat - min_lat)
        for lon, lat in centroids:
            if not (math.isfinite(lon) and math.isfinite(lat)):
                sampled.append(None)
                continue
            col = int(np.clip(round(((lon - min_lon) / span_lon) * (w_px - 1)), 0, w_px - 1))
            row = int(np.clip(round(((max_lat - lat) / span_lat) * (h_px - 1)), 0, h_px - 1))
            val = float(grid[row, col])
            sampled.append(round(float(np.clip(val, 0.08, 0.88)), 4) if 0.02 < val < 0.95 else None)

        return {
            "available": True,
            "albedos": sampled,
            "scene_id": used_item.item_id,
            "datetime": used_item.datetime_str,
            "cloud_cover_percent": round(used_item.cloud_cover_percent, 1),
        }

    def calibrate_building(
        self,
        polygon: Polygon,
        lookback_days: int = 45,
        reference_date: Optional[str] = None,
        attempt_sentinel2_cog: bool = True,
    ) -> LiveCalibrationResult:
        """
        Executes full radiometric calibration over a building footprint polygon (WGS84 lon/lat):
        1. Finds Pole of Inaccessibility (PIA) on eroded building core.
        2. Fetches centered 76.8m x 76.8m (256x256 px @ 30 cm GSD) ESRI World Imagery.
        3. Linearizes sRGB display values and extracts Rayleigh blue shadow mask.
        4. Queries Sentinel-2 L2A COGs via OpenSTAC + CARE recency weights if reachable.
        5. Runs SH-CC convolutional calibration and returns eroded core surface albedo.
        """
        eroded = erode_building_core(polygon, erosion_distance_meters=1.0)
        core_poly = eroded if (eroded is not None and not eroded.is_empty) else polygon
        center_lon, center_lat = get_pole_of_inaccessibility(core_poly, precision=1e-5)

        patch_meters = 76.8
        patch_img = self.basemap.fetch_centered_patch(
            center_lon=center_lon,
            center_lat=center_lat,
            patch_meters=patch_meters,
            zoom=19,
            output_pixels=256,
        )
        if patch_img is None:
            raise RuntimeError(
                f"Failed to download ESRI World Imagery tiles around ({center_lat:.5f}, {center_lon:.5f})."
            )

        raw_rgb = np.array(patch_img, dtype=np.uint8)
        rgb_linear = inverse_srgb_linearization(raw_rgb.astype(np.float64), gamma=2.2)
        r_lin = rgb_linear[:, :, 0]
        g_lin = rgb_linear[:, :, 1]
        b_lin = rgb_linear[:, :, 2]

        h_linear = rgb_to_relative_luminance(r_lin, g_lin, b_lin)

        # Core mask and Rayleigh shadow diagnostics
        core_mask = _rasterize_building_core_mask(
            polygon=polygon,
            center_lon=center_lon,
            center_lat=center_lat,
            patch_meters=patch_meters,
            size_px=256,
        )
        shadow_mask = detect_rayleigh_shadows(blue_band=b_lin, red_band=r_lin, tau_shadow=0.15)
        core_shadows = shadow_mask[core_mask] if np.any(core_mask) else shadow_mask.ravel()
        shadow_fraction = float(np.mean(core_shadows)) if core_shadows.size > 0 else 0.0

        lit_core = core_mask & (shadow_mask < 0.5)
        if np.any(lit_core):
            sample_mask = lit_core
        elif np.any(core_mask):
            sample_mask = core_mask
        else:
            sample_mask = np.ones((256, 256), dtype=bool)

        uncal_lum = float(np.median(h_linear[sample_mask])) if np.any(sample_mask) else float(np.median(h_linear))

        # Sentinel-2 L2A CARE lookup & COG window calibration
        s2_care_map: Optional[np.ndarray] = None
        scenes_used: List[Dict[str, Any]] = []

        if attempt_sentinel2_cog:
            end_dt = datetime.fromisoformat(reference_date) if reference_date else datetime.now(timezone.utc)
            start_dt = end_dt - timedelta(days=lookback_days)

            lat_rad = math.radians(center_lat)
            d_lat = (patch_meters * 0.5) / 111132.92
            d_lon = (patch_meters * 0.5) / (111412.84 * max(0.2, math.cos(lat_rad)))
            patch_bbox = (center_lon - d_lon, center_lat - d_lat, center_lon + d_lon, center_lat + d_lat)

            query = STACSearchQuery(
                min_lon=patch_bbox[0],
                min_lat=patch_bbox[1],
                max_lon=patch_bbox[2],
                max_lat=patch_bbox[3],
                start_date=start_dt.strftime("%Y-%m-%d"),
                end_date=end_dt.strftime("%Y-%m-%d"),
                max_cloud_cover=25.0,
                limit=3,
            )
            items = self._search_cached_stac(query)

            if items:
                weighted_sum = np.zeros((256, 256), dtype=np.float64)
                weight_total = 0.0
                # Top 2 freshest low-cloud CARE passes read concurrently keep latency ~2-4s
                for it in items[:2]:
                    alb_win = read_sentinel2_cog_window(it, patch_bbox, out_shape=(256, 256))
                    if alb_win is None:
                        # Circuit breaker: stop retrying if remote S3/COG host drops connection
                        break
                    if np.mean(alb_win) > 0.01:
                        w = max(1e-4, it.care_recency_weight)
                        weighted_sum += w * alb_win
                        weight_total += w
                        scenes_used.append({
                            "item_id": it.item_id,
                            "datetime": it.datetime_str,
                            "cloud_cover_percent": it.cloud_cover_percent,
                            "care_weight": round(it.care_recency_weight, 4),
                        })
                if weight_total > 0:
                    s2_care_map = weighted_sum / weight_total

        if s2_care_map is not None:
            # Radius 16 px @ 30 cm GSD ~ 10 m diameter matching Sentinel-2 PSF
            kc = circular_averaging_kernel(radius_pixels=16)
            calibrated_map = shadow_harmonized_calibration(
                high_res=h_linear,
                low_res=s2_care_map,
                blue_band=b_lin,
                red_band=r_lin,
                kernel=kc,
            )
            cal_sub = calibrated_map[sample_mask] if np.any(sample_mask) else calibrated_map.ravel()
            calibrated_albedo = float(np.clip(np.median(cal_sub), 0.05, 0.92))
            
            s2_sub = s2_care_map[core_mask] if np.any(core_mask) else s2_care_map.ravel()
            s2_care_scalar = float(np.median(s2_sub))
            cal_mode = "sentinel2_shcc_full"
            diag_note = f"Calibrated with {len(scenes_used)} Sentinel-2 L2A CARE pass(es) + 30cm ESRI SH-CC."
        else:
            calibrated_albedo = float(np.clip(uncal_lum, 0.05, 0.92))
            s2_care_scalar = None
            cal_mode = "esri_linearized_radiometry_only"
            diag_note = (
                "Calibrated from live 30cm ESRI World Imagery inverse-sRGB luminance & Rayleigh shadow mask "
                "(Sentinel-2 STAC/COG endpoint unreachable or no cloud-free scenes in window)."
            )

        # Encode 30 cm crop as base64 PNG for instant inspector UI display
        buf = io.BytesIO()
        patch_img.save(buf, format="PNG")
        png_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        return LiveCalibrationResult(
            calibrated_albedo=round(calibrated_albedo, 4),
            uncalibrated_rgb_luminance=round(uncal_lum, 4),
            sentinel2_care_albedo=round(s2_care_scalar, 4) if s2_care_scalar is not None else None,
            shadow_fraction=round(shadow_fraction, 3),
            calibration_mode=cal_mode,
            sentinel2_available=s2_care_map is not None,
            sentinel2_scenes=scenes_used,
            diagnostic_note=diag_note,
            patch_rgb_uint8=raw_rgb,
            patch_png_base64=png_b64,
        )
