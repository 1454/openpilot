"""Small copies of drives, sent once each, only while parked on Wi-Fi."""
import base64
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import subprocess

import pytest
import zstandard

from openpilot.cereal import log
from openpilot.starpilot.drive_logs import google_script, sender as sender_module, trim
from openpilot.starpilot.drive_logs.sender import Refused, Sender, Stopped, recorded, run
from openpilot.starpilot.drive_logs.store import Store
from openpilot.starpilot.galaxy.drive_logs import DriveLogs, DriveLogsRejected

URL = 'https://script.google.com/macros/s/AKfycb-Test_0123456789abcdef/exec'
DRIVE = '00000030--abcdefghij'
VIN = '3GCUYDED0MG000000'
DONGLE = '0123456789abcdef'
SECOND = 1_000_000_000


def event(kind, seconds, size=None):
  message = log.Event.new_message(logMonoTime=int(seconds * SECOND), valid=True)
  value = message.init(kind) if size is None else message.init(kind, size)
  return message, value


def minute(start=100.0, *, fault_at=None, can_bytes=8):
  """A short recording with everything that must stay and everything that must go."""
  out = []
  message, init = event('initData', start)
  init.dongleId, init.gitBranch = DONGLE, 'test'
  settings = {'CoastToLead': b'1', 'GasDragCoeff': b'0.49', 'HardwareSerial': b'a1b2c3d4e5', 'GithubUsername': b'someone',
              'LastGPSPosition': b'{"latitude": 35.1}', 'ConditionalModeConfig': b'{"mode": "cem"}', 'SomePassword': b'12345678'}
  for entry, (key, value) in zip(init.init('params').init('entries', len(settings)), settings.items(), strict=True):
    entry.key, entry.value = key, value
  out.append(message.to_bytes())
  message, params = event('carParams', start)
  params.carVin, params.carFingerprint = VIN, 'CHEVROLET_SILVERADO'
  out.append(message.to_bytes())
  message, clock = event('clocks', start)
  clock.wallTimeNanos = int((1_798_500_000 + start) * SECOND)
  out.append(message.to_bytes())
  noise = random.Random(1)
  for i in range(100):
    now = start + i / 10
    message, state = event('selfdriveState', now)
    state.enabled = fault_at is None or i / 10 < fault_at
    out.append(message.to_bytes())
    message, frames = event('can', now, 1)
    frames[0].address, frames[0].dat = 0xF1, noise.randbytes(can_bytes)
    out.append(message.to_bytes())
    message, place = event('gpsLocationExternal', now)
    place.latitude, place.longitude = 35.123456, -80.654321
    out.append(message.to_bytes())
    message, model = event('modelV2', now)
    model.position.x, model.position.y = [1.0] * 33, [0.5] * 33
    model.init('laneLines', 4)[0].x = [2.0] * 33
    model.action.desiredAcceleration = -0.5
    out.append(message.to_bytes())
    message, extra = event('starpilotCarState', now)
    extra.gps.latitude, extra.gps.longitude, extra.isParked = 35.123456, -80.654321, True
    out.append(message.to_bytes())
  message = log.Event.new_message(logMonoTime=int((start + 10) * SECOND), valid=True)
  message.errorLogMessage = f'problem on {DONGLE} a1b2c3d4e5'
  out.append(message.to_bytes())
  return b''.join(out)


def write_minute(logs, number, data=None, drive=DRIVE):
  folder = logs / f'{drive}--{number}'
  folder.mkdir(parents=True)
  (folder / 'rlog.zst').write_bytes(zstandard.compress(minute(100 + 60 * number) if data is None else data))
  return folder


def opened(data):
  found = []
  for raw in trim.split_messages(zstandard.ZstdDecompressor().decompressobj().decompress(data)):
    with log.Event.from_bytes(raw) as message:
      found.append((message.which(), message.as_builder()))
  return found


class Truck:
  def __init__(self, tmp_path):
    self.logs, self.store = tmp_path / 'realdata', Store(tmp_path / 'private')
    self.logs.mkdir()
    self.is_parked = self.wifi = True
    self.sent, self.fail, self.after = [], [], None
    self.store.key()
    self.store.connect(URL)
    self.store.set_enabled(True)

  def send(self, url, key, name, data, **_):
    assert url == URL and key == self.store.key()
    if self.fail:
      raise self.fail.pop(0)
    self.sent.append((name, data))
    if self.after:
      self.after(name)
    return 'saved'

  def sender(self):
    return Sender(self.store, self.logs, parked=lambda: self.is_parked, on_wifi=lambda: self.wifi, send=self.send)

  @property
  def names(self):
    return [name for name, _ in self.sent]


