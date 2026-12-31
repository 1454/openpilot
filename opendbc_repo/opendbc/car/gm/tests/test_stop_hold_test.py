import unittest
from unittest.mock import patch

from opendbc.can import CANPacker
from opendbc.car import Bus, structs
from opendbc.car.gm.interface import CarInterface
from opendbc.car.gm.stop_hold_test import HOLD_BRAKE, MAX_HOLD_NS, ROLL_BRAKE, WAIT_AGAIN_NS, StopHoldTest
from opendbc.car.gm.tests.test_ordinary_camera import params
from opendbc.car.gm.values import CAR, DBC, AccState, CruiseButtons

LongState = structs.CarControl.Actuators.LongControlState
FRAME = 40_000_000
NORMAL = (True, 0xD)


class TestStopHoldRules(unittest.TestCase):
  def setUp(self):
    self.hold, self.now = StopHoldTest(), 1_000_000_000
    self.out = None

  def step(self, seconds=.04, *, enabled=True, full_stop=True, standstill=True, locked=False, resume=False, gas=False, brake=False,
           fault=False, pitch=0., gas_command=500., brake_command=25):
    long_active = not (gas or brake)
    for _ in range(max(1, round(seconds / .04))):
      self.now += FRAME
      stop = full_stop and standstill and long_active
      self.hold.update(enabled, long_active=long_active, full_stop=stop, standstill=standstill, locked=locked, resume=resume, gas=gas,
                       brake=brake, fault=fault, pitch=pitch, now_ns=self.now)
      self.out = self.hold.commands(gas_command, brake_command if long_active else 0, stop, inactive_gas=-500., standstill=standstill, locked=locked)
    return self.out

  def test_off_changes_nothing(self):
    for full_stop in (True, False):
      self.assertEqual(self.step(1, enabled=False, full_stop=full_stop), (500., 25, full_stop, full_stop))
    self.assertFalse(self.hold.active or self.hold.waiting)

  def test_each_stop_takes_the_next_turn(self):
    seen = []
    for _ in range(4):
      seen.append(self.step(1)[2:])
      self.step(resume=True)
      self.step(1, full_stop=False, standstill=False)
    self.assertEqual(seen, [(True, False), (False, True), (False, False), (True, False)])

  def test_waits_for_the_driver_when_the_plan_wants_to_go(self):
    self.step(1)
    self.assertEqual(self.step(10, full_stop=False)[:2], (-500., HOLD_BRAKE))
    self.assertTrue(self.hold.waiting)
    self.step(resume=True, full_stop=False)
    self.assertEqual(self.step(full_stop=False), (500., 25, False, False))

  def test_gas_tap_releases_and_does_not_start_a_new_wait(self):
    self.step(1)
    self.step(.2, gas=True)
    self.step(1)
    self.assertFalse(self.hold.waiting)
    self.assertEqual(self.step(full_stop=False), (500., 25, False, False))
    self.step(WAIT_AGAIN_NS / 1e9)
    self.assertTrue(self.hold.waiting)

  def test_gas_tap_after_a_normal_stop_is_not_held(self):
    self.step(5, enabled=False, locked=True)
    self.step(.2, locked=True, gas=True)
    self.assertEqual(self.step(5), (500., 25, True, True))
    self.assertFalse(self.hold.active)

  def test_gas_while_rolling_does_not_open_the_next_stop(self):
    self.step(.2, standstill=False, gas=True)
    self.step()
    self.assertTrue(self.hold.waiting)

  def test_roll_puts_the_normal_stop_back_with_more_brake(self):
    self.step(1)
    self.assertEqual(self.step(standstill=False), (-500., ROLL_BRAKE, False, False))
    self.assertEqual(self.step(1), (-500., ROLL_BRAKE, True, True))
    self.assertEqual(self.step(locked=True), (500., 25, True, True))
    self.assertFalse(self.hold.waiting)

  def test_long_stop_goes_back_to_normal(self):
    self.step(MAX_HOLD_NS / 1e9 - 1)
    self.assertFalse(self.hold.normal)
    self.assertEqual(self.step(2)[2:], (True, True))
    self.assertTrue(self.hold.waiting)

  def test_switch_off_while_stopped_goes_back_to_normal(self):
    self.step(1)
    self.assertEqual(self.step(enabled=False)[2:], (True, True))
    self.assertTrue(self.hold.waiting)

  def test_truck_lock_goes_back_to_normal(self):
    self.step()
    self.assertEqual(self.step(locked=True), (500., 25, True, True))
    self.assertFalse(self.hold.waiting)

  def test_steep_or_unknown_slope_keeps_the_normal_stop(self):
    for pitch in (.08, -.08, None):
      self.assertEqual(self.step(1, pitch=pitch), (500., 25, True, True))

  def test_brake_ends_it_and_a_fault_ends_it_for_the_drive(self):
    self.step(1)
    self.assertEqual(self.step(brake=True), (500., 0, False, False))
    self.assertFalse(self.hold.active)
    self.step(standstill=False)
    self.step(1)
    self.assertTrue(self.hold.active)
    self.step(fault=True)
    self.assertEqual(self.step(5), (500., 25, True, True))


