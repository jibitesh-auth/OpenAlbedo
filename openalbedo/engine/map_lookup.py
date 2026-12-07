"""Answers about a point on OpenAlbedo Maps: where it is, what is near it, and a short code for it.

    where(lat, lon)      road, landmark, area, town, state and country, in one line of text
    nearby(lat, lon)     hospitals, police, fuel and other places, closest first
    encode / decode      Plus Codes, the open location code (https://plus.codes, Apache 2.0)

Everything comes from our own open data, so it costs nothing and needs no outside service:

    roads       read from the region's map file on Hugging Face (one tile, by HTTP range request)
    landmarks   Overture places (openalbedo.ingestion.places_index)
    towns       GeoNames (openalbedo.ingestion.geonames)

An app reporting a road accident can send a GPS point and get back "NH16, near Rasulgarh Square,
Bhubaneswar, Odisha, India" and a code like "7MJC+QX Bhubaneswar" that can be sent by SMS.
"""

from __future__ import annotations

import gzip
import logging
import math
import re
import struct
import threading
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ Plus Codes

_ALPHABET = "23456789CFGHJMPQRVWX"
_SEP_AT = 8
_PAIR_RES = [20.0, 1.0, 0.05, 0.0025, 0.000125]  # degrees per digit, pair by pair
_GRID = 8000  # 1 / 0.000125: a 10-digit code is a cell about 14 m across


def encode(lat: float, lon: float) -> str:
    """A 10-digit Plus Code, for example 7MJC9QX2+QX."""
    lat = min(max(lat, -90.0), 90.0)
    lon = ((lon + 180.0) % 360.0) - 180.0
    lat_i = min(int(math.floor((lat + 90.0) * _GRID + 1e-9)), 180 * _GRID - 1)
    lon_i = int(math.floor((lon + 180.0) * _GRID + 1e-9)) % (360 * _GRID)
    digits = []
    for _ in range(5):
        digits.append(_ALPHABET[lon_i % 20])
        digits.append(_ALPHABET[lat_i % 20])
        lat_i //= 20
        lon_i //= 20
    code = "".join(reversed(digits))
    return code[:_SEP_AT] + "+" + code[_SEP_AT:]


def is_full(code: str) -> bool:
    c = code.strip().upper()
    return (c.find("+") == _SEP_AT and len(c) >= 9 and c[0] in _ALPHABET[:9] and c[1] in _ALPHABET[:18]
            and all(ch in _ALPHABET + "0" for ch in c.replace("+", "")))


def is_short(code: str) -> bool:
    c = code.strip().upper()
    i = c.find("+")
    return 0 < i < _SEP_AT and i % 2 == 0 and len(c) - i - 1 >= 2 and all(ch in _ALPHABET for ch in c.replace("+", ""))


