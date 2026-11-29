"""
CRIMS: Coupled Rooftop-to-Indoor Microclimate Simulator (Tier 4 Downstream Engine).

This module implements the complete thermodynamic and psychrometric equations
derived by Jibitesh Kumar Mishra and Ankita Singh in Research Update #11.

It translates optical satellite rooftop albedo directly into:
1. The Mishra-Singh Similitude Admittance (Pi_MS)
2. Indoor Dry-Bulb Air Temperature (T_in)
3. Psychrometric Vapor Pressure and Indoor Relative Humidity (RH_in)
4. Indoor Wet-Bulb Temperature (T_wb,in) and Stress Exceedance (Delta_T_wb,in)
5. Instantaneous and Diurnal Peak Heat Rejection (ACE)
"""

import math
from typing import NamedTuple


class CRIMSResult(NamedTuple):
    h_eff_ext: float            # Exterior effective heat transfer coefficient (W/m2K)
    u_assembly: float           # Series roof assembly conductance (W/m2K)
    g_env: float                # Envelope loss conductance (W/m2K)
    g_vent: float               # Ventilation loss conductance (W/m2K)
    g_loss: float               # Total internal sensible loss (W/m2K)
    pi_ms: float                # Mishra-Singh Number (dimensionless, 0 to 1)
    q_abs: float                # Absorbed solar flux (W/m2)
    delta_t_solar: float        # Solar-driven roof surface temperature rise (C)
    delta_t_in: float           # Indoor temperature rise above ambient (C)
    t_in: float                 # Modeled indoor dry-bulb air temperature (C)
    e_sat_amb: float            # Saturation vapor pressure at ambient temperature (kPa)
    e_amb: float                # Ambient outdoor vapor pressure (kPa)
    e_sat_in: float             # Saturation vapor pressure at indoor temperature (kPa)
    rh_in: float                # Modeled indoor relative humidity (%)
    t_wb_amb: float             # Ambient outdoor wet-bulb temperature (C)
    t_wb_in: float              # Modeled indoor wet-bulb temperature (C)
    delta_t_wb_in: float        # Indoor wet-bulb stress exceedance above ambient (C)
    t_night_8pm: float = 0.0    # Nighttime 8:00 PM thermal mass ceiling heat discharge (C)


def calc_effective_exterior_dissipation(
    h_conv_ext: float = 10.5,
    h_rad_ext: float = 5.2,
    svf: float = 1.0,
) -> float:
    """
    Computes exterior heat dissipation coefficient:
    h_eff,ext = h_conv,ext + SVF * h_rad,ext
    Units: W/m2K
    """
    return h_conv_ext + svf * h_rad_ext


def calc_assembly_conductance(
    u_mat: float,
    h_eff_ext: float,
    h_in: float = 8.29,
) -> float:
    """
    Computes series roof assembly conductance:
    1 / U_assembly = 1 / h_eff,ext + 1 / U_mat + 1 / h_in
    Units: W/m2K
    """
    if u_mat <= 0 or h_eff_ext <= 0 or h_in <= 0:
        return 0.0
    r_total = (1.0 / h_eff_ext) + (1.0 / u_mat) + (1.0 / h_in)
    if not math.isfinite(r_total) or r_total <= 0:
        return 0.0
    return 1.0 / r_total


def calc_envelope_loss(
    a_wall: float,
    u_wall: float,
    a_floor: float,
    u_floor: float,
    a_roof: float,
) -> float:
    """
    Computes normalized non-roof envelope heat-loss conductance:
    G_env = [(A_wall * U_wall) + (A_floor * U_floor)] / A_roof
    Units: W/m2K (normalized to roof area)
    """
    safe_roof = float(a_roof) if math.isfinite(float(a_roof or 0.0)) else 0.0
    if safe_roof <= 0:
        raise ValueError("Roof area must be greater than zero.")
    safe_aw = max(0.0, float(a_wall)) if math.isfinite(float(a_wall or 0.0)) else 0.0
    safe_uw = max(0.0, float(u_wall)) if math.isfinite(float(u_wall or 0.0)) else 0.0
    safe_af = max(0.0, float(a_floor)) if math.isfinite(float(a_floor or 0.0)) else 0.0
    safe_uf = max(0.0, float(u_floor)) if math.isfinite(float(u_floor or 0.0)) else 0.0
    val = ((safe_aw * safe_uw) + (safe_af * safe_uf)) / safe_roof
    return max(0.0, val if math.isfinite(val) else 0.0)


