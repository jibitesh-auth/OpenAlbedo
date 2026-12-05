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
from typing import NamedTuple, List, Tuple, Optional, Any

from openalbedo.core.numeric import finite_float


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
    t_wb_night_11pm: float = 0.0  # Modeled indoor wet-bulb at 11:00 PM (C)


class CRIMS24HourResult(NamedTuple):
    t_in_peak_day: float
    t_wb_in_peak_day: float
    t_in_nocturnal_11pm: float
    t_wb_in_nocturnal_11pm: float
    nocturnal_wet_bulb_stress_exceedance: float
    hourly_t_in: List[float]
    hourly_t_wb_in: List[float]



def calc_effective_exterior_dissipation(
    h_conv_ext: float = 10.5,
    h_rad_ext: float = 5.2,
    svf: float = 1.0,
    v_wind: Optional[float] = None,
) -> float:
    """
    Computes exterior heat dissipation coefficient:
    h_eff,ext = h_conv,ext + SVF * h_rad,ext
    Units: W/m2K

    If v_wind (m/s) is specified, dynamically computes h_conv,ext = 5.7 + 3.8 * v_wind.
    """
    safe_h_conv = max(0.5, finite_float(h_conv_ext, 10.5))
    safe_h_rad = max(0.0, finite_float(h_rad_ext, 5.2))
    safe_svf = max(0.0, min(1.0, finite_float(svf, 1.0)))
    if v_wind is not None:
        wind_val = finite_float(v_wind, float("nan"))
        if math.isfinite(wind_val):
            effective_h_conv = max(1.0, 5.7 + 3.8 * max(0.0, wind_val))
        else:
            effective_h_conv = safe_h_conv
    else:
        effective_h_conv = safe_h_conv
    return effective_h_conv + safe_svf * safe_h_rad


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
    safe_u = finite_float(u_mat, 0.0)
    safe_h_ext = finite_float(h_eff_ext, 0.0)
    safe_h_in = finite_float(h_in, 8.29)
    if safe_u <= 0 or safe_h_ext <= 0 or safe_h_in <= 0:
        return 0.0
    r_total = (1.0 / safe_h_ext) + (1.0 / safe_u) + (1.0 / safe_h_in)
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
    safe_roof = finite_float(a_roof, 0.0)
    if safe_roof <= 0:
        raise ValueError("Roof area must be greater than zero.")
    safe_aw = max(0.0, finite_float(a_wall, 0.0))
    safe_uw = max(0.0, finite_float(u_wall, 0.0))
    safe_af = max(0.0, finite_float(a_floor, 0.0))
    safe_uf = max(0.0, finite_float(u_floor, 0.0))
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
    safe_h = max(0.0, finite_float(height, 0.0))
    safe_ach = max(0.0, finite_float(ach, 0.0))
    safe_rho = max(0.0, finite_float(rho_cp, 1200.0))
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
    safe_u = max(0.0, finite_float(u_assembly, 0.0))
    safe_g = max(0.0, finite_float(g_loss, 0.0))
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
    safe_t_amb = finite_float(t_amb, 41.5)
    safe_albedo = max(0.0, min(1.0, finite_float(albedo, 0.20)))
    safe_cos = max(0.0, min(1.0, finite_float(cos_theta_z, 0.95)))
    safe_solar = max(0.0, finite_float(i_solar, 920.0))
    safe_h_ext = max(1e-3, finite_float(h_eff_ext, 14.92))
    safe_pi = max(0.0, min(1.0, finite_float(pi_ms, 0.33)))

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
    t = finite_float(temp_celsius, 25.0)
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
    safe_rh_amb = max(1.0, min(100.0, finite_float(rh_amb, 55.0)))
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
    t = finite_float(temp_celsius, 25.0)
    rh_val = finite_float(rh_percent, 50.0)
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


