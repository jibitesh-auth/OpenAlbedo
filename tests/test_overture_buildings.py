"""Overture buildings layer: region and file naming, the planner, the tile script's output, and the map style."""
import datetime as dt
import importlib.util
import json
import struct
import sys
from pathlib import Path

import pyarrow as pa
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import box, mapping

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_overture_buildings_tiles as bt  # noqa: E402
import discover_geofabrik_regions as dg  # noqa: E402

from openalbedo.engine import world_map  # noqa: E402


# ------------------------------------------------------------------ names and regions

def test_buildings_file_name_follows_the_region_slug():
    assert bt.buildings_file_name(dg.region_to_slug("asia/india/eastern-zone")) == \
        "openalbedo-buildings-asia-india-eastern-zone.pmtiles"
    assert bt.buildings_file_name(dg.region_to_slug("north-america/us/utah/utah")) == \
        "openalbedo-buildings-north-america-us-utah.pmtiles"
    for bad in ("", "../etc", "Asia India", "a/b"):
        with pytest.raises(ValueError):
            bt.buildings_file_name(bad)


def test_map_ids_include_the_old_short_name():
    assert bt.map_ids_for("asia/india/eastern-zone") == ["openalbedo-asia-india-eastern-zone", "openalbedo-eastern-zone"]
    assert bt.map_ids_for("europe/malta") == ["openalbedo-europe-malta", "openalbedo-malta"]


def test_bbox_parsing():
    assert bt.parse_bbox("85.75, 20.22,85.9,20.35") == (85.75, 20.22, 85.9, 20.35)
    for bad in ("1,2,3", "10,0,5,1", "0,0,200,1"):
        with pytest.raises(ValueError):
            bt.parse_bbox(bad)


def test_region_extent_reads_the_map_index_and_outline(tmp_path, monkeypatch):
    index = tmp_path / "map_regions.json"
    shapes = tmp_path / "shapes.json"
    index.write_text(json.dumps({"regions": [
        {"id": "openalbedo-eastern-zone", "bounds": [81.3, 17.8, 89.9, 27.6]},
        {"id": "openalbedo-europe-malta", "bounds": [14.1, 35.7, 14.6, 36.1]},
    ]}), encoding="utf-8")
    outline = mapping(box(14.1, 35.7, 14.6, 36.1))
    shapes.write_text(json.dumps({"openalbedo-europe-malta": outline}), encoding="utf-8")

    bbox, got = bt.region_extent("europe/malta", index, shapes)
    assert bbox == (14.1, 35.7, 14.6, 36.1) and got["type"] == "Polygon"
    bbox, got = bt.region_extent("asia/india/eastern-zone", index, shapes)  # legacy file name
    assert bbox == (81.3, 17.8, 89.9, 27.6) and got is None

    # Not in the saved index: read the published file's header; with none, stop.
    monkeypatch.setattr(bt, "published_bounds", lambda name: (1.0, 2.0, 3.0, 4.0) if name == "openalbedo-europe-andorra.pmtiles" else None)
    assert bt.region_extent("europe/andorra", index, shapes) == ((1.0, 2.0, 3.0, 4.0), None)
    with pytest.raises(SystemExit):
        bt.region_extent("europe/nowhere", index, shapes)


def test_header_bounds():
    raw = bytearray(127)
    raw[:7] = b"PMTiles"; raw[7] = 3
    struct.pack_into("<iiii", raw, 102, int(85.0e7), int(20.0e7), int(86.0e7), int(21.0e7))
    assert bt.header_bounds(bytes(raw)) == (85.0, 20.0, 86.0, 21.0)
    assert bt.header_bounds(b"nope" * 40) is None


# ------------------------------------------------------------------ tile script output

def test_tippecanoe_command_makes_one_buildings_layer_at_zoom_13_to_15(tmp_path):
    cmd = bt.tippecanoe_command(tmp_path / "x.pmtiles", "n", "d")
    assert cmd[0] == "tippecanoe"
    assert cmd[cmd.index("-l") + 1] == "buildings"
    assert cmd[cmd.index("-Z") + 1] == "13" and cmd[cmd.index("-z") + 1] == "15"
    assert cmd[cmd.index("-o") + 1].endswith("x.pmtiles")
    assert "Overture Maps Foundation" in cmd[cmd.index("-A") + 1]
    assert "OpenStreetMap" in cmd[cmd.index("-A") + 1]
    wsl = bt.tippecanoe_command(Path("D:/work/x.pmtiles"), "n", "d", "wsl /home/me/tippecanoe")
    assert wsl[:2] == ["wsl", "/home/me/tippecanoe"] and wsl[wsl.index("-o") + 1] == "/mnt/d/work/x.pmtiles"


