"""Outside the roof: surface temperature and heat given to the street air."""
from openalbedo.core.outdoor import roof_outdoor_heat


def test_bright_roof_is_cooler_and_heats_the_air_less():
    dark = roof_outdoor_heat(albedo=0.15, i_solar=920, cos_theta_z=0.95, t_amb=41.5)
    bright = roof_outdoor_heat(albedo=0.75, i_solar=920, cos_theta_z=0.95, t_amb=41.5)
    assert dark.t_surface > bright.t_surface > 41.5
    assert dark.heat_to_air > bright.heat_to_air > 0
    # (1 - 0.15) * 920 * 0.95 / (10.5 + 5.2) = 47.3 K above the air
    assert abs(dark.t_surface - (41.5 + 0.85 * 920 * 0.95 / 15.7)) < 1e-9
    assert abs(dark.heat_to_air - 10.5 * (dark.t_surface - 41.5)) < 1e-9


def test_no_sun_means_air_temperature():
    night = roof_outdoor_heat(albedo=0.2, i_solar=0, cos_theta_z=0.0, t_amb=30.0)
    assert night.t_surface == 30.0 and night.heat_to_air == 0.0


def test_bad_inputs_fall_back_safely():
    r = roof_outdoor_heat(albedo=float("nan"), i_solar=float("inf"), cos_theta_z=2.0, t_amb=35.0)
    assert r.t_surface >= 35.0


def test_design_afternoons_from_hourly_history():
    from openalbedo.ingestion.climate import design_afternoon
    import math
    times, temp, rh, sw = [], [], [], []
    for d in range(730):  # two synthetic years: hot dry April, humid June
        day = f"{2021 + d // 365}-{1 + (d % 365) // 31 % 12:02d}-{1 + (d % 365) % 28:02d}"
        season = math.sin(2 * math.pi * (d % 365) / 365)
        for h in range(24):
            times.append(f"{day}T{h:02d}:00")
            temp.append(30 + 8 * season if h == 14 else 25)
            rh.append(80 - 40 * season if h == 14 else 70)
            sw.append(900 if h == 12 else 0)
    out = design_afternoon({"time": times, "temperature_2m": temp, "relative_humidity_2m": rh, "shortwave_radiation": sw}, 20.0)
    hot, humid = out["hottest"], out["humid"]
    assert hot["t_amb"] >= humid["t_amb"] and humid["rh_amb"] >= hot["rh_amb"]
    assert humid["wet_bulb"] >= hot["wet_bulb"] - 0.5
    assert 100 <= hot["i_solar"] <= 1400 and 1 <= hot["day_of_year"] <= 366


def test_climate_endpoint_handles_upstream_failure(monkeypatch):
    import sys
    import requests
    from fastapi.testclient import TestClient
    APP = sys.modules.get("openalbedo.api.app") or __import__("openalbedo.api.app", fromlist=["app"])
    def boom(lat, lon):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(APP, "local_design_afternoon", boom)
    r = TestClient(APP.app).get("/api/v1/explore/climate?lat=20.3&lon=85.8")
    assert r.status_code == 502 and "down" not in r.text