@pytest.fixture
def truck(tmp_path):
  return Truck(tmp_path)


def test_copy_keeps_the_diagnosis_and_drops_what_is_private():
  copy = trim.trim(minute(fault_at=5.0))
  data, = copy.files()
  plain = zstandard.ZstdDecompressor().decompressobj().decompress(data)
  for private in (VIN, DONGLE, 'a1b2c3d4e5', 'someone', '12345678', 'LastGPSPosition'):
    assert private.encode() not in plain, private
  import struct
  for number in (35.123456, -80.654321):
    assert struct.pack('<d', number) not in plain
  messages = opened(data)
  kinds = {kind for kind, _ in messages}
  assert {'can', 'selfdriveState', 'modelV2', 'initData', 'carParams', 'starpilotCarState', 'errorLogMessage'} <= kinds and 'gpsLocationExternal' not in kinds
  settings = {e.key: bytes(e.value) for e in messages[0][1].initData.params.entries}
  assert settings == {'CoastToLead': b'1', 'GasDragCoeff': b'0.49', 'ConditionalModeConfig': b'{"mode": "cem"}'}
  model = next(m for kind, m in messages if kind == 'modelV2').modelV2
  assert len(model.position.x) == len(model.position.y) == 33 and not len(model.laneLines) and model.action.desiredAcceleration == -0.5
  assert next(m for kind, m in messages if kind == 'starpilotCarState').starpilotCarState.isParked
  assert copy.events == [{'mono': 105.0, 'second': 5.0, 'what': ['disengaged']}]
  assert 4.5 < copy.engaged_seconds < 5.1


def test_large_minute_is_cut_between_messages_and_every_part_opens_alone():
  copy = trim.trim(minute(can_bytes=3000))
  whole, = copy.files()
  limit = len(whole) // 3
  files = copy.files(limit)
  assert len(files) >= 3 and max(map(len, files)) <= limit
  frames = []
  for data in files:
    messages = opened(data)
    assert [kind for kind, _ in messages[:2]] == ['initData', 'carParams']
    frames += [bytes(m.can[0].dat) for kind, m in messages if kind == 'can']
  assert frames == [bytes(m.can[0].dat) for kind, m in opened(whole) if kind == 'can'] and len(frames) == 100


def test_file_limit_leaves_room_for_the_text_encoding():
  assert 4 * trim.MAX_FILE_BYTES / 3 < 9_000_000


def test_power_loss_keeps_what_can_be_read(tmp_path):
  folder = write_minute(tmp_path, 0)
  whole = (folder / 'rlog.zst').read_bytes()
  assert len(trim.trim(trim.read_recording(folder)).body)
  (folder / 'rlog.zst').write_bytes(whole[:-200])
  try:
    trim.trim(trim.read_recording(folder))
  except trim.Unreadable:
    pass  # nothing usable was left, and that is said instead of sending an empty file


def test_sends_each_minute_once_with_a_summary_and_leaves_recordings_alone(truck):
  for number in range(3):
    write_minute(truck.logs, number)
  before = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in truck.logs.rglob('*') if path.is_file()}
  truck.sender().once()
  assert [name.split('_', 2)[2] for name in truck.names] == [
    'drive48_seg000.rlog.zst', 'drive48_seg001.rlog.zst', 'drive48_seg002.rlog.zst', 'drive48_summary.json']
  assert json.loads(truck.sent[-1][1])['minutes'].keys() == {'0', '1', '2'}
  truck.sender().once()
  assert len(truck.sent) == 4
  assert before == {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in truck.logs.rglob('*') if path.is_file()}


def test_a_minute_still_being_recorded_waits(truck):
  folder = write_minute(truck.logs, 0)
  (folder / 'rlog.lock').touch()
  assert recorded(truck.logs) == {}
  (folder / 'rlog.lock').unlink()
  assert recorded(truck.logs) == {DRIVE: [0]}


def test_starting_the_truck_stops_at_once_and_goes_on_later(truck):
  for number in range(3):
    write_minute(truck.logs, number)

  def start_truck(name):
    truck.is_parked = False
  truck.after = start_truck
  with pytest.raises(Stopped):
    truck.sender().once()
  assert len(truck.sent) == 1
  with pytest.raises(Stopped):
    truck.sender().once()
  assert len(truck.sent) == 1
  truck.is_parked, truck.after = True, None
  truck.sender().once()
  assert len(truck.names) == len(set(truck.names)) == 4