def calc_psychrometric_wet_bulb(
    temp_celsius: float,
    rh_percent: float,
    pressure_kpa: float = 101.325,
) -> float:
    """
    Thermodynamic wet-bulb temperature from the psychrometric energy balance
    (ASHRAE Handbook of Fundamentals 2017, ch. 1, eq. 33), solved by bisection:

        W = [(2501 - 2.326 Tw) Ws(Tw) - 1.006 (T - Tw)] / (2501 + 1.86 T - 4.186 Tw)
        W = 0.621945 e / (P - e),   e = RH * e_sat(T)   (Arden Buck e_sat)

    Unlike Stull (2011), this has no fitted range: it stays exact above 50 °C dry-bulb,
    where indoor air under hot roofs often sits. Stull overestimates there by up to
    ~1.2 °C (see research_notes/EQUATION_REVIEW.md).

    Solver: safeguarded Newton iteration started from the Stull estimate, kept inside the
    bracket [-60 °C, T] (f is monotonic in Tw, so the bracket always holds the root).
    Converges to < 1e-9 K in 3-5 steps. The Numba, NumPy/PyTorch, CUDA and browser
    implementations use the same algorithm and constants.
    """
    t = finite_float(temp_celsius, 25.0)
    rh = max(0.0, min(100.0, finite_float(rh_percent, 50.0)))
    p = max(50.0, finite_float(pressure_kpa, 101.325))
    e = (rh / 100.0) * calc_saturation_vapor_pressure(t)
    if e >= p or rh >= 100.0:
        return t
    w = 0.621945 * e / (p - e)

    def residual(tw: float) -> float:
        es_w = calc_saturation_vapor_pressure(tw)
        ws = 0.621945 * es_w / max(1e-6, p - es_w)
        return ((2501.0 - 2.326 * tw) * ws - 1.006 * (t - tw)) / (2501.0 + 1.86 * t - 4.186 * tw) - w

    lo, hi = -60.0, t
    tw = max(lo, min(hi, calc_stull_wet_bulb(t, max(1.0, rh))))
    for _ in range(40):
        f = residual(tw)
        if f > 0.0:
            hi = tw
        else:
            lo = tw
        deriv = (residual(tw + 1e-4) - f) / 1e-4
        nxt = tw - f / deriv if deriv > 0.0 else 0.5 * (lo + hi)
        if not (lo <= nxt <= hi):
            nxt = 0.5 * (lo + hi)
        if abs(nxt - tw) < 1e-9:
            tw = nxt
            break
        tw = nxt
    return min(t, tw)


