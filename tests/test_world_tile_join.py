"""Where two region files meet, the map script joins their squares into one, layer by layer."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parents[1] / "openalbedo" / "web" / "static" / "js" / "openalbedo-maps.js"
NODE = shutil.which("node")


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _field(f, payload):
    return _varint(f * 8 + 2) + _varint(len(payload)) + payload


def _value(s):
    return _field(1, s.encode())   # string_value


def _layer(name, features):
    """features: list of (properties dict, x, y) points."""
    keys, values, feats = [], [], b""
    for props, x, y in features:
        tags = b""
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in values:
                values.append(v)
            tags += _varint(keys.index(k)) + _varint(values.index(v))
        zig = lambda n: (n << 1) ^ (n >> 31)
        geom = _varint(9) + _varint(zig(x)) + _varint(zig(y))   # MoveTo, 1 point
        feats += _field(2, _varint(3 * 8 + 0) + _varint(1) + _field(2, tags) + _field(4, geom))
    body = _varint(15 * 8) + _varint(2) + _field(1, name.encode()) + feats
    body += b"".join(_field(3, k.encode()) for k in keys) + b"".join(_field(4, _value(v)) for v in values)
    return _field(3, body + _varint(5 * 8) + _varint(4096))


def _read(buf, pos=0, end=None):
    end = len(buf) if end is None else end
    while pos < end:
        key, pos = _rv(buf, pos)
        f, t = key >> 3, key & 7
        if t == 2:
            n, pos = _rv(buf, pos)
            yield f, buf[pos:pos + n]
            pos += n
        else:
            v, pos = _rv(buf, pos)
            yield f, v


def _rv(buf, pos):
    v = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        v |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return v, pos


def _decode(tile):
    """{layer name: [(properties, x, y)]}"""
    out = {}
    for f, layer in _read(tile):
        assert f == 3
        name, keys, values, feats = None, [], [], []
        for lf, v in _read(layer):
            if lf == 1:
                name = v.decode()
            elif lf == 3:
                keys.append(v.decode())
            elif lf == 4:
                values.append(dict(_read(v))[1].decode())
            elif lf == 2:
                feats.append(dict((ff, fv) for ff, fv in _read(v)))
        assert name not in out, "a layer name twice in one square"
        rows = []
        for ft in feats:
            tags = [x for x in _iter_packed(ft[2])]
            props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags), 2)}
            g = list(_iter_packed(ft[4]))
            unzig = lambda n: (n >> 1) ^ -(n & 1)
            rows.append((props, unzig(g[1]), unzig(g[2])))
        out[name] = rows
    return out


def _iter_packed(b):
    pos = 0
    while pos < len(b):
        v, pos = _rv(b, pos)
        yield v


def _join(parts):
    script = (
        "const fs=require('fs');global.window=global;global.location={origin:'http://x'};"
        "global.document={currentScript:null};global.localStorage={getItem(){return null},setItem(){}};"
        f"eval(fs.readFileSync({json.dumps(str(SDK))},'utf8'));"
        "const parts=JSON.parse(fs.readFileSync(0,'utf8')).map(p=>({...p,data:Uint8Array.from(Buffer.from(p.data,'base64')),drop:p.drop?new Set(p.drop):null}));"
        "process.stdout.write(Buffer.from(OpenAlbedoMaps._joinTiles(parts)).toString('base64'));"
    )
    import base64
    payload = json.dumps([{**p, "data": base64.b64encode(p["data"]).decode()} for p in parts])
    r = subprocess.run([NODE, "-e", script], input=payload, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return _decode(base64.b64decode(r.stdout))


pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def test_layers_of_one_name_become_one_layer_with_every_feature():
    a = _layer("place", [({"name": "Kabul", "class": "city"}, 10, 20)]) + _layer("water", [({"class": "lake"}, 1, 1)])
    b = _layer("place", [({"class": "town", "name": "Jalalabad"}, 30, 40), ({"name": "Torkham", "class": "village"}, 50, 60)])
    tile = _join([{"data": a}, {"data": b}])
    assert sorted(tile) == ["place", "water"]
    assert sorted(tile["place"], key=lambda r: r[1]) == [
        ({"name": "Kabul", "class": "city"}, 10, 20),
        ({"class": "town", "name": "Jalalabad"}, 30, 40),
        ({"name": "Torkham", "class": "village"}, 50, 60),
    ]
    assert tile["water"] == [({"class": "lake"}, 1, 1)]


def test_buildings_file_takes_the_place_of_the_base_map_buildings():
    base = _layer("building", [({"render_height": "6"}, 5, 5)]) + _layer("place", [({"name": "Lagos"}, 1, 2)])
    overture = _layer("buildings", [({"height": "12"}, 7, 7)])
    tile = _join([{"data": base, "drop": ["building"]}, {"data": overture, "rename": {"buildings": "building"}}])
    assert tile["building"] == [({"height": "12"}, 7, 7)]
    assert tile["place"] == [({"name": "Lagos"}, 1, 2)]


def test_python_join_matches_and_leaves_out_the_ocean():
    """The world overview build joins squares the same way, and drops region oceans."""
    from openalbedo.engine.tile_join import join_tiles
    import importlib.util
    spec = importlib.util.spec_from_file_location("bwo", Path(__file__).resolve().parents[1] / "scripts" / "build_world_overview.py")
    bwo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bwo)
    base = _layer("water", [({"class": "ocean"}, 0, 0)]) + _layer("boundary", [({"admin_level": "2"}, 3, 3)])
    region = (_layer("water", [({"class": "ocean"}, 9, 9), ({"class": "lake"}, 4, 4)])
              + _layer("boundary", [({"admin_level": "2"}, 8, 8)])
              + _layer("place", [({"name": "Kabul"}, 1, 1)]))
    again = _layer("place", [({"name": "Kabul"}, 1, 1)])   # the same feature in an overlapping region
    low = _decode(join_tiles([(base, None), (region, bwo.keep_region_feature(3)), (again, bwo.keep_region_feature(3))]))
    assert sorted(low["water"], key=lambda r: r[1]) == [({"class": "ocean"}, 0, 0), ({"class": "lake"}, 4, 4)]
    assert low["boundary"] == [({"admin_level": "2"}, 3, 3)]      # Natural Earth only, below zoom 5
    assert low["place"] == [({"name": "Kabul"}, 1, 1)]           # once
    high = _decode(join_tiles([(base, None), (region, bwo.keep_region_feature(7))]))
    assert len(high["boundary"]) == 2
