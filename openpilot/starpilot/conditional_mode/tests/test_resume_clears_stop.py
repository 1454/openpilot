"""Resume lifts a held stop only for a fresh press with the car ahead moving away."""
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from opendbc.car import structs
from openpilot.selfdrive.controls import plannerd
from openpilot.starpilot.conditional_mode import stop_release
from openpilot.starpilot.conditional_mode.stop import StopLightDetector
from openpilot.starpilot.conditional_mode.stop_release import RESUME_PRESS_NS, resume_clears_stop
from openpilot.starpilot.longitudinal.stop_resume import StopResume, collect_resume

NOW = 100_000_000_000
RES = structs.CarState.ButtonEvent.Type.accelCruise


def lead(**kw):
  return NS(**({"present": True, "vLead": 1.1, "dRel": 6.7, "aLeadK": 1.2} | kw))


def frame(car=None, action=None, one=None, two=None):
  return {
    "carState": NS(**({"standstill": True, "brakePressed": False, "gasPressed": False} | (car or {}))),
    "modelV2": NS(action=NS(**({"shouldStop": False, "desiredAcceleration": .2} | (action or {})))),
    "radarState": NS(leadOne=one or lead(), leadTwo=two or lead(present=False)),
  }


def plan(stop=False, accel=.3, **force):
  return NS(output_should_stop=stop, output_a_target=accel, force_stop_plan=NS(**({"forcing": False, "should_stop": False} | force)))


def test_press_with_the_car_ahead_moving_away_clears_the_hold():
  assert resume_clears_stop(frame(), plan(), NOW, NOW)
  assert resume_clears_stop(frame(), plan(), NOW - RESUME_PRESS_NS, NOW)


@pytest.mark.parametrize("press", [0, NOW - RESUME_PRESS_NS - 1, NOW + 1])
def test_only_a_fresh_press_counts(press):
  assert not resume_clears_stop(frame(), plan(), press, NOW)


@pytest.mark.parametrize("scene", [
  frame(one=lead(vLead=0.)), frame(one=lead(vLead=.59)), frame(one=lead(vLead=float("nan"))), frame(one=lead(dRel=3.9)),
  frame(one=lead(aLeadK=-.6)), frame(one=lead(present=False)), frame(two=lead(vLead=0.)),
  frame(action={"shouldStop": True}), frame(action={"desiredAcceleration": -.1}),
  frame(car={"brakePressed": True}), frame(car={"gasPressed": True}), frame(car={"standstill": False}),
])
def test_hold_stays(scene):
  assert not resume_clears_stop(scene, plan(), NOW, NOW)


@pytest.mark.parametrize("planner", [plan(stop=True), plan(accel=0.), plan(forcing=True), plan(should_stop=True)])
def test_the_plan_and_forced_stops_still_win(planner):
  assert not resume_clears_stop(frame(), planner, NOW, NOW)


def host_call(press_ns):
  detector = StopLightDetector()
  detector.committed = detector.standstill_committed = True
  detector.standstill_reason = "light"
  host = NS(mode=NS(drive_id=1, projector=NS(stop_detector=detector)), _fresh_service=lambda *_: True,
            settings=NS(current=None, verdict=lambda *_, **__: NS(status="ready", safe_mode=False)))
  scene = frame(car={"canValid": True, "canTimeout": False, "vEgo": 0.})
  scene["selfdriveState"], scene["carControl"] = NS(enabled=True), NS(enabled=True, longActive=True)
  scene["modelV2"].timestampEof = NOW - 10_000_000

  class Frame(dict):
    logMonoTime = {"modelV2": NOW - 5_000_000}
    recv_time = {"modelV2": (NOW - 4_000_000) / 1e9}

    def all_checks(self, _):
      return True

  planner = plan()
  planner.force_stop_plan.resume_override = False
  CP = NS(openpilotLongitudinalControl=True, passive=False, dashcamOnly=False)
  with patch.object(stop_release, "owner_for", return_value=None):
    held = plannerd.apply_conditional_stop_hold(host, planner, Frame(scene), CP, NOW, 1, now_boot_ns=NOW, resume_press_ns=press_ns)
  return held, planner, detector


def test_plannerd_holds_without_a_press_and_goes_with_one():
  held, planner, detector = host_call(0)
  assert held and planner.output_should_stop and planner.output_a_target == 0. and detector.standstill_committed
  held, planner, detector = host_call(NOW - 20_000_000)
  assert not held and not planner.output_should_stop and planner.output_a_target == .3 and not detector.standstill_committed


def test_observer_keeps_the_press_after_a_stop_owner_consumes_or_resets():
  owner, observer = StopResume(), StopResume()

  def event(stamp, *buttons):
    return NS(valid=True, logMonoTime=stamp, carState=NS(canValid=True, canTimeout=False, buttonEvents=[
      NS(type=NS(raw=RES), pressed=pressed) for pressed in buttons]))

  queue = [event(NOW, ), event(NOW + 10_000_000, True)]
  collect_resume(owner, None, lambda _: queue.pop(0) if queue else None, now_ns=NOW + 20_000_000, drive_id=1, observer=observer)
  assert owner.consume(now_ns=NOW + 20_000_000, drive_id=1, car_ns=NOW + 20_000_000)
  owner.reset()
  assert observer.pending_ns == NOW + 10_000_000
