"""Rest regions: land Geofabrik serves only inside a parent extract (the Lesser Antilles in
central-america, Saint Petersburg's district in russia/northwestern-fed-district) gets a map
file of its own, cut out of the parent with osmium."""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import discover_geofabrik_regions as dg  # noqa: E402

from openalbedo.engine import world_map  # noqa: E402

GF = "https://download.geofabrik.de/"


def _sovereign():
    spec = importlib.util.spec_from_file_location("bsm_rest", ROOT / "infrastructure/sovereign_tiles/build_sovereign_map.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _feature(rid, box, parent=None, path=None):
    w, s, e, n = box
    path = path or rid
    return {"properties": {"id": rid, "parent": parent, "urls": {"pbf": f"{GF}{path}/{rid}-latest.osm.pbf"}},
            "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}}


def _url(f):
    return f["properties"]["urls"]["pbf"]


def test_the_part_of_a_parent_no_leaf_covers_becomes_a_rest_region():
    continent = _feature("continent", (0, 0, 20, 10))
    country = _feature("country", (0, 0, 10, 10), parent="continent", path="continent/country")
    west = _feature("west", (0, 0, 5, 10), parent="country", path="continent/country/west")
    east = _feature("east", (10, 0, 20, 10), parent="continent", path="continent/east")
    leaves = [_url(west), _url(east)]
    # People live at (7, 5), in the country but in none of its regions; (15, 5) is in a leaf.
    found, skipped = dg.rest_regions([continent, country, west, east], leaves, [(7, 5), (15, 5)])
    assert [r["id"] for r in found] == ["continent/country/country/rest"] and not skipped
    r = found[0]
    assert r["slug"] == "continent-country-rest" and r["pbf_url"] == _url(country) and r["clip"]
    from shapely.geometry import Point, shape
    outline = shape(r["outline"])
    assert outline.contains(Point(7, 5)) and not outline.contains(Point(3, 5))
    # The continent's own rest would be the same land again: it is not made.
    assert not any(x["id"].startswith("continent/continent") for x in found)


def test_sea_and_slivers_without_people_are_left_out():
    parent = _feature("parent", (0, 0, 10, 10))
    leaf = _feature("leaf", (0, 0, 9.999, 10), parent="parent", path="parent/leaf")
    found, _ = dg.rest_regions([parent, leaf], [_url(leaf)], [(5, 5)])
    assert found == []


def test_a_parent_too_big_to_download_is_reported_not_built():
    parent = _feature("asia", (0, 0, 10, 10))
    leaf = _feature("japan", (0, 0, 5, 10), parent="asia", path="asia/japan")
    found, skipped = dg.rest_regions([parent, leaf], [_url(leaf)], [(7, 5)], sizes_mb={_url(parent): 16000.0},
                                     max_parent_mb=7000)
    assert found == [] and [r["id"] for r in skipped] == ["asia/asia/rest"] and "outline" not in skipped[0]


def test_saved_rest_regions_hold_every_territory_that_had_no_map_file():
    """The 23 countries and territories the coverage report found with no map file on 2026-12-07,
    plus Saint Petersburg, whose whole federal district was missing."""
    from shapely.geometry import Point, shape

    saved = json.loads((ROOT / "data" / "geofabrik_rest_regions.json").read_text(encoding="utf-8"))
    outlines = [shape(r["outline"]) for r in saved["regions"]]
    capitals = {  # GeoNames: the largest town of each
        "AG": (-61.84329, 17.12096), "AI": (-63.05783, 18.21704), "AW": (-70.02703, 12.52398),
        "BB": (-59.62021, 13.10732), "BL": (-62.851, 17.895), "BQ": (-68.26667, 12.15),
        "CW": (-68.88641, 12.12246), "DM": (-61.38808, 15.30174), "GD": (-61.75226, 12.05288),
        "GS": (-36.5092, -54.28111), "KN": (-62.72499, 17.2955), "KY": (-81.37436, 19.2866),
        "LC": (-60.95, 14.06667), "MF": (-63.08302, 18.06819), "MS": (-62.21058, 16.79183),
        "PM": (-56.1773, 46.77914), "SM": (12.44639, 43.93667), "SX": (-63.04582, 18.026),
        "TC": (-72.25206, 21.78254), "TF": (70.21937, -49.34916), "TT": (-61.41667, 10.51667),
        "VC": (-61.22742, 13.15527), "VG": (-64.62079, 18.42693), "Saint Petersburg": (30.31413, 59.93863),
    }
    missing = [c for c, pt in capitals.items() if not any(o.contains(Point(pt)) for o in outlines)]
    assert missing == []
    # Rest regions never repeat each other.
    for i, a in enumerate(outlines):
        for b in outlines[i + 1:]:
            assert a.intersection(b).area < 0.05


def test_rest_regions_are_planned_like_any_region(monkeypatch, tmp_path):
    rest_file = tmp_path / "rest.json"
    rest_file.write_text(json.dumps({"regions": [{"id": "central-america/central-america/rest",
                                                  "slug": "central-america-rest", "clip": True, "parent_mb": 760,
                                                  "pbf_url": f"{GF}central-america/central-america-latest.osm.pbf",
                                                  "outline": None}]}), encoding="utf-8")
    monkeypatch.setattr(dg, "REST_LIST", rest_file)
    monkeypatch.setattr(dg.load_rest_regions, "__defaults__", (rest_file,))
    monkeypatch.setattr(dg, "fetch_region_list", lambda sess: [{"id": f"x/r{i}", "slug": f"x-r{i}", "pbf_url": ""}
                                                              for i in range(200)])
    regions = dg.load_regions(None)
    assert regions[-1] == {"id": "central-america/central-america/rest", "slug": "central-america-rest",
                           "pbf_url": f"{GF}central-america/central-america-latest.osm.pbf", "clip": True}
    # The parent is bigger than one region a runner builds, but only the cut-out is built.
    monkeypatch.setattr(dg, "published_dates", lambda *a, **k: {})
    monkeypatch.setattr(dg, "_size_mb", lambda sess, url: 760.0 if "central-america" in url else 1.0)
    monkeypatch.setattr(dg, "MAX_PBF_MB", 500)
    monkeypatch.setattr(dg, "_session", lambda: None)
    assert "central-america/central-america/rest" in dg.plan("update", 250, 0, 1, 7.0)


def test_the_build_cuts_the_parent_to_the_outline(monkeypatch, tmp_path):
    bsm = _sovereign()
    rest = bsm.rest_region("central-america/central-america/rest")
    assert rest is not None and rest["pbf_url"].endswith("/central-america/central-america-latest.osm.pbf")
    assert bsm.rest_region("europe/malta/malta") is None
    cmd = bsm.osmium_extract_command(Path("p.osm.pbf"), Path("o.geojson"), Path("r.osm.pbf"))
    assert cmd[:4] == ["osmium", "extract", "--polygon", "o.geojson"] and "--set-bounds" in cmd

    ran = []
    monkeypatch.setattr(bsm.shutil, "which", lambda name: "/usr/bin/osmium")
    monkeypatch.setattr(bsm.subprocess, "run", lambda cmd, check: ran.append(cmd))
    parent = tmp_path / "central-america-rest-parent.osm.pbf"
    parent.write_bytes(b"x")
    bsm.cut_out_rest(rest, parent, tmp_path / "central-america-rest-latest.osm.pbf")
    assert ran and ran[0][-1] == str(parent) and not parent.exists()


def test_rest_regions_have_readable_names_and_workflows_install_osmium():
    assert world_map._region_name("openalbedo-central-america-rest.pmtiles") == "Rest of Central America"
    assert world_map._region_name("openalbedo-europe-italy-rest.pmtiles") == "Rest of Italy"
    for wf in ("build_map_regions.yml", "build_roads_regions.yml"):
        text = (ROOT / ".github" / "workflows" / wf).read_text(encoding="utf-8")
        assert "osmium-tool" in text and "endsWith(matrix.region, '/rest')" in text


def test_a_us_state_is_never_built_from_the_country_of_the_same_name(monkeypatch):
    """The published 'US Georgia' file held the country of Georgia: Geofabrik's address is
    .../us/georgia/georgia-latest.osm.pbf, which the shortened path missed, and the fallback on
    the bare id 'georgia' found the country."""
    bsm = _sovereign()
    eu = f"{GF}europe/georgia/georgia-latest.osm.pbf"
    us = f"{GF}north-america/us/georgia/georgia-latest.osm.pbf"
    monkeypatch.setattr(bsm, "get_geofabrik_index", lambda: [
        {"properties": {"id": "georgia", "urls": {"pbf": eu}}},
        {"properties": {"id": "us/georgia", "urls": {"pbf": us}}},
    ])
    assert bsm.resolve_geofabrik_pbf_url("north-america/us/georgia/georgia") == us
    assert bsm.resolve_geofabrik_pbf_url("europe/georgia/georgia") == eu
    monkeypatch.setattr(bsm, "get_geofabrik_index", lambda: [{"properties": {"id": "georgia", "urls": {"pbf": eu}}}])
    assert bsm.resolve_geofabrik_pbf_url("north-america/us/georgia/georgia") != eu
