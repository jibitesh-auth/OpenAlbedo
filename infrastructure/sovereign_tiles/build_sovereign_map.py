"""
Zero-Cost Sovereign OpenAlbedo PMTiles Builder (Geofabrik OSM + Planetiler).

Compiles any free Geofabrik state/country OpenStreetMap PBF (roads, lanes, colonies,
town labels, amenities) into a single standalone `.pmtiles` file owned 100% locally.

Example (Odisha state ~25 MB PBF -> ~45 MB sovereign vector basemap):
    python infrastructure/sovereign_tiles/build_sovereign_map.py --region asia/india/eastern-zone
"""

import argparse
import shutil
import subprocess
from pathlib import Path
import requests

PLANETILER_URL = "https://github.com/onthegomap/planetiler/releases/latest/download/planetiler.jar"
GEOFABRIK_BASE = "https://download.geofabrik.de"


def main():
    parser = argparse.ArgumentParser(description="Build sovereign OpenAlbedo .pmtiles basemap ($0 cost)")
    parser.add_argument("--region", default="asia/india/eastern-zone", help="Geofabrik region path (e.g. asia/india)")
    parser.add_argument("--out-dir", default="data/sovereign_tiles", help="Output directory for .pbf and .pmtiles")
    parser.add_argument("--execute", action="store_true", help="Actually download & invoke Planetiler (requires Java 21+)")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = args.region.strip("/").split("/")[-1]
    pbf_path = out_dir / f"{slug}-latest.osm.pbf"
    pmtiles_path = out_dir / f"openalbedo-{slug}.pmtiles"
    jar_path = out_dir / "planetiler.jar"

    pbf_url = f"{GEOFABRIK_BASE}/{args.region.strip('/')}-latest.osm.pbf"
    cmd = [
        "java", "-Xmx4g", "-jar", str(jar_path),
        "--download=true",
        f"--osm-path={pbf_path}",
        f"--output={pmtiles_path}",
        "--force",
    ]

    print(f"Geofabrik Source : {pbf_url}")
    print(f"Target Archive   : {pmtiles_path}")
    print(f"Java Available   : {shutil.which('java') is not None}")
    print("Build Command    :", " ".join(cmd))

    if not args.execute:
        print("\nDry-run complete. Pass --execute (with Java 21+ installed) to download & build locally.")
        return

    if shutil.which("java") is None:
        raise RuntimeError("Java 21+ is required on PATH to run Planetiler.")

    if not jar_path.exists():
        print(f"Downloading Planetiler -> {jar_path} ...")
        with requests.get(PLANETILER_URL, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(jar_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    f.write(chunk)

    if not pbf_path.exists():
        print(f"Downloading Geofabrik PBF -> {pbf_path} ...")
        with requests.get(pbf_url, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(pbf_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    f.write(chunk)

    subprocess.run(cmd, check=True)
    print(f"\n[DONE] Built sovereign OpenAlbedo vector basemap at {pmtiles_path}")


if __name__ == "__main__":
    main()
