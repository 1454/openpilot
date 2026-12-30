"""Coast to Lead: lift off the gas early behind a slower car, and brake lightly only when coasting is not enough.

It only ever lowers the acceleration the planner already chose. Stops, hard braking, cut-ins and warnings stay with
the planner, which keeps running unchanged next to it.
"""
import math

COAST_BASE = 0.15               # m/s^2 of engine braking asked for on top of air drag
COAST_DRAG = 0.0003             # m/s^2 per (m/s)^2
MIN_SPEED = 4.0                 # m/s; below this the planner's own stop is used
LIFT_CONFIRM = 0.2              # s a lead must be seen before the gas is lifted
BRAKE_CONFIRM = 0.5             # s before light braking may start
LIFT_CLOSING = 1.0              # m/s faster than the lead
DONE_CLOSING = 0.3
LIFT_ON = 0.6                   # share of the coasting rate that the remaining room asks for
LIFT_OFF = 0.35
FAR_ROOM = 10.0                 # m; light braking is only for a lead first met with more room than this
MIN_ROOM = 4.0
MAX_BRAKE = 1.2                 # m/s^2; anything firmer is the planner's call
LOST_HOLD = 2.5                 # s without gas after a slower lead drops out of view
JUMP = 6.0                      # m; a sudden change in distance is a different car
ONSET_JERK = 1.0                # m/s^3 once off the gas
LIFT_JERK = 2.5                 # m/s^3 while easing off the gas
RELEASE_JERK = 0.8


def coast_rate(v_ego: float) -> float:
  """What the truck loses with the throttle closed, on the low side so it is reached without the brakes."""
  return COAST_BASE + COAST_DRAG * v_ego * v_ego


class LeadCoast:
  def __init__(self, dt: float):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.seen = 0.0
    self.lost = math.inf
    self.v_lead = None
    self.distance = None
    self.approach = False
    self.lifting = False
    self.closing = 0.0
    self.need = 0.0
    self.limit = None

  def _observe(self, lead, v_ego: float) -> bool:
    """Track the lead. True when a usable one is in view."""
    if not lead.present:
      if self.seen > 0.0:
        self.lost = 0.0
      self.seen = 0.0
      self.lost += self.dt
      return False
    d, v = float(lead.dRel), max(float(lead.vLead), 0.0)
    if self.distance is not None and abs(d - self.distance) > JUMP + abs(v_ego - v) * min(self.lost, LOST_HOLD):
      # A different car: start over, and leave its braking to the planner until it proves to be far away.
      self.seen, self.v_lead, self.approach, self.lifting = 0.0, None, False, False
    if self.v_lead is None:
      self.v_lead = v
    else:
      self.v_lead += (v - self.v_lead) * self.dt / (0.25 if v < self.v_lead else 0.5)
    self.distance = d
    self.seen += self.dt
    self.lost = 0.0
    return True

  def update(self, *, eligible: bool, lead, v_ego: float, follow_seconds: float, stop_distance: float,
             target: float, previous: float, lane_change: bool = False) -> float:
    values = (v_ego, follow_seconds, target, previous) + ((lead.dRel, lead.vLead) if lead.present else ())
    if not eligible or not all(math.isfinite(x) for x in values) or (lead.present and lead.dRel <= 0):
      self.reset()
      return target

    coast = coast_rate(v_ego)
    want = None
    if self._observe(lead, v_ego):
      self.closing = v_ego - self.v_lead
      room = self.distance - (stop_distance + 1.0 + follow_seconds * self.v_lead)
      need = self.closing ** 2 / (2.0 * max(room, MIN_ROOM)) if self.closing > 0.0 else 0.0
      self.need = need
      if self.closing > LIFT_CLOSING and need > LIFT_ON * coast and self.seen >= LIFT_CONFIRM:
        if not self.lifting:
          self.approach = room > FAR_ROOM
        self.lifting = True
      elif self.closing < DONE_CLOSING or need < LIFT_OFF * coast:
        self.lifting = self.approach = False
      if self.lifting:
        want = -coast
        if self.approach and self.seen >= BRAKE_CONFIRM and need > coast:
          want = -min(need, MAX_BRAKE)
    elif self.lost <= LOST_HOLD and self.closing > LIFT_CLOSING and (self.lifting or self.need > LIFT_OFF * coast) and not lane_change:
      want = -coast  # it was slower, near enough to matter, and nobody saw it leave, so stay off the gas for a moment
    else:
      self.lifting = self.approach = False
      self.closing = self.need = 0.0
      self.v_lead = self.distance = None

    if want is not None and v_ego < MIN_SPEED:
      want = None
    start = self.limit if self.limit is not None else previous if want is None else max(previous, want)
    if want is not None:
      if want < start:
        self.limit = max(want, start - (LIFT_JERK if start > 0.0 else ONSET_JERK) * self.dt)
      else:
        self.limit = min(want, start + RELEASE_JERK * self.dt)
    elif self.limit is not None:
      self.limit += RELEASE_JERK * self.dt
      if self.limit >= target:
        self.limit = None
    if self.limit is None:
      return target
    if target < self.limit:
      # The planner is braking harder. Follow it, so nothing is handed back suddenly.
      if want is None:
        self.limit = None
      return target
    return self.limit
