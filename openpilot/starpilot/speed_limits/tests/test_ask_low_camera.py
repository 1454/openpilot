"""Ask Before Low Camera Limits driven through the real SLC runtime, 20 frames a second, with a map limit."""

import pytest

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.speed_limits import highway_lockout as lockout
from openpilot.starpilot.speed_limits.runtime_settings import ASK_LOW_CAMERA_KEY, read_params
from openpilot.starpilot.speed_limits.tests.test_highway_lockout import ASK_LOWER, ASK_NONE, FRAME, MPH, Drive, limit_of, pending_of

SOURCES = {'SLCPriority1': 'Vision', 'SLCPriority2': 'Maps', 'SLCPriority3': 'Dashboard'}
GAP = 'gap'  # the map program stops answering


class MapDrive(Drive):
  """The lockout's truck on a road with a map limit. None is a road the map has no limit for."""

  def __init__(self, confirm=ASK_LOWER, ask=True, **settings):
    super().__init__(confirm, extra=SOURCES | {ASK_LOW_CAMERA_KEY: ask} | settings)
    self.road, self.way = None, 100

  def frame(self, **action):
    self.updated['mapdOut'] = self.valid['mapdOut'] = self.alive['mapdOut'] = self.road != GAP
    if self.road != GAP:
      event = log.Event.new_message()
      road = event.init('mapdOut')
      at = self.now + FRAME
      values = {'sampleVersion': 2, 'roadStatus': 'matchedLimit' if self.road else 'matchedNoLimit', 'gpsSource': 'external', 'gpsMonoTime': at,
                'computedMonoTime': at, 'sourceGeneration': 1, 'producerSession': 41, 'speedLimit': (self.road or 0) * MPH, 'tileLoaded': True,
                'wayId': self.way, 'waySelectionType': 'current'}
      for name, value in values.items():
        setattr(road, name, value)
      self.data['mapdOut'] = road
    return super().frame(**action)

  def interstate(self, limit=65):
    state = self.run(2, road=limit)
    if limit_of(state) != limit:
      state = self.tap_screen('adopt')
    assert limit_of(state) == limit
    self.caps.clear()
    return state


GAPS = [(65, 45), (70, 45), (70, 50), (70, 25), (55, 35), (45, 25)]


@pytest.mark.parametrize('confirm', [ASK_LOWER, ASK_NONE])
@pytest.mark.parametrize('limit,low', GAPS)
def test_asks_for_30_seconds_and_no_answer_keeps_the_limit(confirm, limit, low):
  drive = MapDrive(confirm)
  drive.interstate(limit)
  state = drive.run(29.5, sign=low)
  assert (limit_of(state), pending_of(state), state.pendingSource) == (limit, low, 'vision')
  state = drive.run(1)
  assert (limit_of(state), pending_of(state)) == (limit, None)
  asked = set()
  for sign in (None, low, None, low):  # the same reading coming and going does not ask again
    drive.sign = sign
    asked |= {pending_of(drive.run(.5)) for _ in range(20)}
  assert asked == {None}
  assert set(drive.caps) == {float(limit)}


@pytest.mark.parametrize('confirm', [ASK_LOWER, ASK_NONE])
@pytest.mark.parametrize('limit,low', GAPS)
def test_a_sign_that_passes_still_gets_its_30_seconds(confirm, limit, low):
  drive = MapDrive(confirm)
  drive.interstate(limit)
  drive.run(1, sign=low)
  state = drive.run(28, sign=None)
  assert (limit_of(state), pending_of(state)) == (limit, low)
  state = drive.run(2)
  assert (limit_of(state), pending_of(state)) == (limit, None)
  assert set(drive.caps) == {float(limit)}


@pytest.mark.parametrize('answer', ['wheel', 'screen'])
@pytest.mark.parametrize('confirm', [ASK_LOWER, ASK_NONE])
@pytest.mark.parametrize('limit,low', GAPS)
def test_yes_uses_the_lower_limit_and_the_map_does_not_undo_it(answer, confirm, limit, low):
  drive = MapDrive(confirm)
  drive.interstate(limit)
  drive.run(4, sign=low)
  state = drive.tap_wheel('accel') if answer == 'wheel' else drive.tap_screen('accept')
  assert limit_of(state) == low
  drive.caps.clear()
  state = drive.run(30, sign=None)
  assert (limit_of(state), pending_of(state)) == (low, None) and set(drive.caps) == {float(low)}


@pytest.mark.parametrize('limit,low', GAPS)
def test_no_keeps_the_limit(limit, low):
  drive = MapDrive(ASK_NONE)
  drive.interstate(limit)
  drive.run(4, sign=low)
  drive.tap_wheel('decel')
  state = drive.run(60)
  assert (limit_of(state), pending_of(state)) == (limit, None) and set(drive.caps) == {float(limit)}


