"""The public API is the world map only; the heat and roof model serves our own website."""
from fastapi.testclient import TestClient

from openalbedo.api.app import app

OUTSIDE_SCRIPT = {"Sec-Fetch-Site": ""}
OTHER_WEBSITE = {"Sec-Fetch-Site": "cross-site", "Origin": "https://someone-else.example"}
OUR_PAGES = {"Sec-Fetch-Site": "same-origin", "Origin": "http://testserver"}


def test_map_api_is_open_to_everyone():
    for headers in (OUTSIDE_SCRIPT, OTHER_WEBSITE):
        r = TestClient(app, headers=headers).get("/api/v1/map/regions")
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == "*"


def test_heat_model_refuses_outside_callers():
    for headers in (OUTSIDE_SCRIPT, OTHER_WEBSITE):
        c = TestClient(app, headers=headers)
        assert c.get("/api/v1/model/roof").status_code == 403
        r = c.post("/api/v1/explore/area", json={"min_lon": 85.83, "min_lat": 20.23, "max_lon": 85.831, "max_lat": 20.231})
        assert r.status_code == 403
        assert "/maps#developers" in r.json()["detail"]


def test_heat_model_still_serves_our_own_pages():
    assert TestClient(app, headers=OUR_PAGES).get("/api/v1/model/roof").status_code == 200


def test_api_docs_list_the_map_only():
    paths = TestClient(app).get("/openapi.json").json()["paths"]
    assert paths and all(p.startswith(("/api/v1/map/", "/tiles/", "/sdk/")) for p in paths)
    assert "/api/v1/explore/area" not in paths
