"""
Automated Integration Tests for OpenAlbedo FastAPI Service.

Verifies:
1. Health and root discovery endpoints
2. Material prior registry endpoint
3. Single building simulation (Bhubaneswar benchmark via REST API)
4. Batch portfolio simulation and Scenarios I, II, III generation
"""

import pytest
from fastapi.testclient import TestClient

from openalbedo.api.app import app


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_root_endpoint(client):
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["platform"] == "OpenAlbedo"
    assert "Ankita Singh" in data["founders"]
    assert "Jibitesh Kumar Mishra" in data["founders"]


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_materials_endpoint(client):
    response = client.get("/api/v1/materials")
    assert response.status_code == 200
    materials = response.json()
    assert len(materials) >= 5

    names = [m["material"] for m in materials]
    assert "Reinforced Concrete Slab" in names
    assert "Corrugated Industrial Metal" in names
    assert "Green / Vegetated Roof" in names


def test_simulate_single_building_api(client):
    """
    Tests POST /api/v1/simulate/building with the Bhubaneswar field benchmark dwelling:
    Uninsulated corrugated tin roof (albedo = 0.18) during 41.5 C heatwave.
    """
    payload = {
        "building_id": "BHU_TIN_01",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[0.0, 0.0], [5.0, 0.0], [5.0, 4.0], [0.0, 4.0], [0.0, 0.0]]],  # 20 m2
        },
        "height_m": 2.6,
        "street_width_m": 15.0,
        "observed_albedo": 0.18,
        "override_material": "Corrugated Industrial Metal",
        "t_amb": 41.5,
        "rh_amb": 55.0,
        "i_solar": 920.0,
        "ach": 3.0,
    }

    response = client.post("/api/v1/simulate/building", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["building_id"] == "BHU_TIN_01"
    assert data["material"] == "Corrugated Industrial Metal"
    assert pytest.approx(data["roof_area_m2"]) == 20.0
    # Modeled indoor air temperature reaches ~57.8 C
    assert pytest.approx(data["baseline_indoor_temp_c"], abs=1.5) == 57.8
    # Cool roof relief drops dry-bulb by ~10.7 C
    assert pytest.approx(data["indoor_dry_bulb_relief_c"], abs=1.5) == 10.7
    assert data["effective_cool_area_m2"] > 0.0


def test_simulate_batch_and_scenarios_api(client):
    """
    Tests POST /api/v1/simulate/batch across a sample portfolio of 5 buildings
    and asserts proper generation of Scenarios I, II, and III.
    """
    buildings = [
        # Large warehouse (500 m2)
        {
            "building_id": "WAREHOUSE_01",
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [25, 0], [25, 20], [0, 20], [0, 0]]]},
            "height_m": 8.0,
            "street_width_m": 20.0,
            "observed_albedo": 0.20,
            "override_material": "Reinforced Concrete Slab",
        },
        # High heat stress small informal tin shack (25 m2)
        {
            "building_id": "TIN_SHACK_01",
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [5, 0], [5, 5], [0, 5], [0, 0]]]},
            "height_m": 2.4,
            "street_width_m": 10.0,
            "observed_albedo": 0.15,
            "override_material": "Corrugated Industrial Metal",
        },
        # Moderate residential (100 m2)
        {
            "building_id": "HOUSE_01",
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]},
            "height_m": 4.0,
            "street_width_m": 12.0,
            "observed_albedo": 0.22,
            "override_material": "Reinforced Concrete Slab",
        },
        # Living green roof (already cool)
        {
            "building_id": "ECO_GARDEN_01",
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]},
            "height_m": 6.0,
            "street_width_m": 15.0,
            "observed_albedo": 0.18,
            "override_material": "Green / Vegetated Roof",
        },
        # Low roof facing 33 m buildings across a 5 m lane: roof sky view 0.08 -> gated
        {
            "building_id": "CANYON_BLD_01",
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [8, 0], [8, 8], [0, 8], [0, 0]]]},
            "height_m": 3.0,
            "neighbour_height_m": 33.0,
            "street_width_m": 5.0,
            "observed_albedo": 0.20,
            "override_material": "Reinforced Concrete Slab",
        },
    ]

    payload = {
        "buildings": buildings,
        "city_area_m2": 50000.0,
    }

    response = client.post("/api/v1/simulate/batch", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["total_buildings"] == 5
    assert len(data["results"]) == 5

    # Check scenarios
    scenarios = data["scenarios"]
    assert "Scenario_I" in scenarios
    assert "Scenario_II" in scenarios
    assert "Scenario_III" in scenarios

    # Scenario I converts only eligible roofs (green-roof and canyon-gated excluded)
    assert scenarios["Scenario_I"]["buildings_retrofitted_count"] == 3

    # Scenario II prioritizes largest roof (WAREHOUSE_01)
    assert "WAREHOUSE_01" in scenarios["Scenario_II"]["target_buildings_ids"]

    # Scenario III prioritizes highest wet-bulb stress (TIN_SHACK_01)
    assert "TIN_SHACK_01" in scenarios["Scenario_III"]["target_buildings_ids"]


def test_dashboard_and_static_assets(client):
    """
    Verifies that the OpenAlbedo 3D WebGL Dashboard HTML and its static
    assets (CSS, JS, and Bhubaneswar testbed data) are served correctly.
    """
    # 1. Explorer: the area-analysis workspace, plus the full research workspace
    simple = client.get("/explorer")
    assert simple.status_code == 200
    assert "data-explorer" in simple.text
    assert "/static/js/explorer.js" in simple.text
    assert "logo-wordmark-light.png" in simple.text

    # The old research console moved behind sign-in; /explorer/advanced now points to Deep Explorer.
    assert client.get("/explorer/advanced", follow_redirects=False).headers["location"] == "/explorer/deep"
    response = client.get("/explorer/legacy", follow_redirects=False)
    assert response.status_code == 302 and response.headers["location"].startswith("/signin")
    from pathlib import Path

    legacy = (Path(__file__).resolve().parents[1] / "openalbedo/web/templates/index.html").read_text(encoding="utf-8")
    for marker in ("OpenAlbedo", "Global City Explorer", "city-search-input", "slider-rhamb", "bhubaneswar_data.js", "dashboard.js"):
        assert marker in legacy

    # Verify legacy /dashboard redirects to /explorer
    res_dash = client.get("/dashboard", follow_redirects=False)
    assert res_dash.status_code == 301
    assert res_dash.headers["location"] == "/explorer"

    # 2. CSS Stylesheet
    res_css = client.get("/static/css/style.css")
    assert res_css.status_code == 200
    assert "glass-panel" in res_css.text

    # 3. Testbed GeoJSON JS
    res_data = client.get("/static/js/bhubaneswar_data.js")
    assert res_data.status_code == 200
    assert "BHUBANESWAR_BUILDINGS" in res_data.text
    assert "BBSR_001" in res_data.text

    # 4. Dashboard Controller JS
    res_js = client.get("/static/js/dashboard.js")
    assert res_js.status_code == 200
    assert "maplibregl.Map" in res_js.text
    assert "/api/v1/explore/area" in res_js.text
    assert "bhubaneswar-3d-buildings" in res_js.text

    # 5. Official Logo1 Assets & Citywide Report Page
    res_logo_icon = client.get("/static/img/logo-icon.png")
    assert res_logo_icon.status_code == 200
    res_logo_wm = client.get("/static/img/logo-wordmark-dark.png")
    assert res_logo_wm.status_code == 200
    assert "logo-wordmark-dark.png" in legacy

    res_report_html = client.get("/reports/bhubaneswar")
    assert res_report_html.status_code == 200
    assert "Bhubaneswar Citywide Heat Relief" in res_report_html.text

    # Verify legacy /report redirects to /reports/bhubaneswar
    res_legacy_report = client.get("/report", follow_redirects=False)
    assert res_legacy_report.status_code == 301
    assert res_legacy_report.headers["location"] == "/reports/bhubaneswar"

    assert "btn-basemap-sat" in legacy
    assert "btn-calibrate-live" in legacy
    assert "btn-gee-modal" in legacy

    res_report_json = client.get("/api/v1/reports/bhubaneswar")
    assert res_report_json.status_code == 200
    assert res_report_json.json()["total_buildings"] >= 128421

    # Verify free OpenFreeMap global vector style & zero CartoDB API-key watermark URLs
    assert "cartocdn.com" not in res_js.text
    assert "tiles.openfreemap.org/styles/liberty" in res_js.text

    # Verify BYO-GEE Exporter Endpoint
    res_gee = client.get("/api/v1/gee/script?min_lon=2.34&min_lat=48.85&max_lon=2.36&max_lat=48.86&language=javascript")
    assert res_gee.status_code == 200
    assert "COPERNICUS/S2_SR_HARMONIZED" in res_gee.json()["script"]


def test_vector_batch_explore_endpoint(client):
    """Verifies instant global vector-tile polygon evaluation (Polygon + MultiPolygon)."""
    payload = {
        "features": [
            {
                "building_id": "vec_01",
                "height_m": 6.5,
                "name": "Village School",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[85.8300, 20.2890], [85.8302, 20.2890], [85.8302, 20.2892], [85.8300, 20.2892], [85.8300, 20.2890]]]
                }
            },
            {
                "building_id": "vec_02",
                "height_m": 12.0,
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [
                        [[[85.8310, 20.2895], [85.8312, 20.2895], [85.8312, 20.2897], [85.8310, 20.2897], [85.8310, 20.2895]]]
                    ]
                }
            }
        ],
        "t_amb": 41.5,
        "rh_amb": 55.0,
        "i_solar": 920.0,
        "target_albedo": 0.72,
        "use_live_sentinel2": False
    }
    res = client.post("/api/v1/explore/vector-batch", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["meta"]["buildings_count"] == 2
    assert data["meta"]["source"] == "openfreemap_vector_3d"
    props = data["features"][0]["properties"]
    assert props["area_m2"] > 100.0
    assert props["t_in_base"] > props["t_in_cool"]


def test_global_explorer_endpoints_mocked(client, monkeypatch):
    """
    Verifies Global City Geocode and Area Explorer endpoints using mocked OSM client
    so planetary coverage works deterministically in offline CI.
    """
    from shapely.geometry import Polygon
    from openalbedo.ingestion.osm import CityLocation, OSMBuildingFootprint, GlobalOSMClient
    from openalbedo.models.cnn import RooftopMaterial

    def fake_geocode(self, query: str):
        return CityLocation(
            query=query,
            display_name="Phoenix, Maricopa County, Arizona, United States",
            lat=33.4484,
            lon=-112.0740,
            bbox=(-112.077, 33.445, -112.071, 33.451),
        )

    def fake_fetch_buildings(self, min_lon, min_lat, max_lon, max_lat, max_buildings=120):
        poly = Polygon([
            (-112.0742, 33.4482),
            (-112.0738, 33.4482),
            (-112.0738, 33.4486),
            (-112.0742, 33.4486),
            (-112.0742, 33.4482),
        ])
        return [
            OSMBuildingFootprint(
                building_id="OSM_99001",
                name="Phoenix Civic Plaza",
                typology="Commercial/Office",
                polygon=poly,
                height_m=18.0,
                street_width_m=20.0,
                inferred_material=RooftopMaterial.REINFORCED_CONCRETE,
                estimated_albedo=0.23,
                scenario=3,
                tags={"building": "commercial"},
            )
        ]

    monkeypatch.setattr(GlobalOSMClient, "geocode_city", fake_geocode)
    monkeypatch.setattr(GlobalOSMClient, "fetch_buildings_in_bbox", fake_fetch_buildings)

    geo_resp = client.get("/api/v1/explore/geocode?q=Phoenix")
    assert geo_resp.status_code == 200
    geo_data = geo_resp.json()
    assert abs(geo_data["lat"] - 33.4484) < 1e-4

    area_resp = client.post(
        "/api/v1/explore/area",
        json={
            "min_lon": -112.077,
            "min_lat": 33.445,
            "max_lon": -112.071,
            "max_lat": 33.451,
            "t_amb": 44.5,
            "rh_amb": 16.0,
            "i_solar": 1020.0,
            "source": "osm",
            "use_live_sentinel2": False,
        },
    )
    assert area_resp.status_code == 200
    area_data = area_resp.json()
    assert area_data["type"] == "FeatureCollection"
    assert len(area_data["features"]) == 1
    props = area_data["features"][0]["properties"]
    assert props["building_id"] == "OSM_99001"
    assert area_data["features"][0]["properties"]["area_m2"] > 1000.0
    assert area_data["features"][0]["properties"]["t_in_base"] > 44.5


def test_global_autocomplete_and_weather_mocked(client, tmp_path, monkeypatch):
    """Verifies live autocomplete suggest and local weather endpoints deterministically."""
    import sys
    from openalbedo.ingestion.osm import GlobalOSMClient
    from openalbedo.ingestion.geonames import GeoNamesStore
    from openalbedo.ingestion.community import CommunityMapStore

    app_mod = sys.modules["openalbedo.api.app"]
    monkeypatch.setattr(app_mod, "_geonames_store", GeoNamesStore(db_path=tmp_path / "empty_gn.db"))
    monkeypatch.setattr(app_mod, "_community_store", CommunityMapStore(db_path=tmp_path / "empty_comm.db"))

    monkeypatch.setattr(
        GlobalOSMClient,
        "autocomplete_places",
        lambda self, q, limit=6, **kw: [
            {"display_name": "ITER Boys Hostel 1, Jagamara, Bhubaneswar", "lon": 85.8008, "lat": 20.2499, "country": "India"}
        ],
    )
    monkeypatch.setattr(
        GlobalOSMClient,
        "fetch_live_weather",
        lambda self, lat, lon: {"t_amb": 31.2, "rh_amb": 62.0, "i_solar": 740.0, "time": "2026-11-26T08:00", "source": "open-meteo_live"},
    )

    monkeypatch.setattr(
        GlobalOSMClient,
        "fetch_nearby_street_photo",
        lambda self, lat, lon: {"available": True, "image_url": "https://example.org/street.jpg", "title": "Main Campus Gate", "source": "Panoramax"},
    )

    s_resp = client.get("/api/v1/explore/suggest?q=ITER")
    assert s_resp.status_code == 200
    assert len(s_resp.json()["suggestions"]) == 1

    w_resp = client.get("/api/v1/explore/weather?lat=20.25&lon=85.80")
    assert w_resp.status_code == 200
    assert w_resp.json()["source"] == "open-meteo_live"

    sv_resp = client.get("/api/v1/explore/streetview?lat=20.25&lon=85.80")
    assert sv_resp.status_code == 200
    assert sv_resp.json()["source"] == "Panoramax"


def test_community_map_pin_and_search(client, tmp_path, monkeypatch):
    """Verifies Engine A: adding a new store/locality makes it immediately visible and #1 searchable."""
    import sys
    from openalbedo.ingestion.community import CommunityMapStore

    store = CommunityMapStore(db_path=tmp_path / "test_comm.db")
    monkeypatch.setattr(sys.modules["openalbedo.api.app"], "_community_store", store)

    create_res = client.post(
        "/api/v1/community/places",
        json={
            "name": "Sunrise Cool Store",
            "category": "Store / Shop",
            "lat": 22.2512,
            "lon": 84.8670,
            "notes": "Newly opened near Sector 19",
        },
    )
    assert create_res.status_code == 200
    assert create_res.json()["properties"]["name"] == "Sunrise Cool Store"
    assert create_res.json()["properties"]["status"] == "pending"

    # Admin approves the pending pin
    store.approve_place(create_res.json()["id"])

    list_res = client.get("/api/v1/community/places")
    assert list_res.status_code == 200
    assert len(list_res.json()["features"]) == 1

    geo_res = client.get("/api/v1/explore/geocode?q=Sunrise%20Cool%20Store")
    assert geo_res.status_code == 200
    assert abs(geo_res.json()["lat"] - 22.2512) < 1e-4


def test_community_dedup_ignores_untrusted_x_forwarded_for(client, tmp_path, monkeypatch):
    """Regression: spoofed X-Forwarded-For must not inflate duplicate confirmations."""
    import sys
    from openalbedo.ingestion.community import CommunityMapStore

    store = CommunityMapStore(db_path=tmp_path / "test_comm_xff.db")
    monkeypatch.setattr(sys.modules["openalbedo.api.app"], "_community_store", store)
    monkeypatch.delenv("OPENALBEDO_TRUST_PROXY", raising=False)
    sys.modules["openalbedo.api.app"]._RATE_LIMIT_BUCKETS.clear()

    payload = {
        "name": "Spoofed Confirmation Shop",
        "category": "Store / Shop",
        "lat": 20.2500,
        "lon": 85.8200,
    }
    first = client.post("/api/v1/community/places", json=payload, headers={"X-Forwarded-For": "1.2.3.4"})
    second = client.post("/api/v1/community/places", json=payload, headers={"X-Forwarded-For": "9.8.7.6"})
    assert first.status_code == second.status_code == 200
    # Both requests came from the same real client IP; no extra confirmation allowed.
    assert second.json()["properties"]["confirmations"] == 1


def test_sovereign_pmtiles_range_server_and_geonames(client, tmp_path, monkeypatch):
    """Verifies Phase 1 Sovereign Map infrastructure: HTTP 206 PMTiles Range + GeoNames FTS5."""
    import sys
    from openalbedo.ingestion.geonames import GeoNamesStore

    app_mod = sys.modules["openalbedo.api.app"]
    tiles_dir = tmp_path / "sov_tiles"
    tiles_dir.mkdir()
    sample_pmtiles = tiles_dir / "test_region.pmtiles"
    sample_pmtiles.write_bytes(b"PMTilesTestHeader0123456789")
    monkeypatch.setattr(app_mod, "SOVEREIGN_TILES_DIR", tiles_dir)

    gn = GeoNamesStore(db_path=tmp_path / "test_gn.db")
    gn.ingest_tsv_lines([
        "1275817\tBhubaneswar\tBhubaneswar\tBBSR\t20.2961\t85.8245\tP\tPPLA\tIN\t\t21\t\t\t\t885363\n",
        "1258086\tRourkela\tRourkela\tRaurkela\t22.2604\t84.8536\tP\tPPL\tIN\t\t21\t\t\t\t552970\n",
    ])
    monkeypatch.setattr(app_mod, "_geonames_store", gn)

    # 1. Verify HTTP 206 Partial Content byte slicing for PMTiles streaming
    r_range = client.get("/tiles/test_region.pmtiles", headers={"Range": "bytes=0-6"})
    assert r_range.status_code == 206
    assert r_range.content == b"PMTiles"
    assert r_range.headers["accept-ranges"] == "bytes"

    # 2. Verify GeoNames FTS5 search & sovereign inventory endpoint
    monkeypatch.setenv("OPENALBEDO_REMOTE_PMTILES_URL", "https://huggingface.co/datasets/openalbedo/map/resolve/main/openalbedo-india.pmtiles")
    monkeypatch.setenv("OPENALBEDO_CLOUD_ONLY", "true")
    st = client.get("/api/v1/map/sovereign-status")
    assert st.status_code == 200
    assert st.json()["geonames_places"] == 2
    assert st.json()["cloud_only_mode"] is True
    assert "huggingface.co" in st.json()["remote_pmtiles_url"]
    assert st.json()["pmtiles_archives"][0]["name"] == "test_region.pmtiles"

    geo_res = client.get("/api/v1/explore/geocode?q=Rourkela")
    assert geo_res.status_code == 200
    assert geo_res.json()["display_name"] == "Rourkela, India"  # from our own gazetteer
    assert abs(geo_res.json()["lat"] - 22.2604) < 1e-4


def test_live_calibrate_building_endpoint_mocked(client, monkeypatch):
    """
    Verifies POST /api/v1/calibrate/building couples live raster calibration with CNN + CRIMS.
    """
    import numpy as np
    from openalbedo.ingestion.fusion import LiveSatelliteFusionEngine, LiveCalibrationResult

    def fake_cal(self, polygon, lookback_days=45, reference_date=None, attempt_sentinel2_cog=True):
        return LiveCalibrationResult(
            calibrated_albedo=0.28,
            uncalibrated_rgb_luminance=0.22,
            sentinel2_care_albedo=0.29,
            shadow_fraction=0.05,
            calibration_mode="sentinel2_shcc_full",
            sentinel2_available=True,
            sentinel2_scenes=[{"item_id": "S2_TEST", "datetime": "2026-11-12T05:00:00Z", "cloud_cover_percent": 1.8, "care_weight": 0.47}],
            diagnostic_note="Calibrated in mock CI test.",
            patch_rgb_uint8=np.full((256, 256, 3), 150, dtype=np.uint8),
            patch_png_base64="AAAA",
        )

    monkeypatch.setattr(LiveSatelliteFusionEngine, "calibrate_building", fake_cal)

    from openalbedo.api.deps import require_authenticated_user
    from openalbedo.storage.auth import AuthenticatedUser

    fake_user = AuthenticatedUser(
        user_id="test-calibration-user",
        email="cal@example.org",
        full_name="Calibration Tester",
        role="public_homeowner",
        jurisdiction="GLOBAL",
        department="",
        designation="",
        employee_id="",
        is_active=True,
    )
    app.dependency_overrides[require_authenticated_user] = lambda: fake_user
    try:
        resp = client.post(
            "/api/v1/calibrate/building",
            json={
                "building_id": "BBSR_CAL_TEST",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[85.8389, 20.2979], [85.8391, 20.2979], [85.8391, 20.2981], [85.8389, 20.2981], [85.8389, 20.2979]]],
                },
                "height_m": 12.0,
                "street_width_m": 20.0,
                "override_material": "Reinforced Concrete Slab",
            },
        )
    finally:
        app.dependency_overrides.pop(require_authenticated_user, None)

    assert resp.status_code == 200
    data = resp.json()
    assert data["building_id"] == "BBSR_CAL_TEST"
    assert data["calibration_mode"] == "sentinel2_shcc_full"
    assert data["calibrated_albedo"] == 0.28
    assert data["simulation"]["baseline_albedo"] == 0.28
    assert data["simulation"]["roof_area_m2"] > 300.0


