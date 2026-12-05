"""Regression tests for the second backend bug sweep.

Each test corresponds to a verified bug fix and must fail against the code
that preceded the fix.
"""

import json
import math
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from openalbedo.api import deps as api_deps
from openalbedo.ingestion.fusion import LiveCalibrationResult
import importlib

app_mod = importlib.import_module("openalbedo.api.app")

from openalbedo.storage.db import PlatformStore

SE_COORDS = [[
    [85.8449, 20.2894],
    [85.8452, 20.2894],
    [85.8452, 20.2897],
    [85.8449, 20.2897],
    [85.8449, 20.2894],
]]
NORTH_COORDS = [[
    [85.8180, 20.3350],
    [85.8183, 20.3350],
    [85.8183, 20.3353],
    [85.8180, 20.3353],
    [85.8180, 20.3350],
]]

CAL_PAYLOAD = {
    "building_id": "OVT_SE_HOSPITAL_01",
    "geometry": {"type": "Polygon", "coordinates": SE_COORDS},
    "height_m": 9.0,
    "street_width_m": 14.0,
    "t_amb": 41.5,
    "rh_amb": 55.0,
    "i_solar": 920.0,
    "lookback_days": 45,
    "attempt_sentinel2_cog": False,
}


@pytest.fixture
def round2_platform(tmp_path, monkeypatch):
    """Isolated store with one BMC-SE and one BMC-NORTH building, plus users."""
    store = PlatformStore(db_path=tmp_path / "round2.db", auto_hydrate=False)
    store.upsert_building_from_feature(
        building_id="OVT_SE_HOSPITAL_01",
        geometry={"type": "Polygon", "coordinates": SE_COORDS},
        name="Saheed Nagar Community Clinic",
        city="Bhubaneswar",
        area_m2=650.0,
        height_m=9.0,
        street_width_m=14.0,
        svf=0.72,
        material="Reinforced Concrete Slab",
        albedo_surface=0.22,
        albedo_target=0.72,
        relief_t_wb_c=2.5,
        recommended_action="Essential Cool Coating",
        source_dataset="test-fixture",
    )
    store.upsert_building_from_feature(
        building_id="OVT_NORTH_SCHOOL_01",
        geometry={"type": "Polygon", "coordinates": NORTH_COORDS},
        name="Patia Public High School",
        city="Bhubaneswar",
        area_m2=1100.0,
        height_m=8.0,
        street_width_m=16.0,
        svf=0.78,
        material="Corrugated Industrial Metal",
        albedo_surface=0.24,
        albedo_target=0.72,
        source_dataset="test-fixture",
    )
    store.create_user(
        email="north_officer@example.org",
        full_name="North Officer",
        password="Password!111",
        role="municipal_officer",
        jurisdiction="BMC-NORTH",
    )
    store.create_user(
        email="homeowner@example.org",
        full_name="Homeowner",
        password="Password!222",
        role="public_homeowner",
    )

    monkeypatch.setattr(api_deps, "_platform_store", store)
    monkeypatch.setattr(
        app_mod.LiveSatelliteFusionEngine,
        "calibrate_building",
        MagicMock(return_value=LiveCalibrationResult(
            calibrated_albedo=0.31,
            uncalibrated_rgb_luminance=0.30,
            sentinel2_care_albedo=None,
            shadow_fraction=0.02,
            calibration_mode="esri_linearized_radiometry_only",
            sentinel2_available=False,
            sentinel2_scenes=[],
            diagnostic_note="mocked calibration",
            patch_rgb_uint8=np.zeros((256, 256, 3), dtype=np.uint8),
            patch_png_base64="",
        )),
    )
    app_mod._RATE_LIMIT_BUCKETS.clear()
    return TestClient(app_mod.app), store


def _bearer(client: TestClient, email: str, password: str, portal_type: str = "municipal") -> dict:
    r = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "portal_type": portal_type},
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.cookies['openalbedo_session']}"}


def _record_analysis(store: PlatformStore, building_id: str) -> None:
    store.record_building_analysis(
        building_id=building_id,
        user_id="fixture-user",
        analysis_type="live_satellite_calibration",
        calibration_mode="esri_linearized_radiometry_only",
        sentinel2_available=False,
        sentinel2_scenes=[],
        observation_date="2026-01-01",
        material="Reinforced Concrete Slab",
        material_confidence=None,
        material_probabilities={},
        observed_albedo=0.25,
        surface_albedo=0.25,
        target_albedo=0.72,
        uncalibrated_rgb_luminance=None,
        sentinel2_care_albedo=None,
        shadow_fraction=None,
        svf=0.7,
        is_canyon_gated=False,
        is_glint_removed=False,
        t_amb_c=41.5,
        rh_amb_pct=55.0,
        i_solar_wm2=920.0,
        t_in_base_c=50.0,
        t_in_cool_c=45.0,
        t_wb_base_c=33.0,
        t_wb_cool_c=30.0,
        relief_t_in_c=5.0,
        relief_t_wb_c=3.0,
        recommended_intervention="Essential Cool Coating",
        diagnostic_note="fixture",
    )


def test_public_seo_urls_ignore_client_supplied_host(round2_platform, monkeypatch):
    """robots/sitemap must use a canonical origin, not an injected Host header."""
    import xml.etree.ElementTree as ET

    client, _ = round2_platform
    monkeypatch.setenv("OPENALBEDO_PUBLIC_ORIGIN", "https://openalbedo.example/")
    hostile_host = "evil.example/></urlset><url><loc>https://evil.example"

    robots = client.get("/robots.txt", headers={"Host": hostile_host})
    assert robots.status_code == 200
    assert "Sitemap: https://openalbedo.example/sitemap.xml" in robots.text
    assert "evil.example" not in robots.text

    sitemap = client.get("/sitemap.xml", headers={"Host": hostile_host})
    assert sitemap.status_code == 200
    root = ET.fromstring(sitemap.text)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locations = [node.text or "" for node in root.findall("sm:url/sm:loc", ns)]
    assert locations
    assert all(loc.startswith("https://openalbedo.example/") for loc in locations)
    assert not any("evil.example" in loc for loc in locations)


def test_map_style_uses_canonical_origin(round2_platform, tmp_path, monkeypatch):
    """MapLibre style JSON must not embed a client-supplied Host in PMTiles URLs."""
    client, _ = round2_platform
    monkeypatch.setenv("OPENALBEDO_PUBLIC_ORIGIN", "https://canonical.example")
    monkeypatch.setattr(app_mod, "SOVEREIGN_TILES_DIR", tmp_path)
    (tmp_path / "sample.pmtiles").write_bytes(b"PMTiles")

    style = client.get(
        "/api/v1/map/style.json?archive=sample.pmtiles",
        headers={"Host": "attacker.example"},
    ).json()

    url = style["sources"]["openalbedo"]["url"]
    assert url.startswith("pmtiles://https://canonical.example/tiles/sample.pmtiles")
    assert "attacker.example" not in url


def test_dynamic_analyze_paths_share_one_rate_limit_bucket(round2_platform, monkeypatch):
    """Varying a building ID must not give each expensive analyze call a new bucket."""
    client, _ = round2_platform
    headers = _bearer(client, "north_officer@example.org", "Password!111")
    monkeypatch.setattr(app_mod, "_RATE_LIMIT_MAX_REQ", 2)
    with app_mod._RATE_LIMIT_LOCK:
        app_mod._RATE_LIMIT_BUCKETS.clear()

    statuses = []
    try:
        for building_id in ("AAA", "BBB", "CCC"):
            r = client.post(
                f"/api/v1/buildings/{building_id}/analyze", json={}, headers=headers
            )
            statuses.append(r.status_code)
    finally:
        with app_mod._RATE_LIMIT_LOCK:
            app_mod._RATE_LIMIT_BUCKETS.clear()

    assert statuses[:2] == [404, 404], statuses
    assert statuses[2] == 429, statuses


def test_single_building_evaluations_are_rate_limited(monkeypatch):
    """Full-pipeline simulate/ROI routes must share the heavy-endpoint limiter."""
    app_mod = importlib.import_module("openalbedo.api.app")
    monkeypatch.setattr(app_mod, "_RATE_LIMIT_MAX_REQ", 1)
    payload = {
        "building_id": "RATE_LIMIT_TEST",
        "geometry": {"type": "Polygon", "coordinates": SE_COORDS},
        "height_m": 9.0,
        "street_width_m": 14.0,
        "observed_albedo": 0.22,
        "override_material": "Reinforced Concrete Slab",
        "t_amb": 41.5,
        "rh_amb": 55.0,
        "i_solar": 920.0,
    }
    client = TestClient(app_mod.app)
    try:
        for path in ("/api/v1/simulate/building", "/api/v1/roi/building"):
            with app_mod._RATE_LIMIT_LOCK:
                app_mod._RATE_LIMIT_BUCKETS.clear()
            first = client.post(path, json=payload)
            second = client.post(path, json=payload)
            assert first.status_code == 200, first.text
            assert second.status_code == 429, second.text
    finally:
        with app_mod._RATE_LIMIT_LOCK:
            app_mod._RATE_LIMIT_BUCKETS.clear()


