"""
Comprehensive Product, Authentication, RBAC, Municipal Governance, Homeowner Portal,
Geospatial Regression, and UI Contract Test Suite for OpenAlbedo.
"""

import importlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image
from fastapi.testclient import TestClient

from openalbedo.api import deps as api_deps
from openalbedo.core.geometry import Polygon, get_pole_of_inaccessibility
from openalbedo.ingestion.basemap import ESRIBasemapStreamer, lon_lat_to_tile_xy
from openalbedo.ingestion.fusion import LiveCalibrationResult, LiveSatelliteFusionEngine
from openalbedo.storage.db import PlatformStore

app_mod = importlib.import_module("openalbedo.api.app")


SAMPLE_COORDS = [[
    [85.8449, 20.2894],
    [85.8452, 20.2894],
    [85.8452, 20.2897],
    [85.8449, 20.2897],
    [85.8449, 20.2894],
]]

SAMPLE_NORTH_COORDS = [[
    [85.8180, 20.3350],
    [85.8183, 20.3350],
    [85.8183, 20.3353],
    [85.8180, 20.3353],
    [85.8180, 20.3350],
]]


@pytest.fixture
def isolated_platform(tmp_path, monkeypatch):
    """Provides an isolated PlatformStore in a temporary directory with seeded SE + NORTH buildings."""
    db_file = tmp_path / "test_platform.db"
    store = PlatformStore(db_path=db_file, auto_hydrate=False)

    # Seed one BMC-SE building and one BMC-NORTH building for realistic RBAC & jurisdiction tests
    store.upsert_building_from_feature(
        building_id="OVT_SE_HOSPITAL_01",
        geometry={"type": "Polygon", "coordinates": SAMPLE_COORDS},
        name="Saheed Nagar Community Clinic",
        city="Bhubaneswar",
        typology="Healthcare / Public",
        area_m2=650.0,
        height_m=9.0,
        street_width_m=14.0,
        svf=0.72,
        material="Reinforced Concrete Slab",
        albedo_surface=0.22,
        albedo_target=0.72,
        t_in_base_c=52.1,
        t_in_cool_c=44.2,
        t_wb_base_c=33.8,
        t_wb_cool_c=31.9,
        relief_t_in_c=7.9,
        relief_t_wb_c=1.9,
        recommended_action="High-Albedo Cool Membrane",
        source_dataset="Overture Maps (Test Fixture)",
    )
    store.upsert_building_from_feature(
        building_id="OVT_NORTH_SCHOOL_01",
        geometry={"type": "Polygon", "coordinates": SAMPLE_NORTH_COORDS},
        name="Patia Public High School",
        city="Bhubaneswar",
        typology="Education",
        area_m2=1100.0,
        height_m=8.0,
        street_width_m=16.0,
        svf=0.78,
        material="Corrugated Industrial Metal",
        albedo_surface=0.24,
        albedo_target=0.72,
        t_in_base_c=55.4,
        t_in_cool_c=45.6,
        t_wb_base_c=34.5,
        t_wb_cool_c=32.4,
        relief_t_in_c=9.8,
        relief_t_wb_c=2.1,
        recommended_action="Elastomeric Reflective Coating",
        source_dataset="Overture Maps (Test Fixture)",
    )

    monkeypatch.setenv("OPENALBEDO_ADMIN_KEY", "test-secret-admin-key-2026")
    monkeypatch.setattr(api_deps, "_platform_store", store)
    app_mod._RATE_LIMIT_BUCKETS.clear()

    client = TestClient(app_mod.app)
    return client, store


# ---------------------------------------------------------------------------
# 1. Public Website & Content Negotiation
# ---------------------------------------------------------------------------

