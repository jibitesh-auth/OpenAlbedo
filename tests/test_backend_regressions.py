"""Regression tests for the backend bug-fix campaign (physics/policy/engine).

These tests assert physical/semantic correctness, not just response shapes.
"""

import math

import numpy as np
import pytest
from shapely.geometry import box

from openalbedo.core.crims import simulate_building_thermodynamics, calc_stull_wet_bulb
from openalbedo.core.geometry import (
    is_wgs84_polygon,
    compute_polygon_area_m2,
    lambertian_tilt_correction,
    calculate_canyon_3d_radiation_bounces,
)
from openalbedo.core.radiometry import spectral_unmixing_albedo
from openalbedo.core.sensor_fusion import fuse_iot_ground_sensor_telemetry
from openalbedo.core.thermal_standards import calculate_international_thermal_standards
from openalbedo.engine.policy import screen_municipal_intervention
from openalbedo.models.cnn import RooftopMaterial


def test_solar_pv_roof_is_paint_blocked():
    """Solar PV roofs must never be routed to white paint, even outside canyons."""
    rec = screen_municipal_intervention(
        "PV-1", RooftopMaterial.SOLAR_PV_ARRAY, 4.0, 12.0, current_albedo=0.25
    )
    assert rec.is_paint_blocked is True
    assert rec.target_albedo == pytest.approx(0.25)
    assert "paint" in rec.approved_coating.lower() or rec.approved_coating.startswith("None")


def test_solar_pv_roof_is_paint_blocked_with_retroreflective_enabled():
    """The canyon retroreflective exception must not override renewable-energy preservation."""
    rec = screen_municipal_intervention(
        "PV-2", RooftopMaterial.SOLAR_PV_ARRAY, 20.0, 8.0,
        current_albedo=0.25, allow_retroreflective_in_canyon=True,
    )
    assert rec.is_paint_blocked is True


def test_retroreflective_does_not_inflate_longwave_sky_view():
    """Retroreflection changes shortwave absorption, not the longwave sky-view factor."""
    kwargs = dict(
        albedo=0.30, u_mat=4.0, t_amb=41.5, rh_amb=55.0, i_solar=920.0,
        cos_theta_z=0.95, svf=0.20,
    )
    plain = simulate_building_thermodynamics(**kwargs)
    retro = simulate_building_thermodynamics(**kwargs, use_retroreflective=True)
    # Exterior dissipation is governed by SVF only; it must be identical.
    assert retro.h_eff_ext == pytest.approx(plain.h_eff_ext)
    assert retro.u_assembly == pytest.approx(plain.u_assembly)
    # Retroreflection must still reduce solar absorption (or leave it unchanged).
    assert retro.q_abs <= plain.q_abs


def test_11pm_wet_bulb_field_is_actually_wet_bulb():
    """The nocturnal_11pm field must carry a wet-bulb value, not an 8 PM dry-bulb."""
    from openalbedo.engine.pipeline import OpenAlbedoPipeline
    from openalbedo.models.cnn import MATERIAL_PRIORS

    poly = box(85.82, 20.29, 85.822, 20.292)
    pipe = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    res = pipe.evaluate_building(
        building_id="WB-11PM",
        footprint_polygon=poly,
        observed_albedo=0.30,
        override_material=RooftopMaterial.REINFORCED_CONCRETE,
        t_amb=41.5, rh_amb=55.0, i_solar=920.0,
    )
    wb = res.nocturnal_11pm_wet_bulb_c
    assert wb <= res.baseline_indoor_temp_c, "wet-bulb cannot exceed dry-bulb"

    baseline = simulate_building_thermodynamics(
        albedo=0.30,
        u_mat=MATERIAL_PRIORS[RooftopMaterial.REINFORCED_CONCRETE].u_mat,
        t_amb=41.5, rh_amb=55.0, i_solar=920.0, cos_theta_z=0.95,
    )
    # The old code copied the 8 PM dry-bulb (36+ C) into this wet-bulb field.
    assert baseline.t_wb_night_11pm < baseline.t_night_8pm - 2.0
    assert wb < res.baseline_indoor_wet_bulb_c
    assert res.baseline_indoor_temp_c - wb > 5.0


