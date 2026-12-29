"""Highway lockout driven through the real SLC runtime, 20 frames a second, as a short drive."""

from types import SimpleNamespace

import pytest

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.longitudinal.tests.test_cruise_ceiling import messages
from openpilot.starpilot.speed_limits import highway_lockout as lockout, physical_actions
from openpilot.starpilot.speed_limits.runtime import Action, CruiseEvent, Runtime
from openpilot.starpilot.speed_limits.runtime_settings import HIGHWAY_LOCKOUT_KEY, parse, read_params
from openpilot.starpilot.speed_limits.vision.observation import MODEL_ID

MPH = 0.44704
FRAME = 50_000_000
ASK_LOWER, ASK_NONE = 4, 0


class Drive:
  """One truck: a camera sign, an optional dashboard sign, the driver's speed, cruise and pedals."""

  def __init__(self, confirm=ASK_LOWER, on=True, extra=None):
    self.data, _ = messages()
    dash = messaging.new_message('slcDashboardObservation').slcDashboardObservation
    dash.status, dash.producerSessionId = 'unknown', 'card-a'
    self.data['slcDashboardObservation'] = dash
    self.data['slcVisionObservation'] = messaging.new_message('slcVisionObservation').slcVisionObservation
    self.now = 10_000_000_000
    self.valid = dict.fromkeys(self.data, True)
    self.alive, self.updated = dict(self.valid), dict(self.valid)
    self.logMonoTime = dict.fromkeys(self.data, self.now)
    self.cp = SimpleNamespace(brand='gm', carFingerprint='CHEVROLET_SILVERADO', openpilotLongitudinalControl=True, pcmCruise=False)
    self.runtime = Runtime(parse({'SpeedLimitController': True, 'SLCConfirmation': confirm, 'SLCPriority1': 'Vision',
                                  'SLCPriority2': 'Dashboard', 'SLCPriority3': 'Off', HIGHWAY_LOCKOUT_KEY: on, **(extra or {})}),
                           session_id='drive', vision_enabled=True, vision_control_qualified=True)
    self.sign, self.dash_sign, self.speed, self.cruise, self.brake, self.set_mph = None, None, 70., True, False, 80.
    self.episode, self.event_id, self.request_id, self.shown_sign = 1, 0, 0, None
    self.caps = []

  def __getitem__(self, name):
    return self.data[name]

  def frame(self, *, request=None, event=None):
    self.now += FRAME
    self.logMonoTime = dict.fromkeys(self.data, self.now)
    if self.sign != self.shown_sign and self.sign is not None:
      self.episode, self.shown_sign = self.episode + 1, self.sign
    vision = self.data['slcVisionObservation'].vision
    vision.modelId, vision.stream, vision.producerSessionId = MODEL_ID, 'road', 'camera-a'
    vision.status = 'valid' if self.sign is not None else 'unknown'
    vision.speedMps, vision.confidence, vision.supportCount = (self.sign or 0) * MPH, 0.9, 2
    vision.episode, vision.frameId = self.episode, self.now // FRAME
    vision.cameraFrameEofBootTime = vision.observedMonoTime = self.now
    vision.validUntilMonoTime = self.now + 200_000_000
    dash = self.data['slcDashboardObservation']
    dash.carStateLogMonoTime = self.now
    dash.status = 'valid' if self.dash_sign is not None else 'unknown'
    dash.speedMps, dash.episode = (self.dash_sign or 0) * MPH, 1
    dash.observedMonoTime, dash.validUntilMonoTime = self.now, self.now + 200_000_000
    car = self.data['carState']
    car.vEgo = car.vEgoCluster = self.speed * MPH
    car.vCruise = car.vCruiseCluster = self.set_mph * MPH * 3.6
    car.brakePressed = self.brake
    active = self.cruise and not self.brake
    self.data['carControl'].enabled = self.data['carControl'].longActive = self.data['selfdriveState'].enabled = active
    self.data['controlsState'].longControlState = 'pid' if active else 'off'
    out = self.runtime.step(self, self.cp, now_ns=self.now, now_boot_ns=self.now, request=request, cruise_event=event)
    assert not out.result.errors
    state = out.message.slcState
    self.data['slcState'] = state
    self.valid['slcState'] = self.alive['slcState'] = True
    self.logMonoTime['slcState'] = self.now
    self.caps.append(round(state.effectiveCap / MPH, 1) if state.hasCeiling else None)
    return state

  def run(self, seconds, **values):
    for name, value in values.items():
      setattr(self, name, value)
    for _ in range(max(1, round(seconds * 1e9 / FRAME))):
      state = self.frame()
    return state

  def on_highway(self, limit=70):
    state = self.run(1, sign=limit)
    if limit_of(state) != limit:
      state = self.tap_screen('adopt')
    assert limit_of(state) == limit
    return state

  def tap_screen(self, kind):
    self.request_id += 1
    state = self['slcState']
    return self.frame(request=Action('drive', self.request_id, int(state.decisionId), int(state.presentationId), kind, self.now + FRAME))

  def tap_wheel(self, button):
    """What card does with a press: it answers the prompt only when pending_confirmation shows one."""
    prompt = physical_actions.pending_confirmation(self, self.now, long_active=self.cruise)
    if prompt is None:
      self.set_mph += 1 if button == 'accel' else -1
      return self.frame()
    self.event_id += 1
    kind = 'confirmationAccept' if button == 'accel' else 'confirmationReject'
    at = self.now + FRAME
    return self.frame(event=CruiseEvent(self.event_id, at, 0., self.set_mph * MPH, button, 'card-a', at, kind,
                                        prompt.session_id, prompt.decision_id, prompt.presentation_id))

  def engage_target(self):
    target, _ = physical_actions.engagement_target(self, None, 'card-a', self.now)
    return None if target is None else round(target / MPH)


