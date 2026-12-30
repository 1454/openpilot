"""Make a small copy of one recorded minute that still shows what the truck, the safety chip and the planner did.

Left out: position, cameras, sound, the full road model, and settings that aren't plain switches or numbers.
The recording itself is only read.
"""
from __future__ import annotations

import re
import struct
from collections.abc import Callable, Iterator
from pathlib import Path

import zstandard

# Google receives files as text, which makes them a third larger. 6.5 MB arrives as 8.7 MB, still under 10.
MAX_FILE_BYTES = 6_500_000
LEVEL = 10

AS_RECORDED = frozenset({
  'can', 'sendcan', 'carState', 'carControl', 'carOutput', 'controlsState', 'selfdriveState', 'onroadEvents',
  'pandaStates', 'peripheralState', 'deviceState', 'longitudinalPlan', 'starpilotLongitudinalPlan', 'radarState', 'starpilotRadarState',
  'vehicleParameters', 'clocks', 'managerState', 'userBookmark', 'sentinel', 'aolIntentWire', 'aolAxisState',
  'slcCruiseEvent', 'slcDashboardObservation', 'slcVisionObservation', 'slcAction', 'slcCruiseCommand', 'starpilotSelfdriveState',
})
MODEL_LISTS = ('position', 'velocity', 'acceleration', 'orientationRate')
SETTING_VALUE = re.compile(rb'[-+]?\d{0,9}(\.\d{0,9})?')
SETTING_DOCUMENTS = frozenset({'ConditionalModeConfig', 'CarModel', 'CarMake', 'SLCPriority1', 'SLCPriority2', 'SLCPriority3'})
PRIVATE_SETTING = re.compile(r'dongle|serial|imei|iccid|token|key|secret|password|ssid|gps|position|address|phone|github|user|email|home|work', re.I)

EVENTS_THAT_STOP = frozenset({
  'accFaulted', 'controlsMismatch', 'cruiseMismatch', 'canError', 'canBusMissing', 'brakeUnavailable', 'controlsdLagging', 'commIssue',
  'commIssueAvgFreq', 'processNotRunning', 'pcmDisable', 'cruiseDisabled', 'brakeHold', 'espDisabled', 'radarFault', 'relayMalfunction',
})


class Unreadable(RuntimeError):
  pass


def schema():
  from openpilot.cereal import log
  return log


def read_recording(folder: Path, check: Callable[[], None] = lambda: None) -> bytes:
  packed = folder / 'rlog.zst'
  if not packed.exists():
    return (folder / 'rlog').read_bytes()
  out = bytearray()
  with packed.open('rb') as source, zstandard.ZstdDecompressor().stream_reader(source, read_across_frames=True) as reader:
    try:
      while chunk := reader.read(4 << 20):
        out += chunk
        check()
    except zstandard.ZstdError:
      pass  # the power went off while recording: keep the part that can be read
  if not out:
    raise Unreadable('The recording is empty or damaged')
  return bytes(out)


def split_messages(data: bytes) -> Iterator[bytes]:
  at, size = 0, len(data)
  while at + 8 <= size:
    count = struct.unpack_from('<I', data, at)[0] + 1
    if count > 512:
      return
    header = (4 * (count + 1) + 7) & ~7
    if at + header > size:
      return
    end = at + header + 8 * sum(struct.unpack_from(f'<{count}I', data, at + 4))
    if end > size:
      return
    yield data[at:end]
    at = end


def _private_values(event) -> list[str]:
  values = [event.initData.dongleId] + [bytes(e.value).decode(errors='ignore') for e in event.initData.params.entries
                                        if len(e.value) <= 200 and PRIVATE_SETTING.search(e.key)]
  return sorted({v for v in values if len(v) >= 7}, key=len, reverse=True)


def _small_init(event, log) -> bytes:
  old, new = event.initData, log.Event.new_message(logMonoTime=event.logMonoTime, valid=event.valid)
  init = new.init('initData')
  for field in ('version', 'gitCommit', 'gitBranch', 'gitRemote', 'osVersion', 'deviceType', 'wallTimeNanos', 'dirty'):
    if field in old.schema.fields:
      setattr(init, field, getattr(old, field))
  kept = [(e.key, bytes(e.value)) for e in old.params.entries if not PRIVATE_SETTING.search(e.key) and
          (SETTING_VALUE.fullmatch(bytes(e.value)) or e.key in SETTING_DOCUMENTS)]
  entries = init.init('params').init('entries', len(kept))
  for entry, (key, value) in zip(entries, kept, strict=True):
    entry.key, entry.value = key, value
  return new.to_bytes()


def _small_model(event, log) -> bytes:
  """Path, leads and the model's own request. Lane lines and road edges are most of a log and are left out."""
  old, new = event.modelV2, log.Event.new_message(logMonoTime=event.logMonoTime, valid=event.valid)
  model = new.init('modelV2')
  for field in ('frameId', 'frameAge', 'frameDropPerc', 'timestampEof', 'modelExecutionTime', 'big', 'confidence'):
    setattr(model, field, getattr(old, field))
  for field in MODEL_LISTS:
    part, source = model.init(field), getattr(old, field)
    if field == 'orientationRate':
      part.z = list(source.z)
    else:
      part.x = list(source.x)
    if field == 'position':
      part.y, part.yStd = list(source.y), list(source.yStd)
  model.leadsV3, model.meta, model.action = old.leadsV3, old.meta, old.action
  return new.to_bytes()