def test_spectral_unmixing_with_five_endmembers_returns_2d():
    """The bundled 5-class endmember library must not crash or return a 3-D cube."""
    rgb = np.full((8, 8, 3), 0.5, dtype=np.float64)
    lo = np.full((8, 8), 0.20, dtype=np.float64)
    endmembers = np.array([
        [0.20, 0.20, 0.20],
        [0.50, 0.35, 0.25],
        [0.30, 0.45, 0.20],
        [0.10, 0.10, 0.12],
        [0.60, 0.60, 0.55],
    ], dtype=np.float64)
    out = spectral_unmixing_albedo(rgb, lo, endmembers=endmembers)
    assert out.shape == (8, 8)
    assert np.all(np.isfinite(out))
    assert np.all((out >= 0.0) & (out <= 1.0))


def test_small_metric_polygon_is_not_wgs84():
    """A 1 m x 1 m metric polygon at (10,10) must not be treated as 1 degree x 1 degree."""
    poly = box(10.0, 10.0, 11.0, 11.0)
    assert is_wgs84_polygon(poly) is False
    assert compute_polygon_area_m2(poly) == pytest.approx(1.0)


def test_tilted_surface_sky_fraction_uses_correct_formula():
    """Diffuse sky view of a surface tilted by gamma is (1+cos(gamma))/2."""
    n = np.array([math.sin(math.radians(60.0)), 0.0, math.cos(math.radians(60.0))])
    s = np.array([0.0, 0.0, 1.0])
    result = lambertian_tilt_correction(
        alpha_image=0.20, normal_vector=n, solar_vector=s,
        direct_fraction=0.0, diffuse_fraction=1.0,
    )
    # With zero direct flux: corrected = 0.20 * 1 / sky_fraction.
    expected = min(1.0, 0.20 / ((1.0 + math.cos(math.radians(60.0))) / 2.0))
    assert result == pytest.approx(expected, abs=0.02)


def test_roof_reflection_escapes_canyon_to_sky():
    """Roof-reflected shortwave must escape to sky; it is not trapped by street H/W."""
    # wall_albedo=0 isolates the roof reflection; wall bounces are covered
    # separately by the multi-bounce regression.
    escaped, trapped = calculate_canyon_3d_radiation_bounces(
        building_height_m=20.0, street_width_m=10.0, roof_albedo=0.60,
        wall_albedo=0.0,
    )
    assert escaped == pytest.approx(950.0 * 0.60)
    assert trapped == pytest.approx(0.0)


def test_ekf_does_not_calibrate_pi_at_night():
    """With zero solar forcing there is no information to update Pi_MS."""
    res = fuse_iot_ground_sensor_telemetry(
        prior_pi_ms=0.33, prior_ach=3.0, t_amb=30.0, rh_amb=60.0,
        i_solar=0.0, sensor_t_in_c=31.0,
    )
    assert res.calibrated_pi_ms == pytest.approx(0.33)
    assert res.calibrated_t_in == pytest.approx(30.0)


def test_shapefile_bundle_contains_real_shapefile_components():
    """A bundle labelled ESRI_SHAPEFILE_ZIP must contain .shp/.shx/.dbf."""
    import io
    import zipfile
    from openalbedo.engine.gis_export import export_buildings_to_shapefile

    records = [{
        "building_id": "BLD_01", "centroid_lat": 20.296, "centroid_lon": 85.824,
        "area_m2": 120.0, "albedo_surface": 0.20,
    }]
    bundle = export_buildings_to_shapefile("Bhubaneswar", records)
    with zipfile.ZipFile(io.BytesIO(bundle.zip_bytes)) as zf:
        names = set(zf.namelist())
        assert any(n.endswith(".shp") for n in names)
        assert any(n.endswith(".shx") for n in names)
        assert any(n.endswith(".dbf") for n in names)
        shp = zf.read(next(n for n in names if n.endswith(".shp")))
        assert len(shp) > 100
        assert int.from_bytes(shp[0:4], "big") == 9994  # shapefile magic


