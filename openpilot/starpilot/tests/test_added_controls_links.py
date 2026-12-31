"""Each Added Controls link: the menu grays the setting, refuses On, and the driving code ignores a saved On."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

import pytest

from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper, LaneChangeState
from openpilot.selfdrive.controls.lib.gas_command import grade_settings, limit_grade_feedforward
from openpilot.selfdrive.controls.lib.lead_pipeline import LeadPipeline
from openpilot.selfdrive.controls.lib.longitudinal_planner import E2E_ACCEPTED_SPEED_KEY, E2E_ASSIST_KEY, LongitudinalPlanner
from openpilot.starpilot.speed_limits.runtime import Runtime
from openpilot.starpilot.speed_limits.runtime_settings import HIGHWAY_LOCKOUT_KEY, parse
from openpilot.starpilot.ui.added_controls_feature import ADDED_KEYS, AddedControlsFeature
from openpilot.starpilot.ui.feature_settings_state import FeatureSettingsRequest, row_change, row_default

TRUCK = SimpleNamespace(carFingerprint="CHEVROLET_SILVERADO", networkLocation="fwdCamera", wheelbase=3.75, mass=2450., centerToFront=1.875)
STOCK_E2E = json.dumps({"mode": "stock"})
AUTOMATIC = json.dumps({"mode": "conditional_experimental"})
LANES_OFF = json.dumps({"version": 1, "enabled": False, "minimumSpeedMps": 9.0, "onePerSignal": True})
NO_MAPS = {"SpeedLimitController": "1", "SLCPriority1": "Vision", "SLCPriority2": "Dashboard", "SLCPriority3": "Off"}
NO_VISION = {"SpeedLimitController": "1", "SLCPriority1": "Dashboard", "SLCPriority2": "Map Data", "SLCPriority3": "Off"}

# setting, saved settings that block it, what the menu says, saved settings that free it
LINKS = (
  ("LeadFutureMotion", {}, "Needs Batmobile Lead Tracker.", {"BatmobileLeadTracker": "1"}),
  ("LeadResponsiveMotion", {}, "Needs Batmobile Lead Tracker.", {"BatmobileLeadTracker": "1"}),
  ("LeadDistanceVelocity", {"BatmobileLeadTracker": "1"}, "Not used while Batmobile Lead Tracker is on.", {}),
  ("E2ESlowingAcceptedSpeed", {}, "Needs E2E Slowing Assist.", {"E2ESlowingAssist": "1"}),
  ("E2ESlowingAssist", {"ExperimentalMode": "1", "ConditionalModeConfig": STOCK_E2E}, "Needs Driving Modes on Automatic or Chill.",
   {"ExperimentalMode": "1", "ConditionalModeConfig": AUTOMATIC}),
  ("E2ESlowingAcceptedSpeed", {"E2ESlowingAssist": "1", "ExperimentalMode": "1"}, "Needs Driving Modes on Automatic or Chill.",
   {"E2ESlowingAssist": "1", "ExperimentalMode": "0"}),
  ("LaneChangeFreshSignal", {"LaneChangePreferences": LANES_OFF}, "Needs Allow lane changes.", {}),
  ("HighwaySpeedLimitLockout", {}, "Needs Speed Limit Controller.", {"SpeedLimitController": "1"}),
  ("HighwaySpeedLimitLockout", NO_VISION, "Needs Vision as a Speed Limit Controller source.", NO_VISION | {"SLCPriority3": "Vision"}),
  ("IgnoreLowCameraLimits", {}, "Needs Speed Limit Controller.", {"SpeedLimitController": "1"}),
  ("IgnoreLowCameraLimits", NO_VISION, "Needs Vision as a Speed Limit Controller source.", NO_VISION | {"SLCPriority3": "Vision"}),
  ("IgnoreLowCameraLimits", NO_MAPS, "Needs Maps as a Speed Limit Controller source.", NO_MAPS | {"SLCPriority2": "Maps"}),
  *((key, {"Gm1500Tune": "1"}, "Not used while GM1500 Long and Lat Tune is on.", {}) for key in
    ("GasTireRadius", "GasDragCoeff", "GasFrontalArea", "GasAirDensity", "GasGradeGain", "GasGradeUphillCap")),
  ("GasGradeGain", {"LongPitch": "0"}, "Needs Grade Compensation.", {"LongPitch": "1"}),
  ("GasGradeUphillCap", {"LongPitch": "0"}, "Needs Grade Compensation.", {"LongPitch": "1"}),
  ("GasGradeUphillCap", {"GasGradeGain": "0"}, "Needs Grade Strength above 0.", {"GasGradeGain": "5"}),
)


@pytest.fixture
def menu():
  with tempfile.TemporaryDirectory() as directory:
    params = Params(directory)

    def save(values):
      for key, value in values.items():
        Path(params.get_param_path(key)).write_text(value)

    owner = SimpleNamespace(params=params, authority=lambda _: True, vehicle_params=lambda: TRUCK)
    feature = AddedControlsFeature(owner)
    yield SimpleNamespace(save=save, feature=feature, row=lambda key: next(row for row in feature.rows(True) if row.key == key),
                          raw=lambda key: Path(params.get_param_path(key)).read_text())


@pytest.mark.parametrize("key,blocked,notice,free", LINKS)
def test_a_setting_that_cannot_act_is_gray_says_why_and_refuses_on(menu, key, blocked, notice, free):
  numeric = key.startswith("Gas")
  menu.save(blocked | ({} if numeric else {key: "0"}))
  row = menu.row(key)
  assert (row.available, row.notice, row.disabled_reason) == (False, notice, notice)
  assert row_change(row) is None and row_default(row) is None
  assert not menu.feature.apply(FeatureSettingsRequest(key, row.source, "1.2" if numeric else "On"))
  if not numeric:
    assert menu.raw(key) == "0"
  menu.save(free if free else dict.fromkeys(set(blocked) - {"LaneChangePreferences"}, "0") | ({"LaneChangePreferences": ""} if "LaneChangePreferences" in blocked else {}))
  assert menu.row(key).available and not menu.row(key).notice


@pytest.mark.parametrize("key,blocked,notice,free", [link for link in LINKS if not link[0].startswith("Gas")])
def test_a_saved_on_is_kept_while_waiting_and_can_only_be_turned_off(menu, key, blocked, notice, free):
  menu.save(blocked | {key: "1"})
  row = menu.row(key)
  assert row.value == "On" and row.waiting and row.available and row.notice.startswith(notice) and "Saved on" in row.notice
  request = row_change(row)
  assert request.value == "Off" and menu.raw(key) == "1"
  assert menu.feature.apply(request) and menu.raw(key) == "0"
  assert not menu.row(key).available


def test_turning_a_parent_off_keeps_the_children_and_turning_it_on_names_them(menu):
  menu.save({"BatmobileLeadTracker": "1", "LeadFutureMotion": "1", "LeadResponsiveMotion": "1"})
  assert not menu.row("LeadFutureMotion").waiting
  assert menu.feature.apply(row_change(menu.row("BatmobileLeadTracker")))
  assert (menu.raw("LeadFutureMotion"), menu.raw("LeadResponsiveMotion")) == ("1", "1")
  assert menu.row("BatmobileLeadTracker").notice == "Turning this on also starts Future Lead Position and Responsive Lead, saved on below."
  assert menu.feature.apply(row_change(menu.row("LeadResponsiveMotion")))
  assert menu.row("BatmobileLeadTracker").notice == "Turning this on also starts Future Lead Position, saved on below."
  assert menu.raw("BatmobileLeadTracker") == "0"


def test_a_nested_setting_sits_right_under_the_one_it_needs(menu):
  rows = [row for row in menu.feature.rows(True)]
  assert {row.key for row in rows} & ADDED_KEYS == ADDED_KEYS
  labels = [row.label for row in rows]
  for index, row in enumerate(rows):
    if row.parent:
      above = next(item for item in reversed(rows[:index]) if item.nested < row.nested)
      assert above.label == row.parent and labels.index(row.parent) == rows.index(above)
  assert [row.key for row in rows if row.parent] == ["E2ESlowingAcceptedSpeed", "LeadFutureMotion", "LeadResponsiveMotion", "LaunchShapeLow", "LaunchShapeHigh",
                                                          "GasGradeUphillCap"]


def test_lead_stages_do_nothing_without_the_tracker():
  raw = [{"vLead": 10.}, {"vLead": 12.}]
  pipeline = LeadPipeline()
  assert pipeline.update([object(), object()], raw, 1., 20., 0., True, enabled=False, future_enabled=True, responsive_enabled=True) is raw
  assert not (pipeline.was_future or pipeline.was_responsive)


class SavedOn:
  def __init__(self, *keys):
    self.keys = keys

  def get_bool(self, key):
    return key in self.keys


@pytest.mark.parametrize("saved,end_to_end,acts", [
  ((E2E_ASSIST_KEY,), False, True), ((E2E_ACCEPTED_SPEED_KEY,), False, False), ((E2E_ASSIST_KEY, E2E_ACCEPTED_SPEED_KEY), True, False)])
def test_e2e_slowing_needs_its_toggle_and_chill(saved, end_to_end, acts):
  from opendbc.car.honda.interface import CarInterface
  from opendbc.car.honda.values import CAR
  from openpilot.selfdrive.controls.tests.test_e2e_slowing_toggle import bus

  planner = LongitudinalPlanner(CarInterface.get_non_essential_params(CAR.HONDA_CIVIC_BOSCH), init_v=20.0)
  planner.CP.openpilotLongitudinalControl = True
  planner.added_toggles.params = SavedOn(*saved)
  calls = []
  assist = planner.e2e_assist.update
  planner.e2e_assist.update = lambda **values: calls.append(values["eligible"]) or assist(**values)
  sm = bus(1_000_000_000)
  sm.data["selfdriveState"] = SimpleNamespace(enabled=True, experimentalMode=end_to_end, personality=sm.data["selfdriveState"].personality)
  planner.update(sm)
  assert any(calls) is acts


@pytest.mark.parametrize("allowed", [True, False])
def test_a_fresh_signal_starts_nothing_while_lane_changes_are_off(allowed):
  helper = DesireHelper()
  helper.policy = replace(helper.policy, enabled=allowed)
  car_state = SimpleNamespace(vEgo=30., leftBlinker=False, rightBlinker=False, steeringPressed=False, steeringTorque=0., leftBlindspot=False,
                              rightBlindspot=False, brakePressed=False)
  states = set()
  for frame in range(100):
    car_state.leftBlinker = frame > 20
    car_state.steeringPressed, car_state.steeringTorque = frame > 40, 5.
    helper.update(car_state, True, 0.5, fresh_signal=True)
    states.add(helper.lane_change_state)
  assert (states != {LaneChangeState.off}) is allowed


def test_the_lockout_needs_the_speed_limit_controller():
  for control in (False, True):
    settings = parse({"SpeedLimitController": control, HIGHWAY_LOCKOUT_KEY: True})
    assert Runtime(settings, session_id="drive")._lockout_on is control


def test_the_uphill_cap_does_nothing_without_grade_strength():
  gain, cap = grade_settings(SimpleNamespace(gas_grade_gain=0., gas_grade_uphill_cap=1.))
  assert limit_grade_feedforward(0., 0.8 * gain, cap) == 0.


def test_the_gm1500_gas_map_takes_none_of_the_gas_sliders():
  import inspect
  from opendbc.car.gm.ordinary import gm1500_demands
  assert "gas_model" not in inspect.signature(gm1500_demands).parameters
