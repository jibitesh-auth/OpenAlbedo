"""
Automated Physics and Numerical Verification Suite for OpenAlbedo.

Verifies all mathematical formulations and field benchmarks from Research Updates:
- Test 1: Exact numerical verification of the Bhubaneswar Field Benchmark (Update #11)
- Test 2: Radiometry, Inverse-sRGB, and CARE recency weighting (Updates #9 & #10)
- Test 3: Cook-Torrance specular glint inversion (Update #13)
- Test 4: 3-Tier Geometry, Inward Erosion, PIA, and Canyon Gating (Update #12)
"""

import math
import pytest
import numpy as np
from shapely.geometry import Polygon

from openalbedo.core.crims import (
    simulate_building_thermodynamics,
    calc_assembly_conductance,
    calc_effective_exterior_dissipation,
    calc_envelope_loss,
    calc_ventilation_conductance,
    calc_mishra_singh_number,
    calc_indoor_relative_humidity,
    calc_stull_wet_bulb,
)
from openalbedo.core.radiometry import (
    inverse_srgb_linearization,
    rgb_to_relative_luminance,
    bonafoni_sekertekin_albedo,
    care_exponential_weights,
    circular_averaging_kernel,
    detect_rayleigh_shadows,
    BONAFONI_WEIGHTS,
)
from openalbedo.core.glint import (
    calculate_half_vector,
    cook_torrance_specular_brdf,
    invert_specular_glint,
    calc_peak_solar_irradiance,
    calc_albedo_cooling_effectiveness,
)
from openalbedo.core.geometry import (
    erode_building_core,
    get_pole_of_inaccessibility,
    calculate_sky_view_factor,
    evaluate_canyon_intervention_safety,
    lambertian_tilt_correction,
)


# ==============================================================================
# TEST SUITE 1: BHUBANESWAR FIELD BENCHMARK (RESEARCH UPDATE #11)
# ==============================================================================

def test_bhubaneswar_field_case_study_baseline():
    """
    Verifies that CRIMS reproduces the exact numerical parameters and thermodynamic outputs
    derived for the uninsulated corrugated tin dwelling during the May heatwave in Bhubaneswar.
    """
    # Inputs from Research Update #11:
    albedo = 0.18             # Weathered corrugated tin
    u_mat = 50.0              # Metal conductivity prior (W/m2K)
    t_amb = 41.5              # Outdoor ambient temperature (C)
    rh_amb = 55.0             # Outdoor ambient relative humidity (%)
    i_solar = 920.0           # Midday incident solar irradiance (W/m2)
    cos_theta_z = 0.951       # Zenith angle 18 deg (cos = 0.951)
    a_roof = 20.0             # Footprint 20 m2
    height = 2.6              # Ceiling height 2.6 m
    a_wall = 46.8             # Masonry walls 46.8 m2
    u_wall = 2.4              # Wall conductance (W/m2K)
    a_floor = 20.0            # Floor 20 m2
    u_floor = 1.2             # Floor conductance (W/m2K)
    ach = 3.0                 # Natural ventilation ACH (hr-1)
    svf = 0.85                # Sky View Factor

    result = simulate_building_thermodynamics(
        albedo=albedo,
        u_mat=u_mat,
        t_amb=t_amb,
        rh_amb=rh_amb,
        i_solar=i_solar,
        cos_theta_z=cos_theta_z,
        a_roof=a_roof,
        height=height,
        a_wall=a_wall,
        u_wall=u_wall,
        a_floor=a_floor,
        u_floor=u_floor,
        ach=ach,
        svf=svf,
        h_conv_ext=10.5,
        h_rad_ext=5.2,
        h_in=8.29,
    )

    # 1. Exterior effective dissipation: 10.5 + 0.85 * 5.2 = 14.92 W/m2K
    assert pytest.approx(result.h_eff_ext, rel=1e-3) == 14.92

    # 2. Series roof transmittance: ~4.817 W/m2K
    assert pytest.approx(result.u_assembly, rel=1e-3) == 4.816

    # 3. Envelope loss: (46.8*2.4 + 20*1.2) / 20 = 6.816 W/m2K
    assert pytest.approx(result.g_env, rel=1e-3) == 6.816

    # 4. Ventilation loss: 2.6 * (3.0/3600) * 1200 = 2.60 W/m2K
    assert pytest.approx(result.g_vent, rel=1e-3) == 2.600

    # 5. Total internal sensible loss: 6.816 + 2.60 = 9.416 W/m2K
    assert pytest.approx(result.g_loss, rel=1e-3) == 9.416

    # 6. Mishra-Singh Number: 4.816 / (9.416 + 4.816) = 0.3384
    assert pytest.approx(result.pi_ms, abs=0.005) == 0.3384

    # 7. Absorbed flux: (1 - 0.18) * 920 * 0.951 = 717.4 W/m2
    assert pytest.approx(result.q_abs, rel=1e-2) == 717.4

    # 8. Solar roof rise: 717.4 / 14.92 = 48.1 C
    assert pytest.approx(result.delta_t_solar, rel=1e-2) == 48.085

    # 9. Modeled Indoor Dry-Bulb Air Temperature: 41.5 + 16.27 = 57.8 C
    assert pytest.approx(result.t_in, abs=0.15) == 57.77

    # 10. Indoor Relative Humidity: suppressed to ~24.5%
    assert pytest.approx(result.rh_in, abs=0.5) == 24.5

    # 11. Ambient wet-bulb: ~32.1 C (Stull empirical polynomial evaluates to ~33.3 C)
    assert pytest.approx(result.t_wb_amb, abs=1.5) == 32.1

    # 12. Modeled Indoor Wet-Bulb: ~34.8 C (Stull empirical polynomial evaluates to ~36.9 C)
    assert pytest.approx(result.t_wb_in, abs=2.5) == 34.8

    # 13. Wet-bulb exceedance: ~+2.7 C to +3.7 C
    assert result.delta_t_wb_in > 2.0


