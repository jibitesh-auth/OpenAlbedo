"""Local hot-afternoon conditions for any place, from five years of ERA5 reanalysis.

A roof in Bhubaneswar and a roof in London should not be judged on the same 41.5 C day.
For a point we fetch 2021-2025 hourly weather from the free Open-Meteo archive (ERA5) and
build two "design afternoons" from the 2 pm readings, the way building engineers pick cooling
design conditions (ASHRAE's 2% design days):

  hottest  the top 2% of afternoons by air temperature, with their typical humidity and sun
  humid    the top 2% by wet-bulb temperature: the humid heat that the body cannot shed

It also keeps the worst three-day spell (highest mean daily wet-bulb), hour by hour, with the
two days before it, for the day-and-night heat dose model in core/heat_dose.py.
"""
from __future__ import annotations

import math
import statistics
import json
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from openalbedo.core.crims import calc_stull_wet_bulb
from openalbedo.core.glint import compute_solar_position

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
YEARS = (2021, 2025)
PERCENTILE = 0.98
DANGER_WET_BULB_C = 28.0   # outdoor afternoon wet-bulb at which heavy work becomes unsafe

_CACHE: Dict[tuple, Dict[str, Any]] = {}
_LOCK = threading.Lock()


def _percentile(values: List[float], q: float) -> float:
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def design_afternoon(hourly: Dict[str, List[Any]], lat: float) -> Optional[Dict[str, Any]]:
    """Reduce hourly local-time ERA5 rows to the two design afternoons."""
    times = hourly.get("time") or []
    temp = hourly.get("temperature_2m") or []
    rh = hourly.get("relative_humidity_2m") or []
    sw = hourly.get("shortwave_radiation") or []

    days: Dict[str, Dict[str, float]] = {}
    for i, t in enumerate(times):
        day, hour = t[:10], int(t[11:13])
        d = days.setdefault(day, {"sw": 0.0, "sw_sum": 0.0})
        if i < len(sw) and sw[i] is not None:
            d["sw"] = max(d["sw"], float(sw[i]))
            d["sw_sum"] += float(sw[i])
        if hour == 14 and i < len(temp) and i < len(rh) and temp[i] is not None and rh[i] is not None:
            d["t"], d["rh"] = float(temp[i]), float(rh[i])

    rows = [(k, v) for k, v in days.items() if "t" in v]
    if len(rows) < 300:
        return None
    for _, v in rows:
        v["wb"] = calc_stull_wet_bulb(v["t"], v["rh"])
    years = len(rows) / 365.25
    return {
        "hottest": _scenario(rows, "t", lat),
        "humid": _scenario(rows, "wb", lat),
        "hot_days_per_year": round(sum(1 for _, v in rows if v["t"] >= 35.0) / years, 1),
        "danger_days_per_year": round(sum(1 for _, v in rows if v["wb"] >= DANGER_WET_BULB_C) / years, 1),
        # Days warm enough that an air-conditioned home runs it (2 pm at or above 30 °C), and
        # their mean sunshine: what a cooler roof saves on electricity over a year.
        "cooling_days_per_year": round(sum(1 for _, v in rows if v["t"] >= 30.0) / years, 1),
        "cooling_days_mean_ghi": round(statistics.fmean([v["sw_sum"] / 24.0 for _, v in rows if v["t"] >= 30.0] or [0.0]), 1),
        "basis": f"Hottest 2% of afternoons, {YEARS[0]}-{YEARS[1]}, ERA5 reanalysis via Open-Meteo",
        "spell": worst_spell(hourly),
    }


SPELL_DAYS = 3
SPINUP_DAYS = 2


def worst_spell(hourly: Dict[str, List[Any]]) -> Optional[Dict[str, Any]]:
    """The three consecutive days with the highest mean daily-peak wet-bulb, hour by hour,
    starting at local midnight two days earlier (the dose model's spin-up)."""
    times = hourly.get("time") or []
    temp = hourly.get("temperature_2m") or []
    rh = hourly.get("relative_humidity_2m") or []
    sw = hourly.get("shortwave_radiation") or []
    n = min(len(times), len(temp), len(rh), len(sw))
    if n < 24 * 10:
        return None

    # Index of each local midnight, and each day's peak wet-bulb.
    midnights = [i for i in range(n) if times[i][11:13] == "00"]
    peaks = []
    for a, b in zip(midnights, midnights[1:]):
        wbs = [calc_stull_wet_bulb(float(temp[i]), float(rh[i])) for i in range(a, b)
               if temp[i] is not None and rh[i] is not None]
        peaks.append(max(wbs) if len(wbs) >= 20 else None)

    best, best_k = None, None
    for k in range(SPINUP_DAYS, len(peaks) - SPELL_DAYS):
        window = peaks[k:k + SPELL_DAYS]
        if None in window:
            continue
        score = sum(window) / SPELL_DAYS
        if best is None or score > best:
            best, best_k = score, k
    if best_k is None:
        return None

    a = midnights[best_k - SPINUP_DAYS]
    b = a + 24 * (SPINUP_DAYS + SPELL_DAYS) + 1
    if b > n:
        return None
    rows = range(a, b)
    if any(temp[i] is None or rh[i] is None for i in rows):
        return None
    return {
        "start": times[midnights[best_k]][:10],
        "days": SPELL_DAYS,
        "spinup_hours": 24 * SPINUP_DAYS,
        "mean_peak_wet_bulb": round(best, 1),
        "t": [float(temp[i]) for i in rows],
        "rh": [float(rh[i]) for i in rows],
        "ghi": [float(sw[i] or 0.0) for i in rows],
    }