def test_hf_sovereign_pmtiles_status_and_range_proxy(client, monkeypatch):
    """Verifies sovereign-status exposes HF config and /tiles/hf/*.pmtiles forwards HTTP 206 Range + HF_TOKEN."""
    import sys
    app_mod = sys.modules["openalbedo.api.app"]

    monkeypatch.setenv("HF_TOKEN", "hf_test_secret_token")
    monkeypatch.setenv("OPENALBEDO_ENABLE_HF_PROXY", "true")
    monkeypatch.setattr(app_mod, "HF_DATASET_REPO", "JIBITESH/openalbedo-world-map")

    st = client.get("/api/v1/map/sovereign-status")
    assert st.status_code == 200
    body = st.json()
    assert body["hf_dataset_repo"] == "JIBITESH/openalbedo-world-map"
    assert body["hf_pmtiles_proxy_url"].startswith("/tiles/hf/")

    captured = {}

    class FakeResp:
        status_code = 206
        content = b"PMTilesRangeBytes"
        headers = {
            "Content-Range": "bytes 0-16/1000",
            "Content-Length": "17",
        }

        def iter_content(self, chunk_size=65536):
            yield self.content

        def close(self):
            pass

    def fake_request(method, url, headers=None, allow_redirects=True, stream=False, timeout=30):
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = headers or {}
        return FakeResp()

    monkeypatch.setattr(app_mod.requests, "request", fake_request)

    res = client.get("/tiles/hf/openalbedo-eastern-zone.pmtiles", headers={"Range": "bytes=0-16"})
    assert res.status_code == 206
    assert res.content == b"PMTilesRangeBytes"
    assert captured["url"] == "https://huggingface.co/datasets/JIBITESH/openalbedo-world-map/resolve/main/openalbedo-eastern-zone.pmtiles"
    assert captured["headers"].get("Range") == "bytes=0-16"
    assert captured["headers"].get("Authorization") == "Bearer hf_test_secret_token"


