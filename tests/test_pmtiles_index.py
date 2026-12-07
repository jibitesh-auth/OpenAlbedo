"""Our server keeps each map file's header and directories, so a square is one read at Hugging Face."""
import gzip
import struct

import pytest

from openalbedo.engine import pmtiles_index as pi


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _directory(entries):
    """entries: (tile_id, offset, length, run_length), as written by the PMTiles spec."""
    buf = _varint(len(entries))
    last = 0
    for e in entries:
        buf += _varint(e[0] - last)
        last = e[0]
    buf += b"".join(_varint(e[3]) for e in entries)
    buf += b"".join(_varint(e[2]) for e in entries)
    buf += b"".join(_varint(e[1] + 1) for e in entries)
    return gzip.compress(buf)


def _archive():
    """A PMTiles file laid out as Planetiler does: header, root, metadata, tiles, then leaves."""
    tile = b"T" * 50
    tid = pi.zxy_to_tile_id(12, 2900, 1640)
    leaf = _directory([(tid, 0, len(tile), 1)])
    root_off = 127
    root = _directory([(tid, 0, len(leaf), 0)])   # run length 0: points at a leaf directory
    meta = gzip.compress(b"{}")
    meta_off = root_off + len(root)
    tiles_off = meta_off + len(meta)
    leaf_off = tiles_off + len(tile)
    header = bytearray(127)
    header[:8] = b"PMTiles\x03"
    struct.pack_into("<8Q", header, 8, root_off, len(root), meta_off, len(meta), leaf_off, len(leaf),
                     tiles_off, len(tile))
    header[97], header[98], header[100], header[101] = 2, 2, 0, 14
    return bytes(header) + root + meta + tile + leaf, tid


class FakeHF:
    """Answers range reads like Hugging Face after its redirect: r.url names the file version."""

    def __init__(self, data, version="abc123"):
        self.data, self.version, self.reads = data, version, []

    def get(self, url, headers=None, timeout=None):
        a, b = headers["Range"][6:].split("-")
        self.reads.append((int(a), int(b)))
        body = self.data[int(a):int(b) + 1]
        return type("R", (), {"status_code": 206, "content": body, "url": f"https://cdn.example/x/{self.version}?sig=1"})()


@pytest.fixture
def cache(tmp_path):
    data, tid = _archive()
    hf = FakeHF(data)
    return pi.IndexCache(cache_dir=tmp_path, session=hf), hf, data, tid


def test_directories_lead_to_the_square(cache):
    c, hf, data, tid = cache
    head, version = c.read("f", "https://huggingface.co/f.pmtiles", 0, pi.FIRST_READ)
    assert version == "abc123"
    h = pi.parse_header(head)
    root = pi.read_directory(head[h["root_offset"]:h["root_offset"] + h["root_length"]], 2)
    e = pi.find_entry(root, tid)
    assert e[3] == 0   # a leaf
    leaf, _ = c.read("f", "https://huggingface.co/f.pmtiles", h["leaf_offset"] + e[1], e[2])
    e2 = pi.find_entry(pi.read_directory(leaf, 2), tid)
    start = h["tile_data_offset"] + e2[1]
    assert data[start:start + e2[2]] == b"T" * 50


def test_squares_are_never_served_from_here(cache):
    c, hf, data, tid = cache
    h = pi.parse_header(c.read("f", "u", 0, pi.FIRST_READ)[0])
    with pytest.raises(PermissionError):
        c.read("f", "u", h["tile_data_offset"], 10)
    with pytest.raises(ValueError):
        c.read("../etc", "u", 0, 10)


def test_each_piece_is_read_from_hugging_face_once(cache, tmp_path):
    c, hf, data, tid = cache
    h = pi.parse_header(c.read("f", "u", 0, pi.FIRST_READ)[0])
    for _ in range(3):
        c.read("f", "u", h["leaf_offset"], h["leaf_length"])
    assert len(hf.reads) == 2
    # A restarted server finds both on disk.
    again = pi.IndexCache(cache_dir=tmp_path, session=hf)
    again.read("f", "u", 0, pi.FIRST_READ)
    again.read("f", "u", h["leaf_offset"], h["leaf_length"])
    assert len(hf.reads) == 2


def test_warm_reads_all_leaf_directories_in_one_read(cache):
    c, hf, data, tid = cache
    assert c.warm([("f", "u")]) == 1
    h = pi.parse_header(data)
    n = len(hf.reads)
    c.read("f", "u", h["leaf_offset"], h["leaf_length"])
    assert len(hf.reads) == n


def test_a_rebuilt_file_is_read_again(cache):
    c, hf, data, tid = cache
    c.read("f", "u", 0, pi.FIRST_READ)
    h = pi.parse_header(data)
    hf.version = "new456"
    _, version = c.read("f", "u", h["leaf_offset"], h["leaf_length"])
    assert version == "new456"


def test_tile_ids_follow_the_spec():
    assert pi.zxy_to_tile_id(0, 0, 0) == 0
    assert pi.zxy_to_tile_id(1, 0, 0) == 1
    assert pi.zxy_to_tile_id(1, 0, 1) == 2
    assert pi.zxy_to_tile_id(1, 1, 1) == 3
    assert pi.zxy_to_tile_id(1, 1, 0) == 4
    assert pi.zxy_to_tile_id(2, 0, 0) == 5


def test_api_refuses_unknown_files():
    from fastapi.testclient import TestClient
    from openalbedo.api.app import app
    r = TestClient(app).get("/api/v1/map/file-index/not-a-map-file?offset=0&length=16384")
    assert r.status_code == 404
