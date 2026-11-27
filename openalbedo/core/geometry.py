"""
3-Tier Urban Geometry and Canyon Gating Engine.

This module implements the geometry architecture derived by Jibitesh Kumar Mishra
and Ankita Singh in Research Update #12:
1. Tier 1: Inward Vector Core Buffering (P_core = Erode(P, 1.0 m)) and Pole of Inaccessibility (PIA)
2. Tier 2: Urban Canyon Gating via Sky View Factor (SVF = cos(arctan(2H / W)))
   - Overrides diffuse white coatings in deep corridors (SVF < 0.35) to prevent street heat trapping.
3. Tier 3: Analytical Lambertian Tilt and Solar-Normal Correction
   - alpha_surface = alpha_image * [D(k . s) + I] / [D(n . s) + I]
"""

import math
import numpy as np
from typing import Optional, Tuple, NamedTuple
from shapely.geometry import Polygon, Point, MultiPolygon
from shapely.ops import polylabel


class CanyonGatingResult(NamedTuple):
    svf: float
    is_open_sky: bool
    recommended_intervention: str
    rationale: str


def erode_building_core(
    polygon: Polygon,
    erosion_distance_meters: float = 1.0,
) -> Optional[Polygon]:
    """
    Tier 1 Vector Core Buffering:
    P_core = Erode(P_building, 1.0 m)

    Strips boundary gutters, eave drop-shadows, and vertical wall lean (parallax)
    caused by off-nadir satellite viewing angles.
    Returns None if polygon is too small to withstand erosion.
    """
    if polygon.is_empty or not polygon.is_valid:
        polygon = polygon.buffer(0)  # Clean invalid geometries
        if polygon.is_empty:
            return None

    erosion_dist = erosion_distance_meters
    if is_wgs84_polygon(polygon):
        # Convert metric buffer to approximate local geographic degrees
        lat_rad = math.radians(polygon.centroid.y)
        meters_per_deg = 111320.0 * max(0.2, math.cos(lat_rad))
        erosion_dist = erosion_distance_meters / meters_per_deg

    eroded = polygon.buffer(-erosion_dist)
    if eroded.is_empty:
        # If 1.0 m is too aggressive for a tiny building, try smaller erosion
        eroded = polygon.buffer(-erosion_dist * 0.5)
        if eroded.is_empty:
            return None

    if isinstance(eroded, MultiPolygon):
        # Keep the largest interior polygon
        return max(eroded.geoms, key=lambda p: p.area)
    return eroded


def get_pole_of_inaccessibility(
    polygon: Polygon,
    precision: float = 0.2,
) -> Tuple[float, float]:
    """
    Computes the Pole of Inaccessibility (PIA) — the interior coordinate
    that is furthest from any polygon boundary.

    Guarantees valid interior patch extraction even on non-convex layouts
    (L-shaped, U-shaped, or courtyard buildings) where geometric centroids fall outside.
    """
    if polygon.is_empty:
        raise ValueError("Cannot calculate Pole of Inaccessibility on empty polygon.")

    label_point = polylabel(polygon, tolerance=precision)
    return float(label_point.x), float(label_point.y)


def calculate_sky_view_factor(
    building_height_meters: float,
    street_width_meters: float,
) -> float:
    """
    Computes the street corridor Sky View Factor:
    SVF = cos(arctan(2 * Height / Width))

    Measures fraction of open sky hemisphere visible from the street center.
    Values range from 0.0 (infinitely deep canyon) to 1.0 (unobstructed flat terrain).
    """
    if street_width_meters <= 0:
        return 0.0
    if building_height_meters <= 0:
        return 1.0

    aspect_ratio = (2.0 * building_height_meters) / street_width_meters
    theta = math.atan(aspect_ratio)
    return float(math.cos(theta))


