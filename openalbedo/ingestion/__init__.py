"""
OpenAlbedo Satellite, Building Footprint & Basemap Ingestion Layer.

Implements the Dual-Engine + Global Open Data Architecture:
1. GEE Connector: Cloud-native planetary processing for Google Cloud users
2. Open STAC Connector: Zero-credential client streaming Sentinel-2 COGs
3. Sub-Meter Basemap Streamer: Public ESRI World Imagery (30 cm - 50 cm) XYZ tiles
4. Global OSM Client: Live Nominatim & Overpass building footprints worldwide
5. Overture GeoParquet Engine: High-throughput citywide footprint ingestion
"""

from .gee import (
    EarthEngineConnector,
    generate_sentinel2_gee_script,
)
from .stac import (
    OpenSTACClient,
    STACSearchQuery,
    STACItemSummary,
)
from .basemap import (
    ESRIBasemapStreamer,
    lon_lat_to_tile_xy,
    tile_xy_to_lon_lat,
    lon_lat_to_pixel_xy,
)
from .fusion import (
    LiveSatelliteFusionEngine,
    LiveCalibrationResult,
    read_sentinel2_cog_window,
)
from .osm import (
    GlobalOSMClient,
    CityLocation,
    OSMBuildingFootprint,
    infer_osm_building_attributes,
)
from .overture import (
    BHUBANESWAR_BBOX,
    download_overture_buildings_geoparquet,
    process_overture_geoparquet,
)

__all__ = [
    "EarthEngineConnector",
    "generate_sentinel2_gee_script",
    "OpenSTACClient",
    "STACSearchQuery",
    "STACItemSummary",
    "ESRIBasemapStreamer",
    "lon_lat_to_tile_xy",
    "tile_xy_to_lon_lat",
    "lon_lat_to_pixel_xy",
    "LiveSatelliteFusionEngine",
    "LiveCalibrationResult",
    "read_sentinel2_cog_window",
    "GlobalOSMClient",
    "CityLocation",
    "OSMBuildingFootprint",
    "infer_osm_building_attributes",
    "BHUBANESWAR_BBOX",
    "download_overture_buildings_geoparquet",
    "process_overture_geoparquet",
]
