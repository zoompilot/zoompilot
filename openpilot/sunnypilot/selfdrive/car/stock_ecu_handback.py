"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The stock ECU hand-back: one correlated request/result pair between whoever ends the onroad
state and card, which owns the vehicle's diagnostic session.

Any software-initiated end of the onroad state (onroad cycle for a calibration reset or a
restart-needed toggle, forced offroad, reboot, shutdown, uninstall) kills TX within about
100 ms of `started` dropping. A brand that silences a stock ECU for the drive needs those
processes alive long enough to hand it back first, or the ECU recovers unattended through its
S3 timeout in a degraded state that blocks cruise until the next ignition.

Consumer (`StockEcuHandBackGate`, in hardwared and manager): writes StockEcuHandBackRequest
{id} and holds its action until StockEcuHandBackResult carries the same id. A second consumer
arriving while one request is open joins it, so exactly one hand-back is ever in flight. Only the
consumer that wrote a request removes it when withdrawing (a joiner just stops waiting), and a
consumer still waiting when its request vanishes asks again.
Producer (`StockEcuHandBackServer`, in card): asserts the brand's hand-back off the control loop
while the request stands and writes the result with the vehicle's StockEcuState once it is one
of restored, failed or notNeeded. Ids are monotonic past every record on file and both records
clear on the offroad transition, so a stale answer never satisfies a new request, and a
withdrawn request (the record removed) is a fresh start for the vehicle.

