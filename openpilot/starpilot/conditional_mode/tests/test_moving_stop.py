"""A stop stays put on the road. A plan that only slows for a moment keeps ending farther ahead."""
from types import SimpleNamespace

import pytest

from openpilot.starpilot.conditional_mode.stop import MovingStop, StopFrame, StopLead, StopLightDetector, slowing_needed

DT = 0.05
SPEED = 16.0


def frame(t, horizon, *, speed=SPEED, lead=None, **changes):
  values = dict(
    observed_mono_s=t, now_mono_s=t, speed_mps=speed, model_horizon_m=horizon, model_stop_time_s=9.0, traffic_mode=False,
    stop_sign_confirmed=False, forcing_stop=False, lead=lead or StopLead(False), standstill=False, left_blinker=False,
    right_blinker=False, steering_angle_deg=0.0, driving_in_curve=False, car_fingerprint='CHEVROLET_SILVERADO',
    dashboard_stop_sign=False, pedal_override=False, model_tick_mono_s=t, model_should_stop=False, slowing_needed=False)
  return StopFrame(**(values | changes))


def run(horizon, seconds, *, skip=True, speed=SPEED, detector=None, start=100.0, **changes):
  detector = detector or StopLightDetector()
  detector.skip_moving_stops = skip
  seen = [detector.step(frame(start + i * DT, horizon(i * DT), speed=speed, **changes)).light_detected
          for i in range(round(seconds / DT))]
  return detector, seen


def hesitation(t):
  return 125.0  # always the same distance ahead, so it moves with the car


def red_light(t):
  return max(130.0 - SPEED * t, 1.0)


def test_off_is_the_same_as_before():
  assert run(hesitation, 6, skip=False)[1][-1] is True


def test_a_hesitation_beside_stopped_cars_is_not_a_stop():
  _, seen = run(hesitation, 8)
  assert not any(seen[round(2.5 / DT):])


@pytest.mark.parametrize('noise', [0.0, 4.0])
def test_a_real_stop_counts_exactly_as_before(noise):
  def point(t):
    return red_light(t) + noise * (round(t / DT) % 2)
  assert run(point, 7)[1] == run(point, 7, skip=False)[1]


def test_a_light_that_turns_red_after_a_hesitation_counts_within_about_a_second():
  detector, _ = run(hesitation, 5)
  _, seen = run(lambda t: max(125.0 - SPEED * t, 1.0), 4, detector=detector, start=105.0)
  first = seen.index(True) * DT
  assert first < 3.0
  left = 125.0 - SPEED * first
  assert SPEED ** 2 / (2 * left) < 2.0  # still an ordinary stop
  assert all(seen[seen.index(True):])


@pytest.mark.parametrize('changes', [
  {'forcing_stop': True}, {'model_should_stop': True}, {'stop_sign_confirmed': True},
  {'lead': StopLead(True, 60.0, 0.0, False, 0.99, True)}, {'slowing_needed': True}, {'slowing_needed': None},
])
def test_signs_forced_stops_and_leads_are_left_alone(changes):
  assert run(hesitation, 6, **changes)[1] == run(hesitation, 6, skip=False, **changes)[1]


def test_never_skips_a_stop_that_would_need_firm_braking():
  moving = MovingStop()
  assert not any(moving.step(i * DT, DT, 20.0, 80.0, False) for i in range(200))   # 80 m at 45 mph
  moving = MovingStop()
  assert not any(moving.step(i * DT, DT, 6.0, 40.0, False) for i in range(200))    # close
  moving = MovingStop()
  assert not any(moving.step(i * DT, DT, 3.0, 125.0, False) for i in range(200))   # crawling


def model(rate, accel=-0.5, speed=10.0):
  return SimpleNamespace(orientationRate=SimpleNamespace(z=[0.0] * 20 + [rate] * 13), velocity=SimpleNamespace(x=[speed] * 33),
                         action=SimpleNamespace(desiredAcceleration=accel))


def test_a_roundabout_or_firm_braking_is_a_real_reason_to_slow():
  assert slowing_needed(model(10.0 / 110.0), 20.0) is True      # 110 m radius at 45 mph
  assert slowing_needed(model(10.0 / 60.0), 6.0) is True        # tight, already slow
  assert slowing_needed(model(0.0, accel=-1.3), 16.0) is True
  assert slowing_needed(model(10.0 / 430.0), 16.0) is False     # the gentle bend where the line of cars stood
  assert slowing_needed(model(float('nan')), 16.0) is None
  assert slowing_needed(SimpleNamespace(), 16.0) is None


def test_a_bend_that_comes_into_view_ends_the_skip_at_once():
  detector, seen = run(hesitation, 5)
  assert not seen[-1]
  _, seen = run(hesitation, 1.5, detector=detector, start=105.0, slowing_needed=True)
  assert seen[-1] is True
