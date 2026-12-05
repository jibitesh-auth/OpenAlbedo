"""
Overture Maps GeoParquet Ingestion & Vectorized Citywide Microclimate Engine.

Uses official Overture Maps STAC spatial index (`overturemaps` Python library) plus
HTTPS Parquet row-group predicate pushdown against Overture's public Azure Blob mirror
(or S3 fallback) so any city on Earth downloads in seconds without downloading full
global releases or external binary C++ extensions.
"""

import io
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from openalbedo.core.crims import (
    calc_effective_exterior_dissipation,
    calc_assembly_conductance,
    calc_envelope_loss,
    calc_ventilation_conductance,
    calc_saturation_vapor_pressure,
    calc_wet_bulb,
)
from openalbedo.core.glint import compute_solar_position
from openalbedo.core.geometry import calculate_roof_sky_view_factor, estimate_neighbour_heights
from openalbedo.cuda.accelerator import wet_bulb_np
from openalbedo.models.cnn import RooftopMaterial, MATERIAL_PRIORS


logger = logging.getLogger(__name__)
_REPO_ROOT = Path(__file__).resolve().parents[2]
OVERTURE_STAC_CATALOG = "https://stac.overturemaps.org/catalog.json"
DEFAULT_OVERTURE_RELEASE = "2026-11-18.0"
AZURE_OVERTURE_BASE = "https://overturemapswestus2.blob.core.windows.net/"
_RELEASE_CACHE_LOCK = threading.Lock()
_RELEASE_CACHE: Dict[str, Any] = {"tag": None, "fetched_at": 0.0}

# Bhubaneswar Municipal Corporation (BMC) + Greater Urban Bounding Box
BHUBANESWAR_BBOX = (85.755, 20.205, 85.895, 20.365)
WORLD_TILE_STEP_DEG = 0.04  # ~4.4 km x 4.4 km persistent city/colony grid cell
WORLD_TILES_DIR = _REPO_ROOT / "data" / "world_tiles"


def bbox_intersection_mask(
    table: pa.Table,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    column: str = "bbox",
) -> pa.Array:
    """Boolean mask for footprints whose bbox *intersects* the query rectangle.

    Containment (`xmin >= min_lon and xmax <= max_lon`) drops buildings that
    straddle a tile boundary; they vanish from every tile. Intersection keeps
    them in all overlapping tiles without creating duplicates in the final
    result because downstream de-duplicates by building id.
    """
    bb = table[column]
    xmin = pc.struct_field(bb, "xmin")
    xmax = pc.struct_field(bb, "xmax")
    ymin = pc.struct_field(bb, "ymin")
    ymax = pc.struct_field(bb, "ymax")
    return pc.and_(
        pc.and_(pc.less_equal(xmin, max_lon), pc.greater_equal(xmax, min_lon)),
        pc.and_(pc.less_equal(ymin, max_lat), pc.greater_equal(ymax, min_lat)),
    )


def _wkb_bbox_intersection_mask(
    table: pa.Table,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    column: str = "geometry_wkb",
) -> pa.Array:
    """Mask cached rows whose actual footprint geometry intersects the query bbox."""
    from shapely import from_wkb

    mask: List[bool] = []
    for wkb in table[column].to_pylist():
        if not wkb:
            mask.append(False)
            continue
        try:
            bounds = from_wkb(wkb).bounds
        except Exception:
            mask.append(False)
            continue
        minx, miny, maxx, maxy = bounds
        mask.append(
            maxx >= min_lon and minx <= max_lon and maxy >= min_lat and miny <= max_lat
        )
    return pa.array(mask, type=pa.bool_())


def combine_tile_footprints(
    tile_results: List[List[Any]],
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    max_buildings: int,
) -> List[Any]:
    """Combine per-tile footprint lists and apply max_buildings *once globally*.

    Candidates are ranked by distance to the viewport centre so the cap keeps
    the most central buildings regardless of which tile they came from.
    """
    cap = max(0, int(max_buildings))
    combined: List[Any] = []
    seen = set()
    for group in tile_results:
        for fp in group:
            # Boundary buildings can appear in both adjacent tiles. Prefer the
            # stable Overture id; fall back to geometry for id-less callers.
            building_id = getattr(fp, "building_id", None)
            geom = getattr(fp, "polygon", None)
            if building_id:
                key = ("id", str(building_id))
            elif geom is not None and hasattr(geom, "wkb"):
                key = ("geom", geom.wkb.hex())
            else:
                key = ("object", id(fp))
            if key in seen:
                continue
            seen.add(key)
            combined.append(fp)
    if len(combined) <= cap:
        return combined
    def _distance(fp: Any) -> float:
        geom = getattr(fp, "polygon", None)
        if geom is not None:
            centroid = geom.centroid
            return float(_view_distance(centroid.x, centroid.y, min_lon, min_lat, max_lon, max_lat))
        return float("inf")

    combined.sort(key=_distance)
    return combined[:cap]


def _view_distance(lon, lat, min_lon, min_lat, max_lon, max_lat):
    """How far a point is from the view centre, as a share of the view's half-width or
    half-height, whichever is larger. Keeping the lowest values keeps a centred rectangle
    shaped like the screen, rather than a circle that leaves the sides of a wide view empty."""
    half_w = max(1e-9, 0.5 * (max_lon - min_lon))
    half_h = max(1e-9, 0.5 * (max_lat - min_lat))
    return np.maximum(np.abs(lon - 0.5 * (min_lon + max_lon)) / half_w,
                      np.abs(lat - 0.5 * (min_lat + max_lat)) / half_h)


def _make_retry_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
    sess.mount("https://", HTTPAdapter(max_retries=retry))
    return sess


