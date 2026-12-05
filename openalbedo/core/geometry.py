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

from openalbedo.core.numeric import finite_float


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
    safe_width = finite_float(street_width_meters, 14.0)
    safe_height = finite_float(building_height_meters, 6.0)

    if safe_width <= 0:
        return 0.0
    if safe_height <= 0:
        return 1.0

    aspect_ratio = (2.0 * safe_height) / safe_width
    if not math.isfinite(aspect_ratio):
        return 0.0
    theta = math.atan(aspect_ratio)
    return float(math.cos(theta))


def calculate_roof_sky_view_factor(
    roof_height_meters: float,
    neighbour_height_meters: float,
    street_width_meters: float,
) -> float:
    """
    Sky view factor of a flat ROOF between two long neighbouring buildings.

    A roof only sends reflected sunlight into its surroundings if the neighbours rise
    above it. For a differential horizontal strip at the roof centre, the 2D view factor
    to one infinitely long vertical wall of excess height dH at horizontal distance d is
    (1 - d / sqrt(d^2 + dH^2)) / 2 (Hottel crossed strings). With a wall on both sides at
    d = W/2 the roof's sky view is

        SVF_roof = cos(arctan(2 * max(0, H_n - H_r) / W))

    which reduces to the street-floor formula cos(arctan(2H/W)) when H_r = 0 and to 1
    when the roof is level with or above its neighbours. Use this, not the street-floor
    SVF, to decide whether a reflective roof coating could heat nearby facades.
    """
    w = finite_float(street_width_meters, 14.0)
    excess = max(0.0, finite_float(neighbour_height_meters, 0.0) - finite_float(roof_height_meters, 0.0))
    if excess <= 0.0:
        return 1.0
    if w <= 0.0:
        return 0.0
    return float(math.cos(math.atan(2.0 * excess / w)))


def estimate_neighbour_heights(
    lons: Any,
    lats: Any,
    heights_m: Any,
    street_widths_m: Any,
    areas_m2: Any,
    quantile: float = 0.75,
) -> np.ndarray:
    """
    Height of the buildings that face each roof across its street, for roof SVF.

    For building i the search radius is R_i = sqrt(A_i)/2 + W_i + sqrt(median A)/2: from its
    centroid to its own edge, across the street, to the centre of a typical facing building.
    The result is the upper quartile of the heights of all other buildings inside R_i
    (robust to one isolated tower, still sensitive to generally taller surroundings).
    A building with no neighbour inside R_i gets its own height, i.e. SVF_roof = 1.

    Coordinates are WGS84 degrees, projected to local metres around the mean latitude
    (adequate within one city). One vectorised k-d tree query over the k nearest
    buildings (k = 16), so a 230,000-building city takes well under a second; in very
    dense blocks only the 16 nearest inside R_i are considered.
    """
    lon = np.asarray(lons, dtype=np.float64)
    lat = np.asarray(lats, dtype=np.float64)
    h = np.nan_to_num(np.asarray(heights_m, dtype=np.float64), nan=6.0)
    w = np.clip(np.nan_to_num(np.asarray(street_widths_m, dtype=np.float64), nan=14.0), 1.0, 200.0)
    a = np.clip(np.nan_to_num(np.asarray(areas_m2, dtype=np.float64), nan=80.0), 1.0, None)
    n = lon.shape[0]
    out = h.copy()
    if n < 2:
        return out

    from scipy.spatial import cKDTree

    lat0 = float(np.nanmean(lat))
    m_per_deg_lon, m_per_deg_lat = _wgs84_meters_per_degree(lat0)
    xy = np.column_stack([(lon - float(np.nanmean(lon))) * m_per_deg_lon, (lat - lat0) * m_per_deg_lat])
    radius = 0.5 * np.sqrt(a) + w + 0.5 * math.sqrt(float(np.median(a)))
    k = int(min(n, 17))  # self + 16 neighbours
    dist, idx = cKDTree(xy).query(xy, k=k, distance_upper_bound=float(radius.max()))
    dist, idx = dist[:, 1:], idx[:, 1:]  # drop self (distance 0)
    inside = np.isfinite(dist) & (dist <= radius[:, None]) & (idx < n)
    # Row-wise linear-interpolated quantile over the valid neighbours (NaNs sort last);
    # identical to np.nanquantile but ~50x faster on 2-D input.
    neigh_h = np.sort(np.where(inside, h[np.minimum(idx, n - 1)], np.nan), axis=1)
    count = inside.sum(axis=1)
    has_any = count > 0
    if has_any.any():
        rows = np.flatnonzero(has_any)
        pos = quantile * (count[rows] - 1)
        lo = np.floor(pos).astype(np.int64)
        hi = np.minimum(lo + 1, count[rows] - 1)
        frac = pos - lo
        v_lo = neigh_h[rows, lo]
        v_hi = neigh_h[rows, hi]
        out[rows] = v_lo + frac * (v_hi - v_lo)
    return out


