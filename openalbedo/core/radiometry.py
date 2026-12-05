"""
Radiometric and Spatial Calibration Engine (Tiers 1-3).

This module implements the mathematical formulations derived by Ankita Singh
and Jibitesh Kumar Mishra in Research Updates #9 and #10:
1. Inverse-sRGB Gamma Linearization (cancels 8-bit web display curves)
2. Spatial/Spectral Decoupling (ITU-R BT.601 relative luminance stencil)
3. Bonafoni & Sekertekin (2020) Narrow-to-Broadband Solar Albedo Conversion
4. Shadow-Harmonized Convolutional Calibration (SH-CC) with Rayleigh Blue Masking
5. CARE (Causal Adaptive Radiometric Engine) Exponential Recency Weighting
"""

import math
from typing import List, Tuple, Optional
import numpy as np
from scipy.signal import fftconvolve

from openalbedo.core.numeric import finite_float


# Bonafoni & Sekertekin (2020) narrow-to-broadband model coefficients for Sentinel-2
BONAFONI_WEIGHTS = {
    "B2": 0.2266,   # Blue (490 nm)
    "B3": 0.1236,   # Green (560 nm)
    "B4": 0.1573,   # Red (665 nm)
    "B8": 0.3417,   # Near-Infrared (842 nm)
    "B11": 0.1170,  # Shortwave Infrared 1 (1610 nm)
    "B12": 0.0338,  # Shortwave Infrared 2 (2190 nm)
}


def inverse_srgb_linearization(digital_numbers: np.ndarray, gamma: float = 2.2) -> np.ndarray:
    """
    Cancels display gamma decompression on pre-rendered 8-bit web tiles:
    h_linear = (DN / 255.0) ^ 2.2
    
    Ensures linear radiative flux conservation across convolutional spatial averaging:
    (kc * h^gamma) / (kc * h)^gamma != 1, whereas linear flux cancels accurately.
    """
    dn_clamped = np.clip(digital_numbers, 0.0, 255.0) / 255.0
    return np.power(dn_clamped, gamma)


def rgb_to_relative_luminance(
    r_linear: np.ndarray,
    g_linear: np.ndarray,
    b_linear: np.ndarray,
) -> np.ndarray:
    """
    Converts 3-band high-res optical imagery into a single achromatic spatial guide
    using ITU-R BT.601 relative luminance weights:
    h(x,y) = 0.299*R + 0.587*G + 0.114*B

    Decouples spatial geometry from spectral physics without hallucinating synthetic NIR.
    """
    return 0.299 * r_linear + 0.587 * g_linear + 0.114 * b_linear


def bonafoni_sekertekin_albedo(
    b2: np.ndarray,
    b3: np.ndarray,
    b4: np.ndarray,
    b8: np.ndarray,
    b11: np.ndarray,
    b12: np.ndarray,
) -> np.ndarray:
    """
    Converts Sentinel-2 Level-2A surface reflectance bands into broadband solar albedo
    using the validated empirical model of Bonafoni & Sekertekin (2020):
    Albedo = 0.2266*B2 + 0.1236*B3 + 0.1573*B4 + 0.3417*B8 + 0.1170*B11 + 0.0338*B12
    """
    return (
        BONAFONI_WEIGHTS["B2"] * b2
        + BONAFONI_WEIGHTS["B3"] * b3
        + BONAFONI_WEIGHTS["B4"] * b4
        + BONAFONI_WEIGHTS["B8"] * b8
        + BONAFONI_WEIGHTS["B11"] * b11
        + BONAFONI_WEIGHTS["B12"] * b12
    )