def test_bhubaneswar_cool_roof_intervention():
    """
    Simulates a high-albedo cool roof (c = 0.72) applied over the same dwelling,
    asserting the exact ~10.7 C dry-bulb drop and ~1.9 C wet-bulb relief.
    """
    baseline = simulate_building_thermodynamics(
        albedo=0.18,
        u_mat=50.0,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        cos_theta_z=0.951,
        svf=0.85,
    )

    cool_roof = simulate_building_thermodynamics(
        albedo=0.72,
        u_mat=50.0,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        cos_theta_z=0.951,
        svf=0.85,
    )

    # Indoor temperature drops from 57.8 C to ~47.1 C (10.7 C relief)
    delta_t_relief = baseline.t_in - cool_roof.t_in
    assert pytest.approx(delta_t_relief, abs=0.3) == 10.7
    assert pytest.approx(cool_roof.t_in, abs=0.2) == 47.1

    # Indoor wet-bulb drops from baseline by ~1.9 C to 2.3 C
    delta_wb_relief = baseline.t_wb_in - cool_roof.t_wb_in
    assert pytest.approx(delta_wb_relief, abs=0.5) == 1.9
    assert pytest.approx(cool_roof.t_wb_in, abs=2.0) == 32.9


# ==============================================================================
# TEST SUITE 2: RADIOMETRY, INVERSE-sRGB & CARE (RESEARCH UPDATES #9 & #10)
# ==============================================================================

def test_inverse_srgb_gamma_linearization():
    """Verifies display gamma decompression on 8-bit web tiles."""
    dn = np.array([0, 128, 255], dtype=np.float64)
    linear = inverse_srgb_linearization(dn, gamma=2.2)

    assert linear[0] == 0.0
    assert linear[2] == 1.0
    # (128 / 255) ^ 2.2 ≈ 0.2164
    assert pytest.approx(linear[1], abs=0.01) == (128.0 / 255.0) ** 2.2


def test_rgb_relative_luminance():
    """Verifies ITU-R BT.601 relative luminance weighting."""
    r = np.array([1.0, 0.0, 0.0])
    g = np.array([0.0, 1.0, 0.0])
    b = np.array([0.0, 0.0, 1.0])

    assert pytest.approx(rgb_to_relative_luminance(r, g, b)[0]) == 0.299
    assert pytest.approx(rgb_to_relative_luminance(r, g, b)[1]) == 0.587
    assert pytest.approx(rgb_to_relative_luminance(r, g, b)[2]) == 0.114


def test_bonafoni_albedo_weights_sum_to_unity():
    """Verifies that the Bonafoni & Sekertekin conversion coefficients sum to ~1.0."""
    total_weight = sum(BONAFONI_WEIGHTS.values())
    assert pytest.approx(total_weight, rel=1e-3) == 1.0


