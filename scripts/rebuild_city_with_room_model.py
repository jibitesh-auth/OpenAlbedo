"""Re-run every Bhubaneswar building through the day-and-night room model.

The city report was made with the old steady-afternoon model at a fixed 41.5 °C and 55 %
humidity (outdoor wet-bulb 32.75 °C, beyond Bhubaneswar's records), which put the mean room
at 49.3 °C. This uses the model checked against indoor loggers, driven by the city's own
worst recorded heatwave (ERA5, 2021-2025), and rewrites:

    data/bhubaneswar_overture_enriched.parquet   room columns
    data/bhubaneswar_citywide_report.json        room and wet-bulb figures

    python scripts/rebuild_city_with_room_model.py
    python scripts/build_landing_city.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openalbedo.core import heat_dose  # noqa: E402
from openalbedo.cuda.accelerator import wet_bulb_scalar  # noqa: E402
from openalbedo.ingestion.climate import local_design_afternoon  # noqa: E402

ENRICHED = ROOT / "data" / "bhubaneswar_overture_enriched.parquet"
REPORT = ROOT / "data" / "bhubaneswar_citywide_report.json"
CHUNK = 20_000
METAL = "Corrugated Industrial Metal"


def run(spell, albedo, material, svf, coated):
    keys = ("t_peak", "wb_peak", "t_night_min", "dose", "hours_wb28")
    out = {k: np.empty(albedo.size) for k in keys}
    for a in range(0, albedo.size, CHUNK):
        b = min(albedo.size, a + CHUNK)
        r = heat_dose.simulate(spell, albedo[a:b], material[a:b], svf[a:b], coated=coated)
        for k in keys:
            out[k][a:b] = r[k]
        print(f"  {b:,}/{albedo.size:,}", end="\r", flush=True)
    print()
    return out


def main():
    t0 = time.time()
    clim = local_design_afternoon(20.27, 85.83, timeout=60)
    if not clim or not clim.get("spell"):
        raise SystemExit("Could not load Bhubaneswar's recorded heatwave (ERA5). Try again.")
    spell = clim["spell"]
    spin = int(spell.get("spinup_hours", 48))
    t = np.asarray(spell["t"][spin:]); rh = np.asarray(spell["rh"][spin:])
    i = int(np.argmax(t))
    print(f"Heatwave from {spell.get('start')}, {spell.get('days')} days, peak {t[i]:.1f} °C at {rh[i]:.0f} %")

    tbl = pq.read_table(ENRICHED)
    mats = np.asarray(tbl["material"].to_pylist())
    alb = np.asarray(tbl["albedo_surface"].to_numpy(zero_copy_only=False), dtype=float)
    tgt = np.asarray(tbl["albedo_target"].to_numpy(zero_copy_only=False), dtype=float)
    svf = np.asarray(tbl["svf"].to_numpy(zero_copy_only=False), dtype=float)
    blocked = np.asarray(tbl["is_canyon_gated"].to_pylist(), dtype=bool) | np.asarray(tbl["is_paint_blocked"].to_pylist(), dtype=bool)
    area = np.asarray(tbl["area_m2"].to_numpy(zero_copy_only=False), dtype=float)

    print("Roofs as mapped (concrete unless tagged)")
    base = run(spell, alb, mats, svf, False)
    print("Same roofs, coated")
    cool = run(spell, np.where(blocked, alb, tgt), mats, svf, True)
    for k in cool:
        cool[k] = np.where(blocked, base[k], cool[k])
    print("If every roof were metal sheet (the range the concrete assumption hides)")
    metal = run(spell, alb, np.full(alb.size, METAL), svf, False)

    relief_t = base["t_peak"] - cool["t_peak"]
    relief_wb = base["wb_peak"] - cool["wb_peak"]
    cols = {
        "t_in_base_c": base["t_peak"], "t_in_cool_c": cool["t_peak"],
        "t_wb_base_c": base["wb_peak"], "t_wb_cool_c": cool["wb_peak"],
        "relief_t_in_c": relief_t, "relief_t_wb_c": relief_wb,
    }
    for name, values in cols.items():
        tbl = tbl.set_column(tbl.column_names.index(name), name, pa.array(np.round(values, 2)))
    extra = {"t_night_min_base_c": base["t_night_min"], "dose_base_ch": base["dose"], "dose_cool_ch": cool["dose"],
             "t_in_base_if_metal_c": metal["t_peak"]}
    for name, values in extra.items():
        arr = pa.array(np.round(values, 2))
        tbl = tbl.set_column(tbl.column_names.index(name), name, arr) if name in tbl.column_names else tbl.append_column(name, arr)
    pq.write_table(tbl, ENRICHED, compression="zstd")

    report = json.loads(REPORT.read_text(encoding="utf-8"))
    eligible = ~blocked
    n10 = max(1, int(round(0.1 * eligible.sum())))
    worst = np.where(eligible)[0][np.argsort(-base["wb_peak"][eligible])[:n10]]
    r2 = lambda v: round(float(v), 2)  # noqa: E731
    report["meteorological_conditions"] = {
        "t_amb_c": r2(t[i]), "rh_amb_percent": r2(rh[i]), "t_wb_amb_c": r2(wet_bulb_scalar(float(t[i]), float(rh[i]))),
        "spell_start": spell.get("start"), "spell_days": spell.get("days"),
        "basis": "Worst recorded heatwave 2021-2025, ERA5 via Open-Meteo; room peak over the whole spell",
    }
    sv = report.setdefault("safety_and_vulnerability", {})
    sv.update({
        "buildings_exceeding_32c_twb": int((base["wb_peak"] >= 32.0).sum()),
        "buildings_exceeding_34c_twb": int((base["wb_peak"] >= 34.0).sum()),
        "buildings_exceeding_28c_twb": int((base["wb_peak"] >= 28.0).sum()),
        "mean_baseline_t_in_c": r2(base["t_peak"].mean()),
        "mean_cooled_t_in_c": r2(cool["t_peak"].mean()),
        "mean_indoor_dry_bulb_relief_c": r2(relief_t[eligible].mean()),
        "mean_indoor_wet_bulb_relief_c": r2(relief_wb[eligible].mean()),
        "mean_night_min_t_in_c": r2(base["t_night_min"].mean()),
        "mean_baseline_t_in_if_all_metal_c": r2(metal["t_peak"].mean()),
        "heat_dose_base_million_ch": r2(base["dose"].sum() / 1e6),
        "heat_dose_cool_million_ch": r2(cool["dose"].sum() / 1e6),
        "roof_type_note": "Roof type is concrete unless mapped; the all-metal figure shows the range.",
    })
    for k in [k for k in sv if k.startswith("metal_roof_mean_")]:
        sv.pop(k)
    s3 = report.get("scenarios", {}).get("Scenario_III_Top10_WetBulb_Equity")
    if s3 is not None:
        s3["mean_target_twb_relief_c"] = r2(relief_wb[worst].mean())
        s3["mean_target_t_in_relief_c"] = r2(relief_t[worst].mean())
    report["room_model"] = {
        "name": "four-node day-and-night room network (openalbedo/core/heat_dose.py)",
        "field_check": "Ahmedabad homes with indoor loggers, RMSE 1.02 °C (doi:10.4103/ijoem.IJOEM_120_19)",
        "indoor_moisture": f"{heat_dose.MOISTURE_KG_PER_M2_DAY} kg per m² floor a day",
    }
    report.setdefault("performance", {})["room_model_seconds"] = round(time.time() - t0, 1)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Done in {time.time() - t0:.0f} s. Mean room {sv['mean_baseline_t_in_c']} -> {sv['mean_cooled_t_in_c']} °C; "
          f"if all metal {sv['mean_baseline_t_in_if_all_metal_c']} °C; indoor wet-bulb >= 32 °C: {sv['buildings_exceeding_32c_twb']:,}")


if __name__ == "__main__":
    main()