def limit_of(state):
  return round(state.acceptedSpeedLimit / MPH) if state.hasAccepted else None


def pending_of(state):
  return round(state.pendingSpeedLimit / MPH) if state.hasPending else None


@pytest.mark.parametrize('confirm', [ASK_NONE, ASK_LOWER])
@pytest.mark.parametrize('limit', [65, 70, 75, 80])
@pytest.mark.parametrize('low', [15, 25, 35, 45])
def test_low_camera_sign_waits_and_no_answer_changes_nothing(confirm, limit, low):
  drive = Drive(confirm)
  drive.on_highway(limit)
  drive.caps.clear()
  state = drive.run(1, sign=low)
  assert (limit_of(state), pending_of(state), state.reason) == (limit, low, lockout.REASON)
  state = drive.run(90)
  assert limit_of(state) == limit and pending_of(state) is None
  assert set(drive.caps) == {float(limit)}


def test_without_the_lockout_the_same_sign_lowers_the_limit():
  drive = Drive(ASK_NONE, on=False)
  drive.on_highway()
  state = drive.run(0.1, sign=45)
  assert limit_of(state) == 45 and state.reason == ''


@pytest.mark.parametrize('answer', ['wheel', 'screen'])
def test_driver_can_accept(answer):
  drive = Drive(ASK_NONE)
  drive.on_highway()
  drive.run(4, sign=45)
  state = drive.tap_wheel('accel') if answer == 'wheel' else drive.tap_screen('accept')
  assert limit_of(state) == 45 and drive.caps[-1] == 45.
  state = drive.run(1, sign=35)  # a yes ends the highway: later signs follow the usual settings
  assert limit_of(state) == 35


def test_driver_can_refuse():
  drive = Drive()
  drive.on_highway()
  drive.run(4, sign=45)
  drive.tap_wheel('decel')
  state = drive.run(60)
  assert limit_of(state) == 70 and not state.hasPending and drive.set_mph == 80.
  # Refused for good: slowing for traffic later does not bring the same misread back.
  drive.run(3, speed=30., brake=True)
  state = drive.run(5, brake=False)
  assert limit_of(state) == 70


def test_wheel_tap_meant_for_speed_does_not_accept_a_new_prompt():
  drive = Drive()
  drive.on_highway()
  drive.run(0.5, sign=45)
  state = drive.tap_wheel('accel')
  assert limit_of(state) == 70 and pending_of(state) == 45 and drive.set_mph == 81.
  drive.run(3)
  assert limit_of(drive.tap_wheel('accel')) == 45


@pytest.mark.parametrize('confirm', [ASK_NONE, ASK_LOWER])
def test_step_down_through_a_misread_55_still_waits(confirm):
  drive = Drive(confirm)
  drive.on_highway(65)
  state = drive.run(2, sign=55)
  assert limit_of(state) == (55 if confirm == ASK_NONE else 65)
  drive.caps.clear()
  state = drive.run(1, sign=45)
  assert pending_of(state) == 45
  state = drive.run(60)
  assert min(drive.caps) >= 55. and limit_of(state) >= 55