def evaluate_canyon_intervention_safety(
    building_height_meters: float,
    street_width_meters: float,
    svf_threshold: float = 0.35,
) -> CanyonGatingResult:
    """
    Tier 2 Macro-Geometry Safety Gate:
    Prevents diffuse white cool roofs in narrow canyons from trapping reflected
    shortwave radiation against opposing facades and overheating pedestrians.
    """
    svf = calculate_sky_view_factor(building_height_meters, street_width_meters)
    is_open = svf >= svf_threshold

    if is_open:
        recommended = "High-Albedo Cool Coating (Elastomeric / Mosaic)"
        rationale = (
            f"SVF ({svf:.2f}) >= {svf_threshold:.2f}: Unobstructed sky dome. "
            "Reflected shortwave radiation escapes directly to space without trapping."
        )
    else:
        recommended = "Terrace Garden / Green Roof / Solar Canopy / Retroreflective Micro-Prisms"
        rationale = (
            f"SVF ({svf:.2f}) < {svf_threshold:.2f}: Deep urban canyon. Diffuse white paint "
            "would scatter shortwave radiation into opposing facades, heating street alleys. "
            "Redirected to non-scattering evapotranspiration or directional zenith venting."
        )

    return CanyonGatingResult(
        svf=svf,
        is_open_sky=is_open,
        recommended_intervention=recommended,
        rationale=rationale,
    )


def lambertian_tilt_correction(
    alpha_image: float,
    normal_vector: np.ndarray,
    solar_vector: np.ndarray,
    direct_fraction: float = 0.85,
    diffuse_fraction: float = 0.15,
) -> float:
    """
    Tier 3 Micro-Geometry Analytical Inversion:
    Normalizes the Slanted Shadow Illusion under the Lambertian assumption:

    alpha_surface = alpha_image * [D*(k . s) + I] / [max(0, D*(n . s)) + I*(pi - gamma)/pi]

    Where:
    - alpha_image: Observed reflectance assuming horizontal flat plane
    - normal_vector (n): 3D unit surface normal of the roof plane
    - solar_vector (s): 3D unit vector toward the solar disc
    - direct_fraction (D): Direct solar irradiance ratio (~0.85)
    - diffuse_fraction (I): Skylight diffuse irradiance ratio (~0.15)
    - k: Vertical zenith unit vector [0, 0, 1]
    """
    n = normal_vector / np.linalg.norm(normal_vector)
    s = solar_vector / np.linalg.norm(solar_vector)
    k = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    # Surface tilt (zenith angle gamma)
    gamma = math.acos(max(-1.0, min(1.0, float(n[2]))))

    k_dot_s = max(0.0, float(np.dot(k, s)))
    n_dot_s = max(0.0, float(np.dot(n, s)))

    # Incident flux on flat horizontal surface
    horizontal_flux = direct_fraction * k_dot_s + diffuse_fraction

    # Incident flux on sloped surface
    sky_fraction = (math.pi - gamma) / math.pi
    sloped_flux = direct_fraction * n_dot_s + diffuse_fraction * sky_fraction

    if sloped_flux <= 1e-4:
        return alpha_image

    return alpha_image * (horizontal_flux / sloped_flux)


def is_wgs84_polygon(polygon: Polygon) -> bool:
    """
    Detects whether a polygon uses geographic WGS84 (lon, lat) degree coordinates
    rather than projected metric (x, y) coordinates.
    """
    if polygon.is_empty:
        return False
    minx, miny, maxx, maxy = polygon.bounds
    within_lon_lat = (-180.0 <= minx <= 180.0) and (-180.0 <= maxx <= 180.0) and (-90.0 <= miny <= 90.0) and (-90.0 <= maxy <= 90.0)
    return within_lon_lat and polygon.area < 0.05


def compute_polygon_area_m2(polygon: Polygon) -> float:
    """
    Computes polygon surface area in square meters globally.
    Automatically detects WGS84 (lon, lat) polygons and applies exact
    WGS84 ellipsoid latitude-dependent meters-per-degree scaling at the
    polygon centroid. Projected metric polygons return polygon.area directly.
    """
    if polygon.is_empty:
        return 0.0
    if not is_wgs84_polygon(polygon):
        return float(polygon.area)

    lat_rad = math.radians(polygon.centroid.y)
    m_per_deg_lat = (
        111132.92
        - 559.82 * math.cos(2.0 * lat_rad)
        + 1.175 * math.cos(4.0 * lat_rad)
    )
    m_per_deg_lon = (
        111412.84 * math.cos(lat_rad)
        - 93.5 * math.cos(3.0 * lat_rad)
    )
    return float(polygon.area * abs(m_per_deg_lat * m_per_deg_lon))