def calc_ventilation_conductance(
    height: float,
    ach: float,
    rho_cp: float = 1200.0,
) -> float:
    """
    Computes sensible heat dissipation via air exchange:
    G_vent = Height * (ACH / 3600) * rho_Cp
    Units: W/m2K
    """
    safe_h = max(0.0, float(height)) if math.isfinite(float(height or 0.0)) else 0.0
    safe_ach = max(0.0, float(ach)) if math.isfinite(float(ach or 0.0)) else 0.0
    safe_rho = max(0.0, float(rho_cp)) if math.isfinite(float(rho_cp or 0.0)) else 1200.0
    return safe_h * (safe_ach / 3600.0) * safe_rho


def calc_mishra_singh_number(
    u_assembly: float,
    g_loss: float,
) -> float:
    """
    Computes the dimensionless Mishra-Singh Similitude Admittance:
    Pi_MS = U_assembly / (G_loss + U_assembly)
    Bounded strictly between 0 and 1.
    """
    safe_u = max(0.0, float(u_assembly)) if math.isfinite(float(u_assembly or 0.0)) else 0.0
    safe_g = max(0.0, float(g_loss)) if math.isfinite(float(g_loss or 0.0)) else 0.0
    denominator = safe_g + safe_u
    if denominator <= 0:
        return 0.0
    return max(0.0, min(1.0, safe_u / denominator))


def calc_indoor_temperature(
    t_amb: float,
    pi_ms: float,
    albedo: float,
    i_solar: float,
    cos_theta_z: float,
    h_eff_ext: float,
) -> tuple[float, float, float]:
    """
    Calculates solar-driven indoor dry-bulb temperature rise:
    q_abs = (1 - albedo) * I_solar * cos(theta_z)
    Delta_T_solar = q_abs / h_eff,ext
    Delta_T_in = Pi_MS * Delta_T_solar
    T_in = T_amb + Delta_T_in

    Returns:
    (q_abs, delta_t_solar, t_in)
    """
    safe_t_amb = float(t_amb) if math.isfinite(float(t_amb or 0.0)) else 41.5
    safe_albedo = max(0.0, min(1.0, float(albedo))) if math.isfinite(float(albedo or 0.0)) else 0.20
    safe_cos = max(0.0, min(1.0, float(cos_theta_z))) if math.isfinite(float(cos_theta_z or 0.0)) else 0.95
    safe_solar = max(0.0, float(i_solar)) if math.isfinite(float(i_solar or 0.0)) else 920.0
    safe_h_ext = max(1e-3, float(h_eff_ext)) if math.isfinite(float(h_eff_ext or 0.0)) else 14.92
    safe_pi = max(0.0, min(1.0, float(pi_ms))) if math.isfinite(float(pi_ms or 0.0)) else 0.33

    q_abs = (1.0 - safe_albedo) * safe_solar * safe_cos
    delta_t_solar = q_abs / safe_h_ext
    delta_t_in = safe_pi * delta_t_solar
    t_in = safe_t_amb + delta_t_in
    return q_abs, delta_t_solar, t_in


def calc_saturation_vapor_pressure(temp_celsius: float) -> float:
    """
    Computes saturation vapor pressure using the Arden Buck formulation:
    e_sat(T) = 0.61121 * exp[(18.678 - T / 234.5) * (T / (257.14 + T))]
    Units: kPa
    """
    t = float(temp_celsius) if math.isfinite(float(temp_celsius or 0.0)) else 25.0
    denom = (257.14 + t)
    denom_abs = denom if denom >= 0.0 else -denom
    if denom_abs < 1e-4:
        denom = 1e-4 if denom >= 0.0 else -1e-4
    exponent = (18.678 - (t / 234.5)) * (t / denom)
    return 0.61121 * math.exp(min(50.0, max(-50.0, exponent)))


def calc_indoor_relative_humidity(
    t_amb: float,
    rh_amb: float,
    t_in: float,
) -> tuple[float, float, float, float]:
    """
    Solves the Indoor Humidity Paradox under natural ventilation vapor equilibrium (w_in ≈ w_amb).
    Warmer indoor air expands saturation capacity, reducing relative humidity percentage:
    RH_in = RH_amb * [e_sat(T_amb) / e_sat(T_in)]

    Returns:
    (e_sat_amb, e_amb, e_sat_in, rh_in)
    """
    safe_rh_amb = max(1.0, min(100.0, float(rh_amb))) if math.isfinite(float(rh_amb or 0.0)) else 55.0
    e_sat_amb = calc_saturation_vapor_pressure(t_amb)
    e_amb = (safe_rh_amb / 100.0) * e_sat_amb
    e_sat_in = calc_saturation_vapor_pressure(t_in)

    if e_sat_in <= 0:
        rh_in = safe_rh_amb
    else:
        rh_in = safe_rh_amb * (e_sat_amb / e_sat_in)

    # Physical clamping between 1% and 100%
    rh_in = max(1.0, min(100.0, rh_in if math.isfinite(rh_in) else safe_rh_amb))
    return e_sat_amb, e_amb, e_sat_in, rh_in


