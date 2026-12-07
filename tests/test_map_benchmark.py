"""The world map test: answer key, search scoring, coverage scoring, report. No network."""
import io
import zipfile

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
