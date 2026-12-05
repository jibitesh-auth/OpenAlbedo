"""Room temperatures from the heat network (core/heat_dose.py) against indoor loggers in real homes.

The only roof-by-roof indoor measurements from Indian homes we have found are 16 slum homes
in Ahmedabad, October 2017 (data/validation/field/ahmedabad_slum_loggers_2017.json). The
weather for that week comes from ERA5 (Open-Meteo archive, free). Each roof type is run
through that week and the 10:00-17:00 mean is compared with what was measured.

    python scripts/check_against_field_loggers.py

Writes data/validation/field/ahmedabad_slum_loggers_2017_result.json.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

import numpy as np
import requests

from openalbedo.core import heat_dose

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "validation" / "field" / "ahmedabad_slum_loggers_2017.json"


def weather(lat, lon, start, end):
    cache = DATA.with_name(f"era5_{lat}_{lon}_{start}_{end}.json")
    if not cache.exists():
        r = requests.get("https://archive-api.open-meteo.com/v1/archive", timeout=60, params={
            "latitude": lat, "longitude": lon, "start_date": start, "end_date": end, "timezone": "auto",
            "hourly": "temperature_2m,relative_humidity_2m,shortwave_radiation"})
        r.raise_for_status()
        cache.write_text(r.text, encoding="utf-8")
    h = json.loads(cache.read_text(encoding="utf-8"))["hourly"]
    return {"t": h["temperature_2m"], "rh": h["relative_humidity_2m"], "ghi": h["shortwave_radiation"]}


def main():
    study = json.loads(DATA.read_text(encoding="utf-8"))
    # Two days of spin-up before the first logger day.
    from datetime import date, timedelta
    first = date.fromisoformat(study["period"]["start"])
    w = weather(study["place"]["lat"], study["place"]["lon"], (first - timedelta(days=2)).isoformat(), study["period"]["end"])
    w["t"].append(w["t"][-1]); w["rh"].append(w["rh"][-1]); w["ghi"].append(w["ghi"][-1])

    lo, hi = study["window_hours"]
    rows = []
    for name, m in study["measured_mean_c"].items():
        # Re-run with a short trace: room temperature every 5 minutes for the logger days.
        r = _trace(w, m["albedo"], m["material"], bool(m.get("coated")))
        hours = np.arange(len(r)) * heat_dose.STEP_S / 3600.0
        win = ((hours % 24) >= lo) & ((hours % 24) < hi)
        modelled = float(r[win].mean())
        measured = statistics.mean(m["values"])
        rows.append({"roof": name, "measured_c": round(measured, 2), "modelled_c": round(modelled, 2),
                     "error_c": round(modelled - measured, 2)})
    ta = np.array(w["t"][48:])
    hrs = np.arange(len(ta)) % 24
    out_mean = float(ta[(hrs >= lo) & (hrs < hi)].mean())
    errs = np.array([x["error_c"] for x in rows])
    result = {"study": study["doi"], "outdoor_mean_c": round(out_mean, 2), "rows": rows,
              "rmse_c": round(float(np.sqrt((errs ** 2).mean())), 2), "bias_c": round(float(errs.mean()), 2)}
    out = DATA.with_name(DATA.stem + "_result.json")
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


def _trace(w, albedo, material, coated):
    """The room's operative temperature through the logger days (after the two-day spin-up)."""
    return heat_dose.operative_trace(w, [albedo], [material], [1.0], coated=coated)[:, 0]


if __name__ == "__main__":
    main()
