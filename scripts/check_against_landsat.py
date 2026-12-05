"""Check modelled roof temperatures against Landsat surface temperature.

For a small area and a date range, this finds clear Landsat 8/9 passes (Collection 2 Level-2
surface temperature, free on Microsoft Planetary Computer), runs the OpenAlbedo model for the
same buildings with the weather of that hour (ERA5 via Open-Meteo) at the time of the pass,
and compares the two pixel by pixel.

Landsat's thermal band is 100 m, delivered on a 30 m grid, so both sides are averaged to
90 m blocks. Each block's modelled temperature mixes roofs (by their share of the block)
with ground, whose temperature is taken from the satellite's own roof-free blocks nearby.
Blocks that are at least 25% roof are scored one by one. Across all blocks, a straight-line
fit of observed temperature against roof share (observed = ground + share x (roof - ground))
also gives the satellite's own average roof temperature, which is compared with the model's.

    python scripts/check_against_landsat.py --lon 85.8338 --lat 20.2382 --start 2024-03-15 --end 2024-06-15

The model runs in this process (the app without a server), with the full 2,000-building limit.

Writes data/validation/landsat_<lon>_<lat>_<date>.json and prints the scores.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.features import rasterize
from rasterio.warp import transform_bounds, transform_geom
from rasterio.windows import from_bounds

from openalbedo.core.glint import compute_solar_position

ROOT = Path(__file__).resolve().parents[1]
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"   # GET form; the POST form resets on some networks
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/landsat-c2-l2"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
ST_SCALE, ST_OFFSET = 0.00341802, 149.0      # Collection 2 surface temperature, kelvin
BLOCK = 3                                     # 3 x 30 m = 90 m, close to the 100 m sensor
MIN_ROOF_SHARE = 0.25
SUPERSAMPLE = 5


def _get(url, params=None, timeout=60, tries=3):
    for k in range(tries):
        try:
            r = requests.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.RequestException:
            if k == tries - 1:
                raise


def find_passes(bbox, start, end, max_cloud):
    r = _get(STAC, params={"collections": "landsat-c2-l2", "bbox": ",".join(map(str, bbox)),
                           "datetime": f"{start}/{end}", "limit": 100})
    items = [it for it in r.json().get("features", [])
             if it["properties"].get("platform") in ("landsat-8", "landsat-9")
             and it["properties"].get("eo:cloud_cover", 100) < max_cloud]
    return sorted(items, key=lambda it: it["properties"].get("eo:cloud_cover", 100))


def read_surface_temperature(item, bbox):
    token = _get(TOKEN, timeout=30).json()["token"]
    href = item["assets"]["lwir11"]["href"] + "?" + token
    with rasterio.open(href) as src:
        b = transform_bounds("EPSG:4326", src.crs, *bbox)
        win = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
        dn = src.read(1, window=win).astype("float64")
        transform = src.window_transform(win)
        crs = src.crs
    st = np.where(dn > 0, dn * ST_SCALE + ST_OFFSET - 273.15, np.nan)
    return st, transform, crs


def weather_at(lat, lon, when_utc):
    day = when_utc.strftime("%Y-%m-%d")
    r = _get(ARCHIVE, timeout=30, params={
        "latitude": lat, "longitude": lon, "start_date": day, "end_date": day,
        "hourly": "temperature_2m,relative_humidity_2m,shortwave_radiation", "timezone": "GMT",
    })
    h = r.json()["hourly"]
    # Open-Meteo radiation is the mean of the hour ending at the time stamp.
    k = min(23, when_utc.hour + (1 if when_utc.minute >= 30 else 0))
    return float(h["temperature_2m"][k]), float(h["relative_humidity_2m"][k]), float(h["shortwave_radiation"][k] or 0.0)


_CLIENT = None


def _model_client():
    """The app in-process, with the signed-in building limit, so every roof in the area counts."""
    global _CLIENT
    if _CLIENT is None:
        from fastapi.testclient import TestClient
        import importlib
        app_module = importlib.import_module("openalbedo.api.app")
        app_module.ANON_MAX_BUILDINGS = 2000
        # Keep the steady afternoon roof values in t_roof_base, so the two models can be compared.
        app_module._add_heat_dose = lambda *args, **kwargs: None
        # In-process, as our own website would call it (the model is not a public API).
        _CLIENT = TestClient(app_module.app, headers={"Sec-Fetch-Site": "same-origin"})
    return _CLIENT


def modelled_roofs(bbox, t_amb, rh, ghi, doy, solar_hour, lat):
    zen, _, _ = compute_solar_position(latitude_deg=lat, day_of_year=doy, solar_hour=solar_hour)
    cos_z = max(0.15, math.cos(math.radians(zen)))
    body = {
        "min_lon": bbox[0], "min_lat": bbox[1], "max_lon": bbox[2], "max_lat": bbox[3],
        "t_amb": t_amb, "rh_amb": rh, "i_solar": max(100.0, min(1400.0, ghi / cos_z)),
        "day_of_year": doy, "solar_hour": solar_hour, "max_buildings": 2000, "use_live_sentinel2": True,
    }
    r = _model_client().post("/api/v1/explore/area", json=body)
    r.raise_for_status()
    return r.json()["features"]


def blocks(a, fn=np.nanmean):
    h, w = (a.shape[0] // BLOCK) * BLOCK, (a.shape[1] // BLOCK) * BLOCK
    a = a[:h, :w].reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK)
    return fn(fn(a, axis=3), axis=1)


def dynamic_roofs(features, lat, lon, when_utc):
    """Outer roof temperature at the pass from the day-and-night model (core/heat_dose.py),
    driven by the three days of real weather before it."""
    from datetime import timedelta
    from openalbedo.core import heat_dose
    first = (when_utc - timedelta(days=3)).strftime("%Y-%m-%d")
    r = _get(ARCHIVE, timeout=30, params={
        "latitude": lat, "longitude": lon, "start_date": first, "end_date": when_utc.strftime("%Y-%m-%d"),
        "hourly": "temperature_2m,relative_humidity_2m,shortwave_radiation", "timezone": "GMT",
    })
    h = r.json()["hourly"]
    weather = {"t": h["temperature_2m"], "rh": h["relative_humidity_2m"], "ghi": [g or 0.0 for g in h["shortwave_radiation"]]}
    at = 72 + when_utc.hour + when_utc.minute / 60
    props = [f["properties"] for f in features]
    res = heat_dose.simulate(weather, [p.get("albedo_base", 0.3) for p in props], [p.get("material", "") for p in props],
                             [p.get("svf", 1.0) for p in props], roof_at_hour=at)
    return [float(x) for x in res["t_roof_at"]]


def compare(st, transform, crs, features, temps):
    h, w = st.shape
    fine = rasterio.Affine(transform.a / SUPERSAMPLE, 0, transform.c, 0, transform.e / SUPERSAMPLE, transform.f)
    shape = (h * SUPERSAMPLE, w * SUPERSAMPLE)
    geoms = [transform_geom("EPSG:4326", crs, f["geometry"]) for f in features]
    idx = rasterize(((g, i + 1) for i, g in enumerate(geoms)), out_shape=shape, transform=fine, fill=0, dtype="int32")
    roof_t = np.where(idx > 0, np.array([0.0] + temps)[idx], np.nan)
    share_fine = (idx > 0).astype("float64")

    # Down to the 30 m grid, then to 90 m blocks.
    def down(a, fn):
        return fn(fn(a.reshape(h, SUPERSAMPLE, w, SUPERSAMPLE), axis=3), axis=1)
    share = down(share_fine, np.mean)
    with np.errstate(invalid="ignore"):
        roof_mean = down(np.where(np.isnan(roof_t), 0.0, roof_t), np.sum) / np.maximum(1e-9, down(share_fine, np.sum))
    share_b, obs_b = blocks(share, np.mean), blocks(st)
    roof_b = blocks(roof_mean * share, np.sum) / np.maximum(1e-9, blocks(share, np.sum))

    ground = obs_b[share_b < 0.1]
    ground = ground[np.isfinite(ground)]
    if ground.size < 3:
        return None
    t_ground = float(np.median(ground))
    model_b = share_b * roof_b + (1 - share_b) * t_ground
    keep = (share_b >= MIN_ROOF_SHARE) & np.isfinite(obs_b) & np.isfinite(model_b)
    if keep.sum() < 3:
        return None
    o, m = obs_b[keep], model_b[keep]
    err = m - o

    # The satellite's own average roof temperature, from the fit across every block.
    ok = np.isfinite(obs_b)
    slope, intercept = np.polyfit(share_b[ok], obs_b[ok], 1)
    roof_obs = float(intercept + slope)
    w = share_b[ok]
    roof_model = float(np.nansum(roof_b[ok] * w) / max(1e-9, w.sum()))
    return {
        "roof_observed_fit_c": round(roof_obs, 1),
        "roof_modelled_mean_c": round(roof_model, 1),
        "roof_difference_c": round(roof_model - roof_obs, 1),
        "blocks_scored": int(keep.sum()),
        "ground_c": round(t_ground, 1),
        "bias_c": round(float(err.mean()), 2),
        "rmse_c": round(float(np.sqrt((err ** 2).mean())), 2),
        "mae_c": round(float(np.abs(err).mean()), 2),
        "correlation": round(float(np.corrcoef(o, m)[0, 1]), 3) if keep.sum() > 2 else None,
        "observed_mean_c": round(float(o.mean()), 1),
        "modelled_mean_c": round(float(m.mean()), 1),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--half", type=float, default=0.004, help="half-width of the area in degrees (about 430 m)")
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--max-cloud", type=float, default=15)
    ap.add_argument("--passes", type=int, default=3)
    a = ap.parse_args()

    bbox = [a.lon - a.half, a.lat - a.half, a.lon + a.half, a.lat + a.half]
    results = []
    for item in find_passes(bbox, a.start, a.end, a.max_cloud)[: a.passes]:
        when = datetime.fromisoformat(item["properties"]["datetime"].replace("Z", "+00:00")).astimezone(timezone.utc)
        doy = when.timetuple().tm_yday
        solar_hour = (when.hour + when.minute / 60 + a.lon / 15) % 24
        t_amb, rh, ghi = weather_at(a.lat, a.lon, when)
        st, transform, crs = read_surface_temperature(item, bbox)
        feats = modelled_roofs(bbox, t_amb, rh, ghi, doy, solar_hour, a.lat)
        score = compare(st, transform, crs, feats, [float(f["properties"]["t_roof_base"]) for f in feats])
        score_dyn = compare(st, transform, crs, feats, dynamic_roofs(feats, a.lat, a.lon, when))
        row = {"scene": item["id"], "time_utc": when.isoformat(), "solar_hour": round(solar_hour, 2),
               "cloud_percent": item["properties"].get("eo:cloud_cover"), "air_c": t_amb, "rh": rh,
               "ghi_w_m2": ghi, "buildings": len(feats), "afternoon_model": score, "day_night_model": score_dyn}
        results.append(row)
        print(json.dumps(row))

    summary = {"area": {"lon": a.lon, "lat": a.lat, "half_deg": a.half}, "passes": results}
    for key in ("afternoon_model", "day_night_model"):
        scored = [r[key] for r in results if r[key]]
        summary[key] = {
            "mean_bias_c": round(statistics.mean(s["bias_c"] for s in scored), 2) if scored else None,
            "mean_rmse_c": round(statistics.mean(s["rmse_c"] for s in scored), 2) if scored else None,
            "mean_roof_difference_c": round(statistics.mean(s["roof_difference_c"] for s in scored), 1) if scored else None,
        }
    out = ROOT / "data" / "validation" / f"landsat_{a.lon:.4f}_{a.lat:.4f}_{a.start}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for key in ("afternoon_model", "day_night_model"):
        print(key, summary[key])
    print("written", out)


if __name__ == "__main__":
    main()
