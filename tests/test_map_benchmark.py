"""The world map test: answer key, search scoring, coverage scoring, report. No network."""
import io
import zipfile

import pytest

from openalbedo.maps.quality import cities, coverage, report, search_score, truth

BHUBANESWAR = cities.CITIES[0]


def _binding(qid, label, lon, lat, links, kind):
    return {"item": {"value": f"http://www.wikidata.org/entity/{qid}"}, "itemLabel": {"value": label},
            "coord": {"value": f"Point({lon} {lat})"}, "links": {"value": str(links)}, "kind": {"value": kind}}


def test_answer_key_keeps_landmarks_only():
    rows = truth.parse([
        _binding("Q1", "Lingaraja Temple", 85.8336, 20.2383, 27, "Hindu temple"),
        _binding("Q2", "Bhubaneswar", 85.825, 20.295, 104, "city; big city"),             # the city itself
        _binding("Q3", "Khurda district", 85.6, 20.2, 40, "district of Odisha"),          # an area
        _binding("Q4", "Q4", 85.8, 20.3, 9, "railway station"),                           # no English name
        _binding("Q5", "Bhubaneswar railway station", 85.8426, 20.2654, 12, "railway station"),
        _binding("Q5", "Bhubaneswar railway station", 85.8426, 20.2654, 12, "railway station"),  # repeated
    ], BHUBANESWAR)
    assert [r["query"] for r in rows] == ["Lingaraja Temple", "Bhubaneswar railway station"]
    assert rows[0]["lat"] == 20.2383 and rows[0]["continent"] == "Asia"


def test_the_cities_cover_every_inhabited_continent_once_each_name():
    assert {c.continent for c in cities.CITIES} == {"Asia", "Africa", "Europe", "North America", "South America", "Oceania"}
    assert len({c.name for c in cities.CITIES}) == len(cities.CITIES)


def test_search_scoring():
    q = {"city": "Bhubaneswar", "continent": "Asia", "query": "Lingaraja Temple", "lat": 20.2383, "lon": 85.8336}
    right = search_score.score_one(q, [{"name": "Lingaraj Temple", "lat": 20.2384, "lon": 85.8339}], 40)
    assert right["right_first"] and right["in_top"] and right["error_m"] < 50
    second = search_score.score_one(q, [{"name": "Lingaraj Temple Road", "lat": 20.2351, "lon": 85.8164},
                                        {"name": "Lingaraj Temple", "lat": 20.2384, "lon": 85.8339}], 40)
    assert not second["right_first"] and second["in_top"]
    none = search_score.score_one(q, [], 5)
    assert not none["in_top"] and none["error_m"] is None


def test_search_runs_through_a_given_function_and_sums_up():
    qs = [{"city": "Bhubaneswar", "continent": "Asia", "query": "a", "lat": 20.0, "lon": 85.0},
          {"city": "Bhubaneswar", "continent": "Asia", "query": "b", "lat": 20.0, "lon": 85.0}]
    rows = search_score.run(qs, {"Bhubaneswar": (20.3, 85.8)},
                            search=lambda q, lat, lon: [{"name": q, "lat": 20.0, "lon": 85.0 if q == "a" else 86.0}])
    s = search_score.summarise(rows, "city")["Bhubaneswar"]
    assert s["questions"] == 2 and s["right_first"] == 0.5


def _cities_zip(lines):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("cities15000.txt", "\n".join(lines))
    return buf.getvalue()


def _line(gid, name, cc, lat, lon, pop):
    f = [""] * 19
    f[0], f[1], f[4], f[5], f[8], f[14] = str(gid), name, str(lat), str(lon), cc, str(pop)
    return "\t".join(f)


def test_town_sample_takes_the_largest_and_a_fixed_rest():
    raw = _cities_zip([_line(i, f"T{i}", "LY", 30, 13, 20000 + i) for i in range(10)] + [_line(99, "Big", "LY", 32.9, 13.2, 1_000_000)])
    a, b = coverage.towns(raw, per_country=3), coverage.towns(raw, per_country=3)
    assert a[0]["name"] == "Big" and len(a) == 3 and a == b


def test_tile_numbers():
    assert coverage.tile_xy(0.0, 0.0, 1) == (1, 1)
    assert coverage.tile_xy(51.5, -0.13, 14) == (8186, 5448)