class TestStopHoldController(unittest.TestCase):
  def drive(self, on, script, identity=CAR.CHEVROLET_SILVERADO):
    """script(tick, ci) -> dict(speed, acc, button, gas, state); returns what went to the truck each 40 ms."""
    from opendbc.car.gm.tests.test_cc_gateway_stock import pt_frames
    from openpilot.starpilot.controller_extensions import configure_controller
    ci, packer = CarInterface(params(identity, alpha=True)), CANPacker(DBC[identity][Bus.pt])
    sent = []

    def read(_, key, limit):
      return ({'OpenpilotEnabledToggle': b'1', 'StopHoldTest': b'1' if on else b'0'}.get(key), True)
    with patch('openpilot.starpilot.car.gm.tune_preferences.read_saved', side_effect=read):
      configure_controller(ci, object())
      for tick in range(400):
        now = 1_000_000_000 + tick * 10_000_000
        now_do = {'speed': 0, 'acc': AccState.ACTIVE, 'button': CruiseButtons.UNPRESS, 'gas': False, 'state': LongState.stopping} | script(tick, ci)
        frames = [f for f in pt_frames(packer, gas=now_do['gas'], counter=tick % 4, acc_cruise=now_do['acc'])
                  if f[0] not in (0xC9, 0x348, 0x34A, 0x1F5, 0x1E1)]
        speed = now_do['speed']
        frames += [packer.make_can_msg('EBCMWheelSpdFront', 0, {'FLWheelSpd': speed, 'FRWheelSpd': speed}),
                   packer.make_can_msg('EBCMWheelSpdRear', 0, {'RLWheelSpd': speed, 'RRWheelSpd': speed, 'RLWheelDir': 1, 'RRWheelDir': 1}),
                   packer.make_can_msg('ECMPRDNL2', 0, {'PRNDL2': 4}),
                   packer.make_can_msg('ASCMSteeringButton', 0, {'ACCButtons': now_do['button'], 'RollingCounter': tick % 4}),
                   packer.make_can_msg('EBCMBrakePedalPosition', 0, {}), packer.make_can_msg('ECMEngineStatus', 0, {'CruiseMainOn': 1}),
                   packer.make_can_msg('ASCMLKASteeringCmd', 2, {'RollingCounter': tick % 4}), packer.make_can_msg('AEBCmd', 2, {}),
                   packer.make_can_msg('ASCMActiveCruiseControlStatus', 2, {'ACCCruiseState': 2, 'ACCSpeedSetpoint': 80})]
        out = ci.update([(now, frames)])
        cc = structs.CarControl(enabled=True, longActive=not now_do['gas'])
        cc.orientationNED = [0., 0., 0.]
        cc.actuators.accel = -.3 if now_do['state'] == LongState.stopping else .8
        cc.actuators.longControlState = now_do['state']
        ci.CC.frame = tick
        _, messages = ci.apply(cc.as_reader(), now)
        found = {m[0]: bytes(m[1]) for m in messages if m[0] in (0x2CB, 0x315)}
        if found:
          sent.append((tick, bool(found[0x2CB][1] & 0x20), found[0x315][0] >> 4, ci.CC.apply_gas, ci.CC.apply_brake, out.cruiseState.standstill))
    return sent

  def test_messages_on_the_bus_for_each_turn(self):
    def script(tick, ci):
      stop = tick // 100
      return {'speed': 30 if tick % 100 >= 90 else 0, 'button': CruiseButtons.RES_ACCEL if 80 <= tick % 100 < 90 else CruiseButtons.UNPRESS,
              'state': LongState.stopping if tick % 100 < 80 else LongState.pid, 'acc': AccState.ACTIVE, 'stop': stop}
    sent = self.drive(True, script)
    for turn, expected in enumerate(((True, 0xA), (False, 0xD), (False, 0xA))):
      rows = [row for row in sent if turn * 100 + 8 <= row[0] < turn * 100 + 80]
      self.assertEqual({row[1:4] for row in rows}, {(*expected, -500.)})
      self.assertEqual({row[4:] for row in rows}, {(HOLD_BRAKE, True)})

  def test_off_and_other_trucks_send_the_normal_stop(self):
    for on, identity in ((False, CAR.CHEVROLET_SILVERADO), (True, CAR.CHEVROLET_EQUINOX)):
      sent = [row for row in self.drive(on, lambda tick, ci: {}, identity) if row[0] >= 8]
      self.assertEqual({row[1:3] for row in sent}, {NORMAL})
      self.assertEqual({row[5] for row in sent}, {False})

  def test_a_short_resume_press_is_not_missed(self):
    def script(tick, ci):
      go = tick >= 101
      return {'button': CruiseButtons.RES_ACCEL if tick == 101 else CruiseButtons.UNPRESS, 'state': LongState.pid if go else LongState.stopping}
    sent = self.drive(True, script)
    self.assertTrue(all(row[5] and row[3] == -500. for row in sent if 8 <= row[0] <= 100))
    self.assertTrue(all(not row[5] and row[3] > 0. and row[4] == 0 for row in sent if row[0] > 108))

  def test_truck_lock_is_reported_and_normal_messages_return(self):
    sent = self.drive(True, lambda tick, ci: {'acc': AccState.STANDSTILL if tick >= 40 else AccState.ACTIVE})
    self.assertEqual({row[1:3] for row in sent if row[0] >= 44}, {NORMAL})
    self.assertEqual({row[5] for row in sent if row[0] >= 8}, {True})


if __name__ == '__main__':
  unittest.main()
