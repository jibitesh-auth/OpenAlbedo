"""How sure the city figures are: run the room model many times with every uncertain input varied.

Each run ("draw") picks one plausible value for every input we do not know exactly, applies it
to the whole sample of buildings, and records the city means. The 5th to 95th percentile of the
draws is the range we publish next to each figure.

What is varied, and why that much:

    roof albedo, all roofs      +-0.03 (1 sigma): Sentinel-2 broadband albedo against
                                ground albedometers (Bonafoni and Sekertekin, 2020)
    coating ageing              0 to 0.15 lost from the coated albedo: dirt and weathering
                                over the first years (Cool Roof Rating Council: initial
                                against three-year aged reflectance)
    outdoor air                 +-0.8 °C (1 sigma): our estimate of ERA5 against city stations
    sunlight                    x 0.9 to 1.1
    roof to outdoor air         7 to 15 W/m²K: still air to a steady breeze
    hot ceiling to room air     1.5 to 3.0 W/m²K: no fan to a ceiling fan
    air changes an hour         x 0.6 to 1.5 of each roof type's value: windows shut or open
    roof conductance            x 0.8 to 1.25
    people and appliances       3 to 10 W/m²
    metal roofs                 0 to 12 % of buildings: the Landsat estimate is 5.7 %
    city air cooling            1.5 to 4.5 °C for the whole city's albedo rising by 1 (0.15 to
                                0.45 °C for 0.1); the review by Santamouris (2014, Solar
                                Energy 103) finds about 0.3 °C for every 0.1.

The field check (16 Ahmedabad homes) is separate: it says how far the model itself is from
measured rooms, whatever the inputs.
"""
from __future__ import annotations

import contextlib
import dataclasses
from typing import Dict, Iterator, List, Sequence

import numpy as np

from openalbedo.core import heat_dose

METAL = "Corrugated Industrial Metal"
CITY_COOLING_PER_ALBEDO = 4.0   # °C, the value the city report uses (openalbedo/ingestion/overture.py)


@dataclasses.dataclass(frozen=True)
class Draw:
    albedo_offset: float = 0.0
    coating_loss: float = 0.0
    air_offset_c: float = 0.0
    sun_scale: float = 1.0
    h_out: float = heat_dose.H_CONV_OUT
    h_ceiling: float = heat_dose.H_CEILING_AIR
    ach_scale: float = 1.0
    k_scale: float = 1.0
    q_internal: float = heat_dose.Q_INTERNAL
    metal_share: float = 0.0
    city_k: float = CITY_COOLING_PER_ALBEDO


NOMINAL = Draw()


def draw(rng: np.random.Generator) -> Draw:
    return Draw(
        albedo_offset=float(rng.normal(0.0, 0.03)),
        coating_loss=float(rng.uniform(0.0, 0.15)),
        air_offset_c=float(rng.normal(0.0, 0.8)),
        sun_scale=float(rng.uniform(0.9, 1.1)),
        h_out=float(rng.uniform(7.0, 15.0)),
        h_ceiling=float(rng.uniform(1.5, 3.0)),
        ach_scale=float(np.exp(rng.uniform(np.log(0.6), np.log(1.5)))),
        k_scale=float(np.exp(rng.uniform(np.log(0.8), np.log(1.25)))),
        q_internal=float(rng.uniform(3.0, 10.0)),
        metal_share=float(rng.uniform(0.0, 0.12)),
        city_k=float(rng.uniform(1.5, 4.5)),
    )


@contextlib.contextmanager
def model_set_to(d: Draw) -> Iterator[None]:
    """The room model's constants changed for one draw, and put back afterwards."""
    saved = {k: getattr(heat_dose, k) for k in ("H_CONV_OUT", "H_CEILING_AIR", "Q_INTERNAL", "BUILDS", "DEFAULT_BUILD")}
    builds = {name: dataclasses.replace(b, ach=b.ach * d.ach_scale, k_roof=b.k_roof * d.k_scale)
              for name, b in saved["BUILDS"].items()}
    try:
        heat_dose.H_CONV_OUT = d.h_out
        heat_dose.H_CEILING_AIR = d.h_ceiling
        heat_dose.Q_INTERNAL = d.q_internal
        heat_dose.BUILDS = builds
        heat_dose.DEFAULT_BUILD = builds["Reinforced Concrete Slab"]
        yield
    finally:
        for k, v in saved.items():
            setattr(heat_dose, k, v)


def weather_for(spell: Dict[str, List[float]], d: Draw) -> Dict[str, List[float]]:
    return {"t": [t + d.air_offset_c for t in spell["t"]], "rh": list(spell["rh"]),
            "ghi": [g * d.sun_scale for g in spell["ghi"]]}


def run_draw(spell, albedo, target, material, svf, blocked, d: Draw, rng: np.random.Generator,
             spinup_hours: int = 48) -> Dict[str, float]:
    """City means for one draw: room peak bare and coated, and the relief."""
    alb = np.asarray(albedo, float) + d.albedo_offset
    tgt = np.maximum(alb, np.asarray(target, float) - d.coating_loss)
    mats = np.asarray(material, dtype=object).copy()
    if d.metal_share > 0:
        mats[rng.random(mats.size) < d.metal_share] = METAL
    blocked = np.asarray(blocked, bool)
    w = weather_for(spell, d)
    with model_set_to(d):
        base = heat_dose.simulate(w, alb, mats, svf, coated=False, spinup_hours=spinup_hours)
        cool = heat_dose.simulate(w, np.where(blocked, alb, tgt), mats, svf, coated=True, spinup_hours=spinup_hours)
    t_cool = np.where(blocked, base["t_peak"], cool["t_peak"])
    wb_cool = np.where(blocked, base["wb_peak"], cool["wb_peak"])
    ok = ~blocked
    return {
        "mean_baseline_t_in_c": float(base["t_peak"].mean()),
        "mean_cooled_t_in_c": float(t_cool.mean()),
        "mean_indoor_dry_bulb_relief_c": float((base["t_peak"] - t_cool)[ok].mean()),
        "mean_indoor_wet_bulb_relief_c": float((base["wb_peak"] - wb_cool)[ok].mean()),
    }


def city_cooling(albedo, target, area, blocked, city_area_m2: float, d: Draw) -> float:
    """Citywide air cooling (Scenario I) for one draw: k times the city's mean albedo rise."""
    alb = np.asarray(albedo, float) + d.albedo_offset
    tgt = np.asarray(target, float) - d.coating_loss
    ok = ~np.asarray(blocked, bool)
    gain = np.asarray(area, float)[ok] * np.maximum(0.0, tgt[ok] - alb[ok])
    return float(d.city_k * gain.sum() / city_area_m2)


def ranges(values: Sequence[Dict[str, float]], low: float = 5.0, high: float = 95.0) -> Dict[str, List[float]]:
    """{figure: [5th, 95th percentile]} over the draws."""
    keys = values[0].keys()
    return {k: [float(np.percentile([v[k] for v in values], low)), float(np.percentile([v[k] for v in values], high))]
            for k in keys}