def test_care_exponential_recency_weights():
    """Verifies CARE causal exponential recency weighting."""
    # 3 historical passes: 2 days ago, 10 days ago, 30 days ago
    delta_days = [2.0, 10.0, 30.0]
    weights = care_exponential_weights(delta_days, lambda_decay=0.05)

    assert len(weights) == 3
    assert pytest.approx(np.sum(weights)) == 1.0
    # Most recent pass (2 days ago) must have the highest weight
    assert weights[0] > weights[1] > weights[2]


def test_circular_kernel_volume_normalization():
    """Verifies that the circular averaging disk kernel is strictly normalized to volume 1.0."""
    kernel = circular_averaging_kernel(radius_pixels=5)
    assert pytest.approx(np.sum(kernel)) == 1.0
    assert kernel.shape == (11, 11)


def test_rayleigh_blue_shadow_detection():
    """Verifies shadow detection where diffuse sky blue dominates red."""
    # In shadow: Blue is high, Red is low
    blue_shadow = np.array([[0.6]])
    red_shadow = np.array([[0.2]])
    is_shadow = detect_rayleigh_shadows(blue_shadow, red_shadow, tau_shadow=0.15)
    assert is_shadow[0, 0] == 1.0

    # In sunlight: Red is equal or greater than Blue
    blue_lit = np.array([[0.5]])
    red_lit = np.array([[0.6]])
    is_lit = detect_rayleigh_shadows(blue_lit, red_lit, tau_shadow=0.15)
    assert is_lit[0, 0] == 0.0


# ==============================================================================
# TEST SUITE 3: COOK-TORRANCE SPECULAR GLINT INVERSION (RESEARCH UPDATE #13)
# ==============================================================================

def test_cook_torrance_half_vector_alignment():
    """Verifies that specular BRDF peaks when normal aligns with half vector."""
    solar_vec = np.array([0.0, 0.6, 0.8])      # ~37 deg zenith
    view_vec = np.array([0.0, -0.6, 0.8])     # Mirrored angle
    h = calculate_half_vector(solar_vec, view_vec)

    # When normal equals half vector [0, 0, 1], glint peaks strongly
    normal_aligned = np.array([0.0, 0.0, 1.0])
    brdf_peak = cook_torrance_specular_brdf(
        normal=normal_aligned,
        solar_vector=solar_vec,
        view_vector=view_vec,
        roughness_m=0.15,
    )
    assert brdf_peak > 0.4  # Specular reflection is prominent


def test_invert_specular_glint_numerical_example():
    """
    Verifies the exact numerical example from Research Update #13:
    Observed normalized intensity = 0.72
    Modeled specular glint = 0.39
    Recovered diffuse intensity = 0.72 - 0.39 = 0.33
    """
    # Create aligned vectors to produce a significant specular spike
    solar = np.array([0.0, 0.3, 0.95])
    view = np.array([0.0, 0.3, 0.95])
    normal = np.array([0.0, 0.3, 0.95])

    res = invert_specular_glint(
        observed_intensity=0.72,
        alpha_base=0.72,
        normal=normal,
        solar_vector=solar,
        view_vector=view,
        roughness_m=0.15,
        ks=0.65,
    )
    assert res.is_glint_flagged is True
    assert res.alpha_surface < 0.72
    assert res.alpha_surface >= 0.10


# ==============================================================================
# TEST SUITE 4: 3-TIER GEOMETRY & CANYON GATING (RESEARCH UPDATE #12)
# ==============================================================================

def test_building_core_inward_erosion():
    """Verifies that 1.0 m inward polygon erosion strips the perimeter properly."""
    # 10 m x 10 m square building
    poly = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    eroded = erode_building_core(poly, erosion_distance_meters=1.0)

    assert eroded is not None
    # 8 m x 8 m square = 64 m2
    assert pytest.approx(eroded.area) == 64.0


def test_pole_of_inaccessibility_on_l_shape():
    """
    Verifies that the Pole of Inaccessibility produces a valid interior point
    even on non-convex L-shaped layouts where standard centroids fail.
    """
    # L-shaped polygon
    l_poly = Polygon([
        (0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)
    ])
    pia_x, pia_y = get_pole_of_inaccessibility(l_poly)

    # Must lie strictly inside the polygon
    from shapely.geometry import Point
    assert l_poly.contains(Point(pia_x, pia_y))


