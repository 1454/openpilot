"""Added Controls: Stop Hold Test for a camera ACC Silverado. Off by default.

At a stop the truck's cruise locks itself and then ignores the gas command until the driver presses Resume
or taps the gas. Two messages from here go out together at that moment, so a log cannot say which one does it.
With the test on, each stop holds back one of them, or both, in turn. The CAN log then shows whether it locked.

The driver sees no change: cruise is reported as standing still, so the truck still waits for Resume or a gas tap.
"""
from opendbc.car.carlog import carlog

BRAKE_ONLY, CRUISE_ONLY, BOTH = 'brake', 'cruise', 'both'
TURNS = (BRAKE_ONLY, CRUISE_ONLY, BOTH)
HOLD_BRAKE = 150        # of 400. The normal stop sends 25 and leans on the truck's own hold.
ROLL_BRAKE = 250
MAX_PITCH = 0.06        # rad. A steeper or unknown slope keeps the normal messages.
MAX_HOLD_NS = 30_000_000_000
WAIT_AGAIN_NS = 2_400_000_000  # the truck's own delay before it locks again after a release


class StopHoldTest:
  def __init__(self):
    self.stops = 0
    self.release_ns = 0  # the last Resume, gas tap or truck lock while standing still
    self.failed = False  # a cruise fault during a test stop ends the test for this drive
    self._clear()

  def _clear(self):
    self.active = False
    self.waiting = False
    self.normal = False
    self.rolled = False
    self.holding_back = ''
    self.start_ns = 0

  def _end(self, why, now_ns):
    if self.active:
      carlog.warning({"event": "stopHoldTest", "stop": self.stops, "heldBack": self.holding_back, "result": why,
                      "seconds": round((now_ns - self.start_ns) / 1e9, 2)})

  def _back_to_normal(self, why, now_ns):
    self._end(why, now_ns)
    self.normal = True

  def update(self, enabled, *, long_active, full_stop, standstill, locked, resume, gas, brake, fault, pitch, now_ns):
    """Called before each command. full_stop is the normal decision to send both messages."""
    if not standstill:
      self.release_ns = 0
    elif resume or gas or locked:
      self.release_ns = now_ns
    if self.active and fault:
      self._end('fault', now_ns)
      self.failed = True
      self._clear()
    if gas and self.active and standstill and not brake:
      if self.waiting:
        self._end('gas', now_ns)
      self.waiting = False
      return
    if not long_active or gas or brake or self.failed:
      if self.active:
        self._end('driver', now_ns)
        self._clear()
      return
    if not self.active:
      # Only a fresh stop. After Resume, a gas tap or a lock the truck is free to go, as without the test.
      if not (enabled and full_stop and self.release_ns == 0 and pitch is not None and abs(pitch) <= MAX_PITCH):
        return
      self._clear()
      self.active = self.waiting = True
      self.holding_back = TURNS[self.stops % len(TURNS)]
      self.stops += 1
      self.start_ns = now_ns

    if locked and not self.normal:
      self._back_to_normal('locked', now_ns)
    if locked:
      # The truck holds itself from here, exactly as without the test.
      self.waiting = self.rolled = False
      return
    if resume:
      if self.waiting:
        self._end('resume', now_ns)
      self.waiting = False
      return
    if not standstill:
      if not self.waiting:
        self._clear()  # drove off
        return
      if not self.rolled:
        self.rolled = True
        self._back_to_normal('rolled', now_ns)
    if not self.waiting and full_stop and now_ns - self.release_ns >= WAIT_AGAIN_NS:
      self.waiting = True
    # Turning the switch off while stopped lets this stop finish on the normal messages.
    if not self.normal and (not enabled or now_ns - self.start_ns >= MAX_HOLD_NS):
      self._back_to_normal('time' if enabled else 'off', now_ns)

  def commands(self, gas, brake, full_stop, *, inactive_gas, standstill, locked):
    """(gas, brake, cruise full stop, brake full stop) for this frame."""
    if not self.active or locked or not (self.waiting or full_stop):
      return gas, brake, full_stop, full_stop
    brake = max(brake, ROLL_BRAKE if self.rolled else HOLD_BRAKE)
    if self.normal:
      stop = full_stop or (self.waiting and standstill)
      return inactive_gas, brake, stop, stop
    return inactive_gas, brake, self.holding_back == BRAKE_ONLY, self.holding_back == CRUISE_ONLY