def test_change_detection_is_jurisdiction_scoped_and_requires_fresh_attestation(round2_platform):
    """Photo overrides must be scoped, dated, and backed by an attestation digest."""
    from datetime import datetime, timezone

    client, store = round2_platform
    headers = _bearer(client, "north_officer@example.org", "Password!111")
    today = datetime.now(timezone.utc).date().isoformat()

    def payload(building_id: str, **extra) -> dict:
        return {
            "building_id": building_id,
            "basemap_albedo": 0.05,
            "basemap_acquisition_date": "2026-01-01",
            "photo_attestation_albedo": 0.95,
            **extra,
        }

    cross_zone = client.post(
        "/api/v1/municipal/change-detection",
        json=payload(
            "OVT_SE_HOSPITAL_01",
            photo_attestation_date=today,
            photo_proof_hash="b" * 64,
        ),
        headers=headers,
    )
    assert cross_zone.status_code == 403, cross_zone.text

    undated = client.post(
        "/api/v1/municipal/change-detection",
        json=payload("OVT_NORTH_SCHOOL_01"),
        headers=headers,
    )
    assert undated.status_code in {400, 422}, undated.text

    stale = client.post(
        "/api/v1/municipal/change-detection",
        json=payload(
            "OVT_NORTH_SCHOOL_01",
            photo_attestation_date="2024-04-01",
            photo_proof_hash="b" * 64,
        ),
        headers=headers,
    )
    assert stale.status_code in {400, 422}, stale.text

    valid = client.post(
        "/api/v1/municipal/change-detection",
        json=payload(
            "OVT_NORTH_SCHOOL_01",
            photo_attestation_date=today,
            photo_proof_hash="b" * 64,
        ),
        headers=headers,
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["is_recent_retrofit_detected"] is True


def test_rebate_dossier_is_jurisdiction_scoped_and_server_derived(round2_platform):
    """A dossier must not be approved from caller-supplied area/albedo across zones."""
    client, store = round2_platform
    headers = _bearer(client, "north_officer@example.org", "Password!111")
    proof = "a" * 64

    def payload(building_id: str) -> dict:
        return {
            "building_id": building_id,
            "photo_proof_hash": proof,
            "claimed_area_m2": 10_000.0,
            "verified_albedo": 0.95,
            "verified_area_m2": 10_000.0,
            "baseline_albedo": 0.05,
        }

    cross_zone = client.post(
        "/api/v1/municipal/rebates/verification-dossier",
        json=payload("OVT_SE_HOSPITAL_01"),
        headers=headers,
    )
    assert cross_zone.status_code == 403, cross_zone.text

    in_scope = client.post(
        "/api/v1/municipal/rebates/verification-dossier",
        json=payload("OVT_NORTH_SCHOOL_01"),
        headers=headers,
    )
    assert in_scope.status_code == 200, in_scope.text
    dossier = in_scope.json()
    record = store.get_building_record("OVT_NORTH_SCHOOL_01")
    assert dossier["verified_albedo"] == pytest.approx(record["albedo_surface"])
    assert dossier["claimed_area_m2"] == pytest.approx(record["area_m2"])
    assert dossier["calculated_rebate_payout_usd"] == 0.0


def test_fleet_confidence_interval_uses_standard_error():
    """A one-home fleet must not claim a zero-width 95% interval."""
    from openalbedo.core.sensor_fusion import (
        IoTTelemetryRecord,
        calibrate_crims_microvariables_from_iot_fleet,
    )

    def record(home_id: str, sensor_t_in_c: float) -> IoTTelemetryRecord:
        return IoTTelemetryRecord(
            home_id=home_id,
            typology="INFORMAL_SHEET_METAL",
            t_amb=41.5,
            rh_amb=55.0,
            i_solar=920.0,
            sensor_t_in_c=sensor_t_in_c,
            sensor_rh_in_pct=None,
            albedo=0.20,
        )

    single = calibrate_crims_microvariables_from_iot_fleet([record("one", 35.0)])
    single_ci = single.confidence_interval_95_c
    single_width = single_ci[1] - single_ci[0]
    assert single_width > 0.0

    fleet = calibrate_crims_microvariables_from_iot_fleet([
        record(f"home-{i}", temp) for i, temp in enumerate((35.0, 36.0, 37.0, 38.0))
    ])
    fleet_ci = fleet.confidence_interval_95_c
    fleet_width = fleet_ci[1] - fleet_ci[0]
    assert 0.0 < fleet_width < single_width


def test_gis_exports_reject_unvalidated_jurisdiction_slugs(round2_platform):
    """Admin-supplied jurisdiction must not become a path in a downloadable ZIP."""
    client, store = round2_platform
    store.create_user(
        email="gis-admin@example.org",
        full_name="GIS Admin",
        password="Password!999",
        role="municipal_admin",
        jurisdiction="BMC-ALL",
    )
    headers = _bearer(client, "gis-admin@example.org", "Password!999")

    for path in ("/api/v1/municipal/export/shapefile", "/api/v1/municipal/export/geotiff"):
        r = client.get(path, params={"jurisdiction": "../evil"}, headers=headers)
        assert r.status_code == 400, r.text

    ok = client.get(
        "/api/v1/municipal/export/shapefile",
        params={"jurisdiction": "BMC-SE"},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text


def test_municipal_iot_fleet_route_rejects_unbounded_records(round2_platform):
    """The raw fleet endpoint must apply the same numeric/list bounds as telemetry."""
    client, _ = round2_platform
    headers = _bearer(client, "north_officer@example.org", "Password!111")
    url = "/api/v1/municipal/calibration/iot-fleet"

    bad_number = client.post(
        url,
        json=[{"home_id": "H1", "sensor_t_in_c": "nan", "albedo": 0.2}],
        headers=headers,
    )
    assert bad_number.status_code == 422, bad_number.text

    oversized = [
        {"home_id": f"H{i}", "sensor_t_in_c": 38.2, "albedo": 0.2}
        for i in range(51)
    ]
    bad_count = client.post(url, json=oversized, headers=headers)
    assert bad_count.status_code == 422, bad_count.text


def test_telemetry_calibration_uses_reported_roof_albedo(round2_platform):
    """Two roofs with different albedo must not calibrate to identical indoor temperatures."""
    client, _ = round2_platform
    headers = _bearer(client, "homeowner@example.org", "Password!222", portal_type="homeowner")
    base = {
        "home_id": "home-albedo-test",
        "t_amb": 41.5,
        "rh_amb": 55.0,
        "i_solar": 920.0,
        "sensor_t_in_c": 38.2,
        "sensor_rh_in_pct": 62.0,
    }

    dark = client.post("/api/v1/telemetry/ingest", json={**base, "albedo": 0.20}, headers=headers)
    cool = client.post("/api/v1/telemetry/ingest", json={**base, "albedo": 0.75}, headers=headers)
    assert dark.status_code == 200, dark.text
    assert cool.status_code == 200, cool.text

    assert cool.json()["calibrated_pi_ms"] != dark.json()["calibrated_pi_ms"]
    assert cool.json()["calibrated_t_in_c"] < dark.json()["calibrated_t_in_c"]


def test_work_order_dispatch_is_jurisdiction_bound_and_audited(round2_platform):
    """A municipal officer may dispatch only scoped, catalogued parcels using catalog facts."""
    client, store = round2_platform
    store.create_user(
        email="wo_se_officer@example.org",
        full_name="SE Work Officer",
        password="Password!777",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )
    north_headers = _bearer(client, "north_officer@example.org", "Password!111")
    se_headers = _bearer(client, "wo_se_officer@example.org", "Password!777")
    url = "/api/v1/work-orders/dispatch"
    crafted = {
        "building_id": "OVT_SE_HOSPITAL_01",
        "roof_area_m2": 999999.0,
        "recommended_intervention": "None (Preserve Solar PV Array)",
        "indoor_wet_bulb_relief_c": 20.0,
        "indoor_wet_bulb_exceedance_c": 20.0,
    }

    audit_before = len(store.list_audit_logs(resource_type="work_order"))
    cross = client.post(url, json=crafted, headers=north_headers)
    assert cross.status_code == 403, cross.text
    assert len(store.list_audit_logs(resource_type="work_order")) == audit_before

    missing = client.post(url, json={**crafted, "building_id": "NO_SUCH_PARCEL"}, headers=se_headers)
    assert missing.status_code == 404, missing.text

    ok = client.post(url, json=crafted, headers=se_headers)
    assert ok.status_code == 200, ok.text
    work_order = ok.json()
    assert work_order["building_id"] == "OVT_SE_HOSPITAL_01"
    assert work_order["roof_area_m2"] == pytest.approx(650.0)
    assert work_order["indoor_wet_bulb_relief_c"] != pytest.approx(20.0)

    logs = store.list_audit_logs(resource_type="work_order")
    assert len(logs) == audit_before + 1
    log = logs[0]
    assert log["resource_id"] == "OVT_SE_HOSPITAL_01"
    assert log["actor_email"] == "wo_se_officer@example.org"
    assert log["details"]["jurisdiction"] == "BMC-SE"
    assert log["ip_address"]


def test_work_order_priority_ignores_client_supplied_exceedance(round2_platform):
    """Dispatch priority must follow verified catalog relief, not a fabricated number."""
    client, store = round2_platform
    store.create_user(
        email="priority_officer@example.org",
        full_name="Priority Officer",
        password="Password!666",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )
    store.upsert_building_from_feature(
        building_id="OVT_LOW_RELIEF_01",
        geometry={"type": "Polygon", "coordinates": SE_COORDS},
        name="Low Relief Roof",
        city="Bhubaneswar",
        area_m2=200.0,
        relief_t_wb_c=0.2,
        recommended_action="Essential Cool Coating",
        source_dataset="test-fixture",
    )
    headers = _bearer(client, "priority_officer@example.org", "Password!666")

    r = client.post(
        "/api/v1/work-orders/dispatch",
        json={
            "building_id": "OVT_LOW_RELIEF_01",
            "roof_area_m2": 200.0,
            "indoor_wet_bulb_relief_c": 0.2,
            "indoor_wet_bulb_exceedance_c": 30.0,
        },
        headers=headers,
    )

    assert r.status_code == 200, r.text
    assert r.json()["priority_level"] == "STANDARD_ROLLOUT"


def test_work_order_rejects_blank_catalog_action(round2_platform):
    """A caller must not supply the intervention when the catalog has no approved action."""
    client, _ = round2_platform
    headers = _bearer(client, "north_officer@example.org", "Password!111")

    r = client.post(
        "/api/v1/work-orders/dispatch",
        json={
            "building_id": "OVT_NORTH_SCHOOL_01",
            "roof_area_m2": 1100.0,
            "recommended_intervention": "None (Preserve Solar PV Array)",
            "indoor_wet_bulb_relief_c": 2.0,
            "indoor_wet_bulb_exceedance_c": 2.0,
        },
        headers=headers,
    )

    assert r.status_code == 422, r.text


def test_no_action_work_orders_are_not_urgent():
    """Policy-blocked roofs must not occupy emergency dispatch slots."""
    from openalbedo.engine.work_orders import generate_building_work_order

    wo = generate_building_work_order(
        "PV-BLOCKED", 200.0, "None (Preserve Solar PV Array)", 30.0, 30.0
    )

    assert wo.dispatch_status == "NO_ACTION_REQUIRED"
    assert wo.priority_level == "NO_ACTION_REQUIRED"


def test_work_order_payloads_reject_nonfinite_and_unphysical_values(round2_platform):
    """Dispatch/telemetry inputs must be bounded before they drive quantities and costs."""
    client, store = round2_platform
    store.create_user(
        email="dispatch-officer@example.org",
        full_name="Dispatch Officer",
        password="Password!888",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )
    headers = _bearer(client, "dispatch-officer@example.org", "Password!888")
    base = {
        "building_id": "OVT_SE_HOSPITAL_01",
        "roof_area_m2": 650.0,
        "indoor_wet_bulb_relief_c": 2.0,
        "indoor_wet_bulb_exceedance_c": 1.5,
    }
    # The word "NaN" inside a legitimate string is not a non-finite number.
    assert client.post(
        "/api/v1/work-orders/dispatch",
        json={**base, "recommended_intervention": "NaN-safe coating inspection"},
        headers=headers,
    ).status_code == 200

    for bad_area in (1e300, float("nan"), float("inf"), -12.0):
        # json.dumps keeps NaN/Infinity literals; httpx's json= helper refuses them.
        body = json.dumps({**base, "roof_area_m2": bad_area})
        r = client.post(
            "/api/v1/work-orders/dispatch",
            content=body,
            headers={**headers, "Content-Type": "application/json"},
        )
        assert r.status_code == 422, r.text

    telemetry = {
        "home_id": "home-test-1",
        "t_amb": 41.5,
        "rh_amb": 55.0,
        "i_solar": 920.0,
        "sensor_t_in_c": 38.2,
    }
    r = client.post(
        "/api/v1/telemetry/ingest",
        content=json.dumps({**telemetry, "i_solar": float("nan")}),
        headers={**headers, "Content-Type": "application/json"},
    )
    assert r.status_code == 422, r.text


def test_geotiff_and_toolbox_exports_are_audited(round2_platform):
    """Every GIS export format must appear in the municipal audit trail."""
    client, store = round2_platform
    store.create_user(
        email="export-admin@bmc.gov.in",
        full_name="Export Admin",
        password="Password!777",
        role="municipal_admin",
        jurisdiction="BMC-ALL",
    )
    headers = _bearer(client, "export-admin@bmc.gov.in", "Password!777")

    assert client.get("/api/v1/municipal/export/geotiff", headers=headers).status_code == 200
    assert client.get("/api/v1/municipal/export/arcgis-toolbox", headers=headers).status_code == 200

    logs = client.get("/api/v1/municipal/audit-logs?limit=50", headers=headers).json()["logs"]
    actions = {log["action"] for log in logs}
    assert "municipal_geotiff_export" in actions
    assert "municipal_arcgis_toolbox_export" in actions


def test_explorer_cache_key_uses_exact_viewport(monkeypatch):
    """Two viewports that round to the same 4 decimals must not share cached results."""
    from shapely.geometry import Polygon

    from openalbedo.ingestion.osm import GlobalOSMClient, OSMBuildingFootprint
    from openalbedo.models.cnn import RooftopMaterial

    app_mod = importlib.import_module("openalbedo.api.app")
    client = TestClient(app_mod.app)
    target_lon, target_lat = -112.07398, 33.4484
    decoy_lon = -112.07402

    def footprint(building_id: str, lon: float) -> OSMBuildingFootprint:
        poly = Polygon([
            (lon - 0.000005, target_lat - 0.0002),
            (lon + 0.000005, target_lat - 0.0002),
            (lon + 0.000005, target_lat + 0.0002),
            (lon - 0.000005, target_lat + 0.0002),
            (lon - 0.000005, target_lat - 0.0002),
        ])
        return OSMBuildingFootprint(
            building_id=building_id,
            name=building_id,
            typology="Commercial/Office",
            polygon=poly,
            height_m=12.0,
            street_width_m=20.0,
            inferred_material=RooftopMaterial.REINFORCED_CONCRETE,
            estimated_albedo=0.30,
            scenario=3,
            tags={},
        )

    def fake_fetch(self, min_lon, min_lat, max_lon, max_lat, max_buildings=120):
        if min_lon <= target_lon <= max_lon and min_lat <= target_lat <= max_lat:
            return [footprint("OSM_CACHE_TARGET", target_lon)]
        if min_lon <= decoy_lon <= max_lon and min_lat <= target_lat <= max_lat:
            return [footprint("OSM_CACHE_DECOY", decoy_lon)]
        return []

    monkeypatch.setattr(GlobalOSMClient, "fetch_buildings_in_bbox", fake_fetch)
    with app_mod._RESPONSE_CACHE_LOCK:
        app_mod._RESPONSE_CACHE.clear()

    def explore(min_lon: float, max_lon: float) -> dict:
        response = client.post(
            "/api/v1/explore/area",
            json={
                "min_lon": min_lon,
                "min_lat": 33.4480,
                "max_lon": max_lon,
                "max_lat": 33.4490,
                "source": "osm",
                "use_live_sentinel2": False,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    try:
        first = explore(-112.07404, -112.07400)
        second = explore(-112.07400, -112.07396)
        assert {f["properties"]["building_id"] for f in first["features"]} == {"OSM_CACHE_DECOY"}
        assert len(second["features"]) == 1
        assert second["features"][0]["properties"]["building_id"] == "OSM_CACHE_TARGET"
    finally:
        with app_mod._RESPONSE_CACHE_LOCK:
            app_mod._RESPONSE_CACHE.clear()


def test_carbon_ledger_counts_only_finite_positive_retrofits():
    """An unchanged, zero-area, or non-finite record must not be a counted retrofit."""
    from openalbedo.engine.carbon_ledger import export_verra_vm0042_carbon_ledger

    ledger = export_verra_vm0042_carbon_ledger(
        "Test City",
        [
            {"roof_area_m2": 100.0, "baseline_albedo": 0.20, "target_albedo": 0.75},
            {"roof_area_m2": 100.0, "baseline_albedo": 0.75, "target_albedo": 0.75},
            {"roof_area_m2": 0.0, "baseline_albedo": 0.20, "target_albedo": 0.75},
            {"roof_area_m2": float("nan"), "baseline_albedo": float("nan"), "target_albedo": 0.75},
        ],
    )

    assert ledger.total_buildings_retrofitted == 1
    assert ledger.total_effective_cool_area_m2 == pytest.approx(55.0)
    assert ledger.annual_tco2e_offsets == pytest.approx(55.0 * 0.025, abs=1e-4)


def test_batch_scenarios_exclude_zero_effect_roofs(monkeypatch):
    """Top-10% scenarios must retrofit only roofs where a coating has an effect."""
    app_mod = importlib.import_module("openalbedo.api.app")
    app_mod._RATE_LIMIT_BUCKETS.clear()
    client = TestClient(app_mod.app)

    def building(building_id: str, side: float, albedo: float, material: str) -> dict:
        return {
            "building_id": building_id,
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [side, 0], [side, side], [0, side], [0, 0]]],
            },
            "height_m": 5.0,
            "street_width_m": 20.0,
            "observed_albedo": albedo,
            "override_material": material,
        }

    buildings = [building("PV_BLOCKED", 100.0, 0.05, "Solar PV Array / Photovoltaic")]
    buildings.extend(
        building(f"ELIGIBLE_{i}", 10.0, 0.35, "Reinforced Concrete Slab")
        for i in range(9)
    )
    r = client.post(
        "/api/v1/simulate/batch",
        json={"buildings": buildings, "city_area_m2": 1_000_000.0},
    )
    assert r.status_code == 200, r.text
    scenarios = r.json()["scenarios"]
    for key in ("Scenario_II", "Scenario_III"):
        assert "PV_BLOCKED" not in scenarios[key]["target_buildings_ids"]
        assert scenarios[key]["buildings_retrofitted_count"] == 1


def test_telemetry_and_work_order_routes_require_authentication(round2_platform):
    """IoT calibration and municipal dispatch must not be anonymous compute endpoints."""
    client, _ = round2_platform

    telemetry = client.post(
        "/api/v1/telemetry/ingest",
        json={
            "home_id": "home-test-1",
            "t_amb": 41.5,
            "rh_amb": 55.0,
            "i_solar": 920.0,
            "sensor_t_in_c": 38.2,
        },
    )
    dispatch = client.post(
        "/api/v1/work-orders/dispatch",
        json={"building_id": "OVT_SE_HOSPITAL_01", "roof_area_m2": 650.0},
    )

    assert telemetry.status_code in {401, 403}, telemetry.text
    assert dispatch.status_code in {401, 403}, dispatch.text


def test_csrf_guard_requires_matching_origin_for_cookie_mutations(round2_platform, monkeypatch):
    """Cookie-authenticated writes must carry a same-origin, same-scheme Origin."""
    monkeypatch.delenv("OPENALBEDO_TRUST_PROXY", raising=False)
    client, _ = round2_platform
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "homeowner@example.org", "password": "Password!222", "portal_type": "public"},
    )
    assert login.status_code == 200, login.text

    missing_origin = client.patch(
        "/api/v1/auth/profile", json={"full_name": "Renamed Without Origin"}
    )
    assert missing_origin.status_code == 403

    valid_origin = client.patch(
        "/api/v1/auth/profile",
        json={"full_name": "Renamed With Origin"},
        headers={"Origin": "http://testserver"},
    )
    assert valid_origin.status_code == 200, valid_origin.text

    monkeypatch.setenv("OPENALBEDO_TRUST_PROXY", "1")
    downgraded_origin = client.patch(
        "/api/v1/auth/profile",
        json={"full_name": "Renamed With Downgraded Origin"},
        headers={"Origin": "http://testserver", "X-Forwarded-Proto": "https"},
    )
    assert downgraded_origin.status_code == 403


