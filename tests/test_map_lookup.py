"""Where is this, what is near it, and its Plus Code: map_lookup, its data hooks and the API."""
import gzip
import sys
from pathlib import Path
import struct

import pytest
from fastapi.testclient import TestClient

from openalbedo.engine import map_lookup as ml
from openalbedo.ingestion import places_index
from openalbedo.ingestion.geonames import GeoNamesStore


# ------------------------------------------------------------------ Plus Codes

def test_plus_code_matches_the_published_example():
    assert ml.encode(47.365590, 8.524997) == "8FVC9G8F+6X"  # the example in the Open Location Code docs
    cell = ml.decode("8FVC9G8F+6X")
    assert abs(cell["lat"] - 47.365590) < 0.000125 and abs(cell["lon"] - 8.524997) < 0.000125


def test_plus_codes_round_trip_everywhere():
    for lat, lon in [(20.2961, 85.8245), (-33.8688, 151.2093), (64.1466, -21.9426), (0.0, 0.0), (-89.9, -179.99), (89.99, 179.99)]:
        cell = ml.decode(ml.encode(lat, lon))
        assert cell["south"] <= lat < cell["south"] + cell["size"] + 1e-9
        assert cell["west"] <= lon < cell["west"] + cell["size"] + 1e-9
    assert ml.encode(90, 0).startswith("C")  # the north pole stays inside the grid
    assert ml.encode(10, 190) == ml.encode(10, -170)


def test_short_codes_recover_near_a_town():
    full = ml.encode(20.2961, 85.8245)
    short = ml.shorten(full, 20.27241, 85.83385)  # Bhubaneswar
    assert short == full[4:] and ml.is_short(short)
    assert ml.recover(short, 20.27241, 85.83385) == full
    assert ml.recover("9G8F+6X", 47.4, 8.6) == "8FVC9G8F+6X"
    assert ml.shorten(full, 28.6, 77.2) == full  # Delhi is too far to drop digits
    # Across a cell edge: the nearest match wins, not the one in the reference's own cell.
    edge = ml.encode(20.999, 85.5)
    assert ml.recover(ml.shorten(edge, 21.05, 85.5), 21.05, 85.5) == edge


def test_not_plus_codes():
    for bad in ("hello", "8FVC9G8F", "+6X", "AB12+34", "Bhubaneswar"):
        assert not ml.is_full(bad) and not ml.is_short(bad)
    with pytest.raises(ValueError):
        ml.decode("Bhubaneswar")
    with pytest.raises(ValueError):
        ml.recover("Bhubaneswar", 20, 85)


# ------------------------------------------------------------------ PMTiles and vector tiles

def test_tile_ids_follow_the_pmtiles_spec():
    assert ml.tile_id(0, 0, 0) == 0
    assert [ml.tile_id(1, x, y) for x, y in [(0, 0), (0, 1), (1, 1), (1, 0)]] == [1, 2, 3, 4]
    assert ml.tile_id(2, 0, 0) == 5


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _field(num, wire, payload):
    key = _varint((num << 3) | wire)
    if wire == 0:
        return key + _varint(payload)
    return key + _varint(len(payload)) + payload


def _zz(v):
    return (v << 1) ^ (v >> 31)


def _line_layer(name, roads, extent=4096):
    """A vector tile layer of line features: roads = [(properties, [(x, y), ...])]."""
    keys, values, feats = [], [], b""
    for props, pts in roads:
        tags = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in values:
                values.append(v)
            tags += [keys.index(k), values.index(v)]
        geom = [(1 | (1 << 3)), _zz(pts[0][0]), _zz(pts[0][1]), (2 | ((len(pts) - 1) << 3))]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            geom += [_zz(x1 - x0), _zz(y1 - y0)]
        feats += _field(2, 2, _field(2, 2, b"".join(_varint(t) for t in tags)) + _field(3, 0, 2)
                        + _field(4, 2, b"".join(_varint(g) for g in geom)))
    body = _field(15, 0, 2) + _field(1, 2, name.encode()) + feats
    body += b"".join(_field(3, 2, k.encode()) for k in keys)
    body += b"".join(_field(4, 2, _field(1, 2, v.encode())) for v in values)
    return _field(3, 2, body + _field(5, 0, extent))


