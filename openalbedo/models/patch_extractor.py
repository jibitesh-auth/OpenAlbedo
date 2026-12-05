"""
Standardized Sub-Meter Rooftop Patch Extractor.

This module implements the footprint-to-tensor preprocessing pipeline
derived in Research Update #14:
1. Inward Vector Core Buffering: P_core = Erode(P_building, 1.0 m)
2. Pole of Inaccessibility (PIA) Representative Centering
3. Metric Standardized 76.8 m x 76.8 m Crop at 30 cm GSD (256 x 256 pixels)
4. Optical Z-Score Normalization with ImageNet Population Constants
"""

import math

import numpy as np
from typing import Tuple, Optional, NamedTuple
from shapely.geometry import Polygon
from PIL import Image

from openalbedo.core.geometry import (
    _wgs84_meters_per_degree,
    erode_building_core,
    get_pole_of_inaccessibility,
    is_wgs84_polygon,
)


# Canonical optical standardization constants
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)

STANDARD_PATCH_METERS = 76.8  # Physical scale (meters)
STANDARD_GSD_METERS = 0.30     # 30 cm Ground Sampling Distance
TARGET_PIXELS = 256            # 76.8 m / 0.3 m = 256 pixels


class PatchExtractionResult(NamedTuple):
    raw_rgb_uint8: np.ndarray      # Shape: (256, 256, 3), range [0, 255]
    normalized_tensor: np.ndarray  # Shape: (3, 256, 256), standardized float32
    pia_x: float                   # Centering coordinate X
    pia_y: float                   # Centering coordinate Y
    bbox_meters: Tuple[float, float, float, float]  # (min_x, min_y, max_x, max_y)


def normalize_patch_tensor(rgb_image: np.ndarray) -> np.ndarray:
    """
    Applies optical Z-score standardization to a (256, 256, 3) image:
    1. Scales from [0, 255] to [0.0, 1.0]
    2. Transposes to channel-first (3, 256, 256)
    3. Normalizes: X_norm = (X - mean) / std
    """
    if rgb_image.ndim != 3 or rgb_image.shape[2] != 3:
        raise ValueError(f"Expected image of shape (H, W, 3), got {rgb_image.shape}")

    # Scale to [0.0, 1.0]
    scaled = rgb_image.astype(np.float32) / 255.0
    # Transpose to (3, H, W)
    chw = np.transpose(scaled, (2, 0, 1))

    # Z-score normalization
    norm = (chw - IMAGENET_MEAN) / IMAGENET_STD
    return np.nan_to_num(norm, nan=0.0, posinf=3.0, neginf=-3.0)


def compute_standardized_bounding_box(
    center_x: float,
    center_y: float,
    patch_size_meters: float = STANDARD_PATCH_METERS,
) -> Tuple[float, float, float, float]:
    """
    Computes a metric square bounding box of fixed physical dimensions
    centered on the Pole of Inaccessibility:
    (min_x, min_y, max_x, max_y)
    """
    half_size = patch_size_meters * 0.5
    min_x = center_x - half_size
    min_y = center_y - half_size
    max_x = center_x + half_size
    max_y = center_y + half_size
    return (min_x, min_y, max_x, max_y)


def extract_standardized_patch(
    building_polygon: Polygon,
    image_source: Optional[np.ndarray] = None,
    pixel_resolution_meters: float = STANDARD_GSD_METERS,
) -> PatchExtractionResult:
    """
    Extracts a standardized 76.8 m x 76.8 m (256 x 256 px) patch from imagery
    centered on the building footprint's Pole of Inaccessibility.

    If image_source is None (or in simulation mode), generates a synthetic
    representative RGB texture tile.
    """
    # 1. Inward core erosion to strip gutters and eaves
    eroded_core = erode_building_core(building_polygon, erosion_distance_meters=1.0)
    target_poly = eroded_core if eroded_core is not None else building_polygon

    # 2. Centering via Pole of Inaccessibility (PIA)
    pia_x, pia_y = get_pole_of_inaccessibility(target_poly)

    # 3. Metric bounding box. The requested pixel resolution determines the
    #    physical footprint (256 px × GSD); WGS84 PIAs are projected into a
    #    local metric frame so distinct parcels do not share bbox (0, 0).
    safe_gsd = float(pixel_resolution_meters)
    if not math.isfinite(safe_gsd) or safe_gsd <= 0:
        safe_gsd = STANDARD_GSD_METERS
    patch_size_m = TARGET_PIXELS * safe_gsd

    if is_wgs84_polygon(target_poly):
        m_per_deg_lon, m_per_deg_lat = _wgs84_meters_per_degree(pia_y)
        center_x = pia_x * m_per_deg_lon
        center_y = pia_y * m_per_deg_lat
    else:
        center_x, center_y = pia_x, pia_y
    bbox = compute_standardized_bounding_box(center_x, center_y, patch_size_m)

    # 4. Extract or sample imagery
    if image_source is not None:
        if isinstance(image_source, Image.Image):
            img_arr = np.asarray(image_source.convert("RGB"), dtype=np.uint8)
        else:
            arr = np.asarray(image_source)
            if arr.size == 0:
                img_arr = np.full((TARGET_PIXELS, TARGET_PIXELS, 3), 128, dtype=np.uint8)
            else:
                if np.issubdtype(arr.dtype, np.floating):
                    clean_arr = np.nan_to_num(arr, nan=0.0, posinf=255.0, neginf=0.0)
                    max_val = float(np.max(clean_arr)) if clean_arr.size else 0.0
                    scale = 255.0 if max_val <= 1.0 else 1.0
                    arr = np.clip(clean_arr * scale, 0.0, 255.0).astype(np.uint8)
                elif np.issubdtype(arr.dtype, np.integer) and arr.dtype != np.uint8:
                    max_val = int(np.max(arr)) if arr.size else 0
                    if max_val > 255:
                        arr = np.clip((arr.astype(np.float32) / max(1, max_val)) * 255.0, 0, 255).astype(np.uint8)
                    else:
                        arr = np.clip(arr, 0, 255).astype(np.uint8)
                else:
                    arr = arr.astype(np.uint8)

                if arr.ndim == 2:
                    img_arr = np.repeat(arr[:, :, None], 3, axis=2)
                elif arr.ndim == 3 and arr.shape[2] >= 3:
                    img_arr = arr[:, :, :3]
                elif arr.ndim == 3 and arr.shape[2] == 1:
                    img_arr = np.repeat(arr, 3, axis=2)
                elif arr.ndim == 3 and arr.shape[2] == 2:
                    img_arr = np.concatenate([arr, arr[:, :, :1]], axis=2)
                else:
                    img_arr = arr

        # Resize to fixed receptive field of 256 x 256
        if img_arr.shape[:2] != (TARGET_PIXELS, TARGET_PIXELS):
            pil_img = Image.fromarray(img_arr)
            pil_resized = pil_img.resize((TARGET_PIXELS, TARGET_PIXELS), Image.Resampling.BILINEAR)
            raw_rgb = np.array(pil_resized)
        else:
            raw_rgb = img_arr
    else:
        # Default neutral urban roof texture (mid-gray concrete proxy, 256x256x3)
        raw_rgb = np.full((TARGET_PIXELS, TARGET_PIXELS, 3), 128, dtype=np.uint8)

    # 5. Apply Optical Z-Score Normalization
    normalized_tensor = normalize_patch_tensor(raw_rgb)

    return PatchExtractionResult(
        raw_rgb_uint8=raw_rgb,
        normalized_tensor=normalized_tensor,
        pia_x=pia_x,
        pia_y=pia_y,
        bbox_meters=bbox,
    )
