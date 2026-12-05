"""
Differential Spatial Privacy & Municipal Geo-Privacy Scoping Engine.
Applies randomized Laplace/Gaussian spatial noise perturbation to building centroid
coordinates on public, unauthenticated API queries, protecting informal settlement
residents from redlining or predatory displacement while preserving ward-level analytics.
"""

import math
import secrets
from typing import Tuple

from openalbedo.core.numeric import finite_float

_CSPRNG = secrets.SystemRandom()


def apply_differential_spatial_privacy(
    latitude: float,
    longitude: float,
    is_authenticated_municipal: bool = False,
    noise_radius_meters: float = 150.0,
) -> Tuple[float, float, bool]:
    """
    Returns exact coordinates for authenticated municipal scoping, or noise-perturbed
    differentially private coordinates for public unauthenticated endpoints.
    """
    if is_authenticated_municipal:
        return latitude, longitude, False

    # Convert noise radius in meters to approximate coordinate delta in degrees.
    # Clamp latitude first so cos() and the final bounds check stay meaningful.
    safe_lat = max(-90.0, min(90.0, finite_float(latitude, 0.0)))
    safe_lon = finite_float(longitude, 0.0)
    lat_rad = math.radians(safe_lat)
    m_per_lat = 111132.92
    # Avoid a near-zero divisor at the poles; 0.1 m/deg keeps noise bounded.
    m_per_lon = max(0.1, 111412.84 * math.cos(lat_rad))

    # Laplace noise from a CSPRNG (differential privacy must not be predictable).
    # Clamp |u| away from 1.0 so log(1-|u|) never reaches log(0).
    u1 = max(-0.999999, min(0.999999, _CSPRNG.uniform(-1.0, 1.0)))
    u2 = max(-0.999999, min(0.999999, _CSPRNG.uniform(-1.0, 1.0)))

    d_lat_m = noise_radius_meters * math.copysign(math.log1p(-abs(u1)), u1)
    d_lon_m = noise_radius_meters * math.copysign(math.log1p(-abs(u2)), u2)

    perturbed_lat = round(max(-90.0, min(90.0, safe_lat + d_lat_m / m_per_lat)), 6)
    # Wrap longitude into (-180, 180] after perturbation.
    perturbed_lon = round(((safe_lon + d_lon_m / m_per_lon + 180.0) % 360.0) - 180.0, 6)

    return perturbed_lat, perturbed_lon, True