def test_session_cookie_is_secure_behind_tls_terminating_proxy(round2_platform, monkeypatch):
    """A trusted X-Forwarded-Proto: https must produce a Secure session cookie."""
    client, _ = round2_platform
    monkeypatch.setenv("OPENALBEDO_TRUST_PROXY", "1")

    r = client.post(
        "/api/v1/auth/login",
        json={"email": "homeowner@example.org", "password": "Password!222", "portal_type": "public"},
        headers={"X-Forwarded-Proto": "https"},
    )

    assert r.status_code == 200, r.text
    assert "Secure" in r.headers["set-cookie"]


def test_admin_cannot_issue_reset_token_for_public_user(round2_platform):
    """Reset-token issuance must be limited to municipal accounts in scope."""
    client, store = round2_platform
    store.create_user(
        email="admin-reset@bmc.gov.in",
        full_name="Reset Admin",
        password="Password!444",
        role="municipal_admin",
        jurisdiction="BMC-ALL",
    )
    headers = _bearer(client, "admin-reset@bmc.gov.in", "Password!444")
    target = store.authenticate_user("homeowner@example.org", "Password!222")
    assert target is not None

    r = client.post(
        f"/api/v1/municipal/admin/users/{target.user_id}/reset-token",
        headers=headers,
    )

    assert r.status_code in {400, 403, 404}, r.text
    assert "reset_token" not in r.json()


