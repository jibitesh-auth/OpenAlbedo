"""When a search is a kind of place, not a name.

"airport", "hospital near me", "petrol pump": people want the nearest ones of that kind, not
a place whose name happens to be "Airport" (there is one in Honolulu). This is what every
good map does first. A search with a name in it ("AIIMS hospital", "Biju Patnaik airport")
is a name search and is left to the normal ranking.

Each kind lists the category values it covers in both our sources: Overture's categories
and OpenStreetMap's tag values (the names files keep the value, such as "aerodrome").
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from openalbedo.engine.map_lookup import NEARBY_KINDS, distance_m

# phrases -> (categories, how far to look in km)
_INTENTS: List[Tuple[Tuple[str, ...], Tuple[str, ...], float]] = [
    (("airport", "aerodrome", "airfield"), ("airport", "aerodrome", "airport_terminal"), 250.0),
    (("hospital", "emergency", "casualty"), NEARBY_KINDS["hospital"], 25.0),
    (("clinic", "doctor", "health centre", "health center", "dispensary"), NEARBY_KINDS["clinic"] + ("clinic", "doctors"), 15.0),
    (("pharmacy", "chemist", "medical store", "medical shop", "medicine shop", "drug store"),
     NEARBY_KINDS["pharmacy"] + ("pharmacy",), 10.0),
    (("police", "police station", "thana"), NEARBY_KINDS["police"] + ("police",), 20.0),
    (("fire station", "fire brigade"), NEARBY_KINDS["fire"] + ("fire_station",), 25.0),
    (("petrol pump", "petrol", "fuel", "gas station", "diesel", "petrol bunk", "fuel station"),
     NEARBY_KINDS["fuel"] + ("fuel",), 20.0),
    (("ev charging", "charging station"), NEARBY_KINDS["ev_charging"] + ("charging_station",), 30.0),
    (("atm",), NEARBY_KINDS["atm"], 5.0),
    (("bank",), NEARBY_KINDS["bank"] + ("bank",), 10.0),
    (("railway station", "train station", "station"), NEARBY_KINDS["train_station"], 60.0),
    (("bus stand", "bus station", "bus terminal", "bus depot"), NEARBY_KINDS["bus_station"] + ("transit_station",), 40.0),
    # OpenStreetMap tags every temple, mosque and church "place_of_worship"; in India most are temples.
    (("temple", "mandir"), ("hindu_temple", "buddhist_temple", "jain_temple", "sikh_temple", "place_of_worship"), 10.0),
    (("mosque", "masjid"), ("mosque",), 10.0),
    (("church",), ("church_cathedral", "church"), 15.0),
    (("hotel", "lodge"), NEARBY_KINDS["hotel"] + ("hotel", "guest_house"), 15.0),
    (("restaurant", "food"), ("restaurant", "fast_food_restaurant", "fast_food", "indian_restaurant"), 5.0),
    (("cafe", "coffee"), ("cafe", "coffee_shop"), 5.0),
    (("mall", "shopping mall"), ("shopping_mall", "mall"), 20.0),
    (("park", "garden"), ("park", "garden"), 10.0),
    (("school",), NEARBY_KINDS["school"], 10.0),
    (("college", "university"), NEARBY_KINDS["college"] + ("university", "college"), 30.0),
    (("toilet", "washroom", "public toilet"), NEARBY_KINDS["toilet"] + ("toilets",), 5.0),
    (("cinema", "movie theatre", "movie theater", "multiplex"), ("movie_theater", "cinema"), 20.0),
    (("supermarket", "grocery"), ("supermarket", "grocery_store"), 10.0),
    (("post office",), ("post_office",), 15.0),
]
# Kinds where OpenStreetMap is the reliable source: Overture's "train_station" and "airport"
# hold many offices and agents, some placed far from any station.
_OSM_FIRST = {"airport", "aerodrome", "airfield", "railway station", "train station", "station",
              "bus stand", "bus station", "bus terminal", "bus depot"}
_TAILS = (" near me", " nearby", " near by", " around me", " close to me", " closest", " nearest")
_HEADS = ("nearest ", "closest ", "nearby ")


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^\w ]+", " ", t)).strip()


def intent(query: str) -> Optional[Tuple[str, Tuple[str, ...], float]]:
    """(the kind as typed, its categories, how far to look in km), or None for a name search."""
    q = _fold(query)
    for tail in _TAILS:
        if q.endswith(tail):
            q = q[: -len(tail)].strip()
    for head in _HEADS:
        if q.startswith(head):
            q = q[len(head):].strip()
    candidates = {q, q[:-1] if q.endswith("s") else q, q[:-2] if q.endswith("es") else q}
    for phrases, cats, radius in _INTENTS:
        for p in phrases:
            if p in candidates:
                return p, cats, radius
    return None


def named_kind(query: str) -> Optional[Tuple[str, Tuple[str, ...], float]]:
    """(the name, the kind's categories, how far to look in km) for "<name> <kind>" or
    "<kind> <name>": "bhubaneswar railway station", "biju patnaik airport". None otherwise."""
    q = _fold(query)
    if intent(q) is not None:
        return None  # "railway station" is a kind, not a station named "railway"
    best = None
    for phrases, cats, radius in _INTENTS:
        for p in phrases:
            for name in (q[: -len(p)].strip() if q.endswith(" " + p) else "",
                         q[len(p):].strip() if q.startswith(p + " ") else ""):
                if name and (best is None or len(p) > best[3]):
                    best = (name, cats, radius, len(p))
    return None if best is None else best[:3]


def named_of_kind(places, query: str, lat: float, lon: float, limit: int = 3) -> List[Dict[str, Any]]:
    """OpenStreetMap places of the kind in the search whose name holds the rest of it, nearest first: "bhubaneswar railway station" is the station OpenStreetMap
    calls "Bhubaneswar", not an Overture record of that full name placed 45 km away. Empty when
    the search is not "<name> <kind>" or nothing near matches."""
    found = named_kind(query)
    if found is None:
        return []
    name, cats, radius = found
    words = name.split()
    out = []
    for row in places.near(lat, lon, max(radius, 30.0), cats, 0.0):
        n, cat, addr, plat, plon, conf, *rest = row
        if conf is None or conf < 0.95:
            continue  # only OpenStreetMap: other records go through the normal ranking, checked
        text = _fold(n)
        if not all(re.search(r"\b" + re.escape(w), text) for w in words):
            continue
        d = distance_m(lat, lon, plat, plon)
        out.append({"name": n, "display_name": f"{n}, {addr}" if addr else n, "lat": plat, "lon": plon,
                    "category": cat, "kind": cat, "confidence": conf, "distance_m": round(d),
                    "_osm": conf is not None and conf >= 0.95})
    out.sort(key=lambda h: h["distance_m"])
    for h in out:
        h.pop("_osm", None)
    return out[:limit]


def nearest_of_kind(places, query: str, lat: float, lon: float, limit: int = 6) -> Optional[List[Dict[str, Any]]]:
    """The nearest places of the kind searched for, closest first, or None if the search is a name.
    An empty list means it is a kind, but none is near."""
    found = intent(query)
    if found is None:
        return None
    phrase, cats, radius = found
    out: List[Dict[str, Any]] = []
    seen = set()
    for radius_km in (radius / 5, radius):  # a small box first: dense cities answer from it
        rows = places.near(lat, lon, radius_km, cats, 0.0)
        for name, cat, addr, plat, plon, conf, *_ in rows:
            d = distance_m(lat, lon, plat, plon)
            key = (_fold(name), round(plat, 3), round(plon, 3))
            if d > radius_km * 1000 or key in seen:
                continue
            seen.add(key)
            km = d / 1000
            label = f"{name}, {addr}" if addr else name
            out.append({"name": name, "display_name": f"{label} · {km:.1f} km" if km >= 1 else f"{label} · {d:.0f} m",
                        "lat": plat, "lon": plon, "category": cat, "kind": cat, "confidence": conf,
                        "distance_m": round(d), "_osm": conf is not None and conf >= 0.95})
        if len(out) >= limit:
            break
    if phrase in _OSM_FIRST and any(h["_osm"] for h in out):
        out = [h for h in out if h["_osm"]]
    out.sort(key=lambda h: h["distance_m"])
    for h in out:
        h.pop("_osm", None)
    return out[:limit]
