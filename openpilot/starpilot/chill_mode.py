"""Fork driving mode switch: On drives in Chill, Off drives in upstream's always-on End to End."""

from openpilot.starpilot.saved_source import read_saved

CHILL_KEY = "ChillMode"


def read_chill(params, last: bool = True) -> bool:
  """A missing value is the default, On. An unreadable or invalid value keeps the last known choice."""
  raw, readable = read_saved(params, CHILL_KEY, 8)
  if readable and raw is None:
    return True
  if readable and raw in (b"0", b"1"):
    return raw == b"1"
  return last
