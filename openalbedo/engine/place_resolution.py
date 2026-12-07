"""One place, many records: find the records that describe the same landmark and agree on
where it is.

Open place data comes from many contributors. A campus like ITER in Bhubaneswar appears as
"ITER", "ITER SOA University", "ITER , S.O.A University - I.E.T" and "ITER SOA University
ECE"; four of them sit on the campus and one, often the one with the cleanest name, sits
4 km away because someone typed the wrong address. Taking the best name match alone sends
people to the wrong place.

So, for landmark kinds only (a university, hospital, temple, station, airport, stadium,
park: places that exist once), records are grouped when their names share their distinctive
words and they lie within GROUP_KM of each other. When most of a group agrees on one spot
(a core of records within CORE_KM of each other), a record outside that core is a mistake:
it takes the core's position. The group then counts as one place, shown once.

Shops, pharmacies, banks and restaurants are left alone: Apollo Pharmacy really is in forty
places, and agreement between branches means nothing.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Dict, List, Optional, Set

GROUP_KM = 10.0
# Exactly the same name with two or more distinctive words ("Puri Jagannath Temple") this far
# from an agreeing group is a mistake too. One-word names ("Jagannath Temple", "Shiv Temple")
# are shared by many real places, and so are names made only of a city and a kind
# ("Bhubaneswar Railway Station": wrong records of it sit 45 km away, two of them), so they are not.
SAME_NAME_KM = 100.0
CORE_KM = 2.5   # a campus or hospital compound can be 2 km across

# Words that say what kind of place it is, or where, but not which one.
_GENERIC = {
    "the", "of", "and", "a", "an", "at", "in", "near", "de", "la", "le",
    "university", "univ", "college", "institute", "institution", "school", "campus", "department",
    "dept", "faculty", "hospital", "medical", "clinic", "centre", "center", "temple", "mandir",
    "masjid", "mosque", "church", "station", "railway", "junction", "airport", "international",
    "stadium", "park", "garden", "museum", "zoo", "main", "new", "old", "gate", "road", "square",
    "block", "building", "hall", "india", "odisha", "orissa", "bhubaneswar", "cuttack",
}
_LANDMARK_WORDS = (
    "university", "college", "school", "hospital", "aerodrome", "airport", "stadium", "place_of_worship",
    "temple", "church", "mosque", "museum", "zoo", "park", "station", "attraction", "monument", "castle",
    "library", "government", "courthouse", "town_hall",
)


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def identity(name: str) -> Set[str]:
    """What tells this place apart: its distinctive words, or, when every word is a common
    one ("Bhubaneswar Railway Station"), all of them."""
    core = core_words(name)
    if core:
        return core
    t = re.sub(r"(?<=\w)\.(?=\w)", "", _fold(name)).replace(".", "")
    return {w for w in re.findall(r"[^\W_]+", t) if w not in ("the", "of", "and")}


def core_words(name: str) -> Set[str]:
    """The words that tell this place from others of its kind: "ITER , S.O.A University - I.E.T"
    -> {"iter", "soa", "iet"}."""
    t = _fold(name)
    t = re.sub(r"(?<=\w)\.(?=\w)", "", t)  # S.O.A -> SOA
    t = t.replace(".", "")
    return {w for w in re.findall(r"[^\W_]+", t) if w not in _GENERIC and (len(w) > 1 or w.isdigit())}


def is_landmark(h: Dict[str, Any]) -> bool:
    what = f"{h.get('kind') or ''} {h.get('category') or ''} {h.get('feature_code') or ''}".lower()
    if h.get("geonameid"):
        return False  # towns and villages: names repeat for real, and GeoNames positions are good
    return any(w in what for w in _LANDMARK_WORDS)


def same_name(a: Set[str], b: Set[str]) -> bool:
    if not a or not b:
        return False
    return a <= b or b <= a or len(a & b) / len(a | b) >= 0.5


def km(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    la, lb = float(a["lat"]), float(b["lat"])
    dx = (float(a["lon"]) - float(b["lon"])) * math.cos(math.radians((la + lb) / 2))
    return 111.2 * math.hypot(la - lb, dx)


def resolve(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same hits (copies), landmarks given an "_entity" id; a record far from where the rest
    of its group agrees the place is takes their position and gets "moved_km"."""
    out = [dict(h) for h in hits]
    idx = [i for i, h in enumerate(out) if _has_point(h) and is_landmark(h)]
    words = {i: identity(out[i].get("name") or "") for i in idx}
    distinct = {i: len(core_words(out[i].get("name") or "")) >= 2 for i in idx}
    parent = {i: i for i in idx}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for x, i in enumerate(idx):
        for j in idx[x + 1:]:
            d = km(out[i], out[j])
            # Similar names nearby, or exactly the same name a little further away.
            if (d <= GROUP_KM and same_name(words[i], words[j])) or (
                    d <= SAME_NAME_KM and words[i] == words[j] and distinct[i]):
                parent[find(i)] = find(j)
    groups: Dict[int, List[int]] = {}
    for i in idx:
        groups.setdefault(find(i), []).append(i)
    for root, members in groups.items():
        if len(members) < 2:
            continue
        core = _core(out, members)
        if core is None:
            continue  # no clear majority on where it is: show each record as it is
        for i in members:
            out[i]["_entity"] = root
        clat = sum(float(out[i]["lat"]) for i in core) / len(core)
        clon = sum(float(out[i]["lon"]) for i in core) / len(core)
        centre = {"lat": clat, "lon": clon}
        for i in members:
            if i not in core:
                out[i]["moved_km"] = round(km(out[i], centre), 2)
                out[i]["lat"], out[i]["lon"] = clat, clon
    return out


def _core(out: List[Dict[str, Any]], members: List[int]) -> Optional[List[int]]:
    """The records that agree: the largest set within CORE_KM of one of them, if it is more
    than half of the group and at least two records. None when there is no clear majority."""
    best: List[int] = []
    for i in members:
        near = [j for j in members if km(out[i], out[j]) <= CORE_KM]
        if len(near) > len(best):
            best = near
    if len(best) >= 2 and len(best) * 2 > len(members):
        return best
    return None


def _has_point(h: Dict[str, Any]) -> bool:
    try:
        float(h.get("lat")), float(h.get("lon"))
        return True
    except (TypeError, ValueError):
        return False
