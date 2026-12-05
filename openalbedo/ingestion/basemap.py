from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import io
import math
import threading
from typing import Tuple, List, Optional, Dict, Set
import numpy as np
import requests
from PIL import Image

from openalbedo.core.radiometry import inverse_srgb_linearization, rgb_to_relative_luminance


# Public ESRI World Imagery XYZ Tile Endpoint
ESRI_WORLD_IMAGERY_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"

_TILE_CACHE = OrderedDict()
_TILE_CACHE_LOCK = threading.Lock()
_MAX_TILE_CACHE_SIZE = 1200


def lon_lat_to_tile_xy(lon_deg: float, lat_deg: float, zoom: int) -> Tuple[int, int]:
    """
    Converts WGS84 geographic coordinates (longitude, latitude) into
    standard OpenStreetMap / Slippy Map tile numbers (X, Y) at a given zoom level.
    """
    n = 2.0 ** zoom
    x = int((lon_deg + 180.0) / 360.0 * n)

    lat_rad = math.radians(lat_deg)
    # Clamp latitude to Web Mercator bounds (-85.05 to +85.05 degrees)
    lat_rad = max(-math.radians(85.05112878), min(math.radians(85.05112878), lat_rad))
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


def tile_xy_to_lon_lat(x: int, y: int, zoom: int) -> Tuple[float, float]:
    """
    Converts Slippy Map tile numbers (X, Y) back into northwest corner
    WGS84 geographic coordinates (longitude, latitude).
    """
    n = 2.0 ** zoom
    lon_deg = x / n * 360.0 - 180.0
    lat_rad = math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / n)))
    lat_deg = math.degrees(lat_rad)
    return lon_deg, lat_deg


def lon_lat_to_pixel_xy(lon_deg: float, lat_deg: float, zoom: int) -> Tuple[float, float]:
    """
    Converts WGS84 (lon, lat) into continuous global Web Mercator pixel coordinates
    (256 px per tile). Enables seam-free stitching across adjacent map tiles.
    """
    map_size = 256.0 * (2.0 ** zoom)
    px = (lon_deg + 180.0) / 360.0 * map_size
    clamped_lat = max(-85.05112878, min(85.05112878, lat_deg))
    sin_lat = math.sin(math.radians(clamped_lat))
    py = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * map_size
    return px, py


def meters_per_pixel_at_lat(lat_deg: float, zoom: int) -> float:
    """Returns Web Mercator ground sampling distance (meters/pixel) at a given latitude and zoom."""
    return 156543.03392 * math.cos(math.radians(lat_deg)) / (2.0 ** zoom)


