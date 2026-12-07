"""How good the map is, everywhere: the world search and coverage test.

    python scripts/map_benchmark.py                           # both tests, summary printed
    python scripts/map_benchmark.py --only search --cities Bhubaneswar,London
    python scripts/map_benchmark.py --out data/map_benchmark.json --summary "$GITHUB_STEP_SUMMARY"
    python scripts/map_benchmark.py --refresh-truth           # rebuild the answer key from Wikidata
    python scripts/map_benchmark.py --link-osm                # add OpenStreetMap's exact spots to it

The tests themselves live in openalbedo/maps/quality/ (see its __init__ for what they measure).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openalbedo.maps.quality import cities, coverage, report, search_score, truth  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", choices=["search", "coverage"], help="run one test")
    ap.add_argument("--cities", help="search test: these cities only, comma separated")
    ap.add_argument("--refresh-truth", action="store_true", help="rebuild the answer key from Wikidata and stop")
    ap.add_argument("--link-osm", action="store_true",
                    help="give the answer key OpenStreetMap's exact spot of each linked landmark and stop")
    ap.add_argument("--out", type=Path, help="write the full report (JSON) here")
    ap.add_argument("--summary", help="append the Markdown summary here (the GitHub run page)")
    a = ap.parse_args()

    if a.refresh_truth:
        key = truth.refresh()
        print(f"{len(key['questions'])} questions saved to {truth.TRUTH_PATH}")
        return

    if a.link_osm:
        from openalbedo.ingestion.places_index import PLACES_DIR, PlacesIndex

        key = truth.load()
        idx = PlacesIndex(PLACES_DIR)
        for c in cities.CITIES:
            idx.prepare(c.lat, c.lon)  # the names files of every test city's regions
        n = truth.link_osm(key["questions"], truth.osm_lookup(PLACES_DIR))
        key["osm_linked"] = n
        truth.TRUTH_PATH.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{n} of {len(key['questions'])} places now have OpenStreetMap's exact spot")
        return

    search_rows = cov = saved = None
    if a.only in (None, "search"):
        key = truth.load()
        saved = key.get("saved")
        wanted = {c.strip().casefold() for c in a.cities.split(",")} if a.cities else None
        qs = [q for q in key["questions"] if wanted is None or q["city"].casefold() in wanted]
        centre = {c.name: (c.lat, c.lon) for c in cities.CITIES}
        print(f"Search: {len(qs)} questions")
        search_rows = search_score.run(qs, centre)
    if a.only in (None, "coverage"):
        from openalbedo.engine import world_map

        sample = coverage.towns()
        print(f"Coverage: {len(sample)} towns")
        cov = coverage.summarise(coverage.run(sample, world_map.get_manifest()))

    rep = report.build(search_rows, cov, saved)
    text = report.markdown(rep)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