def test_geotiff_bundle_contains_readable_raster():
    """The GeoTIFF must be a real raster with the requested resolution."""
    import io
    import zipfile
    import rasterio
    from openalbedo.engine.gis_export import export_buildings_to_geotiff

    records = [
        {"building_id": "BLD_01", "centroid_lat": 20.296, "centroid_lon": 85.824,
         "albedo_surface": 0.20, "t_wb_base_c": 34.0},
        {"building_id": "BLD_02", "centroid_lat": 20.298, "centroid_lon": 85.826,
         "albedo_surface": 0.75, "t_wb_base_c": 29.0},
    ]
    bundle = export_buildings_to_geotiff("Bhubaneswar", records, resolution_m=20.0)
    with zipfile.ZipFile(io.BytesIO(bundle.zip_bytes)) as zf:
        tif_name = next(n for n in zf.namelist() if n.endswith(".tiff"))
        with rasterio.MemoryFile(zf.read(tif_name)) as mem:
            with mem.open() as src:
                assert src.driver == "GTiff"
                assert src.count == 3
                assert src.width > 1 and src.height > 1
                data = src.read(1)
                assert np.any(data > 0)


def test_rebate_dossier_uses_verified_values():
    """Carbon credits must use verified area and baseline, not claimed/hardcoded values."""
    from openalbedo.engine.gis_export import generate_rebate_verification_dossier

    claimed = generate_rebate_verification_dossier(
        "B-1", "hash", claimed_area_m2=1000.0, verified_albedo=0.85,
    )
    verified = generate_rebate_verification_dossier(
        "B-1", "hash", claimed_area_m2=1000.0, verified_albedo=0.85,
        verified_area_m2=500.0, baseline_albedo=0.80,
    )
    assert verified.annual_tco2e_offset < claimed.annual_tco2e_offset
    assert verified.calculated_rebate_payout_usd < claimed.calculated_rebate_payout_usd


def test_ashrae_pmv_responds_to_met_and_clothing():
    """ASHRAE PMV must use metabolic rate and clothing insulation inputs."""
    base = calculate_international_thermal_standards(
        t_in_c=26.0, rh_in_pct=50.0, metabolic_rate_met=1.0, clothing_insulation_clo=0.0
    )
    active = calculate_international_thermal_standards(
        t_in_c=26.0, rh_in_pct=50.0, metabolic_rate_met=3.0, clothing_insulation_clo=1.0
    )
    assert active.ashrae_55_pmv > base.ashrae_55_pmv + 0.5


def test_fleet_work_order_uses_physical_roof_area():
    """Paint/labor/drone orders must use physical roof area, not the benefit metric."""
    from openalbedo.engine.work_orders import generate_municipal_fleet_dispatch

    class FakeAssessment:
        building_id = "BLD-AREA"
        roof_area_m2 = 200.0
        effective_cool_area_m2 = 60.0  # 0.30 albedo delta benefit metric
        recommended_intervention = "High-Albedo Cool Coating"
        indoor_wet_bulb_relief_c = 2.5
        indoor_wet_bulb_exceedance_c = 3.0

    summary = generate_municipal_fleet_dispatch([FakeAssessment()])
    wo = summary.work_orders[0]
    assert wo.roof_area_m2 == 200.0
    # 200 m2 * 2 coats / 3.5 m2/L = 114.29 L; 60 m2 would be only 34.29 L.
    assert wo.coating_volume_liters > 100.0
    assert summary.total_roof_area_m2 == 200.0


def test_offline_bundle_rejects_path_traversal(tmp_path):
    """A malicious city name must not write outside the export data directory."""
    from pathlib import Path
    from openalbedo.ingestion.sovereign import MobileEdgeExporter

    data_dir = tmp_path / "edge_exports"
    exporter = MobileEdgeExporter(data_dir=data_dir)
    result = exporter.export_offline_bundle(
        city_name="../../etc/passwd",
        building_records=[{"building_id": "X"}],
    )
    out = Path(result["bundle_path"]).resolve()
    assert out.parent == data_dir.resolve()
    assert "/" not in out.name and "\\" not in out.name
    assert ".." not in out.name


def test_pipeline_assessment_carries_physical_roof_area():
    """BuildingAssessment must expose roof_area_m2 so fleet dispatch can use it."""
    from openalbedo.engine.pipeline import OpenAlbedoPipeline

    pipe = OpenAlbedoPipeline(backbone="mobilenet_v3_small", pretrained=False)
    res = pipe.evaluate_building(
        building_id="AREA-1",
        footprint_polygon=box(85.82, 20.29, 85.822, 20.292),
        observed_albedo=0.30,
        roof_area_m2=250.0,
    )
    assert res.roof_area_m2 == 250.0
    assert res.effective_cool_area_m2 < res.roof_area_m2


