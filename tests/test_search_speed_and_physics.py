"""Search answers from our own data first; the new physics pieces behave as described."""
import numpy as np
from shapely.geometry import Point, box

from openalbedo.core.geometry import measure_street_gaps
from openalbedo.core.heat_dose import BUILDS, _esat_np, indoor_vapour_rise_kpa, wet_bulb_from_vapour
from openalbedo.cuda.accelerator import wet_bulb_np
from openalbedo.engine.economics import cool_roof_economics, roof_heat_kept_out_w_m2
from openalbedo.ingestion import places_index


def _index(tmp_path):
    conn = places_index.create(tmp_path / "places_test.db")
    places_index.add_rows(conn, [
        ("Apollo Pharmacy ITER College Road", "pharmacy", "Jagamara, Bhubaneswar", 20.25, 85.80, 0.9),
        ("ITER SOA University", "college_university", "Bhubaneswar", 20.2494, 85.8006, 0.95),
        ("Esplanade One Mall", "shopping_mall", "Rasulgarh, Bhubaneswar", 20.29, 85.86, 0.9),
    ])
    conn.execute("INSERT INTO meta VALUES ('bbox', '85,20,86,21')")
    conn.commit()
    conn.close()
    return places_index.PlacesIndex(tmp_path)


def test_places_index_finds_local_places_by_every_word(tmp_path):
    idx = _index(tmp_path)
    assert idx.count() == 3
    hits = idx.search("apollo pharm", lat=20.25, lon=85.8)   # last word half typed
    assert hits and hits[0]["name"].startswith("Apollo Pharmacy")
    assert idx.search("iter soa c block") == []                 # every word must match
    assert idx.search("ITER soa")[0]["kind"] == "amenity=university"


def test_search_drops_words_until_something_matches(tmp_path, monkeypatch):
    import importlib

    app_mod = importlib.import_module("openalbedo.api.app")
    idx = _index(tmp_path)
    monkeypatch.setattr(app_mod, "get_places_index", lambda: idx)

    class NoOutside:
        def autocomplete_places(self, *a, **k):
            return []

    monkeypatch.setattr(app_mod, "get_osm_client", lambda: NoOutside())
    res = app_mod.suggest_global_places(q="iter soa c block", limit=5, lat=20.25, lon=85.8)
    assert res["suggestions"][0]["name"] == "ITER SOA University"
    assert '"iter soa"' in res["note"]


def test_street_gaps_are_measured_not_assumed():
    mx = 1 / (111320.0 * np.cos(np.radians(20.25)))  # a metre east-west, in degrees here
    my = 1 / 110574.0
    row = [box(85.8 + i * 20 * mx, 20.25, 85.8 + (i * 20 + 10) * mx, 20.25 + 10 * my) for i in range(5)]
    gaps = measure_street_gaps(row)
    assert np.all((gaps[1:4] > 9.5) & (gaps[1:4] < 30.5))         # 10 m to each side, 30 m to the next
    assert np.allclose(measure_street_gaps(row[:2]), 10.0, atol=0.5)
    assert measure_street_gaps([row[0]])[0] == 60.0              # alone: open


def test_indoor_moisture_matters_more_in_closed_rooms():
    tin, slab = BUILDS["Corrugated Industrial Metal"], BUILDS["Reinforced Concrete Slab"]
    assert indoor_vapour_rise_kpa(slab.ach) > 3 * indoor_vapour_rise_kpa(tin.ach) > 0


def test_wet_bulb_table_matches_the_exact_solution():
    rng = np.random.default_rng(3)
    t = rng.uniform(15, 55, 5000)
    rh = rng.uniform(5, 100, 5000)
    e = rh / 100 * _esat_np(t)
    assert np.abs(wet_bulb_from_vapour(t, e) - wet_bulb_np(t, rh)).max() < 0.03


def test_cool_roof_economics_are_physical():
    slab = BUILDS["Reinforced Concrete Slab"]
    assert roof_heat_kept_out_w_m2(0.0, 250, slab.k_roof) == 0.0
    a = cool_roof_economics(60, 0.47, 4.5, slab.k_roof, slab.eps_under, 160, 230)
    b = cool_roof_economics(60, 0.47, 4.5, slab.k_roof, slab.eps_under, 80, 230)
    assert a["kwh_saved_if_ac"] == 2 * b["kwh_saved_if_ac"] > 0
    assert 5 < a["kwh_saved_if_ac"] / 60 < 25                    # kWh per m² a year, field studies range
    assert a["cost_per_degree_usd"] == round(a["coating_cost_usd"] / 4.5, 2)


def test_accepted_roof_report_replaces_the_assumed_type(monkeypatch):
    import importlib

    from openalbedo.ingestion.osm import OSMBuildingFootprint
    from openalbedo.models.cnn import RooftopMaterial

    app_mod = importlib.import_module("openalbedo.api.app")

    class Store:
        def approved_roofs_in(self, *bbox):
            return [{"lon": 85.80005, "lat": 20.25005, "reported_material": "metal"}]

    monkeypatch.setattr(app_mod, "get_learning_store", lambda: Store())
    poly = box(85.8, 20.25, 85.8001, 20.2501)
    fields = {f: None for f in OSMBuildingFootprint._fields}
    fields.update(building_id="b1", polygon=poly, tags={}, inferred_material=RooftopMaterial.REINFORCED_CONCRETE)
    parcels = [{"b": OSMBuildingFootprint(**fields)}]
    assert app_mod._apply_reported_roofs(parcels, [85.79, 20.24, 85.81, 20.26]) == 1
    assert parcels[0]["b"].inferred_material == RooftopMaterial.CORRUGATED_METAL
    assert parcels[0]["b"].tags["roof_material"] == "metal"
    assert Point(85.80005, 20.25005).within(poly)


