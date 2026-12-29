"""Drive Logs over Galaxy's HTTP server: signed in only, and the secret only where it is copied."""
import json
from pathlib import Path
import tempfile

from openpilot.starpilot.drive_logs.sender import Refused
from openpilot.starpilot.drive_logs.store import Store
from openpilot.starpilot.galaxy.drive_logs import DriveLogs
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests import settings_http_fixture as fixture

URL = 'https://script.google.com/macros/s/AKfycb-Test_0123456789abcdef/exec'


class DriveLogsHttpTests(fixture.SettingsHttpFixture):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.store, self.sent, self.problem = Store(Path(folder.name) / 'private'), [], None
    owner = DriveLogs(parked=lambda: True, store=self.store, logs=Path(folder.name) / 'realdata', send=self.send)
    fixture.make_server = lambda **options: make_server(drive_logs=owner, **options)
    self.addCleanup(setattr, fixture, 'make_server', make_server)
    super().setUp()

  def send(self, url, key, name, data, **_):
    if self.problem:
      raise self.problem
    self.sent.append((url, key, name))
    return 'saved'

  def test_nothing_without_signing_in(self):
    self.assertEqual(self.request('/api/drive-logs')[0], 401)
    for action, payload in (('script', {}), ('connect', {'url': URL}), ('enable', {'enabled': True}), ('send', {}), ('disconnect', {})):
      self.assertEqual(self.request(f'/api/drive-logs/{action}', payload=payload)[0], 401)
    self.assertFalse(self.store.root.exists())

  def test_connect_send_and_disconnect(self):
    cookie = self.login()

    def post(action, payload, **options):
      return self.request(f'/api/drive-logs/{action}', payload=payload, cookie=cookie, **options)
    status, first, _ = self.request('/api/drive-logs', cookie=cookie)
    self.assertEqual((status, first['state'], first['enabled']), (200, 'not_connected', False))
    self.assertEqual(post('enable', {'enabled': True})[0], 409)
    self.assertEqual(post('send', {})[0], 409)
    _, texts, _ = post('script', {})
    secret = self.store.key()
    self.assertIn(secret, texts['code'])
    self.assertIn('drive.file', texts['manifest'])
    self.problem = Refused('The script refused the file')
    status, answer, _ = post('connect', {'url': URL})
    self.assertEqual((status, answer), (409, {'error': 'Not connected. The script refused the file'}))
    self.problem = None
    status, answer, _ = post('connect', {'url': URL})
    self.assertEqual((status, answer['connected'], answer['enabled'], answer['state']), (200, True, True, 'idle'))
    self.assertEqual(self.sent, [(URL, secret, 'connection_test.json')])
    self.assertTrue(secret not in json.dumps(answer) and URL not in json.dumps(answer))
    self.assertTrue(post('send', {})[1]['sendRequested'])
    self.assertFalse(post('enable', {'enabled': False})[1]['enabled'])
    self.assertFalse(post('disconnect', {})[1]['connected'])
    for action, payload in (('connect', {}), ('enable', {'enabled': True, 'x': 1}), ('other', {}), ('send', {'now': True})):
      self.assertIn(post(action, payload)[0], (400, 405))
    self.assertEqual(post('script', {}, origin='https://example.com')[0], 403)
