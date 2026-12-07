"""One landmark, many records: the records that agree decide where it is."""
import importlib

from openalbedo.engine import place_resolution as pr

# Real Overture records for ITER, Bhubaneswar (2026-12): four on the campus, one 4 km off.
ITER = [
    {"name": "ITER SOA university ", "category": "college_university", "lat": 20.2643, "lon": 85.8391},   # wrong
    {"name": "ITER", "category": "college_university", "lat": 20.2462, "lon": 85.8021},
    {"name": "ITER SOA University ECE", "category": "college_university", "lat": 20.2554, "lon": 85.8007},
    {"name": "ITER , S.O.A University - I.E.T", "category": "college_university", "lat": 20.2623, "lon": 85.7855},
]


def test_distinctive_words():
    assert pr.core_words("ITER , S.O.A University - I.E.T") == {"iter", "soa", "iet"}
    assert pr.core_words("AIIMS Bhubaneswar") == {"aiims"}
    assert pr.same_name({"iter"}, {"iter", "soa"}) and not pr.same_name({"kiit"}, {"iter"})


def test_the_record_far_from_the_others_takes_their_position():
    out = pr.resolve(ITER)
    wrong = out[0]
    assert wrong["moved_km"] > 3.5
    assert abs(wrong["lat"] - 20.255) < 0.01 and abs(wrong["lon"] - 85.796) < 0.01
    assert all("moved_km" not in h for h in out[1:])          # the agreeing ones stay
    assert len({h["_entity"] for h in out}) == 1
    assert ITER[0]["lat"] == 20.2643                           # the input is not changed


def test_no_majority_no_move():
    two = [dict(ITER[0]), dict(ITER[1])]
    assert all("moved_km" not in h for h in pr.resolve(two))


def test_chains_and_towns_are_left_alone():
    apollo = [{"name": "Apollo Pharmacy", "category": "pharmacy", "lat": 20.29 + i * 0.03, "lon": 85.82} for i in range(4)]
    apollo.append({"name": "Apollo Pharmacy", "category": "pharmacy", "lat": 20.40, "lon": 85.90})
    assert all("moved_km" not in h and "_entity" not in h for h in pr.resolve(apollo))
    towns = [{"name": "Puri", "geonameid": i, "feature_code": "PPL", "lat": 19.8 + i * 0.01, "lon": 85.8} for i in range(3)]
    towns.append({"name": "Puri", "geonameid": 9, "feature_code": "PPL", "lat": 19.85, "lon": 85.86})
    assert all("moved_km" not in h for h in pr.resolve(towns))


def test_search_shows_iter_once_at_the_campus(tmp_path, monkeypatch):
    from openalbedo.ingestion import places_index

    app = importlib.import_module("openalbedo.api.app")
    conn = places_index.create(tmp_path / "places_t.db")
    places_index.add_rows(conn, [(h["name"], h["category"], "Bhubaneswar", h["lat"], h["lon"], 0.8) for h in ITER])
    conn.execute("INSERT INTO meta VALUES ('bbox', '85,20,86,21')")
    conn.commit()
    conn.close()
    idx = places_index.PlacesIndex(tmp_path)
    monkeypatch.setattr(app, "get_places_index", lambda: idx)
    monkeypatch.setattr(app, "_PHOTON_DOWN_UNTIL", float("inf"))
    with app._RESPONSE_CACHE_LOCK:
        app._RESPONSE_CACHE.clear()
    res = app._suggest("iter soa university", 6, 20.29, 85.82, False, budget_s=0.1)
    names = [h["name"] for h in res["suggestions"]]
    assert names.count("ITER SOA university") == 1 and "ITER SOA University ECE" not in names
    top = res["suggestions"][0]
    assert abs(top["lon"] - 85.796) < 0.01                    # on the campus, not 4 km east


def test_the_same_long_name_far_away_is_a_mistake_but_a_common_one_word_name_is_not():
    temple = [
        {"name": "Puri Jagannath Temple", "category": "hindu_temple", "lat": 19.8049, "lon": 85.8179},
        {"name": "Puri Jagannath Temple, Puri, Odisha", "category": "hindu_temple", "lat": 19.8140, "lon": 85.8310},
        {"name": "Puri Jagannath Temple", "category": "hindu_temple", "lat": 19.8880, "lon": 86.0960},  # 29 km off
    ]
    out = pr.resolve(temple)
    assert out[2]["moved_km"] > 25 and abs(out[2]["lat"] - 19.81) < 0.01
    # "Jagannath Temple" stands in many towns: one 40 km away is another temple.
    towns = [
        {"name": "Jagannath Temple", "category": "hindu_temple", "lat": 20.312, "lon": 85.818},
        {"name": "Jagannath Temple", "category": "hindu_temple", "lat": 20.318, "lon": 85.822},
        {"name": "Jagannath Temple", "category": "hindu_temple", "lat": 20.640, "lon": 85.600},
    ]
    assert "moved_km" not in pr.resolve(towns)[2]


def test_records_that_do_not_agree_are_all_shown():
    split = [
        {"name": "Bhubaneswar Railway Station", "category": "train_station", "lat": 20.265, "lon": 85.843},
        {"name": "Bhubaneswar Railway Station", "category": "train_station", "lat": 19.896, "lon": 85.400},
    ]
    assert all("_entity" not in h and "moved_km" not in h for h in pr.resolve(split))


def test_a_city_and_a_kind_is_not_a_distinctive_name():
    # Two wrong records 45 km away must not pull the real station to them.
    recs = [
        {"name": "Bhubaneswar Railway Station", "category": "train_station", "lat": 20.265, "lon": 85.843},
        {"name": "Bhubaneswar Railway Station", "category": "train_station", "lat": 19.899, "lon": 85.404},
        {"name": "Bhubaneswar Railway Station", "category": "train_station", "lat": 19.893, "lon": 85.397},
    ]
    assert "moved_km" not in pr.resolve(recs)[0]