def _small_car_state(event) -> bytes:
  new = event.as_builder()
  state = new.starpilotCarState
  for field in ('gps', 'appliedEvidence', 'fordLearningEvidence', 'learningApplication', 'feedbackPublication'):
    state.disown(field)
  return log_bytes(new)


def _small_speed_limits(event) -> bytes:
  new = event.as_builder()
  new.slcState.upcomingBoundaryId = ''  # names a spot on the map
  return log_bytes(new)


def log_bytes(builder) -> bytes:
  return builder.copy().to_bytes()  # a fresh copy, so removed values are gone from the bytes too


class Trimmed:
  def __init__(self):
    self.head: list[bytes] = []
    self.body: list[bytes] = []
    self.start: float | None = None
    self.end: float | None = None
    self.clock: float | None = None
    self.engaged_seconds = 0.0
    self.events: list[dict] = []

  @property
  def seconds(self) -> float:
    return self.end - self.start if self.start is not None and self.end is not None else 0.0

  def files(self, limit: int = MAX_FILE_BYTES) -> list[bytes]:
    """One file, or several that each open by themselves. Cuts are always between two messages."""
    pack = zstandard.ZstdCompressor(level=LEVEL).compress
    head = b''.join(self.head)
    whole = pack(head + b''.join(self.body))
    if len(whole) <= limit:
      return [whole]
    parts = len(whole) // limit + 1
    while parts <= max(2, len(self.body)):
      total = sum(map(len, self.body))
      groups: list[list[bytes]] = [[] for _ in range(parts)]
      used = 0
      for raw in self.body:
        groups[min(parts - 1, used * parts // total)].append(raw)
        used += len(raw)
      files = [pack(head + b''.join(group)) for group in groups if group]
      if max(map(len, files)) <= limit:
        return files
      parts += 1
    raise Unreadable('One message is larger than a whole file may be')


def _note(result: Trimmed, state: dict, kind: str, event, now: float) -> None:
  """Every time cruise or the comma let go, with the second it happened, for the drive summary."""
  found = []
  if kind == 'selfdriveState':
    on = bool(event.selfdriveState.enabled)
    if on and state.get('since') is not None and now - state['since'] < 2:
      result.engaged_seconds += now - state['since']
    state['since'] = now if on else None
    if state.get('engaged') and not on:
      found.append('disengaged')
    state['engaged'] = on
  elif kind == 'carState':
    cruise, fault = bool(event.carState.cruiseState.enabled), bool(event.carState.accFaulted)
    if state.get('cruise') and not cruise:
      found.append('truck cruise off')
    if fault and not state.get('fault'):
      found.append('cruise fault')
    state['cruise'], state['fault'] = cruise, fault
  elif kind == 'onroadEvents':
    names = {str(item.name) for item in event.onroadEvents if item.immediateDisable or item.softDisable or str(item.name) in EVENTS_THAT_STOP}
    if state.get('engaged') or 'accFaulted' in names:
      found.extend(sorted(names - state.get('names', set())))
    state['names'] = names
  elif kind == 'userBookmark':
    found.append('bookmark')
  for what in found:
    if result.events and now - result.events[-1]['mono'] <= 2:
      if what not in result.events[-1]['what']:
        result.events[-1]['what'].append(what)
    else:
      result.events.append({'mono': now, 'second': round(now - (result.start or now), 1), 'what': [what]})


def trim(data: bytes, before: dict | None = None, check: Callable[[], None] = lambda: None) -> Trimmed:
  """`before` carries the engaged state from the previous minute and is updated for the next one."""
  log = schema()
  result, state = Trimmed(), before if before is not None else {}
  state['since'] = None
  private: list[str] = []
  for index, raw in enumerate(split_messages(data)):
    if index % 2000 == 0:
      check()
    try:
      with log.Event.from_bytes(raw, traversal_limit_in_words=2**40) as event:
        try:
          kind = event.which()
        except Exception:
          continue  # a message this version doesn't know
        if kind == 'initData':
          private = _private_values(event)
          result.head.append(_small_init(event, log))
          continue
        now = event.logMonoTime / 1e9
        if result.start is None:
          result.start = now
        result.end = now
        if kind == 'carParams':
          params = event.as_builder()
          params.carParams.carVin = ''
          small = log_bytes(params)
          if not any(small[16:] == other[16:] for other in result.head):
            result.head.append(small)
          continue
        if kind == 'clocks':
          result.clock = event.clocks.wallTimeNanos / 1e9 - now  # the last one: the clock can be wrong right after a start
        if kind in AS_RECORDED:
          result.body.append(raw)
        elif kind == 'modelV2':
          result.body.append(_small_model(event, log))
        elif kind == 'starpilotCarState':
          result.body.append(_small_car_state(event))
        elif kind == 'slcState':
          result.body.append(_small_speed_limits(event))
        elif kind == 'errorLogMessage':
          text = event.as_builder()
          for value in private:
            text.errorLogMessage = text.errorLogMessage.replace(value, '...')
          result.body.append(log_bytes(text))
        _note(result, state, kind, event, now)
    except (ValueError, RuntimeError):
      continue
  if result.start is None:
    raise Unreadable('No messages could be read')
  return result