def test_no_wifi_sends_nothing(truck):
  write_minute(truck.logs, 0)
  truck.wifi = False
  with pytest.raises(Stopped):
    truck.sender().once()
  assert truck.sent == []


def test_lost_connection_in_a_cut_minute_resumes_at_the_missing_part(truck, monkeypatch):
  write_minute(truck.logs, 0, minute(can_bytes=3000))
  original = trim.Trimmed.files
  size = len(original(trim.trim(minute(can_bytes=3000)))[0])
  monkeypatch.setattr(trim.Trimmed, 'files', lambda self: original(self, size // 2))

  def drop(name):
    if name.endswith('part1of3.rlog.zst'):
      truck.fail = [OSError('No answer from Google: it took too long')]
  truck.after = drop
  with pytest.raises(OSError):
    truck.sender().once()
  truck.after = None
  truck.sender().once()
  assert len(truck.names) == len(set(truck.names)) == 4 and truck.names[0].endswith('_part1of3.rlog.zst')


def test_damaged_minute_is_reported_and_does_not_hold_up_the_rest(truck):
  write_minute(truck.logs, 0, b'not a log')
  write_minute(truck.logs, 1)
  for _ in range(4):
    truck.sender().once()
  assert sum('_seg001' in name for name in truck.names) == 1 and not any('_seg000' in name for name in truck.names)
  page = DriveLogs(parked=lambda: True, store=truck.store, logs=truck.logs).status()
  assert page['waiting'] == 0 and page['failed'][0]['minute'] == 0 and 'Unreadable' in page['failed'][0]['error']


def test_loop_waits_after_parking_retries_slower_and_obeys_send_now(truck):
  write_minute(truck.logs, 0)
  now = [0.0]

  def turn(count):
    run(worker, sleep=lambda s: now.__setitem__(0, now[0] + s), monotonic=lambda: now[0], turns=count)
  worker = truck.sender()
  turn(30)
  assert truck.sent == []
  truck.store.send_now.touch()
  turn(1)
  assert len(truck.sent) == 2 and not truck.store.send_now.exists()
  truck.sent.clear()
  write_minute(truck.logs, 1)
  truck.fail = [Refused('5 GB'), OSError('No answer')]
  turn(200)
  assert truck.fail == [] and [n.rsplit('_', 1)[1] for n in truck.names] == ['seg001.rlog.zst', 'summary.json']
  assert truck.store.status()['state'] == 'idle'
  truck.store.set_enabled(False)
  write_minute(truck.logs, 2)
  turn(100)
  assert len(truck.sent) == 2


def test_a_weak_connection_is_tried_again_soon_while_files_get_through(truck):
  for number in range(4):
    write_minute(truck.logs, number)
  now = [0.0]
  truck.store.send_now.touch()
  worker, real, tries = truck.sender(), truck.sender().send, []

  def weak(url, key, name, data):
    tries.append(now[0])
    if len(tries) % 2:
      raise OSError('No answer')
    return real(url, key, name, data)
  worker.send = weak
  run(worker, sleep=lambda s: now.__setitem__(0, now[0] + s), monotonic=lambda: now[0], turns=16)
  assert sum('_seg' in name for name in truck.names) == 4 and now[0] <= 90  # each drop costs 10 s, not longer every time
  write_minute(truck.logs, 4)
  tries.clear()
  worker.send = lambda *_: (tries.append(now[0]), (_ for _ in ()).throw(OSError('No answer')))
  run(worker, sleep=lambda s: now.__setitem__(0, now[0] + s), monotonic=lambda: now[0], turns=800)
  gaps = [b - a for a, b in zip(tries, tries[1:], strict=False)]
  assert gaps[0] <= 15 and gaps == sorted(gaps) and gaps[-1] >= 600


def test_error_text_never_holds_the_address(monkeypatch):
  import requests

  def lost(url, **_):
    raise requests.ConnectionError(f'cannot reach {url}')
  monkeypatch.setattr(requests, 'post', lost)
  with pytest.raises(OSError, match=r'^No answer from Google: the connection dropped$') as caught:
    sender_module.post(URL, 'k', 'n', b'd')
  assert caught.value.__suppress_context__


def test_secrets_stay_private_and_disconnect_forgets_them(truck):
  assert truck.store.key_file.stat().st_mode & 0o777 == truck.store.url_file.stat().st_mode & 0o777 == 0o600
  assert truck.store.root.stat().st_mode & 0o077 == 0
  page = DriveLogs(parked=lambda: True, store=truck.store, logs=truck.logs, send=truck.send)
  shown = json.dumps(page.status())
  assert truck.store.key() not in shown and 'script.google.com' not in shown
  page.disconnect()
  assert not truck.store.enabled() and not truck.store.url_file.exists() and not truck.store.key_file.exists()


def test_connecting_checks_the_script_first_then_turns_on(truck):
  truck.store.disconnect()
  page = DriveLogs(parked=lambda: False, store=truck.store, logs=truck.logs, send=truck.send)
  assert page.status()['state'] == 'not_connected'
  for wrong in ('', None, 'http://script.google.com/macros/s/AKfycb-Test_0123456789abcdef/exec', 'https://example.com/exec', URL.replace('/exec', '/dev')):
    with pytest.raises(DriveLogsRejected):
      page.connect(wrong)
  truck.fail = [Refused('This script belongs to another connection.')]
  truck.store.key()
  with pytest.raises(DriveLogsRejected, match='another connection'):
    page.connect(URL)
  assert not truck.store.connected() and not truck.store.enabled()
  assert page.connect(f' {URL}\n')['state'] == 'driving'
  assert truck.names == ['connection_test.json'] and truck.store.enabled()


@pytest.mark.skipif(shutil.which('node') is None, reason='needs node')
def test_google_script_takes_only_this_commas_files_once(tmp_path):
  secret = 's' * 43
  source = tmp_path / 'Code.gs'
  source.write_text(google_script.code(secret))
  process = subprocess.Popen(['node', str(Path(__file__).with_name('apps_script.js')), str(source)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

  def ask(**request):
    process.stdin.write(json.dumps(request) + '\n')
    process.stdin.flush()
    return json.loads(process.stdout.readline())

  def post(name, data, key=secret, md5=None):
    return ask(op='post', body=json.dumps({'key': key, 'name': name, 'md5': md5 or hashlib.md5(data).hexdigest(), 'data': base64.b64encode(data).decode()}))
  try:
    data = os.urandom(5000)
    name = '2026-12-28_1619_drive48_seg003_part1of2.rlog.zst'
    assert post(name, data) == {'ok': True, 'result': 'saved'} and post(name, data)['result'] == 'already there'
    assert 'another connection' in post(name, data, key='x' * 43)['error']
    assert 'damaged' in post(name, data, md5='0' * 32)['error']
    for wrong in ('../x.rlog.zst', "a' or name != '", 'notes.txt', '2026_seg1.rlog.zst'):
      assert 'not accepted' in post(wrong, data)['error']
    assert post('2026-12-28_1619_drive48_summary.json', b'{}')['ok'] and post('2026-12-28_1619_drive48_summary.json', b'{"a":1}')['ok']
    state = ask(op='state')
    assert [f['name'] for f in state['files']] == ['comma-logs', name, '2026-12-28_1619_drive48_summary.json']
    assert post('2026-12-28_1619_drive48_seg004.rlog.zst', b'x' * 9_100_000)['error'] == 'File too large'
    ask(op='total', value=5_000_000_000)  # the counter is recounted, so deleting files in Drive is enough
    assert post('2026-12-28_1619_drive48_seg005.rlog.zst', data)['ok'] and int(ask(op='state')['props']['total']) < 20_000
    ask(op='trash', name='comma-logs')
    assert post(name, data)['result'] == 'saved'
  finally:
    process.kill()
  manifest = json.loads(google_script.MANIFEST)
  assert manifest['oauthScopes'] == ['https://www.googleapis.com/auth/drive.file']


def test_says_which_part_of_the_network_failed_without_the_address():
  import socket
  import requests
  lookup = requests.ConnectionError(OSError('pool https://secret', socket.gaierror(-2, 'unknown')))
  assert sender_module.network_problem(lookup) == 'the address lookup failed'
  assert sender_module.network_problem(requests.ConnectTimeout('https://secret')) == "couldn't connect"
  assert sender_module.network_problem(requests.ReadTimeout('https://secret')) == 'it took too long'
  assert sender_module.network_problem(requests.ConnectionError('https://secret')) == 'the connection dropped'
