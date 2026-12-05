"""
Specular Glint Inversion and Diurnal Solar Modeling Engine.

This module implements the non-Lambertian microfacet optics and solar position
astronomy derived by Jibitesh Kumar Mishra and Ankita Singh in Research Update #13:
1. Microfacet Cook-Torrance Specular BRDF (Beckmann D, Schlick Fresnel F, Geometric Masking G)
2. Directional Specular Glint Inversion (eliminates the "Shiny Metal Roof Illusion")
3. NOAA Solar Position Algorithm (SPA) for solar vectors at any overpass time
4. Peak 2:00 PM Clear-Sky Irradiance Extrapolation and Microclimate Cooling (ACE)
"""

import math
import numpy as np
from typing import Optional, Tuple, NamedTuple

from openalbedo.core.numeric import finite_float


class GlintCorrectionResult(NamedTuple):
    i_obs: float            # Normalized observed intensity (0 to 1)
    i_spec: float           # Modeled directional specular glint intensity
    i_diffuse: float        # Recovered diffuse reflection intensity
    scale_factor: float     # Multi-spectral RGB correction factor s
    alpha_surface: float    # True physical surface albedo (clamped to min 0.10)
    is_glint_flagged: bool  # Whether specular contribution exceeded significance threshold


def calculate_half_vector(solar_vector: np.ndarray, view_vector: np.ndarray) -> np.ndarray:
    """
    Computes normalized halfway vector H = normalize(L + V).
    Maximum specular reflection occurs when surface normal N aligns with H.
    """
    total = solar_vector + view_vector
    norm = np.linalg.norm(total)
    if norm < 1e-9:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return total / norm


def _safe_unit(vec: np.ndarray) -> Optional[np.ndarray]:
    arr = np.asarray(vec, dtype=np.float64)
    norm = float(np.linalg.norm(arr))
    if not math.isfinite(norm) or norm <= 1e-12:
        return None
    return arr / norm


def cook_torrance_specular_brdf(
    normal: np.ndarray,
    solar_vector: np.ndarray,
    view_vector: np.ndarray,
    roughness_m: float = 0.15,
    refractive_index_n: float = 1.85,
) -> float:
    """
    Computes the Cook-Torrance microfacet specular BRDF:
    f_spec = (D * F * G) / [4 * (N . L) * (N . V)]
    """
    n = _safe_unit(normal)
    l = _safe_unit(solar_vector)
    v = _safe_unit(view_vector)
    if n is None or l is None or v is None:
        return 0.0

    n_dot_l = float(np.dot(n, l))
    n_dot_v = float(np.dot(n, v))

    if n_dot_l <= 1e-6 or n_dot_v <= 1e-6:
        return 0.0

    h = calculate_half_vector(l, v)
    n_dot_h = max(1e-6, min(1.0, float(np.dot(n, h))))
    v_dot_h = max(1e-6, min(1.0, float(np.dot(v, h))))

    safe_roughness = max(1e-3, finite_float(roughness_m, 0.15))
    cos_alpha = n_dot_h
    sin_alpha = math.sqrt(max(0.0, 1.0 - cos_alpha * cos_alpha))
    tan_alpha = sin_alpha / cos_alpha
    m_sq = safe_roughness * safe_roughness
    d_exponent = -(tan_alpha * tan_alpha) / m_sq
    
    # Safe order of evaluation prevents inf * 0.0 = NaN at grazing angles
    denom_d = math.pi * m_sq * (cos_alpha ** 4)
    if denom_d <= 1e-12 or d_exponent < -700.0:
        d_distribution = 0.0
    else:
        d_distribution = math.exp(d_exponent) / denom_d

    safe_n = max(1.0, finite_float(refractive_index_n, 1.85))
    f0 = ((safe_n - 1.0) / (safe_n + 1.0)) ** 2
    f_fresnel = f0 + (1.0 - f0) * ((1.0 - v_dot_h) ** 5)

    g1 = (2.0 * n_dot_h * n_dot_v) / v_dot_h
    g2 = (2.0 * n_dot_h * n_dot_l) / v_dot_h
    g_geometry = min(1.0, max(0.0, g1), max(0.0, g2))

    denominator = 4.0 * n_dot_l * n_dot_v
    return (d_distribution * f_fresnel * g_geometry) / denominator