A stop that can be withdrawn (forced offroad, through its exit button) proceeds only on
restored or notNeeded and stays open on failed: the vehicle keeps neutral replacement traffic
going and a late recovery still completes it. A stop with no cancel (cycle, reboot, shutdown,
uninstall) proceeds on any answer, and on failed leaves FAILED_KEY for the next session's
alert (only an onroad cycle keeps it: manager start and ignition clear it). The no-answer
bound is not permission to stop live assistance. Ignition off and power loss cannot be held.
"""
import time

from opendbc.sunnypilot.car.stock_ecu import StockEcuState
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

REQUEST_KEY = "StockEcuHandBackRequest"
RESULT_KEY = "StockEcuHandBackResult"
# a stop went ahead on a failed hand-back; the session after an onroad cycle tells the driver
FAILED_KEY = "StockEcuHandBackFailed"

# Longer than the producer's own budget (10 s plus the restore window).
HANDBACK_WAIT_T = 15.0

SETTLED = (StockEcuState.RESTORED, StockEcuState.NOT_NEEDED)
ANSWERS = (*SETTLED, StockEcuState.FAILED)


def read_record(params: Params, key: str) -> dict | None:
  rec = params.get(key)
  return rec if isinstance(rec, dict) and type(rec.get("id")) is int and 0 < rec["id"] < 2**64 else None


def _manager_stopping(params: Params) -> bool:
  return any(params.get_bool(k) for k in ("DoShutdown", "DoReboot", "DoUninstall"))


class HandBackLock:
  """selfdrived owns both enable edges. Reserve only an already disengaged frame."""

  def __init__(self, now=time.monotonic) -> None:
    self.now = now
    self.request = 0
    self.granted = 0
    self.withdrawn_at = 0

  def update_params(self, params: Params) -> None:
    record = read_record(params, REQUEST_KEY)
    # A departing owner can remove the request manager joined. Keep entry closed
    # through the gap until manager re-asks or withdraws too.
    if record is None and self.request:
      if _manager_stopping(params):
        return
      self.withdrawn_at = int(self.now() * 1e9)
    self.request = record["id"] if record else 0

  def update(self, enabled: bool, sm) -> None:
    request = self.request
    if request:
      self.granted = 0 if enabled else request
    # Manager clears the record before killing us. Only a subsequent onroad
    # publication distinguishes a withdrawal from that clear, not a cached True.
    elif self.granted and sm.valid["deviceState"] and sm["deviceState"].started and sm.logMonoTime["deviceState"] > self.withdrawn_at:
      self.granted = 0


def fresh(sm, service: str, now: float) -> bool:
  # SubMaster.alive checks receipt. Also reject an old sample delivered just now.
  return (sm.seen[service] and sm.alive[service] and sm.valid[service] and
          0 <= int(now * 1e9) - sm.logMonoTime[service] < 10 * DT_CTRL * 1e9)


def locked(sm, request_id: int, now: float) -> bool:
  return (fresh(sm, "selfdriveStateSP", now) and sm["selfdriveStateSP"].zoompilot.handBackId == request_id and
          not sm["selfdriveStateSP"].mads.enabled and fresh(sm, "selfdriveState", now) and not sm["selfdriveState"].enabled)


class StockEcuHandBackGate:
  """Consumer side. Call ready() every loop while the stop is wanted, reset() if it is withdrawn."""

  def __init__(self, params: Params, sm, now=time.monotonic) -> None:
    self.params = params
    self.sm = sm
    self.now = now
    self.request_id: int | None = None
    self.requested_ts = self.last_live = 0.
    self.last_id = 0
    self.expired = False
    self.failed = False
    self.opened = False  # this gate wrote the request rather than joining another's

  @property
  def pending(self) -> bool:
    return self.request_id is not None

  def _open(self) -> None:
    existing = read_record(self.params, REQUEST_KEY)
    result = read_record(self.params, RESULT_KEY)
    settled = result is not None and existing is not None and result["id"] == existing["id"] and result.get("outcome") in SETTLED
    if existing is not None and not settled:
      # one hand-back in flight: join it rather than queue another behind it
      self.request_id = existing["id"]
      self.opened = False
    else:
      # Withdrawal before the first answer can leave neither record on file.
      self.request_id = max([rec["id"] for rec in (existing, result) if rec is not None] + [self.last_id, int(self.now() * 1e9)]) + 1
      self.params.put(REQUEST_KEY, {"id": self.request_id}, block=True)
      self.opened = True
    self.last_id = self.request_id
    self.requested_ts = self.last_live = self.now()
    self.expired = False
    self.failed = False
    cloudlog.warning(f"stock ECU hand-back {self.request_id} requested before ending onroad")

  def _close(self) -> None:
    self.request_id = None
    self.expired = False
    self.failed = False
    self.opened = False

  def ready(self, started: bool, hold_on_failure: bool = False, *, mandatory: bool = False) -> bool:
    """True when the caller may end the onroad state now; the wait is cleared with it.
    hold_on_failure: the stop can be withdrawn, so a failed hand-back holds it open."""
    if not started:
      self._close()
      return True
    if self.request_id is None:
      self._open()
      return False
    existing = read_record(self.params, REQUEST_KEY)
    if existing is None or existing["id"] != self.request_id:
      # Re-ask before looking at the answer: it may belong to a withdrawn request.
      self._open()
      return False

    sm, now = self.sm, self.now()
    sp = sm["selfdriveStateSP"]
    ss_fresh, sp_fresh = fresh(sm, "selfdriveState", now), fresh(sm, "selfdriveStateSP", now)
    live = (sm.alive["carOutput"] and sm.alive["carControl"]) or (sp_fresh and sp.zoompilot.controlsLive)
    if live:
      self.last_live = now
      # Commands can lag the state machines. They can veto a stop, but never
      # authorize one: controlsd can keep publishing after selfdrived dies.
      cc = sm["carControl"]
      commanded = ((fresh(sm, "carControl", now) and (cc.enabled or cc.latActive or cc.longActive)) or
                   (fresh(sm, "carControlSP", now) and sm["carControlSP"].mads.enabled))
      if ((ss_fresh and sm["selfdriveState"].enabled) or (sp_fresh and sp.mads.enabled) or
          (commanded and (ss_fresh or sp_fresh))):
        self.requested_ts = now
        return False

    # A settled answer can outlive the idle frame that produced it. Hardwared must
    # still see cruise off at commit, even when manager joined the same request.
    car_fresh = fresh(sm, "carStateSP", now)
    cruise_clear = mandatory or (car_fresh and sm["carStateSP"].zoompilot.stockCruiseClear)
    granted = cruise_clear and locked(sm, self.request_id, now)
    result = read_record(self.params, RESULT_KEY)
    outcome = result.get("outcome") if result is not None and result["id"] == self.request_id else None
    if granted:
      if outcome in SETTLED:
        self._close()
        return True
      if outcome == StockEcuState.FAILED:
        if not self.failed:
          cloudlog.error(f"stock ECU hand-back {self.request_id} failed")
        self.failed = True
        if not hold_on_failure:
          self.params.put_bool(FAILED_KEY, True, block=True)
          self._close()
          return True
        return False  # held open; a late recovery or a withdrawal ends it
    if now - self.requested_ts > HANDBACK_WAIT_T:
      # A slow restoration counts control frames, not wall time. Never cut it short.
      if outcome == StockEcuState.FAILED and hold_on_failure:
        return False
      unavailable = now - self.last_live > HANDBACK_WAIT_T
      if not unavailable and (not live or (sm.alive["carStateSP"] and str(sm["carStateSP"].zoompilot.stockEcu) == StockEcuState.RESTORING)):
        return False
      # A paused state can outlive a dead card. Require the independent witness
      # as well as our own silence, not merely a missing engagement stream.
      dead = unavailable and ss_fresh and sp_fresh and not sp.zoompilot.controlsLive and (not car_fresh or cruise_clear)
      # A passive or still initializing car has no CI.apply loop to answer.
      if dead or (granted and not self.params.get_bool("ControlsReady")) or mandatory:
        cloudlog.error(f"stock ECU hand-back {self.request_id} unanswered, ending onroad")
        self._close()
        return True
      # No usable answer from a live control chain. Cancel rather than leaving a
      # latent software stop or an entry lock behind when communication recovers.
      cloudlog.error(f"stock ECU hand-back {self.request_id} unanswered, cancelling stop")
      self.reset()
      self.expired = True
    return False

  def reset(self) -> None:
    if self.request_id is not None and self.opened:
      # withdraw only a request this gate wrote; card sees the record vanish. A joiner just stops
      # waiting, and a consumer left waiting on a removed request asks again (ready)
      existing = read_record(self.params, REQUEST_KEY)
      if existing is not None and existing["id"] == self.request_id:
        self.params.remove(REQUEST_KEY)
    self._close()


class StockEcuHandBackServer:
  """Producer side, on card's control loop."""

  def __init__(self, params: Params, sm, now=time.monotonic) -> None:
    self.params = params
    self.sm = sm
    self.now = now
    self.request: dict | None = None
    self.mandatory_id: int | None = None
    self.started: int | None = None  # id whose assert is being held
    self.answered: tuple[int, StockEcuState] | None = None
    # Answered restored: the consumer ends the onroad state on that answer, and manager clears the
    # request on the offroad transition while card is still running. That vanishing record is not a
    # withdrawal, so the stock ECU stays handed back for the rest of this process.
    self.restored = False

  def update_params(self) -> None:
    # rides card's 10 Hz params thread
    request = read_record(self.params, REQUEST_KEY)
    # Manager must still get ordered restoration even if the PCM never clears.
    self.mandatory_id = request["id"] if request and _manager_stopping(self.params) else None
    self.request = request

  def _answer(self, request_id: int, outcome: StockEcuState) -> None:
    if self.answered == (request_id, outcome):
      return
    self.params.put(RESULT_KEY, {"id": request_id, "outcome": str(outcome)})
    self.answered = (request_id, outcome)
    (cloudlog.error if outcome == StockEcuState.FAILED else cloudlog.warning)(f"stock ECU hand-back {request_id} answered {outcome}")

  def update(self, enabled: bool, state: StockEcuState, CC_SP, *, cruise_clear: bool) -> None:
    """Runs at 100 Hz before CI.apply with the controller's stock ECU state. CC_SP is rebuilt
    every frame, so the assert is re-applied here; the session manager treats a dropped assert
    as a withdrawal."""
    request = self.request
    if request is None:
      self.started = None
      CC_SP.stockEcuHandBack = self.restored
      return
    request_id = request["id"]
    if self.started != request_id or state == StockEcuState.NOT_NEEDED:
      t = self.now()
      if (enabled or CC_SP.mads.enabled or (not cruise_clear and self.mandatory_id != request_id) or
          not locked(self.sm, request_id, t) or
          not fresh(self.sm, "carControl", t) or not fresh(self.sm, "carControlSP", t)):
        CC_SP.stockEcuHandBack = self.started is not None or self.restored
        return
      if state == StockEcuState.NOT_NEEDED:
        self._answer(request_id, state)
        return
      self.started = request_id
    CC_SP.stockEcuHandBack = True
    if state in ANSWERS:
      self._answer(request_id, state)
      self.restored = state == StockEcuState.RESTORED