def calc_stull_wet_bulb(temp_celsius: float, rh_percent: float) -> float:
    """
    Computes wet-bulb temperature using the empirical Stull (2011) equation:
    Valid for RH between 1% and 99% and temperatures across -20 C to 50+ C.
    All trigonometric angles are in radians.
    Enforces the fundamental thermodynamic constraint Twb <= Tdb.
    """
    t = float(temp_celsius) if math.isfinite(float(temp_celsius or 0.0)) else 25.0
    rh_val = float(rh_percent) if math.isfinite(float(rh_percent or 0.0)) else 50.0
    rh = max(0.0, min(100.0, rh_val))

    term1 = t * math.atan(0.151977 * math.sqrt(rh + 8.313659))
    term2 = math.atan(t + rh)
    term3 = -math.atan(rh - 1.676331)
    term4 = 0.00391838 * (rh ** 1.5) * math.atan(0.023101 * rh)
    term5 = -4.686035

    twb_calc = term1 + term2 + term3 + term4 + term5
    if not math.isfinite(twb_calc):
        return t
    # Fundamental thermodynamic upper bound: wet-bulb cannot exceed dry-bulb temperature
    return min(t, twb_calc)


def simulate_building_thermodynamics(
    albedo: float,
    u_mat: float,
    t_amb: float,
    rh_amb: float,
    i_solar: float,
    cos_theta_z: float,
    a_roof: float = 20.0,
    height: float = 2.6,
    a_wall: float = 46.8,
    u_wall: float = 2.4,
    a_floor: float = 20.0,
    u_floor: float = 1.2,
    ach: float = 3.0,
    svf: float = 1.0,
    h_conv_ext: float = 10.5,
    h_rad_ext: float = 5.2,
    h_in: float = 8.29,
) -> CRIMSResult:
    """
    Complete end-to-end CRIMS simulation for a single building parcel.
    """
    h_eff_ext = calc_effective_exterior_dissipation(h_conv_ext, h_rad_ext, svf)
    u_assembly = calc_assembly_conductance(u_mat, h_eff_ext, h_in)
    g_env = calc_envelope_loss(a_wall, u_wall, a_floor, u_floor, a_roof)
    g_vent = calc_ventilation_conductance(height, ach)
    g_loss = g_env + g_vent

    pi_ms = calc_mishra_singh_number(u_assembly, g_loss)

    q_abs, delta_t_solar, t_in = calc_indoor_temperature(
        t_amb=t_amb,
        pi_ms=pi_ms,
        albedo=albedo,
        i_solar=i_solar,
        cos_theta_z=cos_theta_z,
        h_eff_ext=h_eff_ext,
    )
    delta_t_in = t_in - t_amb

    e_sat_amb, e_amb, e_sat_in, rh_in = calc_indoor_relative_humidity(
        t_amb=t_amb,
        rh_amb=rh_amb,
        t_in=t_in,
    )

    t_wb_amb = calc_stull_wet_bulb(t_amb, rh_amb)
    t_wb_in = calc_stull_wet_bulb(t_in, rh_in)
    delta_t_wb_in = t_wb_in - t_wb_amb

    # Nighttime 8:00 PM Thermal Mass Discharge Calculation
    t_night_amb = max(24.0, t_amb - 6.5)
    if u_mat <= 3.5:
        tau_lag_hrs = 5.2
        q_night_8pm = q_abs * math.exp(-6.0 / tau_lag_hrs)
        t_night_8pm = t_night_amb + pi_ms * (q_night_8pm / h_eff_ext)
    else:
        t_night_8pm = t_night_amb + 1.2

    return CRIMSResult(
        h_eff_ext=h_eff_ext,
        u_assembly=u_assembly,
        g_env=g_env,
        g_vent=g_vent,
        g_loss=g_loss,
        pi_ms=pi_ms,
        q_abs=q_abs,
        delta_t_solar=delta_t_solar,
        delta_t_in=delta_t_in,
        t_in=t_in,
        e_sat_amb=e_sat_amb,
        e_amb=e_amb,
        e_sat_in=e_sat_in,
        rh_in=rh_in,
        t_wb_amb=t_wb_amb,
        t_wb_in=t_wb_in,
        delta_t_wb_in=delta_t_wb_in,
        t_night_8pm=round(t_night_8pm, 1),
    )