def test_a_speed_tap_in_the_first_moments_is_not_a_yes():
  drive = MapDrive(ASK_NONE)
  drive.interstate(55)
  drive.run(.5, sign=35)
  state = drive.tap_wheel('accel')
  assert (limit_of(state), pending_of(state)) == (55, 35) and drive.set_mph == 81.


def test_a_matching_set_speed_is_not_a_yes():
  drive = MapDrive(ASK_NONE)
  drive.interstate(55)
  state = drive.run(1, sign=35, set_mph=35.)
  assert (limit_of(state), pending_of(state)) == (55, 35)


@pytest.mark.parametrize('gap', [None, GAP])
def test_slowing_for_traffic_is_not_a_yes(gap):
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(1, sign=45)
  drive.run(5, speed=20., brake=True)
  drive.run(3, road=gap)  # a map dropout in the jam changes nothing
  state = drive.run(60, road=65, brake=False)
  assert limit_of(state) == 65 and set(drive.caps) <= {65., None}


def test_braking_onto_a_ramp_with_no_map_limit_still_lets_go():
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(1, sign=35)
  drive.run(2, speed=35., brake=True)
  state = drive.run(7, road=None, way=200)
  state = drive.run(1, brake=False)
  assert limit_of(state) == 35


@pytest.mark.parametrize('answered', [True, False])
def test_turning_down_the_camera_does_not_turn_down_the_map(answered):
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(4, sign=45)
  if answered:
    drive.tap_wheel('decel')
  drive.run(31, sign=None)
  assert limit_of(drive.run(2, road=45, way=200)) == 45


def test_one_switch_works_without_the_other():
  drive = MapDrive(ASK_NONE, HighwaySpeedLimitLockout=False)
  drive.interstate(65)
  assert pending_of(drive.run(1, sign=45)) == 45
  drive = MapDrive(ASK_NONE, HighwaySpeedLimitLockout=False)
  drive.interstate(65)
  drive.run(1, road=None)
  assert limit_of(drive.run(1, sign=45)) == 45


def test_off_keeps_the_old_behavior():
  drive = MapDrive(ASK_NONE, ask=False)
  drive.interstate(65)
  state = drive.run(1, sign=45)
  assert (limit_of(state), pending_of(state), state.reason) == (65, 45, lockout.REASON)
  drive = MapDrive(ASK_NONE, ask=False)
  drive.interstate(55)
  assert limit_of(drive.run(1, sign=35)) == 35


@pytest.mark.parametrize('limit,low', [(65, 50), (70, 55), (55, 40), (45, 30)])
def test_a_smaller_gap_follows_the_usual_setting(limit, low):
  drive = MapDrive(ASK_LOWER)
  drive.interstate(limit)
  state = drive.run(1, sign=low)
  assert (limit_of(state), pending_of(state)) == (limit, low)
  drive = MapDrive(ASK_NONE)
  drive.interstate(limit)
  assert limit_of(drive.run(1, sign=low)) == low


def test_a_higher_camera_limit_is_untouched():
  drive = MapDrive(ASK_LOWER)
  drive.interstate(45)
  assert limit_of(drive.run(1, sign=65)) == 65


@pytest.mark.parametrize('gap', [GAP, None])
def test_a_map_gap_does_not_let_the_same_reading_in(gap):
  drive = MapDrive(ASK_NONE)
  drive.interstate(55)
  drive.run(.5, sign=35)
  state = drive.run(10, road=gap)
  assert (limit_of(state), pending_of(state)) == (55, 35)
  state = drive.run(30, road=55)
  assert (limit_of(state), pending_of(state)) == (55, None)
  assert set(drive.caps) == {55.0}


@pytest.mark.parametrize('gap', [GAP, None])
def test_without_a_map_limit_the_highway_lockout_still_asks(gap):
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(1, road=gap)
  state = drive.run(1, sign=45)
  assert (limit_of(state), pending_of(state), state.reason) == (65, 45, lockout.REASON)


def test_leaving_the_highway_takes_the_new_roads_limit():
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(1, sign=45)
  state = drive.run(2, road=45, way=200, sign=None)
  assert limit_of(state) == 45
  assert limit_of(drive.run(1, sign=35)) == 35


def test_a_low_map_limit_is_used():
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(1, sign=65)
  assert limit_of(drive.run(2, road=40, way=200)) == 40


def test_camera_first_then_map():
  drive = MapDrive(ASK_NONE)
  drive.run(1, sign=45)
  assert limit_of(drive.run(2, road=65)) == 65


def test_maps_must_be_a_chosen_source():
  drive = MapDrive(ASK_NONE, SLCPriority2='Off')
  drive.run(1, sign=55, road=55)
  assert limit_of(drive.run(1, sign=35)) == 35


def test_saved_switch():
  with OpenpilotPrefix():
    params = Params()
    params.put_bool('SpeedLimitController', True, block=True)
    assert read_params(params).ask_low_camera
    params.put_bool(ASK_LOW_CAMERA_KEY, False, block=True)
    assert not read_params(params).ask_low_camera
