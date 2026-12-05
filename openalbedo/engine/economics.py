"""
Carbon Credit & Municipal Economic Monetization Engine.
Translates physical surface albedo gains and indoor wet-bulb temperature relief into:
1. Carbon Offset Credits (tCO2e under Article 6.4 of the Paris Agreement)
2. Energy Grid Peak-Shaving (kWh annual cooling load reduction)
3. Municipal Financial Payback Period (USD / INR)
4. Avoided Public Health & Hospitalization Cost Savings
"""

import math
from typing import NamedTuple

from openalbedo.core.numeric import finite_float


class EconomicROIResult(NamedTuple):
    roof_area_m2: float
    effective_cool_area_m2: float
    annual_kwh_energy_saved: float
    annual_carbon_offset_tco2e: float
    ten_year_carbon_credits_usd: float
    annual_electricity_cost_saved_usd: float
    avoided_healthstroke_hospitalization_savings_usd: float
    retrofit_cost_usd: float
    payback_period_years: float


def calculate_carbon_and_economic_roi(
    roof_area_m2: float,
    baseline_albedo: float,
    target_albedo: float,
    wet_bulb_relief_c: float,
    coating_cost_per_m2_usd: float = 2.50,
    carbon_credit_price_per_tco2e: float = 35.0,
    electricity_tariff_per_kwh_usd: float = 0.12,
    carbon_offset_factor_per_m2_yr: float = 0.025,
    kwh_savings_per_m2_yr: float = 12.5,
) -> EconomicROIResult:
    """
    Computes 10-year carbon offset credits, energy grid peak-shaving, and municipal payback.
    """
    safe_area = max(1.0, finite_float(roof_area_m2, 20.0))
    # Albedo is a physical fraction in [0, 1]. Clamp before differencing or a
    # nonsensical input (e.g. baseline=-10) fabricates carbon and cash value.
    safe_base = max(0.0, min(1.0, finite_float(baseline_albedo, 0.20)))
    safe_target = max(0.0, min(1.0, finite_float(target_albedo, 0.20)))
    delta_albedo = max(0.0, safe_target - safe_base)
    effective_cool_area = safe_area * delta_albedo

    safe_kwh_savings = max(0.0, finite_float(kwh_savings_per_m2_yr, 12.5))
    safe_tariff = max(0.0, finite_float(electricity_tariff_per_kwh_usd, 0.12))
    safe_carbon_factor = max(0.0, finite_float(carbon_offset_factor_per_m2_yr, 0.025))
    safe_carbon_price = max(0.0, finite_float(carbon_credit_price_per_tco2e, 35.0))

    # Annual kWh saved on active AC / ceiling fan ventilation load
    annual_kwh = effective_cool_area * safe_kwh_savings
    annual_elec_savings = annual_kwh * safe_tariff

    # Carbon credit offsets under Paris Agreement Article 6.4
    annual_tco2e = effective_cool_area * safe_carbon_factor
    ten_year_carbon_usd = annual_tco2e * 10.0 * safe_carbon_price

    # Public health savings from avoided heatstroke hospitalizations
    safe_relief = max(0.0, finite_float(wet_bulb_relief_c, 0.0))
    health_savings_usd = safe_area * (safe_relief * 2.25)

    # Initial retrofit expenditure
    retrofit_cost = safe_area * max(0.0, finite_float(coating_cost_per_m2_usd, 2.50))

    # Simple payback period calculation
    total_annual_benefit = annual_elec_savings + (annual_tco2e * safe_carbon_price) + health_savings_usd
    if total_annual_benefit > 0:
        payback = retrofit_cost / total_annual_benefit
    else:
        payback = 99.0

    return EconomicROIResult(
        roof_area_m2=round(safe_area, 2),
        effective_cool_area_m2=round(effective_cool_area, 2),
        annual_kwh_energy_saved=round(annual_kwh, 2),
        annual_carbon_offset_tco2e=round(annual_tco2e, 4),
        ten_year_carbon_credits_usd=round(ten_year_carbon_usd, 2),
        annual_electricity_cost_saved_usd=round(annual_elec_savings, 2),
        avoided_healthstroke_hospitalization_savings_usd=round(health_savings_usd, 2),
        retrofit_cost_usd=round(retrofit_cost, 2),
        payback_period_years=round(max(0.1, min(99.0, payback)), 2),
    )


