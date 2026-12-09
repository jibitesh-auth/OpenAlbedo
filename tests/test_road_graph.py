"""Road networks for directions: the file builder, its format, the browser router, publishing and planning."""
import gzip
import importlib
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

np = pytest.importorskip("numpy")

import build_road_graph as rg  # noqa: E402
import cloud_publish_hf as pub  # noqa: E402
import discover_geofabrik_regions as dg  # noqa: E402

from openalbedo.engine import world_map  # noqa: E402

# A small network across two squares (the 85.75 line):
#   1 --(Main Road)-- 2 --(Main Road)-- 3
#                     |                 | NH 16, one way north
#                     4 ----------------5
#              (Park Walk, foot)   (unnamed)
P = {6: (20.2905, 85.7452), 7: (20.2908, 85.7458), 1: (20.29, 85.745), 10: (20.291, 85.752), 2: (20.29, 85.76), 3: (20.29, 85.775), 4: (20.30, 85.76), 5: (20.30, 85.775)}


def _ways():
    w = rg._Ways()
    node = lambda *ids: [(i, *P[i]) for i in ids]  # noqa: E731
    w.add({"highway": "residential", "name": "Main Road"}, node(1, 10, 2, 3))
    w.add({"highway": "primary", "ref": "NH 16", "oneway": "yes"}, node(3, 5))
    w.add({"highway": "footway", "name": "Park Walk"}, node(2, 4))
    w.add({"highway": "residential"}, node(4, 5))
    w.add({"highway": "service", "name": "Compound Lane"}, node(6, 7))  # cut off from the rest
    w.add({"highway": "building"}, node(1, 2))             # not a road
    w.add({"highway": "service", "access": "private"}, node(1, 3))  # nobody may use it
    return w


def _read(path: Path):
    raw = path.read_bytes()
    assert raw[:8] == rg.MAGIC
    (n,) = struct.unpack_from("<I", raw, 8)
    index = json.loads(raw[12:12 + n])
    squares = {}
    for key, (off, length, first, count) in index["cells"].items():
        blob = gzip.decompress(raw[off:off + length])
        nn, m, g, nb = struct.unpack_from("<IIII", blob, 0)
        o = 16

        def take(dtype, k):
            nonlocal o
            a = np.frombuffer(blob, dtype=dtype, count=k, offset=o)
            o += a.nbytes
            return a
        sq = {"n": nn, "m": m, "first": first, "lat": take("<i4", nn), "lon": take("<i4", nn),
              "first_edge": take("<u4", nn + 1), "to": take("<u4", m), "length_dm": take("<u4", m),
              "name": take("<u4", m), "first_point": take("<u4", m + 1), "points": take("<i4", 2 * g),
              "speed": take("u1", m), "modes": take("u1", m), "cls": take("u1", m)}
        sq["names"] = json.loads(blob[o:o + nb])
        assert o + nb == len(blob) and nn == count
        squares[key] = sq
    return index, squares


@pytest.fixture()
def roads_file(tmp_path):
    g = rg.build_graph(_ways(), log=lambda *a: None)
    out = tmp_path / rg.roads_file_name("asia-india-test")
    rg.write_file(g, out, "asia-india-test", log=lambda *a: None)
    return out


# ------------------------------------------------------------------ tags

def test_road_classes_and_speeds():
    assert rg.road_class("primary_link") == "primary"
    assert rg.road_class("building") is None and rg.road_class("proposed") is None
    assert rg.parse_speed("50") == 50 and rg.parse_speed("30 mph") == 48 and rg.parse_speed("signals") is None
    assert rg.parse_speed("60;40") == 60 and rg.parse_speed(None) is None


def test_who_may_use_a_way():
    car, bike, foot = rg.CAR, rg.BIKE, rg.FOOT
    assert rg.modes({}, "residential") == (car | bike | foot, car | bike | foot)
    assert rg.modes({}, "footway") == (foot, foot)
    assert rg.modes({}, "motorway") == (car, 0)                       # one way, cars only
    assert rg.modes({"oneway": "yes"}, "primary") == (car | bike | foot, foot)
    assert rg.modes({"oneway": "-1"}, "primary") == (foot, car | bike | foot)
    assert rg.modes({"oneway": "yes", "oneway:bicycle": "no"}, "primary") == (car | bike | foot, bike | foot)
    assert rg.modes({"access": "private"}, "service") == (0, 0)
    assert rg.modes({"bicycle": "designated"}, "footway") == (bike | foot, bike | foot)