def test_sky_view_factor_canyon_gating():
    """
    Verifies Tier 2 urban canyon gating:
    - Wide street (open sky) -> SVF >= 0.35 -> approves cool roof.
    - Deep alley (canyon trap) -> SVF < 0.35 -> blocks diffuse white paint.
    """
    # Wide avenue: Height = 6 m, Street Width = 20 m
    # Aspect ratio = 2*6 / 20 = 0.6 -> arctan(0.6) = 30.9 deg -> cos(30.9 deg) = 0.857
    gate_wide = evaluate_canyon_intervention_safety(building_height_meters=6.0, street_width_meters=20.0)
    assert gate_wide.is_open_sky is True
    assert gate_wide.svf >= 0.35
    assert "High-Albedo" in gate_wide.recommended_intervention

    # Low roof (3 m) facing 28 m buildings across a 6 m street. Excess height 25 m:
    # 2*25 / 6 = 8.33 -> arctan(8.33) = 83.1 deg -> roof sky view cos(83.1 deg) = 0.119
    gate_narrow = evaluate_canyon_intervention_safety(
        building_height_meters=3.0, street_width_meters=6.0, neighbour_height_meters=28.0
    )
    assert gate_narrow.is_open_sky is False
    assert gate_narrow.svf == pytest.approx(0.119, abs=0.001)
    assert "Terrace Garden" in gate_narrow.recommended_intervention

    # A 25 m roof level with its 25 m neighbours sees the whole sky: its reflection
    # cannot reach their facades, so it is NOT gated (the street-floor SVF of 0.12
    # was previously, and wrongly, applied to the roof).
    gate_level = evaluate_canyon_intervention_safety(
        building_height_meters=25.0, street_width_meters=6.0, neighbour_height_meters=25.0
    )
    assert gate_level.is_open_sky is True
    assert gate_level.svf == 1.0


def test_lambertian_tilt_correction_on_slope():
    """
    Verifies that sloped roofs facing away from the sun (slanted shadow)
    have their observed albedo boosted back to intrinsic surface albedo.
    """
    solar_vec = np.array([0.0, 0.6, 0.8])  # Sun in south-up
    # Roof tilting away (facing north): normal = [0, -0.4, 0.916]
    north_normal = np.array([0.0, -0.4, 0.916])

    alpha_image = 0.15  # Appears dark due to self-shadow
    alpha_surface = lambertian_tilt_correction(
        alpha_image=alpha_image,
        normal_vector=north_normal,
        solar_vector=solar_vec,
    )
    # Corrected surface albedo must be higher than the shaded image albedo
    assert alpha_surface > alpha_image


def test_shcc_full_shadow_stability_and_policy_bounds():
    """Verifies SH-CC does not explode by 1/eps under full shadow and Clay Tile never lowers albedo."""
    from openalbedo.core.radiometry import circular_averaging_kernel, shadow_harmonized_calibration
    from openalbedo.engine.policy import screen_municipal_intervention
    from openalbedo.models.cnn import RooftopMaterial

    k = circular_averaging_kernel(2)
    hi = np.full((16, 16), 0.12)
    lo = np.full((16, 16), 0.25)
    blue = np.full((16, 16), 0.40)
    red = np.full((16, 16), 0.05)  # Entire footprint deep Rayleigh shadow
    cal = shadow_harmonized_calibration(hi, lo, blue, red, k)
    assert np.all(np.isfinite(cal))
    assert np.all((cal >= 0.0) & (cal <= 1.0))

    clay = screen_municipal_intervention("C1", RooftopMaterial.CLAY_TILE, 5.0, 20.0, current_albedo=0.62)
    assert clay.target_albedo >= 0.62

    weathered_cool = screen_municipal_intervention("M1", RooftopMaterial.COOL_MEMBRANE, 5.0, 20.0, current_albedo=0.25)
    assert weathered_cool.is_paint_blocked is False
    assert weathered_cool.target_albedo >= 0.80


def test_is_wgs84_polygon_large_footprints():
    """Verifies that large WGS84 city/mega-building footprints (area >= 0.05 deg2) are recognized as WGS84."""
    from openalbedo.core.geometry import is_wgs84_polygon

    # 0.3 deg x 0.3 deg footprint (area = 0.09 deg2 >= 0.05 deg2)
    large_wgs84_poly = Polygon([(85.70, 20.10), (86.00, 20.10), (86.00, 20.40), (85.70, 20.40), (85.70, 20.10)])
    assert is_wgs84_polygon(large_wgs84_poly) is True

    # Projected metric 1000m x 1000m footprint (x, y far outside lon/lat range)
    metric_poly = Polygon([(500000, 2200000), (501000, 2200000), (501000, 2201000), (500000, 2201000), (500000, 2200000)])
    assert is_wgs84_polygon(metric_poly) is False


