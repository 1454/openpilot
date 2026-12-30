"""Slow, failure-tolerant reads of the Added Controls test toggles.

Every key defaults to off. Safe Mode and any read failure also read as off,
so a missing or unreadable parameter can never enable an experiment. A number
that is missing or out of range reads as its default.
"""
import math
import time

POLL_SECONDS = 1.0


class AddedToggles:
  def __init__(self, keys, params=None, period=POLL_SECONDS, clock=time.monotonic, numbers=None):
    self.keys = tuple(keys)
    self.limits = dict(numbers or {})  # key: (default, lowest, highest)
    self.numbers = {key: limits[0] for key, limits in self.limits.items()}
    self.params = params
    self.period = period
    self.clock = clock
    self.values = dict.fromkeys(self.keys, False)
    self.last_read = None

  def _read(self):
    try:
      if self.params.get_bool("SafeMode"):
        return dict.fromkeys(self.keys, False)
      return {key: bool(self.params.get_bool(key)) for key in self.keys}
    except Exception:
      return dict.fromkeys(self.keys, False)

  def _read_number(self, key):
    default, low, high = self.limits[key]
    try:
      value = float(self.params.get(key))
    except Exception:
      return default
    return value if math.isfinite(value) and low <= value <= high else default

  def update(self, allowed=True):
    if self.params is None or not allowed:
      self.values = dict.fromkeys(self.keys, False)
      self.last_read = None
      return self.values
    now = self.clock()
    if self.last_read is None or now - self.last_read >= self.period:
      self.values = self._read()
      self.numbers = {key: self._read_number(key) for key in self.limits}
      self.last_read = now
    return self.values

  def __getitem__(self, key):
    return self.values[key]

  def number(self, key):
    return self.numbers[key]