def invert_specular_glint(
    observed_intensity: float,
    alpha_base: float,
    normal: np.ndarray,
    solar_vector: np.ndarray,
    view_vector: np.ndarray,
    roughness_m: float = 0.15,
    ks: float = 0.65,
    refractive_index_n: float = 1.85,
    significance_threshold: float = 0.05,
    min_physical_albedo: float = 0.10,
) -> GlintCorrectionResult:
    """
    Evaluates specular reflection and subtracts modeled solar flash:
    I_spec = ks * f_spec * (N . L)
    I_diffuse = max(0, I_obs - I_spec)
    alpha_surface = max(min_physical_albedo, alpha_base - I_spec)
    """
    safe_obs_val = finite_float(observed_intensity, 0.20)
    safe_base_val = finite_float(alpha_base, 0.20)
    obs = max(0.0, safe_obs_val)
    base = max(0.0, min(1.0, safe_base_val))
    n = _safe_unit(normal)
    l = _safe_unit(solar_vector)
    if n is None or l is None:
        return GlintCorrectionResult(
            i_obs=obs,
            i_spec=0.0,
            i_diffuse=obs,
            scale_factor=1.0,
            alpha_surface=base,
            is_glint_flagged=False,
        )

    n_dot_l = max(0.0, float(np.dot(n, l)))
    f_spec = cook_torrance_specular_brdf(
        normal=n,
        solar_vector=l,
        view_vector=view_vector,
        roughness_m=roughness_m,
        refractive_index_n=refractive_index_n,
    )

    safe_ks = max(0.0, min(1.0, finite_float(ks, 0.65)))
    safe_threshold = max(0.0, finite_float(significance_threshold, 0.05))
    safe_floor = max(0.0, min(1.0, finite_float(min_physical_albedo, 0.10)))
    i_spec = safe_ks * f_spec * n_dot_l
    is_flagged = i_spec > safe_threshold

    if is_flagged:
        i_diffuse = max(0.0, obs - i_spec)
        scale_factor = i_diffuse / max(obs, 1e-6)
        # The physical floor exists to prevent a flagged specular flash from
        # driving the recovered diffuse albedo below realistic dark-surface
        # values. Collapsing the floor to `base` for dark roofs would silently
        # disable the correction for the metal roofs it was designed for.
        alpha_surface = max(safe_floor, base - i_spec)
    else:
        i_diffuse = obs
        scale_factor = 1.0
        alpha_surface = base

    return GlintCorrectionResult(
        i_obs=obs,
        i_spec=i_spec,
        i_diffuse=i_diffuse,
        scale_factor=scale_factor,
        alpha_surface=alpha_surface,
        is_glint_flagged=is_flagged,
    )


def compute_solar_position(
    latitude_deg: float,
    day_of_year: int,
    solar_hour: float = 14.0,  # 2:00 PM standard afternoon peak
) -> Tuple[float, float, np.ndarray]:
    """
    Computes solar geometry using standard NOAA Solar Position equations:
    - Hour angle: omega = 15.0 * (solar_hour - 12.0) degrees (at 2:00 PM, omega = +30 deg)
    - Solar declination: delta = 23.45 * sin(2*pi/365 * (day - 81))
    - Zenith angle: cos(theta_z) = sin(phi)*sin(delta) + cos(phi)*cos(delta)*cos(omega)

    Returns:
    (zenith_deg, azimuth_deg, solar_unit_vector)
    """
    lat_val = finite_float(latitude_deg, 20.29)
    safe_lat = max(-89.9, min(89.9, lat_val))

    day_val = finite_float(day_of_year, 135.0)
    safe_day = max(1, min(366, int(day_val)))

    sh_val = finite_float(solar_hour, 14.0)
    safe_hour = max(0.0, min(24.0, sh_val))
    
    phi = math.radians(safe_lat)
    delta = math.radians(23.45 * math.sin(math.radians((360.0 / 365.0) * (safe_day - 81))))
    omega = math.radians(15.0 * (safe_hour - 12.0))

    cos_theta_z = math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.cos(omega)
    cos_theta_z = max(-1.0, min(1.0, cos_theta_z))
    theta_z = math.acos(cos_theta_z)

    # Solar Azimuth Angle
    sin_theta_z = math.sin(theta_z)
    if sin_theta_z > 1e-5:
        cos_azimuth = (math.sin(delta) * math.cos(phi) - math.cos(delta) * math.sin(phi) * math.cos(omega)) / sin_theta_z
        cos_azimuth = max(-1.0, min(1.0, cos_azimuth))
        azimuth = math.acos(cos_azimuth)
        if omega > 0:
            azimuth = 2.0 * math.pi - azimuth
    else:
        azimuth = 0.0

    # 3D Unit Solar Vector L pointing toward the solar disc
    # Coordinate system: [East, North, Up]
    l_x = math.sin(theta_z) * math.sin(azimuth)
    l_y = math.sin(theta_z) * math.cos(azimuth)
    l_z = math.cos(theta_z)
    solar_vector = np.array([l_x, l_y, l_z], dtype=np.float64)
    solar_vector /= np.linalg.norm(solar_vector)

    return math.degrees(theta_z), math.degrees(azimuth), solar_vector


def calc_peak_solar_irradiance(
    cos_theta_z: float,
    i0: float = 1361.0,
    tau_b: float = 0.70,
    tau_d: float = 0.18,
) -> float:
    """
    Estimates 2:00 PM clear-sky global horizontal solar irradiance:
    G_peak = I0 * tau_b * cos(theta_z) + I0 * tau_d
    Typically ~950 to 1,050 W/m2 at solar noon/early afternoon.
    """
    safe_cos = finite_float(cos_theta_z, 0.0)
    if safe_cos <= 0.0:
        return 0.0
    safe_i0 = max(0.0, finite_float(i0, 1361.0))
    safe_tb = max(0.0, min(1.0, finite_float(tau_b, 0.70)))
    safe_td = max(0.0, min(1.0, finite_float(tau_d, 0.18)))
    return safe_i0 * safe_tb * safe_cos + safe_i0 * safe_td


def calc_albedo_cooling_effectiveness(
    total_effective_cool_area_m2: float,
    city_area_m2: float,
    ace_factor: float = 4.0,
) -> float:
    """
    Computes ambient urban air temperature reduction:
    Delta_T = 4.0 * [Total Effective Cool Area / City Area]
    Based on the empirical sensitivity of 0.4 C cooling per 0.10 increase in citywide albedo.
    """
    safe_city = finite_float(city_area_m2, 0.0)
    if safe_city <= 0.0:
        return 0.0
    safe_cool = max(0.0, finite_float(total_effective_cool_area_m2, 0.0))
    safe_ace = max(0.0, finite_float(ace_factor, 4.0))
    delta_city_albedo = safe_cool / safe_city
    return safe_ace * delta_city_albedo