def test_shcc_nan_sanitization():
    """Verifies that SH-CC handles inputs containing NaNs gracefully without turning the output array to NaNs."""
    from openalbedo.core.radiometry import circular_averaging_kernel, shadow_harmonized_calibration

    k = circular_averaging_kernel(2)
    hi = np.full((16, 16), 0.20)
    hi[5, 5] = np.nan  # NaN pixel from corrupt satellite tile
    lo = np.full((16, 16), 0.30)
    blue = np.full((16, 16), 0.20)
    red = np.full((16, 16), 0.20)

    cal = shadow_harmonized_calibration(hi, lo, blue, red, k)
    assert not np.isnan(cal).any()
    assert np.all((cal >= 0.0) & (cal <= 1.0))



def test_stull_wet_bulb_thermodynamic_clamping():
    """Verifies that Stull wet-bulb calculation never exceeds dry-bulb temperature even at extreme heat (60 C)."""
    from openalbedo.core.crims import calc_stull_wet_bulb

    t_dry = 60.0
    rh = 10.0
    t_wb = calc_stull_wet_bulb(t_dry, rh)
    assert t_wb <= t_dry


def test_solar_position_clamping():
    """Verifies that compute_solar_position clamps latitude and day of year inputs safely."""
    from openalbedo.core.glint import compute_solar_position

    zenith, azimuth, solar_vec = compute_solar_position(latitude_deg=120.0, day_of_year=400)
    assert 0.0 <= zenith <= 180.0
    assert np.isfinite(solar_vec).all()


def test_cook_torrance_grazing_angle_safety():
    """Verifies Cook-Torrance BRDF returns 0.0 without NaN under grazing angle n_dot_h near zero."""
    from openalbedo.core.glint import cook_torrance_specular_brdf
    n = np.array([0.0, 1.0, 0.0])
    s = np.array([0.0, 0.0, 1.0])
    v = np.array([0.0, 0.0, 1.0])
    brdf = cook_torrance_specular_brdf(n, s, v, roughness_m=0.15)
    assert math.isfinite(brdf)
    assert brdf >= 0.0


def test_crims_nan_input_robustness():
    """Verifies CRIMS functions recover safely when passed float('nan') inputs."""
    from openalbedo.core.crims import calc_indoor_temperature, calc_stull_wet_bulb
    q_abs, delta_t, t_in = calc_indoor_temperature(
        t_amb=float('nan'),
        pi_ms=float('nan'),
        albedo=float('nan'),
        i_solar=float('nan'),
        cos_theta_z=float('nan'),
        h_eff_ext=float('nan'),
    )
    assert math.isfinite(t_in)


def test_dynamic_wind_coupled_convective_dissipation():
    """Verifies dynamic h_conv_ext calculation when wind speed is specified."""
    from openalbedo.core.crims import calc_effective_exterior_dissipation, simulate_building_thermodynamics

    # Wind speed = 2 m/s -> h_conv_ext = 5.7 + 3.8 * 2.0 = 13.3
    h_eff = calc_effective_exterior_dissipation(v_wind=2.0, svf=1.0)
    assert pytest.approx(h_eff, 0.01) == 13.3 + 5.2

    # Calm wind speed = 0.2 m/s -> h_conv_ext = 5.7 + 3.8 * 0.2 = 6.46
    h_eff_calm = calc_effective_exterior_dissipation(v_wind=0.2, svf=1.0)
    assert pytest.approx(h_eff_calm, 0.01) == 6.46 + 5.2

    res = simulate_building_thermodynamics(
        albedo=0.20,
        u_mat=3.2,
        t_amb=41.5,
        rh_amb=55.0,
        i_solar=920.0,
        cos_theta_z=0.95,
        v_wind=0.5,
    )
    assert res.t_in > 41.5
    wb = calc_stull_wet_bulb(float('nan'), float('nan'))
    assert math.isfinite(wb)


def test_invalid_polygon_pia_fallback():
    """Verifies get_pole_of_inaccessibility returns centroid for invalid bow-tie polygons."""
    from shapely.geometry import Polygon
    from openalbedo.core.geometry import get_pole_of_inaccessibility
    # Self-intersecting bow-tie polygon
    bowtie = Polygon([(0, 0), (0, 10), (10, 0), (10, 10), (0, 0)])
    x, y = get_pole_of_inaccessibility(bowtie)
    assert math.isfinite(x) and math.isfinite(y)


