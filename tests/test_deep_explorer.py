"""Deep Explorer: access gate, private projects, budget planning, public roof model."""

import importlib

import pytest
from fastapi.testclient import TestClient

from openalbedo.api import deps as api_deps
from openalbedo.engine.workspace import estimate_top_floor_occupants, plan_budget, summarise_area
from openalbedo.storage.db import PlatformStore

app_mod = importlib.import_module("openalbedo.api.app")


def _feature(b_id, area, t_wb, relief_wb, relief_in=6.0, typology="Residential", blocked=False):
    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [[[85.8, 20.3], [85.8001, 20.3], [85.8001, 20.3001], [85.8, 20.3]]]},
        "properties": {
            "building_id": b_id, "typology": typology, "area_m2": area,
            "albedo_base": 0.22, "albedo_cool": 0.72, "is_paint_blocked": blocked,
            "t_in_base": 48.0, "t_wb_base": t_wb, "relief_t_in": relief_in, "relief_t_wb": relief_wb,
        },
    }


FEATURES = [
    _feature("A", 100.0, 35.0, 1.5),               # many people, high relief
    _feature("B", 1000.0, 33.0, 0.5, typology="Industrial"),
    _feature("C", 60.0, 36.0, 2.0, typology="Slum/Informal"),
    _feature("D", 200.0, 35.0, 1.4, blocked=True),  # never chosen
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    store = PlatformStore(db_path=tmp_path / "deep.db", auto_hydrate=False)
    monkeypatch.setattr(api_deps, "_platform_store", store)
    app_mod._RATE_LIMIT_BUCKETS.clear()
    return TestClient(app_mod.app, headers={"Origin": "http://testserver"})


def _register(client, email="planner@example.org"):
    r = client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Planner", "password": "StrongPassword!1", "recovery_phrase": "cool roofs save lives"},
    )
    assert r.status_code == 200, r.text
    return r


# --- engine ------------------------------------------------------------------

def test_occupants_follow_typology_density():
    assert estimate_top_floor_occupants(60, "Slum/Informal") == 10
    assert estimate_top_floor_occupants(120, "Residential") == 10
    assert estimate_top_floor_occupants(5, "Industrial") == 1
    assert estimate_top_floor_occupants(1e6, "Residential") == 400


def test_plan_prefers_people_weighted_relief_per_cost_and_respects_exclusions():
    plan = plan_budget(FEATURES, budget=500.0, cost_per_m2=2.5)
    # Budget buys 200 m2: C (60 m2, dense, hottest) then A (100 m2); never the blocked D.
    assert plan["selected_building_ids"] == ["C", "A"]
    assert plan["spend"] == pytest.approx(400.0)
    assert plan["people_protected"] == 10 + 8
    assert "D" not in plan["selected_building_ids"]
    assert plan["curve"][-1]["spend"] == pytest.approx(plan["full_programme_cost"])

    excl = plan_budget(FEATURES, budget=500.0, cost_per_m2=2.5, excluded_ids=["C"])
    assert "C" not in excl["selected_building_ids"]


def test_summary_counts_people_at_risk():
    s = summarise_area(FEATURES, study_area_m2=10_000)
    assert s["buildings"] == 4 and s["eligible_buildings"] == 3
    assert s["buildings_at_risk"] == 4
    assert s["outdoor_cooling_all_eligible_c"] > 0


# --- access ------------------------------------------------------------------

def test_deep_explorer_is_gated_for_guests(client):
    page = client.get("/explorer/deep")
    assert page.status_code == 200
    assert "data-deep-gate" in page.text and "/signup?next=%2Fexplorer%2Fdeep" in page.text
    assert "data-deep-app" not in page.text

    assert client.get("/explorer/advanced", follow_redirects=False).headers["location"] == "/explorer/deep"
    assert client.get("/explorer/legacy", follow_redirects=False).status_code == 302
    assert client.get("/api/v1/workspace/projects").status_code == 401
    assert client.post("/api/v1/workspace/plan", json={"features": [], "budget": 1}).status_code == 401

    _register(client)
    app = client.get("/explorer/deep")
    assert "data-deep-app" in app.text


