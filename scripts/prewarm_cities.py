"""
Pre-Warm OpenAlbedo Unified World Tiles (`data/world_tiles/`) for Priority Cities.

Downloads unified Overture Maps footprints (Google Open Buildings + Microsoft Buildings
+ OpenStreetMap combined) for 0.04 deg x 0.04 deg (~4.4 km x 4.4 km) city centers
into compact ZSTD GeoParquet files (~1-3 MB each) with strict laptop-safe 250 MB LRU cap.

Usage:
    python scripts/prewarm_cities.py --cities rourkela cuttack puri
    python scripts/prewarm_cities.py --all
"""

import argparse
import time
from openalbedo.ingestion.overture import get_or_build_world_tile_footprints

CITY_COORDS = {
    "rourkela_chhend": ("Rourkela Chhend", 84.8166, 22.2393),
    "rourkela_nit": ("Rourkela NIT / Sector", 84.9015, 22.2531),
    "cuttack": ("Cuttack Core", 85.8830, 20.4625),
    "puri": ("Puri Coast", 85.8312, 19.8135),
    "sambalpur": ("Sambalpur", 83.9700, 21.4669),
    "delhi": ("New Delhi", 77.2195, 28.6328),
    "mumbai": ("Mumbai", 72.8777, 19.0760),
    "phoenix": ("Phoenix, AZ", -112.0740, 33.4484),
    "cairo": ("Cairo, Egypt", 31.2357, 30.0444),
    "paris": ("Paris, France", 2.3522, 48.8566),
}


def main():
    parser = argparse.ArgumentParser(description="Pre-warm OpenAlbedo Unified World GeoParquet Tiles")
    parser.add_argument("--cities", nargs="*", default=["rourkela_chhend", "cuttack", "puri"], help="City keys to pre-warm")
    parser.add_argument("--all", action="store_true", help="Pre-warm all default India + Global benchmark hubs")
    args = parser.parse_args()

    keys = list(CITY_COORDS.keys()) if args.all else args.cities
    for k in keys:
        if k not in CITY_COORDS:
            print(f"[SKIP] Unknown city key '{k}'. Valid: {list(CITY_COORDS.keys())}")
            continue
        label, lon, lat = CITY_COORDS[k]
        t0 = time.time()
        fps = get_or_build_world_tile_footprints(
            min_lon=lon - 0.004,
            min_lat=lat - 0.004,
            max_lon=lon + 0.004,
            max_lat=lat + 0.004,
            max_buildings=1200,
        )
        print(f"[OK] {label:24s} -> {len(fps):4d} buildings ready in {time.time() - t0:.2f}s")


if __name__ == "__main__":
    main()
