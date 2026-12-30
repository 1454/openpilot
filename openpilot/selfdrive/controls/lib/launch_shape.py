"""Firm Launch, Soft Cruise: one steady pull up to about 20 mph, then a softer one from about 24 mph up.

The ceiling replaces the acceleration curve's limit. The launch part raises the request to the same steady pull, but
only when the plan already wants to go, and never more than the gap to the cars ahead allows. Braking, stops and
following distance stay with the planner.
"""
import math

import numpy as np

from openpilot.common.constants import CV

LAUNCH_KEY = "LaunchShape"
LAUNCH_ACCEL_KEY = "LaunchShapeLow"
CRUISE_PERCENT_KEY = "LaunchShapeHigh"
DEFAULT_LAUNCH_ACCEL = 1.8      # m/s^2
LAUNCH_ACCEL_RANGE = (1.0, 2.0)
DEFAULT_CRUISE_PERCENT = 70.0   # of the normal limit
CRUISE_PERCENT_RANGE = (40.0, 100.0)

LAUNCH_END = 20 * CV.MPH_TO_MS
CRUISE_START = 24 * CV.MPH_TO_MS
LAUNCH_JERK = 2.0               # m/s^3 while the launch part raises the request
GO_ACCEL = (0.2, 0.6)           # m/s^2 the driving model asks for: no help at the first, full help at the second
GO_CONFIRM = 0.2                # s
MIN_REQUEST = 0.15              # m/s^2; the planner itself must already be speeding up
GAP_TIME = 1.5                  # s the gap must still hold after pulling at the raised rate
GAP_STANDSTILL = 6.0            # m
SLOWER_BY = 0.5                 # m/s the truck must still be slower than the car ahead after that
TURN_ACCEL = (1.0, 2.0)         # m/s^2 sideways
TURN_ANGLE = (60.0, 150.0)      # degrees of steering wheel


def straight(lateral_accel: float, steering_angle: float) -> float:
  """1 going straight, 0 in a turn, where the profile's own limit is kept."""
  return float(np.interp(abs(lateral_accel), TURN_ACCEL, [1.0, 0.0])) * float(np.interp(abs(steering_angle), TURN_ANGLE, [1.0, 0.0]))


def ceiling(v_ego: float, normal: float, launch_accel: float, cruise_percent: float, straightness: float = 1.0) -> float:
  """The acceleration limit at this speed. `normal` is what the chosen profile allows."""
  launch = launch_accel if normal >= launch_accel else normal + (launch_accel - normal) * straightness
  return float(np.interp(v_ego, [LAUNCH_END, CRUISE_START], [launch, min(normal, launch_accel) * cruise_percent / 100.0]))


def gap_limit(lead, v_ego: float, follow_seconds: float) -> float:
  """The strongest steady pull that keeps the following gap and doesn't end up running at the car ahead."""
  d, v = float(lead.dRel), max(float(lead.vLead), 0.0)
  if not (math.isfinite(d) and math.isfinite(v)) or d <= 0.0:
    return 0.0
  slowing = min(float(lead.aLeadK), 0.0) if math.isfinite(lead.aLeadK) else 0.0
  v_end = max(v + slowing * GAP_TIME, 0.0)
  room = d + (v + v_end) / 2.0 * GAP_TIME - v_ego * GAP_TIME - GAP_STANDSTILL - follow_seconds * v_ego
  by_gap = room / (0.5 * GAP_TIME ** 2 + follow_seconds * GAP_TIME)
  by_speed = (v_end - SLOWER_BY - v_ego) / GAP_TIME
  return min(by_gap, by_speed)


class LaunchShape:
  def __init__(self, dt: float):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.go_time = 0.0

  def update(self, *, eligible: bool, target: float, previous: float, v_ego: float, model_accel: float, leads,
             follow_seconds: float, launch_accel: float, limit: float, straightness: float) -> float:
    """The request, raised toward the steady pull when the road and the plan allow it. Never lowered."""
    values = (target, previous, v_ego, model_accel, follow_seconds, limit, straightness)
    if (not eligible or not all(math.isfinite(x) for x in values) or not 0.0 <= v_ego < CRUISE_START or
        target < MIN_REQUEST or model_accel <= GO_ACCEL[0]):
      self.reset()
      return target
    self.go_time += self.dt
    if self.go_time < GO_CONFIRM:
      return target
    pull = launch_accel * straightness * float(np.interp(model_accel, GO_ACCEL, [0.0, 1.0]))
    for lead in leads:
      if lead.present:
        pull = min(pull, gap_limit(lead, v_ego, follow_seconds))
    pull = min(pull, limit, max(previous, 0.0) + LAUNCH_JERK * self.dt)
    return max(target, pull)