# India's grid: 0.71 kg CO2 per kWh (Central Electricity Authority, CO2 Baseline Database v19).
GRID_KG_CO2_PER_KWH = 0.71
AC_COP = 3.0                 # a typical split air conditioner, heat removed per unit of electricity
AC_HOURS_PER_DAY = 8.0       # Indian homes with AC mostly run it evenings and nights
COATING_USD_PER_M2 = 3.0     # elastomeric white coating with labour, about ₹250 a m² in India
TARIFF_USD_PER_KWH = 0.10    # about ₹8.5 a unit, a typical urban household slab


def roof_heat_kept_out_w_m2(delta_albedo: float, mean_ghi_w_m2: float, k_roof: float,
                            eps_under: float = 0.9, h_out: float = 10.5, h_rad_out: float = 5.5) -> float:
    """Daily-mean heat a whiter roof keeps out of a room held at a fixed temperature.

    Averaged over a day the roof's heat capacity drops out, and the roof is three
    conductances in series: outside air and sky (h_out + h_rad_out), the roof itself
    (k_roof) and the ceiling to the room (convection 2 W/m²K plus radiation). The extra
    sunlight reflected, delta_albedo x mean sunshine, is shared between them:

        dq = U_in x da x G / (h_out + h_rad_out + U_in),   U_in = 1 / (1/k_roof + 1/h_ceiling)
    """
    eps_ceiling = 1.0 / (1.0 / max(eps_under, 0.05) + 1.0 / 0.9 - 1.0)
    h_ceiling = 2.0 + 6.1 * eps_ceiling
    u_in = 1.0 / (1.0 / max(k_roof, 1e-3) + 1.0 / h_ceiling)
    return max(0.0, u_in * max(0.0, delta_albedo) * max(0.0, mean_ghi_w_m2) / (h_out + h_rad_out + u_in))


def cool_roof_economics(roof_area_m2: float, delta_albedo: float, room_relief_c: float, k_roof: float,
                        eps_under: float, cooling_days: float, mean_ghi_w_m2: float,
                        coating_usd_per_m2: float = COATING_USD_PER_M2,
                        tariff_usd_per_kwh: float = TARIFF_USD_PER_KWH) -> dict:
    """What a cool roof costs and returns, from the room model.

    Most homes that need a cool roof have no air conditioner, so the main figure is the cost
    per degree of cooling. Electricity, CO2 and payback are given for a home that does run
    an air conditioner on its cooling days; they are not added to anything else."""
    area = max(1.0, finite_float(roof_area_m2, 20.0))
    cost = area * max(0.0, coating_usd_per_m2)
    dq = roof_heat_kept_out_w_m2(delta_albedo, mean_ghi_w_m2, k_roof, eps_under)
    kwh = dq * AC_HOURS_PER_DAY / 1000.0 * max(0.0, cooling_days) * area / AC_COP
    saved = kwh * tariff_usd_per_kwh
    relief = max(0.0, finite_float(room_relief_c, 0.0))
    return {
        "coating_cost_usd": round(cost, 2),
        "cost_per_degree_usd": round(cost / relief, 2) if relief >= 0.1 else None,
        "heat_kept_out_w_m2": round(dq, 1),
        "kwh_saved_if_ac": round(kwh, 1),
        "annual_savings_usd": round(saved, 2),
        "co2_t_if_ac": round(kwh * GRID_KG_CO2_PER_KWH / 1000.0, 3),
        "payback_years": round(min(99.0, cost / saved), 1) if saved > 0 else 99.0,
    }
