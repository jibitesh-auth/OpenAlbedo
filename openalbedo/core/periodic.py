"""The room model in closed form, for a heatwave that repeats day after day.

simulate() in heat_dose.py steps the four-node room (roof outer, roof inner, room air, room
mass) through the weather five minutes at a time. During a long heatwave the days repeat, the
room settles into the same daily cycle, and the network can be solved directly instead:

    C dT/dt + G T = f(t)          four nodes, C heat capacities, G conductances

With f(t) written as a sum of daily harmonics f_k e^{i w_k t} (w_k = 2 pi k / 24 h), each
harmonic is answered on its own, because the network is linear:

    T_k = (i w_k C + G)^-1 f_k

and the room as it feels (operative temperature) is op(t) = sum_k Re(w . T_k e^{i w_k t}).
This is the same idea as the admittance method engineers use for building heat loads. What
it gives us here:

1. The room is affine in the sunlight the roof keeps. With the longwave terms fixed,

       op(t) = P(t) + (1 - albedo) Q(t)

   P is the room with a perfectly white roof, Q is how many degrees each unit of absorbed
   sunlight adds at each moment. Both depend only on the weather and the roof build, not on
   the building, so a whole city (or the whole planet) needs one solve per roof type.

2. The hottest moment of a roof with albedo a is max_t [P(t) + (1 - a) Q(t)], the upper edge
   of a family of straight lines in a: convex and piecewise linear. A table over albedo,
   built once per roof type and weather, gives every building's peak by interpolation.

3. The cool-roof sensitivity S = -d(peak)/d(albedo) = Q(t*) at the hottest moment t*, in °C
   per unit of albedo. A coating that lifts albedo by da cools the room by about S * da.
   (Bare metal also changes emissivity when painted; that case is solved with its own
   matrices, not with S.)

The longwave coefficients are linearised around each node's daily mean, found by repeating
the solve two or three times. Checked against simulate() in tests/test_periodic.py.
"""
from __future__ import annotations

from typing import Dict, Sequence

import numpy as np

from openalbedo.core.heat_dose import (
    BUILDS, C_AIR, COATED_EMISSIVITY, DANGER_C, DEFAULT_BUILD, DOSE_FROM_C, G_GROUND, G_WALL_OUT,
    H_CEILING_AIR, H_CONV_OUT, H_MASS_AIR, Q_INTERNAL, ROOM_HEIGHT, SIGMA, STEP_S, _esat_np,
    _hourly_to_steps, indoor_vapour_rise_kpa, sky_temperature_k, wet_bulb_from_vapour,
)

DAY_S = 86_400.0
STEPS_PER_DAY = int(DAY_S / STEP_S)  # 288


def _day_steps(hourly24: Sequence[float]) -> np.ndarray:
    """24 hourly values (00:00 to 23:00) to 288 five-minute values, joined round midnight."""
    v = np.asarray(hourly24, dtype=np.float64)
    assert v.shape == (24,), "one day of 24 hourly values"
    hours = np.arange(25, dtype=np.float64)
    return np.interp(np.arange(STEPS_PER_DAY) * STEP_S / 3600.0, hours, np.append(v, v[0]))


def _network(build, eps_out: float, svf: float, t_roof: float, t_inner: float, t_mass: float, t_sky: float):
    """C (4,), G (4,4) and the operative weights w (4,) for one roof type."""
    c_half = build.c_roof / 2.0
    eps_ceiling = 1.0 / (1.0 / build.eps_under + 1.0 / 0.9 - 1.0)
    h_rad = 4.0 * eps_out * SIGMA * ((t_roof + t_sky) / 2.0 + 273.15) ** 3 * svf
    h_r = 4.0 * eps_ceiling * SIGMA * ((t_inner + t_mass) / 2.0 + 273.15) ** 3
    g_vent = 1200.0 * ROOM_HEIGHT * build.ach / 3600.0
    k, hc, hm = build.k_roof, H_CEILING_AIR, H_MASS_AIR
    G = np.array([
        [H_CONV_OUT + h_rad + k, -k, 0.0, 0.0],
        [-k, k + hc + h_r, -hc, -h_r],
        [0.0, -hc, hc + hm + g_vent, -hm],
        [0.0, -h_r, -hm, h_r + hm + G_GROUND + G_WALL_OUT],
    ])
    C = np.array([c_half, c_half, C_AIR, build.c_mass])
    eu = build.eps_under
    w = np.array([0.0, 0.1 * eu, 0.5, 0.5 * (0.8 + 0.2 * (1.0 - eu))])
    return C, G, w, h_rad, g_vent


