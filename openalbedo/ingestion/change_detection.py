"""
Continuous Multi-Temporal Rooftop Change-Detection & Imagery Staleness Override Engine.

Implements Critique #2 (Dependency on Heterogeneous Basemaps & Imagery Staleness):
Fuses low-latency, high-revisit (5-day) Sentinel-2 satellite time-series with continuous
citizen smartphone photo attestations and multi-year high-res aerial basemaps (ESRI / Copernicus).

Prevents falsely grading newly painted cool roofs as un-retrofitted sheet metal when
basemap tiles are 2-3 years old.
"""

from datetime import datetime, timezone
import math
import time
from typing import NamedTuple, List, Optional, Dict, Any

from openalbedo.core.numeric import finite_float


class RooftopChangeResult(NamedTuple):
    building_id: str
    basemap_staleness_months: float
    is_recent_retrofit_detected: bool
    basemap_observed_albedo: float
    sentinel2_time_series_albedo: float
    photo_attestation_albedo: Optional[float]
    effective_updated_albedo: float
    change_detection_confidence: float
    detected_retrofit_date: str
    action_summary: str


def detect_rooftop_change_and_staleness(
    building_id: str,
    basemap_albedo: float,
    basemap_acquisition_date: str = "2023-01-01",
    sentinel2_albedo_series: Optional[List[Dict[str, Any]]] = None,
    photo_attestation_albedo: Optional[float] = None,
    photo_attestation_date: Optional[str] = None,
    min_retrofit_albedo_step: float = 0.30,
) -> RooftopChangeResult:
    """
    Evaluates imagery staleness and detects continuous rooftop change over time.

    If high-res basemap tile is older than 6 months, and low-latency Sentinel-2 time series or
    citizen smartphone photo attestation shows a sharp albedo increase (delta >= +0.30),
    the engine overrides the stale basemap classifier with the updated high-albedo status.
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        bm_dt = datetime.fromisoformat(str(basemap_acquisition_date).replace("Z", "+00:00"))
        if bm_dt.tzinfo is not None:
            bm_dt = bm_dt.astimezone(timezone.utc).replace(tzinfo=None)
    except Exception:
        bm_dt = datetime(2023, 1, 1)

    staleness_days = max(0.0, (now - bm_dt).total_seconds() / 86400.0)
    staleness_months = round(staleness_days / 30.4375, 1)

    safe_bm_albedo = max(0.0, min(1.0, finite_float(basemap_albedo, 0.20)))

    # Process Sentinel-2 time-series step increase
    s2_albedo = safe_bm_albedo
    latest_s2_date = basemap_acquisition_date
    if sentinel2_albedo_series:
        sorted_series = sorted(sentinel2_albedo_series, key=lambda x: x.get("date", ""))
        if sorted_series:
            latest_s2 = sorted_series[-1]
            s2_albedo = max(0.0, min(1.0, finite_float(latest_s2.get("albedo"), safe_bm_albedo)))
            latest_s2_date = latest_s2.get("date", basemap_acquisition_date)

    # Check for photo attestation override
    effective_photo_albedo = None
    if photo_attestation_albedo is not None:
        parsed_photo = finite_float(photo_attestation_albedo, float("nan"))
        if math.isfinite(parsed_photo):
            effective_photo_albedo = max(0.0, min(1.0, parsed_photo))

    # Determine step increase
    is_retrofit = False
    effective_albedo = safe_bm_albedo
    confidence = 0.85
    retrofit_date = latest_s2_date
    action = "Basemap imagery up-to-date; no recent retrofit detected."

    if effective_photo_albedo is not None and effective_photo_albedo >= (safe_bm_albedo + min_retrofit_albedo_step):
        is_retrofit = True
        effective_albedo = effective_photo_albedo
        confidence = 0.95
        retrofit_date = photo_attestation_date or now.strftime("%Y-%m-%d")
        action = f"Overrode {staleness_months}m stale basemap with verified citizen photo attestation (albedo {effective_albedo:.2f})."

    elif s2_albedo >= (safe_bm_albedo + min_retrofit_albedo_step) and staleness_months >= 6.0:
        is_retrofit = True
        effective_albedo = s2_albedo
        confidence = 0.90
        retrofit_date = latest_s2_date
        action = f"Overrode {staleness_months}m stale basemap with 5-day Sentinel-2 optical time-series step detection (albedo {effective_albedo:.2f})."

    elif staleness_months >= 18.0 and effective_albedo < 0.30:
        confidence = 0.65
        action = f"Basemap imagery is {staleness_months}m old. Flagged for low-latency drone/photo re-inspection."

    return RooftopChangeResult(
        building_id=building_id,
        basemap_staleness_months=staleness_months,
        is_recent_retrofit_detected=is_retrofit,
        basemap_observed_albedo=safe_bm_albedo,
        sentinel2_time_series_albedo=round(s2_albedo, 3),
        photo_attestation_albedo=round(effective_photo_albedo, 3) if effective_photo_albedo is not None else None,
        effective_updated_albedo=round(effective_albedo, 3),
        change_detection_confidence=round(confidence, 3),
        detected_retrofit_date=retrofit_date,
        action_summary=action,
    )