# The engine's wet-bulb. Kept as an alias so callers do not name a specific method.
calc_wet_bulb = calc_psychrometric_wet_bulb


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
    days_soiled: float = 0.0,
    rainfall_mm: float = 0.0,
    use_retroreflective: bool = False,
    v_wind: Optional[float] = None,
) -> CRIMSResult:
    """
    Complete end-to-end CRIMS simulation for a single building parcel.
    Integrates dynamic particulate soiling & monsoon wash-off, plus 3D canyon retro-reflectivity.
    """
    from openalbedo.core.radiometry import calculate_dynamic_soiling_and_monsoon_washoff

    safe_albedo = max(0.0, min(1.0, finite_float(albedo, 0.20)))
    safe_u_mat = max(0.01, finite_float(u_mat, 3.2))
    safe_t_amb = finite_float(t_amb, 41.5)
    safe_rh_amb = max(1.0, min(100.0, finite_float(rh_amb, 55.0)))
    safe_i_solar = max(0.0, finite_float(i_solar, 920.0))
    safe_cos = max(0.0, min(1.0, finite_float(cos_theta_z, 0.95)))
    safe_svf = max(0.0, min(1.0, finite_float(svf, 1.0)))
    safe_days_soiled = max(0.0, finite_float(days_soiled, 0.0))
    safe_rainfall = max(0.0, finite_float(rainfall_mm, 0.0))

    effective_albedo = safe_albedo
    if safe_days_soiled > 0.0:
        effective_albedo = calculate_dynamic_soiling_and_monsoon_washoff(
            a_clean=safe_albedo,
            days_since_application=safe_days_soiled,
            rainfall_mm=safe_rainfall,
        )

    # Retroreflective micro-prisms return *shortwave* toward the sky; they do not
    # change the roof's longwave sky-view factor or exterior dissipation coefficient.
    # Model the effect as an increase in effective solar reflectance only.
    if use_retroreflective and safe_svf < 0.35:
        effective_albedo = min(1.0, effective_albedo + 0.25 * (1.0 - effective_albedo))

    h_eff_ext = calc_effective_exterior_dissipation(h_conv_ext, h_rad_ext, safe_svf, v_wind=v_wind)
    u_assembly = calc_assembly_conductance(safe_u_mat, h_eff_ext, h_in)
    g_env = calc_envelope_loss(a_wall, u_wall, a_floor, u_floor, a_roof)
    g_vent = calc_ventilation_conductance(height, ach)
    g_loss = g_env + g_vent

    pi_ms = calc_mishra_singh_number(u_assembly, g_loss)

    q_abs, delta_t_solar, t_in = calc_indoor_temperature(
        t_amb=safe_t_amb,
        pi_ms=pi_ms,
        albedo=effective_albedo,
        i_solar=safe_i_solar,
        cos_theta_z=safe_cos,
        h_eff_ext=h_eff_ext,
    )

    delta_t_in = t_in - safe_t_amb

    e_sat_amb, e_amb, e_sat_in, rh_in = calc_indoor_relative_humidity(
        t_amb=safe_t_amb,
        rh_amb=safe_rh_amb,
        t_in=t_in,
    )

    t_wb_amb = calc_wet_bulb(safe_t_amb, safe_rh_amb)
    t_wb_in = calc_wet_bulb(t_in, rh_in)
    delta_t_wb_in = t_wb_in - t_wb_amb

    # Nighttime 8:00 PM Thermal Mass Discharge Calculation.
    # Use the same diurnal curve as simulate_24h_transient_indoor_microclimate()
    # instead of subtracting a flat offset from the 14:00 peak temperature.
    tau_lag_hrs = 5.2
    t_night_amb = max(
        24.0,
        safe_t_amb - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (20 - 14) / 12.0)),
    )
    if safe_u_mat <= 3.5:
        q_night_8pm = q_abs * math.exp(-6.0 / tau_lag_hrs)
        t_night_8pm = t_night_amb + pi_ms * (q_night_8pm / h_eff_ext)
    else:
        t_night_8pm = t_night_amb + 1.2

    # 11:00 PM: thermal-mass discharge continues while ambient RH recovers at night.
    # The result is an indoor *wet-bulb* temperature, not an 8 PM dry-bulb value.
    t_night_11pm_amb = max(
        24.0,
        safe_t_amb - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (23 - 14) / 12.0)),
    )
    if safe_u_mat <= 3.5:
        q_night_11pm = q_abs * math.exp(-9.0 / tau_lag_hrs)
        t_night_11pm = t_night_11pm_amb + pi_ms * (q_night_11pm / h_eff_ext)
    else:
        t_night_11pm = t_night_11pm_amb + 0.6
    rh_night_11pm = min(95.0, safe_rh_amb + 15.0)
    t_wb_night_11pm = calc_wet_bulb(t_night_11pm, rh_night_11pm)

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
        t_wb_night_11pm=round(t_wb_night_11pm, 2),
    )


