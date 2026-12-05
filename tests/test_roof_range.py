"""When the map does not record a roof's material, the answer shows the metal-sheet range too."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openalbedo.api.app import app

PARQUET = Path(__file__).resolve().parents[1] / "data" / "bhubaneswar_overture_buildings.parquet"


@pytest.mark.skipif(not PARQUET.exists(), reason="local Bhubaneswar footprints not present")
def test_assumed_roofs_carry_a_metal_alternative(monkeypatch):
    monkeypatch.setenv("OPENALBEDO_LEARNING", "0")
    import openalbedo.api.app as _  # noqa: F401
    import sys
    monkeypatch.setattr(sys.modules["openalbedo.api.app"], "_add_heat_dose", lambda *a, **k: None)
    r = TestClient(app).post("/api/v1/explore/area", json={
        "min_lon": 85.832, "min_lat": 20.236, "max_lon": 85.834, "max_lat": 20.238,
        "max_buildings": 20, "use_live_sentinel2": False})
    assert r.status_code == 200
    props = [f["properties"] for f in r.json()["features"]]
    assumed = [p for p in props if not p["material_tagged"] and p["material"] == "Reinforced Concrete Slab"]
    assert assumed
    for p in assumed:
        assert p["alt_material"] == "Corrugated Industrial Metal"
        assert p["t_in_base_alt"] > p["t_in_base"]          # thin metal heats the room more at 2 pm
    for p in props:
        if p["material_tagged"]:
            assert "t_in_base_alt" not in p