def _pmtiles(tiles):
    """A PMTiles v3 file in memory: tiles = {(z, x, y): raw tile bytes}, gzip throughout."""
    entries = sorted((ml.tile_id(*k), gzip.compress(v)) for k, v in tiles.items())
    data, offs = b"", []
    for _, blob in entries:
        offs.append(len(data))
        data += blob
    d = _varint(len(entries))
    last = 0
    for tid, _ in entries:
        d += _varint(tid - last)
        last = tid
    d += b"".join(_varint(1) for _ in entries)
    d += b"".join(_varint(len(b)) for _, b in entries)
    d += b"".join(_varint(o + 1) for o in offs)
    root = gzip.compress(d)
    head = bytearray(127)
    head[:7] = b"PMTiles"
    head[7] = 3
    struct.pack_into("<QQQQQQQQ", head, 8, 127, len(root), 127 + len(root), 0, 127 + len(root), 0, 127 + len(root), len(data))
    head[97], head[98], head[99], head[101] = 2, 2, 1, 14
    return bytes(head) + root + data


class _Bytes:
    """A requests.Session stand-in that serves one file by byte range."""

    def __init__(self, blob):
        self.blob, self.calls = blob, 0

    def get(self, url, headers=None, timeout=None):
        self.calls += 1
        a, b = headers["Range"][6:].split("-")
        chunk = self.blob[int(a):int(b) + 1]
        return type("R", (), {"status_code": 206, "content": chunk})()


def _road_file(lat, lon):
    wx, wy = ml._world(lat, lon, 14)
    tx, ty = int(wx), int(wy)
    px, py = int((wx - tx) * 4096), int((wy - ty) * 4096)
    named = _line_layer("transportation_name", [({"name": "Janpath", "class": "secondary"}, [(px - 500, py + 40), (px + 500, py + 40)]),
                                                ({"name": "Howrah Chennai Line", "class": "rail"}, [(px - 500, py + 2), (px + 500, py + 2)]),
                                                ({"name": "Far Road", "class": "primary"}, [(px - 500, py + 1500), (px + 500, py + 1500)])])
    plain = _line_layer("transportation", [({"class": "service"}, [(px - 50, py + 5), (px + 50, py + 5)])])
    return _pmtiles({(14, tx, ty): named + plain})


def test_nearest_road_reads_the_map_file():
    lat, lon = 20.2867, 85.8436
    session = _Bytes(_road_file(lat, lon))
    reader = ml.PMTilesReader(session=session)
    road = ml.nearest_road("https://x/m.pmtiles", lat, lon, reader=reader)
    assert road["name"] == "Janpath" and road["class"] == "secondary" and 0 < road["distance_m"] < 40
    calls = session.calls
    ml.nearest_road("https://x/m.pmtiles", lat, lon, reader=reader)
    assert session.calls == calls  # header, directory and tile are cached
    assert ml.road_label(road) == "Janpath"
    assert ml.road_label({"name": None, "ref": "NH16", "class": "trunk"}) == "NH16"
    assert ml.road_label({"name": "Cuttack Road", "ref": "NH16"}) == "Cuttack Road (NH16)"
    assert ml.road_label({"name": None, "ref": None, "class": "service"}) == "unnamed service road"


def test_no_road_where_the_file_has_no_tile():
    reader = ml.PMTilesReader(session=_Bytes(_road_file(20.2867, 85.8436)))
    assert ml.nearest_road("https://x/m.pmtiles", -10.0, 30.0, reader=reader) is None


# ------------------------------------------------------------------ nearby and where

@pytest.fixture()
def places(tmp_path):
    conn = places_index.create(tmp_path / "places_test.db")
    places_index.add_rows(conn, [
        ("City Hospital", "hospital", "Janpath, Bhubaneswar", 20.2900, 85.8440, 0.9, "+91 674 230 0000", "https://cityhospital.example"),
        ("Far Hospital", "hospital", "", 20.4000, 85.9000, 0.9, "call us", "javascript:alert(1)"),
        ("Police Station", "police_station", "", 20.2870, 85.8450, 0.8),
        ("Tea Stall", "cafe", "", 20.2868, 85.8437, 0.7),
        ("Unsure Place", "cafe", "", 20.28675, 85.84365, 0.2),
    ])
    conn.execute("INSERT INTO meta VALUES ('bbox', '85,20,86,21')")
    conn.commit()
    conn.close()
    return places_index.PlacesIndex(tmp_path)


def test_new_places_files_have_a_location_index(tmp_path):
    conn = places_index.create(tmp_path / "places_x.db")
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"places_lat", "places_cat"} <= names


def test_old_places_files_get_the_index(tmp_path):
    import sqlite3
    p = tmp_path / "places_old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE places (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, category TEXT, address TEXT, lat REAL, lon REAL, confidence REAL)")
    c.commit()
    c.close()
    assert not places_index._has_location_index(p)
    places_index.add_location_index([p])
    assert places_index._has_location_index(p)


