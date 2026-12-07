"""OpenStreetMap names for search: neighbourhoods, campuses drawn as outlines, named blocks."""
import gzip
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

osmium = pytest.importorskip("osmium")
import build_osm_names as bn  # noqa: E402
import discover_geofabrik_regions as dg  # noqa: E402

from openalbedo.engine import world_map  # noqa: E402
from openalbedo.ingestion import places_index  # noqa: E402

OSM = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="test">
  <node id="1" lat="20.2960" lon="85.8240" version="1"><tag k="place" v="suburb"/><tag k="name" v="Jaydev Vihar"/></node>
  <node id="2" lat="20.2500" lon="85.7950" version="1"/>
  <node id="3" lat="20.2500" lon="85.8010" version="1"/>
  <node id="4" lat="20.2560" lon="85.8010" version="1"/>
  <node id="5" lat="20.2560" lon="85.7950" version="1"/>
  <node id="6" lat="20.2530" lon="85.7970" version="1"/>
  <node id="7" lat="20.2530" lon="85.7975" version="1"/>
  <node id="8" lat="20.2535" lon="85.7975" version="1"/>
  <node id="9" lat="20.2535" lon="85.7970" version="1"/>
  <node id="10" lat="20.30" lon="85.83" version="1"><tag k="shop" v="hairdresser"/><tag k="name" v="Some Salon"/></node>
  <node id="11" lat="20.31" lon="85.84" version="1"><tag k="amenity" v="bench"/></node>
  <way id="100" version="1">
    <nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="5"/><nd ref="2"/>
    <tag k="amenity" v="university"/><tag k="name" v="Institute of Technical Education and Research"/>
    <tag k="short_name" v="ITER"/><tag k="wikidata" v="Q6040513"/>
  </way>
  <way id="101" version="1">
    <nd ref="6"/><nd ref="7"/><nd ref="8"/><nd ref="9"/><nd ref="6"/>
    <tag k="building" v="university"/><tag k="name" v="C Block"/><tag k="addr:street" v="ITER Road"/>
  </way>
  <way id="102" version="1">
    <nd ref="6"/><nd ref="7"/><nd ref="8"/><nd ref="9"/><nd ref="6"/>
    <tag k="building" v="yes"/>
  </way>
</osm>
"""


@pytest.fixture()
def names_db(tmp_path):
    src = tmp_path / "test.osm"
    src.write_text(OSM, encoding="utf-8")
    rows = bn.extract(src)
    db = tmp_path / "places_osm_test.db"
    n = bn.write(rows, db)
    return tmp_path, n, rows


def test_named_places_are_kept_and_the_rest_left_out(names_db):
    _, n, rows = names_db
    names = {r[0]: r for r in rows}
    assert set(names) == {"Jaydev Vihar", "Institute of Technical Education and Research", "C Block"}
    assert n == 3
    assert names["Jaydev Vihar"][1] == "place=suburb"
    campus = names["Institute of Technical Education and Research"]
    assert campus[1] == "amenity=university"
    assert abs(campus[4] - 20.253) < 0.002 and abs(campus[5] - 85.798) < 0.002   # middle of its outline
    assert "iter" in campus[6].split()                                            # short name searchable
    assert campus[8] == "Q6040513" and names["C Block"][8] == ""                  # linked to Wikidata


def test_the_wikidata_link_is_kept_and_looked_up_fast(names_db):
    import sqlite3

    folder, _, _ = names_db
    c = sqlite3.connect(folder / "places_osm_test.db")
    assert c.execute("SELECT name FROM places WHERE wikidata = 'Q6040513'").fetchone()[0].startswith("Institute")
    plan = " ".join(str(r) for r in c.execute("EXPLAIN QUERY PLAN SELECT * FROM places WHERE wikidata = 'Q1'"))
    assert "places_wikidata" in plan


def test_search_finds_neighbourhoods_and_blocks(names_db):
    folder, _, _ = names_db
    idx = places_index.PlacesIndex(folder)
    assert idx.search("jaydev vihar", lat=20.29, lon=85.82)[0]["kind"] == "place=suburb"
    assert idx.search("iter", lat=20.29, lon=85.82)[0]["name"] == "Institute of Technical Education and Research"
    block = idx.search("c block iter", lat=20.29, lon=85.82)
    assert block and block[0]["name"] == "C Block"


def test_stations_are_told_apart():
    assert bn.classify({"railway": "station", "public_transport": "station", "name": "x"}) == ("railway=station", "train_station")
    assert bn.classify({"public_transport": "station", "amenity": "bus_station"}) == ("public_transport=station", "transit_station")
    assert bn.classify({"aeroway": "aerodrome"}) == ("aeroway=aerodrome", "airport")


def test_file_names_line_up():
    assert world_map.names_file_for("openalbedo-eastern-zone") == "openalbedo-names-asia-india-eastern-zone.db.gz"
    assert dg.file_kind("openalbedo-names-europe-malta.db.gz") == "names"
    assert dg.slug_of("openalbedo-names-europe-malta.db.gz") == "europe-malta"


def test_the_daily_roads_job_builds_and_publishes_names():
    wf = (ROOT / ".github/workflows/build_roads_regions.yml").read_text(encoding="utf-8")
    assert "build_osm_names.py" in wf and "openalbedo-names-${SLUG}.db.gz" in wf


def test_main_writes_a_gzip_file(tmp_path, monkeypatch):
    src = tmp_path / "test.osm"
    src.write_text(OSM, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["x", "--pbf", str(src), "--slug", "test-region", "--out-dir", str(tmp_path)])
    bn.main()
    gz = tmp_path / "openalbedo-names-test-region.db.gz"
    assert gz.exists() and gzip.open(gz).read(16).startswith(b"SQLite format 3")


def test_the_names_script_runs_without_the_imaging_libraries():
    # The daily roads machines install only osmium, numpy, requests and huggingface_hub.
    import subprocess

    code = ("import sys; [sys.modules.__setitem__(m, None) for m in ('scipy', 'rasterio', 'PIL', 'cv2', 'torch')];"
            f"sys.path.insert(0, {str(ROOT / 'scripts')!r}); import build_osm_names; print('ok')")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert out.stdout.strip() == "ok", out.stderr[-800:]