def test_admin_cannot_promote_public_homeowner(round2_platform):
    """Municipal admin-user routes must not be able to escalate public accounts."""
    client, store = round2_platform
    store.create_user(
        email="admin@bmc.gov.in",
        full_name="Chief Admin",
        password="Password!333",
        role="municipal_admin",
        jurisdiction="BMC-ALL",
    )
    headers = _bearer(client, "admin@bmc.gov.in", "Password!333")
    target = store.authenticate_user("homeowner@example.org", "Password!222")
    assert target is not None

    r = client.patch(
        f"/api/v1/municipal/admin/users/{target.user_id}",
        json={"role": "municipal_admin", "jurisdiction": "BMC-ALL", "is_active": True},
        headers=headers,
    )

    assert r.status_code in {400, 403, 404}, r.text
    after = store.authenticate_user("homeowner@example.org", "Password!222")
    assert after.role == "public_homeowner"
    assert after.jurisdiction == "GLOBAL"


def test_partial_basemap_tiles_are_not_rendered_as_black_imagery(monkeypatch):
    """A stitched rooftop patch must fail when any required tile is missing."""
    from PIL import Image

    from openalbedo.ingestion.basemap import ESRIBasemapStreamer, tile_xy_to_lon_lat

    streamer = ESRIBasemapStreamer()
    zoom = 19
    tx, ty = 1000, 500
    lon, lat = tile_xy_to_lon_lat(tx, ty, zoom)

    def fake_fetch_tile(x, y, zoom=18):
        if (x, y) == (tx, ty):
            return None
        return Image.new("RGB", (256, 256), (150, 150, 150))

    monkeypatch.setattr(streamer, "fetch_tile", fake_fetch_tile)

    assert streamer.fetch_centered_patch(
        lon, lat, patch_meters=76.8, zoom=zoom, output_pixels=64
    ) is None


def test_failed_sentinel2_band_does_not_become_zero_observation(monkeypatch):
    """A failed band download must invalidate the scene, not become black reflectance."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    import rasterio
    import rasterio.warp
    import rasterio.windows

    from openalbedo.ingestion.fusion import STACItemSummary, read_sentinel2_cog_window

    class FakeSrc:
        def __init__(self, href):
            self.href = href
            self.crs = "EPSG:4326"
            self.transform = SimpleNamespace()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, band, **kwargs):
            if self.href.endswith("blue.tif"):
                raise OSError("blue band unavailable")
            return np.full(kwargs["out_shape"], 0.30, dtype=np.float64)

    monkeypatch.setattr(rasterio, "Env", lambda **kwargs: nullcontext())
    monkeypatch.setattr(rasterio, "open", lambda href, *a, **k: FakeSrc(href))
    monkeypatch.setattr(
        rasterio.warp,
        "transform_bounds",
        lambda *a, **k: (0.0, 0.0, 1.0, 1.0),
    )
    monkeypatch.setattr(rasterio.windows, "from_bounds", lambda *a, **k: object())

    item = STACItemSummary(
        item_id="S2_FAILED_BAND",
        datetime_str="2026-11-12T05:00:00Z",
        cloud_cover_percent=2.0,
        bbox=[85.8, 20.2, 85.9, 20.3],
        band_urls={name: f"mock://{name}.tif" for name in (
            "blue", "green", "red", "nir", "swir16", "swir22"
        )},
        care_recency_weight=0.85,
    )

    assert read_sentinel2_cog_window(item, (85.8, 20.2, 85.9, 20.3), out_shape=(4, 4)) is None


def test_overture_tile_combination_deduplicates_boundary_buildings():
    """A footprint straddling two tiles must be returned once, not twice."""
    from types import SimpleNamespace

    from shapely.geometry import Polygon

    from openalbedo.ingestion.overture import combine_tile_footprints

    def fp(building_id, x):
        poly = Polygon([(x, 0), (x + 0.001, 0), (x + 0.001, 0.001), (x, 0.001)])
        return SimpleNamespace(building_id=building_id, polygon=poly)

    shared = fp("OVT_SHARED", 0.0005)
    duplicate = fp("OVT_SHARED", 0.0005)
    other = fp("OVT_OTHER", 0.002)
    combined = combine_tile_footprints(
        [[shared], [duplicate, other]], 0.0, 0.0, 0.01, 0.01, 10
    )

    assert [item.building_id for item in combined] == ["OVT_SHARED", "OVT_OTHER"]


def test_local_overture_query_keeps_footprints_crossing_viewport_edge(tmp_path):
    """Cached local footprints must be selected by polygon intersection, not centroid."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from shapely.geometry import box

    from openalbedo.ingestion.overture import query_local_bhubaneswar_footprints

    crossing = box(0.96, 1.02, 1.02, 1.04)
    inside = box(1.02, 1.02, 1.03, 1.03)
    table = pa.table({
        "id": pa.array(["CROSSING", "INSIDE"]),
        "name": pa.array(["Edge Roof", "Inner Roof"]),
        "subtype": pa.array(["residential", "residential"]),
        "building_class": pa.array(["residential", "residential"]),
        "height": pa.array([3.0, 3.0]),
        "num_floors": pa.array([1.0, 1.0]),
        "roof_material": pa.array(["concrete", "concrete"]),
        "roof_color": pa.array(["", ""]),
        "centroid_lon": pa.array([crossing.centroid.x, inside.centroid.x]),
        "centroid_lat": pa.array([crossing.centroid.y, inside.centroid.y]),
        "area_m2": pa.array([100.0, 100.0]),
        "geometry_wkb": pa.array([crossing.wkb, inside.wkb], type=pa.binary()),
    })
    parquet_path = tmp_path / "local_overture.parquet"
    pq.write_table(table, str(parquet_path))

    footprints = query_local_bhubaneswar_footprints(
        1.0, 1.0, 1.1, 1.1, parquet_path=str(parquet_path)
    )

    assert {item.building_id for item in footprints} == {"OVT_CROSSING", "OVT_INSIDE"}