def test_feature_line_keeps_height_and_floors_only_when_known():
    geom = '{"type":"Point","coordinates":[0,0]}'
    f = json.loads(bt.feature_line(geom, 12.345, 4.0))
    assert f["properties"] == {"height": 12.3, "num_floors": 4}
    assert json.loads(bt.feature_line(geom, None, float("nan")))["properties"] == {}
    assert json.loads(bt.feature_line(geom, 0, -1))["properties"] == {}


def _batch(polys, heights, floors):
    bbox_type = pa.struct([("xmin", pa.float32()), ("xmax", pa.float32()), ("ymin", pa.float32()), ("ymax", pa.float32())])
    return pa.record_batch({
        "geometry": pa.array([shapely.to_wkb(p) for p in polys], pa.binary()),
        "bbox": pa.array([{"xmin": p.bounds[0], "xmax": p.bounds[2], "ymin": p.bounds[1], "ymax": p.bounds[3]} for p in polys], bbox_type),
        "height": pa.array(heights, pa.float64()),
        "num_floors": pa.array(floors, pa.int32()),
    })


def test_feature_lines_clip_to_the_region_outline_by_centre():
    inside, edge, outside = box(0.1, 0.1, 0.2, 0.2), box(0.95, 0.4, 1.01, 0.5), box(2, 2, 2.1, 2.1)
    batch = _batch([inside, edge, outside], [9.0, None, 3.0], [3, None, 1])
    outline = mapping(box(0, 0, 1, 1))
    lines = list(bt.feature_lines([batch], outline))
    feats = [json.loads(l) for l in lines]
    assert len(feats) == 2  # the edge building's centre is inside; the far one is not
    assert feats[0]["properties"] == {"height": 9.0, "num_floors": 3}
    assert feats[0]["geometry"]["type"] == "Polygon" and feats[1]["properties"] == {}
    assert len(list(bt.feature_lines([batch]))) == 3  # no outline: keep everything in the box