def simulate_24h_transient_indoor_microclimate(
    albedo: float,
    u_mat: float,
    t_amb_peak: float = 41.5,
    rh_amb_peak: float = 55.0,
    i_solar_peak: float = 950.0,
    ach_day: float = 3.0,
    ach_night: float = 0.8,
    c_thermal_mass: float = 120000.0,
) -> CRIMS24HourResult:
    """
    24-Hour Nodal Transient Thermal Simulator (RC Network).
    Models nocturnal heat discharge from concrete/brick thermal mass past sunset (8 PM - 4 AM)
    with reduced night-time ventilation (ACH=0.8 when windows are closed for safety),
    calculating nocturnal 11 PM wet-bulb mortality exceedance.
    """
    safe_t_peak = finite_float(t_amb_peak, 41.5)
    safe_rh_peak = max(1.0, min(100.0, finite_float(rh_amb_peak, 55.0)))
    safe_solar_peak = max(0.0, finite_float(i_solar_peak, 950.0))
    safe_ach_day = max(0.0, finite_float(ach_day, 3.0))
    safe_ach_night = max(0.0, finite_float(ach_night, 0.8))
    safe_mass = max(1000.0, finite_float(c_thermal_mass, 120000.0))

    hourly_t_in = []
    hourly_t_wb_in = []
    rh_amb_11pm = safe_rh_peak

    # Initial state at 00:00 AM
    t_in_current = max(24.0, safe_t_peak - 10.0)

    for hour in range(24):
        # Diurnal solar cycle
        if 6 <= hour <= 18:
            solar_factor = math.sin(math.pi * (hour - 6) / 12.0)
            solar_flux = safe_solar_peak * max(0.0, solar_factor)
            ach_current = safe_ach_day
        else:
            solar_flux = 0.0
            ach_current = safe_ach_night

        # Diurnal ambient temperature curve (peak at 14:00 PM)
        t_amb_hour = safe_t_peak - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (hour - 14) / 12.0))
        rh_amb_hour = min(90.0, max(30.0, safe_rh_peak + 15.0 * (1.0 - solar_flux / max(1.0, safe_solar_peak))))
        if hour == 23:
            rh_amb_11pm = rh_amb_hour

        # Steady-state drive for current hour
        step_res = simulate_building_thermodynamics(
            albedo=albedo,
            u_mat=u_mat,
            t_amb=t_amb_hour,
            rh_amb=rh_amb_hour,
            i_solar=solar_flux,
            cos_theta_z=0.95 if solar_flux > 0 else 0.0,
            ach=ach_current,
        )

        # Thermal mass dampening / Euler integration (1 hr timestep = 3600s)
        dt_sec = 3600.0
        r_eff = 1.0 / max(1e-3, step_res.g_loss + step_res.u_assembly)
        tau_seconds = safe_mass * r_eff
        alpha_step = 1.0 - math.exp(-dt_sec / max(600.0, tau_seconds))

        t_in_current = t_in_current + alpha_step * (step_res.t_in - t_in_current)
        _, _, _, rh_in_current = calc_indoor_relative_humidity(t_amb_hour, rh_amb_hour, t_in_current)
        t_wb_in_current = calc_wet_bulb(t_in_current, rh_in_current)

        hourly_t_in.append(round(t_in_current, 2))
        hourly_t_wb_in.append(round(t_wb_in_current, 2))

    t_in_peak_day = max(hourly_t_in)
    t_wb_in_peak_day = max(hourly_t_wb_in)
    t_in_nocturnal_11pm = hourly_t_in[23]
    t_wb_in_nocturnal_11pm = hourly_t_wb_in[23]

    t_amb_11pm = safe_t_peak - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (23 - 14) / 12.0))
    t_wb_amb_11pm = calc_wet_bulb(t_amb_11pm, rh_amb_11pm)
    nocturnal_exceedance = max(0.0, t_wb_in_nocturnal_11pm - t_wb_amb_11pm)

    return CRIMS24HourResult(
        t_in_peak_day=t_in_peak_day,
        t_wb_in_peak_day=t_wb_in_peak_day,
        t_in_nocturnal_11pm=t_in_nocturnal_11pm,
        t_wb_in_nocturnal_11pm=t_wb_in_nocturnal_11pm,
        nocturnal_wet_bulb_stress_exceedance=round(nocturnal_exceedance, 2),
        hourly_t_in=hourly_t_in,
        hourly_t_wb_in=hourly_t_wb_in,
    )


class DiurnalERA5SimResult(NamedTuple):
    diurnal_heat_degree_hours_wb28: float
    nocturnal_heat_retention_lag_hrs: float
    peak_nighttime_t_wb_in: float
    peak_daytime_t_wb_in: float
    hourly_t_in: List[float]
    hourly_t_wb_in: List[float]


