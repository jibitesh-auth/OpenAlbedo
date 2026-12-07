"""Times the first map square for ten cities on five continents, the way the browser reads it.

    python scripts/time_first_tile.py                         # today: everything from Hugging Face
    python scripts/time_first_tile.py --api http://127.0.0.1:8000   # index from our server
    python scripts/time_first_tile.py --api http://127.0.0.1:8000 --warm

"direct" is what pmtiles.js does on its own: header and root directory, leaf directory, then the
square, each a range read at huggingface.co (a redirect, then its CDN), one after the other.
--warm opens the connections to Hugging Face and its CDN before the clock starts, as the map
script does when the page loads. "with index" reads the header and directories from /api/v1/map/file-index on our server while,
at the same time, one tiny read at Hugging Face learns the CDN address; the square is then one
read from the CDN. Each city starts with fresh connections, like a new visitor.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openalbedo.engine.pmtiles_index import (  # noqa: E402
    FIRST_READ, find_entry, parse_header, read_directory, zxy_to_tile_id)

CITIES = [
    ("Kabul", 34.5553, 69.2075), ("Lagos", 6.5244, 3.3792), ("São Paulo", -23.5505, -46.6333),
    ("Jakarta", -6.2088, 106.8456), ("Berlin", 52.5200, 13.4050), ("Mexico City", 19.4326, -99.1332),
    ("Cairo", 30.0444, 31.2357), ("Dhaka", 23.8103, 90.4125), ("Tokyo", 35.6762, 139.6503),
    ("Bhubaneswar", 20.2961, 85.8245),
]


def tile_of(lat: float, lon: float, z: int):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def region_for(regions, lat, lon):
    def inside(r):
        return any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] for b in r.get("boxes") or [r["bounds"]])
    hits = [r for r in regions if inside(r) and r["bounds"][2] - r["bounds"][0] < 300]
    return min(hits, key=lambda r: (r["bounds"][2] - r["bounds"][0]) * (r["bounds"][3] - r["bounds"][1]))


def ranged(sess, url, offset, length, log):
    t = time.perf_counter()
    r = sess.get(url, headers={"Range": f"bytes={offset}-{offset + length - 1}"}, timeout=30)
    r.raise_for_status()
    log.append(time.perf_counter() - t)
    return r


def find_tile(get_dir, header, tile_id):
    """Walks root and leaf directories; get_dir(offset, length) returns raw bytes."""
    off, length = header["root_offset"], header["root_length"]
    for _ in range(4):
        entry = find_entry(read_directory(get_dir(off, length), header["internal_compression"]), tile_id)
        if entry is None:
            return None
        if entry[3] > 0:
            return header["tile_data_offset"] + entry[1], entry[2]
        off, length = header["leaf_offset"] + entry[1], entry[2]
    return None


WARM_FILE = "https://huggingface.co/datasets/openalbedo/openalbedo-world-map/resolve/main/openalbedo-europe-monaco.pmtiles"


def warmed(warm):
    """A session; with warm, its connections to Hugging Face and its CDN are already open, as the
    map script opens them when the page loads (one 1-byte read of a small file)."""
    sess = requests.Session()
    if warm:
        sess.get(WARM_FILE, headers={"Range": "bytes=0-0"}, timeout=30)
    return sess


def direct(url, z, x, y, warm=False):
    sess, log = warmed(warm), []
    t0 = time.perf_counter()
    first = ranged(sess, url, 0, FIRST_READ, log).content
    header = parse_header(first)
    get_dir = lambda o, n: first[o:o + n] if o + n <= len(first) else ranged(sess, url, o, n, log).content
    where = find_tile(get_dir, header, zxy_to_tile_id(z, x, y))
    if where:
        ranged(sess, url, where[0], where[1], log)
    first_s = time.perf_counter() - t0
    t1 = time.perf_counter()   # the square next to it, connections and root directory warm
    where = find_tile(get_dir, header, zxy_to_tile_id(z, x + 1, y))
    if where:
        ranged(sess, url, where[0], where[1], log)
    return first_s, time.perf_counter() - t1, len(log)


def with_index(api, url, z, x, y, warm=False):
    name = url.rsplit("/", 1)[-1][:-len(".pmtiles")]
    idx_url = f"{api.rstrip('/')}/api/v1/map/file-index/{name}"
    sess, cdn_sess, log = requests.Session(), warmed(warm), []

    def index_part(o, n):
        t = time.perf_counter()
        r = sess.get(idx_url, params={"offset": o, "length": n}, timeout=30)
        r.raise_for_status()
        log.append(time.perf_counter() - t)
        return r.content

    def learn_cdn():
        return ranged(cdn_sess, url, 0, 1, log).url

    t0 = time.perf_counter()
    with ThreadPoolExecutor(2) as pool:
        cdn_f = pool.submit(learn_cdn)
        first = index_part(0, FIRST_READ)
        header = parse_header(first)
        dirs = {}
        get_dir = lambda o, n: first[o:o + n] if o + n <= len(first) else dirs.setdefault((o, n), index_part(o, n))
        where = find_tile(get_dir, header, zxy_to_tile_id(z, x, y))
        # The CDN address if it is known by now; otherwise the square goes through huggingface.co.
        cdn = cdn_f.result() if cdn_f.done() else url
        if where:
            ranged(cdn_sess, cdn, where[0], where[1], log)
        cdn = cdn_f.result()
    first_s = time.perf_counter() - t0
    t1 = time.perf_counter()
    where = find_tile(get_dir, header, zxy_to_tile_id(z, x + 1, y))
    if where:
        ranged(cdn_sess, cdn, where[0], where[1], log)
    return first_s, time.perf_counter() - t1, len(log)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", help="our server, e.g. http://127.0.0.1:8000; without it, today's direct reads")
    ap.add_argument("--zoom", type=int, default=12)
    ap.add_argument("--manifest", default=str(ROOT / "data" / "map_regions.json"))
    ap.add_argument("--warm", action="store_true", help="connections to Hugging Face already open (page loaded)")
    ap.add_argument("--json", help="write the numbers to this file")
    a = ap.parse_args()
    regions = json.loads(Path(a.manifest).read_text(encoding="utf-8"))["regions"]
    mode = ("with index" if a.api else "direct") + (", connections warm" if a.warm else ", cold connections")
    rows = []
    print(f"{mode}, zoom {a.zoom}")
    print(f"{'city':<13} {'region':<42} {'first s':>8} {'next s':>7} {'reads':>6}")
    for name, lat, lon in CITIES:
        r = region_for(regions, lat, lon)
        x, y = tile_of(lat, lon, a.zoom)
        try:
            first, nxt, reads = (with_index(a.api, r["url"], a.zoom, x, y, a.warm) if a.api
                                 else direct(r["url"], a.zoom, x, y, a.warm))
        except Exception as exc:
            print(f"{name:<13} {r['id']:<42} failed: {exc}")
            continue
        rows.append({"city": name, "region": r["id"], "first_s": round(first, 2), "next_s": round(nxt, 2), "reads": reads})
        print(f"{name:<13} {r['id']:<42} {first:8.2f} {nxt:7.2f} {reads:6d}")
    if rows:
        f = [r["first_s"] for r in rows]
        print(f"median first {statistics.median(f):.2f} s, worst {max(f):.2f} s, "
              f"median next {statistics.median(r['next_s'] for r in rows):.2f} s")
    if a.json:
        Path(a.json).write_text(json.dumps({"mode": mode, "zoom": a.zoom, "rows": rows}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
