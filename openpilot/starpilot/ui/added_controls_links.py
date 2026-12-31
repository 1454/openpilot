"""Which Added Controls need another setting first.

The driving code already ignores a setting whose requirement is not met. This is the same rule for the menus,
so a setting that would do nothing is shown gray with what it needs, and cannot be turned on.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from types import SimpleNamespace

from openpilot.starpilot.lateral.lane_change_preferences import KEY as LANE_CHANGE_KEY, decode as decode_lane_change
from openpilot.starpilot.saved_source import read_saved

MODE_KEY = "ConditionalModeConfig"
SOURCES = (("SLCPriority1", b"Vision"), ("SLCPriority2", b"Map Data"), ("SLCPriority3", b"Off"))
GM1500_REPLACES = ("GasTireRadius", "GasDragCoeff", "GasFrontalArea", "GasAirDensity", "GasGradeGain", "GasGradeUphillCap")
# Shown indented under the setting it needs.
NESTED = {
  "LaunchShapeLow": ("LaunchShape", "Firm Launch, Soft Cruise"),
  "LaunchShapeHigh": ("LaunchShape", "Firm Launch, Soft Cruise"),
  "E2ESlowingAcceptedSpeed": ("E2ESlowingAssist", "E2E Slowing Assist"),
  "LeadFutureMotion": ("BatmobileLeadTracker", "Batmobile Lead Tracker"),
  "LeadResponsiveMotion": ("BatmobileLeadTracker", "Batmobile Lead Tracker"),
  "GasGradeUphillCap": ("GasGradeGain", "Grade Strength"),
}


class AddedLinks:
  """One reading of every setting the links depend on. An unreadable one never blocks a control."""

  def __init__(self, params, vehicle_params: Callable[[], object | None]):
    self.params = params
    self.vehicle_params = vehicle_params

  def _raw(self, key: str, limit: int = 64) -> bytes | None:
    raw, readable = read_saved(self.params, key, limit)
    return raw if readable else None

  def _on(self, key: str) -> bool:
    return self._raw(key) == b"1"

  def _always_end_to_end(self) -> bool:
    if self._raw("ExperimentalMode") != b"1":
      return False
    document = self._raw(MODE_KEY, 4096)
    if not document:
      return True
    try:
      return bool(json.loads(document).get("mode") == "stock")
    except (ValueError, AttributeError, RecursionError):
      return False

  def _lane_changes_off(self) -> bool:
    raw = self._raw(LANE_CHANGE_KEY, 512)
    policy = decode_lane_change(raw) if raw else None
    return policy is not None and not policy.enabled

  def _gm1500_gas_map(self) -> bool:
    cp = self.vehicle_params()
    return (self._on("Gm1500Tune") and str(getattr(cp, "carFingerprint", "")) == "CHEVROLET_SILVERADO" and
            str(getattr(cp, "networkLocation", "")) == "fwdCamera")

  def _no_grade_strength(self) -> bool:
    try:
      return float(self._raw("GasGradeGain") or b"100") == 0.0
    except ValueError:
      return False

  def needs(self, key: str) -> str:
    """What this setting is waiting for, or an empty string when it can act."""
    if key in ("LeadFutureMotion", "LeadResponsiveMotion") and not self._on("BatmobileLeadTracker"):
      return "Batmobile Lead Tracker"
    if key in ("LaunchShapeLow", "LaunchShapeHigh") and self._raw("LaunchShape") == b"0":
      return "Firm Launch, Soft Cruise"
    if key == "LeadDistanceVelocity" and self._on("BatmobileLeadTracker"):
      return "Batmobile Lead Tracker off"
    if key == "E2ESlowingAcceptedSpeed" and not self._on("E2ESlowingAssist"):
      return "E2E Slowing Assist"
    if key in ("E2ESlowingAssist", "E2ESlowingAcceptedSpeed") and self._always_end_to_end():
      return "Driving Modes on Automatic or Chill"
    if key == "LaneChangeFreshSignal" and self._lane_changes_off():
      return "Allow lane changes"
    if key in ("HighwaySpeedLimitLockout", "IgnoreLowCameraLimits"):
      if not self._on("SpeedLimitController"):
        return "Speed Limit Controller"
      sources = [self._raw(source) or default for source, default in SOURCES]
      if b"Vision" not in sources:
        return "Vision as a Speed Limit Controller source"
      if key == "IgnoreLowCameraLimits" and not {b"Maps", b"Map Data", b"Highest", b"Lowest"} & set(sources):
        return "Maps as a Speed Limit Controller source"
    if key in GM1500_REPLACES and self._gm1500_gas_map():
      return "GM1500 Long and Lat Tune off"
    if key in ("GasGradeGain", "GasGradeUphillCap") and self._raw("LongPitch") == b"0":
      return "Grade Compensation"
    if key == "GasGradeUphillCap" and self._no_grade_strength():
      return "Grade Strength above 0"
    return ""

  def blocked(self, key: str, value: str) -> bool:
    """A setting that cannot act may still be turned off, but not on."""
    return value != "Off" and bool(self.needs(key))

  def shown(self, key: str, value: str) -> SimpleNamespace:
    needs = self.needs(key)
    waiting = bool(needs) and value == "On"
    if needs.endswith(" off"):
      text = f"Not used while {needs.removesuffix(' off')} is on."
    else:
      text = f"Needs {needs}."
    notice = f"{text} Saved on, so it starts then. You can turn it off now." if waiting else text if needs else ""
    if key == "BatmobileLeadTracker" and value == "Off":
      also = [label for child, label in (("LeadFutureMotion", "Future Lead Position"), ("LeadResponsiveMotion", "Responsive Lead"))
              if self._on(child)]
      if also:
        notice = f"Turning this on also starts {' and '.join(also)}, saved on below."
    return SimpleNamespace(needs=needs, waiting=waiting, notice=notice, parent=NESTED.get(key, ("", ""))[1])