def test_world_squares_are_named_by_their_south_west_corner():
    assert places_index.cell_name(20.3, 85.8) == "n20e080"
    assert places_index.cell_name(-33.9, 151.2) == "s40e150"
    assert places_index.cell_name(40.7, -74.0) == "n40w080"


def test_a_square_is_downloaded_when_a_search_lands_outside_local_files(tmp_path, monkeypatch):
    import gzip
    import io
    import time

    src = tmp_path / "src"
    src.mkdir()
    conn = places_index.create(src / "places_s20e170.db")
    places_index.add_rows(conn, [("Grand Pacific Hotel", "hotel", "Suva", -18.14, 178.42, 0.9)])
    conn.execute("INSERT INTO meta VALUES ('bbox', '170,-20,180,-10')")
    conn.commit()
    conn.close()
    payload = gzip.compress((src / "places_s20e170.db").read_bytes())
    asked = []

    class Resp(io.BytesIO):
        status_code = 200

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield self.getvalue()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    import requests

    monkeypatch.setattr(requests, "get", lambda url, **k: asked.append(url) or Resp(payload))
    monkeypatch.setattr(places_index, "_download_from_hub", lambda: True)
    live = tmp_path / "live"
    idx = places_index.PlacesIndex(live)
    idx.search("grand pacific", lat=-18.14, lon=178.44)          # starts the download
    for _ in range(50):
        if idx.search("grand pacific", lat=-18.14, lon=178.44):
            break
        time.sleep(0.1)
    assert idx.search("grand pacific", lat=-18.14, lon=178.44)[0]["name"] == "Grand Pacific Hotel"
    base = "https://huggingface.co/datasets/openalbedo/openalbedo-world-map/resolve/main/"
    assert [u for u in asked if "/places/" in u] == [base + "places/places_s20e170.db.gz"]
    # The region's OpenStreetMap names are fetched too, once (openalbedo-names-<region>.db.gz).
    names = [u for u in asked if "/places/" not in u]
    assert len(set(names)) <= 1 and all(u.startswith(base + "openalbedo-names-") for u in names)


def test_a_wide_country_file_does_not_stop_a_neighbours_square_from_loading(tmp_path, monkeypatch):
    # The India file's box reaches Dhaka; Bangladesh's own square must still be fetched.
    conn = places_index.create(tmp_path / "places_in.db")
    conn.execute("INSERT INTO meta VALUES ('bbox', '68.1,6.5,97.5,35.7')")
    conn.commit()
    conn.close()
    started = []
    monkeypatch.setattr(places_index, "_download_from_hub", lambda: True)
    idx = places_index.PlacesIndex(tmp_path)
    monkeypatch.setattr(idx, "_fetch_cell", lambda name, url=None: started.append(name))
    import threading
    monkeypatch.setattr(threading, "Thread", lambda target, args, **k: type("T", (), {"start": lambda self: target(*args)})())
    idx._ensure_cell(23.81, 90.41)
    assert started == ["n20e090"]


def test_two_downloads_of_one_square_become_one(tmp_path, monkeypatch):
    import gzip
    import io
    import threading
    import time

    import requests

    src = tmp_path / "src.db"
    conn = places_index.create(src)
    conn.execute("INSERT INTO meta VALUES ('bbox', '170,-20,180,-10')")
    conn.commit()
    conn.close()
    payload = gzip.compress(src.read_bytes())
    calls = []

    class Resp(io.BytesIO):
        status_code = 200

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            time.sleep(0.3)  # slow enough for the second caller to arrive mid-download
            yield self.getvalue()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(requests, "get", lambda url, **k: calls.append(url) or Resp(payload))
    live = tmp_path / "live"
    idx = places_index.PlacesIndex(live)
    ts = [threading.Thread(target=idx._fetch_cell, args=("s20e170",)) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert len(calls) == 1 and (live / "places_s20e170.db").exists()
    assert not list(live.glob("*.part")) and len(idx._open()) == 1


def test_names_of_every_region_at_a_border_are_loaded(tmp_path, monkeypatch):
    # Hanoi lies in Yunnan's box too: both regions' names are fetched, not only the first.
    import threading

    from openalbedo.engine import world_map

    monkeypatch.setattr(places_index, "_download_from_hub", lambda: True)
    monkeypatch.setattr(world_map, "get_manifest", lambda: {})
    monkeypatch.setattr(world_map, "regions_at", lambda m, lon, lat: [{"id": "openalbedo-asia-china-yunnan"},
                                                                     {"id": "openalbedo-asia-vietnam"}])
    idx = places_index.PlacesIndex(tmp_path)
    started = []
    monkeypatch.setattr(idx, "_fetch_cell", lambda name, url=None: started.append(name))
    monkeypatch.setattr(threading, "Thread", lambda target, args, **k: type("T", (), {"start": lambda self: target(*args)})())
    idx._ensure_names(21.03, 105.85)
    assert started == ["osm_asia-china-yunnan", "osm_asia-vietnam"]