def _solve(C, G, F):
    """Periodic response to forcing F (4, steps): one complex 4x4 solve per harmonic.
    The period is the length of F, so a whole recorded spell can be solved at once."""
    Fk = np.fft.rfft(F, axis=1)                      # (4, K)
    omega = 2.0 * np.pi * np.arange(Fk.shape[1]) / (F.shape[1] * STEP_S)
    A = G[None, :, :] + 1j * omega[:, None, None] * np.diag(C)[None, :, :]
    Tk = np.linalg.solve(A, Fk.T[:, :, None])[:, :, 0].T   # (4, K)
    return np.fft.irfft(Tk, n=F.shape[1], axis=1)


def periodic_room(day: Dict[str, Sequence[float]], material: str, svf: float = 1.0,
                  coated: bool = False, iterations: int = 3) -> Dict[str, np.ndarray]:
    """P(t) and Q(t) for one roof type through one repeating day.

    day: {"t", "rh", "ghi"}, 24 hourly values each. Returns P and Q (288 five-minute steps,
    starting at midnight) and the node temperatures used for the longwave linearisation."""
    build = BUILDS.get(material, DEFAULT_BUILD)
    eps = COATED_EMISSIVITY if coated else build.eps_out
    sv = float(np.clip(svf, 0.05, 1.0))
    ta, rh = _day_steps(day["t"]), _day_steps(day["rh"])
    ghi = np.maximum(0.0, _day_steps(day["ghi"]))
    ts = sky_temperature_k(ta, rh) - 273.15
    tg = float(np.mean(day["t"]))
    means = np.full(4, ta.mean())
    for _ in range(max(1, iterations)):
        C, G, w, h_rad, g_vent = _network(build, eps, sv, means[0], means[1], means[3], ts.mean())
        base = np.vstack([H_CONV_OUT * ta + h_rad * ts, np.zeros_like(ta),
                          g_vent * ta + Q_INTERNAL, G_GROUND * tg + G_WALL_OUT * ta])
        sun = np.vstack([ghi, np.zeros((3, ta.size))])
        T_base, T_sun = _solve(C, G, base), _solve(C, G, sun)
        # Re-linearise around a typical roof (albedo 0.3), then solve again.
        means = (T_base + 0.7 * T_sun).mean(axis=1)
    return {"P": w @ T_base, "Q": w @ T_sun, "roof_P": T_base[0], "roof_Q": T_sun[0]}


def peak_table(day, material: str, svf: float = 1.0, coated: bool = False,
               albedos: np.ndarray | None = None) -> Dict[str, np.ndarray]:
    """Hottest room temperature for every albedo on a grid: interpolate it for any building."""
    a = np.round(np.arange(0.02, 0.96, 0.01), 2) if albedos is None else np.asarray(albedos, dtype=np.float64)
    r = periodic_room(day, material, svf, coated)
    op = r["P"][None, :] + (1.0 - a)[:, None] * r["Q"][None, :]
    t_star = op.argmax(axis=1)
    return {"albedo": a, "t_peak": op.max(axis=1), "t_min": op.min(axis=1),
            "sensitivity": r["Q"][t_star], "peak_step": t_star}


def peaks(day, albedo: Sequence[float], material: Sequence[str], svf: Sequence[float] | None = None,
          coated: bool = False, svf_step: float = 0.1) -> np.ndarray:
    """Hottest room temperature for many buildings: one table per roof type and sky-view
    band, then interpolation. Cost grows with the number of roof types, not buildings."""
    alb = np.clip(np.asarray(albedo, dtype=np.float64), 0.02, 0.95)
    mats = np.asarray(material)
    sv = np.ones(alb.size) if svf is None else np.clip(np.asarray(svf, dtype=np.float64), 0.05, 1.0)
    band = np.round(sv / svf_step) * svf_step
    out = np.empty(alb.size)
    for m in np.unique(mats):
        for b in np.unique(band[mats == m]):
            sel = (mats == m) & (band == b)
            tab = peak_table(day, str(m), float(b), coated)
            out[sel] = np.interp(alb[sel], tab["albedo"], tab["t_peak"])
    return out


def _responses(ta, ts, ghi, tg, build, eps, sv, alb_ref, iterations=3):
    """Node temperatures with a white roof (base) and per unit of absorbed sunlight (sun),
    for any forcing series treated as one period."""
    means = np.full(4, ta.mean())
    for _ in range(max(1, iterations)):
        C, G, w, h_rad, g_vent = _network(build, eps, sv, means[0], means[1], means[3], ts.mean())
        base = np.vstack([H_CONV_OUT * ta + h_rad * ts, np.zeros_like(ta),
                          g_vent * ta + Q_INTERNAL, G_GROUND * tg + G_WALL_OUT * ta])
        sun = np.vstack([ghi, np.zeros((3, ta.size))])
        T_base, T_sun = _solve(C, G, base), _solve(C, G, sun)
        means = (T_base + (1.0 - alb_ref) * T_sun).mean(axis=1)
    return T_base, T_sun, w


