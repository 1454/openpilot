"""Ignore Low Camera Limits driven through the real SLC runtime, 20 frames a second, with a map limit."""

import pytest

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.speed_limits import highway_lockout as lockout
from openpilot.starpilot.speed_limits.runtime_settings import IGNORE_LOW_CAMERA_KEY, read_params
from openpilot.starpilot.speed_limits.tests.test_highway_lockout import ASK_LOWER, ASK_NONE, FRAME, MPH, Drive, limit_of, pending_of

SOURCES = {'SLCPriority1': 'Vision', 'SLCPriority2': 'Maps', 'SLCPriority3': 'Dashboard'}
GAP = 'gap'  # the map program stops answering


class MapDrive(Drive):
  """The lockout's truck on a road with a map limit. None is a road the map has no limit for."""

  def __init__(self, confirm=ASK_LOWER, ignore=True, **settings):
    super().__init__(confirm, extra=SOURCES | {IGNORE_LOW_CAMERA_KEY: ignore} | settings)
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


@pytest.mark.parametrize('confirm', [ASK_LOWER, ASK_NONE])
@pytest.mark.parametrize('limit,low', [(65, 45), (70, 45), (70, 50), (70, 25), (55, 35), (45, 25)])
def test_a_camera_limit_20_or_more_below_the_map_does_nothing(confirm, limit, low):
  drive = MapDrive(confirm)
  drive.interstate(limit)
  for _ in range(3):
    state = drive.run(1.5, sign=low)
    assert (limit_of(state), pending_of(state)) == (limit, None)
    assert state.reason != lockout.REASON
    state = drive.run(3, sign=None)
    assert (limit_of(state), pending_of(state)) == (limit, None)
  assert set(drive.caps) == {float(limit)}


def test_off_keeps_the_old_behavior():
  drive = MapDrive(ASK_NONE, ignore=False)
  drive.interstate(65)
  state = drive.run(1, sign=45)
  assert (limit_of(state), pending_of(state), state.reason) == (65, 45, lockout.REASON)
  drive = MapDrive(ASK_NONE, ignore=False)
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


def test_ignored_reading_keeps_the_limit_in_use_and_does_not_raise_it():
  drive = MapDrive(ASK_LOWER)
  drive.interstate(70)
  drive.run(1, sign=65)
  state = drive.tap_screen('accept')
  assert limit_of(state) == 65
  drive.caps.clear()
  state = drive.run(5, sign=45)
  assert (limit_of(state), pending_of(state)) == (65, None)
  assert set(drive.caps) == {65.0}


@pytest.mark.parametrize('gap', [GAP, None])
def test_a_map_gap_does_not_let_the_same_reading_in(gap):
  drive = MapDrive(ASK_NONE)
  drive.interstate(65)
  drive.run(.5, sign=45)
  state = drive.run(1, road=gap)
  assert (limit_of(state), pending_of(state)) == (65, None)
  state = drive.run(1, road=65)
  assert (limit_of(state), pending_of(state)) == (65, None)
  assert set(drive.caps) == {65.0}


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


def test_a_low_map_limit_is_never_ignored():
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
    assert read_params(params).ignore_low_camera
    params.put_bool(IGNORE_LOW_CAMERA_KEY, False, block=True)
    assert not read_params(params).ignore_low_camera