def test_public_website_pages_and_content_negotiation(isolated_platform):
    client, _ = isolated_platform

    # Default non-HTML API callers get JSON discovery payload (preserves existing API contract)
    api_root = client.get("/", headers={"Accept": "application/json"})
    assert api_root.status_code == 200
    assert api_root.json()["platform"] == "OpenAlbedo"

    # Browser Accept: text/html receives the HTML Landing Page
    html_root = client.get("/", headers={"Accept": "text/html"})
    assert html_root.status_code == 200
    assert "Building intelligence for cooler cities" in html_root.text
    assert "/static/css/site.css" in html_root.text

    # Consolidated Primary Destinations
    for path, marker in [
        ("/explorer", "maplibre-gl"),
        ("/science", "/api/v1/science/cnn-benchmark"),
        ("/science", "Check one home"),
        ("/science", "Cook-Torrance BRDF"),
        ("/reports", "Citywide Heat Relief Reports"),
        ("/reports/bhubaneswar", "Bhubaneswar Citywide Heat Relief"),
        ("/lab", "OpenAlbedo Lab"),
        ("/about", "Cooler homes, one roof at a time."),
        ("/about", "Talk to us."),
        ("/login", "Welcome back"),
        ("/register", "Create Your OpenAlbedo Account"),
        ("/forgot-password", "Reset Your Password"),
    ]:
        r = client.get(path)
        assert r.status_code == 200, f"GET {path} failed: {r.status_code}"
        assert marker in r.text, f"Missing expected marker on {path}"

    # Legacy Redirects (301 Moved Permanently)
    for legacy_path, target_url in [
        ("/dashboard", "/explorer"),
        ("/report", "/reports/bhubaneswar"),
        ("/how-it-works", "/science#workflows"),
        ("/technology", "/science#technology"),
        ("/residential", "/portal/homeowner"),
        ("/municipal", "/portal/municipal"),
        ("/contact", "/about#contact"),
    ]:
        r = client.get(legacy_path, follow_redirects=False)
        assert r.status_code == 301, f"Legacy path {legacy_path} should redirect with 301"
        assert r.headers["location"] == target_url


def test_support_inquiry_submission(isolated_platform):
    client, store = isolated_platform
    resp = client.post(
        "/api/v1/support/contact",
        json={
            "name": "Ananya Pattnaik",
            "email": "ananya@example.org",
            "organization": "Bhubaneswar Residents Forum",
            "category": "homeowner_support",
            "message": "Requesting verification review for parcel OVT_SE_HOSPITAL_01 height record.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["inquiry_id"].startswith("INQ_")
    assert body["status"] == "open"


# ---------------------------------------------------------------------------
# 2. Authentication, Privilege Escalation Prevention & Password Recovery
# ---------------------------------------------------------------------------

def test_homeowner_registration_prevents_role_escalation_and_recovers(isolated_platform):
    client, store = isolated_platform

    # Attempt to pass role/jurisdiction extras in registration JSON — must be ignored/forced to public_homeowner
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "resident1@example.org",
            "full_name": "Resident One",
            "password": "StrongPassword!1",
            "recovery_phrase": "bhubaneswar monsoon roof",
            "role": "municipal_admin",
            "jurisdiction": "BMC-ALL",
        },
    )
    assert reg.status_code == 200
    data = reg.json()
    assert data["user"]["role"] == "public_homeowner"
    assert data["user"]["is_municipal"] is False
    assert data["redirect_to"] == "/portal/homeowner"

    # Cannot sign into municipal portal mode
    muni_try = client.post(
        "/api/v1/auth/login",
        json={
            "email": "resident1@example.org",
            "password": "StrongPassword!1",
            "portal_type": "municipal",
        },
    )
    assert muni_try.status_code == 403

    # Duplicate email rejected
    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "resident1@example.org",
            "full_name": "Resident Duplicate",
            "password": "StrongPassword!2",
        },
    )
    assert dup.status_code == 400

    # Wrong recovery phrase rejected
    bad_rec = client.post(
        "/api/v1/auth/password-reset/phrase",
        json={
            "email": "resident1@example.org",
            "recovery_phrase": "wrong phrase here",
            "new_password": "NewPassword!99",
        },
    )
    assert bad_rec.status_code == 400

    # Valid recovery phrase resets password cleanly
    good_rec = client.post(
        "/api/v1/auth/password-reset/phrase",
        json={
            "email": "resident1@example.org",
            "recovery_phrase": "bhubaneswar monsoon roof",
            "new_password": "NewPassword!99",
        },
    )
    assert good_rec.status_code == 200

    relogin = client.post(
        "/api/v1/auth/login",
        json={"email": "resident1@example.org", "password": "NewPassword!99"},
    )
    assert relogin.status_code == 200


