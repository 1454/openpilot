"""Coast to Lead only lowers the planner's request, and hands back smoothly."""
import math
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.controls.lib.added_toggles import AddedToggles
from openpilot.selfdrive.controls.lib.lead_coast import LIFT_JERK, LOST_HOLD, MAX_BRAKE, RELEASE_JERK, LeadCoast, coast_rate
from openpilot.selfdrive.controls.lib.longitudinal_planner import LEAD_COAST_KEY
from opendbc.car.gm.truck_longitudinal import ENGINE_FIRST_ENGAGE, EngineFirst

DT = 0.05
MPH = 0.44704
NONE = SimpleNamespace(present=False, dRel=0.0, vLead=0.0)


def lead(gap, speed):
  return SimpleNamespace(present=True, dRel=float(gap), vLead=float(speed))


class Drive:
  def __init__(self, speed, target=0.5):
    self.owner, self.speed, self.target, self.last, self.log = LeadCoast(DT), speed, target, target, []

  def run(self, car, seconds, **changes):
    for _ in range(round(seconds / DT)):
      out = self.owner.update(**{'eligible': True, 'lead': car, 'v_ego': self.speed, 'follow_seconds': 1.25, 'stop_distance': 6.0,
                                 'target': self.target, 'previous': self.last, **changes})
      self.log.append(out)
      self.last = out
    return self.last


def test_lifts_for_a_slower_car_with_room_and_does_not_brake():
  drive = Drive(35 * MPH)
  drive.run(lead(70, 25 * MPH), 2)
  assert drive.last == pytest.approx(-coast_rate(35 * MPH))


def test_brakes_lightly_early_when_there_is_no_room_to_coast():
  drive = Drive(25 * MPH)
  drive.run(lead(80, 0), 2)
  assert -MAX_BRAKE < drive.last < -0.6


def test_stays_off_the_gas_while_a_slower_car_is_out_of_view_then_lets_go():
  drive = Drive(35 * MPH, target=1.0)
  drive.run(lead(80, 18 * MPH), 1)
  before = len(drive.log)
  drive.run(NONE, LOST_HOLD - 0.1)
  assert max(drive.log[before:]) <= 0
  drive.run(NONE, 3)
  assert drive.last == 1.0


def test_a_lane_change_ends_the_hold():
  drive = Drive(35 * MPH, target=1.0)
  drive.run(lead(80, 18 * MPH), 1)
  assert drive.run(NONE, 2.3, lane_change=True) == 1.0


@pytest.mark.parametrize('car', (NONE, lead(40, 46 * MPH), lead(60, 40 * MPH), lead(300, 35 * MPH)))
def test_nothing_changes_without_a_slower_car_that_matters(car):
  drive = Drive(40 * MPH)
  drive.run(car, 3)
  assert set(drive.log) == {0.5}


def test_a_cut_in_never_gets_more_than_a_lift():
  drive = Drive(45 * MPH)
  drive.run(NONE, 1)
  drive.run(lead(18, 38 * MPH), 2)
  assert min(drive.log) >= -coast_rate(45 * MPH) - 1e-9


def test_a_single_flicker_does_not_lift():
  drive = Drive(35 * MPH)
  drive.run(lead(80, 0), 0.15)
  assert drive.last == 0.5


def test_never_asks_for_less_braking_than_the_plan():
  rng = np.random.default_rng(3)
  owner, last = LeadCoast(DT), 0.0
  for step in range(40000):
    if step % 60 == 0:
      speed, gap, other = rng.uniform(0, 35), rng.uniform(1, 150), rng.uniform(0, 35)
    target = float(rng.uniform(-4, 2))
    car = NONE if rng.random() < 0.2 else lead(gap + rng.normal(0, 3) + 5, other + rng.normal(0, 2))
    out = owner.update(eligible=rng.random() > 0.01, lead=car, v_ego=speed, follow_seconds=rng.uniform(0.5, 2), stop_distance=6.0,
                       target=target, previous=last, lane_change=rng.random() < 0.05)
    assert math.isfinite(out) and out <= target and out >= min(target, -MAX_BRAKE) - 1e-9
    last = out


def test_changes_are_gradual():
  drive = Drive(30 * MPH, target=1.0)
  drive.run(lead(75, 0), 2)
  drive.run(lead(75, 35 * MPH), 6)
  steps = np.diff([1.0, *drive.log]) / DT
  assert steps.min() >= -LIFT_JERK - 1e-6 and steps.max() <= RELEASE_JERK + 1e-6
  assert drive.last == 1.0


@pytest.mark.parametrize('bad', ({"eligible": False}, {"v_ego": math.nan}, {"lead": lead(-1, 0)}, {"lead": lead(math.inf, 0)}))
def test_driver_override_or_bad_data_leaves_the_plan_alone(bad):
  drive = Drive(30 * MPH)
  drive.run(lead(75, 0), 1)
  assert drive.last < 0
  assert drive.run(lead(75, 0), DT, **bad) == 0.5 and drive.owner.limit is None


def test_the_planner_reads_the_switch_and_it_is_off_by_default():
  toggles = AddedToggles((LEAD_COAST_KEY,), SimpleNamespace(get_bool=lambda key: False))
  assert not toggles.update()[LEAD_COAST_KEY]
  assert LEAD_COAST_KEY == 'CoastToLead'


def test_engine_does_light_slowing_and_brakes_do_the_rest():
  engine = EngineFirst()
  assert engine.brake(12, 15.0, False) == 12  # off: as before
  engine.friction_active = False
  engine.enabled = True
  assert [engine.brake(units, 15.0, False) for units in (5, 19, ENGINE_FIRST_ENGAGE, 15, 9, 8, 15)] == [0, 0, 20, 15, 9, 0, 0]
  assert engine.brake(5, 15.0, True) == 5 and engine.brake(5, 3.0, False) == 5  # stopping and walking pace keep the brakes
  assert engine.brake(300, 15.0, False) == 300


def test_a_far_car_that_was_no_reason_to_lift_does_not_hold_the_gas_when_it_flickers_out():
  drive = Drive(40 * MPH, target=0.6)
  for _ in range(6):
    assert drive.run(lead(116, 37 * MPH), 0.3) == 0.6
    assert drive.run(NONE, 0.5) == 0.6
