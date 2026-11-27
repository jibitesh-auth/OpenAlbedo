"""
Public High-Resolution Basemap Streamer (ESRI World Imagery).

Fetches public sub-meter optical tiles (30 cm - 50 cm resolution at Zoom 18-19)
without commercial satellite tasking paywalls.
Computes slippy map tile coordinates and stitches tiles across building bounding boxes.
"""

from concurrent.futures import ThreadPoolExecutor
import math
import threading
from typing import Tuple, List, Optional
import io
import requests
from PIL import Image


# Public ESRI World Imagery XYZ Tile Endpoint
ESRI_WORLD_IMAGERY_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"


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
        Zoom 18 ~ 0.59 m/pixel at equator.
        Zoom 19 ~ 0.30 m/pixel at equator (true sub-meter rooftop resolution).
        """
        url = self.base_url.format(z=zoom, y=y, x=x)
        try:
            resp = self._get_session().get(url, timeout=self.timeout_seconds)
            if resp.status_code == 200:
                return Image.open(io.BytesIO(resp.content)).convert("RGB")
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
                if tile is not None:
                    mosaic.paste(tile, ((tx - tx_min) * 256, (ty - ty_min) * 256))
                    tiles_fetched += 1

        if tiles_fetched == 0:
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
