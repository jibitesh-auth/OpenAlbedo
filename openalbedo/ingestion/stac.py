"""
Open STAC (SpatioTemporal Asset Catalog) Satellite Client.

Provides zero-credential, open-source access to public Sentinel-2 L2A passes
via cloud STAC endpoints (AWS Earth Search & Planetary Computer).
Enables any municipal planner or developer to query cloud-free satellite passes
without requiring a paid Google Cloud account.
"""

from datetime import datetime
import threading
import time
from typing import Dict, Any, List, Optional, Tuple, NamedTuple
import requests

from openalbedo.core.radiometry import care_exponential_weights
import logging

logger = logging.getLogger(__name__)


# Primary zero-credential public STAC endpoints
AWS_EARTH_SEARCH_URL = "https://earth-search.aws.element84.com/v1"
PLANETARY_COMPUTER_STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
PLANETARY_COMPUTER_TOKEN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a"

_PC_TOKEN_LOCK = threading.Lock()
_PC_TOKEN_CACHE: Dict[str, Any] = {"token": None, "fetched_at": 0.0}

_BAND_KEY_CANDIDATES = {
    "blue": ("blue", "B02"),
    "green": ("green", "B03"),
    "red": ("red", "B04"),
    "nir": ("nir", "B08"),
    "swir16": ("swir16", "B11"),
    "swir22": ("swir22", "B12"),
}


class STACItemSummary(NamedTuple):
    item_id: str
    datetime_str: str
    cloud_cover_percent: float
    bbox: List[float]
    band_urls: Dict[str, str]
    care_recency_weight: float


class STACSearchQuery(NamedTuple):
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    start_date: str
    end_date: str
    max_cloud_cover: float = 20.0
    limit: int = 10


class OpenSTACClient:
    """
    HTTP REST Client querying SpatioTemporal Asset Catalog APIs for Sentinel-2 L2A.
    Supports both Element84 Earth Search (AWS S3) and Microsoft Planetary Computer (Azure Blob).
    """
    def __init__(
        self,
        endpoint_url: str = AWS_EARTH_SEARCH_URL,
        timeout_seconds: int = 15,
        fallback_endpoint_url: Optional[str] = None,
    ):
        self.endpoint_url = endpoint_url.rstrip("/")
        self.fallback_endpoint_url = fallback_endpoint_url.rstrip("/") if fallback_endpoint_url else None
        self.timeout_seconds = timeout_seconds

    def _get_pc_sas_token(self) -> Optional[str]:
        with _PC_TOKEN_LOCK:
            now = time.time()
            if _PC_TOKEN_CACHE["token"] and (now - float(_PC_TOKEN_CACHE["fetched_at"])) < 1800.0:
                return str(_PC_TOKEN_CACHE["token"])
            try:
                resp = requests.get(PLANETARY_COMPUTER_TOKEN_URL, timeout=min(self.timeout_seconds, 8))
                if resp.status_code == 200:
                    tok = resp.json().get("token")
                    if tok:
                        _PC_TOKEN_CACHE["token"] = tok
                        _PC_TOKEN_CACHE["fetched_at"] = time.time()
                        return str(tok)
            except Exception as exc:
                logger.warning("Planetary Computer token request failed: %s", exc)
        return None

    def _query_endpoint(self, base_url: str, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        try:
            resp = requests.post(
                f"{base_url}/search",
                json=payload,
                timeout=self.timeout_seconds,
            )
            if resp.status_code != 200:
                return []
            return resp.json().get("features", [])
        except Exception:
            return []

    def search_sentinel2_passes(
        self,
        query: STACSearchQuery,
        lambda_decay: float = 0.05,
    ) -> List[STACItemSummary]:
        """
        Queries public STAC API for Sentinel-2 L2A scenes overlapping bbox.
        Sorts results by acquisition date and attaches CARE causal exponential weights.
        """
        payload = {
            "collections": ["sentinel-2-l2a"],
            "bbox": [query.min_lon, query.min_lat, query.max_lon, query.max_lat],
            "datetime": f"{query.start_date}T00:00:00Z/{query.end_date}T23:59:59Z",
            "query": {
                "eo:cloud_cover": {"lte": query.max_cloud_cover}
            },
            "sortby": [
                {"field": "properties.datetime", "direction": "desc"}
            ],
            "limit": query.limit,
        }

        features = self._query_endpoint(self.endpoint_url, payload)
        used_url = self.endpoint_url
        if not features and self.fallback_endpoint_url and self.fallback_endpoint_url != self.endpoint_url:
            features = self._query_endpoint(self.fallback_endpoint_url, payload)
            used_url = self.fallback_endpoint_url

        if not features:
            return []

        sas_token = self._get_pc_sas_token() if "planetarycomputer.microsoft.com" in used_url else None

        # Parse features into items
        parsed_items = []
        delta_days_list = []
        now_dt = datetime.fromisoformat(query.end_date.replace("Z", "+00:00")).replace(tzinfo=None)

        for feat in features:
            item_id = feat.get("id", "unknown")
            props = feat.get("properties", {})
            dt_str = props.get("datetime", "")
            raw_cloud = props.get("eo:cloud_cover", 0.0)
            try:
                cloud = max(0.0, min(100.0, float(raw_cloud)))
            except (TypeError, ValueError):
                cloud = 0.0
            bbox = feat.get("bbox", [])
            assets = feat.get("assets", {})

            # Calculate historical lookback delta days
            try:
                item_dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00")).replace(tzinfo=None)
                delta_days = max(0.0, (now_dt - item_dt).total_seconds() / 86400.0)
            except Exception:
                delta_days = 0.0
            delta_days_list.append(delta_days)

            # Map essential Bonafoni bands across Earth Search and Planetary Computer schemas
            band_urls = {}
            for canon_key, candidates in _BAND_KEY_CANDIDATES.items():
                for cand in candidates:
                    if cand in assets and assets[cand].get("href"):
                        href = assets[cand]["href"]
                        if sas_token and "blob.core.windows.net" in href and "?" not in href:
                            href = f"{href}?{sas_token}"
                        band_urls[canon_key] = href
                        break

            parsed_items.append({
                "item_id": item_id,
                "datetime": dt_str,
                "cloud": cloud,
                "bbox": bbox,
                "band_urls": band_urls,
            })

        # Calculate CARE causal recency weights (w_i = exp(-lambda * delta_t))
        weights = care_exponential_weights(delta_days_list, lambda_decay=lambda_decay)

        summaries = []
        for i, item in enumerate(parsed_items):
            weight = float(weights[i]) if i < len(weights) else 0.0
            summaries.append(
                STACItemSummary(
                    item_id=item["item_id"],
                    datetime_str=item["datetime"],
                    cloud_cover_percent=item["cloud"],
                    bbox=item["bbox"],
                    band_urls=item["band_urls"],
                    care_recency_weight=weight,
                )
            )

        return summaries
