"""Our map style draws what the tiles carry, and the building cap keeps a screen-shaped area."""
from types import SimpleNamespace

from shapely.geometry import Point

from openalbedo.engine.world_map import SPRITE, build_style, style_layers
from openalbedo.ingestion.overture import combine_tile_footprints


def test_map_draws_places_people_look_for():
    for theme in ("light", "dark"):
        layers = style_layers("src", theme)
        ids = [l["id"] for l in layers]
        assert len(ids) == len(set(ids))
        drawn = {l["source-layer"] for l in layers}
        assert {"poi", "aerodrome_label", "water_name", "place", "transportation_name"} <= drawn
        # MapLibre refuses data expressions in symbol-placement; one bad layer used to stop the rest.
        assert all(isinstance(l.get("layout", {}).get("symbol-placement", "point"), str) for l in layers)
        # Labels are drawn last so they sit on top.
        assert layers[-1]["id"] == "src-place"


def test_style_has_icons():
    region = {"url": "https://example.org/x.pmtiles", "center": [85.8, 20.3, 12], "minzoom": 0}
    assert build_style(region)["sprite"] == SPRITE


def test_building_cap_keeps_a_rectangle_shaped_like_the_view():
    # A wide view (4 units by 1) filled evenly with buildings.
    fps = [SimpleNamespace(building_id=f"{x}-{y}", polygon=Point(x / 10, y / 10).buffer(0.001))
           for x in range(-20, 21) for y in range(-5, 6)]
    kept = combine_tile_footprints([fps], -2.0, -0.5, 2.0, 0.5, max_buildings=100)
    xs = [f.polygon.centroid.x for f in kept]
    ys = [f.polygon.centroid.y for f in kept]
    # A circle would keep a round blob about 1.1 wide; the rectangle keeps the view's 4:1 shape.
    assert (max(xs) - min(xs)) >= 3 * (max(ys) - min(ys))