class _HTTPSeekableFile(io.RawIOBase):
    """
    Lightweight seekable file-like wrapper over HTTPS supporting HTTP Range requests
    plus tail footer buffering, slashing round-trips when reading remote GeoParquet.
    """
    def __init__(self, url: str, timeout: int = 30):
        self.url = url
        self.timeout = timeout
        self.session = _make_retry_session()
        head = self.session.head(url, timeout=timeout, allow_redirects=True)
        head.raise_for_status()
        raw_len = head.headers.get("Content-Length")
        if not raw_len:
            self.session.close()
            raise IOError(f"Missing Content-Length header from {url}")
        self.length = int(raw_len)
        self.pos = 0
        self._tail_start = max(0, self.length - 524288)
        self._tail_bytes: Optional[bytes] = None

    def close(self) -> None:
        try:
            self.session.close()
        finally:
            super().close()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        elif whence == io.SEEK_END:
            self.pos = self.length + offset
        self.pos = max(0, min(self.length, self.pos))
        return self.pos

    def _fetch_range(self, start: int, end: int) -> bytes:
        resp = self.session.get(
            self.url,
            headers={"Range": f"bytes={start}-{end}"},
            timeout=self.timeout,
            stream=True,
        )
        try:
            resp.raise_for_status()
            if resp.status_code != 206:
                raise IOError(f"Expected HTTP 206 Partial Content from {self.url}, got {resp.status_code}")
            return resp.content
        finally:
            resp.close()

    def read(self, size: int = -1) -> bytes:
        if self.pos >= self.length or size == 0:
            return b""
        if size < 0:
            end = self.length - 1
        else:
            end = min(self.length - 1, self.pos + size - 1)

        if self.pos >= self._tail_start:
            if self._tail_bytes is None:
                self._tail_bytes = self._fetch_range(self._tail_start, self.length - 1)
            rel0 = self.pos - self._tail_start
            rel1 = end - self._tail_start + 1
            data = self._tail_bytes[rel0:rel1]
            self.pos += len(data)
            return data

        data = self._fetch_range(self.pos, end)
        self.pos += len(data)
        return data

    def readinto(self, b) -> int:
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n


def get_latest_overture_release(timeout_seconds: int = 10) -> str:
    """Fetches and caches the latest Overture Maps release tag from the official STAC catalog."""
    now = time.time()
    with _RELEASE_CACHE_LOCK:
        if _RELEASE_CACHE["tag"] and (now - float(_RELEASE_CACHE["fetched_at"])) < 3600.0:
            return str(_RELEASE_CACHE["tag"])
    try:
        resp = requests.get(OVERTURE_STAC_CATALOG, timeout=timeout_seconds)
        resp.raise_for_status()
        latest = resp.json().get("latest")
        if latest:
            with _RELEASE_CACHE_LOCK:
                _RELEASE_CACHE["tag"] = str(latest)
                _RELEASE_CACHE["fetched_at"] = time.time()
            return str(latest)
    except Exception as exc:
        logger.warning("Failed to fetch Overture STAC catalog release: %s", exc)
    return DEFAULT_OVERTURE_RELEASE


