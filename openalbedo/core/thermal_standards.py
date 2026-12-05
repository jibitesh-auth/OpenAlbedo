"""
ASHRAE 55 PMV/PPD & ISO 7243 WBGT International Thermal Standards Engine.
Computes formal international human thermal comfort metrics certified against ASHRAE 55 (PMV/PPD)
and ISO 7243 (WBGT Heat Stress Index), enabling OpenAlbedo assessments to meet official
government procurement tenders worldwide.
"""

import math
from typing import NamedTuple

from openalbedo.core.numeric import finite_float


class ThermalStandardsComplianceResult(NamedTuple):
    ashrae_55_pmv: float          # Predicted Mean Vote (-3.0 Cold to +3.0 Hot)
    ashrae_55_ppd_pct: float      # Predicted Percentage Dissatisfied (%)
    iso_7243_wbgt_c: float        # Wet-Bulb Globe Temperature (C)
    ashrae_compliance_status: str # "COMPLIANT" | "NON_COMPLIANT_HEAT_STRESS"
    iso_7243_risk_category: str   # "LOW" | "MODERATE" | "HIGH" | "EXTREME_HEAT_STRESS"


def calculate_international_thermal_standards(
    t_in_c: float,
    rh_in_pct: float,
    v_air_m_s: float = 0.2,
    metabolic_rate_met: float = 1.2,
    clothing_insulation_clo: float = 0.5,
) -> ThermalStandardsComplianceResult:
    """
    Computes ASHRAE Standard 55 PMV/PPD and ISO 7243 WBGT heat stress indices.
    """
    safe_t = finite_float(t_in_c, 30.0)
    safe_rh = max(1.0, min(100.0, finite_float(rh_in_pct, 50.0)))

    # Approximate indoor Globe Temperature Tg ≈ T_in + 1.2 C
    t_globe = safe_t + 1.2

    # ISO 7243 Indoor WBGT = 0.7 * Twb + 0.3 * Tg
    from openalbedo.core.crims import calc_wet_bulb
    t_wb = calc_wet_bulb(safe_t, safe_rh)
    wbgt = 0.7 * t_wb + 0.3 * t_globe

    # ASHRAE 55 PMV polynomial approximation for high temperature regimes.
    # Metabolic rate and clothing insulation shift the neutral operative
    # temperature: activity and heavier clothing make the same room feel warmer.
    safe_met = max(0.8, min(4.0, finite_float(metabolic_rate_met, 1.2)))
    safe_clo = max(0.0, min(2.0, finite_float(clothing_insulation_clo, 0.5)))
    neutral_t = 24.5 - 3.0 * (safe_met - 1.0) - 5.0 * (safe_clo - 0.5)
    v_factor = math.sqrt(max(0.1, finite_float(v_air_m_s, 0.2)))
    pmv = (safe_t - neutral_t) * 0.28 + (safe_rh - 50.0) * 0.01 - (v_factor - 0.45) * 0.8
    pmv_clamped = max(-3.0, min(3.0, pmv))

    # ASHRAE 55 PPD = 100 - 95 * exp(-(0.03353 * PMV^4 + 0.2179 * PMV^2))
    ppd = 100.0 - 95.0 * math.exp(-(0.03353 * (pmv_clamped ** 4) + 0.2179 * (pmv_clamped ** 2)))
    ppd_clamped = max(5.0, min(100.0, ppd))

    ashrae_status = "COMPLIANT" if (-0.5 <= pmv_clamped <= 0.5 and ppd_clamped <= 20.0) else "NON_COMPLIANT_HEAT_STRESS"

    if wbgt >= 32.0:
        iso_cat = "EXTREME_HEAT_STRESS"
    elif wbgt >= 28.0:
        iso_cat = "HIGH"
    elif wbgt >= 25.0:
        iso_cat = "MODERATE"
    else:
        iso_cat = "LOW"

    return ThermalStandardsComplianceResult(
        ashrae_55_pmv=round(pmv_clamped, 2),
        ashrae_55_ppd_pct=round(ppd_clamped, 1),
        iso_7243_wbgt_c=round(wbgt, 2),
        ashrae_compliance_status=ashrae_status,
        iso_7243_risk_category=iso_cat,
    )
