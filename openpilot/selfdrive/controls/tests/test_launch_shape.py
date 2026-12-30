"""Firm Launch, Soft Cruise: a steady pull to 20 mph that keeps the gap, and a softer one above 24 mph."""
from types import SimpleNamespace

import pytest

from openpilot.selfdrive.controls.lib.added_toggles import AddedToggles
from openpilot.selfdrive.controls.lib.launch_shape import CRUISE_START, LAUNCH_END, LAUNCH_JERK, LaunchShape, ceiling, gap_limit, straight

DT = 0.05
MPH = 0.44704


def lead(gap, speed, accel=0.0, present=True):
  return SimpleNamespace(present=present, dRel=float(gap), vLead=float(speed), aLeadK=float(accel))


NONE = lead(0, 0, present=False)


def run(seconds=2.0, **changes):
  owner, previous = LaunchShape(DT), changes.pop('previous', 0.0)
  args = {'eligible': True, 'target': 0.8, 'v_ego': 3.0, 'model_accel': 1.0, 'leads': (NONE, NONE), 'follow_seconds': 0.75,
          'launch_accel': 1.8, 'limit': 1.8, 'straightness': 1.0, **changes}
  out = []
  for _ in range(round(seconds / DT)):
    previous = owner.update(previous=previous, **args)
    out.append(previous)
  return out


def test_ceiling_is_flat_to_20_and_a_share_of_the_profile_from_24():
  assert {ceiling(mph * MPH, 1.0, 1.8, 70) for mph in (0, 5, 12, 20)} == {1.8}
  assert ceiling(CRUISE_START, 1.0, 1.8, 70) == pytest.approx(0.7)
  assert ceiling(30.0, 0.5, 1.8, 70) == pytest.approx(0.35)
  assert 0.7 < ceiling((LAUNCH_END + CRUISE_START) / 2, 1.0, 1.8, 70) < 1.8


def test_a_turn_keeps_the_profiles_own_limit():
  assert straight(0.0, 0.0) == 1.0 and straight(2.5, 0.0) == 0.0 and straight(0.0, 200.0) == 0.0 and straight(0.0, -200.0) == 0.0
  assert ceiling(5.0, 1.15, 1.8, 70, 0.0) == pytest.approx(1.15)
  assert ceiling(1.0, 3.0, 1.8, 70, 0.0) == pytest.approx(1.8)  # never above the chosen pull


def test_pulls_steadily_when_the_road_is_clear_and_builds_smoothly():
  out = run()
  assert out[-1] == pytest.approx(1.8)
  assert max(b - a for a, b in zip([0.8, *out], out, strict=False)) <= LAUNCH_JERK * DT + 1e-9 or out[0] == 0.8


@pytest.mark.parametrize('changes', [{'eligible': False}, {'target': 0.0}, {'target': -1.0}, {'model_accel': 0.1}, {'model_accel': -0.5},
                                     {'v_ego': CRUISE_START}, {'model_accel': float('nan')}, {'straightness': 0.0}])
def test_adds_nothing_when_the_plan_does_not_want_to_go(changes):
  assert set(run(**changes)) == {changes.get('target', 0.8)}


def test_a_hesitant_model_gets_part_of_the_pull():
  assert run(model_accel=0.4, target=0.4)[-1] == pytest.approx(0.9)


def test_never_lowers_the_plan_and_never_passes_the_limit():
  assert run(target=1.9, limit=1.8)[-1] == 1.9
  assert run(limit=1.2)[-1] == pytest.approx(1.2)


@pytest.mark.parametrize('car', [lead(5, 0), lead(8, 2.0), lead(12, 3.0), lead(20, 6.0, accel=-3.0)])
def test_a_close_or_slow_car_ahead_gets_no_extra_pull(car):
  assert run(leads=(car, NONE))[-1] == 0.8
  assert run(leads=(NONE, car))[-1] == 0.8


def test_a_car_pulling_away_allows_it_and_the_gap_still_fits():
  car = lead(15, 8.0)
  pull = run(leads=(car, NONE))[-1]
  assert 0.8 < pull <= 1.8
  assert gap_limit(lead(15, 8.0), 3.0, 0.75) >= pull
  assert gap_limit(lead(float('nan'), 8.0), 3.0, 0.75) == 0.0


def test_numbers_fall_back_to_their_defaults():
  values = {}
  params = SimpleNamespace(get_bool=lambda key: True, get=lambda key: values.get(key))
  clock = [0.0]
  toggles = AddedToggles(('A',), params, clock=lambda: clock[0], numbers={'N': (1.8, 1.0, 2.0)})
  for raw, expected in ((None, 1.8), (1.5, 1.5), (b'1.2', 1.2), (9.0, 1.8), ('x', 1.8), (float('nan'), 1.8)):
    values['N'] = raw
    clock[0] += 2.0
    toggles.update()
    assert toggles.number('N') == expected, raw
