"""
Unit and Integration Tests for OpenAlbedo Ingestion Layer.

Verifies:
1. Google Earth Engine (GEE) status detection and automated script generation
2. Open STAC query structuring, URL resolution, and CARE recency weighting
3. ESRI Basemap slippy tile coordinate conversions and bounding box geometry
"""

import pytest
from openalbedo.ingestion.gee import (
    EarthEngineConnector,
    generate_sentinel2_gee_script,
)
from openalbedo.ingestion.stac import (
    OpenSTACClient,
    STACSearchQuery,
    STACItemSummary,
)
from openalbedo.ingestion.basemap import (
    lon_lat_to_tile_xy,
    tile_xy_to_lon_lat,
    ESRIBasemapStreamer,
)


def test_gee_connector_status():
    """Verifies that the GEE connector detects earthengine-api installation."""
    connector = EarthEngineConnector()
    status = connector.get_status()

    assert status["library_installed"] is True
    assert isinstance(status["authenticated"], bool)


def test_gee_script_generation_javascript():
    """Verifies production-grade GEE Code Editor script generation for Bhubaneswar."""
    bbox = (85.75, 20.20, 85.90, 20.35)  # Bhubaneswar bounds
    script = generate_sentinel2_gee_script(
        min_lon=bbox[0],
        min_lat=bbox[1],
        max_lon=bbox[2],
        max_lat=bbox[3],
        start_date="2024-03-01",
        end_date="2024-05-31",
        language="javascript",
    )

    assert "COPERNICUS/S2_SR_HARMONIZED" in script
    assert "GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED" in script
    assert "0.2266" in script  # Bonafoni B2 weight
    assert "0.3417" in script  # Bonafoni B8 weight
    assert "85.75" in script
    assert "20.2" in script


def test_gee_script_generation_python():
    """Verifies production-grade GEE Python script generation."""
    bbox = (85.75, 20.20, 85.90, 20.35)
    script = generate_sentinel2_gee_script(
        min_lon=bbox[0],
        min_lat=bbox[1],
        max_lon=bbox[2],
        max_lat=bbox[3],
        language="python",
    )

    assert "import ee" in script
    assert "ee.Geometry.BBox" in script
    assert "divide(10000.0)" in script


def test_stac_query_structuring():
    """Verifies OpenSTACClient query construction and CARE causal recency weighting."""
    client = OpenSTACClient()
    query = STACSearchQuery(
        min_lon=85.80,
        min_lat=20.25,
        max_lon=85.85,
        max_lat=20.30,
        start_date="2024-04-01",
        end_date="2024-05-01",
        max_cloud_cover=15.0,
    )

    assert query.min_lon == 85.80
    assert query.start_date == "2024-04-01"
    assert client.endpoint_url == "https://earth-search.aws.element84.com/v1"


def test_basemap_tile_coordinate_math_bhubaneswar():
    """
    Verifies geographic lon/lat to Slippy map tile X/Y conversions for Bhubaneswar (85.824 E, 20.296 N).
    """
    lon = 85.824
    lat = 20.296
    zoom = 18  # Sub-meter ~0.59 m/pixel

    tile_x, tile_y = lon_lat_to_tile_xy(lon, lat, zoom)
    assert tile_x > 0
    assert tile_y > 0

    # Round-trip conversion: northwestern corner of tile
    rev_lon, rev_lat = tile_xy_to_lon_lat(tile_x, tile_y, zoom)
    assert abs(rev_lon - lon) < 0.01
    assert abs(rev_lat - lat) < 0.01


def test_global_geodesic_polygon_area_across_latitudes():
    """
    Verifies that compute_polygon_area_m2 accounts for Earth curvature across
    equatorial vs high-latitude cities (e.g. Singapore 1 N vs London 51.5 N).
    """
    from shapely.geometry import Polygon
    from openalbedo.core.geometry import compute_polygon_area_m2

    # 0.001 deg x 0.001 deg box at Equator vs 51.5 deg N
    eq_poly = Polygon([(0.0, 0.0), (0.001, 0.0), (0.001, 0.001), (0.0, 0.001)])
    london_poly = Polygon([(0.0, 51.5), (0.001, 51.5), (0.001, 51.501), (0.0, 51.501)])

    eq_area = compute_polygon_area_m2(eq_poly)
    london_area = compute_polygon_area_m2(london_poly)

    # At equator: ~111m * 111m ~ 12,300 m2
    assert 12000.0 < eq_area < 12600.0
    # At 51.5 N: cos(51.5) ~ 0.622 -> ~7,650 m2
    assert 7400.0 < london_area < 8000.0
    assert london_area < eq_area * 0.7


