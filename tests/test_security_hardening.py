"""Enterprise hardening: brute-force lockout, password policy, request limits, safe errors."""
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

from openalbedo.api import security
from openalbedo.api.app import app
from openalbedo.storage.auth import hash_password, needs_rehash, password_problem, verify_password

APP = sys.modules["openalbedo.api.app"]
client = TestClient(app, headers={"Origin": "http://testserver"})


@pytest.fixture(autouse=True)
def _clean_limits():
    security.reset_all()
    APP._RATE_LIMIT_BUCKETS.clear()
    yield
    security.reset_all()
    APP._RATE_LIMIT_BUCKETS.clear()


def test_login_locks_after_repeated_failures_even_for_unknown_accounts():
    email = f"nobody-{uuid.uuid4().hex[:8]}@example.org"
    for _ in range(security.MAX_FAILURES):
        r = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPass!123"})
        assert r.status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPass!123"})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    # The message is the same whether or not the account exists.
    assert "Too many failed attempts" in r.json()["detail"]


def test_successful_login_clears_failures():
    email = f"user-{uuid.uuid4().hex[:8]}@example.org"
    r = client.post("/api/v1/auth/register", json={"email": email, "full_name": "Test User", "password": "Cool-Roofs-2026!"})
    assert r.status_code == 200
    fresh = TestClient(app, headers={"Origin": "http://testserver"})
    for _ in range(security.MAX_FAILURES - 1):
        assert fresh.post("/api/v1/auth/login", json={"email": email, "password": "nope-nope-1"}).status_code == 401
    assert fresh.post("/api/v1/auth/login", json={"email": email, "password": "Cool-Roofs-2026!"}).status_code == 200
    assert security.retry_after(f"login:{email}") is None


def test_common_and_repetitive_passwords_are_rejected():
    assert password_problem("password123")
    assert password_problem("aaaaaaaaaa")
    assert password_problem("short")
    assert password_problem("Cool-Roofs-2026!") == ""
    r = client.post("/api/v1/auth/register", json={"email": f"p-{uuid.uuid4().hex[:6]}@example.org", "full_name": "Weak Pass", "password": "password123"})
    assert r.status_code == 400 and "too common" in r.json()["detail"]


def test_password_hashes_use_current_work_factor_and_old_ones_upgrade():
    h = hash_password("Cool-Roofs-2026!")
    assert int(h.split("$")[1]) >= 600_000 and not needs_rehash(h)
    assert verify_password("Cool-Roofs-2026!", h)
    legacy = "pbkdf2_sha256$260000$" + "00" * 16 + "$" + "00" * 32
    assert needs_rehash(legacy)


def test_oversized_request_body_is_refused():
    big = {"email": "a@b.co", "password": "x" * 10, "pad": "y" * (APP._MAX_BODY_BYTES + 10)}
    r = client.post("/api/v1/auth/login", json=big)
    assert r.status_code == 413


def test_public_lookups_are_rate_limited(monkeypatch):
    monkeypatch.setattr(APP, "_RATE_LIMIT_GET_MAX_REQ", 3)
    codes = [client.get("/api/v1/explore/weather?lat=20.3&lon=85.8").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200]
    assert codes[-1] == 429


def test_request_id_and_private_responses_not_cached():
    r = client.get("/api/v1/auth/me")
    assert len(r.headers["x-request-id"]) >= 8
    assert r.headers["cache-control"] == "no-store"
    r = client.get("/api/v1/auth/me", headers={"X-Request-ID": "trace-12345678"})
    assert r.headers["x-request-id"] == "trace-12345678"
    r = client.get("/api/v1/auth/me", headers={"X-Request-ID": "bad id with spaces"})
    assert r.headers["x-request-id"] != "bad id with spaces"


def test_unhandled_errors_do_not_leak_internals(monkeypatch):
    @app.get("/__boom_for_test", include_in_schema=False)
    def _boom():
        raise RuntimeError("secret internal path C:/srv/db.sqlite")

    r = TestClient(app, raise_server_exceptions=False).get("/__boom_for_test")
    assert r.status_code == 500
    assert "secret" not in r.text and "sqlite" not in r.text
    assert r.json()["request_id"]


def test_admin_key_guessing_is_locked_out(monkeypatch):
    monkeypatch.setenv("OPENALBEDO_ADMIN_KEY", "correct-horse-battery-staple")
    anon = TestClient(app)
    for _ in range(security.MAX_FAILURES):
        assert anon.get("/api/v1/admin/community/places", headers={"X-Admin-Key": "guess"}).status_code == 401
    assert anon.get("/api/v1/admin/community/places", headers={"X-Admin-Key": "guess"}).status_code == 429


def test_security_txt_published():
    r = client.get("/.well-known/security.txt")
    assert r.status_code == 200 and "Contact:" in r.text and "Expires:" in r.text
