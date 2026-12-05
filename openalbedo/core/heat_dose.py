"""Heat dose: how hot each room gets, and for how long, through a real heatwave, day and night.

For every building we run the worst three-day spell on record for its place (from ERA5, see
ingestion/climate.py) through a small heat network, one square metre of top-floor room:

    sun ─► [roof outer] ─K─ [roof inner] ──h_c── [room air] ──ventilation── outdoor air
              │                 │                    │
              │                 └──h_r── [floor and walls] ──── ground, outdoor air
              └─ convection to the air, longwave to the sky (only the sky the roof sees)

Four nodes, solved implicitly every 5 minutes (stable for thin metal and thick concrete
alike), vectorised across all buildings.

Why four and not three. A hot ceiling warms a room mostly by radiating into the floor and
walls, which are heavy and soak it up; air convection from a hot ceiling is weak, because
hot air stays at the top. The earlier three-node network sent all of the ceiling's heat into
the room air and put tin-roofed rooms 25 °C above the outdoor air. Data loggers in 16 homes
in Ahmedabad (Vellingiri et al. 2020, doi:10.4103/ijoem.IJOEM_120_19) put them within about
a degree of it, and concrete-roofed rooms below it in the afternoon.

The room temperature reported is the operative temperature, the mean of the air and of the
surfaces around a person (ISO 7726): what the room feels like, and close to what a logger
hung on a wall reads. Indoor wet-bulb comes from the air temperature and the outdoor
moisture (no moisture from cooking or breathing is added yet, so it is a lower bound).

Outputs per building, for the three days after a two-day spin-up:
    peak roof surface temperature and peak heat given to the street air,
    peak room temperature and its wet-bulb, the coolest the room gets at night,
    hours at or above 28 °C and 32 °C indoor wet-bulb,
    and the dose: degree-hours of wet-bulb above 28 °C.

Most parameters are building-physics handbook values. Three were set against the Ahmedabad
loggers: air changes in sheet-roofed homes (14 an hour, through the gaps at the eaves),
in slab-roofed homes (4) and the floor's contact with the ground. That is one week and 16
homes, so it is a calibration, not a validation: our own loggers (RESEARCH_PROGRAMME.md,
project 6) are the test. See scripts/check_against_field_loggers.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence

import numpy as np

from openalbedo.cuda.accelerator import _esat_np, wet_bulb_np

SIGMA = 5.670374e-8
STEP_S = 300.0
H_CONV_OUT = 10.5        # W/m²K, roof to outdoor air at a light breeze
H_CEILING_AIR = 2.0      # W/m²K, hot ceiling to room air: heat flowing down, a fan stirring
H_MASS_AIR = 7.0         # W/m²K per m² floor: floor and walls (about 2.9 m² each) to room air
C_AIR = 30_000.0         # J/m²K per m² floor: air and furniture
G_GROUND = 2.0           # W/m²K, floor to the ground below (ground-floor home)
G_WALL_OUT = 2.0         # W/m²K per m² floor, walls through to the outdoor air
ROOM_HEIGHT = 3.0
Q_INTERNAL = 5.0         # W/m², people and appliances
# Water from breathing, sweat, cooking and washing: about 8 kg a day for four people in a
# 25 m² home (BS 5250 gives 7 to 12 kg for a family of four), so 0.32 kg per m² floor a day.
MOISTURE_KG_PER_M2_DAY = 0.32


def indoor_vapour_rise_kpa(ach) -> np.ndarray:
    """How much the moisture made indoors lifts the room's vapour pressure above outdoors,
    at steady state: production / (air density x room height x air changes)."""
    a = np.maximum(np.asarray(ach, dtype=np.float64), 0.3)
    dw = MOISTURE_KG_PER_M2_DAY / 86400.0 / (1.2 * ROOM_HEIGHT * a / 3600.0)   # kg water / kg air
    return dw * 101.325 / (0.622 + dw)
DOSE_FROM_C = 28.0
DANGER_C = 32.0


@dataclass(frozen=True)
class RoofBuild:
    c_roof: float        # J/m²K, whole roof layer (split between two nodes)
    k_roof: float        # W/m²K, conductance between the outer and inner half
    eps_out: float       # outer surface emissivity, bare
    eps_under: float     # underside emissivity: galvanised sheet radiates poorly into the room
    ach: float           # air changes an hour
    c_mass: float        # J/m²K per m² floor: floor slab and inner half of the walls


# Keyed by the material names the roof classifier returns.
BUILDS: Dict[str, RoofBuild] = {
    # 0.6 mm galvanised steel on masonry walls, gaps at the eaves.
    "Corrugated Industrial Metal": RoofBuild(2_260.0, 500.0, 0.35, 0.28, 14.0, 450_000.0),
    # 120 mm reinforced concrete slab on masonry walls.
    "Reinforced Concrete Slab": RoofBuild(248_000.0, 23.0, 0.90, 0.90, 4.0, 450_000.0),
    # 15 mm clay tile on rafters, no ceiling, airy.
    "Clay / Terracotta Tile": RoofBuild(24_000.0, 130.0, 0.90, 0.90, 10.0, 450_000.0),
    # Fibre-cement (asbestos) sheet: what most Indian sheet roofs that are not tin are.
    "Fibre Cement Sheet": RoofBuild(14_000.0, 60.0, 0.90, 0.90, 14.0, 450_000.0),
    "High-Albedo / Cool Membrane": RoofBuild(248_000.0, 23.0, 0.90, 0.90, 4.0, 450_000.0),
}
DEFAULT_BUILD = BUILDS["Reinforced Concrete Slab"]
COATED_EMISSIVITY = 0.90


def sky_temperature_k(t_air_c: np.ndarray, rh: np.ndarray) -> np.ndarray:
    """Clear-sky effective sky temperature from dew point (Berdahl and Martin, 1984)."""
    e = np.clip(rh, 1.0, 100.0) / 100.0 * _esat_np(t_air_c)        # kPa
    td = 237.3 * np.log(e / 0.61078) / (17.27 - np.log(e / 0.61078))  # dew point, °C
    eps_sky = 0.711 + 0.56 * (td / 100.0) + 0.73 * (td / 100.0) ** 2
    return (t_air_c + 273.15) * np.clip(eps_sky, 0.5, 1.0) ** 0.25


_WB_T = np.arange(-5.0, 75.0001, 0.1)       # air, °C
_WB_E = np.arange(0.0, 9.0001, 0.01)        # vapour pressure, kPa
_wb_table: np.ndarray | None = None
_WB_FILE = Path(__file__).resolve().parents[2] / "data" / "cache" / "wet_bulb_table_v1.npy"


def _load_wb_table() -> np.ndarray:
    """Built once (a few seconds) and kept on disk."""
    try:
        t = np.load(_WB_FILE)
        if t.shape == (_WB_T.size, _WB_E.size):
            return t
    except (OSError, ValueError):
        pass
    T, E = np.meshgrid(_WB_T, _WB_E, indexing="ij")
    table = wet_bulb_np(T, np.clip(100.0 * E / _esat_np(T), 0.0, 100.0))
    try:
        _WB_FILE.parent.mkdir(parents=True, exist_ok=True)
        np.save(_WB_FILE, table)
    except OSError:
        pass
    return table


def wet_bulb_from_vapour(t_c: np.ndarray, e_kpa: np.ndarray) -> np.ndarray:
    """Exact psychrometric wet-bulb, read from a table built once (bilinear, error under
    0.01 °C). The iterative solve, run for every building at every five minutes, was most of
    the time an analysis took."""
    global _wb_table
    if _wb_table is None:
        _wb_table = _load_wb_table()
    t = np.clip(np.asarray(t_c, dtype=np.float64), _WB_T[0], _WB_T[-1] - 1e-9)
    e = np.clip(np.asarray(e_kpa, dtype=np.float64), 0.0, np.minimum(_esat_np(t), _WB_E[-1] - 1e-9))
    fi = (t - _WB_T[0]) / 0.1
    fj = e / 0.01
    i = np.minimum(fi.astype(np.int64), _WB_T.size - 2)
    j = np.minimum(fj.astype(np.int64), _WB_E.size - 2)
    di, dj = fi - i, fj - j
    tb = _wb_table
    out = ((1 - di) * (1 - dj) * tb[i, j] + di * (1 - dj) * tb[i + 1, j]
           + (1 - di) * dj * tb[i, j + 1] + di * dj * tb[i + 1, j + 1])
    # Outside the table (dew points above 44 °C, never seen on Earth): solve exactly.
    t_raw, e_raw = np.broadcast_arrays(np.asarray(t_c, dtype=np.float64), np.asarray(e_kpa, dtype=np.float64))
    far = (e_raw >= _WB_E[-1]) | (t_raw < _WB_T[0]) | (t_raw >= _WB_T[-1])
    if far.any():
        out = np.array(out, copy=True)
        out[far] = wet_bulb_np(t_raw[far], np.clip(100.0 * e_raw[far] / _esat_np(t_raw[far]), 0.0, 100.0))
    return out


def _hourly_to_steps(values: Sequence[float]) -> np.ndarray:
    v = np.asarray(values, dtype=np.float64)
    hours = np.arange(len(v), dtype=np.float64)
    steps = np.arange(0.0, len(v) - 1, STEP_S / 3600.0)
    return np.interp(steps, hours, v)


def simulate(
    weather: Dict[str, List[float]],
    albedo: Sequence[float],
    material: Sequence[str],
    svf: Sequence[float],
    coated: bool = False,
    spinup_hours: int = 48,
    roof_at_hour: float | None = None,
    return_trace: bool = False,
) -> Dict[str, np.ndarray]:
    """Run the heat network for N buildings through hourly weather (t, rh, ghi lists).

    roof_at_hour: hours since the first weather row; if given, the outer roof temperature at
    that moment is returned as "t_roof_at" (used to compare with a satellite pass)."""
    t_air = _hourly_to_steps(weather["t"])
    rh = _hourly_to_steps(weather["rh"])
    ghi = np.maximum(0.0, _hourly_to_steps(weather["ghi"]))
    t_sky = sky_temperature_k(t_air, rh) - 273.15
    t_ground = float(np.mean(weather["t"]))

    alb = np.clip(np.asarray(albedo, dtype=np.float64), 0.02, 0.95)
    sv = np.clip(np.asarray(svf, dtype=np.float64), 0.05, 1.0)
    builds = [BUILDS.get(m, DEFAULT_BUILD) for m in material]
    c1 = np.array([b.c_roof / 2 for b in builds])
    c2 = c1.copy()
    k12 = np.array([b.k_roof for b in builds])
    eps = np.full(len(builds), COATED_EMISSIVITY) if coated else np.array([b.eps_out for b in builds])
    eps_u = np.array([b.eps_under for b in builds])
    eps_ceiling = 1.0 / (1.0 / eps_u + 1.0 / 0.9 - 1.0)        # ceiling to floor and walls
    g_vent = np.array([1200.0 * ROOM_HEIGHT * b.ach / 3600.0 for b in builds])
    c4 = np.array([b.c_mass for b in builds])
    hc, hm = H_CEILING_AIR, H_MASS_AIR

    n = len(alb)
    t1 = np.full(n, t_air[0]); t2 = t1.copy(); t3 = t1.copy(); t4 = t1.copy()
    dt = STEP_S
    start = int(spinup_hours * 3600 / dt)
    keep = len(t_air) - start
    air = np.empty((keep, n))
    op = np.empty((keep, n))
    sample_step = None if roof_at_hour is None else int(round(roof_at_hour * 3600 / dt))
    roof_at = None
    roof_peak = np.full(n, -np.inf)
    air_peak = np.zeros(n)

    for s in range(len(t_air)):
        ta, ts = t_air[s], t_sky[s]
        # Longwave terms, linearised about the current temperatures.
        h_rad = 4.0 * eps * SIGMA * ((t1 + 273.15 + ts + 273.15) / 2.0) ** 3 * sv
        h_r = 4.0 * eps_ceiling * SIGMA * ((t2 + t4) / 2.0 + 273.15) ** 3
        solar = (1.0 - alb) * ghi[s]
        # Backward Euler. Unknowns [outer, inner, air, mass]:
        #   row1 [a1, -k, 0, 0]  row2 [-k, a2, -hc, -h_r]  row3 [0, -hc, a3, -hm]  row4 [0, -h_r, -hm, a4]
        a1 = c1 / dt + H_CONV_OUT + h_rad + k12
        b1 = c1 / dt * t1 + solar + H_CONV_OUT * ta + h_rad * ts
        a2 = c2 / dt + k12 + hc + h_r
        b2 = c2 / dt * t2
        a3 = C_AIR / dt + hc + hm + g_vent
        b3 = C_AIR / dt * t3 + g_vent * ta + Q_INTERNAL
        a4 = c4 / dt + h_r + hm + G_GROUND + G_WALL_OUT
        b4 = c4 / dt * t4 + G_GROUND * t_ground + G_WALL_OUT * ta
        # Eliminate the outer node, then the mass node, leaving a 2x2 in [inner, air].
        a2p = a2 - k12 * k12 / a1
        b2p = b2 + k12 * b1 / a1
        # mass: t4 = (b4 + h_r t2 + hm t3) / a4
        m22 = a2p - h_r * h_r / a4
        m23 = -hc - h_r * hm / a4
        r2 = b2p + h_r * b4 / a4
        m33 = a3 - hm * hm / a4
        r3 = b3 + hm * b4 / a4
        det = m22 * m33 - m23 * m23
        t2 = (r2 * m33 - m23 * r3) / det
        t3 = (m22 * r3 - m23 * r2) / det
        t4 = (b4 + h_r * t2 + hm * t3) / a4
        t1 = (b1 + k12 * t2) / a1
        if s >= start:
            air[s - start] = t3
            # Mean radiant: floor and walls, plus the ceiling as the person sees it (a fifth of
            # the view; a low-emissivity sheet mostly reflects the room back).
            ceiling_seen = eps_u * t2 + (1.0 - eps_u) * t4
            op[s - start] = 0.5 * t3 + 0.5 * (0.8 * t4 + 0.2 * ceiling_seen)
            roof_peak = np.maximum(roof_peak, t1)
            air_peak = np.maximum(air_peak, H_CONV_OUT * (t1 - ta))
        if s == sample_step:
            roof_at = t1.copy()

    rh_kept = rh[start:, None]
    t_kept = t_air[start:, None]
    e_out = rh_kept / 100.0 * _esat_np(t_kept)
    e_in = np.minimum(e_out + indoor_vapour_rise_kpa([b.ach for b in builds])[None, :], _esat_np(air))
    rh_in = np.clip(100.0 * e_in / _esat_np(air), 1.0, 100.0)
    wb = wet_bulb_from_vapour(air, e_in)
    hours = dt / 3600.0

    # Night = the hours when the outdoor air is coolest: 22:00 to 06:00 local.
    hour_of_day = (np.arange(start, len(t_air)) * hours) % 24
    night = (hour_of_day >= 22) | (hour_of_day < 6)
    peak_at = op.argmax(axis=0)
    cols = np.arange(n)
    out = {
        "t_roof_peak": roof_peak,
        "heat_to_air_peak": air_peak,           # W/m² of roof, convective, at its highest
        "t_peak": op.max(axis=0),               # operative: what the room feels like
        "t_air_peak": air.max(axis=0),
        "rh_at_peak": rh_in[peak_at, cols],
        "wb_peak": wb.max(axis=0),
        "t_night_min": op[night].min(axis=0),
        "hours_wb28": (wb >= DOSE_FROM_C).sum(axis=0) * hours,
        "hours_wb32": (wb >= DANGER_C).sum(axis=0) * hours,
        "dose": np.clip(wb - DOSE_FROM_C, 0.0, None).sum(axis=0) * hours,
    }
    if roof_at is not None:
        out["t_roof_at"] = roof_at
    if return_trace:
        out["trace_op"] = op
        out["trace_air"] = air
    return out


def operative_trace(weather, albedo, material, svf, coated: bool = False) -> np.ndarray:
    """Room operative temperature every 5 minutes after the spin-up, shape (steps, buildings)."""
    return simulate(weather, albedo, material, svf, coated=coated, return_trace=True)["trace_op"]


def design_spell(t_max: float, rh_at_max: float, ghi_max: float = 900.0, days: int = 5) -> Dict[str, List[float]]:
    """A heatwave built from one afternoon, for when no weather record is available or the
    user typed their own values. Days repeat; the daily range shrinks as the air gets humid
    (about 11 °C in dry heat, 7 °C in humid heat), and the dew point holds through the day."""
    import math

    swing = 11.0 - 4.0 * min(1.0, max(0.0, (rh_at_max - 20.0) / 50.0))
    t_min = t_max - swing
    e = rh_at_max / 100.0 * float(_esat_np(np.array([t_max]))[0])
    t, h, g = [], [], []
    for k in range(24 * days + 1):
        hr = k % 24
        # Coolest at 6 am, warmest at 3 pm: nine hours up, fifteen down.
        if 6 <= hr <= 15:
            frac = 0.5 - 0.5 * math.cos(math.pi * (hr - 6) / 9.0)
        else:
            frac = 0.5 + 0.5 * math.cos(math.pi * ((hr - 15) % 24) / 15.0)
        tt = t_min + swing * frac
        t.append(tt)
        h.append(float(np.clip(100.0 * e / float(_esat_np(np.array([tt]))[0]), 5.0, 100.0)))
        g.append(ghi_max * max(0.0, math.sin(math.pi * (hr - 6) / 12.0)))
    return {"t": t, "rh": h, "ghi": g, "spinup_hours": 48}


def shift_spell(spell: Dict[str, List[float]], t_max: float, rh_at_max: float) -> Dict[str, List[float]]:
    """The recorded spell moved so its hottest hour matches the afternoon the user chose,
    keeping its shape: its own nights, clouds and humid days."""
    t = np.asarray(spell["t"], dtype=np.float64)
    rh = np.asarray(spell["rh"], dtype=np.float64)
    spin = int(spell.get("spinup_hours", 48))
    i = spin + int(np.argmax(t[spin:])) if len(t) > spin else int(np.argmax(t))
    dt = t_max - t[i]
    # Keep the vapour pressure pattern, scaled so the hottest hour has the chosen humidity.
    e = rh / 100.0 * _esat_np(t)
    e_target = rh_at_max / 100.0 * float(_esat_np(np.array([t_max]))[0])
    e = e * (e_target / max(1e-6, e[i]))
    t2 = t + dt
    rh2 = np.clip(100.0 * e / _esat_np(t2), 5.0, 100.0)
    return {**spell, "t": t2.tolist(), "rh": rh2.tolist()}
