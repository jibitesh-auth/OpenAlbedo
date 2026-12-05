"""Checks behind research_notes/EQUATION_REVIEW.md."""
import math

import pytest

from openalbedo.core.crims import (
    calc_psychrometric_wet_bulb,
    calc_stull_wet_bulb,
    simulate_building_thermodynamics,
)
from openalbedo.core.geometry import calculate_roof_sky_view_factor, calculate_sky_view_factor


@pytest.mark.parametrize("t,rh,expected", [(25.0, 50.0, 17.9), (30.0, 50.0, 22.0), (35.0, 40.0, 24.1)])
def test_psychrometric_wet_bulb_matches_chart_values(t, rh, expected):
    # Standard sea-level psychrometric chart readings, to 0.2 °C.
    assert calc_psychrometric_wet_bulb(t, rh) == pytest.approx(expected, abs=0.2)


def test_psychrometric_wet_bulb_saturated_air_equals_dry_bulb():
    assert calc_psychrometric_wet_bulb(31.0, 100.0) == pytest.approx(31.0, abs=0.01)


def test_stull_agrees_in_its_range_but_overestimates_hot_indoor_air():
    assert abs(calc_stull_wet_bulb(30.0, 70.0) - calc_psychrometric_wet_bulb(30.0, 70.0)) < 0.2
    # Indoor air under a hot metal roof in the Bhubaneswar heatwave: above Stull's 50 °C limit.
    r = simulate_building_thermodynamics(albedo=0.06, u_mat=5.8, t_amb=41.5, rh_amb=55, i_solar=920, cos_theta_z=0.881)
    assert r.t_in > 50.0
    assert calc_stull_wet_bulb(r.t_in, r.rh_in) - calc_psychrometric_wet_bulb(r.t_in, r.rh_in) > 0.8


def test_crims_steady_state_equals_two_node_network_solution():
    # Independent derivation: roof surface node + indoor air node.
    h_ext, u_mat, h_in, g = 15.7, 5.8, 8.29, 9.42
    r = simulate_building_thermodynamics(albedo=0.28, u_mat=u_mat, t_amb=41.5, rh_amb=55, i_solar=920, cos_theta_z=0.881)
    k = 1.0 / (1.0 / u_mat + 1.0 / h_in)
    q = (1 - 0.28) * 920 * 0.881
    g_loss = r.g_loss
    h_ext = r.h_eff_ext
    expected_rise = q * k / (h_ext * (g_loss + k) + g_loss * k)
    assert r.t_in - 41.5 == pytest.approx(expected_rise, rel=1e-9)


def test_roof_sky_view_reduces_to_street_formula_and_to_one_when_level():
    assert calculate_roof_sky_view_factor(0.0, 12.0, 8.0) == pytest.approx(calculate_sky_view_factor(12.0, 8.0))
    assert calculate_roof_sky_view_factor(9.0, 9.0, 6.0) == 1.0
    assert calculate_roof_sky_view_factor(12.0, 6.0, 6.0) == 1.0
    a = calculate_roof_sky_view_factor(6.0, 12.0, 8.0)
    b = calculate_roof_sky_view_factor(6.0, 24.0, 8.0)
    assert 0.0 < b < a < 1.0
    assert a == pytest.approx(math.cos(math.atan(2 * 6.0 / 8.0)))


