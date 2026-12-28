"""Apply the GM1500 longitudinal numbers without writing a CarParams reader."""


def _mutable_car_params(host):
  # CarParams read back from params is a capnp reader. Field assignment
  # raises AttributeError and kills controlsd.
  cp = host.CP
  if type(cp).__name__ == "_DynamicStructBuilder":
    return cp
  built = cp.as_builder()
  host.CP = built
  ci = getattr(host, "CI", None)
  for owner in (
    getattr(host, "LoC", None),
    ci,
    getattr(ci, "CS", None),
    getattr(ci, "CC", None),
  ):
    if owner is not None and getattr(owner, "CP", None) is cp:
      owner.CP = built
  return built


def apply_gm1500_long(host, tune_values):
  """tune_values is (stopAccel, actuator delay, kiBP, kiV)."""
  tune = bool(getattr(host, "_gm1500_tune", False))
  applied = getattr(host, "_gm1500_long_applied", None)
  if applied == tune:
    return
  # The off toggle is already the stored CarParams. Writing those values
  # back onto the reader crashes controlsd. selfdrived then shows
  # Communication Issue Between Processes.
  if not tune and applied is None:
    host._gm1500_long_applied = False
    return
  stop_accel, long_delay, ki_bp, ki_v = tune_values
  if not hasattr(host, "_stock_gm_long"):
    tuning = host.CP.longitudinalTuning
    host._stock_gm_long = (
      float(host.CP.stopAccel), float(host.CP.longitudinalActuatorDelay),
      list(tuning.kiBP), list(tuning.kiV),
    )
  stock_stop, stock_delay, stock_bp, stock_values = host._stock_gm_long
  _mutable_car_params(host)
  if tune:
    host.CP.stopAccel = stop_accel
    host.CP.longitudinalActuatorDelay = long_delay
    host.CP.longitudinalTuning.kiBP = ki_bp
    host.CP.longitudinalTuning.kiV = ki_v
  else:
    host.CP.stopAccel = stock_stop
    host.CP.longitudinalActuatorDelay = stock_delay
    host.CP.longitudinalTuning.kiBP = stock_bp
    host.CP.longitudinalTuning.kiV = stock_values
  loc = getattr(host, "LoC", None)
  extension = getattr(loc, "extension", None) if loc is not None else None
  if loc is not None and (extension is None or getattr(extension, "ki", None) is None):
    loc.pid._k_i = (list(host.CP.longitudinalTuning.kiBP), list(host.CP.longitudinalTuning.kiV))
  host._gm1500_long_applied = tune
