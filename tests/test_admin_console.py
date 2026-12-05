"""The founders' console (/admin): who can reach it, and that it leaves a trail."""
import pytest
from fastapi.testclient import TestClient

from openalbedo.api import deps as api_deps
from openalbedo.api.app import app
from openalbedo.storage.db import PlatformStore

FOUNDER = "founder@openalbedo.test"


@pytest.fixture()
def console(tmp_path, monkeypatch):
    store = PlatformStore(db_path=tmp_path / "console.db", auto_hydrate=False)
    monkeypatch.setattr(api_deps, "_platform_store", store)
    monkeypatch.setenv("OPENALBEDO_OWNER_EMAILS", f" {FOUNDER.upper()} , other@openalbedo.test")
    monkeypatch.setenv("OPENALBEDO_ADMIN_KEY", "k" * 40)
    founder = store.create_user(email=FOUNDER, full_name="Founder", password="Password!123")
    member = store.create_user(email="someone@example.org", full_name="Someone", password="Password!456")
    council = store.create_user(email="admin@bmc.gov.in", full_name="Council Admin", password="Password!789",
                                role="municipal_admin", jurisdiction="BMC-ALL")
    tok = {u.email: store.create_session(u) for u in (founder, member, council)}
    return TestClient(app), store, tok, founder, member


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_console_is_invisible_to_everyone_but_founders(console):
    client, _, tok, _, _ = console
    hidden, unknown = client.get("/admin"), client.get("/no-such-page")
    assert (hidden.status_code, hidden.text) == (unknown.status_code, unknown.text) == (404, unknown.text)
    assert client.get("/admin", headers=_auth(tok["someone@example.org"])).status_code == 404
    assert client.get("/admin", headers=_auth(tok["admin@bmc.gov.in"])).status_code == 404
    assert client.get("/api/v1/admin/overview", headers=_auth(tok["admin@bmc.gov.in"])).status_code == 404
    # A server key opens the review endpoints for scripts, never the console itself.
    assert client.get("/api/v1/admin/overview", headers={"X-Admin-Key": "k" * 40}).status_code == 404
    spec = client.get("/openapi.json").text
    assert '"/admin"' not in spec and "/api/v1/admin/" not in spec


def test_founder_sees_the_console_privately(console):
    client, _, tok, _, _ = console
    page = client.get("/admin", headers=_auth(tok[FOUNDER]))
    assert page.status_code == 200
    assert "noindex" in page.headers["x-robots-tag"]
    assert page.headers["cache-control"].startswith("no-store")
    assert "Administration" not in page.text
    data = client.get("/api/v1/admin/overview", headers=_auth(tok[FOUNDER])).json()
    assert data["people"]["total"] == 3
    assert "password_hash" not in str(data)
    assert {"roof", "map", "places"} <= set(data["queue"])


def test_founder_can_suspend_members_but_not_founders(console):
    client, store, tok, founder, member = console
    r = client.post(f"/api/v1/admin/people/{member.user_id}/active", json={"is_active": False}, headers=_auth(tok[FOUNDER]))
    assert r.status_code == 200
    # Suspending ends the member's sessions at once.
    assert store.get_user_by_session_token(tok["someone@example.org"]) is None
    assert client.post(f"/api/v1/admin/people/{founder.user_id}/active", json={"is_active": False},
                       headers=_auth(tok[FOUNDER])).status_code == 400
    actions = [a["action"] for a in store.list_audit_logs()]
    assert "account_suspended" in actions
