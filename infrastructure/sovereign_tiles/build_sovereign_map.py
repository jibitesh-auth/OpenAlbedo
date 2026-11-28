"""
Zero-Cost Sovereign OpenAlbedo PMTiles Builder (Geofabrik OSM + Planetiler).

Compiles any free Geofabrik state/country OpenStreetMap PBF (roads, lanes, colonies,
town labels, amenities) into a single standalone `.pmtiles` file owned 100% locally.

Example (Eastern India ~140 MB PBF -> sovereign vector basemap):
    python infrastructure/sovereign_tiles/build_sovereign_map.py --region asia/india/eastern-zone --execute
"""

import argparse
import os
import random
import shutil
import socket
import subprocess
import time
from pathlib import Path
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import urllib3.util.connection as urllib3_cn

# Force IPv4 on cloud runners where IPv6 routes to download.geofabrik.de can fail with ENETUNREACH
urllib3_cn.allowed_gai_family = lambda: socket.AF_INET

PLANETILER_URL = "https://github.com/onthegomap/planetiler/releases/download/v0.8.4/planetiler.jar"
GEOFABRIK_BASE = "https://download.geofabrik.de"


def region_to_slug(region_path: str) -> str:
    parts = [p for p in region_path.strip("/").split("/") if p]
    dedup = []
    for p in parts:
        if not dedup or dedup[-1] != p:
            dedup.append(p)
    return "-".join(dedup)


def _download_atomic(url: str, dest: Path) -> None:
    tmp = dest.parent / f".tmp_{dest.name}"
    sess = requests.Session()
    sess.headers.update({"User-Agent": "OpenAlbedo-MapBuilder/1.0 (+https://github.com/jibitesh-auth/OpenAlbedo)"})
    retry = Retry(total=5, connect=5, read=5, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])
    sess.mount("https://", HTTPAdapter(max_retries=retry))
    last_exc = None
    try:
        for attempt in range(1, 6):
            try:
                with sess.get(url, stream=True, timeout=(20, 180), allow_redirects=True) as r:
                    if r.status_code == 404:
                        raise FileNotFoundError(f"HTTP 404 Not Found: {url}")
                    r.raise_for_status()
                    expected = int(r.headers.get("Content-Length") or 0)
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_content(chunk_size=131072):
                            if chunk:
                                f.write(chunk)
                    if expected > 0 and tmp.stat().st_size != expected:
                        raise IOError(f"Download incomplete for {url}: got {tmp.stat().st_size} vs {expected} bytes")
                os.replace(tmp, dest)
                return
            except FileNotFoundError:
                raise
            except Exception as exc:
                last_exc = exc
                tmp.unlink(missing_ok=True)
                if attempt == 5:
                    break
                wait_s = 15 * (2 ** (attempt - 1)) + random.randint(1, 8)
                print(f"[WARN] Download attempt {attempt} failed for {url} ({exc}); retrying in {wait_s}s...")
                time.sleep(wait_s)
        raise RuntimeError(f"Failed downloading {url}: {last_exc}")
    finally:
        sess.close()
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Build sovereign OpenAlbedo .pmtiles basemap ($0 cost)")
    parser.add_argument("--region", default="asia/india/eastern-zone", help="Geofabrik region path (e.g. asia/india)")
    parser.add_argument("--out-dir", default="data/sovereign_tiles", help="Output directory for .pbf and .pmtiles")
    parser.add_argument("--execute", action="store_true", help="Actually download & invoke Planetiler (requires Java 21+)")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = region_to_slug(args.region)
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

    if not jar_path.exists() or jar_path.stat().st_size < 1_000_000:
        print(f"Downloading Planetiler -> {jar_path} ...")
        _download_atomic(PLANETILER_URL, jar_path)

    if not pbf_path.exists() or pbf_path.stat().st_size == 0:
        print(f"Downloading Geofabrik PBF -> {pbf_path} ...")
        rel_path = pbf_url.replace(GEOFABRIK_BASE, "").lstrip("/")
        dedup_rel = f"{slug.replace('-', '/')}-latest.osm.pbf"
        parts = [p for p in args.region.strip("/").split("/") if p]
        dedup_parts = []
        for p in parts:
            if not dedup_parts or dedup_parts[-1] != p:
                dedup_parts.append(p)
        canon_rel = f"{'/'.join(dedup_parts)}-latest.osm.pbf"
        mirrors = [
            pbf_url,
            f"https://ftp5.gwdg.de/pub/misc/openstreetmap/download.geofabrik.de/{canon_rel}",
            f"https://ftp.gwdg.de/pub/misc/openstreetmap/download.geofabrik.de/{canon_rel}",
            f"https://ftp5.gwdg.de/pub/misc/openstreetmap/download.geofabrik.de/{rel_path}",
        ]
        last_err = None
        for m_url in mirrors:
            try:
                _download_atomic(m_url, pbf_path)
                last_err = None
                break
            except FileNotFoundError:
                raise
            except Exception as exc:
                last_err = exc
                print(f"[WARN] Mirror {m_url} failed ({exc}); trying next mirror...")
        if last_err is not None:
            raise last_err

    subprocess.run(cmd, check=True)
    if not pmtiles_path.exists() or pmtiles_path.stat().st_size < 1024:
        raise RuntimeError(f"Planetiler produced missing or invalid archive: {pmtiles_path}")
    with open(pmtiles_path, "rb") as f:
        if not f.read(7).startswith(b"PMTiles"):
            raise RuntimeError(f"Output file does not have a valid PMTiles header: {pmtiles_path}")
    print(f"\n[DONE] Built sovereign OpenAlbedo vector basemap at {pmtiles_path}")


if __name__ == "__main__":
    main()
