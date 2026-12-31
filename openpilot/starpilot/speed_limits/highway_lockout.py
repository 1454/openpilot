"""Low camera readings that cannot lower the limit in use until the driver says yes.

Two switches use the same prompt, so one reading never asks twice:
  Highway Speed Limit Lockout: a reading of 45 or lower while a limit of 65 or higher is in use.
  Ask Before Low Camera Limits: a reading 20 mph or more below the map's current limit.

The lockout never commands the car. It only decides whether one camera reading must wait for the
driver, and it lets go once the driver has slowed the car with their own brake or Cancel.
"""

from dataclasses import dataclass, replace

from openpilot.starpilot.speed_limits import acceptance as acc

MPH_TO_MPS = 0.44704
TOLERANCE_MPS = 0.05  # readings cross the wire as Float32
HIGHWAY_MPS = 65 * MPH_TO_MPS
LOW_MPS = 45 * MPH_TO_MPS
SLOWED_MPS = 45 * MPH_TO_MPS
MOVING_AGAIN_MPS = 50 * MPH_TO_MPS
MAP_GAP_MPS = 20 * MPH_TO_MPS
MAP_QUIET_NS = 5_000_000_000  # a shorter silence from the map is a dropout, not a new road
# A camera limit between 45 and 65 can itself be a misread, so it ends the highway only after it has stood this long.
SETTLE_NS = 60_000_000_000
# The first moments of the prompt leave + and - alone: a tap already on its way is about speed, not a yes.
WHEEL_GUARD_NS = 3_000_000_000
REASON = 'highway_lockout'


@dataclass(frozen=True)
class State:
  highway: bool = False
  accepted: acc.AcceptedLimit | None = None
  settling_since_ns: int | None = None
  slowed: bool = False
  low: acc.Candidate | None = None  # last low camera reading, kept through short gaps in sight
  below_map: bool = False  # the held reading was 20 mph or more below the map, kept through short map gaps
  map_disagrees: bool = False  # the map still reports such a limit, or did moments ago
  map_disagreed_ns: int = 0
  refused_mps: float | None = None  # the reading the driver said no to


def _low(candidate: acc.Candidate | None) -> bool:
  return candidate is not None and candidate.source == 'vision' and candidate.speed_mps <= LOW_MPS + TOLERANCE_MPS


def update(state: State, *, candidate: acc.Candidate | None, accepted: acc.AcceptedLimit | None, driver_chose: bool,
           speed_mps: float | None, driver_slowing: bool, now_ns: int, map_mps: float | None = None) -> State:
  """Track the highway limit, the driver's own slowing and the last low camera reading.

  driver_chose: the driver confirmed the accepted limit. driver_slowing: brake pressed or cruise not engaged.
  map_mps: the map's current limit, or None when it has none or Ask Before Low Camera Limits is off.
  """
  if accepted is None:
    state = replace(state, highway=False, settling_since_ns=None)
  elif accepted.candidate.speed_mps >= HIGHWAY_MPS - TOLERANCE_MPS:
    state = replace(state, highway=True, settling_since_ns=None)
  elif accepted != state.accepted:
    # Another source, the driver's yes, or a low limit already in use ends the highway at once.
    ends = driver_chose or accepted.candidate.source != 'vision' or accepted.candidate.speed_mps <= LOW_MPS + TOLERANCE_MPS
    state = replace(state, highway=state.highway and not ends, settling_since_ns=now_ns if state.highway and not ends else None)
  elif state.settling_since_ns is not None and now_ns - state.settling_since_ns >= SETTLE_NS:
    state = replace(state, highway=False, settling_since_ns=None)
  state = replace(state, accepted=accepted)
  if speed_mps is not None:
    if speed_mps > MOVING_AGAIN_MPS:
      state = replace(state, slowed=False)
    elif driver_slowing and speed_mps <= SLOWED_MPS:
      state = replace(state, slowed=True)
  if candidate is not None:
    if map_mps is not None:
      below_map = candidate.source == 'vision' and map_mps - candidate.speed_mps >= MAP_GAP_MPS - TOLERANCE_MPS
    else:
      below_map = (state.below_map and state.low is not None and
                   (candidate.source, candidate.speed_mps) == (state.low.source, state.low.speed_mps))
    low = candidate if below_map or _low(candidate) else None
    if low is None or state.refused_mps != low.speed_mps:
      state = replace(state, refused_mps=None)
    state = replace(state, low=low, below_map=below_map)
  if state.low is None:
    return replace(state, map_disagrees=False)
  if map_mps is None:
    return replace(state, map_disagrees=state.map_disagrees and now_ns - state.map_disagreed_ns < MAP_QUIET_NS)
  return replace(state, map_disagrees=map_mps - state.low.speed_mps >= MAP_GAP_MPS - TOLERANCE_MPS, map_disagreed_ns=now_ns)


def _applies(state: State) -> bool:
  return ((state.below_map or state.highway and _low(state.low)) and state.low is not None and state.accepted is not None and
          state.low.speed_mps < state.accepted.candidate.speed_mps)


def waiting(state: State) -> bool:
  """A low camera reading is being held until the driver answers."""
  return _applies(state) and (state.map_disagrees or not state.slowed)


def released(state: State) -> acc.Candidate | None:
  """The held reading to use now that the driver braked or cancelled at 45 mph or less.

  Keeping the highway limit here would let Resume speed the car up on a slower road. While the map still reports the
  higher limit this is the same road, so slowing for traffic is not a yes and only the driver's answer lowers it.
  """
  return state.low if _applies(state) and state.slowed and not state.map_disagrees and state.refused_mps is None else None


def wheel_guarded(state: object, now_ns: int) -> bool:
  """Whether this slcState's prompt is a held reading too new for a wheel tap to answer."""
  return str(state.reason) == REASON and now_ns - int(state.pendingSinceMonoTime) < WHEEL_GUARD_NS