def test_citywide_scenarios_exclude_paint_blocked_roofs(tmp_path):
    """Top-10% scenarios must rank only roofs a cool-coating action can improve."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from openalbedo.ingestion.overture import process_overture_geoparquet

    # HOT_CANYON is a low metal roof between two 30 m (green-roofed) towers ~10 m away,
    # so its roof sky view is small and it is canyon-gated.
    rows = [
        ("BIG_GREEN", "Big Green", 3.0, 1.0, "green", 10000.0, 85.83, 20.29),
        ("HOT_CANYON", "Hot Canyon", 3.0, 1.0, "metal", 100.0, 85.84, 20.30),
        ("TOWER_W", "Tower W", 30.0, 10.0, "green", 150.0, 85.8399, 20.30),
        ("TOWER_E", "Tower E", 30.0, 10.0, "green", 150.0, 85.8401, 20.30),
        ("ELIGIBLE", "Eligible", 2.7, 1.0, "concrete", 2000.0, 85.82, 20.28),
    ]
    input_path = tmp_path / "city_in.parquet"
    output_path = tmp_path / "city_out.parquet"
    pq.write_table(pa.table({
        "id": pa.array([row[0] for row in rows]),
        "name": pa.array([row[1] for row in rows]),
        "subtype": pa.array(["residential"] * len(rows)),
        "building_class": pa.array(["residential"] * len(rows)),
        "height": pa.array([row[2] for row in rows]),
        "num_floors": pa.array([row[3] for row in rows]),
        "roof_material": pa.array([row[4] for row in rows]),
        "roof_color": pa.array([""] * len(rows)),
        "area_m2": pa.array([row[5] for row in rows]),
        "centroid_lon": pa.array([row[6] for row in rows]),
        "centroid_lat": pa.array([row[7] for row in rows]),
    }), str(input_path))

    report = process_overture_geoparquet(
        input_parquet_path=str(input_path),
        output_parquet_path=str(output_path),
        city_area_m2=50000.0,
    )
    scenarios = report["scenarios"]

    for key in ("Scenario_II_Top10_Largest_Roofs", "Scenario_III_Top10_WetBulb_Equity"):
        assert scenarios[key]["buildings_retrofitted"] == 1
        assert scenarios[key]["effective_cool_area_km2"] > 0.0
        assert scenarios[key]["citywide_ambient_cooling_c"] > 0.0


def test_mcp_tool_numeric_errors_are_structured():
    """Agent-supplied junk must return an MCP error, not raise into the server."""
    from openalbedo.agent.mcp import execute_mcp_tool_call

    result = execute_mcp_tool_call(
        "calculate_carbon_and_economic_roi", {"roof_area_m2": "not-a-number"}
    )

    assert result["status"] == "error"
    assert "roof_area_m2" in result["message"] or "could not convert" in result["message"].lower()


def test_rebate_dossier_rejects_negative_audited_area():
    """A negative verified area must not mint a negative payout or carbon credit."""
    from openalbedo.engine.gis_export import generate_rebate_verification_dossier

    dossier = generate_rebate_verification_dossier(
        building_id="NEG-AREA-1",
        photo_proof_hash="poc_test",
        claimed_area_m2=100.0,
        verified_albedo=0.80,
        verified_area_m2=-50.0,
    )

    assert dossier.calculated_rebate_payout_usd == pytest.approx(0.0)
    assert dossier.annual_tco2e_offset >= 0.0
    assert '"verified_area_m2": 0.0' in dossier.dossier_json_str


def test_peak_daytime_wet_bulb_excludes_night_hours():
    """A humid night must not be reported as the daytime wet-bulb peak."""
    from openalbedo.core.crims import simulate_era5_diurnal_time_series
    from openalbedo.ingestion.weather import HourlyWeatherRecord

    records = [
        HourlyWeatherRecord(
            hour=h,
            dry_bulb_c=35.0,
            relative_humidity_pct=95.0 if h < 6 or h > 18 else 20.0,
            solar_irradiance_w_m2=0.0,
            wind_speed_m_s=1.0,
        )
        for h in range(24)
    ]

    result = simulate_era5_diurnal_time_series(0.20, 4.5, records)
    expected_day_peak = max(result.hourly_t_wb_in[6:19])

    assert result.peak_daytime_t_wb_in == pytest.approx(expected_day_peak)
    assert result.peak_nighttime_t_wb_in > result.peak_daytime_t_wb_in


def test_quantization_reports_canonical_backbone_and_measured_size(tmp_path):
    """Quantization must not fabricate an original size or echo an alias."""
    import io

    import torch

    from openalbedo.models.cnn import create_material_classifier
    from openalbedo.models.quantization import export_model_to_int8_onnx

    res = export_model_to_int8_onnx(backbone="vit", output_dir=tmp_path)
    assert res.backbone == "foundation_vit"

    model = create_material_classifier(
        backbone="foundation_vit", pretrained=False, load_default_weights=False
    )
    buf = io.BytesIO()
    torch.save(model.state_dict(), buf)
    expected_mb = round(buf.getbuffer().nbytes / (1024.0 * 1024.0), 2)
    assert res.original_size_mb == pytest.approx(expected_mb, abs=0.01)
    assert res.compression_ratio == pytest.approx(
        round(res.original_size_mb / max(0.01, res.quantized_size_mb), 2)
    )


def test_none_numeric_inputs_use_finite_fallbacks():
    """None must not bypass the isfinite guard and crash scientific helpers."""
    from openalbedo.core.crims import calc_stull_wet_bulb
    from openalbedo.core.geometry import calculate_sky_view_factor
    from openalbedo.core.glint import invert_specular_glint
    from openalbedo.core.thermal_standards import calculate_international_thermal_standards
    from openalbedo.engine.economics import calculate_carbon_and_economic_roi

    unit = np.array([0.0, 0.0, 1.0])
    glint = invert_specular_glint(None, None, unit, unit, unit)
    assert glint.i_obs == pytest.approx(0.20)
    assert math.isfinite(glint.alpha_surface)
    assert glint.alpha_surface >= 0.10

    assert math.isfinite(calc_stull_wet_bulb(None, None))
    svf = calculate_sky_view_factor(None, None)
    assert 0.0 < svf <= 1.0

    std = calculate_international_thermal_standards(None, None, None, None, None)
    assert math.isfinite(std.ashrae_55_pmv)

    roi = calculate_carbon_and_economic_roi(None, None, None, None, None, None, None, None, None)
    assert roi.roof_area_m2 == pytest.approx(20.0)
    assert math.isfinite(roi.payback_period_years)


def test_patch_extractor_uses_wgs84_location_and_requested_gsd():
    """WGS84 patches must stay centred on the parcel and honour the requested GSD."""
    from shapely.geometry import Polygon

    from openalbedo.core.geometry import _wgs84_meters_per_degree
    from openalbedo.models.patch_extractor import TARGET_PIXELS, extract_standardized_patch

    lon, lat = 85.824, 20.296
    poly = Polygon([
        (lon - 0.0002, lat - 0.0002),
        (lon + 0.0002, lat - 0.0002),
        (lon + 0.0002, lat + 0.0002),
        (lon - 0.0002, lat + 0.0002),
    ])
    result = extract_standardized_patch(poly, pixel_resolution_meters=0.5)

    m_lon, m_lat = _wgs84_meters_per_degree(lat)
    expected_center_x = lon * m_lon
    expected_center_y = lat * m_lat
    min_x, min_y, max_x, max_y = result.bbox_meters

    assert (max_x - min_x) == pytest.approx(TARGET_PIXELS * 0.5)
    assert (max_y - min_y) == pytest.approx(TARGET_PIXELS * 0.5)
    assert (min_x + max_x) * 0.5 == pytest.approx(expected_center_x, abs=10.0)
    assert (min_y + max_y) * 0.5 == pytest.approx(expected_center_y, abs=10.0)


def test_canyon_multi_bounce_wall_reflection_is_not_dead_code():
    """Wall reflections should undergo canyon inter-reflection, not vanish."""
    from openalbedo.core.geometry import (
        calculate_canyon_3d_radiation_bounces,
        calculate_sky_view_factor,
    )

    svf = calculate_sky_view_factor(building_height_meters=20.0, street_width_meters=10.0)
    escaped, trapped = calculate_canyon_3d_radiation_bounces(
        building_height_m=20.0,
        street_width_m=10.0,
        roof_albedo=0.0,
        wall_albedo=0.8,
        i_solar=950.0,
        max_bounces=4,
    )

    current = 950.0 * (1.0 - svf) * 0.8
    expected_escaped = 0.0
    for _ in range(4):
        expected_escaped += current * 0.8 * svf
        current *= 0.8 * (1.0 - svf)

    assert escaped == pytest.approx(expected_escaped)
    assert trapped == pytest.approx(current)
    assert trapped > 0.0


def test_spectral_priors_have_pv_entry_and_reject_unknown_materials():
    """Unknown roof names must not silently inherit reinforced-concrete physics."""
    from openalbedo.core.spectral_priors import get_probabilistic_material_prior
    from openalbedo.models.cnn import RooftopMaterial

    pv = get_probabilistic_material_prior(RooftopMaterial.SOLAR_PV_ARRAY.value)
    assert pv.u_mat_mean == pytest.approx(1.5)
    assert pv.albedo_clean_mean < 0.2

    with pytest.raises(ValueError, match="Unknown material"):
        get_probabilistic_material_prior("Definitely Not A Roof")


def test_night_thermal_mass_uses_same_diurnal_ambient_curve():
    """8 PM/11 PM discharge must start from those hours' ambient temperatures."""
    from openalbedo.core.crims import calc_wet_bulb, simulate_building_thermodynamics

    res = simulate_building_thermodynamics(
        albedo=0.20,
        u_mat=5.0,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=950.0,
        cos_theta_z=0.95,
    )

    ambient_8pm = 41.5 - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (20 - 14) / 12.0))
    ambient_11pm = 41.5 - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (23 - 14) / 12.0))
    assert res.t_night_8pm == pytest.approx(round(ambient_8pm + 1.2, 1))
    assert res.t_wb_night_11pm == pytest.approx(
        round(calc_wet_bulb(ambient_11pm + 0.6, 70.0), 2), abs=0.01
    )


def test_care_weights_match_documented_aod_and_soiling_model():
    """CARE weights must use the documented AOD coefficient and soiling decay."""
    from openalbedo.core.radiometry import care_soiling_and_aod_decay

    deltas = [0.0, 30.0, 60.0]
    aods = [0.1, 0.4, 0.8]
    sars = [0.0, 0.2, 0.5]
    weights, soiling = care_soiling_and_aod_decay(
        delta_days_list=deltas,
        aod_list=aods,
        sar_moisture_list=sars,
        k_soiling=0.003,
        lambda_decay=0.05,
    )

    raw = [
        math.exp(-0.05 * dt)
        * math.exp(-1.5 * aod)
        * (1.0 - 0.25 * sar)
        * math.exp(-0.003 * dt)
        for dt, aod, sar in zip(deltas, aods, sars)
    ]
    expected = np.asarray(raw) / np.sum(raw)
    np.testing.assert_allclose(weights, expected, rtol=1e-9)
    np.testing.assert_allclose(soiling, [math.exp(-0.003 * dt) for dt in deltas])


def test_calibrate_building_requires_authentication(round2_platform):
    """The catalog-writing calibration endpoint must reject anonymous callers."""
    client, store = round2_platform
    before = len(store.get_building_analyses("OVT_SE_HOSPITAL_01"))

    r = client.post("/api/v1/calibrate/building", json=CAL_PAYLOAD)

    assert r.status_code == 401, r.text
    assert len(store.get_building_analyses("OVT_SE_HOSPITAL_01")) == before


def test_calibrate_building_enforces_jurisdiction(round2_platform):
    """A BMC-NORTH officer must not write a calibration for a BMC-SE parcel."""
    client, store = round2_platform
    headers = _bearer(client, "north_officer@example.org", "Password!111")
    before = len(store.get_building_analyses("OVT_SE_HOSPITAL_01"))

    r = client.post("/api/v1/calibrate/building", json=CAL_PAYLOAD, headers=headers)

    assert r.status_code == 403, r.text
    assert len(store.get_building_analyses("OVT_SE_HOSPITAL_01")) == before