def test_file_names():
    assert rg.roads_file_name("asia-india-eastern-zone") == "openalbedo-roads-asia-india-eastern-zone.bin"
    with pytest.raises(ValueError):
        rg.roads_file_name("../x")


# ------------------------------------------------------------------ graph and file

def test_junctions_become_nodes_and_shape_points_stay_in_the_line(roads_file):
    index, squares = _read(roads_file)
    assert index["nodes"] == 7 and index["edges"] == 12
    assert index["region"] == "asia-india-test" and index["cell_deg"] == 0.25
    assert "OpenStreetMap" in index["source"]
    assert set(index["cells"]) == {"342_81", "343_81"}               # node 1 is west of 85.75
    west, east = squares["342_81"], squares["343_81"]
    assert west["first"] == 0 and west["n"] == 3 and east["first"] == 3 and east["n"] == 4
    assert (west["lat"][0], west["lon"][0]) == (20290000, 85745000)
    # Node 1's only edge runs east along Main Road through the shape point.
    assert west["first_edge"][1] - west["first_edge"][0] == 1
    assert west["names"][west["name"][0]] == "Main Road"
    pts = west["points"].reshape(-1, 2).tolist()
    assert pts == [[20291000, 85752000]]
    assert 1500 < west["length_dm"][0] / 10 < 1700


def test_one_way_roads_and_footways_carry_the_right_modes(roads_file):
    _, squares = _read(roads_file)
    east = squares["343_81"]
    by_name = {}
    for e in range(east["m"]):
        nm = east["names"][east["name"][e]] if east["name"][e] != rg.NO_NAME else None
        by_name.setdefault(nm, []).append(int(east["modes"][e]))
    assert sorted(by_name["NH 16"]) == [rg.FOOT, rg.CAR | rg.BIKE | rg.FOOT]
    assert by_name["Park Walk"] == [rg.FOOT, rg.FOOT]
    assert sorted(by_name[None]) == [7, 7]
    assert sum(sq["m"] for sq in squares.values()) == 12


def test_name_and_number_together():
    w = rg._Ways()
    w.add({"highway": "trunk", "name": "Cuttack Road", "ref": "NH 16"}, [(1, 20.0, 85.0), (2, 20.0, 85.01)])
    w.add({"highway": "trunk", "name": "NH 16 Bypass", "ref": "NH 16"}, [(2, 20.0, 85.01), (3, 20.0, 85.02)])
    assert list(w.names) == ["Cuttack Road (NH 16)", "NH 16 Bypass"]


def test_a_region_with_no_roads_gets_an_empty_file(tmp_path, monkeypatch):
    with pytest.raises(rg.NoRoads):
        rg.build_graph(rg._Ways(), log=lambda *a: None)
    monkeypatch.setattr(rg, "read_pbf", lambda path, log=print: rg._Ways())
    rg.main(["--pbf", "x.osm.pbf", "--slug", "australia-oceania-heard-mcdonald", "--out-dir", str(tmp_path)])
    index, squares = _read(tmp_path / "openalbedo-roads-australia-oceania-heard-mcdonald.bin")
    assert index["version"] == rg.FORMAT_VERSION and index["nodes"] == 0 and squares == {}
    pub._validate_artifact(tmp_path / "openalbedo-roads-australia-oceania-heard-mcdonald.bin")


# ------------------------------------------------------------------ the browser router