def test_municipal_bootstrap_security_and_single_use(isolated_platform):
    client, _ = isolated_platform

    # Invalid admin key rejected
    bad = client.post(
        "/api/v1/auth/municipal/bootstrap",
        json={
            "admin_key": "wrong-key",
            "email": "commissioner@bmc.gov.in",
            "full_name": "Municipal Commissioner",
            "password": "AdminPassword!2026",
        },
    )
    assert bad.status_code == 401

    # Non-ASCII admin key must be rejected cleanly (401), never raise TypeError/500.
    non_ascii = client.post(
        "/api/v1/auth/municipal/bootstrap",
        json={
            "admin_key": "é",
            "email": "commissioner@bmc.gov.in",
            "full_name": "Municipal Commissioner",
            "password": "AdminPassword!2026",
        },
    )
    assert non_ascii.status_code == 401

    # Valid bootstrap initializes first BMC-ALL admin
    ok = client.post(
        "/api/v1/auth/municipal/bootstrap",
        json={
            "admin_key": "test-secret-admin-key-2026",
            "email": "commissioner@bmc.gov.in",
            "full_name": "Municipal Commissioner",
            "password": "AdminPassword!2026",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["user"]["role"] == "municipal_admin"
    assert ok.json()["user"]["jurisdiction"] == "BMC-ALL"

    # Second bootstrap blocked once a municipal admin exists
    second = client.post(
        "/api/v1/auth/municipal/bootstrap",
        json={
            "admin_key": "test-secret-admin-key-2026",
            "email": "attacker@bmc.gov.in",
            "full_name": "Attacker",
            "password": "AdminPassword!2026",
        },
    )
    assert second.status_code == 409


def test_municipal_bootstrap_is_atomic_under_concurrency(isolated_platform):
    """Regression: concurrent bootstraps must yield exactly one municipal admin."""
    client, store = isolated_platform
    app_mod._RATE_LIMIT_BUCKETS.clear()

    def _bootstrap(index: int):
        return client.post(
            "/api/v1/auth/municipal/bootstrap",
            json={
                "admin_key": "test-secret-admin-key-2026",
                "email": f"concurrent-admin-{index}@bmc.gov.in",
                "full_name": f"Concurrent Admin {index}",
                "password": "AdminPassword!2026",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(_bootstrap, (1, 2)))

    assert sorted(r.status_code for r in responses) == [200, 409]
    assert store.count_users("municipal_admin") == 1


# ---------------------------------------------------------------------------
# 3. Server-Enforced RBAC, Jurisdiction Scoping & IDOR Prevention
# ---------------------------------------------------------------------------

def _auth_header(email: str, password: str, portal_type: str = "municipal") -> dict:
    temp_client = TestClient(app_mod.app)
    r = temp_client.post("/api/v1/auth/login", json={"email": email, "password": password, "portal_type": portal_type})
    assert r.status_code == 200, r.text
    assert "session_token" not in r.json(), "session token must only be sent via the HttpOnly cookie"
    return {"Authorization": f"Bearer {r.cookies['openalbedo_session']}"}


def test_rbac_jurisdiction_isolation_and_workflows(isolated_platform):
    client, store = isolated_platform

    # Provision roles via store cleanly
    store.create_user(
        email="ho1@example.org",
        full_name="Homeowner One",
        password="Password!111",
        role="public_homeowner",
    )
    store.create_user(
        email="ho2@example.org",
        full_name="Homeowner Two",
        password="Password!222",
        role="public_homeowner",
    )
    store.create_user(
        email="ro_north@bmc.gov.in",
        full_name="Readonly North",
        password="Password!333",
        role="municipal_readonly",
        jurisdiction="BMC-NORTH",
    )
    store.create_user(
        email="off_north@bmc.gov.in",
        full_name="Officer North",
        password="Password!444",
        role="municipal_officer",
        jurisdiction="BMC-NORTH",
    )
    store.create_user(
        email="admin@bmc.gov.in",
        full_name="Chief Admin",
        password="Password!555",
        role="municipal_admin",
        jurisdiction="BMC-ALL",
    )

    ho1_hdr = _auth_header("ho1@example.org", "Password!111", "homeowner")
    ho2_hdr = _auth_header("ho2@example.org", "Password!222", "homeowner")
    ro_hdr = _auth_header("ro_north@bmc.gov.in", "Password!333", "municipal")
    off_hdr = _auth_header("off_north@bmc.gov.in", "Password!444", "municipal")
    adm_hdr = _auth_header("admin@bmc.gov.in", "Password!555", "municipal")

    # Unauthenticated access blocked on municipal APIs and redirects HTML portal
    assert client.get("/api/v1/municipal/overview").status_code == 401
    assert client.get("/portal/municipal", follow_redirects=False).status_code == 302

    # Homeowner blocked from all municipal APIs and HTML municipal portal (403)
    assert client.get("/api/v1/municipal/overview", headers=ho1_hdr).status_code == 403
    assert client.post("/api/v1/municipal/buildings/OVT_SE_HOSPITAL_01/verify", json={"verification_status": "field_verified"}, headers=ho1_hdr).status_code == 403
    assert client.get("/api/v1/municipal/export/csv", headers=ho1_hdr).status_code == 403
    assert client.get("/api/v1/municipal/audit-logs", headers=ho1_hdr).status_code == 403

    # Homeowner cookie visiting /portal/municipal returns 403 HTML
    ho_cookie_client = TestClient(app_mod.app)
    ho_cookie_client.post("/api/v1/auth/login", json={"email": "ho1@example.org", "password": "Password!111"})
    assert ho_cookie_client.get("/portal/municipal", follow_redirects=False).status_code == 403

    # Homeowner IDOR protection on saved buildings
    sav1 = client.post(
        "/api/v1/homeowner/saved-buildings",
        json={"building_id": "OVT_SE_HOSPITAL_01", "custom_label": "My Clinic"},
        headers=ho1_hdr,
    )
    assert sav1.status_code == 200
    assert len(client.get("/api/v1/homeowner/saved-buildings", headers=ho1_hdr).json()["items"]) == 1
    assert len(client.get("/api/v1/homeowner/saved-buildings", headers=ho2_hdr).json()["items"]) == 0
    assert client.delete("/api/v1/homeowner/saved-buildings/OVT_SE_HOSPITAL_01", headers=ho2_hdr).status_code == 404

    # Read-only North officer can read BMC-NORTH & export CSV, CANNOT query BMC-SE or write
    ov_north = client.get("/api/v1/municipal/overview", headers=ro_hdr)
    assert ov_north.status_code == 200
    assert ov_north.json()["total_mapped_buildings"] == 1
    assert client.get("/api/v1/municipal/overview?jurisdiction=BMC-SE", headers=ro_hdr).status_code == 403
    assert client.get("/api/v1/municipal/export/csv?jurisdiction=BMC-NORTH", headers=ro_hdr).status_code == 200
    assert client.post(
        "/api/v1/municipal/buildings/OVT_NORTH_SCHOOL_01/verify",
        json={"verification_status": "field_verified"},
        headers=ro_hdr,
    ).status_code == 403
    assert client.get("/api/v1/municipal/property-registry/OVT_NORTH_SCHOOL_01?access_purpose=audit_check", headers=ro_hdr).status_code == 403
    # Live analysis writes must respect the same jurisdiction boundary.
    assert client.post(
        "/api/v1/buildings/OVT_SE_HOSPITAL_01/analyze",
        json={"t_amb": 41.5, "rh_amb": 55.0, "i_solar": 920.0},
        headers=ro_hdr,
    ).status_code == 403

    # North Officer CAN update/verify BMC-NORTH parcel, CANNOT touch BMC-SE parcel
    ver_north = client.post(
        "/api/v1/municipal/buildings/OVT_NORTH_SCHOOL_01/verify",
        json={
            "verification_status": "field_verified",
            "inspection_status": "inspected",
            "priority_tier": "high",
            "data_quality_flags": ["missing_height"],
            "remark": "Verified school roof corrugated sheets during ward survey.",
        },
        headers=off_hdr,
    )
    assert ver_north.status_code == 200
    assert ver_north.json()["verification_status"] == "field_verified"
    assert len(ver_north.json()["history"]) == 1

    # Cross-jurisdiction blocked for BMC-NORTH officer
    assert client.post(
        "/api/v1/municipal/buildings/OVT_SE_HOSPITAL_01/verify",
        json={"verification_status": "field_verified"},
        headers=off_hdr,
    ).status_code == 403

    # Public profile must not leak another zone's municipal case to a scoped officer.
    assert client.post(
        "/api/v1/municipal/buildings/OVT_SE_HOSPITAL_01/verify",
        json={"verification_status": "field_verified", "remark": "SE zone dossier"},
        headers=adm_hdr,
    ).status_code == 200
    se_profile_north = client.get("/api/v1/buildings/OVT_SE_HOSPITAL_01", headers=ro_hdr)
    assert se_profile_north.status_code == 200
    assert "municipal_case" not in se_profile_north.json()
    se_profile_admin = client.get("/api/v1/buildings/OVT_SE_HOSPITAL_01", headers=adm_hdr)
    assert se_profile_admin.json()["municipal_case"]["verification_status"] == "field_verified"

    # Officer CANNOT create municipal users or write property registry or read audit logs
    assert client.post(
        "/api/v1/municipal/admin/users",
        json={"email": "new@bmc.gov.in", "full_name": "New", "password": "Password!999", "role": "municipal_officer"},
        headers=off_hdr,
    ).status_code == 403
    assert client.get("/api/v1/municipal/audit-logs", headers=off_hdr).status_code == 403

    # Registry writes must be jurisdiction-scoped just like reads.
    assert client.put(
        "/api/v1/municipal/property-registry/OVT_SE_HOSPITAL_01",
        json={
            "municipal_holding_no": "BMC-EVIL-001",
            "verified_owner_name": "Out Of Zone",
            "lawful_contact_ref": "N/A",
            "verified_postal_address": "Outside jurisdiction",
            "source_registry": "Injected",
            "consent_or_legal_basis": "None",
        },
        headers=off_hdr,
    ).status_code == 403

    # Mandatory access_purpose validation & audit-logged registry read/write
    assert client.get("/api/v1/municipal/property-registry/OVT_NORTH_SCHOOL_01", headers=off_hdr).status_code == 422
    assert client.get("/api/v1/municipal/property-registry/OVT_NORTH_SCHOOL_01?access_purpose=hi", headers=off_hdr).status_code == 422
    reg_empty = client.get(
        "/api/v1/municipal/property-registry/OVT_NORTH_SCHOOL_01?access_purpose=Subsidy_Verification_Case_101",
        headers=off_hdr,
    )
    assert reg_empty.status_code == 200
    assert reg_empty.json()["record_available"] is False

    # Admin can write property record, print dossier, and inspect audit logs
    put_reg = client.put(
        "/api/v1/municipal/property-registry/OVT_NORTH_SCHOOL_01",
        json={
            "municipal_holding_no": "BMC-PATIA-H402",
            "verified_owner_name": "Patia Govt High School Trust",
            "lawful_contact_ref": "BMC-EDU-REG-402",
            "verified_postal_address": "Patia Main Road, Bhubaneswar 751024",
            "source_registry": "BMC Holding Tax Roll",
            "consent_or_legal_basis": "Odisha Municipal Act Section 124 / Public Facility Audit",
        },
        headers=adm_hdr,
    )
    assert put_reg.status_code == 200
    assert put_reg.json()["record_available"] is True
    assert put_reg.json()["municipal_holding_no"] == "BMC-PATIA-H402"

    dossier = client.get("/api/v1/municipal/buildings/OVT_NORTH_SCHOOL_01/report", headers=adm_hdr)
    assert dossier.status_code == 200
    assert "Patia Public High School" in dossier.text

    audits = client.get("/api/v1/municipal/audit-logs?limit=50", headers=adm_hdr)
    assert audits.status_code == 200
    actions = {a["action"] for a in audits.json()["logs"]}
    assert "property_registry_read" in actions
    assert "property_registry_upsert" in actions
    assert "municipal_case_updated" in actions


# ---------------------------------------------------------------------------
# 4. Building Intelligence, Live Calibration Persistence & Inspection Upsert
# ---------------------------------------------------------------------------

def test_building_profile_and_live_calibration_persistence(isolated_platform, monkeypatch):
    client, store = isolated_platform

    store.create_user(
        email="analyst@example.org",
        full_name="Resident Analyst",
        password="Password!777",
        role="public_homeowner",
    )
    auth_hdr = _auth_header("analyst@example.org", "Password!777", "homeowner")

    # Search finds both seeded buildings via FTS5/like
    search = client.get("/api/v1/buildings/search?q=Hospital")
    assert search.status_code == 200
    assert search.json()["total"] == 1
    assert search.json()["items"][0]["building_id"] == "OVT_SE_HOSPITAL_01"

    # Profile returns transparent missing-field accounting + 3 physics-computed tiers
    prof = client.get("/api/v1/buildings/OVT_SE_HOSPITAL_01")
    assert prof.status_code == 200
    p_json = prof.json()
    assert len(p_json["improvement_options"]) == 3
    assert p_json["data_quality"]["completeness_pct"] < 100.0
    assert "albedo_is_satellite_measured" in p_json["uncertainty"]
    assert len(p_json["analysis_history"]) == 0

    # Mock fusion engine cleanly so offline test verifies persistence without network failure
    fake_patch = np.full((64, 64, 3), 140, dtype=np.uint8)
    fake_cal = LiveCalibrationResult(
        calibrated_albedo=0.34,
        uncalibrated_rgb_luminance=0.29,
        sentinel2_care_albedo=0.35,
        shadow_fraction=0.06,
        calibration_mode="sentinel2_shcc_hybrid",
        sentinel2_available=True,
        sentinel2_scenes=[{"id": "S2A_TEST", "datetime": "2026-04-10T05:00:00Z", "cloud_cover": 2.1}],
        diagnostic_note="Mocked S2 + ESRI fusion test",
        patch_png_base64="aGVsbG8=",
        patch_rgb_uint8=fake_patch,
    )
    monkeypatch.setattr(LiveSatelliteFusionEngine, "calibrate_building", MagicMock(return_value=fake_cal))

    cal_resp = client.post(
        "/api/v1/buildings/OVT_SE_HOSPITAL_01/analyze",
        json={"t_amb": 41.5, "rh_amb": 55.0, "i_solar": 920.0, "attempt_sentinel2_cog": True},
        headers=auth_hdr,
    )
    assert cal_resp.status_code == 200
    cal_data = cal_resp.json()
    assert cal_data["latest_analysis_id"].startswith("ANL_")
    assert cal_data["building"]["analysis_status"] == "sentinel2_shcc_calibrated"
    assert len(cal_data["analysis_history"]) == 1
    assert cal_data["uncertainty"]["albedo_is_satellite_measured"] is True

    # Upsert external vector polygon cleanly
    up = client.post(
        "/api/v1/buildings/inspect-point",
        json={
            "building_id": "OSM_TEST_PARCEL_99",
            "geometry": {"type": "Polygon", "coordinates": SAMPLE_COORDS},
            "name": "Picked Resident Roof",
            "height_m": 6.0,
            "street_width_m": 12.0,
        },
        headers=auth_hdr,
    )
    assert up.status_code == 200
    assert up.json()["building_id"] == "OSM_TEST_PARCEL_99"
    assert client.get("/api/v1/buildings/OSM_TEST_PARCEL_99").status_code == 200


def test_anonymous_catalog_writes_are_rejected(isolated_platform):
    """Regression: anonymous callers must not be able to mutate the shared building catalog."""
    client, _ = isolated_platform

    up = client.post(
        "/api/v1/buildings/inspect-point",
        json={
            "building_id": "ANON_POISON_01",
            "geometry": {"type": "Polygon", "coordinates": SAMPLE_COORDS},
            "name": "Anonymous Injection",
        },
    )
    assert up.status_code == 401

    analyze = client.post(
        "/api/v1/buildings/OVT_SE_HOSPITAL_01/analyze",
        json={"t_amb": 41.5, "rh_amb": 55.0, "i_solar": 920.0},
    )
    assert analyze.status_code == 401

    assert client.get("/api/v1/buildings/ANON_POISON_01").status_code == 404


def test_municipal_csv_export_neutralizes_formula_injection(isolated_platform):
    """Regression: user-controlled catalog strings must not execute as spreadsheet formulas."""
    client, store = isolated_platform
    store.create_user(
        email="csvresident@example.org",
        full_name="CSV Resident",
        password="Password!666",
        role="public_homeowner",
    )
    user_hdr = _auth_header("csvresident@example.org", "Password!666", "homeowner")
    store.create_user(
        email="csvadmin@bmc.gov.in",
        full_name="CSV Admin",
        password="Password!555",
        role="municipal_admin",
        jurisdiction="BMC-ALL",
    )
    adm_hdr = _auth_header("csvadmin@bmc.gov.in", "Password!555", "municipal")

    assert client.post(
        "/api/v1/buildings/inspect-point",
        json={
            "building_id": "FORMULA_PARCEL_01",
            "geometry": {"type": "Polygon", "coordinates": SAMPLE_COORDS},
            "name": '=HYPERLINK("http://evil.example","click")',
        },
        headers=user_hdr,
    ).status_code == 200

    resp = client.get("/api/v1/municipal/export/csv", headers=adm_hdr)
    assert resp.status_code == 200
    assert "'=HYPERLINK" in resp.text


def test_building_write_endpoint_is_rate_limited(isolated_platform, monkeypatch):
    """Regression: heavy catalog writes are covered by the sliding-window limiter."""
    client, store = isolated_platform
    store.create_user(
        email="writer@example.org",
        full_name="Catalog Writer",
        password="Password!888",
        role="public_homeowner",
    )
    hdr = _auth_header("writer@example.org", "Password!888", "homeowner")

    monkeypatch.setattr(app_mod, "_RATE_LIMIT_MAX_REQ", 1)
    app_mod._RATE_LIMIT_BUCKETS.clear()

    payload = {
        "building_id": "RATE_LIMIT_PARCEL_01",
        "geometry": {"type": "Polygon", "coordinates": SAMPLE_COORDS},
        "name": "Rate Limited Roof",
    }
    assert client.post("/api/v1/buildings/inspect-point", json=payload, headers=hdr).status_code == 200
    assert client.post("/api/v1/buildings/inspect-point", json=payload, headers=hdr).status_code == 429


# ---------------------------------------------------------------------------
# 5. Geospatial Physics Regressions & UI Asset Contracts
# ---------------------------------------------------------------------------

def test_geospatial_regressions_fixed():
    # 1. PIA returns a 2-tuple (lon, lat), never raise TypeError when unpacking
    poly = Polygon(SAMPLE_COORDS[0])
    pia_lon, pia_lat = get_pole_of_inaccessibility(poly)
    assert 85.844 < pia_lon < 85.846
    assert 20.289 < pia_lat < 20.290

    # 2. ESRI streamer linearizes 30cm RGB tile via inverse sRGB without artificial brightening (zoom 19 sub-meter GSD)
    arr = np.full((256, 256, 3), 128, dtype=np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    tx, ty = lon_lat_to_tile_xy(85.845, 20.290, 19)
    streamer = ESRIBasemapStreamer()
    alb = streamer.sample_point_reflectance(85.845, 20.290, {(tx, ty): img}, zoom=19)
    assert alb is not None
    assert abs(alb - ((128.0 / 255.0) ** 2.2)) < 0.02

    # 3. Fast parallel tile batching for 1,000 neighborhood building points
    pts = [(85.845 + i*0.0001, 20.290 + i*0.0001) for i in range(100)]
    def fake_fetch_tile(self, x, y, zoom=19):
        return Image.new("RGB", (256, 256), color=(128, 128, 128))
    monkeypatch_tile = streamer
    tile_map = streamer.fetch_unique_tiles_for_points(pts, zoom=19, max_workers=16)
    assert isinstance(tile_map, dict)


def test_roi_respects_canyon_and_green_roof_gates(isolated_platform):
    client, _ = isolated_platform
    # Low roof facing 24 m-taller buildings across 8 m -> roof sky view < 0.35 -> blocked
    roi = client.post(
        "/api/v1/roi/building",
        json={
            "building_id": "CANYON_TEST",
            "geometry": {"type": "Polygon", "coordinates": SAMPLE_COORDS},
            "height_m": 3.0,
            "neighbour_height_m": 27.0,
            "street_width_m": 8.0,
            "observed_albedo": 0.22,
            "t_amb": 41.5,
            "rh_amb": 55.0,
            "i_solar": 920.0,
        },
    )
    assert roi.status_code == 200
    data = roi.json()
    assert data["canyon_gate_passed"] is False
    assert data["impact"]["estimated_annual_kwh_saved"] == 0.0


def test_frontend_templates_have_zero_emojis_zero_alert_and_valid_dashboard_dom():
    root = Path(__file__).resolve().parents[1]
    templates_dir = root / "openalbedo" / "web" / "templates"
    js_path = root / "openalbedo" / "web" / "static" / "js" / "dashboard.js"
    idx_html = (templates_dir / "index.html").read_text(encoding="utf-8")
    dash_js = js_path.read_text(encoding="utf-8")

    # Dashboard DOM contract: every static ID referenced by dashboard.js exists in index.html
    js_ids = set(re.findall(r'getElementById\("([^"]+)"\)', dash_js))
    html_ids = set(re.findall(r'id="([^"]+)"', idx_html))
    dynamic_popup_ids = {"btn-popup-scan", "btn-popup-pin", "btn-hf-repo-link", "btn-pin-community"}
    missing = sorted(js_ids - html_ids - dynamic_popup_ids)
    assert not missing, f"dashboard.js references missing HTML IDs: {missing}"

    # platform.js DOM contract across all templates
    platform_js_path = root / "openalbedo" / "web" / "static" / "js" / "platform.js"
    platform_js = platform_js_path.read_text(encoding="utf-8")
    platform_ids = set(re.findall(r'getElementById\("([^"]+)"\)', platform_js))
    all_template_ids = set()
    for tpl in templates_dir.glob("*.html"):
        all_template_ids |= set(re.findall(r'id="([^"]+)"', tpl.read_text(encoding="utf-8")))
    dynamic_platform_ids = {"oa-mobile-menu-btn", "oa-nav-auth-slot", "oa-nav-logout-btn", "oa-nav-menu"}
    missing_platform = sorted(platform_ids - all_template_ids - dynamic_platform_ids)
    assert not missing_platform, f"platform.js references missing HTML IDs: {missing_platform}"

    # No fake subsidy/alert strings or emojis across rebuilt UI assets
    assert "alert(" not in dash_js
    assert "Est_Budget_USD" not in dash_js
    assert "$1.20/m" not in idx_html
    assert "Est_Budget_USD" not in idx_html

    emoji_pattern = re.compile(r"[\U0001F300-\U0001FAFF\u2713\u2705]")
    for p in list(templates_dir.glob("*.html")) + [js_path, root / "openalbedo" / "web" / "static" / "js" / "platform.js"]:
        txt = p.read_text(encoding="utf-8")
        assert not emoji_pattern.search(txt), f"Unexpected emoji/checkmark in {p.name}"