def circular_averaging_kernel(radius_pixels: int) -> np.ndarray:
    """
    Generates a 2D discrete circular averaging disk kernel kc(x,y)
    with total volume normalized to exactly 1.0.
    """
    radius = int(round(radius_pixels))
    if radius <= 0:
        return np.ones((1, 1), dtype=np.float64)

    size = 2 * radius + 1
    y, x = np.ogrid[-radius : radius + 1, -radius : radius + 1]
    mask = (x * x + y * y) <= (radius * radius)

    kernel = np.zeros((size, size), dtype=np.float64)
    kernel[mask] = 1.0
    total = float(np.sum(kernel))
    return kernel / total if total > 0.0 else np.ones((1, 1), dtype=np.float64)


def detect_rayleigh_shadows(
    blue_band: np.ndarray,
    red_band: np.ndarray,
    tau_shadow: float = 0.15,
    eps: float = 1e-4,
) -> np.ndarray:
    """
    Detects deep urban cast shadows using Rayleigh atmospheric diffuse blue scattering:
    Because cast shadows are illuminated primarily by the blue sky dome, blue reflectance
    substantially exceeds red reflectance in shadowed pixels.

    M_shadow(x,y) = 1 if (Blue - Red) / (Blue + Red + eps) > tau_shadow
    """
    blue = np.nan_to_num(np.asarray(blue_band, dtype=np.float64), nan=0.0)
    red = np.nan_to_num(np.asarray(red_band, dtype=np.float64), nan=0.0)
    if blue.shape != red.shape:
        raise ValueError(f"Band shape mismatch: blue {blue.shape} vs red {red.shape}.")

    diff = blue - red
    summ = np.maximum(blue + red, 0.0) + max(float(eps), 1e-8)
    ratio = diff / summ
    return (ratio > tau_shadow).astype(np.float64)


