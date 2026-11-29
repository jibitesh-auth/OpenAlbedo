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
from typing import Any, Optional, Tuple, NamedTuple
from shapely.geometry import Polygon, Point, MultiPolygon
from shapely.ops import polylabel


class CanyonGatingResult(NamedTuple):
    svf: float
    is_open_sky: bool
    recommended_intervention: str
    rationale: str


def _extract_largest_polygon(geom: Any) -> Optional[Polygon]:
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, Polygon):
        return geom
    if isinstance(geom, MultiPolygon):
        return max(geom.geoms, key=lambda p: p.area) if geom.geoms else None
    if hasattr(geom, "geoms"):
        polys = [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
        return max(polys, key=lambda p: p.area) if polys else None
    return None


def _wgs84_meters_per_degree(lat_deg: float) -> Tuple[float, float]:
    lat_rad = math.radians(lat_deg)
    m_per_deg_lat = (
        111132.92
        - 559.82 * math.cos(2.0 * lat_rad)
        + 1.175 * math.cos(4.0 * lat_rad)
    )
    m_per_deg_lon = max(
        1.0,
        abs(111412.84 * math.cos(lat_rad) - 93.5 * math.cos(3.0 * lat_rad)),
    )
    return abs(m_per_deg_lon), abs(m_per_deg_lat)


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
        polygon = polygon.buffer(0)
    poly = _extract_largest_polygon(polygon)
    if poly is None or poly.is_empty:
        return None

    if is_wgs84_polygon(poly):
        from shapely.affinity import scale

        centroid = poly.centroid
        m_lon_raw, m_lat_raw = _wgs84_meters_per_degree(centroid.y)
        m_lon = max(1e-4, m_lon_raw)
        m_lat = max(1e-4, m_lat_raw)
        local_metric = scale(poly, xfact=m_lon, yfact=m_lat, origin=(centroid.x, centroid.y))
        eroded_m = local_metric.buffer(-erosion_distance_meters)
        if eroded_m.is_empty:
            eroded_m = local_metric.buffer(-erosion_distance_meters * 0.5)
        eroded_poly = _extract_largest_polygon(eroded_m)
        if eroded_poly is None:
            return None
        return _extract_largest_polygon(
            scale(eroded_poly, xfact=1.0 / m_lon, yfact=1.0 / m_lat, origin=(centroid.x, centroid.y))
        )

    eroded = poly.buffer(-erosion_distance_meters)
    if eroded.is_empty:
        eroded = poly.buffer(-erosion_distance_meters * 0.5)
    return _extract_largest_polygon(eroded)


def get_pole_of_inaccessibility(
    polygon: Polygon,
    precision: float = 0.2,
) -> Tuple[float, float]:
    """
    Computes the Pole of Inaccessibility (PIA) — the interior coordinate
    that is furthest from any polygon boundary.
    """
    poly = _extract_largest_polygon(polygon)
    if poly is None or poly.is_empty:
        raise ValueError("Cannot calculate Pole of Inaccessibility on empty polygon.")

    if not poly.is_valid:
        poly = _extract_largest_polygon(poly.buffer(0))
        if poly is None or poly.is_empty:
            centroid = polygon.centroid
            return float(centroid.x), float(centroid.y)

    tol = max(1e-7, float(precision))
    if is_wgs84_polygon(poly):
        tol = max(1e-7, tol / 111320.0)
    try:
        label_point = polylabel(poly, tolerance=tol)
        return float(label_point.x), float(label_point.y)
    except Exception:
        centroid = poly.centroid
        return float(centroid.x), float(centroid.y)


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
    safe_width = float(street_width_meters) if math.isfinite(float(street_width_meters or 0.0)) else 14.0
    safe_height = float(building_height_meters) if math.isfinite(float(building_height_meters or 0.0)) else 6.0

    if safe_width <= 0:
        return 0.0
    if safe_height <= 0:
        return 1.0

    aspect_ratio = (2.0 * safe_height) / safe_width
    if not math.isfinite(aspect_ratio):
        return 0.0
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
    safe_alpha = max(0.0, min(1.0, float(alpha_image))) if math.isfinite(float(alpha_image or 0.0)) else 0.20
    n_arr = np.asarray(normal_vector, dtype=np.float64).ravel()
    s_arr = np.asarray(solar_vector, dtype=np.float64).ravel()
    if n_arr.size < 3 or s_arr.size < 3:
        return float(safe_alpha)

    n_norm = float(np.linalg.norm(n_arr[:3]))
    s_norm = float(np.linalg.norm(s_arr[:3]))
    if n_norm <= 1e-12 or s_norm <= 1e-12:
        return float(safe_alpha)

    n = n_arr[:3] / n_norm
    s = s_arr[:3] / s_norm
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
        return float(safe_alpha)

    corrected = safe_alpha * (horizontal_flux / sloped_flux)
    return float(max(0.0, min(1.0, corrected)))


def is_wgs84_polygon(polygon: Polygon) -> bool:
    """
    Detects whether a polygon uses geographic WGS84 (lon, lat) degree coordinates
    rather than projected metric (x, y) coordinates.
    """
    if polygon.is_empty:
        return False
    minx, miny, maxx, maxy = polygon.bounds
    within_lon_lat = (-180.0 <= minx <= 180.0) and (-180.0 <= maxx <= 180.0) and (-90.0 <= miny <= 90.0) and (-90.0 <= maxy <= 90.0)
    span_x = abs(maxx - minx)
    span_y = abs(maxy - miny)
    return within_lon_lat and (polygon.area < 0.05 or (span_x < 2.0 and span_y < 2.0 and polygon.area < 2.0))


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

    m_per_deg_lon, m_per_deg_lat = _wgs84_meters_per_degree(polygon.centroid.y)
    return float(polygon.area * m_per_deg_lat * m_per_deg_lon)
