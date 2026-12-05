"""Outside the roof: how hot the roof surface gets and how much heat it gives to the street air.

Same sol-air balance the indoor model uses (see crims.calc_indoor_temperature):

    q_abs     = (1 - albedo) * I * cos(theta_z)          absorbed sunlight, W/m2
    T_surface = T_air + q_abs / h_eff                     h_eff = h_conv + SVF * h_rad
    H_air     = h_conv * (T_surface - T_air)              heat convected into outdoor air, W/m2

The radiative part (SVF * h_rad) goes mostly to the sky; the convective part warms the air people
breathe in the street. Conduction into the building is small next to these and left out here, so
T_surface is a slight overestimate for poorly insulated roofs.
"""
from __future__ import annotations

from typing import NamedTuple

from openalbedo.core.crims import calc_effective_exterior_dissipation
from openalbedo.core.numeric import finite_float


class RoofOutdoor(NamedTuple):
    t_surface: float      # roof surface temperature, C
    heat_to_air: float    # heat convected into outdoor air, W/m2


def roof_outdoor_heat(
    albedo: float,
    i_solar: float,
    cos_theta_z: float,
    t_amb: float,
    svf: float = 1.0,
    h_conv_ext: float = 10.5,
    h_rad_ext: float = 5.2,
) -> RoofOutdoor:
    a = max(0.0, min(1.0, finite_float(albedo, 0.2)))
    i = max(0.0, finite_float(i_solar, 920.0))
    cos_z = max(0.0, min(1.0, finite_float(cos_theta_z, 0.95)))
    t_air = finite_float(t_amb, 41.5)
    h_conv = max(0.5, finite_float(h_conv_ext, 10.5))
    h_eff = calc_effective_exterior_dissipation(h_conv, h_rad_ext, svf)

    q_abs = (1.0 - a) * i * cos_z
    rise = q_abs / h_eff
    return RoofOutdoor(t_surface=t_air + rise, heat_to_air=h_conv * rise)
