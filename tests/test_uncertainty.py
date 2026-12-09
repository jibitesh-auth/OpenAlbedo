"""Ranges on the city figures: draws vary the model, put it back, and bracket the central value."""
import numpy as np

from openalbedo.core import heat_dose
from openalbedo.core import uncertainty as U


def _city(n=40):
    rng = np.random.default_rng(1)
    alb = rng.uniform(0.15, 0.3, n)
    return (heat_dose.design_spell(38.0, 55.0, days=3), alb, np.full(n, 0.7),
            np.array(["Reinforced Concrete Slab"] * n, dtype=object), np.full(n, 0.8), np.zeros(n, bool))


def test_the_model_is_put_back_after_a_draw():
    before = (heat_dose.H_CONV_OUT, heat_dose.Q_INTERNAL, heat_dose.BUILDS["Reinforced Concrete Slab"].ach)
    d = U.Draw(h_out=14.0, q_internal=9.0, ach_scale=1.5)
    with U.model_set_to(d):
        assert heat_dose.H_CONV_OUT == 14.0
        assert heat_dose.BUILDS["Reinforced Concrete Slab"].ach == before[2] * 1.5
    assert (heat_dose.H_CONV_OUT, heat_dose.Q_INTERNAL, heat_dose.BUILDS["Reinforced Concrete Slab"].ach) == before


def test_nominal_draw_matches_the_plain_model():
    spell, alb, tgt, mats, svf, blocked = _city()
    r = U.run_draw(spell, alb, tgt, mats, svf, blocked, U.NOMINAL, np.random.default_rng(0))
    plain = heat_dose.simulate(spell, alb, mats, svf)
    assert abs(r["mean_baseline_t_in_c"] - plain["t_peak"].mean()) < 1e-9
    assert r["mean_indoor_dry_bulb_relief_c"] > 0


def test_inputs_push_the_room_the_way_physics_says():
    args = _city()
    rng = np.random.default_rng(0)
    hot = U.run_draw(*args, U.Draw(air_offset_c=1.0), rng)["mean_baseline_t_in_c"]
    base = U.run_draw(*args, U.NOMINAL, rng)["mean_baseline_t_in_c"]
    assert 0.5 < hot - base < 1.2
    aged = U.run_draw(*args, U.Draw(coating_loss=0.15), rng)["mean_indoor_dry_bulb_relief_c"]
    fresh = U.run_draw(*args, U.NOMINAL, rng)["mean_indoor_dry_bulb_relief_c"]
    assert aged < fresh                      # dirty coating keeps less heat out


def test_ranges_bracket_the_central_value():
    args = _city(20)
    rng = np.random.default_rng(5)
    central = U.run_draw(*args, U.NOMINAL, rng)
    draws = [U.run_draw(*args, U.draw(rng), rng) for _ in range(25)]
    for k, (lo, hi) in U.ranges(draws).items():
        assert lo < hi
        assert lo - 0.5 < central[k] < hi + 0.5, k


def test_city_cooling_uses_the_reports_formula_at_nominal():
    alb, tgt, area = np.array([0.2, 0.3]), np.array([0.7, 0.7]), np.array([100.0, 50.0])
    got = U.city_cooling(alb, tgt, area, np.array([False, True]), 1e4, U.NOMINAL)
    assert abs(got - 4.0 * 100 * 0.5 / 1e4) < 1e-12