def test_public_maplibre_style_json_endpoint(client):
    """Verifies GET /api/v1/map/style.json returns a valid MapLibre v8 style for external apps."""
    res_dark = client.get("/api/v1/map/style.json?theme=dark&archive=openalbedo-eastern-zone")
    assert res_dark.status_code == 200
    style = res_dark.json()
    assert style["version"] == 8
    assert "openalbedo" in style["sources"]
    assert style["sources"]["openalbedo"]["url"].startswith("pmtiles://")
    layer_ids = [lyr["id"] for lyr in style["layers"]]
    assert {"background", "water", "park", "buildings", "roads", "places"}.issubset(set(layer_ids))

    res_light = client.get("/api/v1/map/style.json?theme=light")
    assert res_light.status_code == 200
    assert "Light" in res_light.json()["name"]


def test_pmtiles_range_validation_and_sanitization(client, tmp_path, monkeypatch):
    """Verifies RFC 416 handling and path-traversal / URL-injection blocking on PMTiles routes."""
    import sys
    app_mod = sys.modules["openalbedo.api.app"]

    monkeypatch.setattr(app_mod, "SOVEREIGN_TILES_DIR", tmp_path)
    (tmp_path / "sample.pmtiles").write_bytes(b"PMTiles0123456789")

    ok = client.get("/tiles/sample.pmtiles", headers={"Range": "bytes=-4"})
    assert ok.status_code == 206
    assert ok.content == b"6789"

    bad_range = client.get("/tiles/sample.pmtiles", headers={"Range": "bytes=9999-10000"})
    assert bad_range.status_code == 416

    bad_name = client.get("/tiles/hf/foo%3Fbar.pmtiles")
    assert bad_name.status_code == 400