def test_guests_get_a_capped_sample(client, monkeypatch):
    seen = {}

    def fake_local(**kw):
        seen["max"] = kw["max_buildings"]
        return []

    monkeypatch.setattr(app_mod, "query_local_bhubaneswar_footprints", fake_local)
    monkeypatch.setattr(app_mod, "get_or_build_world_tile_footprints", lambda **kw: [])

    class NoOSM:
        def fetch_buildings_in_bbox(self, **kw):
            seen["osm"] = kw["max_buildings"]
            return []

    monkeypatch.setattr(app_mod, "GlobalOSMClient", NoOSM)
    body = {"min_lon": 85.82, "min_lat": 20.29, "max_lon": 85.83, "max_lat": 20.30, "max_buildings": 2000}
    client.post("/api/v1/explore/area", json=body)
    assert seen == {"max": app_mod.ANON_MAX_BUILDINGS, "osm": app_mod.ANON_MAX_BUILDINGS}

    _register(client)
    client.post("/api/v1/explore/area", json={**body, "min_lon": 85.821})
    assert seen["osm"] == 2000


# --- projects ----------------------------------------------------------------

def test_projects_are_private_and_round_trip(client):
    _register(client)
    results = {"type": "FeatureCollection", "features": FEATURES}
    created = client.post(
        "/api/v1/workspace/projects",
        json={"name": "Saheed Nagar", "bbox": [85.82, 20.29, 85.83, 20.30], "conditions": {"t_amb": 42}, "results": results},
    )
    assert created.status_code == 201, created.text
    pid = created.json()["project_id"]
    assert created.json()["summary"]["buildings"] == 4

    upd = client.patch(f"/api/v1/workspace/projects/{pid}", json={"annotations": {"A": {"status": "exclude", "note": "Heritage roof"}}})
    assert upd.status_code == 200 and upd.json()["annotations"]["A"]["note"] == "Heritage roof"
    bad = client.patch(f"/api/v1/workspace/projects/{pid}", json={"annotations": {"A": {"status": "nonsense"}}})
    assert bad.status_code == 422

    full = client.get(f"/api/v1/workspace/projects/{pid}").json()
    assert len(full["results"]["features"]) == 4
    listed = client.get("/api/v1/workspace/projects").json()["projects"]
    assert [p["project_id"] for p in listed] == [pid] and "results" not in listed[0] and listed[0]["has_results"]

    report = client.get(f"/explorer/deep/projects/{pid}/report")
    assert report.status_code == 200 and "Saheed Nagar" in report.text and "Heritage roof" in report.text

    # A second user can neither read, change, report nor delete it.
    other = TestClient(app_mod.app, headers={"Origin": "http://testserver"})
    _register(other, "someone@example.org")
    assert other.get(f"/api/v1/workspace/projects/{pid}").status_code == 404
    assert other.patch(f"/api/v1/workspace/projects/{pid}", json={"name": "x"}).status_code == 404
    assert other.delete(f"/api/v1/workspace/projects/{pid}").status_code == 404
    assert other.get(f"/explorer/deep/projects/{pid}/report").status_code == 404

    assert client.delete(f"/api/v1/workspace/projects/{pid}").status_code == 204
    assert client.get("/api/v1/workspace/projects").json()["projects"] == []


def test_plan_endpoint_and_bad_bbox(client):
    _register(client)
    r = client.post("/api/v1/workspace/plan", json={"features": FEATURES, "budget": 500, "cost_per_m2": 2.5, "excluded_ids": ["A"]})
    assert r.status_code == 200
    assert "A" not in r.json()["plan"]["selected_building_ids"]
    assert client.post("/api/v1/workspace/projects", json={"name": "x", "bbox": [1, 1, 0, 0]}).status_code == 422


def test_public_roof_model(client):
    r = client.get("/api/v1/model/roof", params={"roof": "metal", "t_amb": 42, "rh": 55})
    assert r.status_code == 200
    j = r.json()
    assert j["today"]["t_in_c"] > j["cool_roof"]["t_in_c"] > 42 - 1
    assert j["relief_t_in_c"] > 3
    assert client.get("/api/v1/model/roof", params={"roof": "glass"}).status_code == 422
