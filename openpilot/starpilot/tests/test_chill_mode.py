"""The fork's Chill switch picks the mode without Safe Mode and never flips it while cruise is engaged."""

from pathlib import Path
from types import SimpleNamespace as NS
import tempfile
import unittest

from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.starpilot.chill_mode import CHILL_KEY, read_chill


class SavedParams:
  def __init__(self, directory):
    self.directory = Path(directory)

  def get_param_path(self, key=""):
    return str(self.directory / key)

  def save(self, key, raw):
    path = self.directory / key
    if raw is None:
      path.unlink(missing_ok=True)
    else:
      path.write_bytes(raw)


class TestChillMode(unittest.TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.params = SavedParams(directory.name)
    self.drive = NS(params=self.params, enabled=False, chill_mode=True, requested_experimental_mode=False,
                    CP=NS(openpilotLongitudinalControl=True, passive=False, dashcamOnly=False, notCar=False))

  def mode(self):
    SelfdriveD.refresh_saved_driving_mode(self.drive, 1_000_000_000)
    return self.drive.requested_experimental_mode

  def test_missing_value_is_chill_and_off_is_upstream_behavior(self):
    self.assertFalse(self.mode())
    self.params.save(CHILL_KEY, b"0")
    self.assertTrue(self.mode())
    self.params.save(CHILL_KEY, b"1")
    self.assertFalse(self.mode())

  def test_change_while_engaged_waits_for_disengagement(self):
    for start, saved in ((True, b"0"), (False, b"1")):
      with self.subTest(start=start):
        self.params.save(CHILL_KEY, b"1" if start else b"0")
        self.drive.enabled = False
        before = self.mode()
        self.drive.enabled = True
        self.params.save(CHILL_KEY, saved)
        self.assertEqual(self.mode(), before)
        self.drive.enabled = False
        self.assertNotEqual(self.mode(), before)

  def test_invalid_value_keeps_the_last_choice(self):
    for last in (True, False):
      self.params.save(CHILL_KEY, b"bad")
      self.assertEqual(read_chill(self.params, last), last)

  def test_safe_mode_still_forces_chill(self):
    self.params.save(CHILL_KEY, b"0")
    self.params.save("SafeMode", b"1")
    self.assertFalse(self.mode())


if __name__ == "__main__":
  unittest.main()
