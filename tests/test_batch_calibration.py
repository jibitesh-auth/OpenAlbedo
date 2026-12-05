import numpy as np
from PIL import Image
from shapely.geometry import box

from openalbedo.engine import batch_calibration as bc


def _tile_bounds(tx, ty):
    lon0, lat0 = bc._px_to_lonlat(np.array([tx * 256.0]), np.array([ty * 256.0]))
    lon1, lat1 = bc._px_to_lonlat(np.array([(tx + 1) * 256.0]), np.array([(ty + 1) * 256.0]))
    return float(lon0[0]), float(lat1[0]), float(lon1[0]), float(lat0[0])


def _setup(roof_dn=200, ground_dn=90, anchor_value=0.25):
    lon, lat = 85.8452, 20.2885
    px, py = bc._lonlat_to_px(np.array([lon]), np.array([lat]))
    tx, ty = int(px[0] // 256), int(py[0] // 256)
    w, s, e, n = _tile_bounds(tx, ty)
    arr = np.full((256, 256, 3), ground_dn, dtype=np.uint8)
    arr[96:160, 96:160] = roof_dn  # a bright 18 m roof in the middle of the tile
    img = Image.fromarray(arr)
    rlon0, rlat1 = bc._px_to_lonlat(np.array([tx * 256 + 96.0]), np.array([ty * 256 + 96.0]))
    rlon1, rlat0 = bc._px_to_lonlat(np.array([tx * 256 + 160.0]), np.array([ty * 256 + 160.0]))
    roof = box(float(rlon0[0]), float(rlat0[0]), float(rlon1[0]), float(rlat1[0]))
    padded, shape = bc.anchor_shape_for_bbox((w, s, e, n))
    anchor = bc.CareAnchor(grid=np.full(shape, anchor_value), bbox=padded, scenes=[{"scene_id": "x", "datetime": "2026-11-30T05:00:00Z", "cloud_cover_percent": 2.0, "care_weight": 1.0}])
    return {(tx, ty): img}, roof, anchor


def test_calibrated_roof_is_brighter_than_area_mean_and_bounded():
    tiles, roof, anchor = _setup()
    (alb, stats), = bc.calibrate_roofs([roof], [320.0], tiles, anchor)
    assert alb is not None
    # A roof brighter than its surroundings comes out above the 10 m Sentinel-2 mean.
    assert 0.25 < alb <= 0.95
    assert stats["core_pixels"] > 100
    assert stats["shadow_fraction"] == 0.0
    assert stats["erosion_m"] == 1.0


def test_uniform_scene_reproduces_anchor():
    tiles, roof, anchor = _setup(roof_dn=150, ground_dn=150, anchor_value=0.3)
    (alb, _), = bc.calibrate_roofs([roof], [320.0], tiles, anchor)
    assert abs(alb - 0.3) < 0.01


def test_no_anchor_gives_no_albedo():
    tiles, roof, _ = _setup()
    (alb, stats), = bc.calibrate_roofs([roof], [320.0], tiles, None)
    assert alb is None


def test_care_combination_skips_cloudy_pixels():
    a = np.array([[0.2, 0.9]])
    b = np.array([[0.3, 0.3]])
    out = bc.combine_care_passes([a, b], [0.75, 0.25])
    assert abs(out[0, 0] - 0.225) < 1e-9
    assert abs(out[0, 1] - 0.3) < 1e-9


def test_erosion_fallback_and_confidence():
    assert bc.erosion_for_area(10) == 0.0
    assert bc.erosion_for_area(30) == 0.5
    assert bc.erosion_for_area(200) == 1.0
    hi, _ = bc.score_confidence(bc.SOURCE_CALIBRATED, core_pixels=500, shadow_fraction=0.05, spread=0.03, erosion_m=1.0, anchor_scenes=3)
    lo, reasons = bc.score_confidence(bc.SOURCE_PRIOR, height_known=False)
    assert bc.confidence_label(hi) == "high"
    assert bc.confidence_label(lo) == "low"
    assert "height estimated" in reasons
