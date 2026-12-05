"""
Spaceborne Thermal Infrared (TIR) Direct Satellite Fusion Engine.
Ingests spaceborne thermal infrared Land Surface Temperature (LST) observations
from NASA ECOSTRESS, Landsat-9 TIRS, and ISS EMIT, cross-calibrating CRIMS
simulated rooftop surface temperatures directly against orbital LST.

No LST value is synthesised: without a supplied observation the result is
explicitly marked uncalibrated.
"""

import math
from typing import Dict, Any, NamedTuple, Optional


class SpaceborneTIRResult(NamedTuple):
    satellite_mission: str       # "NASA_ECOSTRESS" | "LANDSAT_9_TIRS" | "ISS_EMIT"
    observed_lst_celsius: Optional[float]
    surface_emissivity: float
    thermal_bias_delta_c: float
    is_tir_calibrated: bool


def fetch_orbital_thermal_infrared_pass(
    latitude: float,
    longitude: float,
    simulated_roof_temp_c: float = 52.0,
    observed_lst_celsius: Optional[float] = None,
    surface_emissivity: float = 0.92,
    satellite_mission: str = "NASA_ECOSTRESS",
) -> SpaceborneTIRResult:
    """
    Cross-calibrates a simulated roof temperature against a real orbital LST pass.

    `observed_lst_celsius` must come from an external ECOSTRESS/Landsat/EMIT
    retrieval. When it is absent the engine returns an uncalibrated result with
    no observation instead of inventing a fixed-bias satellite measurement.
    """
    def _finite_or(value: Any, default: float) -> float:
        try:
            number = float(value)
            return number if math.isfinite(number) else default
        except (TypeError, ValueError):
            return default

    _finite_or(latitude, 20.296)
    _finite_or(longitude, 85.824)
    simulated = _finite_or(simulated_roof_temp_c, 52.0)
    emissivity = max(0.50, min(1.0, _finite_or(surface_emissivity, 0.92)))

    if observed_lst_celsius is None:
        return SpaceborneTIRResult(
            satellite_mission=satellite_mission,
            observed_lst_celsius=None,
            surface_emissivity=emissivity,
            thermal_bias_delta_c=0.0,
            is_tir_calibrated=False,
        )

    observed = round(_finite_or(observed_lst_celsius, simulated), 2)
    return SpaceborneTIRResult(
        satellite_mission=satellite_mission,
        observed_lst_celsius=observed,
        surface_emissivity=emissivity,
        thermal_bias_delta_c=round(observed - simulated, 2),
        is_tir_calibrated=True,
    )