def test_era5_nocturnal_lag_uses_record_hours_not_positions():
    """Rotated hourly records must still compute lag from their `hour` fields."""
    from openalbedo.core.crims import simulate_era5_diurnal_time_series
    from openalbedo.ingestion.weather import fetch_hourly_era5_diurnal_weather

    weather = fetch_hourly_era5_diurnal_weather(20.296, 85.824, base_peak_temp_c=41.5)
    rotated = weather.hourly_records[18:] + weather.hourly_records[:18]
    result = simulate_era5_diurnal_time_series(0.20, 4.5, rotated)
    hours = [rec.hour for rec in rotated]
    paired = sorted(zip(hours, result.hourly_t_in), key=lambda item: item[0])

    daytime = [temp for hour, temp in paired if 12 <= hour < 18]
    peak = max(daytime) if daytime else max(result.hourly_t_in)
    evening = [(hour, temp) for hour, temp in paired if hour >= 18]
    expected_lag = 0.0
    for _, temp in evening:
        if temp >= peak - 1.5:
            expected_lag += 1.0
        else:
            break

    assert result.nocturnal_heat_retention_lag_hrs == pytest.approx(expected_lag)


def test_hourly_weather_forcing_depends_on_location():
    """Hourly forcing must not be identical for Bhubaneswar and Stockholm."""
    from openalbedo.ingestion.weather import fetch_hourly_era5_diurnal_weather

    bbsr = fetch_hourly_era5_diurnal_weather(
        latitude=20.296, longitude=85.824, base_peak_temp_c=41.5
    )
    stockholm = fetch_hourly_era5_diurnal_weather(
        latitude=59.33, longitude=18.07, base_peak_temp_c=41.5
    )

    assert bbsr.peak_dry_bulb_c == pytest.approx(41.5)
    assert stockholm.peak_dry_bulb_c < bbsr.peak_dry_bulb_c - 5.0
    assert bbsr.hourly_records[14].relative_humidity_pct != stockholm.hourly_records[14].relative_humidity_pct


def test_thermal_tir_does_not_fabricate_orbital_observation():
    """Without a real LST pass the TIR engine must report 'uncalibrated'."""
    from openalbedo.ingestion.thermal_tir import fetch_orbital_thermal_infrared_pass

    stub = fetch_orbital_thermal_infrared_pass(20.296, 85.824, simulated_roof_temp_c=52.0)
    assert stub.is_tir_calibrated is False
    assert stub.observed_lst_celsius is None

    observed = fetch_orbital_thermal_infrared_pass(
        20.296, 85.824, simulated_roof_temp_c=52.0, observed_lst_celsius=49.0
    )
    assert observed.is_tir_calibrated is True
    assert observed.observed_lst_celsius == pytest.approx(49.0)
    assert observed.thermal_bias_delta_c == pytest.approx(-3.0)


def test_tiny_verification_photo_never_produces_nan_attestation():
    """A 1x1 image has no central crop and must be rejected explicitly."""
    import io
    import math

    from PIL import Image

    from openalbedo.community.verification import verify_cool_roof_photo_attestation

    buf = io.BytesIO()
    Image.new("RGB", (1, 1), (255, 255, 255)).save(buf, format="PNG")

    result = verify_cool_roof_photo_attestation(buf.getvalue())

    assert math.isfinite(result.estimated_albedo)
    assert result.verification_status == "REJECTED_INVALID_IMAGE"
    assert ":nan:" not in result.proof_of_cooling_hash


def test_community_ground_truth_is_persisted_and_returned(round2_platform, monkeypatch):
    """Ground-truth measurements must survive submission and duplicate responses."""
    from openalbedo.ingestion.community import CommunityMapStore

    client, _ = round2_platform
    store = CommunityMapStore(round2_platform[1].db_path.parent / "community.db")
    monkeypatch.setattr(app_mod, "_community_store", store)
    payload = {
        "name": "Ground Truth Test Roof",
        "category": "Cool Roof",
        "lat": 20.2970,
        "lon": 85.8390,
        "ground_albedo_measured": 0.82,
        "thermal_camera_temp_c": 34.5,
    }

    first = client.post("/api/v1/community/places", json=payload)
    assert first.status_code == 200, first.text
    row = store.list_all_for_admin()[0]
    assert row["ground_albedo_measured"] == pytest.approx(0.82)
    assert row["thermal_camera_temp_c"] == pytest.approx(34.5)

    duplicate = client.post("/api/v1/community/places", json={**payload, "ground_albedo_measured": 0.95})
    assert duplicate.status_code == 200, duplicate.text
    props = duplicate.json()["properties"]
    assert props["ground_albedo_measured"] == pytest.approx(0.82)
    assert math.isfinite(props["confirmations"])


def test_osm_foot_height_is_converted_to_metres():
    """OSM heights tagged in feet must not be interpreted as metres."""
    from openalbedo.ingestion.osm import infer_osm_building_attributes

    _, _, height_m, _, _, _, _ = infer_osm_building_attributes({"height": "30 ft", "building": "yes"})

    assert height_m == pytest.approx(9.144, abs=0.01)


def test_live_weather_does_not_fabricate_night_solar_radiation(monkeypatch):
    """Zero shortwave radiation at night must stay zero in the forcing payload."""
    from openalbedo.ingestion.osm import GlobalOSMClient

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"current": {
                "temperature_2m": 28.0,
                "relative_humidity_2m": 80.0,
                "shortwave_radiation": 0.0,
                "time": "2026-01-01T23:00",
            }}

    monkeypatch.setattr("openalbedo.ingestion.osm.requests.get", lambda *a, **k: FakeResponse())
    weather = GlobalOSMClient().fetch_live_weather(20.29, 85.82)

    assert weather is not None
    assert weather["i_solar"] == 0.0


def test_change_detection_accepts_timezone_aware_basemap_dates():
    """STAC/GeoJSON timestamps are timezone-aware and must not crash staleness checks."""
    from openalbedo.ingestion.change_detection import detect_rooftop_change_and_staleness

    result = detect_rooftop_change_and_staleness(
        "B-TZ-1",
        0.2,
        basemap_acquisition_date="2024-01-01T00:00:00+00:00",
    )
    assert result.basemap_staleness_months >= 0


def test_stac_null_cloud_cover_is_treated_as_zero():
    """A missing/null STAC cloud-cover property must not break scene ranking."""
    from openalbedo.ingestion.stac import OpenSTACClient, STACSearchQuery

    client = OpenSTACClient()
    client._query_endpoint = lambda *a, **k: [{
        "id": "S2A_NULL_CLOUD",
        "properties": {"datetime": "2026-01-01T10:00:00Z", "eo:cloud_cover": None},
        "bbox": [85.8, 20.2, 85.9, 20.3],
        "assets": {},
    }]
    query = STACSearchQuery(85.8, 20.2, 85.9, 20.3, "2026-01-01", "2026-01-10")

    results = client.search_sentinel2_passes(query)

    assert len(results) == 1
    assert results[0].cloud_cover_percent == 0.0


def test_stac_scene_cache_uses_exact_bbox(monkeypatch):
    """Two nearby viewports in one rounding cell must not share scene metadata."""
    from openalbedo.ingestion import fusion
    from openalbedo.ingestion.stac import STACItemSummary, STACSearchQuery

    class FakeSTAC:
        def __init__(self):
            self.calls = []

        def search_sentinel2_passes(self, query, lambda_decay=0.05):
            self.calls.append(query)
            return [STACItemSummary(
                item_id=f"ITEM_{query.min_lon}",
                datetime_str="2026-01-01T10:00:00Z",
                cloud_cover_percent=1.0,
                bbox=[query.min_lon, query.min_lat, query.max_lon, query.max_lat],
                band_urls={},
                care_recency_weight=0.9,
            )]

    query_a = STACSearchQuery(85.8401, 20.2941, 85.8451, 20.2991, "2026-01-01", "2026-01-10")
    query_b = STACSearchQuery(85.8402, 20.2942, 85.8452, 20.2992, "2026-01-01", "2026-01-10")
    fake = FakeSTAC()
    engine = fusion.LiveSatelliteFusionEngine(stac_client=fake)

    with fusion._CACHE_LOCK:
        fusion._STAC_SEARCH_CACHE.clear()
    try:
        first = engine._search_cached_stac(query_a)
        second = engine._search_cached_stac(query_b)
    finally:
        with fusion._CACHE_LOCK:
            fusion._STAC_SEARCH_CACHE.clear()

    assert len(fake.calls) == 2
    assert first[0].item_id == "ITEM_85.8401"
    assert second[0].item_id == "ITEM_85.8402"


def test_geonames_country_code_cannot_escape_download_directory(tmp_path, monkeypatch):
    """Country codes are filenames; traversal sequences must be rejected."""
    from openalbedo.ingestion.geonames import GeoNamesStore

    store = GeoNamesStore(tmp_path / "geo.db")

    def no_network(*args, **kwargs):
        raise AssertionError("network must not be touched for an invalid country code")

    monkeypatch.setattr("openalbedo.ingestion.geonames._http_session", no_network)
    with pytest.raises(ValueError, match="country code"):
        store.ingest_country_dump("../../etc/passwd")


def test_economics_and_carbon_ledger_clamp_impossible_albedos():
    """Out-of-range albedo must not manufacture carbon credits or payouts."""
    from openalbedo.engine.carbon_ledger import export_verra_vm0042_carbon_ledger
    from openalbedo.engine.economics import calculate_carbon_and_economic_roi

    roi = calculate_carbon_and_economic_roi(
        roof_area_m2=100.0,
        baseline_albedo=-10.0,
        target_albedo=0.75,
        wet_bulb_relief_c=0.0,
    )
    assert roi.effective_cool_area_m2 == pytest.approx(75.0)

    ledger = export_verra_vm0042_carbon_ledger("X", [{
        "roof_area_m2": 100.0,
        "baseline_albedo": 0.2,
        "target_albedo": 5.0,
    }])
    assert ledger.annual_tco2e_offsets == pytest.approx(2.0)

    from openalbedo.agent.mcp import get_mcp_tool_definitions

    roi_schema = next(
        t for t in get_mcp_tool_definitions() if t["name"] == "calculate_carbon_and_economic_roi"
    )["inputSchema"]
    assert roi_schema["properties"]["baseline_albedo"]["minimum"] == 0.0
    assert roi_schema["properties"]["target_albedo"]["maximum"] == 1.0


