"""How much of each 90 m block is metal roof? An estimate from Landsat surface temperature.

Most open building maps (Overture, OSM) say nothing about roof material, and in Indian cities
the difference between a metal sheet and a concrete slab is the biggest single input to how
hot the room below gets. A metal roof is far hotter than a slab at the 10:30 Landsat pass, so
the satellite's reading of a block carries the mix of the two:

    observed = (1 - s) * ground + s * (m * T_metal + (1 - m) * T_concrete)

where s is the roof share of the block (from the footprints), ground is the median of the
satellite's own roof-free blocks, and T_metal, T_concrete come from the day-and-night model
(core/heat_dose.py) run for every building twice, once as metal and once as concrete, with
the real weather of the three days before the pass. Solving for m gives the metal share.

Fitting m and scoring on the same pass would prove nothing. So the test is out of sample:
m is estimated from one pass and used to predict the other passes. If the signal is real,
those predictions beat "all concrete". The walk survey (research_notes/RESEARCH_PROGRAMME.md,
F4) will then check m on the ground.

    python scripts/estimate_metal_share.py --lon 85.8338 --lat 20.2382 --start 2024-03-15 --end 2024-06-15

Writes data/validation/metal_share_<lon>_<lat>_<start>.json.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lc", ROOT / "scripts" / "check_against_landsat.py")
lc = importlib.util.module_from_spec(spec)
sys.modules["lc"] = lc
spec.loader.exec_module(lc)

from rasterio.features import rasterize  # noqa: E402
from rasterio.warp import transform_geom  # noqa: E402
import rasterio  # noqa: E402

METAL, CONCRETE = "Corrugated Industrial Metal", "Reinforced Concrete Slab"


def roof_temps(features, lat, lon, when, material):
    feats = [{**f, "properties": {**f["properties"], "material": material}} for f in features]
    return lc.dynamic_roofs(feats, lat, lon, when)


def block_fields(st, transform, crs, features, temps):
    """Roof share and mean roof temperature per 90 m block, as in check_against_landsat.compare."""
    h, w = st.shape
    S = lc.SUPERSAMPLE
    fine = rasterio.Affine(transform.a / S, 0, transform.c, 0, transform.e / S, transform.f)
    geoms = [transform_geom("EPSG:4326", crs, f["geometry"]) for f in features]
    idx = rasterize(((g, i + 1) for i, g in enumerate(geoms)), out_shape=(h * S, w * S), transform=fine, fill=0, dtype="int32")
    share_fine = (idx > 0).astype("float64")

    def down(a, fn):
        return fn(fn(a.reshape(h, S, w, S), axis=3), axis=1)
    share = down(share_fine, np.mean)
    out = []
    for t in temps:
        roof_t = np.where(idx > 0, np.array([0.0] + list(t))[idx], 0.0)
        roof_mean = down(roof_t, np.sum) / np.maximum(1e-9, down(share_fine, np.sum))
        out.append(lc.blocks(roof_mean * share, np.sum) / np.maximum(1e-9, lc.blocks(share, np.sum)))
    share_b, obs_b = lc.blocks(share, np.mean), lc.blocks(st)
    ground = obs_b[share_b < 0.1]
    ground = ground[np.isfinite(ground)]
    t_ground = float(np.median(ground)) if ground.size >= 3 else np.nan
    return share_b, obs_b, t_ground, out[0], out[1]


def invert(share, obs, ground, t_conc, t_metal):
    with np.errstate(invalid="ignore", divide="ignore"):
        roof_obs = (obs - (1 - share) * ground) / share
        m = (roof_obs - t_conc) / (t_metal - t_conc)
    return np.clip(m, 0.0, 1.0)


def predict(share, ground, t_conc, t_metal, m):
    return share * (m * t_metal + (1 - m) * t_conc) + (1 - share) * ground


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--half", type=float, default=0.004)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--max-cloud", type=float, default=15)
    ap.add_argument("--passes", type=int, default=4)
    a = ap.parse_args()

    bbox = [a.lon - a.half, a.lat - a.half, a.lon + a.half, a.lat + a.half]
    passes = []
    for item in lc.find_passes(bbox, a.start, a.end, a.max_cloud)[: a.passes]:
        when = datetime.fromisoformat(item["properties"]["datetime"].replace("Z", "+00:00")).astimezone(timezone.utc)
        doy = when.timetuple().tm_yday
        solar_hour = (when.hour + when.minute / 60 + a.lon / 15) % 24
        t_amb, rh, ghi = lc.weather_at(a.lat, a.lon, when)
        st, transform, crs = lc.read_surface_temperature(item, bbox)
        feats = lc.modelled_roofs(bbox, t_amb, rh, ghi, doy, solar_hour, a.lat)
        tc = roof_temps(feats, a.lat, a.lon, when, CONCRETE)
        tm = roof_temps(feats, a.lat, a.lon, when, METAL)
        share, obs, ground, bc, bm = block_fields(st, transform, crs, feats, [tc, tm])
        passes.append({"scene": item["id"], "time_utc": when.isoformat(), "share": share, "obs": obs,
                       "ground": ground, "tc": bc, "tm": bm})
        print(f"{item['id']}: ground {ground:.1f} C, concrete roofs {np.nanmean(bc):.1f} C, metal roofs {np.nanmean(bm):.1f} C")

    shapes = {p["obs"].shape for p in passes}
    if len(passes) < 2 or len(shapes) != 1:
        print("Need two or more passes on the same grid for the out-of-sample test; got", len(passes), shapes)
        return

    rows = []
    for j, pj in enumerate(passes):
        m_j = invert(pj["share"], pj["obs"], pj["ground"], pj["tc"], pj["tm"])
        for k, pk in enumerate(passes):
            if k == j:
                continue
            keep = (pk["share"] >= lc.MIN_ROOF_SHARE) & np.isfinite(pk["obs"]) & np.isfinite(m_j) & np.isfinite(pk["tc"])
            if keep.sum() < 3:
                continue
            o = pk["obs"][keep]
            concrete = predict(pk["share"], pk["ground"], pk["tc"], pk["tm"], 0.0)[keep]
            mixed = predict(pk["share"], pk["ground"], pk["tc"], pk["tm"], m_j)[keep]
            mean_m = predict(pk["share"], pk["ground"], pk["tc"], pk["tm"], float(np.nanmean(m_j[keep])))[keep]
            rmse = lambda e: float(np.sqrt(np.mean(e ** 2)))  # noqa: E731
            rows.append({
                "estimated_from": pj["scene"], "tested_on": pk["scene"], "blocks": int(keep.sum()),
                "rmse_all_concrete_c": round(rmse(concrete - o), 2),
                "rmse_one_share_for_all_c": round(rmse(mean_m - o), 2),
                "rmse_block_by_block_c": round(rmse(mixed - o), 2),
            })

    stack = np.stack([invert(p["share"], p["obs"], p["ground"], p["tc"], p["tm"]) for p in passes])
    roofy = passes[0]["share"] >= lc.MIN_ROOF_SHARE
    m_mean = np.nanmean(stack, axis=0)
    agree = []
    for j in range(len(passes)):
        for k in range(j + 1, len(passes)):
            ok = roofy & np.isfinite(stack[j]) & np.isfinite(stack[k])
            if ok.sum() > 3:
                agree.append(float(np.corrcoef(stack[j][ok], stack[k][ok])[0, 1]))
    w = passes[0]["share"][roofy & np.isfinite(m_mean)]
    area_share = float(np.sum(m_mean[roofy & np.isfinite(m_mean)] * w) / max(1e-9, w.sum()))

    summary = {
        "area": {"lon": a.lon, "lat": a.lat, "half_deg": a.half},
        "passes": [p["scene"] for p in passes],
        "metal_share_of_roof_area": round(area_share, 3),
        "pass_to_pass_correlation_of_block_shares": round(statistics.mean(agree), 3) if agree else None,
        "out_of_sample": rows,
        "mean_rmse_all_concrete_c": round(statistics.mean(r["rmse_all_concrete_c"] for r in rows), 2) if rows else None,
        "mean_rmse_one_share_for_all_c": round(statistics.mean(r["rmse_one_share_for_all_c"] for r in rows), 2) if rows else None,
        "mean_rmse_block_by_block_c": round(statistics.mean(r["rmse_block_by_block_c"] for r in rows), 2) if rows else None,
        "block_metal_share": [[None if not np.isfinite(v) else round(float(v), 2) for v in row] for row in m_mean],
    }
    out = ROOT / "data" / "validation" / f"metal_share_{a.lon:.4f}_{a.lat:.4f}_{a.start}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("block_metal_share", "out_of_sample")}, indent=2))
    print("written", out)


if __name__ == "__main__":
    main()