@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_browser_router_asks_again_when_the_file_host_is_busy(roads_file, tmp_path):
    # Every other read is refused with 429 once: the route is still found, not "no road near".
    script = tmp_path / "busy.js"
    script.write_text(r"""
const fs = require("fs");
const file = fs.readFileSync(process.argv[2]);
let calls = 0, busy = 0;
globalThis.fetch = async (url, opts) => {
  calls++;
  if (calls % 2 === 1) { busy++; return new Response("", { status: 429, headers: { "Retry-After": "0" } }); }
  const m = /bytes=(\d+)-(\d+)/.exec(opts.headers.Range);
  return new Response(file.subarray(+m[1], +m[2] + 1), { status: 206 });
};
require(process.argv[3]);
(async () => {
  const roads = OpenAlbedoRouting.open("roads.bin");
  roads.minReach = 3;
  const r = await roads.route({ lat: 20.2901, lon: 85.7449 }, { lat: 20.3, lon: 85.775 }, "car");
  console.log(JSON.stringify({ distance_m: r.distance_m, busy }));
})().catch((e) => { console.error(e); process.exit(1); });
""", encoding="utf-8")
    js = ROOT / "openalbedo" / "web" / "static" / "js" / "openalbedo-routing.js"
    res = subprocess.run(["node", str(script), str(roads_file), str(js)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["busy"] > 0 and 4000 < out["distance_m"] < 4500


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_browser_router_finds_routes_in_the_file(roads_file, tmp_path):
    script = tmp_path / "run.js"
    script.write_text(r"""
const fs = require("fs");
const file = fs.readFileSync(process.argv[2]);
let reads = 0;
globalThis.fetch = async (url, opts) => {
  const m = /bytes=(\d+)-(\d+)/.exec(opts.headers.Range); reads++;
  return new Response(file.subarray(+m[1], +m[2] + 1), { status: 206 });
};
require(process.argv[3]);
(async () => {
  const roads = OpenAlbedoRouting.open("roads.bin");
  roads.minReach = 3;
  const out = {};
  out.car = await roads.route({ lat: 20.2901, lon: 85.7449 }, { lat: 20.3, lon: 85.775 }, "car");
  try { out.back = (await roads.route({ lat: 20.3, lon: 85.775 }, { lat: 20.29, lon: 85.745 }, "car")).from; }
  catch (e) { out.back = e.message; }
  out.foot = await roads.route({ lat: 20.29, lon: 85.745 }, { lat: 20.3, lon: 85.76 }, "walk");
  out.reads = reads;
  // Nearest to Compound Lane, which leads nowhere: the route starts from Main Road instead.
  out.island = await roads.route({ lat: 20.2906, lon: 85.7455 }, { lat: 20.3, lon: 85.775 }, "car");
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
""", encoding="utf-8")
    js = ROOT / "openalbedo" / "web" / "static" / "js" / "openalbedo-routing.js"
    res = subprocess.run(["node", str(script), str(roads_file), str(js)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    car = out["car"]
    assert [s["name"] for s in car["steps"]] == ["Main Road", "NH 16"]
    assert 4000 < car["distance_m"] < 4500
    assert car["coordinates"][0] == [85.745, 20.29] and car["coordinates"][-1] == [85.775, 20.3]
    assert [85.752, 20.291] in car["coordinates"]                    # the bend in Main Road
    assert car["duration_s"] > 0 and "OpenStreetMap" in car["credit"]
    # NH 16 is one way and Park Walk is foot only: by car, node 5 leads nowhere, so the way back
    # starts from the nearest junction a car can leave (node 3).
    assert out["back"] == [85.775, 20.29]
    assert [s["name"] for s in out["foot"]["steps"]] == ["Main Road", "Park Walk"]
    assert out["reads"] == 4                                         # header, index, two squares
    assert out["island"]["steps"][0]["name"] == "Main Road"


# A roundabout, then a junction (around 10 N, 76 E):
#                 T ---- Temple Street ---- X
#                 |
#                 N0  North Road
#                 |
#        W0 --- (R ring, one way, anticlockwise: S -> E -> N -> W) --- E0
#                 |
#                 S0  South Road
R = {"S": (9.9997, 76.0), "E": (10.0, 76.0003), "N": (10.0003, 76.0), "W": (10.0, 75.9997),
     "S0": (9.995, 76.0), "E0": (10.0, 76.005), "N0": (10.005, 76.0), "W0": (10.0, 75.995),
     "T": (10.01, 76.0), "X": (10.01, 76.005), "U": (10.015, 76.0)}


def _roundabout_file(tmp_path):
    w = rg._Ways()
    ids = {k: i + 1 for i, k in enumerate(R)}
    node = lambda *ks: [(ids[k], *R[k]) for k in ks]  # noqa: E731
    w.add({"highway": "primary", "junction": "roundabout"}, node("S", "E", "N", "W", "S"))
    w.add({"highway": "primary", "name": "South Road"}, node("S0", "S"))
    w.add({"highway": "primary", "name": "East Road"}, node("E", "E0"))
    w.add({"highway": "primary", "name": "North Road"}, node("N", "N0", "T", "U"))
    w.add({"highway": "primary", "name": "West Road"}, node("W", "W0"))
    w.add({"highway": "residential", "name": "Temple Street"}, node("T", "X"))
    out = tmp_path / rg.roads_file_name("asia-india-roundabout")
    rg.write_file(rg.build_graph(w, log=lambda *a: None), out, "asia-india-roundabout", log=lambda *a: None)
    return out


def test_roundabouts_are_marked_in_the_file(tmp_path):
    index, squares = _read(_roundabout_file(tmp_path))
    assert index["flags"] == {"roundabout": rg.ROUNDABOUT}
    flagged = [int(m) for sq in squares.values() for m in sq["modes"] if m & rg.ROUNDABOUT]
    # The ring: four pieces, one way for cars and bicycles; people on foot may walk it both ways.
    assert sorted(flagged) == [rg.FOOT | rg.ROUNDABOUT] * 4 + [rg.CAR | rg.BIKE | rg.FOOT | rg.ROUNDABOUT] * 4


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_router_gives_turn_by_turn_instructions(tmp_path):
    path = _roundabout_file(tmp_path)
    script = tmp_path / "turns.js"
    script.write_text(r"""
const fs = require("fs");
const file = fs.readFileSync(process.argv[2]);
globalThis.fetch = async (url, opts) => {
  const m = /bytes=(\d+)-(\d+)/.exec(opts.headers.Range);
  return new Response(file.subarray(+m[1], +m[2] + 1), { status: 206 });
};
require(process.argv[3]);
(async () => {
  const roads = OpenAlbedoRouting.open("roads.bin");
  roads.minReach = 3;
  const r = await roads.route({ lat: 9.995, lon: 76.0 }, { lat: 10.01, lon: 76.005 }, "car");
  console.log(JSON.stringify(r.instructions));
})().catch((e) => { console.error(e); process.exit(1); });
""", encoding="utf-8")
    js = ROOT / "openalbedo" / "web" / "static" / "js" / "openalbedo-routing.js"
    res = subprocess.run(["node", str(script), str(path), str(js)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    turns = json.loads(res.stdout)
    assert [t["text"] for t in turns] == [
        "Head north on South Road",
        "At the roundabout, take the 2nd exit onto North Road",
        "Turn right onto Temple Street",
        "Arrive at your destination",
    ]
    assert [t["type"] for t in turns] == ["depart", "roundabout", "turn", "arrive"]
    assert turns[1]["exit"] == 2 and turns[2]["modifier"] == "right"
    assert 500 < turns[0]["distance_m"] < 600                      # South Road, up to the ring
    assert 500 < turns[2]["distance_m"] < 600 and turns[3]["distance_m"] == 0
    assert turns[2]["location"] == [76.0, 10.01]


# ------------------------------------------------------------------ long routes and region borders

# A main road along 10 N from 76.00 E to 77.00 E (a junction every 0.01 degree), with a side street at
# both ends and one in the middle. Region "west" has the road up to 76.60, region "east" from 76.50:
# like Geofabrik extracts, both keep the whole way that crosses the border (76.50 to 76.60).
def _main_road_ways(lo: float, hi: float):
    w = rg._Ways()
    lons = [round(76.0 + i / 100, 2) for i in range(101)]
    nid = lambda lon: int(round(lon * 100))  # noqa: E731
    pieces = [(76.0, 76.5, "NH 66"), (76.5, 76.6, "NH 66"), (76.6, 77.0, "NH 66")]
    for a, b, name in pieces:
        if b <= lo or a >= hi:
            continue
        w.add({"highway": "primary", "ref": name}, [(nid(x), 10.0, x) for x in lons if a <= x <= b])
    for x, street in ((76.0, "Beach Road"), (76.3, "Market Street"), (77.0, "Temple Street")):
        if lo <= x <= hi:
            w.add({"highway": "residential", "name": street}, [(nid(x), 10.0, x), (90000 + nid(x), 10.01, x)])
    for x in lons[2:-1:2]:                                          # a lane every 2.2 km, to the south
        if lo <= x <= hi and x != 76.3:
            w.add({"highway": "residential", "name": f"Lane {nid(x)}"}, [(nid(x), 10.0, x), (80000 + nid(x), 9.995, x)])
    return w


def _region_file(tmp_path, slug, lo, hi):
    out = tmp_path / rg.roads_file_name(slug)
    rg.write_file(rg.build_graph(_main_road_ways(lo, hi), log=lambda *a: None), out, slug, log=lambda *a: None)
    return out


def test_main_road_layer_joins_plain_stretches(tmp_path):
    index, _ = _read(_region_file(tmp_path, "asia-india-whole", 75.9, 77.1))
    far = index["far"]
    assert far["cell_deg"] == 1.0 and far["max_class"] == 3 and set(far["cells"]) == {"76_10", "77_10"}
    raw = (tmp_path / rg.roads_file_name("asia-india-whole")).read_bytes()
    off, length, nodes = far["cells"]["76_10"]
    blob = gzip.decompress(raw[off:off + length])
    n, m, g, nb = struct.unpack_from("<IIII", blob, 0)
    ids = np.frombuffer(blob, "<u4", n, 16)
    o = 16 + 4 * n * 3 + 4 * (n + 1) + 4 * m
    length_dm = np.frombuffer(blob, "<u4", m, o)
    # 50 junctions along the 110 km road; kept: its two ends, Market Street, and the first junction
    # past every 5 km. The lanes on the way are joined into the links.
    assert n == nodes and 10 <= n <= 18 and list(ids) == sorted(ids)
    assert 5000 <= length_dm.max() / 10 <= 5000 + 2300
    assert m == 2 * (n - 1) + 1                                     # both ways, and on into 77_10
    assert sum(length_dm) / 10 / 2 == pytest.approx(106_000, rel=0.03)


ROUTE_JS = r"""
const fs = require("fs");
const reads = {};
globalThis.fetch = async (url, opts) => {
  const file = fs.readFileSync(url);
  const m = /bytes=(\d+)-(\d+)/.exec(opts.headers.Range);
  reads[url] = (reads[url] || 0) + 1;
  return new Response(file.subarray(+m[1], +m[2] + 1), { status: 206 });
};
require(process.argv[2]);
const [whole, west, east] = process.argv.slice(3);
(async () => {
  const out = {};
  const from = { lat: 10.005, lon: 76.0 }, to = { lat: 10.005, lon: 77.0 };
  for (const far of [true, false]) {
    const roads = OpenAlbedoRouting.open(whole); roads.minReach = 3;
    const r = await roads.route(from, to, "car", { far });
    out[far ? "far" : "full"] = { km: r.distance_m / 1000, min: r.duration_s / 60, turns: r.instructions.map((i) => i.text),
      squares: [...roads.squares.keys()].sort() };
  }
  const files = [{ url: west, bounds: [75.9, 9.9, 76.6, 10.1] }, { url: east, bounds: [76.5, 9.9, 77.1, 10.1] }];
  for (const far of [true, false]) {
    const net = OpenAlbedoRouting.join(files); net.files.forEach((f) => { f.minReach = 3; });
    const r = await net.route(from, to, "car", { far });
    out[far ? "joined" : "joinedFull"] = { km: r.distance_m / 1000, files: r.files, turns: r.instructions.map((i) => i.text) };
  }
  // From the region index: the two regions along the way, not the one elsewhere (never read).
  const regions = [{ id: "w", roads_url: west, bounds: files[0].bounds }, { id: "e", roads_url: east, bounds: files[1].bounds },
                   { id: "x", roads_url: "nowhere.bin", bounds: [20, 40, 21, 41] }, { id: "y", bounds: [75, 9, 78, 11] }];
  const net = OpenAlbedoRouting.trip(regions, from, to); net.files.forEach((f) => { f.minReach = 3; });
  out.trip = { files: net.files.length, km: (await net.route(from, to, "car")).distance_m / 1000 };
  out.tripElsewhere = OpenAlbedoRouting.trip(regions, { lat: 50, lon: 50 }, to);
  try { const net = OpenAlbedoRouting.join([files[0]]); net.files[0].minReach = 3; await net.route(from, to, "car"); out.westOnly = "found"; }
  catch (e) { out.westOnly = e.message; }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_long_routes_use_main_roads_and_cross_region_borders(tmp_path):
    whole = _region_file(tmp_path, "asia-india-whole", 75.9, 77.1)
    west = _region_file(tmp_path, "asia-india-west", 75.9, 76.6)
    east = _region_file(tmp_path, "asia-india-east", 76.5, 77.1)
    script = tmp_path / "long.js"
    script.write_text(ROUTE_JS, encoding="utf-8")
    js = ROOT / "openalbedo" / "web" / "static" / "js" / "openalbedo-routing.js"
    res = subprocess.run(["node", str(script), str(js), str(whole), str(west), str(east)],
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    far, full = out["far"], out["full"]
    assert far["km"] == pytest.approx(full["km"], abs=0.01) == pytest.approx(111.7, abs=1.5)
    assert far["min"] == pytest.approx(full["min"], rel=0.01)
    assert far["turns"] == full["turns"] == [
        "Head south on Beach Road", "Turn left onto NH 66", "Turn left onto Temple Street", "Arrive at your destination"]
    # The middle of the trip is read from the main-road layer: full squares only near the two ends.
    full_squares = [k for k in far["squares"] if not k.startswith("f")]
    assert any(k.startswith("f") for k in far["squares"]) and len(full_squares) < len(full["squares"])
    assert "305_40" not in full_squares                               # 76.25 to 76.50 E, mid-route
    # Two region files, joined where they share the junctions of the way across the border.
    for key in ("joined", "joinedFull"):
        j = out[key]
        assert j["km"] == pytest.approx(full["km"], abs=0.01)
        assert [Path(f).name for f in j["files"]] == [west.name, east.name]
        assert j["turns"] == full["turns"]
    assert out["trip"] == {"files": 2, "km": pytest.approx(full["km"], abs=0.01)}
    assert out["tripElsewhere"] is None                               # an end with no road file
    assert out["westOnly"] == "No road near one of the points."


# ------------------------------------------------------------------ publishing, planning, serving

def test_publishing_checks_the_road_file_header(tmp_path, roads_file):
    pub._validate_artifact(roads_file)
    bad = tmp_path / "openalbedo-roads-asia-india-bad.bin"
    bad.write_bytes(b"not a road file")
    with pytest.raises(ValueError):
        pub._validate_artifact(bad)


def test_dataset_road_files_are_told_apart():
    assert dg.file_kind("openalbedo-roads-europe-malta.bin") == "roads"
    assert dg.slug_of("openalbedo-roads-europe-malta.bin") == "europe-malta"
    assert dg.file_kind("openalbedo-europe-malta.pmtiles") == "map"


def test_roads_plan_takes_missing_then_oldest(monkeypatch):
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    regions = [{"id": i, "slug": dg.region_to_slug(i), "pbf_url": ""} for i in ("europe/a", "europe/b", "europe/c")]
    maps = {"europe-a": now, "europe-b": now, "europe-c": now}
    roads = {"europe-a": now - dt.timedelta(days=20), "europe-b": now - dt.timedelta(days=1)}
    monkeypatch.setattr(dg, "load_regions", lambda sess: regions)
    monkeypatch.setattr(dg, "published_dates", lambda repo, token, kind="map": maps if kind == "map" else roads)
    monkeypatch.setattr(dg, "roads_versions", lambda repo, token, slugs: {"europe-a": 2, "europe-b": 2})
    assert dg.plan_buildings("update", 10, 0, 1, 14.0, kind="roads") == ["europe/c", "europe/a"]
    # A file of the older format (no main-road layer) comes right after the missing ones.
    monkeypatch.setattr(dg, "roads_versions", lambda repo, token, slugs: {"europe-a": 2, "europe-b": 1})
    assert dg.plan_buildings("update", 10, 0, 1, 14.0, kind="roads") == ["europe/c", "europe/b", "europe/a"]


def test_road_file_versions_are_read_from_the_first_bytes(monkeypatch, tmp_path, roads_file):
    head = roads_file.read_bytes()[:64]
    old = head.replace(b'"version":2', b'"version":1')

    class Res:
        def __init__(self, status, content):
            self.status_code, self.content = status, content

    class Sess:
        def get(self, url, headers, timeout):
            assert headers["Range"] == "bytes=0-63" and headers["Authorization"] == "Bearer t"
            slug = url.rsplit("openalbedo-roads-", 1)[1][:-4]
            return {"europe-new": Res(206, head), "europe-old": Res(206, old)}.get(slug, Res(404, b""))

    monkeypatch.setattr(dg, "_session", lambda: Sess())
    assert dg.roads_versions("o/r", "t", ["europe-new", "europe-old", "europe-gone"]) == {"europe-new": 2, "europe-old": 1}


def test_workflow_builds_and_publishes_road_files():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github/workflows/expand_world_map.yml").read_text(encoding="utf-8"))
    for i in range(3):
        assert wf["jobs"][f"roads-{i}"]["uses"] == "./.github/workflows/build_roads_regions.yml"
    assert {"roads-0", "roads-1", "roads-2"} <= set(wf["jobs"]["publish-index"]["needs"])
    text = (ROOT / ".github/workflows/build_roads_regions.yml").read_text(encoding="utf-8")
    assert "build_road_graph.py" in text and "--download-only" in text and "openalbedo-roads-" in text
    plan = wf["jobs"]["plan"]["steps"][-1]["env"]
    assert "|| '100'" in plan["ROADS_BATCH"]                            # every region new within a week


def test_region_road_file_names_and_local_files(tmp_path, monkeypatch):
    assert world_map.roads_file_for("openalbedo-europe-malta") == "openalbedo-roads-europe-malta.bin"
    (tmp_path / "openalbedo-roads-europe-malta.bin").write_bytes(b"OAROADS1")
    monkeypatch.setattr(world_map, "LOCAL_TILES_DIR", tmp_path)
    m = world_map.with_public_fields({"regions": [
        {"id": "openalbedo-europe-malta", "bounds": [0, 0, 1, 1]},
        {"id": "openalbedo-europe-andorra", "bounds": [0, 0, 1, 1]},
    ]})
    r = {x["id"]: x for x in m["regions"]}
    assert r["openalbedo-europe-malta"]["roads_url"] == "/tiles/openalbedo-roads-europe-malta.bin"
    assert "roads_url" not in r["openalbedo-europe-andorra"]


def test_road_files_are_served_by_byte_range(tmp_path, monkeypatch, roads_file):
    from fastapi.testclient import TestClient
    app_module = importlib.import_module("openalbedo.api.app")
    (tmp_path / "secret.bin").write_bytes(b"x")
    monkeypatch.setattr(app_module, "SOVEREIGN_TILES_DIR", tmp_path)
    client = TestClient(app_module.app)
    res = client.get(f"/tiles/{roads_file.stem}.bin", headers={"Range": "bytes=0-7"})
    assert res.status_code == 206 and res.content == b"OAROADS1"
    assert res.headers["access-control-allow-origin"] == "*"
    assert client.get("/tiles/secret.bin").status_code == 404


def test_maps_page_offers_directions():
    html = (ROOT / "openalbedo/web/templates/public/maps.html").read_text(encoding="utf-8")
    assert "openalbedo-routing.js" in html and "data-mp-dir-to" in html and 'data-mp-mode="foot"' in html
    assert "data-mp-dir-say" in html
    js = (ROOT / "openalbedo/web/static/js/maps.js").read_text(encoding="utf-8")
    assert "r.instructions" in js and "speechSynthesis" in js


# ------------------------------------------------------------------ 3D and offline

def test_buildings_stand_up_from_zoom_16():
    layers = {l["id"]: l for l in world_map.style_layers("src", "light", "src-b")}
    flat, tall = layers["src-building"], layers["src-building-3d"]
    assert flat["type"] == "fill" and flat["maxzoom"] == 16
    assert tall["type"] == "fill-extrusion" and tall["minzoom"] == 16
    assert tall["source"] == "src-b" and tall["source-layer"] == "buildings"
    height = json.dumps(tall["paint"]["fill-extrusion-height"])
    assert '"height"' in height and '"num_floors"' in height and '"render_height"' in height
    assert layers["src-building"]["source"] == "src-b"
    plain = {l["id"]: l for l in world_map.style_layers("src", "dark")}
    assert plain["src-building-3d"]["source"] == "src" and plain["src-building-3d"]["source-layer"] == "building"


def test_the_offline_helper_is_served_for_the_maps_page():
    from fastapi.testclient import TestClient
    app_module = importlib.import_module("openalbedo.api.app")
    res = TestClient(app_module.app).get("/maps-sw.js")
    assert res.status_code == 200 and "javascript" in res.headers["content-type"]
    assert "openalbedo-map-v1" in res.text and "206" in res.text
    js = (ROOT / "openalbedo/web/static/js/maps.js").read_text(encoding="utf-8")
    assert 'register("/maps-sw.js", { scope: "/maps" })' in js and "getZxy" in js
    html = (ROOT / "openalbedo/web/templates/public/maps.html").read_text(encoding="utf-8")
    assert "data-mp-3d" in html and "data-mp-save" in html