def _scenario(rows: List[tuple], by: str, lat: float) -> Dict[str, Any]:
    """Design afternoon ranked by dry-bulb ('t', the hottest) or wet-bulb ('wb', the most dangerous)."""
    cut = _percentile([v[by] for _, v in rows], PERCENTILE)
    hot = [(k, v) for k, v in rows if v[by] >= cut]
    t = statistics.median(v["t"] for _, v in hot)
    rh = statistics.median(v["rh"] for _, v in hot)
    ghi = statistics.median(v["sw"] for _, v in hot)

    # Season of these days as a circular mean of day-of-year, for the sun angle.
    ang = [2 * math.pi * date.fromisoformat(k).timetuple().tm_yday / 365.25 for k, _ in hot]
    mean = math.atan2(sum(map(math.sin, ang)), sum(map(math.cos, ang)))
    doy = int(round((mean % (2 * math.pi)) * 365.25 / (2 * math.pi))) or 1
    zenith, _, _ = compute_solar_position(latitude_deg=lat, day_of_year=doy, solar_hour=12.5)
    cos_z = max(0.15, math.cos(math.radians(zenith)))
    # The heat model applies cos(zenith) itself, so pass the sun's strength before that factor.
    i_solar = max(100.0, min(1400.0, ghi / cos_z)) if ghi > 0 else 920.0
    return {"t_amb": round(t, 1), "rh_amb": int(round(rh)), "i_solar": int(round(i_solar)),
            "day_of_year": doy, "wet_bulb": round(calc_stull_wet_bulb(t, rh), 1)}


_DISK = Path(__file__).resolve().parents[2] / "data" / "cache" / "climate"
_IN_FLIGHT: Dict[Tuple[float, float], threading.Event] = {}


def local_design_afternoon(lat: float, lon: float, timeout: float = 20.0) -> Optional[Dict[str, Any]]:
    """Cached per quarter degree (about 25 km), which is ERA5's own resolution: in memory,
    and on disk for 30 days. Two callers asking for the same cell share one download."""
    key = (round(lat * 4) / 4, round(lon * 4) / 4)
    disk = _DISK / f"v2_{key[0]:.2f}_{key[1]:.2f}.json"
    while True:
        with _LOCK:
            if key in _CACHE:
                return _CACHE[key]
            waiting = _IN_FLIGHT.get(key)
            if waiting is None:
                _IN_FLIGHT[key] = threading.Event()
                break
        if not waiting.wait(timeout):
            return None  # the other download is still going; the caller falls back
    try:
        result = None
        try:
            if disk.exists() and time.time() - disk.stat().st_mtime < 30 * 86400:
                result = json.loads(disk.read_text(encoding="utf-8"))
        except Exception:
            result = None
        if result is None:
            r = requests.get(ARCHIVE_URL, timeout=timeout, params={
                "latitude": key[0], "longitude": key[1],
                "start_date": f"{YEARS[0]}-01-01", "end_date": f"{YEARS[1]}-12-31",
                "hourly": "temperature_2m,relative_humidity_2m,shortwave_radiation", "timezone": "auto",
            })
            r.raise_for_status()
            result = design_afternoon(r.json().get("hourly") or {}, key[0])
            if result is not None:
                try:
                    _DISK.mkdir(parents=True, exist_ok=True)
                    disk.write_text(json.dumps(result), encoding="utf-8")
                except (OSError, TypeError):
                    pass
        if result is not None:
            with _LOCK:
                if len(_CACHE) > 2000:
                    _CACHE.pop(next(iter(_CACHE)))
                _CACHE[key] = result
        return result
    finally:
        with _LOCK:
            ev = _IN_FLIGHT.pop(key, None)
        if ev is not None:
            ev.set()
