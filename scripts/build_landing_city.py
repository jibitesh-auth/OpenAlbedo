"""
Bake a small GeoJSON of real Bhubaneswar buildings, with modeled heat, for the landing page.

Reads the Overture footprints and the citywide results produced by
scripts/ingest_overture_bhubaneswar.py, clips a ~900 m square around the Lingaraj Temple (Old Town),
and writes openalbedo/web/static/data/landing_city.json (compact properties).

    python scripts/build_landing_city.py
"""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow.parquet as pq
from shapely import wkb
from shapely.geometry import mapping

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "bhubaneswar_overture_buildings.parquet"
ENRICHED = ROOT / "data" / "bhubaneswar_overture_enriched.parquet"
OUT = ROOT / "openalbedo" / "web" / "static" / "data" / "landing_city.json"

CENTER = (85.8338, 20.2382)  # Lingaraj Temple, Old Town
HALF_DEG = 0.0045            # ~ 470 m each way
MAX_BUILDINGS = 1800


def main() -> None:
    w, e = CENTER[0] - HALF_DEG, CENTER[0] + HALF_DEG
    s, n = CENTER[1] - HALF_DEG, CENTER[1] + HALF_DEG

    res = pq.read_table(ENRICHED).to_pydict()
    keep = [
        i for i, (x, y) in enumerate(zip(res["centroid_lon"], res["centroid_lat"]))
        if w <= x <= e and s <= y <= n
    ]
    keep.sort(key=lambda i: -res["area_m2"][i])
    rows = {res["id"][i]: {k: v[i] for k, v in res.items()} for i in keep[:MAX_BUILDINGS]}

    raw = pq.read_table(RAW, columns=["id", "geometry_wkb"]).to_pydict()

    feats = []
    for b_id, blob in zip(raw["id"], raw["geometry_wkb"]):
        r = rows.get(b_id)
        if r is None:
            continue
        geom = wkb.loads(bytes(blob)).simplify(0.000004, preserve_topology=True)
        if geom.is_empty:
            continue
        gj = json.loads(json.dumps(mapping(geom)), parse_float=lambda x: round(float(x), 6))
        blocked = bool(r["is_canyon_gated"] or r["is_paint_blocked"])
        feats.append({
            "type": "Feature",
            "geometry": gj,
            "properties": {
                "h": round(float(r["height_m"]), 1),
                "t": round(float(r["t_in_base_c"]), 1),
                "tc": round(float(r["t_in_base_c"] if blocked else r["t_in_cool_c"]), 1),
                "wb": round(float(r["t_wb_base_c"]), 1),
                "wbc": round(float(r["t_wb_base_c"] if blocked else r["t_wb_cool_c"]), 1),
                "m": str(r["material"]),
                "x": blocked,
            },
        })

    report = json.loads((ROOT / "data" / "bhubaneswar_citywide_report.json").read_text(encoding="utf-8"))
    met = report.get("meteorological_conditions", {})
    out = {
        "type": "FeatureCollection",
        "center": CENTER,
        "conditions": {"t_amb": met.get("t_amb_c", 41.5), "rh": met.get("rh_amb_percent", 55)},
        "place": "Lingaraj Temple, Old Town, Bhubaneswar",
        "source": "Overture Maps footprints; OpenAlbedo model, Bhubaneswar citywide run",
        "features": feats,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"{len(feats)} buildings -> {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