def test_admin_moderation_dashboard_and_approve_reject(client, tmp_path, monkeypatch):
    """Verifies /admin UI and X-Admin-Key protected approve/reject moderation endpoints."""
    import sys
    from openalbedo.ingestion.community import CommunityMapStore

    store = CommunityMapStore(db_path=tmp_path / "admin_comm.db")
    monkeypatch.setattr(sys.modules["openalbedo.api.app"], "_community_store", store)
    monkeypatch.setenv("OPENALBEDO_ADMIN_KEY", "secret-admin-123")

    # The console is for signed-in founders only; to anyone else it does not exist.
    assert client.get("/admin").status_code == 404

    pin = store.add_place("Fake Shop", "Store / Shop", 20.29, 85.83, submitter_id="ip1")
    pid = pin["id"]

    assert client.get("/api/v1/admin/community/places").status_code == 401
    # Non-ASCII header input must return 401, not a TypeError/500 from compare_digest.
    # httpx requires header values as bytes for non-ASCII; ASGI decodes them as latin-1.
    assert client.get(
        "/api/v1/admin/community/places",
        headers={"X-Admin-Key": "é".encode("latin-1")},
    ).status_code == 401
    lst = client.get("/api/v1/admin/community/places?status_filter=pending", headers={"X-Admin-Key": "secret-admin-123"})
    assert lst.status_code == 200
    assert len(lst.json()["places"]) == 1

    app_res = client.post(f"/api/v1/admin/community/places/{pid}/approve", headers={"X-Admin-Key": "secret-admin-123"})
    assert app_res.status_code == 200
    assert len(store.list_places()["features"]) == 1

    del_res = client.delete(f"/api/v1/admin/community/places/{pid}", headers={"X-Admin-Key": "secret-admin-123"})
    assert del_res.status_code == 200
    assert len(store.list_places()["features"]) == 0


