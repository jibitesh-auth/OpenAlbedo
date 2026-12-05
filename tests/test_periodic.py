"""The closed-form room model agrees with the step-by-step one on a repeating heatwave."""
import numpy as np
import pytest

from openalbedo.core.heat_dose import BUILDS, design_spell, simulate
from openalbedo.core.periodic import peak_table, peaks, periodic_room


def _spell_and_day(t_max, rh):
    spell = design_spell(t_max, rh, days=8)
    return spell, {k: spell[k][24 * 7:24 * 8] for k in ("t", "rh", "ghi")}


@pytest.mark.parametrize("material", list(BUILDS))
@pytest.mark.parametrize("albedo,coated", [(0.2, False), (0.72, True)])
def test_closed_form_matches_step_model(material, albedo, coated):
    spell, day = _spell_and_day(41.5, 35)
    sim = simulate(spell, [albedo], [material], [0.8], coated=coated, spinup_hours=24 * 6, return_trace=True)
    stepped = sim["trace_op"][:288, 0]
    r = periodic_room(day, material, 0.8, coated)
    closed = r["P"] + (1 - albedo) * r["Q"]
    assert np.sqrt(np.mean((stepped - closed) ** 2)) < 0.2
    assert abs(stepped.max() - closed.max()) < 0.2


def test_peak_is_convex_in_albedo_and_sensitivity_is_its_slope():
    _, day = _spell_and_day(38.0, 55)
    tab = peak_table(day, "Reinforced Concrete Slab")
    t = tab["t_peak"]
    assert np.all(np.diff(t) < 0)                      # whiter roof, cooler room
    assert np.all(np.diff(t, 2) >= -1e-9)              # convex: the upper edge of straight lines
    slope = -np.gradient(t, tab["albedo"])
    assert np.allclose(slope[5:-5], tab["sensitivity"][5:-5], rtol=0.05)


def test_many_buildings_match_one_at_a_time():
    spell, day = _spell_and_day(40.0, 45)
    rng = np.random.default_rng(1)
    mats = rng.choice(list(BUILDS), 60)
    alb = rng.uniform(0.1, 0.8, 60)
    svf = rng.uniform(0.4, 1.0, 60)
    fast = peaks(day, alb, mats, svf, svf_step=0.05)
    slow = simulate(spell, alb, mats, svf, spinup_hours=24 * 6)["t_peak"]
    assert np.abs(fast - slow).max() < 0.4