def test_coverage_summary_finds_holes():
    rows = [{"name": "Tajerhi", "country": "LY", "population": 16000, "lat": 24.36, "lon": 14.47, "region": "r",
             "roads": 0, "buildings": 0, "error": None},
            {"name": "Sabha", "country": "LY", "population": 149329, "lat": 27.0, "lon": 14.4, "region": "r",
             "roads": 151, "buildings": 6, "error": None},
            {"name": "X", "country": "LY", "population": 15000, "lat": 0, "lon": 0, "region": None,
             "roads": 0, "buildings": 0, "error": "no region covers it"}]
    s = coverage.summarise(rows)
    assert s["checked"] == 2 and s["with_roads"] == 0.5 and [h["name"] for h in s["holes"]] == ["Tajerhi"]
    assert s["not_checked"][0]["name"] == "X"


def test_report_markdown_names_the_weak_spots():
    rows = [search_score.score_one({"city": c, "continent": k, "query": "q", "lat": 0, "lon": 0},
                                   [{"name": "q", "lat": 0, "lon": 0 if ok else 1}], 10)
            for c, k, ok in [("Lagos", "Africa", False), ("Paris", "Europe", True)]]
    rep = report.build(rows, {"towns": 1, "checked": 1, "with_roads": 1.0, "with_buildings": 1.0, "thin": 0.0,
                              "holes": [], "no_buildings": 0, "not_checked": []}, "2026-12-07")
    text = report.markdown(rep)
    assert "right place first **50%**" in text and "| Lagos | 0% | 1 |" in text and "Coverage" in text


def test_osm_spot_replaces_a_rough_wikidata_point(tmp_path):
    import sqlite3

    db = sqlite3.connect(tmp_path / "places_osm_x.db")
    db.execute("CREATE TABLE places (name TEXT, lat REAL, lon REAL, wikidata TEXT)")
    db.executemany("INSERT INTO places VALUES (?,?,?,?)", [("Rajarani Temple", 20.2433, 85.8434, "Q1"),
                                                         ("Far Away", 25.0, 80.0, "Q2")])
    db.commit()
    db.close()
    qs = [{"qid": "Q1", "lat": 20.2383, "lon": 85.8336, "city": "B", "continent": "Asia", "query": "Rajarani Temple"},
          {"qid": "Q2", "lat": 20.0, "lon": 85.0, "city": "B", "continent": "Asia", "query": "x"},
          {"qid": "Q3", "lat": 20.0, "lon": 85.0, "city": "B", "continent": "Asia", "query": "y"}]
    assert truth.link_osm(qs, truth.osm_lookup(tmp_path)) == 1                  # Q2 is 700 km off: not trusted
    assert truth.spot(qs[0]) == (20.2433, 85.8434) and truth.spot(qs[2]) == (20.0, 85.0)
    hit = search_score.score_one(qs[0], [{"name": "Rajarani Temple", "lat": 20.2434, "lon": 85.8433}], 10)
    assert hit["right_first"] and hit["spot"] == "openstreetmap"


# ------------------------------------------------------------------ directions

def _town(i, name, cc, lat, lon, pop):
    return {"id": i, "name": name, "country": cc, "lat": lat, "lon": lon, "population": pop}


def test_route_pairs_are_one_of_each_kind_per_city(monkeypatch):
    from openalbedo.maps.quality import routing

    monkeypatch.setattr(cities, "CITIES", [cities.City("Bhubaneswar", "Asia", 20.296, 85.825)])
    towns = [_town(1, "Bhubaneswar", "IN", 20.27, 85.84, 800_000),
             _town(2, "Cuttack", "IN", 20.46, 85.88, 600_000),          # 19 km: across town
             _town(3, "Khordha", "IN", 20.18, 85.62, 50_000),            # 25 km, smaller
             _town(4, "Puri", "IN", 19.81, 85.83, 200_000),              # 55 km: next city
             _town(5, "Kolkata", "IN", 22.57, 88.36, 4_500_000),         # 364 km: long trip
             _town(6, "Khulna", "BD", 22.82, 89.55, 660_000),            # 480 km over the border: too far
             _town(7, "Satkhira", "BD", 22.72, 89.07, 120_000),          # 433 km: too far as well
             _town(8, "Saheed Nagar", "IN", 20.28, 85.85, 30_000)]       # 3 km: on foot
    pairs = routing.make_pairs(towns)
    assert [(p["kind"], p["to"]["name"], p["mode"]) for p in pairs] == [
        ("across town", "Cuttack", "car"), ("next city", "Puri", "car"), ("long trip", "Kolkata", "car"),
        ("on foot", "Saheed Nagar", "foot")]
    assert pairs[0]["id"] == "Bhubaneswar → Cuttack" and pairs[3]["id"] == "Bhubaneswar → Saheed Nagar on foot"
    assert pairs[2]["straight_km"] == pytest.approx(364, abs=2)
    assert [p["kind"] for p in routing.make_pairs(towns, total=2)] == ["across town", "next city"]


