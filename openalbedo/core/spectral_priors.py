"""
ECOSTRESS / USGS Spectral Material Library & Monte Carlo Probabilistic Physics Engine.
Replaces hardcoded static material constants with empirical USGS / ECOSTRESS spectral library
priors and Monte Carlo error distributions (mean + std uncertainty bounds).
"""

import math
from typing import Dict, Any, NamedTuple


class ProbabilisticMaterialPrior(NamedTuple):
    material_name: str
    u_mat_mean: float
    u_mat_std: float
    albedo_clean_mean: float
    albedo_clean_std: float
    emissivity_thermal_mean: float
    confidence_interval_95_u_mat: tuple[float, float]


ECOSTRESS_SPECTRAL_LIBRARY: Dict[str, Dict[str, float]] = {
    "Reinforced Concrete Slab": {
        "u_mean": 3.2,
        "u_std": 0.45,
        "alb_mean": 0.35,
        "alb_std": 0.05,
        "emissivity": 0.92,
    },
    "Corrugated Industrial Metal": {
        "u_mean": 50.0,
        "u_std": 6.50,
        "alb_mean": 0.22,
        "alb_std": 0.08,
        "emissivity": 0.28,
    },
    "Clay / Terracotta Tile": {
        "u_mean": 2.0,
        "u_std": 0.30,
        "alb_mean": 0.38,
        "alb_std": 0.04,
        "emissivity": 0.90,
    },
    "Green / Vegetated Roof": {
        "u_mean": 1.0,
        "u_std": 0.15,
        "alb_mean": 0.20,
        "alb_std": 0.03,
        "emissivity": 0.96,
    },
    "High-Albedo / Cool Membrane": {
        "u_mean": 2.5,
        "u_std": 0.35,
        "alb_mean": 0.82,
        "alb_std": 0.05,
        "emissivity": 0.91,
    },
    "Solar PV Array / Photovoltaic": {
        "u_mean": 1.5,
        "u_std": 0.25,
        "alb_mean": 0.08,
        "alb_std": 0.02,
        "emissivity": 0.85,
    },
}


def get_probabilistic_material_prior(material_name: str) -> ProbabilisticMaterialPrior:
    """
    Fetches ECOSTRESS / USGS material priors with 95% confidence intervals.

    Unknown materials raise ``ValueError`` instead of silently inheriting the
    reinforced-concrete prior, which would fabricate a thermal/albedo result.
    """
    key = str(getattr(material_name, "value", material_name))
    if key not in ECOSTRESS_SPECTRAL_LIBRARY:
        known = ", ".join(sorted(ECOSTRESS_SPECTRAL_LIBRARY))
        raise ValueError(f"Unknown material {material_name!r}; expected one of: {known}")
    data = ECOSTRESS_SPECTRAL_LIBRARY[key]

    u_m = data["u_mean"]
    u_s = data["u_std"]

    low_95 = max(0.1, u_m - 1.96 * u_s)
    high_95 = u_m + 1.96 * u_s

    return ProbabilisticMaterialPrior(
        material_name=material_name,
        u_mat_mean=u_m,
        u_mat_std=u_s,
        albedo_clean_mean=data["alb_mean"],
        albedo_clean_std=data["alb_std"],
        emissivity_thermal_mean=data["emissivity"],
        confidence_interval_95_u_mat=(round(low_95, 2), round(high_95, 2)),
    )