def test_geotiff_keeps_zero_values_and_reports_effective_resolution():
    """Real zero albedo/priority pixels must be data, and capped rasters must not lie."""
    import io
    import json
    import zipfile

    import rasterio

    from openalbedo.engine.gis_export import export_buildings_to_geotiff

    bundle = export_buildings_to_geotiff("ZeroCity", [
        {
            "building_id": "BLACK-1",
            "centroid_lat": 20.296,
            "centroid_lon": 85.824,
            "albedo_surface": 0.0,
            "t_wb_base_c": 25.0,
        },
        {
            "building_id": "FAR-1",
            "centroid_lat": 70.296,
            "centroid_lon": 85.824,
            "albedo_surface": 0.4,
            "t_wb_base_c": 35.0,
        },
    ], resolution_m=1.0)

    with zipfile.ZipFile(io.BytesIO(bundle.zip_bytes)) as zf:
        metadata = json.loads(zf.read("openalbedo_zerocity_raster_metadata.json"))
        with rasterio.MemoryFile(zf.read("openalbedo_zerocity_thermal_risk.tiff")) as mem:
            with mem.open() as src:
                assert src.nodata is not None and src.nodata < 0
                masks = src.read_masks()
                bands = src.read()
                min_lon, min_lat, max_lon, max_lat = metadata["bounding_box"]
                col = int((85.824 - min_lon) / (max_lon - min_lon) * src.width)
                row = int((max_lat - 20.296) / (max_lat - min_lat) * src.height)
                row = min(src.height - 1, max(0, row))
                col = min(src.width - 1, max(0, col))
                assert masks[:, row, col].min() == 255, "legitimate zeros were marked as nodata"
                assert float(bands[0, row, col]) == 0.0
                assert float(bands[2, row, col]) == 0.0
                effective_m = abs(src.transform.e) * 111_320.0

    assert metadata["resolution_meters"] == pytest.approx(effective_m, rel=0.02)
    assert metadata["resolution_meters"] > 1.0, "4096-pixel cap must be reported"


def test_shapefile_exterior_rings_are_clockwise():
    """ESRI shapefile exterior rings must follow clockwise vertex order."""
    import io
    import struct
    import zipfile

    from openalbedo.engine.gis_export import export_buildings_to_shapefile

    bundle = export_buildings_to_shapefile("TestCity", [{
        "building_id": "RING-1",
        "centroid_lat": 20.296,
        "centroid_lon": 85.824,
        "area_m2": 120.0,
    }])
    with zipfile.ZipFile(io.BytesIO(bundle.zip_bytes)) as zf:
        shp = zf.read("openalbedo_testcity_buildings.shp")

    num_points = struct.unpack_from("<i", shp, 100 + 8 + 4 + 32 + 4)[0]
    start = 100 + 8 + 4 + 32 + 8 + 4
    ring = [
        struct.unpack_from("<dd", shp, start + i * 16)
        for i in range(num_points)
    ]
    twice_area = sum(
        ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
        for i in range(len(ring) - 1)
    )
    assert twice_area < 0, "shapefile exterior ring must be clockwise"


def test_work_orders_skip_paint_blocked_interventions():
    """A PV array must never receive a white-paint work order."""
    from openalbedo.engine.work_orders import generate_building_work_order

    wo = generate_building_work_order(
        "PV-1", 200.0, "None (Preserve Solar PV Array)", 0.0, 0.0
    )

    assert wo.dispatch_status == "NO_ACTION_REQUIRED"
    assert wo.coating_volume_liters == 0.0
    assert wo.estimated_material_cost_usd == 0.0
    assert wo.estimated_labor_hours == 0.0
    assert wo.drone_spray_flight_time_minutes == 0.0


def test_batch_pipeline_keeps_classifier_confidence_and_imagery():
    """Batch inference must not turn uncertain ML predictions into 100 % overrides."""
    from types import SimpleNamespace

    from shapely.geometry import box

    from openalbedo.engine.pipeline import OpenAlbedoPipeline
    from openalbedo.models.cnn import RooftopMaterial

    pipeline = OpenAlbedoPipeline(pretrained=False)
    seen_sources = {}

    class StubPredictor:
        def predict_batch(self, building_polygons, image_sources=None, batch_size=64, use_fp16=True):
            seen_sources["value"] = image_sources
            mat = RooftopMaterial.REINFORCED_CONCRETE
            return [
                SimpleNamespace(material=mat, confidence=0.31),
                SimpleNamespace(material=mat, confidence=0.44),
            ]

    pipeline.predictor = StubPredictor()
    polys = [box(85.824, 20.296, 85.825, 20.297), box(85.826, 20.296, 85.827, 20.297)]
    assessments = pipeline.evaluate_building_batch(
        ["B1", "B2"], polys, image_sources=["img-a", "img-b"], observed_albedo=0.30
    )

    assert seen_sources["value"] == ["img-a", "img-b"]
    assert assessments[0].material_confidence == pytest.approx(0.31)
    assert assessments[1].material_confidence == pytest.approx(0.44)


def test_classifier_has_one_logit_per_known_material():
    """The CNN output layer must cover all six priors, including Solar PV."""
    import torch

    from openalbedo.models.cnn import create_material_classifier, MATERIAL_PRIORS, get_default_weights_path

    model = create_material_classifier(backbone="mobilenet_v3_small", pretrained=False)
    out = model(torch.zeros(1, 3, 64, 64))
    assert out.shape[1] == len(MATERIAL_PRIORS) == 6

    # A genuine six-class checkpoint must load into a six-output head.
    checkpoint = torch.load(str(get_default_weights_path("mobilenet_v3_small")), map_location="cpu", weights_only=True)
    state = checkpoint["state_dict"] if isinstance(checkpoint, dict) and "state_dict" in checkpoint else checkpoint
    new_state = {}
    for key, value in state.items():
        if key == "backbone.classifier.3.weight":
            value = torch.cat([value, torch.zeros(1, value.shape[1])], dim=0)
        elif key == "backbone.classifier.3.bias":
            value = torch.cat([value, torch.tensor([-1.0])], dim=0)
        new_state[key] = value
    path = get_default_weights_path("mobilenet_v3_small").parent / "_round2_six_class_test.pth"
    torch.save({"state_dict": new_state}, str(path))
    try:
        loaded = create_material_classifier(
            backbone="mobilenet_v3_small", pretrained=False, weights_path=str(path)
        )
        assert loaded(torch.zeros(1, 3, 64, 64)).shape[1] == 6
    finally:
        path.unlink(missing_ok=True)


def test_retroreflective_override_preserves_true_sky_view_factor():
    """Retroreflection changes shortwave escape, not the canyon's geometric SVF."""
    from openalbedo.core.geometry import (
        calculate_sky_view_factor,
        evaluate_retroreflective_canyon_override,
    )

    # Low roof facing 25 m-taller neighbours: roof sky view equals the street formula for 25 m.
    true_svf = calculate_sky_view_factor(25.0, 6.0)
    gating = evaluate_retroreflective_canyon_override(
        building_height_m=3.0,
        street_width_m=6.0,
        use_retroreflective=True,
        neighbour_height_m=28.0,
    )

    assert true_svf < 0.35
    assert gating.svf == pytest.approx(true_svf)
    assert "Retro-Reflective" in gating.recommended_intervention


def test_retroreflective_does_not_change_baseline_heat_risk():
    """Retroreflection is a proposed intervention, not an existing roof property."""
    from shapely.geometry import box

    from openalbedo.engine.pipeline import OpenAlbedoPipeline
    from openalbedo.models.cnn import RooftopMaterial

    poly = box(85.824, 20.296, 85.825, 20.297)
    pipeline = OpenAlbedoPipeline(pretrained=False)
    kwargs = dict(
        footprint_polygon=poly,
        height_m=20.0,
        street_width_m=8.0,
        observed_albedo=0.30,
        override_material=RooftopMaterial.REINFORCED_CONCRETE,
    )
    plain = pipeline.evaluate_building("RETRO_OFF", **kwargs)
    retro = pipeline.evaluate_building("RETRO_ON", **kwargs, use_retroreflective=True)

    assert retro.baseline_indoor_temp_c == pytest.approx(plain.baseline_indoor_temp_c)
    assert retro.baseline_indoor_wet_bulb_c == pytest.approx(plain.baseline_indoor_wet_bulb_c)
    assert retro.nocturnal_11pm_wet_bulb_c == pytest.approx(plain.nocturnal_11pm_wet_bulb_c)
    assert retro.post_retrofit_indoor_temp_c < retro.baseline_indoor_temp_c


def test_improvement_tiers_preserve_valid_zero_values(monkeypatch):
    """Valid zeros (equator, enclosed canyon, dark roof) must not become defaults."""
    from types import SimpleNamespace

    rb = importlib.import_module("openalbedo.api.routers_buildings")
    solar_latitudes = []
    simulations = []

    def fake_solar(latitude_deg, day_of_year, solar_hour):
        solar_latitudes.append(latitude_deg)
        return 45.0, 0.0, 0.0

    def fake_simulate(**kwargs):
        simulations.append(kwargs)
        return SimpleNamespace(t_in=30.0, t_wb_in=25.0)

    monkeypatch.setattr(rb, "compute_solar_position", fake_solar)
    monkeypatch.setattr(rb, "simulate_building_thermodynamics", fake_simulate)

    rb.compute_real_improvement_tiers({
        "material": "Reinforced Concrete Slab",
        "area_m2": 0.0,
        "height_m": 0.0,
        "svf": 0.0,
        "centroid_lat": 0.0,
        "albedo_surface": 0.0,
        "is_canyon_gated": False,
    })

    assert solar_latitudes[0] == 0.0
    assert simulations[0]["svf"] == 0.0
    assert simulations[0]["albedo"] == 0.0
    assert simulations[0]["a_roof"] == 12.0