def test_engine_uses_exact_wet_bulb_everywhere():
    import numpy as np
    from pathlib import Path

    from openalbedo.core.crims import calc_wet_bulb
    from openalbedo.cuda import accelerator as acc_mod

    assert calc_wet_bulb is calc_psychrometric_wet_bulb
    r = simulate_building_thermodynamics(albedo=0.28, u_mat=5.8, t_amb=41.5, rh_amb=55, i_solar=920, cos_theta_z=0.881)
    assert r.t_wb_in == pytest.approx(calc_psychrometric_wet_bulb(r.t_in, r.rh_in), abs=1e-6)

    # Vectorised solver (NumPy / torch / Numba share the algorithm) matches the scalar one.
    t = np.linspace(-5.0, 62.0, 40)
    rh = np.linspace(2.0, 99.0, 40)
    ref = np.array([calc_psychrometric_wet_bulb(a, b) for a, b in zip(t, rh)])
    assert np.abs(acc_mod.wet_bulb_np(t, rh) - ref).max() < 1e-8

    out = acc_mod.get_cuda_accelerator().batch_crims(
        np.array([0.1, 0.5, 0.85]), np.array([5.8, 3.2, 1.5]), np.ones(3),
        np.full(3, 60.0), np.full(3, 3.0), np.full(3, 3.0),
    )
    for t_in, rh_in, twb in zip(out["t_in"], out["rh_in"], out["t_wb_in"]):
        assert twb == pytest.approx(calc_psychrometric_wet_bulb(t_in, rh_in), abs=1e-6)

    root = Path(__file__).resolve().parents[1] / "openalbedo"
    js = (root / "web" / "static" / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert "const tWbBase = exactWetBulb(" in js and "const tWbCool = exactWetBulb(" in js
    cu = (root / "cuda" / "crims_kernels.cu").read_text(encoding="utf-8")
    assert cu.count("= dev_wet_bulb(") == 4


def test_neighbour_heights_drive_roof_sky_view_and_gate():
    from openalbedo.core.geometry import estimate_neighbour_heights
    from openalbedo.engine.policy import screen_municipal_intervention
    from openalbedo.models.cnn import RooftopMaterial

    # A 3 m house with 30 m towers ~10 m either side, plus an isolated house 1 km away.
    lons = [85.8400, 85.8399, 85.8401, 85.8500]
    lats = [20.3000, 20.3000, 20.3000, 20.3000]
    hn = estimate_neighbour_heights(lons, lats, [3.0, 30.0, 30.0, 3.0], [8.0] * 4, [100.0, 150.0, 150.0, 100.0])
    assert hn[0] == pytest.approx(30.0)
    assert hn[3] == pytest.approx(3.0)  # nobody nearby: own height -> open sky

    low = screen_municipal_intervention("LOW", RooftopMaterial.REINFORCED_CONCRETE, 3.0, 8.0, 0.2, neighbour_height_m=hn[0])
    tower = screen_municipal_intervention("TOWER", RooftopMaterial.REINFORCED_CONCRETE, 30.0, 8.0, 0.2, neighbour_height_m=hn[1])
    assert low.is_canyon_trap and low.is_paint_blocked
    assert tower.svf == 1.0 and not tower.is_canyon_trap  # roof level with neighbours


def test_building_index_refreshes_results_when_enriched_data_is_regenerated(tmp_path):
    """A regenerated city run must reach the stored building records, not only the report."""
    import os
    import sqlite3

    import pyarrow as pa
    import pyarrow.parquet as pq

    from openalbedo.storage.db import PlatformStore

    raw = tmp_path / "raw.parquet"
    enr = tmp_path / "enriched.parquet"
    pq.write_table(pa.table({
        "id": ["A1"], "name": ["A"], "building_class": ["house"], "height": [3.0], "num_floors": [1.0],
        "roof_material": ["metal"], "roof_color": [""],
        "xmin": [85.8], "ymin": [20.3], "xmax": [85.8001], "ymax": [20.3001],
    }), str(raw))

    def write_enriched(t_wb):
        pq.write_table(pa.table({
            "id": ["A1"], "name": ["A"], "typology": ["Residential"], "material": ["Corrugated Industrial Metal"],
            "centroid_lon": [85.80005], "centroid_lat": [20.30005], "area_m2": [100.0], "height_m": [3.0],
            "svf": [1.0], "is_canyon_gated": [False], "is_paint_blocked": [False],
            "albedo_surface": [0.2], "albedo_target": [0.75], "t_in_base_c": [56.0], "t_in_cool_c": [46.0],
            "t_wb_base_c": [t_wb], "t_wb_cool_c": [t_wb - 1.5], "relief_t_in_c": [10.0], "relief_t_wb_c": [1.5],
            "recommended_action": ["coat"],
        }), str(enr))

    write_enriched(36.77)
    store = PlatformStore(db_path=tmp_path / "p.db", raw_parquet_path=raw, enriched_parquet_path=enr, auto_hydrate=False)
    assert store.ensure_bhubaneswar_indexed() == 1

    write_enriched(35.38)
    st = enr.stat()
    os.utime(enr, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    store._hydrated = False
    store.ensure_bhubaneswar_indexed()
    with sqlite3.connect(str(tmp_path / "p.db")) as conn:
        assert conn.execute("SELECT t_wb_base_c FROM buildings_index").fetchone()[0] == pytest.approx(35.38)