def download_overture_buildings_geoparquet(
    bbox: Tuple[float, float, float, float],
    output_parquet_path: str,
    release: Optional[str] = None,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Streams Overture Maps building footprints inside `bbox = (min_lon, min_lat, max_lon, max_lat)`
    using Overture STAC spatial lookup + HTTPS Parquet row-group pushdown from Azure Blob mirror,
    computes metric areas, and saves a clean compressed local GeoParquet file.
    """
    import overturemaps.core as om
    from shapely import from_wkb

    rel = release or get_latest_overture_release()
    min_lon, min_lat, max_lon, max_lat = bbox
    t0 = time.time()

    s3_paths = om._get_files_from_stac(
        "buildings",
        "building",
        om.BBox(min_lon, min_lat, max_lon, max_lat),
        release=rel,
    )
    if not s3_paths:
        raise RuntimeError(f"No Overture Maps building partitions found for bbox {bbox} in release {rel}.")

    cols = [
        "id",
        "names",
        "subtype",
        "class",
        "height",
        "num_floors",
        "roof_material",
        "roof_color",
        "roof_shape",
        "bbox",
        "geometry",
    ]

    filtered_tables: List[pa.Table] = []
    total_collected = 0

    for s3_path in s3_paths:
        rel_key = s3_path.split("overturemaps-us-west-2/", 1)[1]
        https_url = AZURE_OVERTURE_BASE + rel_key

        remote_file = _HTTPSeekableFile(https_url)
        try:
            pf = pq.ParquetFile(remote_file)

            # Row-group metadata pushdown on bbox struct statistics if present
            matching_rgs = []
            for rg_idx in range(pf.num_row_groups):
                rg_meta = pf.metadata.row_group(rg_idx)
                keep = True
                for col_i in range(rg_meta.num_columns):
                    col_meta = rg_meta.column(col_i)
                    path = col_meta.path_in_schema
                    stats = col_meta.statistics
                    if stats is None or not stats.has_min_max:
                        continue
                    if path == "bbox.xmin" and stats.min > max_lon:
                        keep = False
                        break
                    if path == "bbox.xmax" and stats.max < min_lon:
                        keep = False
                        break
                    if path == "bbox.ymin" and stats.min > max_lat:
                        keep = False
                        break
                    if path == "bbox.ymax" and stats.max < min_lat:
                        keep = False
                        break
                if keep:
                    matching_rgs.append(rg_idx)

            for rg_idx in matching_rgs:
                tbl = pf.read_row_group(rg_idx, columns=cols)
                mask = bbox_intersection_mask(tbl, min_lon, min_lat, max_lon, max_lat)
                sub = tbl.filter(mask)
                if sub.num_rows > 0:
                    filtered_tables.append(sub)
                    total_collected += sub.num_rows
                    if limit and total_collected >= limit:
                        break
        finally:
            remote_file.close()
        if limit and total_collected >= limit:
            break

    if not filtered_tables:
        raise RuntimeError(f"0 building footprints found in Overture bbox {bbox}.")

    combined = pa.concat_tables(filtered_tables)
    if limit and combined.num_rows > limit:
        combined = combined.slice(0, limit)

    n = combined.num_rows
    names_col = combined["names"]
    primary_names = [
        (item.get("primary") or "") if isinstance(item, dict) else ""
        for item in names_col.to_pylist()
    ]

    bbox_structs = combined["bbox"]
    xmin_np = pc.struct_field(bbox_structs, "xmin").to_numpy(zero_copy_only=False)
    xmax_np = pc.struct_field(bbox_structs, "xmax").to_numpy(zero_copy_only=False)
    ymin_np = pc.struct_field(bbox_structs, "ymin").to_numpy(zero_copy_only=False)
    ymax_np = pc.struct_field(bbox_structs, "ymax").to_numpy(zero_copy_only=False)

    centroid_lon = (xmin_np + xmax_np) * 0.5
    centroid_lat = (ymin_np + ymax_np) * 0.5

    # Exact geodesic polygon area in m2 via Shapely vectorized from WKB + WGS84 lat scaling
    wkb_list = combined["geometry"].to_pylist()
    geoms = from_wkb(wkb_list)
    areas_deg2 = np.array([(g.area if g is not None else 0.0) for g in geoms], dtype=np.float64)
    lat_rad = np.radians(centroid_lat)
    m_per_lat = 111132.92 - 559.82 * np.cos(2.0 * lat_rad) + 1.175 * np.cos(4.0 * lat_rad)
    m_per_lon = 111412.84 * np.cos(lat_rad) - 93.5 * np.cos(3.0 * lat_rad)
    areas_m2 = np.maximum(12.0, areas_deg2 * np.abs(m_per_lat * m_per_lon))

    out_path = Path(output_parquet_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    clean_table = pa.table({
        "id": combined["id"],
        "name": pa.array(primary_names, type=pa.string()),
        "subtype": pc.coalesce(combined["subtype"], ""),
        "building_class": pc.coalesce(combined["class"], ""),
        "height": combined["height"],
        "num_floors": combined["num_floors"],
        "roof_material": pc.coalesce(combined["roof_material"], ""),
        "roof_color": pc.coalesce(combined["roof_color"], ""),
        "roof_shape": pc.coalesce(combined["roof_shape"], ""),
        "centroid_lon": pa.array(centroid_lon, type=pa.float64()),
        "centroid_lat": pa.array(centroid_lat, type=pa.float64()),
        "xmin": pa.array(xmin_np, type=pa.float64()),
        "ymin": pa.array(ymin_np, type=pa.float64()),
        "xmax": pa.array(xmax_np, type=pa.float64()),
        "ymax": pa.array(ymax_np, type=pa.float64()),
        "area_m2": pa.array(areas_m2, type=pa.float64()),
        "geometry_wkb": combined["geometry"],
    })

    pq.write_table(clean_table, str(out_path), compression="zstd")
    elapsed = time.time() - t0
    return {
        "release": rel,
        "output_path": str(out_path),
        "num_buildings": int(n),
        "file_size_mb": round(out_path.stat().st_size / (1024 * 1024), 2),
        "elapsed_seconds": round(elapsed, 2),
    }


def _classify_overture_row(
    b_class: str,
    subtype: str,
    roof_mat: str,
    roof_color: str,
    area_m2: float,
    height_val: Optional[float],
    num_floors_val: Optional[float],
    centroid_lat: Optional[float] = None,
    centroid_lon: Optional[float] = None,
) -> Tuple[RooftopMaterial, float, float, float, str]:
    """
    Assigns substrate, estimated baseline albedo, height_m, street_width_m, and urban typology
    from Overture Maps schema columns and South Asian / global urban morphology priors.
    """
    cls_l = (b_class or "").lower()
    sub_l = (subtype or "").lower()
    mat_l = (roof_mat or "").lower()
    col_l = (roof_color or "").lower()

    # Height estimation
    if height_val is not None and not math.isnan(height_val) and height_val >= 2.0:
        h = float(min(200.0, height_val))
    elif num_floors_val is not None and not math.isnan(num_floors_val) and num_floors_val >= 1.0:
        h = float(min(200.0, num_floors_val * 3.1))
    elif cls_l in {"industrial", "warehouse", "shed"}:
        h = 6.5
    elif cls_l in {"commercial", "office", "retail", "hotel", "apartments"}:
        h = 13.5
    elif area_m2 < 48.0:
        h = 3.2  # small footprint, assume one storey
    elif area_m2 > 450.0:
        h = 11.0
    else:
        h = 6.2  # Standard 2-story residential

    # Typology
    if cls_l in {"hospital", "clinic", "school", "university", "college", "kindergarten"}:
        typology = "School/Hospital"
    elif cls_l in {"commercial", "office", "retail", "industrial", "warehouse", "supermarket", "hotel"} or sub_l == "commercial":
        typology = "Commercial/Office"
    elif cls_l in {"shed", "garage", "farm_auxiliary"}:
        typology = "Industrial"
    elif cls_l in {"shanty", "slum", "informal"}:
        # Only when the map itself says so. A small footprint with no height is far more
        # often an ordinary one-storey house than a shack, so size alone never decides this.
        typology = "Slum/Informal"
    else:
        typology = "Residential"

    # Physical Substrate Material & Physical Prior Default Albedo
    if "green" in mat_l or "grass" in mat_l:
        mat = RooftopMaterial.GREEN_ROOF
        alb = 0.20
    elif "metal" in mat_l or "zinc" in mat_l or "tin" in mat_l or cls_l in {"industrial", "warehouse", "shed", "hut", "shanty"}:
        mat = RooftopMaterial.CORRUGATED_METAL
        alb = 0.19
    elif "tile" in mat_l or "slate" in mat_l or "terracotta" in mat_l:
        mat = RooftopMaterial.CLAY_TILE
        alb = 0.27
    elif "white" in col_l or "cool" in mat_l:
        mat = RooftopMaterial.COOL_MEMBRANE
        alb = 0.72
    else:
        mat = RooftopMaterial.REINFORCED_CONCRETE
        alb = 0.23

    # Corridor street width heuristic calibrated to Bhubaneswar road network
    street_w = 18.0 if typology == "Commercial/Office" else (6.5 if typology == "Slum/Informal" else 11.5)
    # Tight dense canyons in core high-rises
    if h >= 22.0 and area_m2 < 400.0:
        street_w = 9.0

    return mat, alb, h, street_w, typology


def process_overture_geoparquet(
    input_parquet_path: str,
    output_parquet_path: str,
    t_amb: float = 41.5,
    rh_amb: float = 55.0,
    i_solar: float = 920.0,
    target_cool_albedo: float = 0.72,
    city_area_m2: float = 135000000.0,  # 135 km2 BMC urban footprint area
    day_of_year: int = 135,
) -> Dict[str, Any]:
    """
    Runs full OpenAlbedo Tier 1-4 + CRIMS thermodynamics over an entire Overture Maps
    GeoParquet city dataset and outputs an enriched GeoParquet + comprehensive summary JSON.
    """
    t0 = time.time()
    table = pq.read_table(input_parquet_path)
    n = table.num_rows
    if n == 0:
        raise ValueError("Input GeoParquet contains 0 buildings.")

    col_names = table.column_names
    ids = table["id"].to_pylist()
    names = table["name"].to_pylist() if "name" in col_names else [""] * n
    subtypes = table["subtype"].to_pylist() if "subtype" in col_names else [""] * n
    classes = table["building_class"].to_pylist() if "building_class" in col_names else [""] * n
    heights = table["height"].to_pylist() if "height" in col_names else [None] * n
    floors = table["num_floors"].to_pylist() if "num_floors" in col_names else [None] * n
    roof_mats = table["roof_material"].to_pylist() if "roof_material" in col_names else [""] * n
    roof_cols = table["roof_color"].to_pylist() if "roof_color" in col_names else [""] * n
    areas = np.maximum(12.0, np.array(table["area_m2"].to_numpy(zero_copy_only=False), dtype=np.float64))
    lats = np.array(table["centroid_lat"].to_numpy(zero_copy_only=False), dtype=np.float64)
    lons = np.array(table["centroid_lon"].to_numpy(zero_copy_only=False), dtype=np.float64)

    mean_lat = float(np.mean(lats))
    zenith_deg, _, solar_vec = compute_solar_position(latitude_deg=mean_lat, day_of_year=day_of_year, solar_hour=14.0)
    cos_theta_z = max(0.15, math.cos(math.radians(zenith_deg)))

    # Pre-allocate output arrays
    out_materials = []
    out_typologies = []
    out_heights = np.empty(n, dtype=np.float64)
    out_svfs = np.empty(n, dtype=np.float64)
    out_canyon_blocked = np.zeros(n, dtype=bool)
    out_paint_blocked = np.zeros(n, dtype=bool)
    out_alpha_base = np.empty(n, dtype=np.float64)
    out_alpha_target = np.empty(n, dtype=np.float64)
    out_t_in_base = np.empty(n, dtype=np.float64)
    out_t_in_cool = np.empty(n, dtype=np.float64)
    out_t_wb_base = np.empty(n, dtype=np.float64)
    out_t_wb_cool = np.empty(n, dtype=np.float64)
    out_rh_base = np.empty(n, dtype=np.float64)
    out_rh_cool = np.empty(n, dtype=np.float64)
    out_relief_t_in = np.empty(n, dtype=np.float64)
    out_relief_t_wb = np.empty(n, dtype=np.float64)
    out_eff_cool_area = np.empty(n, dtype=np.float64)
    out_equity_score = np.empty(n, dtype=np.float64)
    out_actions = []

    t_wb_amb = calc_wet_bulb(t_amb, rh_amb)
    e_sat_amb = calc_saturation_vapor_pressure(t_amb)

    # Pass 1: classify every footprint, so each roof can be compared with its neighbours.
    classified = [
        _classify_overture_row(
            classes[i], subtypes[i], roof_mats[i], roof_cols[i],
            float(areas[i]), heights[i], floors[i],
            centroid_lat=lats[i], centroid_lon=lons[i]
        )
        for i in range(n)
    ]
    neighbour_h = estimate_neighbour_heights(
        lons, lats,
        [c[2] for c in classified],
        [c[3] for c in classified],
        areas,
    )

    # Pass 2: physics and policy. svf is the ROOF sky view factor (equation review,
    # Dec 2026): it drives both the canyon gate and the roof's longwave loss.
    for i in range(n):
        mat, alb_obs, h, street_w, typ = classified[i]
        prior = MATERIAL_PRIORS[mat]
        svf = calculate_roof_sky_view_factor(h, float(neighbour_h[i]), street_w)
        is_canyon = svf < 0.35

        # Material values are already surface (diffuse) albedo. Glint is removed only
        # from satellite readings, where the viewing geometry is known (research
        # decision, Dec 2026), so nothing is subtracted here.
        alpha_surf = alb_obs

        # Policy routing
        if mat == RooftopMaterial.GREEN_ROOF:
            paint_blocked = True
            alpha_tgt = alpha_surf
            action = "Preserve Living Green Roof"
        elif is_canyon:
            paint_blocked = True
            alpha_tgt = alpha_surf
            action = "Canyon Override (roof sky view < 0.35): Terrace Garden / Retroreflective"
        elif alpha_surf >= 0.65:
            paint_blocked = True
            alpha_tgt = alpha_surf
            action = "Already High-Albedo: Maintenance Inspection"
        else:
            paint_blocked = False
            alpha_tgt = target_cool_albedo
            action = prior.recommended_intervention

        # CRIMS Physics
        area_i = float(areas[i])
        story_h = h if h <= 3.5 else min(4.0, max(2.4, h / max(1.0, round(h / 3.0))))
        h_eff_ext = calc_effective_exterior_dissipation(svf=svf)
        u_asm = calc_assembly_conductance(prior.u_mat, h_eff_ext)
        perimeter = 4.0 * math.sqrt(area_i)
        g_env = calc_envelope_loss(perimeter * story_h, 2.4, area_i, 1.2, area_i)
        g_vent = calc_ventilation_conductance(story_h, 3.0)
        pi_ms = u_asm / (u_asm + g_env + g_vent)

        # Baseline
        q_base = (1.0 - alpha_surf) * i_solar * cos_theta_z
        t_in_b = t_amb + pi_ms * (q_base / h_eff_ext)
        rh_in_b = max(1.0, min(100.0, rh_amb * (e_sat_amb / calc_saturation_vapor_pressure(t_in_b))))

        # Post-retrofit
        q_cool = (1.0 - alpha_tgt) * i_solar * cos_theta_z
        t_in_c = t_amb + pi_ms * (q_cool / h_eff_ext)
        rh_in_c = max(1.0, min(100.0, rh_amb * (e_sat_amb / calc_saturation_vapor_pressure(t_in_c))))

        eff_cool = area_i * max(0.0, alpha_tgt - alpha_surf) if not paint_blocked else 0.0

        out_materials.append(mat.value)
        out_typologies.append(typ)
        out_heights[i] = h
        out_svfs[i] = svf
        out_canyon_blocked[i] = is_canyon
        out_paint_blocked[i] = paint_blocked
        out_alpha_base[i] = alpha_surf
        out_alpha_target[i] = alpha_tgt
        out_t_in_base[i] = t_in_b
        out_t_in_cool[i] = t_in_c
        out_rh_base[i] = rh_in_b
        out_rh_cool[i] = rh_in_c
        out_relief_t_in[i] = t_in_b - t_in_c
        out_eff_cool_area[i] = eff_cool
        out_actions.append(action)

    # Exact psychrometric wet-bulb for every building at once (vectorised solver).
    out_t_wb_base[:] = wet_bulb_np(out_t_in_base, out_rh_base)
    out_t_wb_cool[:] = wet_bulb_np(out_t_in_cool, out_rh_cool)
    out_relief_t_wb[:] = out_t_wb_base - out_t_wb_cool
    out_equity_score[:] = np.maximum(0.0, out_t_wb_base - t_wb_amb) * np.sqrt(areas)

    # Save Enriched GeoParquet
    out_path = Path(output_parquet_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    enriched_table = pa.table({
        "id": pa.array(ids),
        "name": pa.array(names),
        "typology": pa.array(out_typologies),
        "material": pa.array(out_materials),
        "centroid_lon": pa.array(lons),
        "centroid_lat": pa.array(lats),
        "area_m2": pa.array(areas),
        "height_m": pa.array(out_heights),
        "svf": pa.array(out_svfs),
        "is_canyon_gated": pa.array(out_canyon_blocked),
        "is_paint_blocked": pa.array(out_paint_blocked),
        "albedo_surface": pa.array(out_alpha_base),
        "albedo_target": pa.array(out_alpha_target),
        "t_in_base_c": pa.array(out_t_in_base),
        "t_in_cool_c": pa.array(out_t_in_cool),
        "t_wb_base_c": pa.array(out_t_wb_base),
        "t_wb_cool_c": pa.array(out_t_wb_cool),
        "relief_t_in_c": pa.array(out_relief_t_in),
        "relief_t_wb_c": pa.array(out_relief_t_wb),
        "effective_cool_area_m2": pa.array(out_eff_cool_area),
        "recommended_action": pa.array(out_actions),
    })
    pq.write_table(enriched_table, str(out_path), compression="zstd")

    elapsed = time.time() - t0

    # Compute Municipal Scenarios I, II, III
    eligible_mask = ~out_paint_blocked
    top_10_n = max(1, int(math.ceil(n * 0.10)))

    # Scenario I: All eligible buildings
    s1_eff_area = float(np.sum(out_eff_cool_area[eligible_mask]))
    s1_count = int(np.sum(eligible_mask))
    s1_delta_t = 4.0 * (s1_eff_area / city_area_m2)

    # Only roofs that can actually be coated may occupy a top-10% slot.
    eligible_indices = np.flatnonzero(eligible_mask)

    # Scenario II: Top 10% largest eligible roof footprints
    area_order = eligible_indices[np.argsort(-areas[eligible_indices])[:top_10_n]]
    s2_eff_area = float(np.sum(out_eff_cool_area[area_order]))
    s2_count = int(len(area_order))
    s2_delta_t = 4.0 * (s2_eff_area / city_area_m2)

    # Scenario III: Top 10% highest wet-bulb stress among eligible roofs
    wb_order = eligible_indices[np.argsort(-out_t_wb_base[eligible_indices])[:top_10_n]]
    s3_eff_area = float(np.sum(out_eff_cool_area[wb_order]))
    s3_count = int(len(wb_order))
    s3_delta_t = 4.0 * (s3_eff_area / city_area_m2)
    s3_mean_twb_relief = float(np.mean(out_relief_t_wb[wb_order])) if len(wb_order) else 0.0
    s3_mean_tin_relief = float(np.mean(out_relief_t_in[wb_order])) if len(wb_order) else 0.0

    # Substrate breakdown
    mat_counts: Dict[str, int] = {}
    for m in out_materials:
        mat_counts[m] = mat_counts.get(m, 0) + 1

    typ_counts: Dict[str, int] = {}
    for t in out_typologies:
        typ_counts[t] = typ_counts.get(t, 0) + 1

    # Highlight tin/informal vulnerability metrics
    metal_mask = np.array([m == RooftopMaterial.CORRUGATED_METAL.value for m in out_materials])
    canyon_count = int(np.sum(out_canyon_blocked))
    lethal_exceedance_32 = int(np.sum(out_t_wb_base >= 32.0))
    critical_exceedance_34 = int(np.sum(out_t_wb_base >= 34.0))

    total_roof_area_km2 = float(np.sum(areas)) / 1e6

    return {
        "city": "Bhubaneswar",
        "total_buildings": n,
        "total_roof_area_km2": round(total_roof_area_km2, 3),
        "city_boundary_area_km2": round(city_area_m2 / 1e6, 2),
        "meteorological_conditions": {
            "t_amb_c": t_amb,
            "rh_amb_percent": rh_amb,
            "t_wb_amb_c": round(t_wb_amb, 2),
            "i_solar_w_m2": i_solar,
            "cos_theta_z": round(cos_theta_z, 3),
        },
        "substrate_distribution": mat_counts,
        "typology_distribution": typ_counts,
        "safety_and_vulnerability": {
            "canyon_gated_buildings": canyon_count,
            "green_roofs_protected": mat_counts.get(RooftopMaterial.GREEN_ROOF.value, 0),
            "buildings_exceeding_32c_twb": lethal_exceedance_32,
            "buildings_exceeding_34c_twb": critical_exceedance_34,
            "mean_baseline_t_in_c": round(float(np.mean(out_t_in_base)), 2),
            "mean_cooled_t_in_c": round(float(np.mean(out_t_in_cool)), 2),
            "mean_indoor_dry_bulb_relief_c": round(float(np.mean(out_relief_t_in[eligible_mask])) if s1_count > 0 else 0.0, 2),
            "mean_indoor_wet_bulb_relief_c": round(float(np.mean(out_relief_t_wb[eligible_mask])) if s1_count > 0 else 0.0, 2),
            "metal_roof_mean_base_t_in_c": round(float(np.mean(out_t_in_base[metal_mask])), 2) if np.any(metal_mask) else 0.0,
            "metal_roof_mean_base_twb_c": round(float(np.mean(out_t_wb_base[metal_mask])), 2) if np.any(metal_mask) else 0.0,
            "metal_roof_mean_dry_bulb_relief_c": round(float(np.mean(out_relief_t_in[metal_mask])), 2) if np.any(metal_mask) else 0.0,
            "metal_roof_mean_wet_bulb_relief_c": round(float(np.mean(out_relief_t_wb[metal_mask])), 2) if np.any(metal_mask) else 0.0,
        },
        "scenarios": {
            "Scenario_I_Universal_Adoption": {
                "buildings_retrofitted": s1_count,
                "effective_cool_area_km2": round(s1_eff_area / 1e6, 3),
                "citywide_ambient_cooling_c": round(s1_delta_t, 3),
            },
            "Scenario_II_Top10_Largest_Roofs": {
                "buildings_retrofitted": s2_count,
                "effective_cool_area_km2": round(s2_eff_area / 1e6, 3),
                "citywide_ambient_cooling_c": round(s2_delta_t, 3),
                "share_of_total_cooling_percent": round(100.0 * s2_eff_area / max(1.0, s1_eff_area), 1),
            },
            "Scenario_III_Top10_WetBulb_Equity": {
                "buildings_retrofitted": s3_count,
                "effective_cool_area_km2": round(s3_eff_area / 1e6, 3),
                "citywide_ambient_cooling_c": round(s3_delta_t, 3),
                "mean_target_twb_relief_c": round(s3_mean_twb_relief, 2),
                "mean_target_t_in_relief_c": round(s3_mean_tin_relief, 2),
            },
        },
        "performance": {
            "processing_seconds": round(elapsed, 2),
            "throughput_buildings_per_sec": round(n / max(0.001, elapsed), 1),
            "enriched_parquet_path": str(out_path),
        },
    }


def _rows_to_osm_footprints(
    ids: List[str],
    names: List[str],
    subtypes: List[str],
    classes: List[str],
    heights: List[Optional[float]],
    floors: List[Optional[float]],
    rmats: List[str],
    rcols: List[str],
    wkbs: List[bytes],
    areas_m2: List[float],
    max_buildings: int,
) -> List[Any]:
    """Converts Overture column slices into OSMBuildingFootprint objects for shared pipeline execution."""
    from shapely import from_wkb
    from shapely.geometry import Polygon as ShapelyPolygon, MultiPolygon as ShapelyMultiPolygon
    from openalbedo.ingestion.osm import OSMBuildingFootprint

    footprints = []
    n = min(len(ids), max_buildings)
    for i in range(n):
        geom = from_wkb(wkbs[i])
        if isinstance(geom, ShapelyMultiPolygon):
            geom = max(geom.geoms, key=lambda g: g.area)
        if not isinstance(geom, ShapelyPolygon) or geom.is_empty:
            continue

        mat, alb_obs, h, street_w, typ = _classify_overture_row(
            classes[i], subtypes[i], rmats[i], rcols[i],
            float(areas_m2[i]), heights[i], floors[i],
        )
        scen = 1 if typ == "School/Hospital" else (2 if typ == "Slum/Informal" else (3 if typ == "Commercial/Office" else "General"))
        b_name = names[i] if names[i] else f"Overture {typ}"

        footprints.append(
            OSMBuildingFootprint(
                building_id=f"OVT_{str(ids[i])[:14]}",
                name=b_name,
                typology=typ,
                polygon=geom,
                height_m=h,
                street_width_m=street_w,
                inferred_material=mat,
                estimated_albedo=alb_obs,
                scenario=scen,
                tags={
                    "source": "overture",
                    "class": classes[i] or "",
                    "roof_material": rmats[i] or "",
                    "height_known": "1" if (heights[i] or floors[i]) else "",
                },
            )
        )
    return footprints


_LOCAL_TABLES: Dict[Tuple[str, float], Tuple[pa.Table, np.ndarray]] = {}
_LOCAL_TABLES_LOCK = threading.Lock()


def _local_table_with_bounds(p: Path) -> Tuple[pa.Table, np.ndarray]:
    """The city's building table and every footprint's bounds, read once and kept in memory.
    Reading 232,000 outlines on every request took seconds; a bounds lookup takes milliseconds."""
    key = (str(p), p.stat().st_mtime)
    with _LOCAL_TABLES_LOCK:
        if key not in _LOCAL_TABLES:
            import shapely

            tbl = pq.read_table(str(p), columns=[
                "id", "name", "subtype", "building_class", "height", "num_floors",
                "roof_material", "roof_color", "centroid_lon", "centroid_lat", "area_m2", "geometry_wkb",
            ])
            wkb = np.array(tbl["geometry_wkb"].to_pylist(), dtype=object)
            geoms = shapely.from_wkb(wkb, on_invalid="ignore")
            bounds = shapely.bounds(geoms)
            bounds[np.isnan(bounds)] = np.inf  # unreadable outlines never match
            _LOCAL_TABLES.clear()
            _LOCAL_TABLES[key] = (tbl, bounds)
        return _LOCAL_TABLES[key]


def query_local_bhubaneswar_footprints(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    max_buildings: int = 800,
    parquet_path: Optional[str] = None,
) -> List[Any]:
    """
    Fast (<150 ms) spatial query over cached GeoParquet using row-group pushdown filters.
    """
    p = Path(parquet_path) if parquet_path else (_REPO_ROOT / "data" / "bhubaneswar_overture_buildings.parquet")
    if not p.exists():
        return []

    tbl, b = _local_table_with_bounds(p)
    if tbl.num_rows == 0:
        return []
    # Centroid pushdown silently drops roofs that straddle a viewport edge.
    # Filter on the actual footprint bounds instead, matching the remote paths.
    hit = (b[:, 2] >= min_lon) & (b[:, 0] <= max_lon) & (b[:, 3] >= min_lat) & (b[:, 1] <= max_lat)
    sub = tbl.filter(pa.array(hit))
    if sub.num_rows == 0:
        return []
    if sub.num_rows > max_buildings:
        # Prioritize buildings closest to viewport center rather than Parquet row order
        d = _view_distance(sub["centroid_lon"].to_numpy(zero_copy_only=False), sub["centroid_lat"].to_numpy(zero_copy_only=False),
                           min_lon, min_lat, max_lon, max_lat)
        sub = sub.take(pa.array(np.argsort(d, kind="stable")[:max_buildings]))

    return _rows_to_osm_footprints(
        ids=sub["id"].to_pylist(),
        names=sub["name"].to_pylist(),
        subtypes=sub["subtype"].to_pylist(),
        classes=sub["building_class"].to_pylist(),
        heights=sub["height"].to_pylist(),
        floors=sub["num_floors"].to_pylist(),
        rmats=sub["roof_material"].to_pylist(),
        rcols=sub["roof_color"].to_pylist(),
        wkbs=sub["geometry_wkb"].to_pylist(),
        areas_m2=sub["area_m2"].to_pylist(),
        max_buildings=max_buildings,
    )


_OVT_CACHE_LOCK = threading.Lock()
_WORLD_TILE_LOCK = threading.Lock()
_REMOTE_OVERTURE_CACHE: Dict[Tuple[Any, ...], Tuple[float, List[Any]]] = {}


def enforce_world_tile_cache_limit(tiles_root: Path, max_cache_mb: float = 250.0) -> None:
    """
    Laptop-safe LRU disk guard: keeps `data/world_tiles/` bounded below max_cache_mb
    by evicting oldest least-recently-used tiles automatically.
    """
    if not tiles_root.exists():
        return
    files = [p for p in tiles_root.glob("tile_*.parquet") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)
    limit_bytes = int(max_cache_mb * 1024 * 1024)
    if total_bytes <= limit_bytes:
        return
    files.sort(key=lambda p: p.stat().st_mtime)
    for p in files:
        if total_bytes <= limit_bytes:
            break
        try:
            sz = p.stat().st_size
            p.unlink(missing_ok=True)
            total_bytes -= sz
        except OSError as exc:
            logger.debug("Could not evict tile %s: %s", p.name, exc)


def get_or_build_world_tile_footprints(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    max_buildings: int = 1200,
    world_tiles_dir: Optional[str] = None,
) -> List[Any]:
    """
    Self-growing Global Unified Map Engine across 0.04-deg x 0.04-deg GeoParquet tiles.
    Iterates all intersecting tiles (up to 4) so viewports crossing tile borders stay complete.
    """
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError(f"Invalid bounding box: ({min_lon}, {min_lat}, {max_lon}, {max_lat})")

    if os.environ.get("OPENALBEDO_CLOUD_ONLY", "false").lower() in ("1", "true", "yes"):
        return fetch_remote_overture_footprints(
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            max_buildings=min(400, max_buildings),
        )

    lon0_idx = math.floor(min_lon / WORLD_TILE_STEP_DEG)
    lon1_idx = math.floor(max_lon / WORLD_TILE_STEP_DEG)
    lat0_idx = math.floor(min_lat / WORLD_TILE_STEP_DEG)
    lat1_idx = math.floor(max_lat / WORLD_TILE_STEP_DEG)

    tile_coords: List[Tuple[float, float]] = []
    for gx in range(lon0_idx, lon1_idx + 1):
        for gy in range(lat0_idx, lat1_idx + 1):
            tile_coords.append((round(gx * WORLD_TILE_STEP_DEG, 4), round(gy * WORLD_TILE_STEP_DEG, 4)))

    if len(tile_coords) > 4:
        return fetch_remote_overture_footprints(
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            max_buildings=min(400, max_buildings),
        )

    tiles_root = Path(world_tiles_dir) if world_tiles_dir else WORLD_TILES_DIR
    tiles_root.mkdir(parents=True, exist_ok=True)
    tile_results: List[List[Any]] = []
    # Let each tile contribute enough candidates that the *global* cap decides
    # which buildings survive; a per-tile cap can discard the closest ones.
    per_tile_cap = min(10_000, max_buildings * max(1, len(tile_coords)))

    for t_lon0, t_lat0 in tile_coords:
        tile_bbox = (t_lon0, t_lat0, round(t_lon0 + WORLD_TILE_STEP_DEG, 4), round(t_lat0 + WORLD_TILE_STEP_DEG, 4))
        tile_path = tiles_root / f"tile_{t_lat0:.2f}_{t_lon0:.2f}.parquet"

        if not tile_path.exists():
            with _WORLD_TILE_LOCK:
                if not tile_path.exists():
                    tmp_path = tiles_root / f".tmp_tile_{t_lat0:.2f}_{t_lon0:.2f}_{os.getpid()}.parquet"
                    try:
                        download_overture_buildings_geoparquet(
                            bbox=tile_bbox,
                            output_parquet_path=str(tmp_path),
                            limit=30000,
                        )
                        if tmp_path.exists():
                            tmp_path.replace(tile_path)
                            enforce_world_tile_cache_limit(tiles_root, max_cache_mb=250.0)
                    except Exception as exc:
                        logger.warning("World tile hydration skipped for %s: %s", tile_path.name, exc)
                        if tmp_path.exists():
                            tmp_path.unlink(missing_ok=True)

        if tile_path.exists():
            try:
                os.utime(tile_path, None)
                fps = query_local_bhubaneswar_footprints(
                    min_lon=min_lon,
                    min_lat=min_lat,
                    max_lon=max_lon,
                    max_lat=max_lat,
                    max_buildings=per_tile_cap,
                    parquet_path=str(tile_path),
                )
                tile_results.append(fps)
            except Exception as exc:
                logger.warning("Failed reading cached world tile %s: %s", tile_path.name, exc)

    combined_fps = combine_tile_footprints(
        tile_results, min_lon, min_lat, max_lon, max_lat, max_buildings
    )
    if combined_fps:
        return combined_fps

    return fetch_remote_overture_footprints(
        min_lon=min_lon,
        min_lat=min_lat,
        max_lon=max_lon,
        max_lat=max_lat,
        max_buildings=min(400, max_buildings),
    )


def fetch_remote_overture_footprints(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    max_buildings: int = 250,
    release: Optional[str] = None,
) -> List[Any]:
    """
    Global zero-credential fallback querying Overture Maps Azure Blob GeoParquet
    for any city viewport worldwide (immune to Overpass 429 / 20s timeouts).
    """
    import overturemaps.core as om

    rel = release or get_latest_overture_release()
    cache_key = (
        round(min_lon, 3),
        round(min_lat, 3),
        round(max_lon, 3),
        round(max_lat, 3),
        max_buildings,
        rel,
    )
    now = time.time()
    with _OVT_CACHE_LOCK:
        cached = _REMOTE_OVERTURE_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < 1800.0:
            return cached[1]

    files = om._get_files_from_stac(
        "buildings",
        "building",
        om.BBox(min_lon, min_lat, max_lon, max_lat),
        release=rel,
    )
    if not files:
        return []

    cols = ["id", "names", "subtype", "class", "height", "num_floors", "roof_material", "roof_color", "bbox", "geometry"]
    tables = []
    total = 0

    for s3_path in files:
        rel_key = s3_path.split("overturemaps-us-west-2/", 1)[1]
        url = AZURE_OVERTURE_BASE + rel_key
        try:
            seekable = _HTTPSeekableFile(url, timeout=20)
            try:
                pf = pq.ParquetFile(seekable)

                for rg_i in range(pf.num_row_groups):
                    rg = pf.metadata.row_group(rg_i)
                    keep = True
                    for ci in range(rg.num_columns):
                        cm = rg.column(ci)
                        st = cm.statistics
                        if not st or not st.has_min_max:
                            continue
                        if cm.path_in_schema == "bbox.xmin" and st.min > max_lon:
                            keep = False; break
                        if cm.path_in_schema == "bbox.xmax" and st.max < min_lon:
                            keep = False; break
                        if cm.path_in_schema == "bbox.ymin" and st.min > max_lat:
                            keep = False; break
                        if cm.path_in_schema == "bbox.ymax" and st.max < min_lat:
                            keep = False; break
                    if not keep:
                        continue

                    tbl = pf.read_row_group(rg_i, columns=cols)
                    mask = bbox_intersection_mask(tbl, min_lon, min_lat, max_lon, max_lat)
                    sub = tbl.filter(mask)
                    if sub.num_rows > 0:
                        tables.append(sub)
                        total += sub.num_rows
                        if total >= max_buildings:
                            break
            finally:
                seekable.close()
        except Exception as exc:
            logger.warning("Partition query failed for %s: %s", url, exc)
            continue
        if total >= max_buildings:
            break

    if not tables:
        return []

    combined = pa.concat_tables(tables)
    bb_st = combined["bbox"]
    xmin_np = pc.struct_field(bb_st, "xmin").to_numpy(zero_copy_only=False)
    xmax_np = pc.struct_field(bb_st, "xmax").to_numpy(zero_copy_only=False)
    ymin_np = pc.struct_field(bb_st, "ymin").to_numpy(zero_copy_only=False)
    ymax_np = pc.struct_field(bb_st, "ymax").to_numpy(zero_copy_only=False)
    clat = (ymin_np + ymax_np) * 0.5
    clon = (xmin_np + xmax_np) * 0.5

    # Prioritize center buildings rather than Parquet row order before slicing
    if combined.num_rows > max_buildings:
        order = np.argsort(_view_distance(clon, clat, min_lon, min_lat, max_lon, max_lat), kind="stable")[:max_buildings]
        combined = combined.take(pa.array(order))
        xmin_np, xmax_np = xmin_np[order], xmax_np[order]
        ymin_np, ymax_np = ymin_np[order], ymax_np[order]
        clat = clat[order]

    names_col = [(item.get("primary") or "") if isinstance(item, dict) else "" for item in combined["names"].to_pylist()]
    lat_rad = np.radians(clat)
    areas_approx = np.maximum(
        15.0,
        np.abs((xmax_np - xmin_np) * 111412.84 * np.cos(lat_rad) * (ymax_np - ymin_np) * 111132.92),
    )

    result = _rows_to_osm_footprints(
        ids=combined["id"].to_pylist(),
        names=names_col,
        subtypes=pc.coalesce(combined["subtype"], "").to_pylist(),
        classes=pc.coalesce(combined["class"], "").to_pylist(),
        heights=combined["height"].to_pylist(),
        floors=combined["num_floors"].to_pylist(),
        rmats=pc.coalesce(combined["roof_material"], "").to_pylist(),
        rcols=pc.coalesce(combined["roof_color"], "").to_pylist(),
        wkbs=combined["geometry"].to_pylist(),
        areas_m2=areas_approx.tolist(),
        max_buildings=max_buildings,
    )
    with _OVT_CACHE_LOCK:
        if len(_REMOTE_OVERTURE_CACHE) >= 48:
            oldest_key = next(iter(_REMOTE_OVERTURE_CACHE))
            _REMOTE_OVERTURE_CACHE.pop(oldest_key, None)
        _REMOTE_OVERTURE_CACHE[cache_key] = (time.time(), result)
    return result