def decode(code: str) -> Dict[str, float]:
    """The cell a full code names: its south-west corner, size and centre."""
    c = code.strip().upper()
    if not is_full(c):
        raise ValueError(f"not a full Plus Code: {code!r}")
    digits = c.replace("+", "").split("0", 1)[0][:10]
    if len(digits) % 2:
        raise ValueError(f"not a full Plus Code: {code!r}")
    lat = lon = 0.0
    res = _PAIR_RES[0]
    for i in range(0, len(digits), 2):
        res = _PAIR_RES[i // 2]
        lat += _ALPHABET.index(digits[i]) * res
        lon += _ALPHABET.index(digits[i + 1]) * res
    lat -= 90.0
    lon -= 180.0
    return {"south": lat, "west": lon, "size": res, "lat": round(lat + res / 2, 7), "lon": round(lon + res / 2, 7)}


def recover(short: str, ref_lat: float, ref_lon: float) -> str:
    """The full code nearest a reference point for a short one ("9QX2+QX" near Bhubaneswar)."""
    s = short.strip().upper()
    if is_full(s):
        return s
    if not is_short(s):
        raise ValueError(f"not a Plus Code: {short!r}")
    missing = _SEP_AT - s.index("+")
    res = 20.0 ** (2 - missing / 2)
    area = decode(encode(ref_lat, ref_lon)[:missing] + s)
    lat, lon = area["lat"], area["lon"]
    if ref_lat + res / 2 < lat and lat - res >= -90:
        lat -= res
    elif ref_lat - res / 2 > lat and lat + res <= 90:
        lat += res
    if ref_lon + res / 2 < lon:
        lon -= res
    elif ref_lon - res / 2 > lon:
        lon += res
    return encode(lat, lon)


def shorten(code: str, ref_lat: float, ref_lon: float) -> str:
    """Drops the first four digits when the reference place is close enough to recover them."""
    area = decode(code)
    if max(abs(area["lat"] - ref_lat), abs(area["lon"] - ref_lon)) < 0.3:  # well inside the 1-degree cell
        return code[4:]
    return code


# ------------------------------------------------------------------ PMTiles and vector tiles

def tile_id(z: int, x: int, y: int) -> int:
    """PMTiles v3 tile id (a Hilbert curve per zoom)."""
    acc = ((1 << (2 * z)) - 1) // 3
    d = 0
    s = 1 << (z - 1) if z > 0 else 0
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x = s - 1 - x
                y = s - 1 - y
            x, y = y, x
        s >>= 1
    return acc + d


def _varint(buf: bytes, pos: int) -> Tuple[int, int]:
    result = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def _directory(buf: bytes) -> List[Tuple[int, int, int, int]]:
    """Entries (tile_id, offset, length, run_length) of a decompressed PMTiles directory."""
    n, pos = _varint(buf, 0)
    ids, runs, lengths, offsets = [], [], [], []
    last = 0
    for _ in range(n):
        v, pos = _varint(buf, pos)
        last += v
        ids.append(last)
    for _ in range(n):
        v, pos = _varint(buf, pos)
        runs.append(v)
    for _ in range(n):
        v, pos = _varint(buf, pos)
        lengths.append(v)
    for i in range(n):
        v, pos = _varint(buf, pos)
        offsets.append(offsets[i - 1] + lengths[i - 1] if v == 0 and i > 0 else v - 1)
    return list(zip(ids, offsets, lengths, runs))


def _find(entries: Sequence[Tuple[int, int, int, int]], tid: int) -> Optional[Tuple[int, int, int, int]]:
    lo, hi = 0, len(entries) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if entries[mid][0] < tid:
            lo = mid + 1
        elif entries[mid][0] > tid:
            hi = mid - 1
        else:
            return entries[mid]
    if hi >= 0:
        e = entries[hi]
        if e[3] == 0 or tid - e[0] < e[3]:
            return e  # a leaf directory, or a run of identical tiles
    return None


def _inflate(data: bytes, compression: int) -> bytes:
    if compression == 2:
        return gzip.decompress(data)
    if compression in (0, 1):
        return data
    raise ValueError(f"PMTiles compression {compression} is not supported")


class _LRU(OrderedDict):
    def __init__(self, size: int):
        super().__init__()
        self.size = size
        self.lock = threading.Lock()

    def get_or(self, key, make):
        with self.lock:
            if key in self:
                self.move_to_end(key)
                return self[key]
        value = make()
        with self.lock:
            self[key] = value
            while len(self) > self.size:
                self.popitem(last=False)
        return value


class PMTilesReader:
    """Reads single tiles from remote .pmtiles files with HTTP range requests, keeping directories cached."""

    def __init__(self, session: Optional[requests.Session] = None, timeout: float = 10.0):
        self.session = session or requests.Session()
        self.timeout = timeout
        self._cache = _LRU(512)

    def _range(self, url: str, offset: int, length: int) -> bytes:
        r = self.session.get(url, headers={"Range": f"bytes={offset}-{offset + length - 1}"}, timeout=self.timeout)
        if r.status_code not in (200, 206):
            raise IOError(f"{url}: HTTP {r.status_code}")
        data = r.content
        return data[offset:offset + length] if r.status_code == 200 else data[:length]

    def _header(self, url: str) -> Dict[str, Any]:
        def make():
            raw = self._range(url, 0, 16384)  # the header and, usually, the root directory
            if raw[:7] != b"PMTiles" or raw[7] != 3:
                raise IOError(f"{url} is not a PMTiles v3 file")
            v = struct.unpack_from("<QQQQQQQQ", raw, 8)
            h = {"root": (v[0], v[1]), "leaves": v[4], "data": v[6], "internal": raw[97], "tile": raw[98], "maxzoom": raw[101]}
            root = raw[v[0]:v[0] + v[1]] if v[0] + v[1] <= len(raw) else self._range(url, v[0], v[1])
            h["root_dir"] = _directory(_inflate(root, h["internal"]))
            return h
        return self._cache.get_or(("h", url), make)

    def tile(self, url: str, z: int, x: int, y: int) -> Optional[bytes]:
        """The decompressed tile, or None where the file has none."""
        h = self._header(url)
        tid = tile_id(z, x, y)
        entries = h["root_dir"]
        for _ in range(4):  # root, then at most a few levels of leaf directories
            e = _find(entries, tid)
            if e is None:
                return None
            _, offset, length, run = e
            if run > 0:
                key = ("t", url, offset)
                raw = self._cache.get_or(key, lambda: self._range(url, h["data"] + offset, length))
                return _inflate(raw, h["tile"])
            key = ("d", url, offset)
            entries = self._cache.get_or(key, lambda: _directory(_inflate(self._range(url, h["leaves"] + offset, length), h["internal"])))
        return None


def _fields(buf: bytes) -> Iterable[Tuple[int, int, Any]]:
    """(field number, wire type, value) of one protobuf message."""
    pos, end = 0, len(buf)
    while pos < end:
        key, pos = _varint(buf, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            v, pos = _varint(buf, pos)
        elif wire == 1:
            v = buf[pos:pos + 8]
            pos += 8
        elif wire == 2:
            n, pos = _varint(buf, pos)
            v = buf[pos:pos + n]
            pos += n
        elif wire == 5:
            v = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"protobuf wire type {wire}")
        yield field, wire, v


def _packed(buf: bytes) -> List[int]:
    out, pos = [], 0
    while pos < len(buf):
        v, pos = _varint(buf, pos)
        out.append(v)
    return out


def _value(buf: bytes) -> Any:
    for field, _, v in _fields(buf):
        if field == 1:
            return v.decode("utf-8", "replace")
        if field == 2:
            return struct.unpack("<f", v)[0]
        if field == 3:
            return struct.unpack("<d", v)[0]
        if field in (4, 5):
            return v
        if field == 6:
            return (v >> 1) ^ -(v & 1)
        if field == 7:
            return bool(v)
    return None


def _lines(geometry: List[int]) -> List[List[Tuple[int, int]]]:
    """Decodes a line or polygon geometry into lists of points (tile units)."""
    out: List[List[Tuple[int, int]]] = []
    x = y = i = 0
    while i < len(geometry):
        cmd, count = geometry[i] & 7, geometry[i] >> 3
        i += 1
        if cmd == 7:  # close path
            if out and out[-1]:
                out[-1].append(out[-1][0])
            continue
        for _ in range(count):
            dx, dy = geometry[i], geometry[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1:
                out.append([(x, y)])
            elif out:
                out[-1].append((x, y))
    return out


def decode_layers(tile: bytes, wanted: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """{layer name: {"extent", "features": [(properties, geometry type, [lines])]}} for the wanted layers."""
    out: Dict[str, Dict[str, Any]] = {}
    for field, _, layer in _fields(tile):
        if field != 3:
            continue
        name, extent, keys, values, feats = "", 4096, [], [], []
        for f, _, v in _fields(layer):
            if f == 1:
                name = v.decode("utf-8", "replace")
            elif f == 2:
                feats.append(v)
            elif f == 3:
                keys.append(v.decode("utf-8", "replace"))
            elif f == 4:
                values.append(_value(v))
            elif f == 5:
                extent = v
        if name not in wanted:
            continue
        features = []
        for raw in feats:
            tags: List[int] = []
            gtype, geom = 0, []
            for f, wire, v in _fields(raw):
                if f == 2:
                    tags = _packed(v) if wire == 2 else [v]
                elif f == 3:
                    gtype = v
                elif f == 4:
                    geom = _packed(v)
            props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags) - 1, 2)
                     if tags[i] < len(keys) and tags[i + 1] < len(values)}
            features.append((props, gtype, _lines(geom) if gtype in (2, 3) else []))
        out[name] = {"extent": extent, "features": features}
    return out


