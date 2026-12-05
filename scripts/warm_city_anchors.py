"""Prepare the Sentinel-2 roof anchors for a whole city ahead of time.

    python scripts/warm_city_anchors.py --bbox 85.70 20.17 85.95 20.42

The first analysis of an area spends most of its time reading Sentinel-2 over the network.
Anchors are kept per 2 km cell for three days; after this script, every analysis in the city
skips that step. Free: Sentinel-2 from the Microsoft Planetary Computer, no key.
"""
import argparse
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("MIN_LON", "MIN_LAT", "MAX_LON", "MAX_LAT"))
    args = ap.parse_args()
    import importlib

    app = importlib.import_module("openalbedo.api.app")
    cell = app._ANCHOR_CELL_DEG
    x0, y0, x1, y1 = args.bbox
    cells = [(i, j) for i in range(math.floor(x0 / cell), math.ceil(x1 / cell))
             for j in range(math.floor(y0 / cell), math.ceil(y1 / cell))]
    t0, ok = time.time(), 0
    for n, (i, j) in enumerate(cells, 1):
        b = [i * cell + 1e-6, j * cell + 1e-6, (i + 1) * cell - 1e-6, (j + 1) * cell - 1e-6]
        ok += app._cached_care_anchor(b) is not None
        print(f"{n}/{len(cells)} cells, {ok} with imagery, {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