def test_build_streams_buildings_into_tippecanoe(tmp_path, monkeypatch):
    # A stand-in for tippecanoe: reads the GeoJSON lines and writes them to the -o file.
    fake = tmp_path / "fake_tippecanoe.py"
    fake.write_text("import sys\nargs = sys.argv[1:]\nout = args[args.index('-o') + 1]\n"
                    "data = sys.stdin.buffer.read()\nopen(out, 'wb').write(data)\n", encoding="utf-8")
    batch = _batch([box(0.1, 0.1, 0.2, 0.2), box(0.3, 0.3, 0.4, 0.4)], [9.0, None], [3, None])
    monkeypatch.setattr(bt, "overture_batches", lambda bbox, release=None: [batch])
    tippecanoe = f'"{Path(sys.executable).as_posix()}" "{fake.as_posix()}"'
    out, n = bt.build("europe-test", (0, 0, 1, 1), None, tmp_path, tippecanoe, release="2026-11-18.0")
    assert n == 2 and out == tmp_path / "openalbedo-buildings-europe-test.pmtiles"
    raw = out.read_bytes()
    lines = raw.decode("utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["properties"]["height"] == 9.0
    assert b"\r\n" not in raw


def test_a_region_with_no_buildings_gets_an_empty_file_not_a_failure(tmp_path, monkeypatch):
    """Clipperton and Ashmore-Cartier have no buildings; tippecanoe stops with code 110 when it
    is given nothing, and the job failed every day, so the planner picked them first again."""
    fake = tmp_path / "fake_tippecanoe.py"
    fake.write_text("import sys\nsys.stdin.buffer.read()\nprint('Did not read any valid geometries')\nsys.exit(110)\n",
                    encoding="utf-8")
    monkeypatch.setattr(bt, "overture_batches", lambda bbox, release=None: [])
    tippecanoe = f'"{Path(sys.executable).as_posix()}" "{fake.as_posix()}"'
    out, n = bt.build("australia-oceania-ile-de-clipperton", (-109.25, 10.27, -109.19, 10.33), None, tmp_path,
                      tippecanoe, release="2026-11-18.0")
    assert n == 0 and out == tmp_path / "openalbedo-buildings-australia-oceania-ile-de-clipperton.pmtiles"
    from pmtiles.reader import MmapSource, Reader
    with open(out, "rb") as fh:
        r = Reader(MmapSource(fh))
        head = r.header()
        assert head["min_zoom"] == bt.MIN_ZOOM and -109.26 < head["min_lon_e7"] / 1e7 < -109.24
        assert r.metadata()["vector_layers"][0]["id"] == bt.LAYER
    # The published file's header gives its box back, as for any other buildings file.
    assert bt.header_bounds(out.read_bytes()[:127])[0] == -109.25


def test_tippecanoe_failing_with_buildings_still_fails(tmp_path, monkeypatch):
    fake = tmp_path / "fake_tippecanoe.py"
    fake.write_text("import sys\nsys.stdin.buffer.read()\nsys.exit(1)\n", encoding="utf-8")
    monkeypatch.setattr(bt, "overture_batches", lambda bbox, release=None: [_batch([box(0.1, 0.1, 0.2, 0.2)], [None], [None])])
    tippecanoe = f'"{Path(sys.executable).as_posix()}" "{fake.as_posix()}"'
    with pytest.raises(SystemExit):
        bt.build("europe-test", (0, 0, 1, 1), None, tmp_path, tippecanoe, release="2026-11-18.0")


# ------------------------------------------------------------------ planner

def test_dataset_files_are_told_apart():
    assert dg.file_kind("openalbedo-europe-malta.pmtiles") == "map"
    assert dg.file_kind("openalbedo-buildings-europe-malta.pmtiles") == "buildings"
    assert dg.file_kind("places/places_n20e080.db.gz") is None
    assert dg.slug_of("openalbedo-buildings-europe-malta.pmtiles") == "europe-malta"
    assert dg.slug_of("openalbedo-europe-malta.pmtiles") == "europe-malta"


def test_buildings_plan_takes_missing_then_oldest_among_regions_with_a_map(monkeypatch):
    utc = dt.timezone.utc
    now = dt.datetime.now(utc)
    regions = [{"id": i, "slug": dg.region_to_slug(i), "pbf_url": ""} for i in
               ("europe/a", "europe/b", "europe/c", "europe/d", "asia/india/eastern-zone")]
    maps = {"europe-a": now, "europe-b": now, "europe-c": now, "eastern-zone": now}  # no map for europe/d
    buildings = {"europe-a": now - dt.timedelta(days=40), "europe-b": now - dt.timedelta(days=2),
                 "europe-c": now - dt.timedelta(days=60)}
    monkeypatch.setattr(dg, "load_regions", lambda sess: regions)
    monkeypatch.setattr(dg, "published_dates", lambda repo, token, kind="map": maps if kind == "map" else buildings)
    assert dg.plan_buildings("update", 10, 0, 1, 30.0) == ["asia/india/eastern-zone", "europe/c", "europe/a"]
    assert dg.plan_buildings("update", 1, 0, 1, 30.0) == ["asia/india/eastern-zone"]
    assert dg.plan_buildings("full", 10, 0, 1, 30.0) == ["europe/a", "europe/b", "europe/c", "asia/india/eastern-zone"]


def test_buildings_plan_builds_nothing_when_the_dataset_cannot_be_listed(monkeypatch):
    monkeypatch.setattr(dg, "load_regions", lambda sess: [{"id": "europe/a", "slug": "europe-a", "pbf_url": ""}])

    def fail(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(dg, "published_dates", fail)
    assert dg.plan_buildings("update", 10, 0, 1, 30.0) == []


# ------------------------------------------------------------------ workflow

def test_workflows_run_the_buildings_builds():
    yaml = pytest.importorskip("yaml")
    expand = yaml.safe_load((ROOT / ".github/workflows/expand_world_map.yml").read_text(encoding="utf-8"))
    called = yaml.safe_load((ROOT / ".github/workflows/build_buildings_regions.yml").read_text(encoding="utf-8"))
    jobs = expand["jobs"]
    for i in range(3):
        assert jobs[f"buildings-{i}"]["uses"] == "./.github/workflows/build_buildings_regions.yml"
        assert f"buildings{i}" in jobs["plan"]["outputs"]
    assert "buildings-0" in jobs["publish-index"]["needs"]
    steps = " ".join(str(s.get("run", "")) for s in called["jobs"]["region"]["steps"])
    assert "build_overture_buildings_tiles.py" in steps and "openalbedo-buildings-" in steps


# ------------------------------------------------------------------ map style

def test_style_draws_overture_buildings_when_the_region_has_them():
    for theme in ("light", "dark"):
        plain = {l["id"]: l for l in world_map.style_layers("src", theme)}
        withb = world_map.style_layers("src", theme, "src-buildings")
        ids = [l["id"] for l in withb]
        assert ids == list(plain) and len(ids) == len(set(ids))  # same layers, same order
        b = next(l for l in withb if l["id"] == "src-building")
        assert b["source"] == "src-buildings" and b["source-layer"] == "buildings" and b["minzoom"] == 13
        assert plain["src-building"]["source"] == "src" and plain["src-building"]["source-layer"] == "building"
        # OpenStreetMap's buildings are not drawn as well.
        assert not any(l.get("source-layer") == "building" for l in withb)


def test_build_style_credits_both_sources():
    region = {"url": "https://example.org/m.pmtiles", "center": [85.8, 20.3, 12], "minzoom": 0}
    plain = world_map.build_style(region)
    assert "openalbedo-buildings" not in plain["sources"]
    assert "Overture" not in plain["sources"]["openalbedo"]["attribution"]
    style = world_map.build_style({**region, "buildings_url": "https://example.org/b.pmtiles"})
    assert style["sources"]["openalbedo-buildings"]["url"] == "pmtiles://https://example.org/b.pmtiles"
    credit = style["sources"]["openalbedo"]["attribution"]
    assert "© OpenStreetMap contributors" in credit and "Overture Maps Foundation" in credit
    b = next(l for l in style["layers"] if l["id"] == "openalbedo-building")
    assert b["source"] == "openalbedo-buildings"


def test_buildings_file_for_region_ids():
    assert world_map.buildings_file_for("openalbedo-europe-malta") == "openalbedo-buildings-europe-malta.pmtiles"
    assert world_map.buildings_file_for("openalbedo-eastern-zone") == "openalbedo-buildings-asia-india-eastern-zone.pmtiles"
    assert world_map.is_buildings_file("openalbedo-buildings-europe-malta.pmtiles")
    assert not world_map.is_buildings_file("openalbedo-europe-malta.pmtiles")


def test_manifest_keeps_buildings_files_out_of_the_region_list(monkeypatch):
    raw = bytearray(127)
    raw[:7] = b"PMTiles"; raw[7] = 3; raw[101] = 14
    struct.pack_into("<iiii", raw, 102, int(14.1e7), int(35.7e7), int(14.6e7), int(36.1e7))
    listing = [{"path": "openalbedo-europe-malta.pmtiles", "size": 500e6},
               {"path": "openalbedo-buildings-europe-malta.pmtiles", "size": 200e6},
               {"path": "openalbedo-europe-andorra.pmtiles", "size": 300e6}]

    class Resp:
        def __init__(self, body=None, content=b""):
            self.status_code, self._body, self.content = 206, body, content

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    class Sess:
        def get(self, url, headers=None, timeout=None):
            if "/api/datasets/" in url:
                return Resp(listing)
            assert "buildings" not in url  # buildings headers are not read
            return Resp(content=bytes(raw))

    monkeypatch.setattr(world_map.requests, "Session", Sess)
    m = world_map.build_manifest(repo="o/r", workers=2)
    assert [r["id"] for r in m["regions"]] == ["openalbedo-europe-andorra", "openalbedo-europe-malta"]
    malta = m["regions"][1]
    assert malta["buildings_url"] == "https://huggingface.co/datasets/o/r/resolve/main/openalbedo-buildings-europe-malta.pmtiles"
    assert malta["buildings_size_mb"] == 200.0 and "buildings_url" not in m["regions"][0]
    assert m["buildings_count"] == 1 and m["total_size_gb"] == 1.0


def test_a_buildings_file_on_this_server_is_used(tmp_path, monkeypatch):
    (tmp_path / "openalbedo-buildings-europe-malta.pmtiles").write_bytes(b"PMTiles")
    monkeypatch.setattr(world_map, "LOCAL_TILES_DIR", tmp_path)
    m = world_map.with_public_fields({"regions": [
        {"id": "openalbedo-europe-malta", "bounds": [0, 0, 1, 1]},
        {"id": "openalbedo-europe-andorra", "bounds": [0, 0, 1, 1]},
        {"id": "openalbedo-europe-x", "bounds": [0, 0, 1, 1], "buildings_url": "https://cdn/b.pmtiles"},
    ]})
    r = {x["id"]: x for x in m["regions"]}
    assert r["openalbedo-europe-malta"]["buildings_url"] == "/tiles/openalbedo-buildings-europe-malta.pmtiles"
    assert "buildings_url" not in r["openalbedo-europe-andorra"]
    assert r["openalbedo-europe-x"]["buildings_url"] == "https://cdn/b.pmtiles"


def test_layers_api_takes_a_buildings_source():
    from openalbedo.api.app import app

    client = TestClient(app, headers={"Origin": "http://testserver"})
    layers = client.get("/api/v1/map/layers?theme=light&source=SRC&buildings=BLD").json()["layers"]
    b = next(l for l in layers if l["id"] == "SRC-building")
    assert b["source"] == "BLD" and b["source-layer"] == "buildings"
    assert client.get("/api/v1/map/layers?source=SRC&buildings=../x").status_code == 422


def test_sdk_loads_buildings_files_and_credits_overture():
    js = (ROOT / "openalbedo/web/static/js/openalbedo-maps.js").read_text(encoding="utf-8")
    # One world source: a region's buildings file takes the place of the base map's buildings.
    assert "buildings_url" in js and 'rename: { buildings: "building" }' in js
    assert "Overture Maps Foundation" in js and "© OpenStreetMap contributors" in js
