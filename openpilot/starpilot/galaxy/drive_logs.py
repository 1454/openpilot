"""Galaxy's Drive Logs page: connect the owner's Google Drive, switch sending on or off, and see how it goes.

The HTTP server checks the sign-in before calling this. The web address and the secret are write-only here:
the secret appears only inside the script text, which is sent when the owner copies it.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

from openpilot.starpilot.drive_logs import google_script, sender
from openpilot.starpilot.drive_logs.store import WEB_APP, Store

STALE_SECONDS = 600


class DriveLogsRejected(RuntimeError):
  pass


class DriveLogs:
  def __init__(self, *, parked: Callable[[], bool], store: Store | None = None, logs: Path | None = None,
               send: Callable[..., str] = sender.post, clock: Callable[[], float] = time.time):  # noqa: TID251
    self.parked, self.send, self.clock = parked, send, clock
    self.store = store or Store.default()
    if logs is None:
      from openpilot.common.hardware.hw import Paths
      logs = Path(Paths.log_root())
    self.logs = logs

  def status(self) -> dict:
    progress, last = self.store.progress(), self.store.status()
    enabled, connected, parked = self.store.enabled(), self.store.connected(), self.parked()
    left = sender.waiting(sender.recorded(self.logs), progress)
    fresh = self.clock() - float(last.get('at') or 0) < STALE_SECONDS
    if not connected:
      state = 'not_connected'
    elif not enabled:
      state = 'off'
    elif not parked:
      state = 'driving'
    elif fresh and last.get('state') in ('reading', 'sending', 'no_wifi', 'retrying'):
      state = last['state']
    else:
      state = 'waiting' if left else 'idle'
    return {
      'schemaVersion': 1, 'connected': connected, 'enabled': enabled, 'parked': parked, 'state': state,
      'current': str(last.get('current') or '') if state in ('reading', 'sending') else '',
      'waiting': left, 'filesSent': progress['files'], 'bytesSent': progress['bytes'], 'lastSent': progress['lastSent'],
      'lastError': str(last.get('error') or ''), 'failed': sender.failed(progress), 'folder': google_script.FOLDER,
      'sendRequested': self.store.send_now.exists(),
    }

  def script(self) -> dict:
    return {'code': google_script.code(self.store.key()), 'manifest': google_script.MANIFEST}

  def connect(self, url: object) -> dict:
    address = url.strip() if isinstance(url, str) else ''
    if not WEB_APP.fullmatch(address):
      raise DriveLogsRejected('That isn’t the web app address. It starts with https://script.google.com/macros/s/ and ends in /exec.')
    data = json.dumps({'connected': time.strftime('%Y-%m-%d %H:%M:%S')}).encode()
    try:
      self.send(address, self.store.key(), 'connection_test.json', data, timeout=45)
    except (OSError, sender.Refused) as error:
      raise DriveLogsRejected(f'Not connected. {error}') from error
    self.store.connect(address)
    self.store.set_enabled(True)
    return self.status()

  def enable(self, value: object) -> dict:
    if type(value) is not bool:
      raise DriveLogsRejected('Invalid setting')
    if value and not self.store.connected():
      raise DriveLogsRejected('Connect your Google Drive first')
    self.store.set_enabled(value)
    return self.status()

  def request_send(self) -> dict:
    if not self.store.enabled() or not self.store.connected():
      raise DriveLogsRejected('Connect your Google Drive and turn sending on first')
    self.store.send_now.touch(mode=0o600)
    return self.status()

  def disconnect(self) -> dict:
    self.store.disconnect()
    return self.status()