def evaluate_canyon_intervention_safety(
    building_height_meters: float,
    street_width_meters: float,
    svf_threshold: float = 0.35,
    neighbour_height_meters: Optional[float] = None,
) -> CanyonGatingResult:
    """
    Tier 2 Macro-Geometry Safety Gate:
    Blocks diffuse white roof coatings only where taller neighbours would receive the
    reflected sunlight. Gated on the ROOF sky view factor (calculate_roof_sky_view_factor),
    not the street-floor value: a roof level with its neighbours reflects to the sky.
    Without neighbour heights the neighbours are assumed level with the roof (SVF_roof = 1).
    """
    neighbour = building_height_meters if neighbour_height_meters is None else neighbour_height_meters
    svf = calculate_roof_sky_view_factor(building_height_meters, neighbour, street_width_meters)
    is_open = svf >= svf_threshold

    if is_open:
        recommended = "High-Albedo Cool Coating (Elastomeric / Mosaic)"
        rationale = (
            f"Roof sky view {svf:.2f} >= {svf_threshold:.2f}: reflected sunlight leaves "
            "to the sky without reaching neighbouring facades."
        )
    else:
        recommended = "Terrace Garden / Green Roof / Solar Canopy / Retroreflective Micro-Prisms"
        rationale = (
            f"Roof sky view {svf:.2f} < {svf_threshold:.2f}: taller buildings across the street "
            "would receive the reflected sunlight. Use a non-reflective option instead."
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
    safe_alpha = max(0.0, min(1.0, finite_float(alpha_image, 0.20)))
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

    # Incident flux on sloped surface. Diffuse sky view of an infinitely
    # extended tilted plane is (1 + cos(gamma)) / 2, not (pi - gamma) / pi.
    sky_fraction = (1.0 + math.cos(gamma)) / 2.0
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
    # A mapped rooftop footprint spans at most a small fraction of a degree.
    # Requiring a strictly sub-degree span avoids misclassifying small metric
    # polygons (e.g. a 1 m x 1 m box at (10, 10)) as 1 degree x 1 degree.
    return within_lon_lat and span_x < 1.0 and span_y < 1.0 and polygon.area < 1.0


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


def calculate_canyon_3d_radiation_bounces(
    building_height_m: float,
    street_width_m: float,
    roof_albedo: float,
    wall_albedo: float = 0.25,
    i_solar: float = 950.0,
    max_bounces: int = 4,
) -> Tuple[float, float]:
    """
    Simulates 3D multi-bounce radiative exchange in urban street canyons.

    Returns:
    (escaped_solar_flux_w_m2, trapped_pedestrian_solar_flux_w_m2)
    """
    svf = calculate_sky_view_factor(building_height_m, street_width_m)
    r_albedo = max(0.0, min(1.0, finite_float(roof_albedo, 0.25)))
    w_albedo = max(0.0, min(1.0, finite_float(wall_albedo, 0.25)))
    safe_i_solar = max(0.0, finite_float(i_solar, 950.0))

    # Primary reflection from roof surface
    q_reflected_0 = safe_i_solar * r_albedo
    
    # A horizontal roof plane sits above the street canyon and sees essentially
    # the full sky (roof SVF ~ 1). Its reflected shortwave therefore escapes
    # upward; the street-level SVF applies only to wall/facade inter-reflection.
    q_escaped = q_reflected_0

    # Wall/facade inter-reflection starts with the sky irradiance blocked by the
    # canyon walls. Leaving this at zero made the multi-bounce loop dead code.
    q_wall_incident = safe_i_solar * (1.0 - svf)
    q_trapped_canyon = q_wall_incident * w_albedo

    # Multi-bounce wall inter-reflection decay
    current_flux = q_trapped_canyon
    for _ in range(max(1, max_bounces)):
        escaped_bounce = current_flux * w_albedo * svf
        current_flux = current_flux * w_albedo * (1.0 - svf)
        q_escaped += escaped_bounce

    q_pedestrian_trapped = current_flux
    return float(q_escaped), float(q_pedestrian_trapped)


def evaluate_retroreflective_canyon_override(
    building_height_m: float,
    street_width_m: float,
    use_retroreflective: bool = True,
    retro_efficiency: float = 0.88,
    neighbour_height_m: Optional[float] = None,
) -> CanyonGatingResult:
    """
    Directional retro-reflective coatings:
    Overrides passive SVF < 0.35 canyon gating by deploying directional retro-reflective
    micro-prisms that reflect solar rays back to space regardless of canyon depth.
    Gated on the roof sky view factor, like evaluate_canyon_intervention_safety.
    """
    neighbour = building_height_m if neighbour_height_m is None else neighbour_height_m
    svf = calculate_roof_sky_view_factor(building_height_m, neighbour, street_width_m)
    
    if svf >= 0.35:
        return CanyonGatingResult(
            svf=svf,
            is_open_sky=True,
            recommended_intervention="High-Albedo Cool Coating (Elastomeric / Mosaic)",
            rationale=f"Roof sky view {svf:.2f} >= 0.35: open sky. Standard cool coating allowed."
        )

    if use_retroreflective:
        # The micro-prisms improve *directional shortwave* escape. They do not
        # change the street canyon's longwave sky-view geometry, so `svf` must
        # remain the physical value; otherwise CRIMS would fabricate extra
        # exterior dissipation for the same canyon.
        escape_efficiency = max(svf, min(1.0, max(0.0, retro_efficiency)))
        return CanyonGatingResult(
            svf=svf,
            is_open_sky=False,
            recommended_intervention="Directional Retro-Reflective Micro-Prismatic Coating",
            rationale=(
                f"Roof sky view {svf:.2f} < 0.35: diffuse white blocked, overridden by "
                f"Directional Retro-Reflective Coating. Zenith photon escape efficiency = {escape_efficiency*100:.1f}%. "
                "Shortwave is returned toward the sky; the longwave sky-view factor is unchanged."
            )
        )
    else:
        return evaluate_canyon_intervention_safety(
            building_height_m, street_width_m, neighbour_height_meters=neighbour_height_m
        )



def measure_street_gaps(polygons: Any, k: int = 3, search_m: float = 60.0,
                        min_m: float = 3.0, max_m: float = 60.0) -> np.ndarray:
    """
    The open width around each building, measured from the outlines instead of assumed.

    For each footprint, the wall-to-wall distances to the other footprints within search_m
    are found and the median of the k smallest is kept: one terraced neighbour touching
    the side wall does not make a street zero wide, but buildings all round do make it
    narrow. Clamped to [min_m, max_m]; a building with nothing within search_m gets max_m.
    Buildings at the edge of an analysed area may have neighbours that were not loaded, so
    their gap reads wider than it is.
    """
    import shapely
    from shapely.strtree import STRtree

    geoms = list(polygons)
    n = len(geoms)
    out = np.full(n, max_m, dtype=np.float64)
    if n < 2:
        return out
    mean_lat = float(np.mean([g.centroid.y for g in geoms]))
    sx = 111320.0 * math.cos(math.radians(mean_lat))
    sy = 110574.0
    arr = np.array(geoms, dtype=object)
    metric = shapely.transform(arr, lambda c: c * np.array([sx, sy]))
    tree = STRtree(metric)
    src, dst = tree.query(metric, predicate="dwithin", distance=search_m)
    keep = src != dst
    src, dst = src[keep], dst[keep]
    if src.size == 0:
        return out
    d = shapely.distance(metric[src], metric[dst])
    order = np.lexsort((d, src))
    src, d = src[order], d[order]
    starts = np.searchsorted(src, np.arange(n))
    ends = np.searchsorted(src, np.arange(n), side="right")
    for i in range(n):
        if ends[i] > starts[i]:
            out[i] = float(np.median(d[starts[i]:min(ends[i], starts[i] + k)]))
    return np.clip(out, min_m, max_m)