def _segment_distance(px: float, py: float, a: Tuple[float, float], b: Tuple[float, float]) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


# ------------------------------------------------------------------ roads

ROAD_ZOOM = 14
_reader = PMTilesReader()


def _world(lat: float, lon: float, z: int) -> Tuple[float, float]:
    n = 1 << z
    lat = max(min(lat, 85.0511), -85.0511)
    return (lon + 180.0) / 360.0 * n, (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n


# Lines in the transportation layers that are not roads people stand on.
NOT_ROADS = {"rail", "transit", "ferry", "aerialway", "cable_car", "gondola", "busway"}


def nearest_road(url: str, lat: float, lon: float, radius_m: float = 200.0, reader: Optional[PMTilesReader] = None,
                 zoom: int = ROAD_ZOOM) -> Optional[Dict[str, Any]]:
    """The nearest road to a point in one map file: named roads first, then any road within 60 m."""
    reader = reader or _reader
    wx, wy = _world(lat, lon, zoom)
    tile_m = 40075016.686 * math.cos(math.radians(lat)) / (1 << zoom)
    pad = radius_m / tile_m
    best_named: Optional[Tuple[float, Dict[str, Any]]] = None
    best_any: Optional[Tuple[float, Dict[str, Any]]] = None
    for tx in range(int(wx - pad), int(wx + pad) + 1):
        for ty in range(int(wy - pad), int(wy + pad) + 1):
            try:
                data = reader.tile(url, zoom, tx, ty)
            except (IOError, OSError, ValueError, requests.RequestException) as exc:
                logger.warning("Map tile %s/%s/%s not read: %s", zoom, tx, ty, exc)
                continue
            if not data:
                continue
            layers = decode_layers(data, ("transportation_name", "transportation"))
            for lname, layer in layers.items():
                ext = layer["extent"]
                px, py = (wx - tx) * ext, (wy - ty) * ext
                unit_m = tile_m / ext
                for props, gtype, lines in layer["features"]:
                    if gtype != 2 or props.get("class") in NOT_ROADS:
                        continue
                    d = min((_segment_distance(px, py, a, b) for line in lines for a, b in zip(line, line[1:])), default=math.inf)
                    d *= unit_m
                    if d > radius_m:
                        continue
                    name = props.get("name:en") or props.get("name_en") or props.get("name")
                    road = {"name": name or None, "ref": props.get("ref") or None, "class": props.get("class"),
                            "distance_m": round(d)}
                    if lname == "transportation_name" and (name or road["ref"]):
                        if best_named is None or d < best_named[0]:
                            best_named = (d, road)
                    elif lname == "transportation" and d <= 60 and (best_any is None or d < best_any[0]):
                        best_any = (d, road)
    if best_named:
        return best_named[1]
    return best_any[1] if best_any else None


def road_label(road: Optional[Dict[str, Any]]) -> Optional[str]:
    if not road:
        return None
    name, ref = road.get("name"), road.get("ref")
    if name and ref and ref not in name:
        return f"{name} ({ref})"
    if name or ref:
        return name or ref
    cls = str(road.get("class") or "").replace("_", " ")
    return f"unnamed {cls} road".replace("  ", " ") if cls else None


# ------------------------------------------------------------------ nearby places

NEARBY_KINDS: Dict[str, Tuple[str, ...]] = {
    "hospital": ("hospital", "specialty_hospital", "emergency_or_urgent_care_facility", "emergency_department"),
    "clinic": ("health_care", "medical_service", "primary_care_or_general_clinic", "walk_in_clinic", "pediatric_clinic",
               "specialized_health_care", "specialized_medical_facility"),
    "police": ("police_station",),
    "fire": ("fire_station",),
    "fuel": ("gas_station", "fueling_station"),
    "ev_charging": ("ev_charging_station",),
    "pharmacy": ("pharmacy_and_drug_store",),
    "atm": ("atm",),
    "bank": ("bank_or_credit_union",),
    "hotel": ("hotel",),
    "train_station": ("train_station",),
    "bus_station": ("bus_station",),
    "school": ("school", "elementary_school", "high_school", "middle_school", "preschool"),
    "college": ("college_university",),
    "toilet": ("public_toilet",),
}


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371008.8 * 2 * math.asin(math.sqrt(min(1.0, a)))


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    """Compass direction from the first point to the second: N, NE, E..."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    deg = math.degrees(math.atan2(math.sin(dl) * math.cos(p2), math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)))
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int(((deg + 360) % 360 + 22.5) // 45) % 8]


def _contact(phone: Optional[str], website: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """A phone number of digits, spaces and + ( ) - only, and an http(s) web address; anything else is dropped."""
    phone = phone.strip() if isinstance(phone, str) else None
    if not phone or not re.fullmatch(r"\+?[0-9 ()\-]{5,24}", phone):
        phone = None
    website = website.strip() if isinstance(website, str) else None
    if not website or not re.match(r"^https?://[^\s<>\"']+$", website, re.I):
        website = None
    return phone, website


def nearby(places, lat: float, lon: float, kind: Optional[str] = None, radius_km: float = 5.0, limit: int = 10,
           min_confidence: float = 0.5) -> List[Dict[str, Any]]:
    """Places of one kind (NEARBY_KINDS) or of any kind around a point, closest first."""
    cats = NEARBY_KINDS[kind] if kind else None
    rows = places.near(lat, lon, radius_km, cats, min_confidence)
    out = []
    for name, cat, addr, plat, plon, conf, *contact in rows:
        d = distance_m(lat, lon, plat, plon)
        if d <= radius_km * 1000:
            phone, website = _contact(*(list(contact) + [None, None])[:2])
            out.append({"name": name, "category": cat, "address": addr or None, "lat": plat, "lon": plon,
                        "distance_m": round(d), "direction": bearing(lat, lon, plat, plon), "plus_code": encode(plat, plon),
                        "phone": phone or None, "website": website or None})
    out.sort(key=lambda p: p["distance_m"])
    return out[:limit]


# ------------------------------------------------------------------ where

def where(lat: float, lon: float, places=None, gazetteer=None, map_url: Optional[str] = None,
          reader: Optional[PMTilesReader] = None) -> Dict[str, Any]:
    """Everything we know about a point, and one line of text to read out or send."""
    code = encode(lat, lon)
    road = None
    if map_url:
        try:
            road = nearest_road(map_url, lat, lon, reader=reader)
        except Exception as exc:  # the rest of the answer still stands
            logger.warning("Road lookup failed: %s", exc)
    landmark = None
    if places is not None:
        near = nearby(places, lat, lon, None, radius_km=0.3, limit=1, min_confidence=0.6)
        if near:
            landmark = {k: near[0][k] for k in ("name", "category", "distance_m", "direction")}
    area = gazetteer.locate(lat, lon) if gazetteer is not None else {}

    town = area.get("city") or area.get("locality")
    short = None
    if town:
        try:
            short = f"{shorten(code, town['lat'], town['lon'])} {town['name']}"
        except ValueError:
            short = None
    parts: List[str] = []
    for p in (road_label(road),
              f"near {landmark['name']}" if landmark else None,
              (area.get("locality") or {}).get("name"),
              (area.get("city") or {}).get("name"),
              area.get("district"), area.get("state"), area.get("country")):
        if p and p not in parts:
            parts.append(p)
    return {
        "lat": lat, "lon": lon,
        "text": ", ".join(parts) or code,
        "plus_code": code,
        "short_code": short,
        "road": road,
        "landmark": landmark,
        "locality": (area.get("locality") or {}).get("name"),
        "city": (area.get("city") or {}).get("name"),
        "district": area.get("district"),
        "state": area.get("state"),
        "country": area.get("country"),
        "country_code": area.get("country_code"),
        "credit": "OpenAlbedo Maps · © OpenStreetMap contributors · Overture Maps Foundation · GeoNames",
    }
