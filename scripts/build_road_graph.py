"""Build the road network of one map region, for directions in the browser.

    python scripts/build_road_graph.py --pbf data/sovereign_tiles/asia-india-eastern-zone-latest.osm.pbf \\
        --slug asia-india-eastern-zone

Writes data/sovereign_tiles/openalbedo-roads-<slug>.bin. Directions are worked out on the user's own
phone or browser from this file, so they cost nothing to serve, keep working offline once the area is
loaded, and no trip leaves the device.

The file is split into squares of 0.25 degrees (about 28 km). A route in a city needs only a few of
them, and the browser reads just those with HTTP range requests, the same way the map reads its tiles.
One file per region keeps the dataset to a few hundred files.

Layout (little-endian):

    b"OAROADS1"  u32 index length  index (JSON)  square, square, ...   (each square gzip-compressed)

The index lists every square: "ix_iy" -> [offset, length, first node id, node count], where ix and iy
are floor(lon / 0.25) and floor(lat / 0.25). Node ids run square by square, so the square holding any
node is found from the index alone. A square, once decompressed:

    u32 nodes n, u32 edges m, u32 shape points g, u32 names bytes
    i32 lat[n], i32 lon[n]                 micro-degrees
    u32 first_edge[n + 1]                  edges of node i are first_edge[i] .. first_edge[i + 1] - 1
    u32 to[m]                              node id (may be in another square)
    u32 length_dm[m]                       decimetres
    u32 name[m]                            index into names, 0xFFFFFFFF for none
    u32 first_point[m + 1]                 shape points of edge e, between its two ends
    i32 points[2 g]                        lat, lon pairs, micro-degrees
    u8 speed[m]                            km/h by car
    u8 modes[m]                            1 car, 2 bicycle, 4 on foot, in this direction;
                                           8 marks a roundabout (for "take the 2nd exit")
    u8 road_class[m]                       index into CLASSES
    names                                  JSON list of road names

Data: OpenStreetMap contributors, ODbL. Needs pyosmium and numpy.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import struct
import sys
import time
from array import array
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "sovereign_tiles"
MAGIC = b"OAROADS1"
CELL_DEG = 0.25
CAR, BIKE, FOOT = 1, 2, 4
ROUNDABOUT = 8      # not a mode: a flag in the same byte, so older routers simply ignore it
NO_NAME = 0xFFFFFFFF

CLASSES = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "service",
           "living_street", "road", "track", "path", "footway", "cycleway", "pedestrian", "steps", "bridleway"]
# Usual car speeds in km/h where a road has no speed limit. Set for Indian roads; real limits win.
CAR_SPEED = {"motorway": 80, "trunk": 60, "primary": 50, "secondary": 40, "tertiary": 35, "unclassified": 30,
             "residential": 25, "service": 15, "living_street": 10, "road": 25, "track": 15}
NO_ACCESS = {"no", "private", "agricultural", "forestry", "delivery", "military"}


def road_class(highway: str) -> Optional[str]:
    """'primary_link' -> 'primary'; None for things that are not ways people travel on."""
    base = highway[:-5] if highway.endswith("_link") else highway
    return base if base in CLASSES else None


def parse_speed(text: Optional[str]) -> Optional[int]:
    """'50', '50 km/h', '30 mph' -> km/h; None for anything else ('signals', 'none')."""
    if not text:
        return None
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?\s*$", text.split(";")[0])
    if not m:
        return None
    v = float(m.group(1)) * (1.609 if m.group(2) == "mph" else 1.0)
    return int(min(max(v, 5), 130))


def modes(tags: Dict[str, str], cls: str) -> Tuple[int, int]:
    """Who may use a way (car, bicycle, on foot), forwards and backwards along it."""
    access = tags.get("access", "")
    car = cls in CAR_SPEED and access not in NO_ACCESS
    if tags.get("motor_vehicle") in NO_ACCESS or tags.get("motorcar") in NO_ACCESS:
        car = False
    if tags.get("motor_vehicle") == "yes" or tags.get("motorcar") == "yes":
        car = cls in CAR_SPEED
    bike = cls not in ("motorway", "steps", "footway", "pedestrian") and access not in NO_ACCESS
    if tags.get("bicycle") in ("yes", "designated", "permissive"):
        bike = True
    elif tags.get("bicycle") in NO_ACCESS or tags.get("bicycle") == "use_sidepath":
        bike = False
    foot = cls not in ("motorway",) and access not in NO_ACCESS
    if tags.get("foot") in ("yes", "designated", "permissive"):
        foot = True
    elif tags.get("foot") in NO_ACCESS or tags.get("foot") == "use_sidepath":
        foot = False

    oneway = tags.get("oneway", "")
    if tags.get("junction") in ("roundabout", "circular") or cls == "motorway":
        oneway = oneway or "yes"
    fwd = back = 0
    fwd |= CAR if car else 0
    fwd |= BIKE if bike else 0
    fwd |= FOOT if foot else 0
    back = fwd
    if oneway in ("yes", "true", "1"):
        back &= ~CAR
        if tags.get("oneway:bicycle") != "no":
            back &= ~BIKE
    elif oneway == "-1":
        fwd &= ~CAR
        if tags.get("oneway:bicycle") != "no":
            fwd &= ~BIKE
    return fwd, back


def cell_key(lat: float, lon: float) -> str:
    return f"{math.floor(lon / CELL_DEG)}_{math.floor(lat / CELL_DEG)}"


class _Ways:
    """Every way people travel on, with node ids and positions, read in one pass."""

    def __init__(self):
        self.refs = array("q")
        self.lat = array("i")
        self.lon = array("i")
        self.way_start = array("q", [0])
        self.cls = array("B")
        self.fwd = array("B")
        self.back = array("B")
        self.speed = array("B")
        self.name = array("I")
        self.names: Dict[str, int] = {}

    def add(self, tags: Dict[str, str], nodes: List[Tuple[int, float, float]]) -> None:
        cls = road_class(tags.get("highway", ""))
        if cls is None or tags.get("area") == "yes" or len(nodes) < 2:
            return
        if tags.get("highway") == "construction" or tags.get("construction"):
            return
        fwd, back = modes(tags, cls)
        if not (fwd or back):
            return
        if tags.get("junction") in ("roundabout", "circular"):
            fwd |= ROUNDABOUT if fwd else 0
            back |= ROUNDABOUT if back else 0
        speed = parse_speed(tags.get("maxspeed")) or CAR_SPEED.get(cls, 10)
        name = tags.get("name:en") or tags.get("name") or ""
        ref = tags.get("ref") or ""
        label = f"{name} ({ref})" if name and ref and ref not in name else (name or ref)
        nid = NO_NAME
        if label:
            nid = self.names.setdefault(label, len(self.names))
        for ref_id, la, lo in nodes:
            self.refs.append(ref_id)
            self.lat.append(int(round(la * 1e6)))
            self.lon.append(int(round(lo * 1e6)))
        self.way_start.append(len(self.refs))
        self.cls.append(CLASSES.index(cls))
        self.fwd.append(fwd)
        self.back.append(back)
        self.speed.append(min(speed, 255))
        self.name.append(nid)


def read_pbf(path: Path, log=print) -> _Ways:
    import osmium

    ways = _Ways()

    class Handler(osmium.SimpleHandler):
        def way(self, w):
            if "highway" not in w.tags:
                return
            try:
                nodes = [(n.ref, n.lat, n.lon) for n in w.nodes]
            except osmium.InvalidLocationError:
                nodes = [(n.ref, n.lat, n.lon) for n in w.nodes if n.location.valid()]
            ways.add({t.k: t.v for t in w.tags}, nodes)

    started = time.time()
    Handler().apply_file(str(path), locations=True, idx="flex_mem")
    log(f"read {len(ways.way_start) - 1:,} ways, {len(ways.refs):,} way nodes in {time.time() - started:.0f}s")
    return ways


def _haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 6371008.8 * 2 * np.arcsin(np.sqrt(np.minimum(1.0, a)))


def build_graph(ways: _Ways, log=print) -> Dict[str, object]:
    """Junctions become nodes; the stretches of way between them become edges, both directions."""
    refs = np.frombuffer(ways.refs, dtype=np.int64)
    lat = np.frombuffer(ways.lat, dtype=np.int32)
    lon = np.frombuffer(ways.lon, dtype=np.int32)
    starts = np.frombuffer(ways.way_start, dtype=np.int64)
    if len(refs) == 0:
        raise SystemExit("No roads in this file.")

    uniq, inverse, counts = np.unique(refs, return_inverse=True, return_counts=True)
    is_node = counts[inverse] > 1                 # shared by two ways, or used twice by one
    is_node[starts[:-1]] = True                   # way ends
    is_node[starts[1:] - 1] = True

    # Number the junctions square by square, so a square's nodes have consecutive ids.
    pos = np.nonzero(is_node)[0]
    node_ref, first_pos = np.unique(refs[pos], return_index=True)
    node_pos = pos[first_pos]
    n_lat, n_lon = lat[node_pos], lon[node_pos]
    ix = np.floor(n_lon / 1e6 / CELL_DEG).astype(np.int64)
    iy = np.floor(n_lat / 1e6 / CELL_DEG).astype(np.int64)
    order = np.lexsort((n_lat, iy, ix))
    node_ref, n_lat, n_lon, ix, iy = node_ref[order], n_lat[order], n_lon[order], ix[order], iy[order]
    node_id_of_ref = dict(zip(node_ref.tolist(), range(len(node_ref))))
    log(f"{len(node_ref):,} junctions")

    seg = np.zeros(len(refs), dtype=np.float64)   # metres from the previous point of the same way
    seg[1:] = _haversine_m(lat[:-1] / 1e6, lon[:-1] / 1e6, lat[1:] / 1e6, lon[1:] / 1e6)
    seg[starts[:-1]] = 0.0
    cum = np.cumsum(seg)

    e_from, e_to, e_len, e_speed, e_modes, e_cls, e_name, e_pts = [], [], [], [], [], [], [], []
    is_node_l = is_node
    for w in range(len(starts) - 1):
        a, b = int(starts[w]), int(starts[w + 1])
        stops = np.nonzero(is_node_l[a:b])[0] + a
        fwd, back, spd, cls, nm = ways.fwd[w], ways.back[w], ways.speed[w], ways.cls[w], ways.name[w]
        for s, t in zip(stops[:-1], stops[1:]):
            u, v = node_id_of_ref[int(refs[s])], node_id_of_ref[int(refs[t])]
            if u == v and t - s < 2:
                continue
            length = float(cum[t] - cum[s])
            inner = (int(s) + 1, int(t))
            if fwd:
                e_from.append(u); e_to.append(v); e_modes.append(fwd); e_pts.append((inner, False))
                e_len.append(length); e_speed.append(spd); e_cls.append(cls); e_name.append(nm)
            if back:
                e_from.append(v); e_to.append(u); e_modes.append(back); e_pts.append((inner, True))
                e_len.append(length); e_speed.append(spd); e_cls.append(cls); e_name.append(nm)
    log(f"{len(e_from):,} one-way edges")
    return {"node_lat": n_lat, "node_lon": n_lon, "ix": ix, "iy": iy, "e_from": np.asarray(e_from, dtype=np.int64),
            "e_to": e_to, "e_len": e_len, "e_speed": e_speed, "e_modes": e_modes, "e_cls": e_cls, "e_name": e_name,
            "e_pts": e_pts, "lat": lat, "lon": lon, "names": list(ways.names)}


def _cell_blob(g: Dict[str, object], node_ids: np.ndarray, edges: np.ndarray) -> bytes:
    """One square, as laid out in the module notes, before compression."""
    first = int(node_ids[0])
    n, m = len(node_ids), len(edges)
    e_from = g["e_from"][edges] - first
    first_edge = np.zeros(n + 1, dtype=np.uint32)
    np.add.at(first_edge, e_from + 1, 1)
    first_edge = np.cumsum(first_edge, dtype=np.uint32)

    names_local: Dict[int, int] = {}
    names_out: List[str] = []
    name_col = np.empty(m, dtype=np.uint32)
    to = np.empty(m, dtype=np.uint32)
    length_dm = np.empty(m, dtype=np.uint32)
    speed = np.empty(m, dtype=np.uint8)
    modes_col = np.empty(m, dtype=np.uint8)
    cls = np.empty(m, dtype=np.uint8)
    first_point = np.zeros(m + 1, dtype=np.uint32)
    pts: List[np.ndarray] = []
    lat, lon = g["lat"], g["lon"]
    for k, e in enumerate(edges.tolist()):
        to[k] = g["e_to"][e]
        length_dm[k] = min(int(round(g["e_len"][e] * 10)), 0xFFFFFFFF)
        speed[k] = g["e_speed"][e]
        modes_col[k] = g["e_modes"][e]
        cls[k] = g["e_cls"][e]
        nm = g["e_name"][e]
        if nm == NO_NAME:
            name_col[k] = NO_NAME
        else:
            if nm not in names_local:
                names_local[nm] = len(names_out)
                names_out.append(g["names"][nm])
            name_col[k] = names_local[nm]
        (a, b), rev = g["e_pts"][e]
        if b > a:
            p = np.empty(2 * (b - a), dtype=np.int32)
            la, lo = lat[a:b], lon[a:b]
            if rev:
                la, lo = la[::-1], lo[::-1]
            p[0::2], p[1::2] = la, lo
            pts.append(p)
        first_point[k + 1] = first_point[k] + (b - a)
    points = np.concatenate(pts) if pts else np.empty(0, dtype=np.int32)
    names_bytes = json.dumps(names_out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    parts = [struct.pack("<IIII", n, m, int(first_point[-1]), len(names_bytes)),
             g["node_lat"][node_ids].astype(np.int32).tobytes(), g["node_lon"][node_ids].astype(np.int32).tobytes(),
             first_edge.tobytes(), to.tobytes(), length_dm.tobytes(), name_col.tobytes(), first_point.tobytes(),
             points.astype(np.int32).tobytes(), speed.tobytes(), modes_col.tobytes(), cls.tobytes(), names_bytes]
    return b"".join(parts)


def write_file(g: Dict[str, object], out: Path, slug: str, log=print) -> Dict[str, object]:
    n_nodes = len(g["node_lat"])
    ix, iy = g["ix"], g["iy"]
    # Edges by their start node; nodes are already in square order.
    e_order = np.argsort(g["e_from"], kind="stable")
    e_from_sorted = g["e_from"][e_order]
    keys = ix * 1_000_000 + iy
    boundaries = np.nonzero(np.diff(keys))[0] + 1
    starts = np.concatenate([[0], boundaries])
    ends = np.concatenate([boundaries, [n_nodes]])
    blobs, cells = [], {}
    for s, e in zip(starts.tolist(), ends.tolist()):
        node_ids = np.arange(s, e)
        lo, hi = np.searchsorted(e_from_sorted, [s, e])
        blob = gzip.compress(_cell_blob(g, node_ids, e_order[lo:hi]), compresslevel=9, mtime=0)
        cells[f"{int(ix[s])}_{int(iy[s])}"] = [0, len(blob), s, e - s]
        blobs.append(blob)
    lat, lon = g["node_lat"] / 1e6, g["node_lon"] / 1e6
    index = {"version": 1, "region": slug, "cell_deg": CELL_DEG, "classes": CLASSES,
             "modes": {"car": CAR, "bicycle": BIKE, "foot": FOOT}, "flags": {"roundabout": ROUNDABOUT},
             "bounds": [round(float(lon.min()), 5), round(float(lat.min()), 5), round(float(lon.max()), 5), round(float(lat.max()), 5)],
             "nodes": n_nodes, "edges": int(len(g["e_from"])),
             "built": time.strftime("%Y-%m-%d", time.gmtime()),
             "source": "© OpenStreetMap contributors (ODbL)", "cells": cells}
    # Offsets depend on the index length, which depends on the offsets: two passes settle it.
    for _ in range(3):
        head = json.dumps(index, separators=(",", ":")).encode("utf-8")
        offset = len(MAGIC) + 4 + len(head)
        for key, blob in zip(cells, blobs):
            cells[key][0] = offset
            offset += len(blob)
        if len(json.dumps(index, separators=(",", ":")).encode("utf-8")) == len(head):
            break
    head = json.dumps(index, separators=(",", ":")).encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with open(tmp, "wb") as fh:
        fh.write(MAGIC + struct.pack("<I", len(head)) + head)
        for blob in blobs:
            fh.write(blob)
    tmp.replace(out)
    log(f"{out.name}: {len(cells):,} squares, {out.stat().st_size / 1e6:.1f} MB")
    return index


def roads_file_name(slug: str) -> str:
    slug = slug.strip().strip("-")
    if not slug or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in slug):
        raise ValueError(f"not a region slug: {slug!r}")
    return f"openalbedo-roads-{slug}.bin"


def main(argv: Optional[Iterable[str]] = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pbf", required=True, help="the region's .osm.pbf")
    ap.add_argument("--slug", required=True, help="region slug, for example asia-india-eastern-zone")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    a = ap.parse_args(list(argv) if argv is not None else None)
    log = lambda m: print(m, flush=True)  # noqa: E731
    started = time.time()
    out = Path(a.out_dir) / roads_file_name(a.slug)
    write_file(build_graph(read_pbf(Path(a.pbf), log), log), out, a.slug, log)
    log(f"done in {time.time() - started:.0f}s")


if __name__ == "__main__":
    sys.exit(main())