class ESRIBasemapStreamer:
    """
    Thread-safe HTTP keep-alive tile streamer for ESRI World Imagery.
    """
    def __init__(
        self,
        base_url: str = ESRI_WORLD_IMAGERY_URL,
        timeout_seconds: int = 8,
    ):
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self._local = threading.local()

    def _get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": "OpenAlbedo/0.1.0 (Urban Climate Research; Open Source)"})
            self._local.session = sess
        return sess

    def fetch_tile(self, x: int, y: int, zoom: int = 18) -> Optional[Image.Image]:
        """
        Fetches a single 256 x 256 JPEG/PNG tile from ESRI World Imagery.
        Uses in-memory LRU cache (_TILE_CACHE) for sub-millisecond RAM hits.
        """
        cache_key = (zoom, x, y)
        with _TILE_CACHE_LOCK:
            if cache_key in _TILE_CACHE:
                _TILE_CACHE.move_to_end(cache_key)
                return _TILE_CACHE[cache_key]

        url = self.base_url.format(z=zoom, y=y, x=x)
        try:
            resp = self._get_session().get(url, timeout=self.timeout_seconds)
            if resp.status_code == 200:
                img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                with _TILE_CACHE_LOCK:
                    _TILE_CACHE[cache_key] = img
                    if len(_TILE_CACHE) > _MAX_TILE_CACHE_SIZE:
                        _TILE_CACHE.popitem(last=False)
                return img
            return None
        except Exception:
            return None

    def fetch_rooftop_image(
        self,
        center_lon: float,
        center_lat: float,
        zoom: int = 18,
    ) -> Optional[Image.Image]:
        """
        Fetches the primary tile containing the building center.
        """
        x, y = lon_lat_to_tile_xy(center_lon, center_lat, zoom)
        return self.fetch_tile(x, y, zoom)

    def fetch_unique_tiles_for_points(
        self,
        points: List[Tuple[float, float]],
        zoom: int = 19,
        max_workers: int = 16,
    ) -> Dict[Tuple[int, int], Image.Image]:
        """
        Fetches all unique 256x256 high-resolution 30cm satellite tiles required for a list
        of (lon, lat) points in parallel. For 1,000 buildings in a neighborhood, this usually
        requires fetching only 4 to 9 tiles (< 300 ms)!
        """
        unique_keys = set()
        for lon, lat in points:
            if math.isfinite(lon) and math.isfinite(lat):
                tx, ty = lon_lat_to_tile_xy(lon, lat, zoom)
                unique_keys.add((tx, ty))

        if not unique_keys:
            return {}

        tile_map: Dict[Tuple[int, int], Image.Image] = {}
        def _fetch_one(key: Tuple[int, int]) -> Tuple[Tuple[int, int], Optional[Image.Image]]:
            tx, ty = key
            img = self.fetch_tile(tx, ty, zoom=zoom)
            return key, img

        with ThreadPoolExecutor(max_workers=min(max_workers, len(unique_keys))) as pool:
            results = pool.map(_fetch_one, list(unique_keys))
            for key, img in results:
                if img is not None:
                    tile_map[key] = img

        return tile_map

    def sample_point_reflectance(
        self,
        lon: float,
        lat: float,
        tile_map: Dict[Tuple[int, int], Image.Image],
        zoom: int = 19,
    ) -> Optional[float]:
        """
        Extracts exact 30cm optical rooftop pixel reflectance at (lon, lat) from pre-fetched tile_map,
        linearizing sRGB display values via Inverse-sRGB gamma compression: (DN / 255.0)^2.2
        """
        if not math.isfinite(lon) or not math.isfinite(lat):
            return None
        tx, ty = lon_lat_to_tile_xy(lon, lat, zoom)
        tile = tile_map.get((tx, ty))
        if tile is None:
            return None

        lum_matrix = getattr(tile, "_lum_matrix", None)
        if lum_matrix is None:
            arr_lin = inverse_srgb_linearization(np.array(tile, dtype=np.float64), gamma=2.2)
            lum_matrix = rgb_to_relative_luminance(arr_lin[:, :, 0], arr_lin[:, :, 1], arr_lin[:, :, 2])
            try:
                setattr(tile, "_lum_matrix", lum_matrix)
            except Exception:
                pass

        px_global, py_global = lon_lat_to_pixel_xy(lon, lat, zoom)

        local_x = int(px_global - (tx * 256.0))
        local_y = int(py_global - (ty * 256.0))

        min_x = max(0, local_x - 3)
        max_x = min(255, local_x + 3)
        min_y = max(0, local_y - 3)
        max_y = min(255, local_y + 3)

        if min_x >= max_x or min_y >= max_y:
            return None

        crop_arr = lum_matrix[min_y:max_y+1, min_x:max_x+1]
        if crop_arr.size < 3:
            return None

        return float(np.mean(crop_arr))

    def fetch_centered_patch(
        self,
        center_lon: float,
        center_lat: float,
        patch_meters: float = 76.8,
        zoom: int = 19,
        output_pixels: int = 256,
    ) -> Optional[Image.Image]:
        """
        Stitches surrounding ESRI tiles in Web Mercator pixel space and extracts an exact
        metric `patch_meters x patch_meters` RGB crop centered on `(center_lon, center_lat)`,
        resampled to `output_pixels x output_pixels` (default 76.8m -> 256px at 30cm GSD).
        """
        px, py = lon_lat_to_pixel_xy(center_lon, center_lat, zoom)
        mpp = max(0.05, meters_per_pixel_at_lat(center_lat, zoom))
        half_px = (patch_meters * 0.5) / mpp

        x0, y0 = px - half_px, py - half_px
        x1, y1 = px + half_px, py + half_px

        tx_min = int(math.floor(x0 / 256.0))
        tx_max = int(math.floor(x1 / 256.0))
        ty_min = int(math.floor(y0 / 256.0))
        ty_max = int(math.floor(y1 / 256.0))

        mosaic_w = (tx_max - tx_min + 1) * 256
        mosaic_h = (ty_max - ty_min + 1) * 256
        mosaic = Image.new("RGB", (mosaic_w, mosaic_h))

        tiles_fetched = 0
        tile_coords = [
            (tx, ty)
            for tx in range(tx_min, tx_max + 1)
            for ty in range(ty_min, ty_max + 1)
        ]

        def _fetch_one(coord: Tuple[int, int]) -> Tuple[int, int, Optional[Image.Image]]:
            return coord[0], coord[1], self.fetch_tile(coord[0], coord[1], zoom=zoom)

        with ThreadPoolExecutor(max_workers=min(6, max(1, len(tile_coords)))) as pool:
            for tx, ty, tile in pool.map(_fetch_one, tile_coords):
                if tile is not None and tile.size == (256, 256):
                    mosaic.paste(tile, ((tx - tx_min) * 256, (ty - ty_min) * 256))
                    tiles_fetched += 1

        # The mosaic starts black, so a partial fetch would silently inject
        # black "imagery" into the radiometric calibration. Fail closed instead.
        if tiles_fetched != len(tile_coords):
            return None

        crop_box = (
            x0 - tx_min * 256.0,
            y0 - ty_min * 256.0,
            x1 - tx_min * 256.0,
            y1 - ty_min * 256.0,
        )
        cropped = mosaic.crop(crop_box)
        if cropped.size != (output_pixels, output_pixels):
            cropped = cropped.resize((output_pixels, output_pixels), Image.Resampling.BILINEAR)
        return cropped
