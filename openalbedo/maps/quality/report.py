"""One report from both tests: the JSON kept on the dataset, and the summary people read."""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from openalbedo.maps.quality import search_score


def build(search_rows: Optional[List[Dict[str, Any]]], coverage_summary: Optional[Dict[str, Any]],
          truth_saved: Optional[str] = None) -> Dict[str, Any]:
    rep: Dict[str, Any] = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if search_rows is not None:
        world = search_score.summarise([{**r, "all": "world"} for r in search_rows], "all")["world"]
        exact = sum(r.get("spot") == "openstreetmap" for r in search_rows)
        rep["search"] = {"answer_key_saved": truth_saved, "hit_m": search_score.HIT_M, "world": world,
                         "exact_spots": exact,
                         "continents": search_score.summarise(search_rows, "continent"),
                         "cities": search_score.summarise(search_rows, "city"),
                         "misses": [r for r in search_rows if not r["right_first"]]}
    if coverage_summary is not None:
        rep["coverage"] = coverage_summary
    return rep


def _pct(x: Optional[float]) -> str:
    return "–" if x is None else f"{100 * x:.0f}%"


def markdown(rep: Dict[str, Any], worst: int = 12) -> str:
    lines = ["## OpenAlbedo Maps: how good the map is", ""]
    s = rep.get("search")
    if s:
        w = s["world"]
        lines += [f"**Search**, {w['questions']} well-known places in {len(s['cities'])} cities "
                  f"(answer key from Wikidata, {s.get('answer_key_saved')}): right place first "
                  f"**{_pct(w['right_first'])}**, in the first five {_pct(w['in_top'])}, "
                  f"median error {w['median_error_m']} m, median time {w['median_ms']} ms. "
                  f"True spots: {s.get('exact_spots', 0)} exact from OpenStreetMap (linked by Wikidata id), "
                  f"the rest Wikidata's own point.", "",
                  "| Continent | Right first | In first five | Median error (m) |", "|---|---|---|---|"]
        for name, c in sorted(s["continents"].items(), key=lambda kv: kv[1]["right_first"]):
            lines.append(f"| {name} | {_pct(c['right_first'])} | {_pct(c['in_top'])} | {c['median_error_m']} |")
        lines += ["", f"Weakest {worst} cities:", "", "| City | Right first | Questions |", "|---|---|---|"]
        for name, c in sorted(s["cities"].items(), key=lambda kv: kv[1]["right_first"])[:worst]:
            lines.append(f"| {name} | {_pct(c['right_first'])} | {c['questions']} |")
        lines.append("")
    c = rep.get("coverage")
    if c:
        lines += [f"**Coverage**, {c['checked']} towns of 15,000 people or more checked ({c['towns']} sampled): "
                  f"roads in the centre {_pct(c['with_roads'])}, buildings {_pct(c['with_buildings'])}, "
                  f"barely mapped {_pct(c.get('thin'))}.", ""]
        if c.get("uncovered_countries"):
            lines += [f"No map file of ours covers towns in: {', '.join(c['uncovered_countries'])}.", ""]
        if c["holes"]:
            lines += ["Towns with no road in their centre:", "", "| Town | Country | People |", "|---|---|---|"]
            lines += [f"| {h['name']} | {h['country']} | {h['population']:,} |" for h in c["holes"][:worst]]
            lines.append("")
    return "\n".join(lines)