def simulate_era5_diurnal_time_series(
    albedo: float,
    u_mat: float,
    hourly_weather_records: List[Any],
    ach_day: float = 3.0,
    ach_night: float = 0.8,
    c_thermal_mass: float = 120000.0,
) -> DiurnalERA5SimResult:
    """
    Executes 24-hour transient RC nodal thermodynamic simulation driven by hourly ERA5 / GFS weather.

    Addresses Critique #3 (Static Peak-Hour Snapshot vs. Diurnal Dynamic Simulation):
    Couples hourly weather reanalysis forcing with 24-hour diurnal thermal mass inertia,
    calculating cumulative indoor wet-bulb degree hours (Twb > 28 C) and sleeping heat stress.
    """
    hourly_t_in = []
    hourly_t_wb_in = []
    degree_hours_wb28 = 0.0

    t_in_current = (
        finite_float(getattr(hourly_weather_records[0], "dry_bulb_c", 28.0), 28.0)
        if hourly_weather_records
        else 28.0
    )

    for idx, rec in enumerate(hourly_weather_records):
        h = int(finite_float(getattr(rec, "hour", idx), idx))
        t_amb = finite_float(getattr(rec, "dry_bulb_c", 35.0), 35.0)
        rh_amb = max(1.0, min(100.0, finite_float(getattr(rec, "relative_humidity_pct", 50.0), 50.0)))
        solar = max(0.0, finite_float(getattr(rec, "solar_irradiance_w_m2", 0.0), 0.0))

        ach = ach_day if 6 <= h <= 18 else ach_night

        step_res = simulate_building_thermodynamics(
            albedo=albedo,
            u_mat=u_mat,
            t_amb=t_amb,
            rh_amb=rh_amb,
            i_solar=solar,
            cos_theta_z=0.95 if solar > 0 else 0.0,
            ach=ach,
        )

        r_eff = 1.0 / max(1e-3, step_res.g_loss + step_res.u_assembly)
        tau_seconds = c_thermal_mass * r_eff
        alpha_step = 1.0 - math.exp(-3600.0 / max(600.0, tau_seconds))

        t_in_current = t_in_current + alpha_step * (step_res.t_in - t_in_current)
        _, _, _, rh_in_current = calc_indoor_relative_humidity(t_amb, rh_amb, t_in_current)
        t_wb_in_current = calc_wet_bulb(t_in_current, rh_in_current)

        hourly_t_in.append(round(t_in_current, 2))
        hourly_t_wb_in.append(round(t_wb_in_current, 2))

        if t_wb_in_current > 28.0:
            degree_hours_wb28 += (t_wb_in_current - 28.0)

    record_hours = [int(finite_float(getattr(rec, "hour", idx), idx)) for idx, rec in enumerate(hourly_weather_records)]
    nighttime_wbs = [
        wb for hour, wb in zip(record_hours, hourly_t_wb_in) if hour >= 22 or hour < 6
    ]
    daytime_wbs = [
        wb for hour, wb in zip(record_hours, hourly_t_wb_in) if 6 <= hour <= 18
    ]
    peak_night_wb = max(nighttime_wbs) if nighttime_wbs else (hourly_t_wb_in[0] if hourly_t_wb_in else 0.0)
    peak_day_wb = max(daytime_wbs) if daytime_wbs else (max(hourly_t_wb_in) if hourly_t_wb_in else 0.0)

    # Use the records' explicit hours, not their list positions: callers may
    # supply ERA5/GFS windows rotated or starting at an arbitrary hour.
    hour_temp_pairs = list(zip(record_hours, hourly_t_in))
    daytime_t_ins = [temp for hour, temp in hour_temp_pairs if 12 <= hour < 18]
    daytime_peak = max(daytime_t_ins) if daytime_t_ins else max(hourly_t_in, default=0.0)
    evening_t_ins = [temp for hour, temp in sorted(hour_temp_pairs) if hour >= 18]
    lag_hrs = 0.0
    for t_val in evening_t_ins:
        if t_val >= (daytime_peak - 1.5):
            lag_hrs += 1.0
        else:
            break

    return DiurnalERA5SimResult(
        diurnal_heat_degree_hours_wb28=round(degree_hours_wb28, 2),
        nocturnal_heat_retention_lag_hrs=round(lag_hrs, 1),
        peak_nighttime_t_wb_in=round(peak_night_wb, 2),
        peak_daytime_t_wb_in=round(peak_day_wb, 2),
        hourly_t_in=hourly_t_in,
        hourly_t_wb_in=hourly_t_wb_in,
    )


