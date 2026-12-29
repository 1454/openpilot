"""A device that ran upstream's one-time move to End to End gets its mode choice back."""
from dataclasses import replace
import json

import pytest

from openpilot.common.params import Params
from openpilot.starpilot.conditional_mode.policy import ModeChoice
from openpilot.starpilot.conditional_mode.preferences import CEMOptions, MPH_TO_MPS, SavedPreferences, decode_preferences, encode_preferences
from openpilot.starpilot.settings_retirement import STATE_KEY, retire_settings

SAVED = SavedPreferences(mode=ModeChoice.CEM, cem=CEMOptions(speed_mps=12 * MPH_TO_MPS, speed_with_lead_mps=65 * MPH_TO_MPS, model_stop_s=9.0))


def device(tmp_path, preferences, baseline, completed):
  params = Params(str(tmp_path))
  if preferences is not None:
    params.put('ConditionalModeConfig', json.loads(encode_preferences(preferences)), block=True)
    with open(params.get_param_path('ConditionalModeConfig'), 'wb') as document:
      document.write(encode_preferences(preferences))
  if baseline is not None:
    params.put_bool('ExperimentalMode', baseline, block=True)
  params.put_bool('HighwaySmoothingZeroDefaultApplied', True, block=True)
  params.put(STATE_KEY, {'version': 1, 'completed': completed}, block=True)
  return params


def saved(params):
  with open(params.get_param_path('ConditionalModeConfig'), 'rb') as document:
    return decode_preferences(document.read())


ALL = ['cruise', 'display', 'driving_mode', 'profiles']


def test_retired_mode_returns_to_automatic_with_every_condition(tmp_path):
  params = device(tmp_path, replace(SAVED, mode=ModeChoice.STOCK), True, ALL)
  params.put_bool('ForceStops', True, block=True)
  retire_settings(params)
  assert saved(params) == SAVED
  assert not params.get_bool('ExperimentalMode')
  # An older build of this fork only accepts the first three groups.
  assert params.get(STATE_KEY)['completed'] == ['cruise', 'display', 'profiles']
  assert params.get_bool('ForceStops')


def test_restore_runs_once_and_never_overrides_a_later_choice(tmp_path):
  params = device(tmp_path, replace(SAVED, mode=ModeChoice.STOCK), True, ALL)
  retire_settings(params)
  with open(params.get_param_path('ConditionalModeConfig'), 'wb') as document:
    document.write(encode_preferences(replace(SAVED, mode=ModeChoice.STOCK)))
  params.put_bool('ExperimentalMode', True, block=True)
  retire_settings(params)
  assert saved(params).mode is ModeChoice.STOCK and params.get_bool('ExperimentalMode')


@pytest.mark.parametrize('mode,baseline', ((ModeChoice.CEM, False), (ModeChoice.CEM, True), (ModeChoice.STOCK, False), (ModeChoice.STOCK, True)))
def test_a_device_that_never_ran_it_is_untouched(tmp_path, mode, baseline):
  params = device(tmp_path, replace(SAVED, mode=mode), baseline, ALL[:2] + ALL[3:])
  retire_settings(params)
  assert saved(params) == replace(SAVED, mode=mode) and params.get_bool('ExperimentalMode') is baseline


def test_unreadable_document_is_kept(tmp_path):
  params = device(tmp_path, None, True, ALL)
  with open(params.get_param_path('ConditionalModeConfig'), 'wb') as document:
    document.write(b'{"version":9}')
  retire_settings(params)
  with open(params.get_param_path('ConditionalModeConfig'), 'rb') as document:
    assert document.read() == b'{"version":9}'
