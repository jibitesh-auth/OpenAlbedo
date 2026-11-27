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
import numpy as np
from scipy.signal import fftconvolve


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
    if radius_pixels <= 0:
        return np.ones((1, 1), dtype=np.float64)

    size = 2 * radius_pixels + 1
    y, x = np.ogrid[-radius_pixels : radius_pixels + 1, -radius_pixels : radius_pixels + 1]
    mask = (x * x + y * y) <= (radius_pixels * radius_pixels)

    kernel = np.zeros((size, size), dtype=np.float64)
    kernel[mask] = 1.0
    return kernel / np.sum(kernel)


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
    diff = blue_band - red_band
    summ = blue_band + red_band + eps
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
    conv_low = fftconvolve(low_res, kernel, mode="same")
    conv_high = fftconvolve(high_res, kernel, mode="same")
    ratio = conv_low / (conv_high + eps)
    return ratio * high_res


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

    h_lit = [kc * (high_res * W)] / [kc * W + eps]
    c_lit(x,y) = [(kc * low_res) / h_lit] * high_res(x,y)
    """
    m_shadow = detect_rayleigh_shadows(blue_band, red_band, tau_shadow, eps)
    w_lit = 1.0 - m_shadow

    conv_low = fftconvolve(low_res, kernel, mode="same")
    conv_high_lit = fftconvolve(high_res * w_lit, kernel, mode="same")
    conv_w = fftconvolve(w_lit, kernel, mode="same")

    h_lit = conv_high_lit / (conv_w + eps)
    scaling = conv_low / (h_lit + eps)
    return scaling * high_res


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