def test_roi_building_api(client):
    """Tests POST /api/v1/roi/building before/after cool-roof ROI calculation."""
    payload = {
        "building_id": "ROI_TEST_01",
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]},
        "height_m": 4.0,
        "street_width_m": 15.0,
        "observed_albedo": 0.20,
        "override_material": "Reinforced Concrete Slab",
        "t_amb": 41.5,
        "rh_amb": 55.0,
        "i_solar": 920.0,
        "ach": 3.0,
    }
    r = client.post("/api/v1/roi/building", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data["canyon_gate_passed"] is True
    assert data["impact"]["indoor_temp_drop_c"] > 0.0
    assert data["impact"]["estimated_annual_kwh_saved"] > 0.0


def test_rate_limit_middleware_returns_429(client, monkeypatch):
    """Verify rate-limit middleware returns 429 JSONResponse when limit is exceeded."""
    import sys

    app_mod = sys.modules["openalbedo.api.app"]

    monkeypatch.setattr(app_mod, "_RATE_LIMIT_MAX_REQ", 2)
    with app_mod._RATE_LIMIT_LOCK:
        app_mod._RATE_LIMIT_BUCKETS.clear()

    payload = {"features": []}
    for _ in range(2):
        r = client.post("/api/v1/simulate/batch", json=payload)
        assert r.status_code != 429

    r3 = client.post("/api/v1/simulate/batch", json=payload)
    assert r3.status_code == 429
    assert r3.headers.get("Retry-After") == "60"
    assert "Rate limit exceeded" in r3.json()["detail"]
