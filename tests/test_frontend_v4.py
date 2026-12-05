"""Contracts for the simplified site: Explorer hooks, Lab content file, retired routes."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import importlib

app_module = importlib.import_module("openalbedo.api.app")

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "openalbedo" / "web"


@pytest.fixture()
def client():
    return TestClient(app_module.app)


def test_explorer_template_has_every_hook_the_script_uses():
    js = (WEB / "static" / "js" / "explorer.js").read_text(encoding="utf-8")
    html = (WEB / "templates" / "public" / "explorer.html").read_text(encoding="utf-8")
    hooks = set(re.findall(r'\$\("\[(data-ex-[a-z0-9-]+)\]"\)', js))
    assert hooks, "explorer.js should look up data-ex-* hooks"
    missing = sorted(h for h in hooks if h not in html)
    assert not missing, f"explorer.html is missing hooks: {missing}"


def test_lab_renders_every_section_from_content_file(client):
    content = json.loads((WEB / "content" / "lab.json").read_text(encoding="utf-8"))
    page = client.get("/lab")
    assert page.status_code == 200
    for paper in content["papers"]:
        assert paper["title"] in page.text
    for guide in content["guides"]:
        assert guide["title"] in page.text
    for anchor in ("lab-papers", "lab-videos", "lab-guides", "lab-notes", "lab-journey"):
        assert f'id="{anchor}"' in page.text


def test_lab_survives_a_broken_content_file(client, monkeypatch, tmp_path):
    broken = tmp_path / "lab.json"
    broken.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(app_module, "_LAB_CONTENT_PATH", broken)
    page = client.get("/lab")
    assert page.status_code == 200
    assert "OpenAlbedo Lab" in page.text


@pytest.mark.parametrize("path,target", [("/cities", "/explorer"), ("/homes", "/explorer"), ("/developers", "/maps#developers")])
def test_retired_pages_redirect(client, path, target):
    res = client.get(path, follow_redirects=False)
    assert res.status_code == 301
    assert res.headers["location"] == target


def test_primary_nav_is_short(client):
    html = client.get("/", headers={"Accept": "text/html"}).text
    nav = html[html.index('class="oa-nav-links"'):]
    nav = nav[: nav.index("</nav>")]
    assert re.findall(r'href="([^"]+)"', nav) == ["/explorer/deep", "/maps", "/contribute", "/science", "/about"]


def test_map_api_guide_and_contribute_pages(client):
    # The map API guide lives on the Maps page; it is part of Maps, not a separate product.
    dev = client.get("/maps").text
    assert 'id="developers"' in dev and "/api/v1/map/style.json" in dev and "/api/v1/explore/area" not in dev and "© OpenStreetMap contributors" in dev
    con = client.get("/contribute").text
    assert "/api/v1/contribute/leaderboard" in client.get("/static/js/contribute.js").text
    assert "What you get" in con
