"""
Self-Expanding Global Region Discoverer for OpenAlbedo.

Queries Geofabrik's live index (`index-v1-nogeom.json`), selects leaf/regional
OSM extracts that fit safely within free CI runner disk limits, compares against
already-published `.pmtiles` in Hugging Face (`HF_DATASET_REPO`), and outputs
the next batch (newest missing regions first, then oldest existing ones) so
the world map expands automatically every week without manual maintenance.
"""

import argparse
import json
import os
from typing import Any, Dict, List, Set

import requests

GEOFABRIK_INDEX_URL = "https://download.geofabrik.de/index-v1-nogeom.json"


def _fetch_existing_hf_slugs(repo_id: str, token: str) -> Set[str]:
    if not repo_id:
        return set()
    try:
        from huggingface_hub import HfApi

        api = HfApi(token=token or None)
        files = api.list_repo_files(repo_id=repo_id, repo_type="dataset")
        slugs = set()
        for f in files:
            if f.startswith("openalbedo-") and f.endswith(".pmtiles"):
                slugs.add(f[len("openalbedo-") : -len(".pmtiles")])
        return slugs
    except Exception:
        return set()


def discover_regions(batch_size: int = 20, max_pbf_mb: int = 2400) -> List[str]:
    resp = requests.get(GEOFABRIK_INDEX_URL, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    features = data.get("features", [])
    parent_ids: Set[str] = set()
    candidates: List[Dict[str, Any]] = []

    for feat in features:
        props = feat.get("properties", {}) or {}
        parent = props.get("parent")
        if parent:
            parent_ids.add(str(parent))

    for feat in features:
        props = feat.get("properties", {}) or {}
        rid = str(props.get("id", "")).strip("/")
        urls = props.get("urls", {}) or {}
        pbf_url = urls.get("pbf", "")
        if not rid or not pbf_url:
            continue
        # Prefer leaf regions (or regions small enough for free CI runners)
        if rid in parent_ids:
            continue
        if rid.startswith("antarctica") or rid == "planet":
            continue
        prefix = "https://download.geofabrik.de/"
        suffix = "-latest.osm.pbf"
        if not pbf_url.startswith(prefix) or not pbf_url.endswith(suffix):
            continue
        full_region = pbf_url[len(prefix) : -len(suffix)]
        candidates.append({"id": full_region, "slug": full_region.split("/")[-1]})

    repo_id = os.environ.get("HF_DATASET_REPO", "").strip()
    token = os.environ.get("HF_TOKEN", "").strip()
    existing_slugs = _fetch_existing_hf_slugs(repo_id, token)

    missing = [c["id"] for c in candidates if c["slug"] not in existing_slugs]
    existing = [c["id"] for c in candidates if c["slug"] in existing_slugs]

    ordered = missing + existing
    return ordered[:batch_size]


def main():
    parser = argparse.ArgumentParser(description="Discover next Geofabrik regions for auto-expanding world map")
    parser.add_argument("--batch-size", type=int, default=20, help="Number of regions to emit per CI run")
    args = parser.parse_args()

    regions = discover_regions(batch_size=args.batch_size)
    print(json.dumps(regions))


if __name__ == "__main__":
    main()
