"""Sends a small copy of each drive to the owner's own Google Drive while the truck is parked on Wi-Fi.

The manager runs this only while parked and switched on, and stops it when the truck starts. It never changes or
deletes a recording. What was sent is written down after every file, so a stop or a lost connection carries on from there.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from openpilot.starpilot.drive_logs import trim
from openpilot.starpilot.drive_logs.store import Store

VERSION = 1
SEGMENT = re.compile(r'([0-9a-f]{8}--[0-9a-z]{10})--(\d{1,5})')
PARKED_SECONDS = 180   # the truck's own Wi-Fi is gone by then
IDLE_SECONDS = 60
RETRY_SECONDS = 10     # after a dropped connection; doubles until a file gets through
MAX_WAIT_SECONDS = 1800
TRIES = 3              # for a recording that can't be read


class Stopped(Exception):
  """The truck started, the switch went off or the Wi-Fi is gone."""


class Refused(RuntimeError):
  """Google or the script answered, but not with yes. The text is shown in Galaxy."""


def network_problem(error: BaseException) -> str:
  """What failed, in words that hold no address: the error's own text does."""
  names, seen = set(), error
  while isinstance(seen, BaseException) and len(names) < 10:
    names.add(type(seen).__name__)
    inner = getattr(seen, 'reason', None) or next((part for part in seen.args if isinstance(part, BaseException)), None)
    seen = inner if isinstance(inner, BaseException) else seen.__cause__
  if names & {'NameResolutionError', 'gaierror'}:
    return 'the address lookup failed'
  if names & {'ConnectTimeout', 'ConnectTimeoutError', 'NewConnectionError'}:
    return "couldn't connect"
  if 'ReadTimeout' in names:
    return 'it took too long'
  return 'the connection dropped'


def post(url: str, key: str, name: str, data: bytes, *, timeout: float = 180) -> str:
  import requests
  body = json.dumps({'key': key, 'name': name, 'md5': hashlib.md5(data, usedforsecurity=False).hexdigest(),
                     'data': base64.b64encode(data).decode()})
  try:
    reply = requests.post(url, data=body, headers={'Content-Type': 'application/json'}, timeout=(15, timeout))
  except requests.RequestException as error:
    raise OSError(f'No answer from Google: {network_problem(error)}') from None
  try:
    answer = reply.json()
  except ValueError:
    answer = None
  if not isinstance(answer, dict):
    raise Refused(f'Google answered {reply.status_code} without a result. Check that the script is deployed for "Anyone".')
  if answer.get('ok') is not True:
    raise Refused(str(answer.get('error') or 'The script refused the file')[:200])
  return str(answer.get('result', ''))


def recorded(root: Path) -> dict[str, list[int]]:
  """Finished minutes on the comma, by drive."""
  drives: dict[str, list[int]] = {}
  try:
    names = os.listdir(root)
  except OSError:
    return drives
  for name in names:
    match = SEGMENT.fullmatch(name)
    if match is None:
      continue
    try:
      inside = os.listdir(root / name)
    except OSError:
      continue
    if ('rlog.zst' in inside or 'rlog' in inside) and not any(item.endswith('.lock') for item in inside):
      drives.setdefault(match[1], []).append(int(match[2]))
  return {drive: sorted(numbers) for drive, numbers in sorted(drives.items(), reverse=True)}  # the drive number counts up


def waiting(drives: dict[str, list[int]], progress: dict) -> int:
  entries = [progress['drives'].get(drive, {}).get('segments', {}).get(str(number), {}) for drive, numbers in drives.items() for number in numbers]
  return sum(1 for entry in entries if not entry.get('done') and entry.get('tries', 0) < TRIES)


def failed(progress: dict) -> list[dict]:
  found = [{'drive': value.get('name') or drive, 'minute': int(number), 'error': entry['error']}
           for drive, value in progress['drives'].items() for number, entry in value['segments'].items() if entry.get('error')]
  return found[:20]


def drive_name(drive: str, started: float | None) -> str:
  when = time.strftime('%Y-%m-%d_%H%M', time.localtime(started)) if started else 'time-unknown'
  return f'{when}_drive{int(drive[:8], 16)}'