def test_public_views_perturb_exact_parcel_locations(round2_platform, monkeypatch):
    """Anonymous/public building views must not expose exact parcel coordinates."""
    client, store = round2_platform
    from openalbedo.engine import privacy as privacy_mod

    def fake_privacy(latitude, longitude, is_authenticated_municipal=False, noise_radius_meters=150.0):
        assert is_authenticated_municipal is False
        return round(latitude + 1.0, 6), round(longitude + 1.0, 6), True

    monkeypatch.setattr(privacy_mod, "apply_differential_spatial_privacy", fake_privacy)
    store.create_user(
        email="se_officer@example.org",
        full_name="SE Officer",
        password="Password!555",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )
    rec = store.get_building_record("OVT_SE_HOSPITAL_01")

    anon_profile = client.get("/api/v1/buildings/OVT_SE_HOSPITAL_01").json()["building"]
    assert anon_profile["centroid_lat"] == pytest.approx(rec["centroid_lat"] + 1.0)
    assert anon_profile["centroid_lon"] == pytest.approx(rec["centroid_lon"] + 1.0)
    assert not anon_profile.get("geometry")

    anon_search = client.get("/api/v1/buildings/search", params={"q": "Hospital"}).json()["items"][0]
    assert anon_search["centroid_lat"] == pytest.approx(rec["centroid_lat"] + 1.0)
    assert anon_search["centroid_lon"] == pytest.approx(rec["centroid_lon"] + 1.0)

    se_headers = _bearer(client, "se_officer@example.org", "Password!555")
    auth_profile = client.get(
        "/api/v1/buildings/OVT_SE_HOSPITAL_01", headers=se_headers
    ).json()["building"]
    assert auth_profile["centroid_lat"] == rec["centroid_lat"]
    assert auth_profile["centroid_lon"] == rec["centroid_lon"]
    assert auth_profile.get("geometry")

    auth_search = client.get(
        "/api/v1/buildings/search",
        params={"q": "Hospital", "jurisdiction": "BMC-SE"},
        headers=se_headers,
    ).json()["items"][0]
    assert auth_search["centroid_lat"] == rec["centroid_lat"]
    assert auth_search["centroid_lon"] == rec["centroid_lon"]


def test_public_building_search_does_not_leak_municipal_case_fields(round2_platform):
    """Anonymous/public search must not expose internal verification case data."""
    client, store = round2_platform
    actor = store.authenticate_user("north_officer@example.org", "Password!111")
    assert actor is not None
    secret_remark = "PRIVATE_INSPECTION_REMARK_9F3A"
    store.update_municipal_case(
        "OVT_SE_HOSPITAL_01",
        "BMC-SE",
        actor,
        verification_status="field_verified",
        inspection_status="scheduled",
        assigned_officer_id=actor.user_id,
        remark=secret_remark,
        action_label="round2_test_seed",
    )
    store.create_user(
        email="se_officer@example.org",
        full_name="SE Officer",
        password="Password!555",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )

    case_keys = {"verification_status", "inspection_status", "assigned_officer_name", "latest_remark"}
    anon = client.get("/api/v1/buildings/search", params={"q": "Hospital"})
    assert anon.status_code == 200, anon.text
    assert case_keys.isdisjoint(anon.json()["items"][0])

    homeowner_headers = _bearer(client, "homeowner@example.org", "Password!222", portal_type="homeowner")
    public = client.get(
        "/api/v1/buildings/search",
        params={"q": "Hospital"},
        headers=homeowner_headers,
    )
    assert public.status_code == 200, public.text
    assert case_keys.isdisjoint(public.json()["items"][0])

    se_headers = _bearer(client, "se_officer@example.org", "Password!555")
    authorized = client.get(
        "/api/v1/buildings/search",
        params={"q": "Hospital", "jurisdiction": "BMC-SE"},
        headers=se_headers,
    )
    assert authorized.status_code == 200, authorized.text
    item = authorized.json()["items"][0]
    assert case_keys.issubset(item)
    assert item["latest_remark"] == secret_remark


def test_glint_floor_applies_to_dark_specular_roofs():
    """A flagged glint must not leave a dark metal roof uncorrected."""
    from openalbedo.core.glint import invert_specular_glint

    vec = np.array([0.0, 0.3, 0.95])
    result = invert_specular_glint(
        observed_intensity=0.08,
        alpha_base=0.08,
        normal=vec,
        solar_vector=vec,
        view_vector=vec,
        roughness_m=0.15,
        ks=0.65,
    )

    assert result.is_glint_flagged is True
    assert result.alpha_surface >= 0.10, "physical albedo floor must still apply to dark roofs"


def test_save_building_cannot_create_catalog_parcel(round2_platform):
    """A private bookmark must not inject an unvalidated parcel into the shared catalog."""
    client, store = round2_platform
    headers = _bearer(client, "homeowner@example.org", "Password!222", portal_type="homeowner")
    before = store.count_indexed_buildings()

    r = client.post(
        "/api/v1/homeowner/saved-buildings",
        json={
            "building_id": "FAKE_BOOKMARK_PARCEL",
            "custom_label": "My fake parcel",
            "snapshot": {
                "geometry": {"type": "Polygon", "coordinates": SE_COORDS},
                "name": "Fabricated Clinic",
                "area_m2": 999999.0,
                "height_m": 500.0,
                "material": "Reinforced Concrete Slab",
                "albedo_base": 0.99,
            },
        },
        headers=headers,
    )

    assert r.status_code == 404, r.text
    assert store.count_indexed_buildings() == before


def test_override_material_is_not_recorded_as_cnn_prediction(round2_platform):
    """A human override must retain its provenance in the catalog."""
    client, store = round2_platform
    headers = _bearer(client, "homeowner@example.org", "Password!222", portal_type="homeowner")
    payload = {**CAL_PAYLOAD, "override_material": "Reinforced Concrete Slab"}

    r = client.post("/api/v1/calibrate/building", json=payload, headers=headers)

    assert r.status_code == 200, r.text
    rec = store.get_building_record("OVT_SE_HOSPITAL_01")
    assert rec["material_source"] == "user_override"
    assert rec["material_confidence"] is None


def test_inspect_point_cannot_overwrite_another_jurisdiction(round2_platform):
    """A scoped officer must not repoint or overwrite an existing parcel."""
    client, store = round2_platform
    before = store.get_building_record("OVT_SE_HOSPITAL_01")
    headers = _bearer(client, "north_officer@example.org", "Password!111")

    r = client.post("/api/v1/buildings/inspect-point", headers=headers, json={
        "building_id": "OVT_SE_HOSPITAL_01",
        "geometry": {"type": "Polygon", "coordinates": NORTH_COORDS},
        "name": "Hijacked North Parcel",
        "city": "Bhubaneswar",
        "height_m": 40.0,
        "street_width_m": 4.0,
        "material": "Reinforced Concrete Slab",
        "albedo_surface": 0.9,
        "source_dataset": "test-hijack",
    })

    assert r.status_code == 403, r.text
    after = store.get_building_record("OVT_SE_HOSPITAL_01")
    assert after["name"] == before["name"]
    assert after["geometry"] == before["geometry"]
    assert after["height_m"] == before["height_m"]


def test_officer_assignment_rejects_cross_jurisdiction_officer(round2_platform):
    """A zone officer must not assign a case to personnel from another zone."""
    client, store = round2_platform
    north_user = store.authenticate_user("north_officer@example.org", "Password!111")
    assert north_user is not None
    store.create_user(
        email="se_officer@example.org",
        full_name="SE Officer",
        password="Password!555",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )
    se_user = store.authenticate_user("se_officer@example.org", "Password!555")
    assert se_user is not None
    headers = _bearer(client, "north_officer@example.org", "Password!111")

    bad = client.post(
        "/api/v1/municipal/buildings/OVT_NORTH_SCHOOL_01/assign",
        json={"assigned_officer_id": se_user.user_id, "remark": "Cross-zone assignment"},
        headers=headers,
    )
    assert bad.status_code == 403, bad.text
    case = store.get_municipal_case("OVT_NORTH_SCHOOL_01")
    assert case["assigned_officer_id"] == ""

    good = client.post(
        "/api/v1/municipal/buildings/OVT_NORTH_SCHOOL_01/assign",
        json={"assigned_officer_id": north_user.user_id, "remark": "In-zone assignment"},
        headers=headers,
    )
    assert good.status_code == 200, good.text
    assert store.get_municipal_case("OVT_NORTH_SCHOOL_01")["assigned_officer_id"] == north_user.user_id


def test_officers_directory_is_jurisdiction_scoped(round2_platform):
    """A zone officer must not enumerate officers in another zone."""
    client, store = round2_platform
    store.create_user(
        email="south_officer@example.org",
        full_name="South Officer",
        password="Password!333",
        role="municipal_officer",
        jurisdiction="BMC-SE",
    )
    headers = _bearer(client, "north_officer@example.org", "Password!111")

    r = client.get("/api/v1/municipal/officers", headers=headers)

    assert r.status_code == 200, r.text
    emails = {u["email"] for u in r.json()["officers"]}
    assert "north_officer@example.org" in emails
    assert "south_officer@example.org" not in emails


def test_municipal_overview_analysis_count_is_jurisdiction_scoped(round2_platform):
    """Overview counters must not leak another zone's analysis volume."""
    client, store = round2_platform
    _record_analysis(store, "OVT_SE_HOSPITAL_01")
    _record_analysis(store, "OVT_SE_HOSPITAL_01")
    _record_analysis(store, "OVT_NORTH_SCHOOL_01")
    headers = _bearer(client, "north_officer@example.org", "Password!111")

    r = client.get("/api/v1/municipal/overview", headers=headers)

    assert r.status_code == 200, r.text
    assert r.json()["total_live_analyses_recorded"] == 1