def simulate_fast(weather, albedo, material, svf, coated: bool = False, spinup_hours: int = 48,
                  roof_at_hour: float | None = None, return_trace: bool = False, svf_step: float = 0.1,
                  albedo_step: float = 0.15):
    """Same inputs and outputs as heat_dose.simulate, from the closed form.

    The recorded spell is solved as one period; the spin-up hours absorb the join between its
    end and its start, as they absorb the starting guess in the stepped model. Buildings that
    share a roof type and sky-view band share one solve, and each building is then
    base + (1 - albedo) x sun: one multiply-add per building per time step."""
    ta = _hourly_to_steps(weather["t"])
    rh = _hourly_to_steps(weather["rh"])
    ghi = np.maximum(0.0, _hourly_to_steps(weather["ghi"]))
    ts = sky_temperature_k(ta, rh) - 273.15
    tg = float(np.mean(weather["t"]))
    alb = np.clip(np.asarray(albedo, dtype=np.float64), 0.02, 0.95)
    mats = np.asarray(list(material))
    sv = np.clip(np.asarray(svf, dtype=np.float64), 0.05, 1.0)
    band = np.round(sv / svf_step) * svf_step
    n = alb.size
    start = int(spinup_hours * 3600 / STEP_S)
    keep = ta.size - start
    air = np.empty((keep, n)); op = np.empty((keep, n)); roof = np.empty((ta.size, n))
    # The longwave terms are linearised per group, so a group also shares a roof brightness
    # band: a white roof runs 20 °C cooler than a dark one and radiates differently.
    aband = np.floor(alb / albedo_step)
    groups = {}
    for k, key in enumerate(zip(mats.tolist(), band.tolist(), aband.tolist())):
        groups.setdefault(key, []).append(k)
    for (m, b, _), idx in groups.items():
        sel = np.asarray(idx)
        build = BUILDS.get(str(m), DEFAULT_BUILD)
        eps = COATED_EMISSIVITY if coated else build.eps_out
        if True:
            T_base, T_sun, w = _responses(ta, ts, ghi, tg, build, eps, float(b), float(alb[sel].mean()), iterations=2)
            a = (1.0 - alb[sel])[None, :]
            air[:, sel] = T_base[2, start:, None] + a * T_sun[2, start:, None]
            op[:, sel] = (w @ T_base)[start:, None] + a * (w @ T_sun)[start:, None]
            roof[:, sel] = T_base[0, :, None] + a * T_sun[0, :, None]
    t_kept = ta[start:, None]
    roof_all, roof = roof, roof[start:]
    e_out = rh[start:, None] / 100.0 * _esat_np(t_kept)
    rise = indoor_vapour_rise_kpa([BUILDS.get(str(m), DEFAULT_BUILD).ach for m in mats])
    e_in = np.minimum(e_out + rise[None, :], _esat_np(air))
    rh_in = np.clip(100.0 * e_in / _esat_np(air), 1.0, 100.0)
    wb = wet_bulb_from_vapour(air, e_in)
    hours = STEP_S / 3600.0
    hour_of_day = (np.arange(start, ta.size) * hours) % 24
    night = (hour_of_day >= 22) | (hour_of_day < 6)
    peak_at = op.argmax(axis=0)
    cols = np.arange(n)
    out = {
        "t_roof_peak": roof.max(axis=0),
        "heat_to_air_peak": (H_CONV_OUT * (roof - t_kept)).max(axis=0),
        "t_peak": op.max(axis=0),
        "t_air_peak": air.max(axis=0),
        "rh_at_peak": rh_in[peak_at, cols],
        "wb_peak": wb.max(axis=0),
        "t_night_min": op[night].min(axis=0),
        "hours_wb28": (wb >= DOSE_FROM_C).sum(axis=0) * hours,
        "hours_wb32": (wb >= DANGER_C).sum(axis=0) * hours,
        "dose": np.clip(wb - DOSE_FROM_C, 0.0, None).sum(axis=0) * hours,
    }
    if roof_at_hour is not None:
        i = int(round(roof_at_hour * 3600 / STEP_S))
        if 0 <= i < ta.size:
            out["t_roof_at"] = roof_all[i]
    if return_trace:
        out["trace_op"] = op
        out["trace_air"] = air
    return out
