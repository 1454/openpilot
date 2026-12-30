"""GM1500 Silverado camera tune stays behind Gm1500Tune."""

from opendbc.car.gm.ordinary import gm1500_demands
from opendbc.car.structs import CarParams

from openpilot.starpilot.car.gm.gm1500_long import apply_gm1500_long

STOP_ACCEL = -0.37
LONG_DELAY = 0.5
KI_BP = [2.0, 5.0]
KI_V = [0.2, 0.02]
TUNE = (STOP_ACCEL, LONG_DELAY, KI_BP, KI_V)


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


class _Pid:
  def __init__(self):
    self._k_i = None


class _Long:
  def __init__(self, cp):
    self.CP = cp
    self.extension = None
    self.pid = _Pid()


class _Owner:
  def __init__(self, cp):
    self.CP = cp


def _host(tune):
  built = CarParams.new_message()
  built.stopAccel = -2.0
  built.longitudinalActuatorDelay = 0.3
  built.longitudinalTuning.kiBP = [1.0, 2.0]
  built.longitudinalTuning.kiV = [0.1, 0.2]
  holder = CarParams.from_bytes(built.to_bytes())
  reader = holder.__enter__()
  loc = _Long(reader)
  ci = _Owner(reader)
  ci.CS = _Owner(reader)
  ci.CC = _Owner(reader)
  host = _Owner(reader)
  host.LoC = loc
  host.CI = ci
  host._gm1500_tune = tune
  host._reader_holder = holder
  return host, reader


def test_off_toggle_does_not_write_the_car_params_reader():
  host, reader = _host(False)
  apply_gm1500_long(host, TUNE)
  apply_gm1500_long(host, TUNE)
  assert host._gm1500_long_applied is False
  assert reader.stopAccel == -2.0
  assert host.LoC.CP is reader
  assert host.CI.CC.CP is reader


def test_on_toggle_copies_car_params_before_writing():
  host, reader = _host(True)
  apply_gm1500_long(host, TUNE)
  assert abs(host.CP.stopAccel - STOP_ACCEL) < 1e-5
  assert abs(host.CP.longitudinalActuatorDelay - LONG_DELAY) < 1e-5
  assert list(host.CP.longitudinalTuning.kiBP) == KI_BP
  assert [round(value, 5) for value in host.CP.longitudinalTuning.kiV] == KI_V
  assert host.LoC.CP is host.CP
  assert host.CI.CP is host.CP
  assert host.CI.CS.CP is host.CP
  assert host.CI.CC.CP is host.CP
  assert host.LoC.CP is not reader
  assert list(host.LoC.pid._k_i[0]) == KI_BP
  host._gm1500_tune = False
  apply_gm1500_long(host, TUNE)
  assert abs(host.CP.stopAccel - (-2.0)) < 1e-5
  assert list(host.CP.longitudinalTuning.kiBP) == [1.0, 2.0]


def test_single_brake_count_stays_off_until_braking_starts():
  gas, first = gm1500_demands(-0.15, 10.0, False, 0)
  assert first == 0
  assert gas != -540
  _, held = gm1500_demands(-0.15, 10.0, False, 1)
  assert held == 1
