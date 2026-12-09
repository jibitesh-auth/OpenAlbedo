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


def test_android_app_is_trusted_by_the_site(client, monkeypatch):
    from openalbedo.api.app import ANDROID_APP_ID, ANDROID_DEBUG_CERT_SHA256
    release = ":".join(["AB"] * 32)
    monkeypatch.setenv("OPENALBEDO_ANDROID_CERT_SHA256", f"{release.lower()}, not-a-key")
    links = client.get("/.well-known/assetlinks.json").json()
    target = links[0]["target"]
    assert links[0]["relation"] == ["delegate_permission/common.handle_all_urls"]
    assert target["package_name"] == ANDROID_APP_ID
    assert target["sha256_cert_fingerprints"] == [ANDROID_DEBUG_CERT_SHA256, release]


def test_android_app_matches_the_web_app():
    from pathlib import Path
    from openalbedo.api.app import ANDROID_APP_ID
    twa = json.loads((Path(__file__).parents[1] / "apps" / "android" / "twa-manifest.json").read_text(encoding="utf-8"))
    web = json.loads((STATIC_DIR / "maps.webmanifest").read_text(encoding="utf-8"))
    assert twa["packageId"] == ANDROID_APP_ID
    assert twa["startUrl"].startswith(web["scope"])
    for key in ("iconUrl", "maskableIconUrl"):
        assert (STATIC_DIR / twa[key].removeprefix("/static/")).is_file()
