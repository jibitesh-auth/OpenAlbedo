"""Land cover from ESA WorldCover under the whole map, so land OpenStreetMap leaves empty (the
Sahara around Tajerhi, Libya) shows as desert, forest or fields instead of plain white."""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_worldcover_tiles as wc  # noqa: E402

from openalbedo.engine import world_map  # noqa: E402


def _square():
    from rasterio.transform import from_origin

    # 3 degrees in 60 pixels: bare desert, a field of crops, a lake, and a speck of trees.
    data = np.full((60, 60), 60, dtype=np.uint8)
    data[10:30, 10:30] = 40
    data[40:55, 40:55] = 80
    data[2, 2] = 10
    return data, from_origin(12.0, 27.0, 0.05, 0.05)


def test_classes_become_polygons_and_water_and_specks_are_left_out():
    data, transform = _square()
    found = list(wc.polygons(data, transform, sieve=4))
    names = sorted(n for n, _ in found)
    assert names == ["bare", "crop"]
    from shapely.geometry import shape
    crop = shape(next(g for n, g in found if n == "crop"))
    assert abs(crop.area - 1.0) < 1e-6 and crop.bounds == (12.5, 25.5, 13.5, 26.5)
    line = json.loads(wc.feature_line("crop", next(g for n, g in found if n == "crop")))
    assert line["properties"] == {"class": "crop"} and line["geometry"]["type"] == "Polygon"


def test_every_worldcover_class_but_water_has_a_name_and_a_colour():
    assert 80 not in wc.CLASSES
    for theme in ("light", "dark"):
        assert set(world_map.LANDCOVER_COLORS[theme]) == set(wc.CLASSES.values())


def test_a_square_that_cannot_be_read_is_given_up_alone(monkeypatch):
    monkeypatch.setattr(wc.time, "sleep", lambda s: None)
    monkeypatch.setattr(wc, "read_classes", lambda name, pixels: (_ for _ in ()).throw(OSError("reset")))
    assert wc.square_lines("N24E012") is None


def test_tippecanoe_writes_one_layer_up_to_zoom_9_with_esa_credit():
    cmd = wc.tippecanoe_command(Path("out.pmtiles"), Path("in.geojsonl"))
    assert cmd[cmd.index("-l") + 1] == world_map.LANDCOVER_LAYER == wc.LAYER
    assert f"-z{wc.MAX_ZOOM}" in cmd and "ESA WorldCover" in cmd[cmd.index("--attribution") + 1]
    assert wc.OUT_FILE == world_map.LANDCOVER_FILE


def test_tile_names_come_from_the_grid():
    grid = {"features": [{"properties": {"ll_tile": "N24E012"}}, {"properties": {"ll_tile": "S54E168"}}]}
    assert wc.tile_names(grid) == ["N24E012", "S54E168"]


def test_land_cover_is_drawn_first_and_fades_where_streets_take_over():
    layers = world_map.landcover_layers("lc", "light")
    assert len(layers) == 1 and layers[0]["source-layer"] == "landcover_esa" and layers[0]["source"] == "lc"
    assert "bare" in json.dumps(layers[0]["paint"]["fill-color"])
    from fastapi.testclient import TestClient

    from openalbedo.api.app import app
    got = TestClient(app).get("/api/v1/map/layers?theme=light&source=SRC&landcover=LC").json()["layers"]
    assert got[0]["source"] == "LC" and all(l["source"] != "LC" for l in got[1:])
    plain = TestClient(app).get("/api/v1/map/layers?theme=light&source=SRC").json()["layers"]
    assert all(l["source"] != "LC" for l in plain)


def test_the_index_lists_the_land_cover_file_apart_from_the_regions(monkeypatch):
    listing = [{"path": "openalbedo-europe-malta.pmtiles", "size": 1e6},
               {"path": world_map.LANDCOVER_FILE, "size": 9e8}]
    monkeypatch.setattr(world_map, "list_dataset", lambda *a, **k: listing)

    class R:
        status_code = 206
        content = b""

    monkeypatch.setattr(world_map.requests.Session, "get", lambda self, *a, **k: R())
    monkeypatch.setattr(world_map, "parse_pmtiles_header",
                        lambda raw: {"bounds": [0, 0, 1, 1], "minzoom": 0, "maxzoom": 9, "center": [0, 0, 0]})
    m = world_map.build_manifest(workers=2)
    assert [r["id"] for r in m["regions"]] == ["openalbedo-europe-malta"]
    assert m["landcover"]["url"].endswith(world_map.LANDCOVER_FILE) and m["landcover"]["maxzoom"] == 9
    assert "ESA WorldCover" in m["licence"]


def test_the_map_page_draws_land_cover_under_everything():
    js = (ROOT / "openalbedo/web/static/js/openalbedo-maps.js").read_text(encoding="utf-8")
    assert "manifest.landcover" in js and "aboveBackground()" in js and "CREDIT_LANDCOVER" in js
    wf = (ROOT / ".github/workflows/build_landcover.yml").read_text(encoding="utf-8")
    assert "build_worldcover_tiles.py" in wf and "openalbedo-landcover.pmtiles" in wf
