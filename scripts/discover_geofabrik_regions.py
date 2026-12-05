"""
Pick which OpenAlbedo Maps regions to build next.

Every Geofabrik leaf region becomes one .pmtiles file on the Hugging Face dataset. Each run:

    missing regions first, then the regions whose published file is oldest.

So once the whole world is built, the daily run keeps overwriting the stalest regions with
fresh OpenStreetMap data, and the full map is renewed every couple of weeks without anyone
starting it.

    python scripts/discover_geofabrik_regions.py --mode update --batch-size 40
    python scripts/discover_geofabrik_regions.py --mode full --chunk 0 --chunks 3
    python scripts/discover_geofabrik_regions.py --save-list      # refresh data/geofabrik_regions.json

GitHub's runners are sometimes refused by Geofabrik. The region list is then read from
data/geofabrik_regions.json, saved in the repository, so a run never stops at this step.
"""

import argparse
import datetime as dt
import json
import logging
import os
import socket
from pathlib import Path
from typing import Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
GEOFABRIK_INDEX_URL = "https://download.geofabrik.de/index-v1-nogeom.json"
SAVED_LIST = ROOT / "data" / "geofabrik_regions.json"
USER_AGENT = "OpenAlbedoMaps/1.0 (+https://github.com/jibitesh-auth/OpenAlbedo)"
MAX_PBF_MB = 2200  # what a free runner builds within its disk and time limits

# Geofabrik bundles that repeat smaller regions we already build one by one.
BUNDLES = {
    "europe/alps", "europe/britain-and-ireland", "europe/dach", "asia/sea",
    "north-america/us-midwest", "north-america/us-northeast", "north-america/us-pacific",
    "north-america/us-south", "north-america/us-west",
}

# Geofabrik drops some runners' IPv6; ask for IPv4 only.
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, *a, **k: _orig_getaddrinfo(host, port, socket.AF_INET, *a, **k)


def region_to_slug(region_path: str) -> str:
    """'europe/georgia' -> 'europe-georgia'; repeated parts are dropped ('us/utah/utah')."""
    parts = [p for p in region_path.strip("/").split("/") if p]
    dedup: List[str] = []
    for p in parts:
        if not dedup or dedup[-1] != p:
            dedup.append(p)
    return "-".join(dedup)


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    s.mount("https://", HTTPAdapter(max_retries=Retry(total=4, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])))
    return s


def fetch_region_list(sess: requests.Session) -> List[Dict[str, str]]:
    """Leaf regions from Geofabrik's index: [{"id", "slug", "pbf_url"}]."""
    data = sess.get(GEOFABRIK_INDEX_URL, timeout=60).json()
    feats = data.get("features", [])
    parents = {str(f["properties"]["parent"]) for f in feats if (f.get("properties") or {}).get("parent")}
    prefix, suffix = "https://download.geofabrik.de/", "-latest.osm.pbf"
    out = []
    for f in feats:
        p = f.get("properties") or {}
        rid = str(p.get("id", "")).strip("/")
        url = str((p.get("urls") or {}).get("pbf", ""))
        if not rid or rid in parents or rid.startswith("antarctica") or rid == "planet":
            continue
        if not (url.startswith(prefix) and url.endswith(suffix)):
            continue
        path = url[len(prefix):-len(suffix)]
        if path.rsplit("/", 1)[0] in BUNDLES or path in BUNDLES:
            continue
        out.append({"id": path, "slug": region_to_slug(path), "pbf_url": url})
    return sorted(out, key=lambda r: r["id"])


def load_regions(sess: requests.Session) -> List[Dict[str, str]]:
    try:
        regions = fetch_region_list(sess)
        if len(regions) > 100:
            return regions
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Geofabrik index not reachable (%s); using the saved list", exc)
    return json.loads(SAVED_LIST.read_text(encoding="utf-8"))["regions"]


def published_dates(repo_id: str, token: str) -> Dict[str, dt.datetime]:
    """slug -> when its .pmtiles file was last written on Hugging Face."""
    from huggingface_hub import HfApi

    api = HfApi(token=token or None)
    out = {}
    for f in api.list_repo_tree(repo_id, repo_type="dataset", expand=True):
        name = Path(getattr(f, "path", "")).name
        if not (name.startswith("openalbedo-") and name.endswith(".pmtiles")):
            continue
        commit = getattr(f, "last_commit", None)
        when = getattr(commit, "date", None) or dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)
        out[name[len("openalbedo-"):-len(".pmtiles")]] = when
    return out


def _published_as(region: Dict[str, str], dates: Dict[str, dt.datetime]) -> Optional[dt.datetime]:
    # Early files were named by the last part only ("eastern-zone").
    return dates.get(region["slug"]) or dates.get(region["id"].split("/")[-1])


def _size_mb(sess: requests.Session, url: str) -> float:
    try:
        r = sess.head(url, allow_redirects=True, timeout=15)
        return int(r.headers.get("Content-Length") or 0) / 1048576 if r.ok else -1.0
    except requests.RequestException:
        return -1.0  # unknown: try to build it anyway


def plan(mode: str, batch_size: int, chunk: int, chunks: int, max_age_days: float) -> List[str]:
    sess = _session()
    regions = load_regions(sess)
    repo = os.environ.get("HF_DATASET_REPO", "").strip() or "openalbedo/openalbedo-world-map"
    try:
        dates = published_dates(repo, os.environ.get("HF_TOKEN", "").strip())
    except Exception as exc:  # listing failed: treat everything as published long ago
        logger.warning("Could not list %s: %s", repo, exc)
        dates = {}
    if mode == "full":
        ids = [r["id"] for r in regions]
        return ids[chunk::chunks]

    now = dt.datetime.now(dt.timezone.utc)
    missing = [r for r in regions if _published_as(r, dates) is None]
    stale = sorted((r for r in regions if _published_as(r, dates) is not None), key=lambda r: _published_as(r, dates))
    stale = [r for r in stale if (now - _published_as(r, dates)).total_seconds() > max_age_days * 86400]
    picked: List[str] = []
    for r in missing + stale:
        if len(picked) >= batch_size:
            break
        if 0 <= _size_mb(sess, r["pbf_url"]) > MAX_PBF_MB:
            continue  # too big for a free runner; Geofabrik splits these into smaller regions
        picked.append(r["id"])
    return picked


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["update", "full"], default="update")
    ap.add_argument("--batch-size", type=int, default=40, help="update mode: regions per run (max 250)")
    ap.add_argument("--max-age-days", type=float, default=7.0, help="update mode: leave files newer than this")
    ap.add_argument("--chunk", type=int, default=0, help="full mode: which part of the list")
    ap.add_argument("--chunks", type=int, default=1, help="full mode: in how many parts")
    ap.add_argument("--save-list", action="store_true", help="save Geofabrik's region list to data/geofabrik_regions.json")
    a = ap.parse_args()
    if a.save_list:
        regions = fetch_region_list(_session())
        SAVED_LIST.write_text(json.dumps({"source": GEOFABRIK_INDEX_URL, "saved": dt.date.today().isoformat(),
                                          "regions": regions}, indent=1), encoding="utf-8")
        print(f"Saved {len(regions)} regions to {SAVED_LIST}")
        return
    print(json.dumps(plan(a.mode, max(1, min(250, a.batch_size)), a.chunk, max(1, a.chunks), a.max_age_days)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    main()
