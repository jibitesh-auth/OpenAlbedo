"""Sensor-fleet calibration, change detection, ERA5 hourly runs and GIS exports."""

import math
import pytest

from openalbedo.core.sensor_fusion import (
    calibrate_crims_microvariables_from_iot_fleet,
    IoTTelemetryRecord,
    CalibratedMicrovariables,
)
from openalbedo.ingestion.change_detection import (
    detect_rooftop_change_and_staleness,
    RooftopChangeResult,
)
from openalbedo.ingestion.weather import (
    fetch_hourly_era5_diurnal_weather,
    ERA5DiurnalWeatherResult,
)
from openalbedo.core.crims import (
    simulate_era5_diurnal_time_series,
    DiurnalERA5SimResult,
)
from openalbedo.engine.gis_export import (
    export_buildings_to_shapefile,
    export_buildings_to_geotiff,
    generate_arcgis_pro_toolbox,
    generate_rebate_verification_dossier,
    GISExportBundleResult,
    RebateDossierResult,
)


def test_iot_fleet_sensor_calibration():
    """Verify ground-truth IoT sensor fleet calibration across N=10 representative homes."""
    records = []
    for i in range(10):
        records.append(
            IoTTelemetryRecord(
                home_id=f"IOT_HOME_{i:03d}",
                typology="MASONRY_CONCRETE",
                t_amb=41.5,
                rh_amb=50.0,
                i_solar=920.0,
                sensor_t_in_c=43.0 + (i % 3) * 0.5,
                sensor_rh_in_pct=48.0,
                has_air_conditioning=(i % 4 == 0),
                albedo=0.20,
            )
        )

    res = calibrate_crims_microvariables_from_iot_fleet(records)

    assert isinstance(res, CalibratedMicrovariables)
    assert res.sample_homes_count == 10
    assert res.rmse_dry_bulb_c > 0.0
    assert res.rmse_wet_bulb_c <= 1.80  # Enterprise accuracy guarantee (+/- 1.5 C to 1.8 C)
    assert len(res.confidence_interval_95_c) == 2
    assert res.calibration_status == "EMPIRICALLY_CALIBRATED_ACCURACY_GUARANTEED"


def test_rooftop_change_detection_and_staleness_override():
    """Verify multi-temporal change detection overrides 2-year old stale basemap tiles."""
    # Stale 24-month old ESRI basemap (albedo 0.18) with recent citizen photo attestation (albedo 0.75)
    res = detect_rooftop_change_and_staleness(
        building_id="BLD_STALE_001",
        basemap_albedo=0.18,
        basemap_acquisition_date="2022-05-10",
        photo_attestation_albedo=0.75,
        photo_attestation_date="2024-04-01",
    )

    assert isinstance(res, RooftopChangeResult)
    assert res.basemap_staleness_months >= 20.0
    assert res.is_recent_retrofit_detected is True
    assert res.effective_updated_albedo == 0.75
    assert res.change_detection_confidence >= 0.90
    assert "Overrode" in res.action_summary


def test_hourly_era5_diurnal_weather_and_crims_simulation():
    """Verify hourly ERA5 reanalysis weather coupling & 24h diurnal microclimate simulation."""
    era5 = fetch_hourly_era5_diurnal_weather(latitude=20.296, longitude=85.824, base_peak_temp_c=41.5)

    assert isinstance(era5, ERA5DiurnalWeatherResult)
    assert len(era5.hourly_records) == 24
    assert era5.peak_dry_bulb_c >= 41.5

    sim = simulate_era5_diurnal_time_series(
        albedo=0.20,
        u_mat=4.5,
        hourly_weather_records=era5.hourly_records,
    )

    assert isinstance(sim, DiurnalERA5SimResult)
    assert len(sim.hourly_t_in) == 24
    assert len(sim.hourly_t_wb_in) == 24
    assert sim.diurnal_heat_degree_hours_wb28 >= 0.0
    assert sim.peak_daytime_t_wb_in > 0.0
    assert sim.peak_nighttime_t_wb_in > 0.0


def test_enterprise_gis_exporters_and_rebate_dossier():
    """Verify Shapefile, GeoTIFF, ArcGIS Pro Toolbox, and Rebate Verification Dossier generation."""
    buildings = [
        {"building_id": "BLD_01", "centroid_lat": 20.296, "centroid_lon": 85.824, "area_m2": 120.0, "albedo_surface": 0.20},
        {"building_id": "BLD_02", "centroid_lat": 20.297, "centroid_lon": 85.825, "area_m2": 150.0, "albedo_surface": 0.75},
    ]

    # 1. ESRI Shapefile / GeoJSON bundle
    shp_bundle = export_buildings_to_shapefile(city_name="Bhubaneswar", building_records=buildings)
    assert isinstance(shp_bundle, GISExportBundleResult)
    assert shp_bundle.export_format == "ESRI_SHAPEFILE_ZIP"
    assert shp_bundle.total_buildings == 2
    assert len(shp_bundle.zip_bytes) > 0

    # 2. GeoTIFF raster bundle
    tiff_bundle = export_buildings_to_geotiff(city_name="Bhubaneswar", building_records=buildings)
    assert isinstance(tiff_bundle, GISExportBundleResult)
    assert tiff_bundle.export_format == "GEOTIFF_RASTER"
    assert len(tiff_bundle.zip_bytes) > 0

    # 3. ArcGIS Pro Python Toolbox (.pyt)
    tbx = generate_arcgis_pro_toolbox(city_name="Bhubaneswar")
    assert tbx["arcgis_pro_compatible"] is True
    assert "OpenAlbedo" in tbx["pyt_script_content"]

    # 4. Rebate Verification Dossier
    dossier = generate_rebate_verification_dossier(
        building_id="BLD_02",
        photo_proof_hash="poc_1234567890",
        claimed_area_m2=150.0,
        verified_albedo=0.75,
        rebate_rate_per_m2_usd=1.50,
    )
    assert isinstance(dossier, RebateDossierResult)
    assert dossier.verification_status == "APPROVED_FOR_MUNICIPAL_REBATE"
    assert dossier.calculated_rebate_payout_usd == 225.0
    assert dossier.verra_vm0042_ledger_hash.startswith("vm0042_")