def test_nearby_finds_the_closest_of_a_kind(places):
    got = ml.nearby(places, 20.2867, 85.8436, "hospital", radius_km=5)
    assert [p["name"] for p in got] == ["City Hospital"]  # the far one is outside 5 km
    assert got[0]["direction"] == "N" and 300 < got[0]["distance_m"] < 400 and ml.is_full(got[0]["plus_code"])
    assert ml.nearby(places, 20.2867, 85.8436, "police", 1)[0]["name"] == "Police Station"
    every = [p["name"] for p in ml.nearby(places, 20.2867, 85.8436, None, 1)]
    assert every[0] == "Tea Stall" and "Unsure Place" not in every  # low-confidence places are left out


def test_bearing():
    assert ml.bearing(20, 85, 21, 85) == "N"
    assert ml.bearing(20, 85, 20, 84) == "W"
    assert ml.bearing(20, 85, 19, 86) == "SE"


@pytest.fixture()
def towns(tmp_path):
    g = GeoNamesStore(tmp_path / "g.db")
    with g._connect() as c:
        c.executemany("INSERT INTO geonames_places (geonameid, name, asciiname, lat, lon, feature_class, feature_code, country_code, admin1_code, population) VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (1, "Bhubaneswar", "Bhubaneswar", 20.27241, 85.83385, "P", "PPLA", "IN", "21", 885363),
            (2, "Saheed Nagar", "Saheed Nagar", 20.2900, 85.8450, "P", "PPLX", "IN", "21", 0),
            (3, "State of Odisha", "State of Odisha", 20.5, 84.4, "A", "ADM1", "IN", "21", 0),
            (4, "Cuttack", "Cuttack", 20.4625, 85.8830, "P", "PPL", "IN", "21", 606007),
        ])
        c.execute("INSERT INTO geonames_fts(geonames_fts) VALUES ('rebuild')")
        c.commit()
    return g


def test_locate_names_area_town_and_state(towns):
    got = towns.locate(20.2867, 85.8436)
    assert got["locality"]["name"] == "Saheed Nagar" and got["city"]["name"] == "Bhubaneswar"
    assert got["state"] == "Odisha" and got["country_code"] == "IN"
    assert towns.locate(-40, 10) == {}


def test_where_puts_it_all_in_one_line(places, towns):
    reader = ml.PMTilesReader(session=_Bytes(_road_file(20.2867, 85.8436)))
    w = ml.where(20.2867, 85.8436, places=places, gazetteer=towns, map_url="https://x/m.pmtiles", reader=reader)
    assert w["text"].startswith("Janpath, near Tea Stall, Saheed Nagar, Bhubaneswar, Odisha")
    assert w["short_code"].endswith(" Bhubaneswar") and ml.is_short(w["short_code"].split()[0])
    assert ml.recover(w["short_code"].split()[0], 20.27241, 85.83385) == w["plus_code"]
    bare = ml.where(-40.0, 10.0)
    assert bare["text"] == bare["plus_code"] and bare["road"] is None


# ------------------------------------------------------------------ API

@pytest.fixture()
def client(monkeypatch, places, towns):
    import importlib
    app_module = importlib.import_module("openalbedo.api.app")
    from openalbedo.engine import world_map
    monkeypatch.setattr(app_module, "get_places_index", lambda: places)
    monkeypatch.setattr(app_module, "get_geonames_store", lambda: towns)
    monkeypatch.setattr(world_map, "get_manifest", lambda refresh=False: {"regions": []})
    return TestClient(app_module.app, headers={"Origin": "http://testserver"})


def test_where_api(client):
    r = client.get("/api/v1/map/where?lat=20.2867&lon=85.8436")
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"
    body = r.json()
    assert "Bhubaneswar" in body["text"] and body["plus_code"] == ml.encode(20.2867, 85.8436)
    assert client.get("/api/v1/map/where?lat=95&lon=0").status_code == 422


def test_nearby_api(client):
    body = client.get("/api/v1/map/nearby?lat=20.2867&lon=85.8436&type=hospital&radius_km=5").json()
    assert [p["name"] for p in body["places"]] == ["City Hospital"] and "hospital" in body["kinds"]
    assert client.get("/api/v1/map/nearby?lat=20.2867&lon=85.8436&type=casino").status_code == 422
    assert client.get("/api/v1/map/nearby?lat=20.2867&lon=85.8436&radius_km=100").status_code == 422