def convolutional_calibration(
    high_res: np.ndarray,
    low_res: np.ndarray,
    kernel: np.ndarray,
    eps: float = 1e-5,
) -> np.ndarray:
    """
    Baseline Convolutional Calibration:
    c(x,y) = [(kc * low_res) / (kc * high_res + eps)] * high_res(x,y)

    Guarantees local energy conservation across the kernel footprint:
    kc * c == kc * low_res
    """
    hi = np.nan_to_num(np.asarray(high_res, dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0)
    lo = np.nan_to_num(np.asarray(low_res, dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0)
    if hi.shape != lo.shape:
        raise ValueError(f"Shape mismatch: high_res {hi.shape} vs low_res {lo.shape}.")

    conv_low = np.maximum(fftconvolve(lo, kernel, mode="same"), 0.0)
    conv_high = np.maximum(fftconvolve(hi, kernel, mode="same"), 0.0)
    safe_eps = max(float(eps), 1e-8)
    ratio = conv_low / (conv_high + safe_eps)
    return np.clip(ratio * hi, 0.0, 1.0)


def shadow_harmonized_calibration(
    high_res: np.ndarray,
    low_res: np.ndarray,
    blue_band: np.ndarray,
    red_band: np.ndarray,
    kernel: np.ndarray,
    tau_shadow: float = 0.15,
    eps: float = 1e-5,
) -> np.ndarray:
    """
    Shadow-Harmonized Convolutional Calibration (SH-CC):
    Resolves denominator collapse when high-res imagery contains cast shadows
    not present in contemporaneous Sentinel-2 passes.

    Falls back smoothly to unmasked local ratio where the entire kernel footprint
    is shadowed (preventing 1/eps blowups).
    """
    hi = np.nan_to_num(np.asarray(high_res, dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0)
    lo = np.nan_to_num(np.asarray(low_res, dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0)
    if hi.shape != lo.shape:
        raise ValueError(f"Shape mismatch: high_res {hi.shape} vs low_res {lo.shape}.")

    m_shadow = detect_rayleigh_shadows(blue_band, red_band, tau_shadow, max(eps, 1e-4))
    w_lit = 1.0 - m_shadow
    safe_eps = max(float(eps), 1e-8)

    conv_low = np.maximum(fftconvolve(lo, kernel, mode="same"), 0.0)
    conv_high = np.maximum(fftconvolve(hi, kernel, mode="same"), 0.0)
    conv_high_lit = np.maximum(fftconvolve(hi * w_lit, kernel, mode="same"), 0.0)
    conv_w = np.maximum(fftconvolve(w_lit, kernel, mode="same"), 0.0)

    lit_sufficient = conv_w > 1e-3
    h_lit = np.where(lit_sufficient, conv_high_lit / np.maximum(conv_w, safe_eps), conv_high)
    scaling = np.where(h_lit > safe_eps, conv_low / np.maximum(h_lit, safe_eps), 1.0)
    scaling = np.clip(scaling, 0.0, 5.0)
    return np.clip(scaling * hi, 0.0, 1.0)


def care_exponential_weights(
    delta_days_list: list[float],
    lambda_decay: float = 0.05,
) -> np.ndarray:
    """
    Computes purely causal exponential recency weights for historical passes (D0 - delta_t -> D0):
    w_i = exp(-lambda_decay * delta_t_i)

    Recent observations contribute most heavily. Eliminates Google's 50-day future-look requirement.
    Weights are normalized so sum(weights) == 1.0.
    """
    if not delta_days_list:
        return np.array([], dtype=np.float64)

    raw_weights = np.array(
        [math.exp(-lambda_decay * dt) for dt in delta_days_list],
        dtype=np.float64,
    )
    total = np.sum(raw_weights)
    if total <= 0:
        return np.ones_like(raw_weights) / len(raw_weights)
    return raw_weights / total


def care_soiling_and_aod_decay(
    delta_days_list: List[float],
    aod_list: Optional[List[float]] = None,
    sar_moisture_list: Optional[List[float]] = None,
    k_soiling: float = 0.003,
    lambda_decay: float = 0.05,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Enhanced CARE (Causal Adaptive Radiometric Engine) with Urban Soiling & AOD Extinction.
    1. Soiling degradation factor: S(t) = exp(-k_soiling * delta_t)
    2. Atmospheric AOD transmittance factor: T_aod = exp(-tau_aod * 1.5)
    3. Sentinel-1 SAR moisture attenuation factor: W_sar = 1.0 - 0.25 * moisture

    Returns:
    (normalized_weights, soiling_degradation_factors)
    """
    if not delta_days_list:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    n = len(delta_days_list)
    aods = aod_list if aod_list and len(aod_list) == n else [0.2] * n
    sars = sar_moisture_list if sar_moisture_list and len(sar_moisture_list) == n else [0.0] * n

    raw_weights = []
    soiling_factors = []

    for dt, aod, sar in zip(delta_days_list, aods, sars):
        dt_safe = max(0.0, finite_float(dt, 0.0))
        aod_safe = max(0.05, min(2.0, finite_float(aod, 0.2)))
        sar_safe = max(0.0, min(1.0, finite_float(sar, 0.0)))

        # Docstring contract: T_aod = exp(-tau_aod * 1.5).  The old 0.25
        # coefficient hugely under-penalised hazy historical passes.
        t_aod = math.exp(-1.5 * aod_safe)
        f_soiling = math.exp(-k_soiling * dt_safe)
        soiling_factors.append(f_soiling)

        f_sar = 1.0 - 0.25 * sar_safe
        # A soiled historical observation is not equally trustworthy: apply
        # the computed degradation factor to the causal weight as well.
        w_i = math.exp(-lambda_decay * dt_safe) * t_aod * f_soiling * f_sar
        raw_weights.append(w_i)

    weights_arr = np.array(raw_weights, dtype=np.float64)
    soiling_arr = np.array(soiling_factors, dtype=np.float64)

    total_w = np.sum(weights_arr)
    if total_w <= 0:
        norm_weights = np.ones_like(weights_arr) / max(1, n)
    else:
        norm_weights = weights_arr / total_w

    return norm_weights, soiling_arr


def spectral_unmixing_albedo(
    high_res_rgb: np.ndarray,
    low_res_albedo: np.ndarray,
    endmembers: Optional[np.ndarray] = None,
    psf_kernel: Optional[np.ndarray] = None,
    reg_lambda: float = 0.01,
) -> np.ndarray:
    """
    Physics-Informed Spectral-Spatial Unmixing for Dense Informal Settlements.
    Unmixes sub-meter RGB spatial brightness from coarse Sentinel-2 (10m) pixels
    using constrained spatial-spectral abundance mapping, preventing false NIR/SWIR
    hallucinations in mixed high-density urban slums.
    """
    rgb = np.nan_to_num(np.asarray(high_res_rgb, dtype=np.float64), nan=0.0)
    lo = np.nan_to_num(np.asarray(low_res_albedo, dtype=np.float64), nan=0.0)

    if rgb.shape[:2] != lo.shape[:2]:
        raise ValueError(f"Shape mismatch: RGB {rgb.shape} vs Low-Res {lo.shape}")

    if endmembers is not None:
        end_mat = np.asarray(endmembers, dtype=np.float64)
        # Endmembers are rows of (n_endmembers, 3) RGB reflectance spectra.
        if end_mat.ndim == 2 and end_mat.shape[1] == 3 and rgb.ndim == 3 and rgb.shape[2] == 3:
            # Normalize each spectrum by its own brightness before projection.
            normalized = end_mat / np.maximum(1e-5, np.sum(end_mat, axis=1, keepdims=True))
            # Unmix RGB into per-class abundances (H, W, K).
            abundances = np.dot(rgb, np.linalg.pinv(normalized))
            # Collapse the abundance cube to a scalar luminance albedo using the
            # same BT.601 weights used for the no-endmember path below.
            class_luminance = normalized @ np.array([0.299, 0.587, 0.114], dtype=np.float64)
            rgb = np.tensordot(abundances, class_luminance, axes=([2], [0]))

    if rgb.ndim == 3 and rgb.shape[2] == 3:
        spatial_intensity = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    else:
        spatial_intensity = rgb

    if psf_kernel is None:
        psf_kernel = circular_averaging_kernel(3)

    conv_intensity = np.maximum(fftconvolve(spatial_intensity, psf_kernel, mode="same"), 1e-5)
    conv_lo = np.maximum(fftconvolve(lo, psf_kernel, mode="same"), 1e-5)

    abundance_ratio = conv_lo / (conv_intensity + reg_lambda)
    unmixed_albedo = spatial_intensity * abundance_ratio

    return np.clip(unmixed_albedo, 0.0, 1.0)


def calculate_dynamic_soiling_and_monsoon_washoff(
    a_clean: float,
    days_since_application: float,
    rainfall_mm: float = 0.0,
    k_soiling: float = 0.005,
    s_max: float = 0.35,
    washoff_threshold_mm: float = 10.0,
    washoff_efficiency: float = 0.85,
) -> float:
    """
    Computes dynamic rooftop albedo decay due to airborne particulate soiling
    and subsequent monsoon rainfall wash-off recovery.

    A(t) = A_clean * [(1 - S_max) + S_max * exp(-k_soil * t)] + Delta_A_wash
    """
    days = max(0.0, finite_float(days_since_application, 0.0))
    a0 = max(0.0, min(1.0, finite_float(a_clean, 0.20)))
    rain = max(0.0, finite_float(rainfall_mm, 0.0))
    
    # Exponential particulate dust degradation
    soiling_decay = (1.0 - s_max) + s_max * math.exp(-k_soiling * days)
    a_soiled = a0 * soiling_decay

    # Monsoon rainfall cleaning recovery
    if rain >= washoff_threshold_mm:
        rain_factor = min(1.0, (rain - washoff_threshold_mm) / 50.0)
        wash_recovery = (a0 - a_soiled) * washoff_efficiency * (0.5 + 0.5 * rain_factor)
    else:
        wash_recovery = 0.0

    return float(np.clip(a_soiled + wash_recovery, 0.0, 1.0))


