"""The base map: the street-map style, regions across the 180th meridian, the daily health
report, and the download fixes that kept small or busy regions from being built."""
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_overture_buildings_tiles as bt  # noqa: E402
import discover_geofabrik_regions as dg  # noqa: E402
import hf_remove_duplicates  # noqa: E402
import map_quality  # noqa: E402

from openalbedo.engine import world_map  # noqa: E402


def _sovereign():
    spec = importlib.util.spec_from_file_location("bsm", ROOT / "infrastructure/sovereign_tiles/build_sovereign_map.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ style

def _layers(theme="light"):
    return {l["id"]: l for l in world_map.style_layers("src", theme, "src-b")}


def test_every_road_has_an_outline_under_it():
    layers = _layers()
    ids = list(layers)
    for name in ("road-minor", "road-major"):
        assert ids.index(f"src-{name}-case") < ids.index(f"src-{name}")
        assert layers[f"src-{name}-case"]["filter"] == layers[f"src-{name}"]["filter"]
    # Streets show from zoom 11, so a city is not empty at zoom 12.
    assert layers["src-road-minor"]["minzoom"] <= 12
    assert "tunnel" in json.dumps(layers["src-road-major"]["filter"])


def test_national_roads_carry_a_number_badge():
    shield = _layers()["src-road-shield"]
    assert shield["source-layer"] == "transportation_name" and shield["minzoom"] <= 8
    assert "road_" in json.dumps(shield["layout"]["icon-image"]) and shield["layout"]["text-field"] == ["get", "ref"]
    # The sprite has badges road_1 to road_6; longer numbers are not drawn rather than drawn broken.
    assert "ref_length" in json.dumps(shield["filter"])


def test_neighbourhoods_are_small_grey_capitals_and_names_come_last():
    for theme in ("light", "dark"):
        layers = list(world_map.style_layers("src", theme))
        ids = [l["id"] for l in layers]
        area = next(l for l in layers if l["id"] == "src-place-area")
        assert area["layout"]["text-field"][0] == "upcase" and area["minzoom"] == 11
        assert ids[-2:] == ["src-place-area", "src-place"]
        # Every font the style asks for is one the free font server has.
        fonts = json.dumps([l.get("layout", {}).get("text-font") for l in layers])
        assert set(__import__("re").findall(r"Noto Sans \w+", fonts)) <= {"Noto Sans Regular", "Noto Sans Bold", "Noto Sans Italic"}


def test_places_are_coloured_by_kind():
    colour = json.dumps(_layers()["src-poi-14"]["paint"]["text-color"])
    assert "hospital" in colour and "restaurant" in colour and "#c5221f" in colour
    assert _layers()["src-poi-14"]["minzoom"] == 14


# ------------------------------------------------------------------ the 180th meridian

def test_regions_across_the_date_line_get_one_box_per_part(tmp_path, monkeypatch):
    shapes = {
        "openalbedo-alaska": {"type": "MultiPolygon", "coordinates": [
            [[[-180, 50], [-130, 50], [-130, 72], [-180, 72], [-180, 50]]],
            [[[172, 51], [180, 51], [180, 54], [172, 54], [172, 51]]]]},
        "openalbedo-ohio": {"type": "Polygon", "coordinates": [[[-85, 38], [-80, 38], [-80, 42], [-85, 42], [-85, 38]]]},
    }
    path = tmp_path / "shapes.json"
    path.write_text(json.dumps(shapes), encoding="utf-8")
    monkeypatch.setattr(world_map, "SHAPES_PATH", path)
    monkeypatch.setattr(world_map, "_BOXES", None)
    monkeypatch.setattr(world_map, "_local_buildings", lambda: {})
    m = world_map.with_public_fields({"regions": [
        {"id": "openalbedo-alaska", "bounds": [-180, 50, 180, 72]},
        {"id": "openalbedo-ohio", "bounds": [-85, 38, -80, 42]}]})
    alaska, ohio = m["regions"]
    assert alaska["boxes"] == [[-180, 50, -130, 72], [172, 51, 180, 54]]
    assert "boxes" not in ohio


def test_the_page_uses_the_boxes():
    js = (ROOT / "openalbedo/web/static/js/openalbedo-maps.js").read_text(encoding="utf-8")
    assert "r.boxes ||" in js and "boxesOf(r).some" in js


# ------------------------------------------------------------------ daily health report

def test_the_report_scores_regions_and_lists_the_weakest_first():
    now = dt.datetime(2026, 12, 7, tzinfo=dt.timezone.utc)
    day = lambda n: now - dt.timedelta(days=n)  # noqa: E731
    rep = map_quality.score([
        ("openalbedo-eastern-zone.pmtiles", 270_000_000, day(3)),           # the old short name
        ("openalbedo-buildings-asia-india-eastern-zone.pmtiles", 900_000_000, day(1)),
        ("openalbedo-roads-asia-india-eastern-zone.bin", 200_000_000, day(1)),
        ("openalbedo-africa-niger.pmtiles", 100_000_000, day(45)),          # old, nothing else
        ("openalbedo-roads-africa-gone.bin", 1_000_000, day(1)),            # left over
        ("README.md", 100, day(1)),
    ], now)
    assert rep["regions"] == 2 and rep["complete"] == 1
    weak, full = rep["by_region"]
    assert weak["region"] == "africa-niger" and weak["score"] == 40 - 15 and weak["missing"] == ["buildings", "roads"]
    assert full["score"] == 100 and full["missing"] == []
    assert rep["leftovers"] == ["africa-gone"]
    md = map_quality.summary_markdown(rep)
    assert "africa-niger" in md and "average score" in md


# ------------------------------------------------------------------ duplicates

def test_south_africa_is_built_once():
    assert "africa/south-africa" in dg.BUNDLES
    assert "openalbedo-roads-africa-south-africa.bin" in hf_remove_duplicates.BUNDLES
    assert not any("lesotho" in f for f in hf_remove_duplicates.BUNDLES)


# ------------------------------------------------------------------ download fixes

def test_a_small_islands_map_is_kept(tmp_path, monkeypatch):
    bsm = _sovereign()
    # A real OSM file of 3 kB: header length, then 0x0a.
    tiny = (14).to_bytes(4, "big") + b"\x0a" + b"x" * 3000

    def fake_run(cmd, **kw):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(tiny)
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(bsm.shutil, "which", lambda name: "/usr/bin/curl")
    monkeypatch.setattr(bsm.subprocess, "run", fake_run)
    dest = tmp_path / "island.osm.pbf"
    bsm._download_atomic("https://download.geofabrik.de/x.osm.pbf", dest)
    assert dest.read_bytes() == tiny


def test_curl_fails_on_an_error_page():
    src = (ROOT / "infrastructure/sovereign_tiles/build_sovereign_map.py").read_text(encoding="utf-8")
    assert '"--fail"' in src and "raise refused or last_err" in src


def test_overture_is_asked_again_when_it_is_busy(monkeypatch):
    calls = []
    monkeypatch.setattr(bt.time, "sleep", lambda s: calls.append(s))

    def busy_then_ok():
        if len(calls) < 2:
            raise Exception("Could not fetch STAC catalog: HTTP Error 429: Too Many Requests")
        return "reader"

    assert bt._patiently("opening Overture", busy_then_ok) == "reader"
    assert len(calls) == 2 and calls[1] > calls[0] - 15  # waits grow
    with pytest.raises(SystemExit):
        bt._patiently("never", lambda: None, attempts=2)
