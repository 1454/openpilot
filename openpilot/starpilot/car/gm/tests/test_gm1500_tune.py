"""GM1500 Silverado camera tune stays behind Gm1500Tune."""

from opendbc.car.gm.ordinary import gm1500_demands


def test_stopped_coast_does_not_command_friction():
  gas, brake = gm1500_demands(0.0, 0.0, False, 0)
  assert brake == 0
  assert gas == 0


def test_stopping_requests_brake_torque():
  gas, brake = gm1500_demands(-0.5, 0.2, True, 0)
  assert gas == -540
  assert brake > 0


def test_moving_positive_accel_sends_gas():
  gas, brake = gm1500_demands(0.5, 15.0, False, 0)
  assert gas > 0
  assert brake == 0


def test_single_brake_count_stays_off_until_braking_starts():
  gas, first = gm1500_demands(-0.15, 10.0, False, 0)
  assert first == 0
  assert gas != -540
  _, held = gm1500_demands(-0.15, 10.0, False, 1)
  assert held == 1
