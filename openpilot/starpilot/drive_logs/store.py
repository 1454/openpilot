"""What the drive log sender keeps on the comma. Everything is under one private folder outside the recordings."""
from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ROOT = Path('/data/starpilot/drive_logs')
WEB_APP = re.compile(r'https://script\.google\.com/macros/s/[A-Za-z0-9_-]{20,200}/exec')
KEY = re.compile(r'[A-Za-z0-9_-]{32,64}')


@dataclass(frozen=True)
class Store:
  root: Path

  @classmethod
  def default(cls) -> Store:
    return cls(Path(os.environ.get('STARPILOT_DRIVE_LOGS_ROOT', DEFAULT_ROOT)))

  @property
  def enabled_flag(self) -> Path: return self.root / 'enabled'
  @property
  def send_now(self) -> Path: return self.root / 'send_now'
  @property
  def key_file(self) -> Path: return self.root / 'secrets' / 'key'
  @property
  def url_file(self) -> Path: return self.root / 'secrets' / 'url'
  @property
  def progress_file(self) -> Path: return self.root / 'progress.json'
  @property
  def status_file(self) -> Path: return self.root / 'status.json'

  def enabled(self) -> bool:
    return self.enabled_flag.exists()

  def set_enabled(self, value: bool) -> None:
    if value:
      private_dir(self.root)
      self.enabled_flag.touch(mode=0o600)
    else:
      self.enabled_flag.unlink(missing_ok=True)
      self.send_now.unlink(missing_ok=True)

  def key(self) -> str:
    """The shared secret between this comma and the owner's own script. Made once, never shown on a page."""
    saved = _read(self.key_file)
    if not KEY.fullmatch(saved):
      saved = secrets.token_urlsafe(32)
      private_dir(self.root)
      write_private(self.key_file, saved)
    return saved

  def url(self) -> str:
    saved = _read(self.url_file)
    return saved if WEB_APP.fullmatch(saved) else ''

  def connected(self) -> bool:
    return bool(self.url() and KEY.fullmatch(_read(self.key_file)))

  def connect(self, url: str) -> None:
    private_dir(self.root)
    write_private(self.url_file, url)

  def disconnect(self) -> None:
    """Forget the address and the secret. The list of what was sent stays, so nothing is sent twice later."""
    self.set_enabled(False)
    for path in (self.url_file, self.key_file, self.status_file):
      path.unlink(missing_ok=True)

  def progress(self) -> dict:
    value = _json(self.progress_file)
    drives = value.get('drives') if isinstance(value, dict) else None
    if isinstance(drives, dict) and all(isinstance(d, dict) and isinstance(d.get('segments'), dict) for d in drives.values()):
      return {'files': 0, 'bytes': 0, 'lastSent': None, **value}
    return {'drives': {}, 'files': 0, 'bytes': 0, 'lastSent': None}

  def save_progress(self, value: dict) -> None:
    write_private(self.progress_file, json.dumps(value, separators=(',', ':')))

  def status(self) -> dict:
    value = _json(self.status_file)
    return value if isinstance(value, dict) else {}

  def save_status(self, value: dict) -> None:
    write_private(self.status_file, json.dumps(value, separators=(',', ':')))


def private_dir(path: Path) -> Path:
  path.mkdir(mode=0o700, parents=True, exist_ok=True)
  return path


def write_private(path: Path, text: str) -> None:
  private_dir(path.parent)
  temporary = path.with_name(f'.{path.name}.tmp')
  temporary.unlink(missing_ok=True)
  fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
  with os.fdopen(fd, 'w') as out:
    out.write(text)
    out.flush()
    os.fsync(out.fileno())
  os.replace(temporary, path)


def _read(path: Path) -> str:
  try:
    return path.read_text().strip()
  except (OSError, UnicodeDecodeError):
    return ''


def _json(path: Path):
  try:
    return json.loads(path.read_text())
  except (OSError, ValueError):
    return None


def enabled() -> bool:
  """Cheap manager check: one stat."""
  return Store.default().enabled()