def test_mcp_rejects_unknown_material_instead_of_concrete():
    """An invalid MCP material must not silently become reinforced concrete."""
    from openalbedo.agent.mcp import execute_mcp_tool_call, get_mcp_tool_definitions

    result = execute_mcp_tool_call("evaluate_building_heat_risk", {
        "building_id": "MCP-BAD",
        "coordinates": [[85.82, 20.29], [85.83, 20.29], [85.83, 20.30], [85.82, 20.30]],
        "material": "INVALID_MATERIAL_XYZ",
    })
    assert result["status"] == "error"
    assert "material" in result["message"].lower()

    tools = {t["name"]: t for t in get_mcp_tool_definitions()}
    material_schema = tools["evaluate_building_heat_risk"]["inputSchema"]["properties"]["material"]
    assert "enum" in material_schema


def test_mcp_material_alias_resolves_correctly():
    """Case/alias material strings must resolve to the right enum, not concrete."""
    from openalbedo.agent.mcp import resolve_material
    from openalbedo.models.cnn import RooftopMaterial

    assert resolve_material("green roof") == RooftopMaterial.GREEN_ROOF
    assert resolve_material("SOLAR") == RooftopMaterial.SOLAR_PV_ARRAY
    assert resolve_material("Reinforced Concrete Slab") == RooftopMaterial.REINFORCED_CONCRETE
    with pytest.raises(ValueError):
        resolve_material("nonsense-substrate")


def test_heatwave_forecast_depends_on_location():
    """A forecast for two very different cities must not be identical."""
    from openalbedo.ingestion.weather import fetch_7day_heatwave_forecast

    india = fetch_7day_heatwave_forecast(latitude=20.296, longitude=85.824, base_temp_c=41.5)
    canada = fetch_7day_heatwave_forecast(latitude=45.421, longitude=-75.697, base_temp_c=41.5)
    assert india.peak_dry_bulb_c != canada.peak_dry_bulb_c
    assert india.daily_forecasts[0]["relative_humidity_pct"] != canada.daily_forecasts[0]["relative_humidity_pct"]


def test_privacy_noise_stays_in_valid_coordinate_range():
    """Extreme coordinates and large noise must not produce invalid lat/lon."""
    from openalbedo.engine.privacy import apply_differential_spatial_privacy

    for _ in range(50):
        lat, lon, perturbed = apply_differential_spatial_privacy(
            latitude=89.999, longitude=179.999, noise_radius_meters=250_000.0
        )
        assert -90.0 <= lat <= 90.0
        assert -180.0 <= lon <= 180.0
        assert perturbed is True


def test_proof_of_cooling_hash_binds_to_image_bytes(monkeypatch):
    """Two different photos must not yield the same attestation hash at the same instant."""
    import io
    from PIL import Image
    import openalbedo.community.verification as verification

    monkeypatch.setattr(verification.time, "time", lambda: 1_700_000_000.0)

    def make_image(corner_color):
        img = Image.new("RGB", (40, 40), (255, 255, 255))
        img.putpixel((0, 0), corner_color)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    r1 = verification.verify_cool_roof_photo_attestation(make_image((0, 0, 0)))
    r2 = verification.verify_cool_roof_photo_attestation(make_image((255, 0, 0)))
    assert r1.verification_status == r2.verification_status
    assert r1.attestation_timestamp == r2.attestation_timestamp
    assert r1.proof_of_cooling_hash != r2.proof_of_cooling_hash


def test_overture_bbox_mask_uses_intersection():
    """A footprint straddling the query edge must not be dropped (containment bug)."""
    import pyarrow as pa
    from openalbedo.ingestion.overture import bbox_intersection_mask

    bbox_type = pa.struct([
        ("xmin", pa.float64()), ("ymin", pa.float64()),
        ("xmax", pa.float64()), ("ymax", pa.float64()),
    ])
    table = pa.table({"bbox": pa.array([
        {"xmin": 85.820, "ymin": 20.290, "xmax": 85.825, "ymax": 20.292},  # straddles max_lon
        {"xmin": 86.000, "ymin": 21.000, "xmax": 86.010, "ymax": 21.010},  # outside
        {"xmin": 85.822, "ymin": 20.280, "xmax": 85.824, "ymax": 20.295},  # straddles min_lon
    ], type=bbox_type)})

    mask = bbox_intersection_mask(table, 85.820, 20.290, 85.822, 20.292)
    assert mask.to_pylist() == [True, False, True]


