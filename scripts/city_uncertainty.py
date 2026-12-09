"""Ranges for the Bhubaneswar figures: the room model run many times with every uncertain input varied.

A random sample of buildings goes through the recorded heatwave once per draw (see
openalbedo/core/uncertainty.py for what is varied and by how much). The 5th to 95th percentile
of the draws is written next to each figure in data/bhubaneswar_citywide_report.json, under
"uncertainty". The citywide air cooling uses every building, since it needs no room model.

    python scripts/city_uncertainty.py                 # 120 draws, 3,000 buildings, a few minutes
    python scripts/city_uncertainty.py --draws 400 --sample 8000
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openalbedo.core import uncertainty as U  # noqa: E402
from openalbedo.ingestion.climate import local_design_afternoon  # noqa: E402

ENRICHED = ROOT / "data" / "bhubaneswar_overture_enriched.parquet"
REPORT = ROOT / "data" / "bhubaneswar_citywide_report.json"
FIELD = ROOT / "data" / "validation" / "field" / "ahmedabad_slum_loggers_2017_result.json"


def col(tbl, name):
    return np.asarray(tbl[name].to_numpy(zero_copy_only=False), dtype=float)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--draws", type=int, default=120)
    ap.add_argument("--sample", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    t0 = time.time()

    clim = local_design_afternoon(20.27, 85.83, timeout=60)
    if not clim or not clim.get("spell"):
        raise SystemExit("Could not load Bhubaneswar's recorded heatwave (ERA5). Try again.")
    spell = clim["spell"]
    spin = int(spell.get("spinup_hours", 48))

    tbl = pq.read_table(ENRICHED)
    mats = np.asarray(tbl["material"].to_pylist(), dtype=object)
    alb, tgt, svf, area = col(tbl, "albedo_surface"), col(tbl, "albedo_target"), col(tbl, "svf"), col(tbl, "area_m2")
    blocked = np.asarray(tbl["is_canyon_gated"].to_pylist(), bool) | np.asarray(tbl["is_paint_blocked"].to_pylist(), bool)
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    city_area_m2 = float(report["city_boundary_area_km2"]) * 1e6

    rng = np.random.default_rng(a.seed)
    pick = rng.choice(alb.size, size=min(a.sample, alb.size), replace=False)
    args = (spell, alb[pick], tgt[pick], mats[pick], svf[pick], blocked[pick])

    central = U.run_draw(*args, U.NOMINAL, rng, spinup_hours=spin)
    draws, cooling = [], []
    for i in range(a.draws):
        d = U.draw(rng)
        draws.append(U.run_draw(*args, d, rng, spinup_hours=spin))
        cooling.append(U.city_cooling(alb, tgt, area, blocked, city_area_m2, d))
        print(f"  draw {i + 1}/{a.draws}", end="\r", flush=True)
    print()

    # The sample's nominal mean differs a little from the whole city's; shift the ranges by that.
    sv = report["safety_and_vulnerability"]
    out = {}
    for k, (lo, hi) in U.ranges(draws).items():
        shift = float(sv[k]) - central[k]
        out[k] = [round(lo + shift, 2), round(hi + shift, 2)]
    out["citywide_ambient_cooling_c"] = [round(float(np.percentile(cooling, 5)), 3), round(float(np.percentile(cooling, 95)), 3)]

    field = json.loads(FIELD.read_text(encoding="utf-8")) if FIELD.exists() else {}
    report["uncertainty"] = {
        "range": "5th to 95th percentile",
        "draws": a.draws,
        "buildings_per_draw": int(pick.size),
        "ranges": out,
        "varied": ["roof albedo +-0.03", "coating ageing 0-0.15", "outdoor air +-0.8 °C", "sunlight +-10 %",
                   "roof-to-air 7-15 W/m²K", "ceiling-to-room 1.5-3 W/m²K", "air changes x0.6-1.5",
                   "roof conductance x0.8-1.25", "people and appliances 3-10 W/m²", "metal roofs 0-12 %",
                   "city air cooling 1.5-4.5 °C per unit albedo"],
        "field_check": {"homes": "16 homes, Ahmedabad, 2017 (doi:10.4103/ijoem.IJOEM_120_19)",
                        "rmse_c": field.get("rmse_c"), "bias_c": field.get("bias_c")},
        "how": "openalbedo/core/uncertainty.py, scripts/city_uncertainty.py",
    }
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Done in {time.time() - t0:.0f} s")
    for k, v in out.items():
        print(f"  {k}: {sv.get(k, report['scenarios']['Scenario_I_Universal_Adoption'].get(k))} ({v[0]} to {v[1]})")


if __name__ == "__main__":
    main()