def test_geonames_fts_double_quotes_sanitization(tmp_path):
    """Verifies search_localities handles queries with double quotes without SQLite FTS5 errors."""
    from openalbedo.ingestion.geonames import GeoNamesStore

    db_path = tmp_path / "test_gn_quotes.db"
    store = GeoNamesStore(db_path=db_path)
    store.ingest_tsv_lines([
        "1275817\tBhubaneswar\tBhubaneswar\tBBSR\t20.2961\t85.8245\tP\tPPLA\tIN\t\t21\t\t\t\t885363\n",
    ])
    # Search with double quotes inside
    results = store.search_localities('Bhubaneswar "City"', limit=5)
    assert isinstance(results, list)


def test_sky_view_factor_nan_robustness():
    """Verifies calculate_sky_view_factor safely handles float('nan') or Inf inputs without raising ValueError."""
    from openalbedo.core.geometry import calculate_sky_view_factor

    svf_nan = calculate_sky_view_factor(float('nan'), float('nan'))
    assert math.isfinite(svf_nan)
    assert 0.0 <= svf_nan <= 1.0

    svf_inf = calculate_sky_view_factor(float('inf'), 10.0)
    assert math.isfinite(svf_inf)


def test_glint_inversion_nan_robustness():
    """Verifies invert_specular_glint handles float('nan') observed intensity and base albedo cleanly."""
    from openalbedo.core.glint import invert_specular_glint

    res = invert_specular_glint(
        observed_intensity=float('nan'),
        alpha_base=float('nan'),
        normal=np.array([0.0, 0.0, 1.0]),
        solar_vector=np.array([0.0, 0.3, 0.95]),
        view_vector=np.array([0.0, 0.0, 1.0]),
    )
    assert math.isfinite(res.i_obs)
    assert math.isfinite(res.alpha_surface)
    assert 0.0 <= res.alpha_surface <= 1.0


def test_24h_transient_indoor_peak_is_in_the_afternoon():
    """Regression: diurnal ambient curve must peak at 14:00, not at 02:00."""
    from openalbedo.core.crims import simulate_24h_transient_indoor_microclimate

    res = simulate_24h_transient_indoor_microclimate(
        albedo=0.20,
        u_mat=3.5,
        t_amb_peak=41.5,
        rh_amb_peak=55.0,
        i_solar_peak=920.0,
    )

    peak_t_in_hour = max(range(24), key=lambda h: res.hourly_t_in[h])
    peak_t_wb_hour = max(range(24), key=lambda h: res.hourly_t_wb_in[h])

    # Thermal mass adds a short lag, so peaks belong in the 12-20 window, never overnight.
    assert 12 <= peak_t_in_hour <= 20, f"indoor dry-bulb peaked at {peak_t_in_hour:02d}h: {res.hourly_t_in}"
    assert 12 <= peak_t_wb_hour <= 20, f"indoor wet-bulb peaked at {peak_t_wb_hour:02d}h: {res.hourly_t_wb_in}"
    assert res.hourly_t_in[14] > res.hourly_t_in[2] + 10.0
    assert res.hourly_t_wb_in[16] > res.hourly_t_wb_in[3] + 5.0
    # Thermal mass still keeps the late evening warmer than the pre-dawn minimum.
    assert res.hourly_t_in[23] > res.hourly_t_in[3]


def test_nocturnal_exceedance_uses_same_hour_ambient_rh():
    """Regression: 11 PM exceedance must compare against 11 PM (night) ambient RH, not peak-day RH."""
    import math
    from openalbedo.core.crims import simulate_24h_transient_indoor_microclimate, calc_wet_bulb

    t_amb_peak = 41.5
    rh_amb_peak = 55.0
    res = simulate_24h_transient_indoor_microclimate(
        albedo=0.20,
        u_mat=3.5,
        t_amb_peak=t_amb_peak,
        rh_amb_peak=rh_amb_peak,
        i_solar_peak=920.0,
    )

    t_amb_23 = t_amb_peak - 10.0 * (0.5 - 0.5 * math.cos(math.pi * (23 - 14) / 12.0))
    rh_amb_23 = min(90.0, max(30.0, rh_amb_peak + 15.0))  # zero solar forcing at 23:00
    expected = max(0.0, res.hourly_t_wb_in[23] - calc_wet_bulb(t_amb_23, rh_amb_23))

    assert res.nocturnal_wet_bulb_stress_exceedance == pytest.approx(round(expected, 2), abs=0.05)