def test_tile_footprints_capped_globally_by_distance():
    """max_buildings must be applied once across all tiles, keeping the closest."""
    from shapely.geometry import Point
    from openalbedo.ingestion.overture import combine_tile_footprints

    class FakeFP:
        def __init__(self, bid, lon, lat):
            self.building_id = bid
            self.polygon = Point(lon, lat).buffer(0.0001)

    near = FakeFP("near", 85.821, 20.291)
    far1 = FakeFP("far1", 85.800, 20.290)
    far2 = FakeFP("far2", 85.800, 20.291)

    result = combine_tile_footprints(
        [[far1], [near], [far2]], 85.820, 20.290, 85.822, 20.292, max_buildings=1
    )
    assert [fp.building_id for fp in result] == ["near"]


def test_era5_hourly_temperature_peaks_in_afternoon():
    """The hourly ERA5 diurnal curve must peak at 14:00, not at 02:00."""
    from openalbedo.ingestion.weather import fetch_hourly_era5_diurnal_weather

    res = fetch_hourly_era5_diurnal_weather(
        latitude=20.296, longitude=85.824, base_peak_temp_c=41.5
    )
    by_hour = {r.hour: r.dry_bulb_c for r in res.hourly_records}
    assert by_hour[14] > by_hour[2] + 8.0
    assert by_hour[14] >= 41.4
    assert res.peak_dry_bulb_c == by_hour[14]


def test_analysis_by_raw_id_updates_canonical_catalog(tmp_path):
    """Analyzing by source_raw_id must attribute the analysis to the canonical parcel."""
    from openalbedo.storage.db import PlatformStore

    store = PlatformStore(db_path=tmp_path / "platform.db", auto_hydrate=False)
    with store._connect() as conn:
        conn.execute(
            """INSERT INTO buildings_index
               (building_id, source_raw_id, centroid_lon, centroid_lat, area_m2, height_m)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("BLD_CANONICAL", "RAW_999", 85.82, 20.29, 100.0, 6.0),
        )

    store.record_building_analysis(
        building_id="RAW_999", user_id=None, analysis_type="test", calibration_mode="esri",
        sentinel2_available=False, sentinel2_scenes=[], observation_date="2026-01-01",
        material="Cool Membrane", material_confidence=0.9, material_probabilities={},
        observed_albedo=0.25, surface_albedo=0.25, target_albedo=0.75,
        uncalibrated_rgb_luminance=None, sentinel2_care_albedo=None, shadow_fraction=None,
        svf=0.8, is_canyon_gated=False, is_glint_removed=False,
        t_amb_c=40.0, rh_amb_pct=50.0, i_solar_wm2=900.0,
        t_in_base_c=45.0, t_in_cool_c=40.0, t_wb_base_c=33.0, t_wb_cool_c=30.0,
        relief_t_in_c=5.0, relief_t_wb_c=3.0,
        recommended_intervention="High-Albedo Cool Coating", diagnostic_note="",
    )

    canonical = store.get_building_record("BLD_CANONICAL")
    assert canonical["analysis_status"] == "esri_calibrated"
    assert canonical["material"] == "Cool Membrane"
    analyses = store.get_building_analyses("BLD_CANONICAL")
    assert len(analyses) == 1
    assert analyses[0]["material"] == "Cool Membrane"


def test_ekf_calibrates_ach_from_sensor_residual():
    """The EKF must update ACH, not just echo the prior."""
    from openalbedo.core.sensor_fusion import fuse_iot_ground_sensor_telemetry

    common = dict(prior_pi_ms=0.33, prior_ach=3.0, t_amb=35.0, rh_amb=50.0, i_solar=900.0)
    hot = fuse_iot_ground_sensor_telemetry(**common, sensor_t_in_c=55.0)
    cold = fuse_iot_ground_sensor_telemetry(**common, sensor_t_in_c=43.0)
    # Hotter-than-modeled indoors implies less ventilation (lower ACH).
    assert hot.calibrated_ach < 3.0
    assert hot.calibrated_ach < cold.calibrated_ach

