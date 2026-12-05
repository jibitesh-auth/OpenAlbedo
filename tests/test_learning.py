"""The learning loop keeps non-personal signals only, and roof reports are opt-in."""
import sqlite3

from fastapi.testclient import TestClient

from openalbedo.api.app import app
from openalbedo.learning.store import LearningStore, demand_tile, anonymous_reporter

client = TestClient(app, headers={"Origin": "http://testserver"})
SQ = {"type": "Polygon", "coordinates": [[[85.80, 20.30], [85.8001, 20.30], [85.8001, 20.3001], [85.80, 20.3001], [85.80, 20.30]]]}


def test_area_record_stores_roofs_and_demand_without_identity(tmp_path):
    st = LearningStore(tmp_path / "l.db")
    feats = [{"geometry": SQ, "properties": {"albedo_base": 0.18, "material": "Corrugated Metal", "albedo_source": "sentinel2", "confidence_label": "high"}},
             {"geometry": SQ, "properties": {"albedo_base": None}}]
    st.record_area([85.79, 20.29, 85.81, 20.31], feats, "overture")
    st.record_area([85.79, 20.29, 85.81, 20.31], feats, "overture")
    st.flush()
    s = st.stats()
    assert s["roofs_observed"] == 1 and s["tiles_requested"] == 1
    assert st.top_demand()[0]["requests"] == 2
    cols = {r[1] for r in sqlite3.connect(tmp_path / "l.db").execute("PRAGMA table_info(roof_observations)")}
    assert not cols & {"ip", "ip_address", "user_id", "email", "api_key"}


def test_demand_tiles_are_coarse():
    assert demand_tile(85.8245, 20.2961) == demand_tile(85.83, 20.30)  # same ~10 km square


def test_reporter_is_anonymous():
    h = anonymous_reporter("user-123")
    assert "user-123" not in h and len(h) == 16
    assert anonymous_reporter("") == "anonymous"


def test_roof_report_endpoint(monkeypatch, tmp_path):
    import sys
    APP = sys.modules["openalbedo.api.app"]
    st = LearningStore(tmp_path / "r.db")
    monkeypatch.setattr(APP, "get_learning_store", lambda: st)
    ok = client.post("/api/v1/feedback/roof", json={"lon": 85.8, "lat": 20.3, "reported_material": "solar_panels", "note": "installed 2025"})
    assert ok.status_code == 200 and ok.json()["status"] == "received"
    bad = client.post("/api/v1/feedback/roof", json={"lon": 85.8, "lat": 20.3, "reported_material": "unicorn"})
    assert bad.status_code == 400
    assert st.stats()["roof_reports"] == 1


def test_privacy_and_terms_pages_disclose_learning():
    p = client.get("/privacy")
    assert p.status_code == 200 and "How OpenAlbedo learns" in p.text and "openalbedo_session" in p.text
    t = client.get("/terms")
    assert t.status_code == 200 and "Model estimates, not measurements" in t.text


def test_contributions_earn_points_and_names_stay_hidden_by_default(tmp_path):
    st = LearningStore(tmp_path / "c.db")
    rid = st.add_map_report(lon=85.8, lat=20.3, kind="missing_road", note="new lane", user_id="u1")
    st.add_map_report(lon=85.8, lat=20.3, kind="missing_place", user_id="")  # anonymous: no points
    assert st.contributor("u1")["points"] == 1
    assert st.leaderboard() == []  # nobody is listed until they choose a name
    assert st.review("map_reports", rid, approve=True)
    assert not st.review("map_reports", rid, approve=True)  # only once
    me = st.contributor("u1")
    assert me["points"] == 6 and me["approved"] == 1 and me["rank"] == 1
    st.set_public_name("u1", "Asha")
    assert st.leaderboard()[0] == {"name": "Asha", "points": 6, "approved": 1, "level": "Newcomer"}
    try:
        st.add_map_report(lon=0, lat=0, kind="dragons")
        raise AssertionError("unknown kind accepted")
    except ValueError:
        pass


def test_map_report_endpoint_and_leaderboard(monkeypatch, tmp_path):
    import sys
    APP = sys.modules["openalbedo.api.app"]
    st = LearningStore(tmp_path / "m.db")
    monkeypatch.setattr(APP, "get_learning_store", lambda: st)
    r = client.post("/api/v1/contribute/map-report", json={"lon": 85.8, "lat": 20.3, "kind": "wrong_name", "name": "Ram Mandir"})
    assert r.status_code == 200 and r.json()["points_awarded"] == 0
    assert client.post("/api/v1/contribute/map-report", json={"lon": 85.8, "lat": 20.3, "kind": "x"}).status_code == 400
    assert client.get("/api/v1/contribute/me").status_code == 401
    lb = client.get("/api/v1/contribute/leaderboard").json()
    assert lb["leaders"] == [] and lb["totals"]["map_reports"] == 1
    assert client.get("/api/v1/admin/contributions/map").status_code in (401, 503)
