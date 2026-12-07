"""Help the map: tasks, answers, agreement, points, open results and the API."""
import importlib
import random

import pytest

from openalbedo.engine import map_lookup
from openalbedo.ingestion.map_game import MapGame

BOX = (85.80, 20.28, 85.84, 20.31)  # west, south, east, north (Bhubaneswar)


@pytest.fixture()
def game(tmp_path):
    return MapGame(tmp_path / "game.db")


def test_a_new_spot_is_inside_the_area(game):
    t = game.task("p1", *BOX, rng=random.Random(1))
    assert t["question"] == "building" and t["answers"] == ["yes", "no", "unsure"]
    assert BOX[1] - 0.001 <= t["lat"] <= BOX[3] + 0.001 and BOX[0] - 0.001 <= t["lon"] <= BOX[2] + 0.001
    assert map_lookup.is_full(t["code"]) and len(t["code"]) == 11


def test_spots_others_started_come_first_and_not_twice(game):
    t = game.task("p1", *BOX, rng=random.Random(2))
    game.answer("p1", t["code"], "building", "no")
    assert game.task("p2", *BOX)["code"] == t["code"]          # someone else is asked the same spot
    assert game.task("p1", *BOX, rng=random.Random(3))["code"] != t["code"]  # but not p1 again


def test_a_building_leads_to_the_roof_question(game):
    t = game.task("p1", *BOX, rng=random.Random(4))
    out = game.answer("p1", t["code"], "building", "yes")
    assert out["next"]["question"] == "roof" and out["next"]["code"] == t["code"]
    assert "metal" in out["next"]["answers"]
    assert "next" not in game.answer("p1", game.task("p1", *BOX, rng=random.Random(5))["code"], "building", "no")


def test_agreement_needs_three_people_and_two_thirds(game):
    code = map_lookup.encode(20.29, 85.82)
    assert game.answer("a", code, "roof", "metal")["agreed"] is None
    assert game.answer("b", code, "roof", "concrete")["agreed"] is None
    assert game.answer("c", code, "roof", "metal")["agreed"] == "metal"
    # Answering again replaces your own answer instead of counting twice.
    game.answer("c", code, "roof", "concrete")
    assert game.answer("c", code, "roof", "metal")["agreed"] == "metal"
    unsure = map_lookup.encode(20.30, 85.83)
    for p in "xyz":
        last = game.answer(p, unsure, "building", "unsure")
    assert last["agreed"] is None                                 # "not sure" never becomes data


def test_points_reward_answers_that_others_agree_with(game):
    code = map_lookup.encode(20.29, 85.82)
    game.answer("a", code, "building", "yes")
    game.answer("b", code, "building", "yes")
    assert game.points("a") == 1                                  # two answers: no agreement yet
    game.answer("c", code, "building", "no")                      # 2 of 3 agree on yes
    assert game.points("a") == 3 and game.points("c") == 1


def test_results_are_open_geojson(game):
    code = map_lookup.encode(20.29, 85.82)
    for p in "abc":
        game.answer(p, code, "roof", "tiles")
    fc = game.results(*BOX)
    assert fc["type"] == "FeatureCollection" and "ODbL" in fc["licence"]
    (f,) = fc["features"]
    assert f["properties"] == {"plus_code": code, "question": "roof", "answer": "tiles", "answers": 3}


def test_bad_answers_are_refused(game):
    code = map_lookup.encode(20.29, 85.82)
    for args in [(code, "roof", "gold"), (code, "colour", "red"), ("7MJC9QX2+", "roof", "metal"), ("not a code!", "roof", "metal")]:
        with pytest.raises(ValueError):
            game.answer("a", *args)


def test_the_game_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    app_module = importlib.import_module("openalbedo.api.app")
    import openalbedo.ingestion.map_game as mg
    monkeypatch.setattr(mg, "_game", MapGame(tmp_path / "api.db"))
    client = TestClient(app_module.app)
    q = "west=85.80&south=20.28&east=85.84&north=20.31"
    t = client.get(f"/api/v1/map/game/task?{q}").json()
    res = client.post("/api/v1/map/game/answer", json={"code": t["code"], "question": "building", "answer": "yes"})
    assert res.status_code == 200 and res.json()["points"] == 1 and res.json()["next"]["question"] == "roof"
    assert client.post("/api/v1/map/game/answer", json={"code": t["code"], "question": "roof", "answer": "x"}).status_code == 422
    assert client.get("/api/v1/map/game/task?west=80&south=10&east=90&north=30").status_code == 422  # too big
    assert client.get(f"/api/v1/map/game/results?{q}").json()["features"] == []


def test_the_maps_page_has_the_game():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    html = (root / "openalbedo/web/templates/public/maps.html").read_text(encoding="utf-8")
    js = (root / "openalbedo/web/static/js/maps.js").read_text(encoding="utf-8")
    assert "data-mp-game-open" in html and "/api/v1/map/game/answer" in js