def test_code_api_both_ways(client):
    code = client.get("/api/v1/map/code?lat=47.365590&lon=8.524997").json()["code"]
    assert code == "8FVC9G8F+6X"
    back = client.get(f"/api/v1/map/code?code={code.replace('+', '%2B')}").json()
    assert abs(back["lat"] - 47.36559) < 0.0002
    short = client.get("/api/v1/map/code?code=9G8F%2B6X&lat=47.4&lon=8.6").json()
    assert short["code"] == "8FVC9G8F+6X"
    assert client.get("/api/v1/map/code?code=9G8F%2B6X").status_code == 422


def test_search_understands_plus_codes(client):
    full = ml.encode(20.2867, 85.8436)
    body = client.get(f"/api/v1/map/search?q={full.replace('+', '%2B')}").json()
    assert body["places"][0]["name"] == full
    short = full[4:]
    body = client.get(f"/api/v1/map/search?q={short.replace('+', '%2B')}%20Bhubaneswar").json()
    assert body["places"][0]["name"] == full and abs(body["places"][0]["lat"] - 20.2867) < 0.001


def test_where_names_the_district_when_the_gazetteer_has_it(towns):
    with towns._connect() as c:
        c.execute("UPDATE geonames_places SET admin2_code = '362' WHERE geonameid IN (1, 2)")
        c.execute("INSERT INTO geonames_places (geonameid, name, asciiname, lat, lon, feature_class, feature_code, "
                  "country_code, admin1_code, admin2_code, population) VALUES (5, 'Khordha District', 'Khordha District', "
                  "20.18, 85.62, 'A', 'ADM2', 'IN', '21', '362', 0)")
        c.commit()
    assert towns.locate(20.2867, 85.8436)["district"] == "Khordha"
    w = ml.where(20.2867, 85.8436, gazetteer=towns)
    assert w["district"] == "Khordha" and "Bhubaneswar, Khordha, Odisha" in w["text"]


def test_an_old_gazetteer_gets_the_district_column(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE geonames_places (geonameid INTEGER PRIMARY KEY, name TEXT NOT NULL, asciiname TEXT NOT NULL, "
                  "alternatenames TEXT DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, feature_class TEXT DEFAULT '', "
                  "feature_code TEXT DEFAULT '', country_code TEXT DEFAULT '', admin1_code TEXT DEFAULT '', population INTEGER DEFAULT 0)")
        c.execute("INSERT INTO geonames_places VALUES (1, 'Puri', 'Puri', '', 19.81, 85.83, 'P', 'PPL', 'IN', '21', 200000)")
    g = GeoNamesStore(db)
    got = g.locate(19.81, 85.83)
    assert got["city"]["name"] == "Puri" and "district" not in got


def test_geonames_lines_keep_the_district_code(tmp_path):
    g = GeoNamesStore(tmp_path / "g.db")
    line = "	".join(["7", "Puri", "Puri", "", "19.81", "85.83", "P", "PPL", "IN", "", "21", "374", "", "", "200000",
                      "", "5", "Asia/Kolkata", "2024-01-01"])
    assert g.ingest_tsv_lines([line]) == 1
    with g._connect() as c:
        assert c.execute("SELECT admin2_code FROM geonames_places WHERE geonameid = 7").fetchone()[0] == "374"


def test_nearby_gives_phone_and_website_only_when_they_are_safe(places):
    got = {p["name"]: p for p in ml.nearby(places, 20.2867, 85.8436, "hospital", radius_km=20)}
    assert got["City Hospital"]["phone"] == "+91 674 230 0000"
    assert got["City Hospital"]["website"] == "https://cityhospital.example"
    assert got["Far Hospital"]["phone"] is None and got["Far Hospital"]["website"] is None


def test_places_files_without_phone_columns_still_work(tmp_path):
    import sqlite3
    p = tmp_path / "places_old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE places (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, category TEXT, address TEXT, lat REAL, lon REAL, confidence REAL)")
    c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT INTO places VALUES (1, 'Old Clinic', '', 'walk_in_clinic', '', 20.287, 85.844, 0.9)")
    c.commit(); c.close()
    got = ml.nearby(places_index.PlacesIndex(tmp_path), 20.2867, 85.8436, "clinic", radius_km=2)
    assert got[0]["name"] == "Old Clinic" and got[0]["phone"] is None


def test_overture_phone_and_website_go_into_the_places_file():
    sys_path = str(Path(__file__).resolve().parents[1] / "scripts")
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    import build_places_index as bpi
    assert bpi._first([None, " +91 99 ", "x"]) == "+91 99" and bpi._first(None) is None
