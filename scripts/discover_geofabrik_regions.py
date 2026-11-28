"""
Self-Expanding Global Region Discoverer for OpenAlbedo.

Queries Geofabrik's live index (`index-v1-nogeom.json`), filters leaf/regional
OSM extracts that fit safely within free CI runner disk/RAM limits (default <= 2200 MB PBF),
compares against already-published `.pmtiles` in Hugging Face (`HF_DATASET_REPO`),
and rotates through all ~500+ global regions so the entire planet stays built and fresh
automatically every week.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)
GEOFABRIK_INDEX_URL = "https://download.geofabrik.de/index-v1-nogeom.json"


def region_to_slug(region_path: str) -> str:
    """Produces a collision-free archive slug (e.g. 'europe/georgia' -> 'europe-georgia')."""
    parts = [p for p in region_path.strip("/").split("/") if p]
    dedup: List[str] = []
    for p in parts:
        if not dedup or dedup[-1] != p:
            dedup.append(p)
    return "-".join(dedup)


def _http_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
    sess.mount("https://", HTTPAdapter(max_retries=retry))
    return sess


def _fetch_existing_hf_slugs(repo_id: str, token: str) -> Set[str]:
    if not repo_id:
        return set()
    try:
        from huggingface_hub import HfApi

        api = HfApi(token=token or None)
        files = api.list_repo_files(repo_id=repo_id, repo_type="dataset")
        slugs = set()
        for f in files:
            name = Path(f).name
            if name.startswith("openalbedo-") and name.endswith(".pmtiles"):
                slugs.add(name[len("openalbedo-") : -len(".pmtiles")])
        return slugs
    except Exception as exc:
        logger.warning("Could not list existing HF dataset files (%s): %s", repo_id, exc)
        return set()


def _probe_pbf_size_mb(sess: requests.Session, item: Dict[str, str]) -> Tuple[Dict[str, str], float]:
    try:
        r = sess.head(item["pbf_url"], allow_redirects=True, timeout=8)
        if r.status_code == 200:
            mb = int(r.headers.get("Content-Length") or 0) / (1024.0 * 1024.0)
            return item, mb
    except Exception:
        pass
    return item, -1.0


def discover_regions(batch_size: int = 20, max_pbf_mb: int = 2200) -> List[str]:
    batch_size = max(1, min(50, int(batch_size)))
    sess = _http_session()
    try:
        resp = sess.get(GEOFABRIK_INDEX_URL, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        features = data.get("features", [])
        parent_ids: Set[str] = set()
        candidates: List[Dict[str, str]] = []

        for feat in features:
            props = feat.get("properties", {}) or {}
            parent = props.get("parent")
            if parent:
                parent_ids.add(str(parent))

        prefix = "https://download.geofabrik.de/"
        suffix = "-latest.osm.pbf"
        for feat in features:
            props = feat.get("properties", {}) or {}
            rid = str(props.get("id", "")).strip("/")
            urls = props.get("urls", {}) or {}
            pbf_url = str(urls.get("pbf", ""))
            if not rid or rid in parent_ids or rid.startswith("antarctica") or rid == "planet":
                continue
            if not pbf_url.startswith(prefix) or not pbf_url.endswith(suffix):
                continue
            full_region = pbf_url[len(prefix) : -len(suffix)]
            candidates.append({
                "id": full_region,
                "slug": region_to_slug(full_region),
                "leaf_slug": full_region.split("/")[-1],
                "pbf_url": pbf_url,
            })

        repo_id = os.environ.get("HF_DATASET_REPO", "").strip()
        token = os.environ.get("HF_TOKEN", "").strip()
        existing_slugs = _fetch_existing_hf_slugs(repo_id, token)

        missing = [c for c in candidates if c["slug"] not in existing_slugs and c["leaf_slug"] not in existing_slugs]
        existing = [c for c in candidates if c["slug"] in existing_slugs or c["leaf_slug"] in existing_slugs]

        # Rotate weekly offset across existing regions so all ~500+ get refreshed over time
        if existing:
            week_num = datetime.date.today().isocalendar().week
            offset = (week_num * batch_size) % len(existing)
            existing = existing[offset:] + existing[:offset]

        pool = (missing + existing)[: max(batch_size * 3, 40)]
        sized: List[str] = []
        with ThreadPoolExecutor(max_workers=8) as ex:
            for item, mb in ex.map(lambda c: _probe_pbf_size_mb(sess, c), pool):
                if 0.0 <= mb <= float(max_pbf_mb):
                    sized.append(item["id"])
                if len(sized) >= batch_size:
                    break
        return sized
    finally:
        sess.close()


def main():
    parser = argparse.ArgumentParser(description="Discover next Geofabrik regions for auto-expanding world map")
    parser.add_argument("--batch-size", type=int, default=20, help="Number of regions to emit per CI run (1-50)")
    parser.add_argument("--max-pbf-mb", type=int, default=2200, help="Maximum Geofabrik PBF size in MB per runner")
    args = parser.parse_args()

    regions = discover_regions(batch_size=args.batch_size, max_pbf_mb=args.max_pbf_mb)
    print(json.dumps(regions))


if __name__ == "__main__":
    main()