class Sender:
  def __init__(self, store: Store, logs: Path, *, parked: Callable[[], bool], on_wifi: Callable[[], bool],
               send: Callable[[str, str, str, bytes], str] = post, clock: Callable[[], float] = time.time):  # noqa: TID251
    self.store, self.logs, self.parked, self.on_wifi, self.send, self.clock = store, logs, parked, on_wifi, send, clock
    self.progress = store.progress()
    self.sending = ''

  def check(self) -> None:
    if not self.parked() or not self.store.enabled():
      raise Stopped

  def report(self, state: str, error: str = '') -> None:
    drives = recorded(self.logs)
    self.store.save_status({'state': state, 'at': self.clock(), 'current': self.sending, 'waiting': waiting(drives, self.progress),
                            'error': error})

  def upload(self, name: str, data: bytes) -> None:
    self.check()
    if not self.on_wifi():
      raise Stopped
    self.sending = name
    self.report('sending')
    self.send(self.store.url(), self.store.key(), name, data)
    self.progress['files'] += 1
    self.progress['bytes'] += len(data)
    self.progress['lastSent'] = self.clock()

  def segment(self, drive: str, number: int) -> bool:
    record = self.progress['drives'].setdefault(drive, {'segments': {}})
    entry = record['segments'].setdefault(str(number), {})
    if entry.get('done') or entry.get('tries', 0) >= TRIES:
      return False
    # The engaged state runs on from the minute before, when that was the last one read.
    carry = dict(record.get('carry', {})) if record.get('last') == number - 1 else {}
    try:
      self.sending = f'{record.get("name") or "New drive"}, minute {number}'
      self.report('reading')
      copy = trim.trim(trim.read_recording(self.logs / f'{drive}--{number}', self.check), carry, self.check)
      files = copy.files()
    except FileNotFoundError:
      record['segments'].pop(str(number), None)  # openpilot made room and deleted it
      return False
    except (Stopped, MemoryError):
      raise
    except Exception as error:
      entry['tries'] = entry.get('tries', 0) + 1
      entry['error'] = f'{type(error).__name__}: {error}'[:160]
      self.store.save_progress(self.progress)
      return False
    started = copy.clock + copy.start if copy.clock is not None and copy.start is not None else None
    if not record.get('name'):
      record['name'] = drive_name(drive, started - 60 * number if started else None)
    base = f'{record["name"]}_seg{number:03d}'
    names = [f'{base}.rlog.zst'] if len(files) == 1 else [f'{base}_part{i}of{len(files)}.rlog.zst' for i in range(1, len(files) + 1)]
    sent = entry.setdefault('sent', [])
    for name, data in zip(names, files, strict=True):
      if name not in sent:
        self.upload(name, data)
        sent.append(name)
        self.store.save_progress(self.progress)
    summary = {'started': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(started)) if started else None,
               'seconds': round(copy.seconds, 1), 'engagedSeconds': round(copy.engaged_seconds, 1), 'files': sent,
               'megabytes': round(sum(map(len, files)) / 1e6, 2),
               'cruiseEvents': [{'second': e['second'], 'what': e['what']} for e in copy.events]}
    entry.clear()
    entry.update(done=True, sent=sent, summary=summary)
    carry.pop('names', None)
    carry.pop('since', None)
    record.update(carry=carry, last=number, summaryDue=True)
    self.store.save_progress(self.progress)
    return True

  def summary(self, drive: str) -> None:
    record = self.progress['drives'].get(drive, {})
    if not record.get('summaryDue'):
      return
    minutes = {number: entry.get('summary') or {'error': entry.get('error', 'not sent')} for number, entry in
               sorted(record['segments'].items(), key=lambda item: int(item[0]))}
    data = json.dumps({'version': VERSION, 'drive': record['name'], 'minutes': minutes}, indent=1).encode()
    self.upload(f'{record["name"]}_summary.json', data)
    record['summaryDue'] = False
    self.store.save_progress(self.progress)

  def once(self) -> None:
    """Newest drive first, each drive from its first minute."""
    drives = recorded(self.logs)
    if drives:
      for gone in [drive for drive in self.progress['drives'] if drive not in drives]:
        self.summary(gone)  # openpilot deleted the drive before its summary went out
        self.progress['drives'].pop(gone)
    for drive, numbers in drives.items():
      for number in numbers:
        self.check()
        self.segment(drive, number)
      self.summary(drive)
    self.sending = ''
    self.store.save_progress(self.progress)


def main() -> None:
  from openpilot.cereal import log
  from openpilot.common.hardware import HARDWARE
  from openpilot.common.hardware.hw import Paths
  from openpilot.common.params import Params
  os.nice(19)
  store, params = Store.default(), Params()

  def on_wifi() -> bool:
    kind = HARDWARE.get_network_type()
    return kind in (log.DeviceState.NetworkType.wifi, log.DeviceState.NetworkType.ethernet) and not HARDWARE.get_network_metered(kind)

  sender = Sender(store, Path(Paths.log_root()), parked=lambda: params.get_bool('IsOffroad'), on_wifi=on_wifi)
  run(sender, sleep=time.sleep, monotonic=time.monotonic)


def run(sender: Sender, *, sleep: Callable[[float], None], monotonic: Callable[[], float], turns: int | None = None) -> None:
  store, since, wait, retry = sender.store, monotonic(), IDLE_SECONDS, RETRY_SECONDS
  due = since + PARKED_SECONDS
  while turns is None or turns > 0:
    turns = None if turns is None else turns - 1
    now_wanted = store.send_now.exists()
    if store.enabled() and store.connected() and sender.parked() and (now_wanted or monotonic() >= due):
      error, sent = '', sender.progress['files']
      try:
        if not sender.on_wifi():
          state = 'no_wifi'
        else:
          store.send_now.unlink(missing_ok=True)
          sender.once()
          state, wait, retry = 'idle', IDLE_SECONDS, RETRY_SECONDS
      except Stopped:
        state, wait = 'paused', IDLE_SECONDS
      except (OSError, Refused) as problem:
        if isinstance(problem, Refused):
          retry = max(retry, IDLE_SECONDS)
        elif sender.progress['files'] > sent:
          retry = RETRY_SECONDS
        state, error, wait, retry = 'retrying', str(problem)[:200], retry, min(retry * 2, MAX_WAIT_SECONDS)
      sender.sending = ''
      sender.report(state, error)
      due = monotonic() + wait
    sleep(5)


if __name__ == '__main__':
  main()