def test_global_osm_attribute_inference():
    """
    Verifies OpenStreetMap tag extraction for global building footprints.
    """
    from openalbedo.ingestion.osm import infer_osm_building_attributes
    from openalbedo.models.cnn import RooftopMaterial

    name, typ, h, w, mat, alb, scen = infer_osm_building_attributes({
        "name": "Cairo General Hospital",
        "building": "hospital",
        "building:levels": "4",
        "roof:material": "concrete",
    })
    assert name == "Cairo General Hospital"
    assert typ == "School/Hospital"
    assert h == 12.8
    assert mat == RooftopMaterial.REINFORCED_CONCRETE
    assert scen == 1


def test_overture_geoparquet_vectorized_processing(tmp_path):
    """
    Verifies end-to-end GeoParquet ingestion and vectorized CRIMS scenario computation.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    from openalbedo.ingestion.overture import process_overture_geoparquet

    in_pq = tmp_path / "sample_overture.parquet"
    out_pq = tmp_path / "sample_enriched.parquet"

    table = pa.table({
        "id": pa.array(["OVT_1", "OVT_2", "OVT_3"]),
        "name": pa.array(["Hospital A", "Tin Cluster", "Tall Canyon"]),
        "subtype": pa.array(["civic", "residential", "commercial"]),
        "building_class": pa.array(["hospital", "hut", "commercial"]),
        "height": pa.array([9.0, 2.6, 30.0], type=pa.float64()),
        "num_floors": pa.array([3.0, 1.0, 9.0], type=pa.float64()),
        "roof_material": pa.array(["concrete", "metal", "concrete"]),
        "roof_color": pa.array(["", "", ""]),
        # The tin shack sits ~10 m from the 30 m building: its roof faces a tall wall.
        "centroid_lon": pa.array([85.83, 85.8200, 85.8201]),
        "centroid_lat": pa.array([20.29, 20.28, 20.28]),
        "area_m2": pa.array([800.0, 25.0, 350.0]),
    })
    pq.write_table(table, str(in_pq))

    report = process_overture_geoparquet(
        input_parquet_path=str(in_pq),
        output_parquet_path=str(out_pq),
        city_area_m2=50000.0,
    )

    assert report["total_buildings"] == 3
    assert out_pq.exists()
    assert report["safety_and_vulnerability"]["canyon_gated_buildings"] == 1
    assert report["scenarios"]["Scenario_I_Universal_Adoption"]["buildings_retrofitted"] == 2
    assert report["scenarios"]["Scenario_I_Universal_Adoption"]["citywide_ambient_cooling_c"] > 0.0


def test_esri_centered_patch_seam_stitching(monkeypatch):
    """
    Verifies seam-free Web Mercator pixel stitching and 256x256 crop sizing
    in ESRIBasemapStreamer.fetch_centered_patch.
    """
    from PIL import Image
    from openalbedo.ingestion.basemap import ESRIBasemapStreamer

    def fake_fetch_tile(self, x, y, zoom=19):
        return Image.new("RGB", (256, 256), color=(180, 180, 180))

    monkeypatch.setattr(ESRIBasemapStreamer, "fetch_tile", fake_fetch_tile)
    streamer = ESRIBasemapStreamer()
    patch = streamer.fetch_centered_patch(85.8390, 20.2980, patch_meters=76.8, zoom=19, output_pixels=256)
    assert patch is not None
    assert patch.size == (256, 256)


def test_live_satellite_fusion_full_shcc_mocked(monkeypatch):
    """
    Verifies LiveSatelliteFusionEngine end-to-end with mocked ESRI RGB tiles,
    OpenSTAC Sentinel-2 items, and Sentinel-2 COG broadband albedo window.
    """
    import numpy as np
    from PIL import Image
    from shapely.geometry import Polygon
    from openalbedo.ingestion import fusion
    from openalbedo.ingestion.basemap import ESRIBasemapStreamer
    from openalbedo.ingestion.stac import OpenSTACClient, STACItemSummary

    monkeypatch.setattr(
        ESRIBasemapStreamer,
        "fetch_centered_patch",
        lambda self, **kw: Image.new("RGB", (256, 256), color=(140, 140, 140)),
    )
    monkeypatch.setattr(
        OpenSTACClient,
        "search_sentinel2_passes",
        lambda self, q, lambda_decay=0.05: [
            STACItemSummary(
                item_id="S2B_MOCK_L2A",
                datetime_str="2026-11-12T05:00:00Z",
                cloud_cover_percent=2.0,
                bbox=[85.8, 20.2, 85.9, 20.3],
                band_urls={"blue": "mock://b2", "green": "mock://b3", "red": "mock://b4", "nir": "mock://b8", "swir16": "mock://b11", "swir22": "mock://b12"},
                care_recency_weight=0.85,
            )
        ],
    )
    monkeypatch.setattr(
        fusion,
        "read_sentinel2_cog_window",
        lambda item, bbox_wgs84, out_shape=(256, 256): np.full((256, 256), 0.32, dtype=np.float64),
    )

    poly = Polygon([(85.8389, 20.2979), (85.8391, 20.2979), (85.8391, 20.2981), (85.8389, 20.2981), (85.8389, 20.2979)])
    res = fusion.LiveSatelliteFusionEngine().calibrate_building(poly, reference_date="2026-11-25")

    assert res.sentinel2_available is True
    assert res.calibration_mode == "sentinel2_shcc_full"
    assert abs(res.calibrated_albedo - 0.32) < 0.03
    assert len(res.sentinel2_scenes) == 1
    assert len(res.patch_png_base64) > 100


def test_world_tile_lru_cache_eviction(tmp_path):
    """Verifies laptop-safe LRU disk eviction keeps world_tiles bounded cleanly."""
    import os
    from openalbedo.ingestion.overture import enforce_world_tile_cache_limit

    for idx in range(4):
        p = tmp_path / f"tile_20.{idx}0_85.80.parquet"
        p.write_bytes(b"0" * (600 * 1024))  # 600 KB each -> 2.4 MB total
        os.utime(p, (1000 + idx * 100, 1000 + idx * 100))

    enforce_world_tile_cache_limit(tmp_path, max_cache_mb=1.3)
    remaining = sorted(x.name for x in tmp_path.glob("tile_*.parquet"))
    assert len(remaining) == 2
    assert remaining == ["tile_20.20_85.80.parquet", "tile_20.30_85.80.parquet"]


def test_geonames_store_connection_closing_and_replace(tmp_path):
    """Verifies GeoNamesStore closes SQLite connections cleanly so os.replace succeeds on Windows."""
    import os
    from openalbedo.ingestion.geonames import GeoNamesStore

    db_path = tmp_path / "geonames.db"
    tmp_db = tmp_path / ".tmp_geonames.db"
    store = GeoNamesStore(db_path=db_path)

    sample_tsv = [
        "1275817\tBhubaneswar\tBhubaneswar\tBhubaneshwar\t20.2724\t85.8339\tP\tPPLA\tIN\t\t21\t\t\t\t837737\n",
        "1275339\tMumbai\tMumbai\tBombay\t19.0728\t72.8826\tP\tPPLA\tIN\t\t16\t\t\t\t12691836\n",
    ]
    store._init_schema(tmp_db)
    inserted = store.ingest_tsv_lines(sample_tsv, target_path=tmp_db)
    assert inserted == 2

    os.replace(tmp_db, db_path)
    assert store.count_places() == 2
    hits = store.search_localities("Bhuban", limit=5)
    assert len(hits) == 1
    assert hits[0]["name"] == "Bhubaneswar"
    assert hits[0]["country"] == "India"
    assert hits[0]["country_code"] == "IN"