def test_a_55_road_that_lasts_is_no_longer_the_highway():
  drive = Drive(ASK_NONE)
  drive.on_highway(65)
  drive.run(61, sign=55, speed=55.)
  assert limit_of(drive.run(0.1, sign=45)) == 45


@pytest.mark.parametrize('sign', [50, 55, 60])
def test_signs_above_45_follow_the_usual_setting(sign):
  drive = Drive(ASK_NONE)
  drive.on_highway()
  assert limit_of(drive.run(0.1, sign=sign)) == sign


def test_dashboard_limit_is_not_held():
  drive = Drive(ASK_NONE)
  drive.on_highway()
  state = drive.run(0.1, sign=None, dash_sign=45)
  assert limit_of(state) == 45 and state.acceptedSource == 'dashboard' and state.reason == ''


@pytest.mark.parametrize('confirm', [ASK_NONE, ASK_LOWER])
@pytest.mark.parametrize('sign_first', [True, False])
@pytest.mark.parametrize('how', ['brake', 'cancel'])
def test_exit_ramp_lets_go_and_resume_does_not_speed_up(confirm, sign_first, how):
  drive = Drive(confirm)
  drive.on_highway()
  if sign_first:
    drive.run(2, sign=35)
  drive.run(2, brake=how == 'brake', cruise=False, speed=60.)
  assert limit_of(drive['slcState']) == 70
  drive.run(1, speed=40.)
  drive.run(1, sign=35, brake=False)
  drive.caps.clear()
  set_before = drive.set_mph
  state = drive.run(5, cruise=True)  # Resume
  assert limit_of(state) == 35 and state.reason == ''
  assert set(drive.caps) == {35.} and drive.set_mph == set_before


def test_braking_above_45_does_not_let_go():
  drive = Drive()
  drive.on_highway()
  drive.run(1, sign=45)
  drive.run(1, brake=True, speed=50.)
  state = drive.run(1, brake=False, speed=52.)
  assert limit_of(state) == 70


def test_following_traffic_down_without_braking_does_not_let_go():
  drive = Drive()
  drive.on_highway()
  drive.run(1, sign=45)
  state = drive.run(20, speed=10.)
  assert limit_of(state) == 70
  assert limit_of(drive.run(20, speed=70.)) == 70


def test_letting_go_never_raises_a_limit():
  drive = Drive(ASK_NONE)
  drive.on_highway(65)
  drive.run(2, sign=55)
  drive.run(2, sign=45, speed=40., brake=True)
  drive.caps.clear()
  drive.run(3, brake=False)
  assert set(drive.caps) == {45.}


def test_new_set_uses_the_drivers_speed_while_a_low_sign_is_held():
  drive = Drive()
  drive.on_highway()
  drive.run(1, cruise=False, sign=45)
  assert drive.engage_target() is None
  drive.run(1, sign=None)  # the reading comes and goes between frames
  assert drive.engage_target() is None
  drive.run(1, sign=75)
  assert drive.engage_target() == 75


def test_matching_set_speed_is_not_a_yes():
  drive = Drive()
  drive.on_highway()
  state = drive.run(1, sign=45, set_mph=45.)
  assert limit_of(state) == 70 and pending_of(state) == 45


def test_reading_gaps_keep_the_hold():
  drive = Drive(ASK_NONE)
  drive.on_highway()
  drive.caps.clear()
  for _ in range(20):
    drive.run(1, sign=45)
    drive.run(1, sign=None)
  assert set(drive.caps) == {70.}


def test_low_roads_are_untouched():
  for on in (True, False):
    drive = Drive(ASK_NONE, on=on)
    drive.on_highway(55)
    seen = [limit_of(drive.run(0.2, sign=sign)) for sign in (45, 35, 25, 55, 30)]
    assert seen == [45, 35, 25, 55, 30]


def test_saved_switch():
  with OpenpilotPrefix():
    params = Params()
    params.put_bool('SpeedLimitController', True, block=True)
    assert read_params(params).highway_lockout
    params.put_bool(HIGHWAY_LOCKOUT_KEY, False, block=True)
    assert not read_params(params).highway_lockout
    params.put_bool(HIGHWAY_LOCKOUT_KEY, True, block=True)
    assert read_params(params).highway_lockout
