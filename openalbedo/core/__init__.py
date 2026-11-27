"""
Core mathematical, physical, and thermodynamic engines for OpenAlbedo.
"""

from .crims import (
    calc_assembly_conductance,
    calc_envelope_loss,
    calc_ventilation_conductance,
    calc_mishra_singh_number,
    calc_indoor_temperature,
    calc_saturation_vapor_pressure,
    calc_indoor_relative_humidity,
    calc_stull_wet_bulb,
    simulate_building_thermodynamics,
)
from .radiometry import (
    inverse_srgb_linearization,
    rgb_to_relative_luminance,
    bonafoni_sekertekin_albedo,
    care_exponential_weights,
    detect_rayleigh_shadows,
    circular_averaging_kernel,
    convolutional_calibration,
    shadow_harmonized_calibration,
)
from .glint import (
    cook_torrance_specular_brdf,
    invert_specular_glint,
    calculate_half_vector,
    compute_solar_position,
    calc_albedo_cooling_effectiveness,
)
from .geometry import (
    erode_building_core,
    get_pole_of_inaccessibility,
    calculate_sky_view_factor,
    evaluate_canyon_intervention_safety,
    lambertian_tilt_correction,
    is_wgs84_polygon,
    compute_polygon_area_m2,
)

__all__ = [
    "calc_assembly_conductance",
    "calc_envelope_loss",
    "calc_ventilation_conductance",
    "calc_mishra_singh_number",
    "calc_indoor_temperature",
    "calc_saturation_vapor_pressure",
    "calc_indoor_relative_humidity",
    "calc_stull_wet_bulb",
    "simulate_building_thermodynamics",
    "inverse_srgb_linearization",
    "rgb_to_relative_luminance",
    "bonafoni_sekertekin_albedo",
    "care_exponential_weights",
    "detect_rayleigh_shadows",
    "circular_averaging_kernel",
    "convolutional_calibration",
    "shadow_harmonized_calibration",
    "cook_torrance_specular_brdf",
    "invert_specular_glint",
    "calculate_half_vector",
    "compute_solar_position",
    "calc_albedo_cooling_effectiveness",
    "erode_building_core",
    "get_pole_of_inaccessibility",
    "calculate_sky_view_factor",
    "evaluate_canyon_intervention_safety",
    "lambertian_tilt_correction",
    "is_wgs84_polygon",
    "compute_polygon_area_m2",
]
