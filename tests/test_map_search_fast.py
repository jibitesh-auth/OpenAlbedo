"""Map search answers while you type: never held up by a slow outside service, the place
itself before shops that only mention it, and the map moves to the right zoom."""
import importlib
import threading
import time
from pathlib import Path

import pytest

from openalbedo.ingestion import places_index

ROOT = Path(__file__).resolve().parents[1]
app_mod = importlib.import_module("openalbedo.api.app")


def _index(tmp_path):
    conn = places_index.create(tmp_path / "places_test.db")
    places_index.add_rows(conn, [
        ("Aura Salon", "wellness_service", "Near KIIT Road, Patia, Bhubaneswar", 20.296, 85.825, 0.7),
        ("Chai Bar", "cafe", "KIIT Square, Bhubaneswar", 20.297, 85.826, 0.6),
        ("KIIT - Kalinga Institute of Industrial Technology", "college_university", "Patia, Bhubaneswar",
         20.355, 85.818, 0.97),
        ("ITER SOA University", "college_university", "Jagamara, Bhubaneswar", 20.2494, 85.7706, 0.95),
    ])
    conn.execute("INSERT INTO meta VALUES ('bbox', '85,20,86,21')")
    conn.commit()
    conn.close()
    return places_index.PlacesIndex(tmp_path)


@pytest.fixture()
def fresh(monkeypatch, tmp_path):
    """Our own data only, an empty response cache, and Photon considered up."""
    idx = _index(tmp_path)
    monkeypatch.setattr(app_mod, "get_places_index", lambda: idx)
    monkeypatch.setattr(app_mod, "_PHOTON_DOWN_UNTIL", 0.0)
    with app_mod._RESPONSE_CACHE_LOCK:
        app_mod._RESPONSE_CACHE.clear()
    return idx


def test_the_place_itself_comes_before_shops_that_mention_it(fresh):
    hits = fresh.search("kiit", limit=3, lat=20.296, lon=85.825)
    assert hits[0]["name"].startswith("KIIT")          # 7 km away, but its name matches
    assert {h["name"] for h in hits[1:]} == {"Aura Salon", "Chai Bar"}


def test_a_slow_outside_service_does_not_hold_up_the_search(fresh, monkeypatch):
    release = threading.Event()

    class SlowPhoton:
        def autocomplete_places(self, q, **k):
            release.wait(5)
            return [{"name": "KIIT University", "display_name": "KIIT University, Bhubaneswar",
                     "lat": 20.355, "lon": 85.82, "kind": "amenity=university"}]

    monkeypatch.setattr(app_mod, "get_osm_client", lambda: SlowPhoton())
    started = time.monotonic()
    res = app_mod.map_place_search(q="kiit uni", limit=6, lat=20.296, lon=85.825)
    assert time.monotonic() - started < 2.5                     # answered from our own data
    import json
    first = json.loads(res.body)
    assert first["places"]                                      # something useful already
    # Photon answers later; the same search now includes it.
    release.set()
    for _ in range(50):
        if not app_mod._PHOTON_PENDING:
            break
        time.sleep(0.05)
    again = json.loads(app_mod.map_place_search(q="kiit uni", limit=6, lat=20.296, lon=85.825).body)
    assert "KIIT University" in [p["name"] for p in again["places"]]


def test_a_service_that_does_not_answer_is_skipped_for_a_while(fresh, monkeypatch):
    calls = []

    class DeadPhoton:
        def autocomplete_places(self, q, **k):
            calls.append(q)
            return []

    monkeypatch.setattr(app_mod, "get_osm_client", lambda: DeadPhoton())
    monkeypatch.setattr(app_mod, "_PHOTON_SLOW_S", 0.0)       # any empty answer counts as "not answering"
    app_mod._suggest("zzz unknown", 6, 20.3, 85.8, False, budget_s=1.0)
    n = len(calls)
    assert n >= 1 and app_mod._PHOTON_DOWN_UNTIL > time.monotonic()
    app_mod._suggest("yyy other", 6, 20.3, 85.8, False, budget_s=1.0)
    assert len(calls) == n                                      # not asked again


def test_a_town_matching_only_an_old_name_is_dropped():
    hits = [
        {"name": "ITER SOA University", "lat": 20.25, "lon": 85.77, "kind": "amenity=university"},
        {"name": "Uetersen", "lat": 53.68, "lon": 9.66, "geonameid": 1, "feature_code": "PPL", "population": 18000},
    ]
    ranked = app_mod._rank_suggestions("iter", hits, 20.29, 85.82)
    assert [h["name"] for h in ranked] == ["ITER SOA University"]


def test_nearby_wins_a_half_typed_word_but_a_great_city_still_wins():
    iten = {"name": "Iten", "lat": 0.67, "lon": 35.5, "geonameid": 2, "feature_code": "PPL", "population": 42000}
    iter_ = {"name": "ITER SOA University", "lat": 20.25, "lon": 85.77, "kind": "amenity=university"}
    assert app_mod._rank_suggestions("ite", [iten, iter_], 20.29, 85.82)[0]["name"] == "ITER SOA University"
    paris = {"name": "Paris", "lat": 48.85, "lon": 2.35, "geonameid": 3, "feature_code": "PPLC", "population": 2_100_000}
    salon = {"name": "Paris Beauty Salon", "lat": 20.29, "lon": 85.82, "kind": "shop=beauty"}
    assert app_mod._rank_suggestions("paris", [salon, paris], 20.29, 85.82)[0]["name"] == "Paris"


@pytest.mark.parametrize("hit, zoom", [
    ({"feature_code": "PCLI"}, 5),
    ({"feature_code": "PPLC", "population": 2_100_000}, 11),
    ({"feature_code": "PPL", "population": 60_000}, 13),
    ({"feature_code": "PPL", "population": 900}, 14),
    ({"kind": "place=suburb"}, 15),
    ({"kind": "shop=cafe"}, 17),
])
def test_results_are_shown_at_a_zoom_that_fits_them(hit, zoom):
    assert app_mod._zoom_for(hit) == zoom


def test_the_page_waits_for_the_answer_when_enter_comes_first():
    js = (ROOT / "openalbedo/web/static/js/maps.js").read_text(encoding="utf-8")
    assert "wantFirst" in js and "shownFor !== q.value.trim()" in js   # never an older list
    assert "+s.zoom || 17" in js and "maxDuration" in js
    sdk = (ROOT / "openalbedo/web/static/js/openalbedo-maps.js").read_text(encoding="utf-8")
    assert 'map.once("idle"' in sdk and 'map.on("move"' in sdk           # no blank screen on long jumps
