"""Day-and-night heat dose model (core/heat_dose.py) and the worst-spell picker."""
import math

import numpy as np

from openalbedo.core import heat_dose
from openalbedo.ingestion.climate import worst_spell

METAL, CONCRETE = "Corrugated Industrial Metal", "Reinforced Concrete Slab"


def _days(n, t_day=40.0, t_night=30.0, rh=55.0, sun=900.0):
    """n days of a smooth daily cycle, starting at midnight, plus the closing midnight hour."""
    t, h, g = [], [], []
    for k in range(24 * n + 1):
        hr = k % 24
        t.append(t_night + (t_day - t_night) * max(0.0, math.sin(math.pi * (hr - 6) / 16)) if 6 <= hr <= 22 else t_night)
        h.append(rh)
        g.append(sun * max(0.0, math.sin(math.pi * (hr - 6) / 12)))
    return {"t": t, "rh": h, "ghi": g}


def test_metal_is_warmer_by_day_concrete_by_night():
    # What loggers in real homes show (Vellingiri et al. 2020): tin rooms are the warmer ones
    # in the afternoon, slab rooms hold the heat into the night.
    w = _days(5)
    trace = heat_dose.operative_trace(w, [0.3, 0.3], [METAL, CONCRETE], [1.0, 1.0])
    hours = (np.arange(trace.shape[0]) * heat_dose.STEP_S / 3600.0) % 24
    afternoon = (hours >= 10) & (hours < 17)
    assert trace[afternoon, 0].mean() > trace[afternoon, 1].mean() + 0.5
    r = heat_dose.simulate(w, [0.3, 0.3], [METAL, CONCRETE], [1.0, 1.0])
    assert r["t_night_min"][1] > r["t_night_min"][0]


def test_rooms_stay_within_a_few_degrees_of_the_outdoor_air():
    # The earlier three-node network put tin rooms 25 °C above the air. Measured rooms are
    # within a few degrees of it; the hottest roof surface is not the room.
    r = heat_dose.simulate(_days(5, t_day=40.0), [0.3, 0.3], [METAL, CONCRETE], [1.0, 1.0])
    assert (r["t_peak"] < 40.0 + 6.0).all()
    assert r["t_roof_peak"][0] > 65.0  # the sheet itself is very hot


def test_no_sun_no_wind_settles_near_outdoor_air():
    # Constant 30 °C, no sun: the room ends a little above the air (internal gains, a cool sky).
    w = {"t": [30.0] * 121, "rh": [50.0] * 121, "ghi": [0.0] * 121}
    r = heat_dose.simulate(w, [0.3], [CONCRETE], [1.0])
    assert 28.0 < r["t_night_min"][0] < 32.0
    assert np.isfinite(r["dose"]).all()


def test_worst_spell_finds_the_humid_heatwave():
    times, temp, rh, sw = [], [], [], []
    for d in range(30):
        hot = 12 <= d <= 14
        for hr in range(24):
            times.append(f"2024-05-{d + 1:02d}T{hr:02d}:00" if d < 31 else "")
            temp.append(38.0 if hot and 10 <= hr <= 17 else 30.0)
            rh.append(70.0 if hot else 40.0)
            sw.append(800.0 if 8 <= hr <= 16 else 0.0)
    spell = worst_spell({"time": times, "temperature_2m": temp, "relative_humidity_2m": rh, "shortwave_radiation": sw})
    assert spell["start"] == "2024-05-13"
    assert len(spell["t"]) == 24 * 5 + 1 and spell["spinup_hours"] == 48


def test_field_loggers_in_ahmedabad_are_reproduced():
    # data/validation/field: 16 homes, October 2017. Weather cached beside it, so no network.
    import json
    from pathlib import Path
    field = Path(__file__).resolve().parents[1] / "data" / "validation" / "field"
    h = json.loads((field / "era5_23.03_72.58_2017-10-02_2017-10-10.json").read_text(encoding="utf-8"))["hourly"]
    w = {"t": h["temperature_2m"] + h["temperature_2m"][-1:], "rh": h["relative_humidity_2m"] + h["relative_humidity_2m"][-1:],
         "ghi": h["shortwave_radiation"] + h["shortwave_radiation"][-1:]}
    study = json.loads((field / "ahmedabad_slum_loggers_2017.json").read_text(encoding="utf-8"))
    errors = []
    for m in study["measured_mean_c"].values():
        tr = heat_dose.operative_trace(w, [m["albedo"]], [m["material"]], [1.0], coated=bool(m.get("coated")))[:, 0]
        hours = (np.arange(len(tr)) * heat_dose.STEP_S / 3600.0) % 24
        errors.append(tr[(hours >= 10) & (hours < 17)].mean() - sum(m["values"]) / len(m["values"]))
    assert math.sqrt(sum(e * e for e in errors) / len(errors)) < 1.5