def test_the_saved_trips_are_200_on_every_continent():
    from openalbedo.maps.quality import routing

    pairs = routing.load_pairs()
    assert len(pairs) == 200 and len({p["id"] for p in pairs}) == 200
    assert {p["continent"] for p in pairs} == {"Asia", "Africa", "Europe", "North America", "South America", "Oceania"}
    kinds = {p["kind"] for p in pairs}
    assert {"across town", "next city", "long trip", "across a border"} <= kinds
    assert all(p["to"]["country"] != p["country"] for p in pairs if p["kind"] == "across a border")
    assert not any(f"{c} → " in p["id"] for p in pairs for (c, k) in routing.SKIP if p["kind"] == k)


def test_route_scoring_and_summary():
    from openalbedo.maps.quality import routing

    pair = {"id": "A → B", "kind": "next city", "continent": "Asia", "country": "IN",
            "from": {"lat": 20.0, "lon": 85.0}, "to": {"lat": 20.0, "lon": 86.0}}
    ok = routing.score_one(pair, {"found": True, "distance_m": 130_000, "duration_s": 6000, "ms": 2500,
                                  "bytes": 4_000_000, "files": 1})
    assert ok["found"] and ok["covered"] and ok["ratio"] == pytest.approx(130 / 104.5, abs=0.01)
    assert ok["seconds"] == 2.5 and ok["mb"] == 4.0 and ok["minutes"] == 100
    lost = routing.score_one(pair, {"found": False, "error": "No route found between these points.", "ms": 900})
    bare = routing.score_one(pair, {"found": False, "error": routing.NO_FILE, "ms": 10})
    assert not lost["found"] and lost["covered"] and not bare["covered"]
    w = routing.summarise([ok, lost, bare])["world"]
    assert w["trips"] == 3 and w["found"] == pytest.approx(0.333, abs=0.001)
    assert w["covered"] == 2 and w["found_where_covered"] == 0.5 and w["median_seconds"] == 2.5
    assert routing.score(w) == pytest.approx(60 * 0.5 + 25 + 15, abs=0.1)
    rep = report.build(None, None, routing_rows=[ok, lost, bare])
    assert rep["routing"]["score"] == routing.score(w) and rep["routing"]["failures"][0]["id"] == "A → B"
    text = report.markdown(rep)
    assert "**Directions**, 3 trips" in text and "No route found between these points." in text


def test_routing_runs_the_browser_router(tmp_path):
    import shutil
    import sys

    from openalbedo.maps.quality import routing

    if shutil.which("node") is None:
        pytest.skip("needs Node.js")
    pytest.importorskip("numpy")
    sys.path.insert(0, str(routing.ROOT / "scripts"))
    import build_road_graph as rg

    w = rg._Ways()
    w.add({"highway": "primary", "name": "Long Road"}, [(i, 10.0, 76.0 + i / 100) for i in range(51)])
    w.add({"highway": "residential", "name": "Side Street"}, [(0, 10.0, 76.0), (100, 10.01, 76.0)])
    path = tmp_path / rg.roads_file_name("asia-test")
    rg.write_file(rg.build_graph(w, log=lambda *a: None), path, "asia-test", log=lambda *a: None)
    regions = [{"id": "openalbedo-asia-test", "bounds": [75.9, 9.9, 76.6, 10.1], "roads_url": str(path)},
               {"id": "openalbedo-asia-none", "bounds": [0, 0, 1, 1]}]
    pairs = [{"id": "west → east", "kind": "next city", "continent": "Asia",
              "from": {"lat": 10.009, "lon": 76.0}, "to": {"lat": 10.0, "lon": 76.5}},
             {"id": "nowhere", "kind": "next city", "continent": "Africa",
              "from": {"lat": 0.5, "lon": 0.5}, "to": {"lat": 10.0, "lon": 76.5}}]
    rows = routing.run(pairs, regions, log=lambda *a: None)
    assert rows[0]["found"] and rows[0]["route_km"] == pytest.approx(55.9, abs=1) and rows[0]["mb"] >= 0
    assert 1.0 < rows[0]["ratio"] < 1.1 and rows[0]["seconds"] < 30
    assert not rows[1]["found"] and not rows[1]["covered"]
