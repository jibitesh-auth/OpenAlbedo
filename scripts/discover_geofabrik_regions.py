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
    python scripts/discover_geofabrik_regions.py --kind buildings --batch-size 20

--kind buildings plans the Overture buildings layer (openalbedo-buildings-<slug>.pmtiles) the same
way, for regions whose base map is already published. Overture releases monthly, so a buildings
file is rebuilt once it is 30 days old. --kind roads plans the road networks for directions
(openalbedo-roads-<slug>.bin) the same way; they are rebuilt once 14 days old.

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
MAP_PREFIX = "openalbedo-"
BUILDINGS_PREFIX = "openalbedo-buildings-"
ROADS_PREFIX = "openalbedo-roads-"
NAMES_PREFIX = "openalbedo-names-"  # built by the roads job from the same download

# Geofabrik bundles that repeat smaller regions we already build one by one.
BUNDLES = {
    "europe/alps", "europe/britain-and-ireland", "europe/dach", "asia/sea",
    "north-america/us-midwest", "north-america/us-northeast", "north-america/us-pacific",
    "north-america/us-south", "north-america/us-west",
    "africa/south-africa",  # inside africa/south-africa-and-lesotho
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


def file_kind(name: str) -> Optional[str]:
    """'map', 'buildings', 'roads', 'names', or None for a file name on the dataset."""
    if name.startswith(ROADS_PREFIX) and name.endswith(".bin"):
        return "roads"
    if name.startswith(NAMES_PREFIX) and name.endswith(".db.gz"):
        return "names"
    if not name.endswith(".pmtiles"):
        return None
    if name.startswith(BUILDINGS_PREFIX):
        return "buildings"
    return "map" if name.startswith(MAP_PREFIX) else None


def slug_of(name: str) -> str:
    """'openalbedo-buildings-europe-malta.pmtiles', 'openalbedo-roads-europe-malta.bin' -> 'europe-malta'."""
    kind = file_kind(name)
    prefix = {"buildings": BUILDINGS_PREFIX, "roads": ROADS_PREFIX, "names": NAMES_PREFIX}.get(kind or "", MAP_PREFIX)
    end = len(name) - len(".db.gz") if kind == "names" else name.rindex(".")
    return name[len(prefix):end]


def published_dates(repo_id: str, token: str, kind: str = "map") -> Dict[str, dt.datetime]:
    """slug -> when its .pmtiles file of this kind ('map' or 'buildings') was last written on Hugging Face."""
    from huggingface_hub import HfApi

    api = HfApi(token=token or None)
    out = {}
    for f in api.list_repo_tree(repo_id, repo_type="dataset", expand=True):
        name = Path(getattr(f, "path", "")).name
        if file_kind(name) != kind:
            continue
        commit = getattr(f, "last_commit", None)
        when = getattr(commit, "date", None) or dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)
        out[slug_of(name)] = when
    return out


def oldest_first(regions: List[Dict[str, str]], dates: Dict[str, dt.datetime], max_age_days: float,
                 now: dt.datetime) -> List[Dict[str, str]]:
    """Regions with no file first, then files older than max_age_days, oldest first."""
    missing = [r for r in regions if _published_as(r, dates) is None]
    stale = sorted((r for r in regions if _published_as(r, dates) is not None), key=lambda r: _published_as(r, dates))
    stale = [r for r in stale if (now - _published_as(r, dates)).total_seconds() > max_age_days * 86400]
    return missing + stale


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
    picked: List[str] = []
    for r in oldest_first(regions, dates, max_age_days, now):
        if len(picked) >= batch_size:
            break
        if 0 <= _size_mb(sess, r["pbf_url"]) > MAX_PBF_MB:
            continue  # too big for a free runner; Geofabrik splits these into smaller regions
        picked.append(r["id"])
    return picked


def plan_buildings(mode: str, batch_size: int, chunk: int, chunks: int, max_age_days: float,
                   kind: str = "buildings") -> List[str]:
    """Regions whose buildings (or roads) file is missing or oldest, among regions with a published base map."""
    regions = load_regions(_session())
    repo = os.environ.get("HF_DATASET_REPO", "").strip() or "openalbedo/openalbedo-world-map"
    token = os.environ.get("HF_TOKEN", "").strip()
    try:
        maps = published_dates(repo, token, "map")
        buildings = published_dates(repo, token, kind)
        if kind == "roads":
            # The roads job also writes the names for search; a region with roads but no names
            # file is not done yet. Count the older of the two.
            names = published_dates(repo, token, "names")
            buildings = {s: min(d, names[s]) for s, d in buildings.items() if s in names}
    except Exception as exc:  # cannot tell which maps exist: build nothing rather than guess
        logger.warning("Could not list %s: %s", repo, exc)
        return []
    with_map = [r for r in regions if _published_as(r, maps) is not None]
    if mode == "full":
        return [r["id"] for r in with_map][chunk::chunks]
    # Buildings files always use the full slug, so the short legacy name does not count here.
    dates = {r["slug"]: buildings[r["slug"]] for r in with_map if r["slug"] in buildings}
    now = dt.datetime.now(dt.timezone.utc)
    return [r["id"] for r in oldest_first(with_map, dates, max_age_days, now)][:batch_size]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["update", "full"], default="update")
    ap.add_argument("--batch-size", type=int, default=40, help="update mode: regions per run (max 250)")
    ap.add_argument("--kind", choices=["map", "buildings", "roads"], default="map",
                    help="map = OpenStreetMap base map; buildings = Overture buildings layer; roads = road network for directions")
    ap.add_argument("--max-age-days", type=float, default=None,
                    help="update mode: leave files newer than this (default 7 for map, 30 for buildings)")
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
    max_age = a.max_age_days if a.max_age_days is not None else {"buildings": 30.0, "roads": 14.0}.get(a.kind, 7.0)
    args = (a.mode, max(1, min(250, a.batch_size)), a.chunk, max(1, a.chunks), max_age)
    print(json.dumps(plan(*args) if a.kind == "map" else plan_buildings(*args, kind=a.kind)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    main()
