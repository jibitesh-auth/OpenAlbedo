"""
Global OpenStreetMap (OSM) & Nominatim Explorer Client.

Enables OpenAlbedo to fly to and evaluate ANY city or neighborhood on Earth
using zero-credential public OpenStreetMap building footprints via Overpass API
and city geocoding via Nominatim.
"""

import math
import re
from typing import Dict, Any, List, Optional, Tuple, NamedTuple
import requests
from shapely.geometry import Polygon

from openalbedo.models.cnn import RooftopMaterial
import logging

logger = logging.getLogger(__name__)


OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
USER_AGENT = "OpenAlbedo/1.0 (https://github.com/openalbedo; Urban Climate Research)"


class CityLocation(NamedTuple):
    query: str
    display_name: str
    lat: float
    lon: float
    bbox: Tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)


class OSMBuildingFootprint(NamedTuple):
    building_id: str
    name: str
    typology: str
    polygon: Polygon
    height_m: float
    street_width_m: float
    inferred_material: RooftopMaterial
    estimated_albedo: float
    scenario: Any
    tags: Dict[str, str]


def infer_osm_building_attributes(
    tags: Dict[str, str],
    polygon: Optional[Polygon] = None,
) -> Tuple[str, str, float, float, RooftopMaterial, float, Any]:
    """
    Extracts or infers physical attributes from OpenStreetMap building tags:
    Returns (name, typology, height_m, street_width_m, material, estimated_albedo, scenario)
    """
    b_type = tags.get("building", "yes").lower()
    name = tags.get("name") or f"OSM {b_type.replace('_', ' ').title()}"

    # 1. Height parsing (OSM height tag or building:levels * 3.2m)
    height_m = 6.4
    raw_height = tags.get("height")
    raw_levels = tags.get("building:levels")
    if raw_height:
        try:
            match = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(m|met(?:re|er)s?|ft|feet|foot|')?", str(raw_height).lower())
            if match:
                value = float(match.group(1))
                unit = match.group(2) or "m"
                if unit.startswith("ft") or unit in {"feet", "foot", "'"}:
                    value *= 0.3048
                height_m = max(2.5, min(200.0, value))
        except (ValueError, IndexError):
            pass
    elif raw_levels:
        try:
            levels = float(raw_levels.split(";")[0])
            height_m = max(2.6, min(200.0, levels * 3.2))
        except ValueError:
            pass
    elif b_type in {"industrial", "warehouse", "shed"}:
        height_m = 7.5
    elif b_type in {"commercial", "office", "retail", "apartments", "hotel"}:
        height_m = 14.0
    elif b_type in {"hospital", "school", "university", "college"}:
        height_m = 9.0
    elif b_type in {"hut", "cabin", "shanty", "garage"}:
        height_m = 2.8

    # 2. Typology and Scenario assignment
    if b_type in {"hospital", "clinic", "school", "university", "college", "kindergarten", "public"}:
        typology = "School/Hospital"
        scenario = 1
    elif b_type in {"shanty", "slum", "informal"}:
        typology = "Slum/Informal"
        scenario = 2
    elif b_type in {"commercial", "office", "retail", "industrial", "warehouse", "supermarket", "mall"}:
        typology = "Commercial/Office"
        scenario = 3
    else:
        typology = "Residential"
        scenario = "General"

    # 3. Physical Substrate Material & Physical Prior Default Albedo
    roof_mat_tag = tags.get("roof:material", "").lower()
    roof_colour = tags.get("roof:colour", "").lower()

    if "green" in roof_mat_tag or "grass" in roof_mat_tag or "vegetation" in roof_mat_tag:
        material = RooftopMaterial.GREEN_ROOF
        est_albedo = 0.20
    elif "metal" in roof_mat_tag or "zinc" in roof_mat_tag or "tin" in roof_mat_tag or b_type in {"warehouse", "industrial", "shed", "hut"}:
        material = RooftopMaterial.CORRUGATED_METAL
        est_albedo = 0.19
    elif "tile" in roof_mat_tag or "terracotta" in roof_mat_tag or "slate" in roof_mat_tag or b_type in {"house", "detached"}:
        material = RooftopMaterial.CLAY_TILE
        est_albedo = 0.27
    elif "membrane" in roof_mat_tag or "white" in roof_colour:
        material = RooftopMaterial.COOL_MEMBRANE
        est_albedo = 0.72
    else:
        material = RooftopMaterial.REINFORCED_CONCRETE
        est_albedo = 0.23

    # 4. Estimate representative corridor width
    street_width_m = 12.0 if height_m < 18.0 else 14.0

    return name, typology, height_m, street_width_m, material, est_albedo, scenario


class GlobalOSMClient:
    """
    Zero-credential global client for Nominatim geocoding and Overpass building footprints.
    """
    def __init__(self, timeout_seconds: int = 8):
        self.timeout_seconds = timeout_seconds

    def _build_location(self, query: str, display_name: str, lat: float, lon: float) -> CityLocation:
        d_lat = 0.0020
        d_lon = 0.0020 / max(0.2, math.cos(math.radians(lat)))
        bbox = (
            round(lon - d_lon, 6),
            round(lat - d_lat, 6),
            round(lon + d_lon, 6),
            round(lat + d_lat, 6),
        )
        return CityLocation(
            query=query,
            display_name=display_name,
            lat=lat,
            lon=lon,
            bbox=bbox,
        )

    def _search_nominatim(self, q: str) -> Optional[CityLocation]:
        resp = requests.get(
            NOMINATIM_SEARCH_URL,
            params={"q": q, "format": "json", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()
        results = resp.json()
        if not results:
            return None
        top = results[0]
        return self._build_location(q, top.get("display_name", q), float(top["lat"]), float(top["lon"]))

    def _search_photon(
        self,
        q: str,
        limit: int = 5,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        lang: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"q": q, "limit": limit}
        if lang:
            params["lang"] = lang
        if lat is not None and lon is not None:
            params["lat"] = round(lat, 4)
            params["lon"] = round(lon, 4)
        try:
            resp = requests.get(
                PHOTON_SEARCH_URL,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=min(self.timeout_seconds, 6),
            )
            if resp.status_code != 200:
                return []
            return resp.json().get("features", [])
        except Exception:
            return []

    @staticmethod
    def _format_photon_label(props: Dict[str, Any]) -> str:
        parts = []
        for k in ["name", "street", "district", "locality", "city", "county", "state", "country"]:
            val = props.get(k)
            if val and str(val) not in parts:
                parts.append(str(val))
        return ", ".join(parts) if parts else "Selected Location"

    @staticmethod
    def _is_relevant_hit(query: str, label: str) -> bool:
        import re
        q_tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) >= 2]
        l_tokens = set(re.findall(r"[a-z0-9]+", label.lower()))
        if not q_tokens:
            return True
        matched = sum(1 for qt in q_tokens if qt in l_tokens or any(lt.startswith(qt) for lt in l_tokens))
        return matched == len(q_tokens) if len(q_tokens) <= 2 else matched >= max(2, len(q_tokens) - 1)

    def autocomplete_places(
        self,
        query: str,
        limit: int = 6,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        commercial_fallback: bool = True,
        keyword_fallback: bool = True,
    ) -> List[Dict[str, Any]]:
        """Google-Maps-style fuzzy autocomplete for any street, landmark, town, or village globally.

        commercial_fallback adds Esri's geocoder when OSM has no good hit. The public map API
        turns it off: Esri's results may not be passed on to third parties."""
        if not query or len(query.strip()) < 2:
            return []
        clean_q = query.strip()
        # Two searches at once: English names ("Eiffel Tower" is "Tour Eiffel" in OSM's own
        # name field) and local names ("KIIT University" is only found that way). English first.
        if all(ord(c) < 0x250 for c in clean_q):
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                en = pool.submit(self._search_photon, clean_q, limit, lat, lon, "en")
                local = pool.submit(self._search_photon, clean_q, limit, lat, lon)
                features = en.result() + local.result()
        else:
            features = self._search_photon(clean_q, limit=limit, lat=lat, lon=lon)
        out: List[Dict[str, Any]] = []
        seen_names = set()
        for f in features:
            coords = (f.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                continue
            label = self._format_photon_label(f.get("properties") or {})
            if label in seen_names:
                continue
            seen_names.add(label)
            props = f.get("properties") or {}
            out.append({
                "display_name": label,
                "name": props.get("name") or label.split(",")[0],
                "lon": float(coords[0]),
                "lat": float(coords[1]),
                "country": props.get("country", ""),
                "kind": f"{props.get('osm_key', '')}={props.get('osm_value', '')}",
            })

        # If multi-word landmark has no strong match (e.g. 'ITER SOA'), add biased leading-keyword local hits
        words = clean_q.split()
        if keyword_fallback and len(words) >= 2 and lat is not None and lon is not None and not any(self._is_relevant_hit(clean_q, x["display_name"]) for x in out):
            for f in self._search_photon(words[0], limit=limit, lat=lat, lon=lon):
                coords = (f.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                if abs(float(coords[1]) - lat) > 3.0 or abs(float(coords[0]) - lon) > 3.0:
                    continue
                label = self._format_photon_label(f.get("properties") or {})
                if label in seen_names:
                    continue
                seen_names.add(label)
                out.insert(0, {
                    "display_name": label,
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "country": (f.get("properties") or {}).get("country", ""),
                })

        # Blend ArcGIS World Geocoder commercial POI/colony candidates when OSM lacks strong hits
        if commercial_fallback and not any(self._is_relevant_hit(clean_q, x["display_name"]) for x in out):
            for hit in self._search_arcgis_candidates(clean_q, max_locations=3, lat=lat, lon=lon):
                label = hit["display_name"]
                if label in seen_names:
                    continue
                seen_names.add(label)
                out.insert(0, {
                    "display_name": label,
                    "lon": hit["lon"],
                    "lat": hit["lat"],
                    "country": hit.get("country", ""),
                })
        return out[: limit * 2]  # both languages; the caller ranks and trims

    def _search_arcgis_candidates(
        self,
        query: str,
        max_locations: int = 3,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Queries ESRI ArcGIS World Geocoding (HERE/TomTom global POI & colony directory, zero key)."""
        params: Dict[str, Any] = {
            "SingleLine": query,
            "f": "json",
            "maxLocations": max_locations,
            "outFields": "Match_addr,PlaceName,City,Region,Country",
        }
        if lat is not None and lon is not None:
            params["location"] = f"{round(lon, 4)},{round(lat, 4)}"
        try:
            r = requests.get(
                "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates",
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=min(self.timeout_seconds, 6),
            )
            if r.status_code != 200:
                return []
            cands = r.json().get("candidates") or []
            out: List[Dict[str, Any]] = []
            for c in cands:
                score = float(c.get("score", 0.0))
                loc = c.get("location") or {}
                if score < 82.0 or "x" not in loc or "y" not in loc:
                    continue
                attrs = c.get("attributes") or {}
                parts = []
                for k in ("PlaceName", "Match_addr", "City", "Region", "Country"):
                    v = attrs.get(k)
                    if v and str(v) not in parts:
                        parts.append(str(v))
                label = ", ".join(parts) if parts else str(c.get("address", query))
                out.append({
                    "display_name": label,
                    "lon": float(loc["x"]),
                    "lat": float(loc["y"]),
                    "score": score,
                    "country": str(attrs.get("Country", "")),
                })
            return out
        except Exception:
            return []

    def geocode_city(
        self,
        query: str,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
    ) -> Optional[CityLocation]:
        """
        Resolves any global address, landmark, town, or village using a cascading resolver:
        1) Nominatim exact query
        2) Photon fuzzy OSM search (validating token relevance)
        3) ArcGIS World Geocoder (HERE/TomTom colonies, schools, apartments globally)
        4) Landmark-preserving progressive trimming + Wikipedia + Open-Meteo Gazetteer
        """
        clean_q = query.strip()
        from concurrent.futures import ThreadPoolExecutor

        def _try_nom():
            try:
                return self._search_nominatim(clean_q)
            except Exception:
                return None

        def _try_photon():
            return self._search_photon(clean_q, limit=5, lat=lat, lon=lon)

        def _try_arcgis():
            return self._search_arcgis_candidates(clean_q, max_locations=3, lat=lat, lon=lon)

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_nom = pool.submit(_try_nom)
            f_pho = pool.submit(_try_photon)
            f_arc = pool.submit(_try_arcgis)
            loc = f_nom.result()
            if loc is not None:
                return loc
            photon_hits = f_pho.result()
            for h in photon_hits:
                label = self._format_photon_label(h.get("properties", {}))
                if self._is_relevant_hit(clean_q, label):
                    coords = h["geometry"]["coordinates"]
                    return self._build_location(clean_q, label, float(coords[1]), float(coords[0]))
            arc_hits = f_arc.result()
            for ah in arc_hits:
                if ah["score"] >= 84.0 and self._is_relevant_hit(clean_q, ah["display_name"]):
                    return self._build_location(clean_q, ah["display_name"], ah["lat"], ah["lon"])

        # Build candidates keeping landmark keywords ahead of broad locality-only fallbacks
        comma_parts = [p.strip() for p in clean_q.split(",") if p.strip()]
        candidates: List[str] = []
        if len(comma_parts) >= 2:
            lead_words = comma_parts[0].split()
            city_tail = comma_parts[-1]
            if len(lead_words) >= 2:
                candidates.append(f"{lead_words[0]} {lead_words[1]} {city_tail}")
            candidates.append(f"{lead_words[0]} {city_tail}")
            candidates.append(f"{lead_words[0]} {comma_parts[1]} {city_tail}" if len(comma_parts) > 2 else f"{comma_parts[0]} {city_tail}")
        elif " " in clean_q and len(clean_q.split()) >= 2:
            words = clean_q.split()
            candidates.append(f"{words[0]} {words[-1]}")
            candidates.append(words[0])

        for i in range(1, len(comma_parts)):
            candidates.append(", ".join(comma_parts[i:]))

        seen_q = set()
        for sub_q in candidates:
            if not sub_q or sub_q.lower() in seen_q:
                continue
            seen_q.add(sub_q.lower())
            hits = self._search_photon(sub_q, limit=5, lat=lat, lon=lon)
            for h in hits:
                label = self._format_photon_label(h.get("properties", {}))
                coords = h["geometry"]["coordinates"]
                # Single-token acronym fallback only accepts nearby hits if biased
                if " " not in sub_q and lat is not None and lon is not None:
                    if abs(float(coords[1]) - lat) > 3.0 or abs(float(coords[0]) - lon) > 3.0:
                        continue
                if self._is_relevant_hit(sub_q, label):
                    return self._build_location(clean_q, label, float(coords[1]), float(coords[0]))

        if photon_hits:
            coords = photon_hits[0]["geometry"]["coordinates"]
            return self._build_location(
                clean_q,
                self._format_photon_label(photon_hits[0].get("properties", {})),
                float(coords[1]),
                float(coords[0]),
            )

        # 4) Free Wikipedia Geosearch fallback for schools, colleges, and landmarks worldwide
        wiki_loc = self._search_wikipedia_geosearch(clean_q)
        if wiki_loc is not None:
            return wiki_loc

        # 5) Free Open-Meteo Global Gazetteer fallback for any town, village, or district worldwide
        om_loc = self._search_open_meteo_gazetteer(clean_q)
        if om_loc is not None:
            return om_loc

        return None

    def _search_wikipedia_geosearch(self, query: str) -> Optional[CityLocation]:
        try:
            r = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": query,
                    "gsrlimit": 3,
                    "prop": "coordinates",
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=min(self.timeout_seconds, 5),
            )
            if r.status_code != 200:
                return None
            pages = r.json().get("query", {}).get("pages", {})
            for p in pages.values():
                coords = p.get("coordinates") or []
                if coords:
                    return self._build_location(
                        query,
                        str(p.get("title", query)),
                        float(coords[0]["lat"]),
                        float(coords[0]["lon"]),
                    )
        except Exception as exc:
            logger.debug("Optional lookup failed: %s", exc)
        return None

    def _search_open_meteo_gazetteer(self, query: str) -> Optional[CityLocation]:
        name_part = query.split(",")[0].strip() if "," in query else query
        try:
            r = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": name_part, "count": 3},
                headers={"User-Agent": USER_AGENT},
                timeout=min(self.timeout_seconds, 5),
            )
            if r.status_code != 200:
                return None
            results = r.json().get("results") or []
            if results:
                top = results[0]
                label = ", ".join(str(x) for x in [top.get("name"), top.get("admin1"), top.get("country")] if x)
                return self._build_location(query, label, float(top["latitude"]), float(top["longitude"]))
        except Exception as exc:
            logger.debug("Optional lookup failed: %s", exc)
        return None

    def fetch_live_weather(self, lat: float, lon: float) -> Optional[Dict[str, Any]]:
        """Fetches real-time air temperature, humidity, and shortwave solar irradiance via free Open-Meteo API."""
        try:
            resp = requests.get(
                OPEN_METEO_URL,
                params={
                    "latitude": round(lat, 4),
                    "longitude": round(lon, 4),
                    "current": "temperature_2m,relative_humidity_2m,shortwave_radiation",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=min(self.timeout_seconds, 6),
            )
            if resp.status_code != 200:
                return None
            cur = resp.json().get("current") or {}
            raw_t = cur.get("temperature_2m")
            raw_rh = cur.get("relative_humidity_2m")
            raw_rad = cur.get("shortwave_radiation")
            return {
                "t_amb": round(float(32.0 if raw_t is None else raw_t), 1),
                "rh_amb": round(float(55.0 if raw_rh is None else raw_rh), 0),
                # Night-time shortwave radiation is legitimately 0 W/m²; a
                # positive floor would fabricate solar gain in CRIMS.
                "i_solar": round(max(0.0, float(550.0 if raw_rad is None else raw_rad)), 0),
                "time": cur.get("time", ""),
                "source": "open-meteo_live",
            }
        except Exception:
            return None

    def fetch_nearby_street_photo(self, lat: float, lon: float) -> Dict[str, Any]:
        """
        Fetches free, zero-API-key nearby ground/street-level context photos via:
        1) Panoramax (open federated street imagery)
        2) Wikimedia Commons Geosearch (open global landmark & street photography)
        """
        headers = {"User-Agent": USER_AGENT}
        try:
            pr = requests.get(
                "https://api.panoramax.xyz/api/search",
                params={"place_position": f"{round(lon, 5)},{round(lat, 5)}", "place_distance": "0-1200", "limit": 1},
                headers=headers,
                timeout=min(self.timeout_seconds, 5),
            )
            if pr.status_code == 200:
                feats = pr.json().get("features", [])
                if feats:
                    assets = feats[0].get("assets", {})
                    url = (assets.get("sd") or assets.get("hd") or {}).get("href")
                    if url:
                        return {
                            "available": True,
                            "image_url": url,
                            "title": "Panoramax Open Street View",
                            "source": "Panoramax",
                        }
        except Exception as exc:
            logger.debug("Optional lookup failed: %s", exc)

        try:
            wr = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "geosearch",
                    "ggscoord": f"{round(lat, 5)}|{round(lon, 5)}",
                    "ggsradius": 1800,
                    "ggslimit": 2,
                    "ggsnamespace": 6,
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "iiurlwidth": 480,
                    "format": "json",
                },
                headers=headers,
                timeout=min(self.timeout_seconds, 5),
            )
            if wr.status_code == 200:
                pages = wr.json().get("query", {}).get("pages", {})
                for page in pages.values():
                    infos = page.get("imageinfo") or []
                    if infos and infos[0].get("thumburl"):
                        raw_title = str(page.get("title", "Nearby Ground View")).replace("File:", "").rsplit(".", 1)[0]
                        return {
                            "available": True,
                            "image_url": infos[0]["thumburl"],
                            "title": raw_title.replace("_", " ")[:64],
                            "source": "Wikimedia Commons",
                        }
        except Exception as exc:
            logger.debug("Optional lookup failed: %s", exc)

        return {"available": False, "image_url": None, "title": None, "source": None}

    def fetch_buildings_in_bbox(
        self,
        min_lon: float,
        min_lat: float,
        max_lon: float,
        max_lat: float,
        max_buildings: int = 150,
    ) -> List[OSMBuildingFootprint]:
        """
        Queries OpenStreetMap Overpass API for real building footprint polygons
        within any bounding box globally.
        """
        # Clamp span to prevent oversized Overpass timeouts (~0.025 deg max per edge)
        span_lat = abs(max_lat - min_lat)
        span_lon = abs(max_lon - min_lon)
        if span_lat > 0.025 or span_lon > 0.025:
            mid_lat = (min_lat + max_lat) / 2.0
            mid_lon = (min_lon + max_lon) / 2.0
            min_lat, max_lat = mid_lat - 0.006, mid_lat + 0.006
            min_lon, max_lon = mid_lon - 0.006, mid_lon + 0.006

        overpass_query = f"""
        [out:json][timeout:7];
        (
          way["building"]({min_lat},{min_lon},{max_lat},{max_lon});
        );
        out body geom({min_lat},{min_lon},{max_lat},{max_lon}) {max_buildings};
        """

        data = None
        last_err = None
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                resp = requests.post(
                    endpoint,
                    data={"data": overpass_query},
                    headers={"User-Agent": USER_AGENT},
                    timeout=self.timeout_seconds,
                )
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as exc:
                last_err = exc
                continue

        if data is None:
            raise RuntimeError(f"Overpass API unavailable across endpoints: {last_err}")

        footprints: List[OSMBuildingFootprint] = []
        for elem in data.get("elements", []):
            if elem.get("type") != "way" or "geometry" not in elem:
                continue

            coords = [
                (float(pt["lon"]), float(pt["lat"]))
                for pt in elem["geometry"]
                if isinstance(pt, dict) and "lon" in pt and "lat" in pt
            ]
            if len(coords) < 3:
                continue
            if coords[0] != coords[-1]:
                coords.append(coords[0])

            poly = Polygon(coords)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty or not isinstance(poly, Polygon) or poly.area <= 0:
                continue

            tags = {str(k): str(v) for k, v in elem.get("tags", {}).items()}
            name, typology, height_m, street_width_m, material, est_albedo, scenario = infer_osm_building_attributes(tags)

            footprints.append(
                OSMBuildingFootprint(
                    building_id=f"OSM_{elem['id']}",
                    name=name,
                    typology=typology,
                    polygon=poly,
                    height_m=height_m,
                    street_width_m=street_width_m,
                    inferred_material=material,
                    estimated_albedo=est_albedo,
                    scenario=scenario,
                    tags=tags,
                )
            )

        return footprints
