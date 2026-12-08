"""OpenAlbedo Maps as an installable app: manifest, icons, offline start screen."""
import json

import pytest
from fastapi.testclient import TestClient

from openalbedo.api.app import STATIC_DIR, app


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_maps_manifest_is_installable(client):
    res = client.get("/maps.webmanifest")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/manifest+json")
    m = res.json()
    assert m["name"] == "OpenAlbedo Maps" and m["short_name"]
    assert m["start_url"].startswith(m["scope"]) and m["scope"] == "/maps"
    assert m["display"] in ("standalone", "fullscreen")
    assert m["background_color"] and m["theme_color"]
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in m["icons"]}
    for size in ("192x192", "512x512"):
        assert (size, "any") in sizes and (size, "maskable") in sizes
    for icon in m["icons"]:
        assert (STATIC_DIR / icon["src"].removeprefix("/static/")).is_file(), icon["src"]


def test_maps_page_links_its_manifest_and_icons(client):
    html = client.get("/maps").text
    assert '<link rel="manifest" href="/maps.webmanifest">' in html
    assert "/static/manifest.webmanifest" not in html
    assert 'rel="apple-touch-icon"' in html
    assert "data-mp-install" in html


def test_other_pages_keep_the_site_manifest(client):
    assert '<link rel="manifest" href="/static/manifest.webmanifest">' in client.get("/about").text


def test_offline_start_screen_is_kept_by_the_service_worker(client):
    sw = client.get("/maps-sw.js").text
    assert "/static/maps-offline.html" in sw and 'req.mode === "navigate"' in sw
    page = client.get("/static/maps-offline.html")
    assert page.status_code == 200 and "You are offline" in page.text
    json.loads((STATIC_DIR / "maps.webmanifest").read_text(encoding="utf-8"))


def test_help_and_edit_buttons_share_one_group(client):
    """They were positioned one by one and overlapped; one group stacks them instead."""
    html = client.get("/maps").text
    group = html.split('class="mp-fabs"', 1)[1].split("</div>", 1)[0]
    assert "data-mp-game-open" in group and "data-mp-fix-open" in group
