"""A search for a kind of place finds the nearest ones of that kind."""
import importlib

import pytest

from openalbedo.engine import search_intent as si


@pytest.mark.parametrize("q, kind", [
    ("airport", "airport"), ("Hospitals near me", "hospital"), ("nearest petrol pump", "petrol pump"),
    ("ATM", "atm"), ("railway station", "railway station"), ("bus stand nearby", "bus stand"),
    ("medical store", "medical store"), ("temples", "temple"),
])
def test_kinds_are_recognised(q, kind):
    assert si.intent(q)[0] == kind


@pytest.mark.parametrize("q", ["AIIMS hospital", "Biju Patnaik airport", "hosp", "station square", "kiit"])
def test_names_are_left_to_the_name_search(q):
    assert si.intent(q) is None


class FakePlaces:
    def __init__(self, rows):
        self.rows = rows

    def near(self, lat, lon, radius_km, cats, min_conf):
        return [r for r in self.rows if r[1] in cats]


def test_nearest_first_and_openstreetmap_first_for_stations():
    rows = [
        ("Damanjodi Odisha Railway Station", "train_station", "", 20.292, 85.800, 0.6),   # an office, wrongly placed
        ("Bhubaneswar", "train_station", "", 20.267, 85.844, 0.95),                        # OpenStreetMap
        ("Mancheswar", "train_station", "", 20.316, 85.852, 0.95),
    ]
    hits = si.nearest_of_kind(FakePlaces(rows), "railway station", 20.29, 85.82)
    assert [h["name"] for h in hits] == ["Bhubaneswar", "Mancheswar"]
    assert "km" in hits[0]["display_name"]
    fuel = si.nearest_of_kind(FakePlaces([("Far Pump", "gas_station", "", 20.35, 85.82, 0.7),
                                          ("Near Pump", "gas_station", "", 20.291, 85.821, 0.7)]), "petrol pump", 20.29, 85.82)
    assert [h["name"] for h in fuel] == ["Near Pump", "Far Pump"]
    assert si.nearest_of_kind(FakePlaces(rows), "kiit", 20.29, 85.82) is None


def test_a_small_town_far_away_does_not_beat_the_local_place():
    app = importlib.import_module("openalbedo.api.app")
    hits = [
        {"name": "Patía", "lat": 2.07, "lon": -77.05, "geonameid": 1, "feature_code": "PPL", "population": 37781},
        {"name": "Patia", "lat": 20.348, "lon": 85.841, "kind": "railway=halt"},
    ]
    assert app._rank_suggestions("patia", hits, 20.29, 85.82)[0]["lat"] == 20.348


def test_a_name_and_a_kind():
    assert si.named_kind("bhubaneswar railway station")[0] == "bhubaneswar"
    assert si.named_kind("biju patnaik airport")[0] == "biju patnaik"
    assert si.named_kind("railway station") is None and si.named_kind("aiims") is None
