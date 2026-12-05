"""The product is free and open: no pricing copy, open data downloads, scenario plans."""
from pathlib import Path

from fastapi.testclient import TestClient

from openalbedo.api.app import app
from openalbedo.engine.workspace import plan_budget

TEMPLATES = Path(__file__).resolve().parents[1] / "openalbedo" / "web" / "templates"
client = TestClient(app, headers={"Origin": "http://testserver"})


def test_no_pricing_or_pilot_language_in_public_templates():
    for path in list((TEMPLATES / "public").glob("*.html")) + list((TEMPLATES / "app").glob("*.html")) + [TEMPLATES / "base.html"]:
        text = path.read_text(encoding="utf-8").lower()
        for phrase in ("during the pilot", "case by case", "premium", "pricing", "per month", "subscribe"):
            assert phrase not in text, f"{phrase!r} in {path.name}"


def test_open_data_page_and_summary_download():
    r = client.get("/open-data")
    assert r.status_code == 200
    assert "ODbL" in r.text and "Run your own copy" in r.text
    r = client.get("/open-data/bhubaneswar/summary.json")
    assert r.status_code in (200, 404)
    if r.status_code == 200:
        assert "ODbL" in r.headers.get("x-license", "")


def test_footer_links_source_and_open_data():
    r = client.get("/about")
    assert "github.com/jibitesh-auth/OpenAlbedo" in r.text
    assert 'href="/open-data"' in r.text


def _roofs():
    out = []
    for i in range(40):
        out.append({
            "building_id": f"B{i}", "typology": "Residential", "area_m2": 50 + 10 * i,
            "albedo_base": 0.10 + 0.01 * i, "albedo_cool": 0.72, "is_paint_blocked": False,
            "t_in_base": 45.0, "t_wb_base": 33.0, "relief_t_in": 5.0, "relief_t_wb": 1.0,
        })
    return out


def test_scenario_presets():
    roofs = _roofs()
    all_plan = plan_budget(roofs, budget=0, cost_per_m2=100, strategy="all")
    assert all_plan["buildings_selected"] == 40 and all_plan["strategy"] == "all"
    largest = plan_budget(roofs, budget=0, cost_per_m2=100, strategy="largest")
    assert largest["selected_building_ids"] == ["B39", "B38", "B37", "B36"]
    darkest = plan_budget(roofs, budget=0, cost_per_m2=100, strategy="darkest")
    assert darkest["selected_building_ids"] == ["B0", "B1", "B2", "B3"]
    capped = plan_budget(roofs, budget=100 * (440 + 430), cost_per_m2=100, strategy="largest")
    assert capped["selected_building_ids"] == ["B39", "B38"]
    assert plan_budget(roofs, budget=0, cost_per_m2=100, strategy="bogus")["strategy"] == "people"


def test_founders_are_jibitesh_and_ankita_only():
    root = TEMPLATES.parents[2]
    for rel in ("README.md", "openalbedo/__init__.py", "openalbedo/web/templates/public/about.html", "openalbedo/api/app.py"):
        assert "antigravity" not in (root / rel).read_text(encoding="utf-8").lower(), rel


def test_security_headers_on_pages_and_open_map_api():
    page = client.get("/")
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["x-content-type-options"] == "nosniff"
    api = client.get("/api/v1/map/layers?theme=light&source=SRC")
    assert api.status_code == 200 and api.headers["access-control-allow-origin"] == "*"
    assert any(l["source-layer"] == "building" for l in api.json()["layers"])


def test_pmtiles_header_parser():
    import struct
    from openalbedo.engine.world_map import parse_pmtiles_header, regions_at

    raw = bytearray(127)
    raw[:7] = b"PMTiles"; raw[7] = 3; raw[100] = 0; raw[101] = 14
    struct.pack_into("<iiii", raw, 102, int(85.0e7), int(20.0e7), int(86.0e7), int(21.0e7))
    head = parse_pmtiles_header(bytes(raw))
    assert head["bounds"] == [85.0, 20.0, 86.0, 21.0] and head["maxzoom"] == 14
    m = {"regions": [{"id": "big", "bounds": [80, 10, 90, 30]}, {"id": "small", "bounds": [85, 20, 86, 21]}]}
    assert [r["id"] for r in regions_at(m, 85.5, 20.5)] == ["small", "big"]
    assert parse_pmtiles_header(b"nope" * 40) is None


def test_region_lookup_uses_true_outlines():
    # Manhattan is inside New Jersey's bounding box and Dubai inside Iran's; outlines settle it.
    from openalbedo.engine.world_map import regions_at
    boxes = {"regions": [
        {"id": "openalbedo-north-america-us-new-jersey", "bounds": [-75.6, 38.9, -73.9, 41.4]},
        {"id": "openalbedo-north-america-us-new-york", "bounds": [-79.8, 40.4, -71.8, 45.1]},
        {"id": "openalbedo-asia-iran", "bounds": [44.0, 25.0, 63.4, 39.8]},
        {"id": "openalbedo-asia-gcc-states", "bounds": [34.5, 16.3, 60.0, 32.2]},
    ]}
    assert regions_at(boxes, -74.011, 40.7075)[0]["id"] == "openalbedo-north-america-us-new-york"
    assert [r["id"] for r in regions_at(boxes, 55.27, 25.2)] == ["openalbedo-asia-gcc-states"]


def _fake_manifest():
    return {"region_count": 1, "total_size_gb": 0.1, "regions": [
        {"id": "europe-france", "name": "France", "url": "https://huggingface.co/datasets/openalbedo/openalbedo-world-map/resolve/main/europe-france.pmtiles",
         "bounds": [-5.5, 41.2, 9.8, 51.2], "minzoom": 0, "maxzoom": 14, "size_mb": 100.0}]}


def test_map_region_download_redirects_to_open_cdn(monkeypatch):
    from openalbedo.engine import world_map
    monkeypatch.setattr(world_map, "get_manifest", lambda refresh=False: _fake_manifest())
    regions = client.get("/api/v1/map/regions").json()["regions"]
    assert regions[0]["continent"] == "Europe"
    assert regions[0]["download_url"] == "/api/v1/map/regions/europe-france/download"
    r = client.get("/api/v1/map/regions/europe-france/download", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"].startswith("https://huggingface.co/datasets/openalbedo/openalbedo-world-map/resolve/main/")
    assert client.get("/api/v1/map/regions/nowhere/download", follow_redirects=False).status_code == 404


def test_maps_page_is_map_only_and_landing_is_global(monkeypatch):
    from openalbedo.engine import world_map
    monkeypatch.setattr(world_map, "get_manifest", lambda refresh=False: _fake_manifest())
    maps = client.get("/maps").text
    # The free map is separate from the core product: no building heat analysis on it.
    assert "/explorer" not in maps.split("<main", 1)[-1].split("</main>", 1)[0]
    assert "huggingface.co/datasets/openalbedo/openalbedo-world-map" in maps
    home = client.get("/", headers={"Accept": "text/html"}).text
    assert "Building intelligence for cooler cities" in home
    # The two flagships, shown live rather than as drawings.
    assert "#deep-explorer" in home or 'id="deep-explorer"' in home
    assert "data-live-city" in home and "/static/video/hero-1600.mp4" in home
    explorer = client.get("/explorer").text
    assert explorer.count("data-ex-sample=") >= 5
