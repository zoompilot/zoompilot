"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The parked radar race test: the analysis finds the read a simulated PCM uses, raceprobed races only a ready car
with the page open, and the page's card says what the driver needs.
"""
import itertools
import os

import numpy as np
import pytest

from openpilot.sunnypilot.system.eps_flash import page
from openpilot.sunnypilot.system.race_probe import analysis, raceprobed as rp, view

PERIOD = 20000
GAP_US = 430          # our frame ends this long after the radar's
ECHO_LAG_S = 0.04
ECHO_HOLD = 0.05      # the PCM refreshes its echo this often


class Bench:
  """A radar that drifts against a PCM which reads the newest CRZ_INFO read_us before each 0xFD (None: it checks
  every frame and takes ours each time). Time is in seconds; the panda's timestamps are 32-bit microseconds."""

  def __init__(self, read_us, drift_us=2.0, phase_us=1000.0, t0=5000.0):
    self.read_us, self.drift, self.phase, self.t0 = read_us, drift_us, phase_us, t0
    self.n = 0                      # radar frames so far
    self.seq = self.fires = 0
    self.accepted = 0.0             # the accel the PCM holds
    self.echo_value, self.echo_at = 254, -1.0
    self.pending: list[tuple[float, float]] = []   # (when the echo shows it, accel)
    self.next_echo = 0.01
    self.gear, self.rpm, self.speed, self.acc = rp.GEAR_PARK, 800.0, 0.0, False
    self.radar = True

  def us(self, t: float) -> int:
    return int(round((self.t0 + t) * 1e6)) & 0xFFFFFFFF

  def step(self, t: float, dt: float, request: float | None, racing: bool):
    """Advance to t; returns (frames, telemetry) seen in (t - dt, t]."""
    frames, tel = [], []
    while self.radar and (se := (self.n * (PERIOD + self.drift) + self.phase) * 1e-6) <= t:
      self.n += 1
      self.seq += 1
      raced = racing and request is not None and not self.acc
      if raced:
        self.fires += 1
        k = np.floor((se * 1e6 + self.read_us) / PERIOD) + 1 if self.read_us is not None else 0
        read = k * PERIOD - self.read_us if self.read_us is not None else None  # the first read after the radar's end
        lost = read is not None and read < se * 1e6 + GAP_US
        if not lost:
          self.pending.append((se + ECHO_LAG_S, request))
      bs = np.floor(se * 1e6 / PERIOD) * PERIOD * 1e-6
      frames.append((self.t0 + se, rp.CRZ_INFO, bytes([0, 0, 0, 0, 0x02 if self.acc else 0, 0, 0, 0])))
      tel.append((self.t0 + se + 0.002, {"seq": self.seq, "fires": self.fires, "sender_end": self.us(se),
                                         "ours_end": self.us(se + GAP_US * 1e-6), "beacon_start": self.us(bs) or 1,
                                         "bus_errors": 0, "probe": 1}))
    while self.next_echo <= t:
      te = self.next_echo
      self.next_echo += 0.02
      while self.pending and self.pending[0][0] <= te:
        self.accepted = self.pending.pop(0)[1]
      if te - self.echo_at >= ECHO_HOLD:
        self.echo_at = te
        self.echo_value = int(round((self.accepted + 4.0) / rp.ECHO_SCALE))
      frames.append((self.t0 + te, rp.CRZ_EVENTS, bytes([0, 0, 0, self.echo_value, 0, 0, 0, 0])))
    rpm, kph = int(self.rpm * 4), int(self.speed * 100)
    frames.append((self.t0 + t, rp.ENGINE_DATA, bytes([rpm >> 8, rpm & 0xFF, kph >> 8, kph & 0xFF, 0, 0, 0, 0])))
    frames.append((self.t0 + t, rp.GEAR, bytes([self.gear, 0, 0, 0, 0, 0, 0, 0])))
    frames.append((self.t0 + t, rp.PCM_BEACON, bytes(8)))
    return frames, tel


def record(read_us, seconds=230.0, **kw):
  """The series a run would record, without the daemon."""
  bench, wave = Bench(read_us, **kw), rp.Wave()
  tel_rows, echo = [], []
  t, dt = 0.0, 0.02
  while t < seconds:
    t += dt
    frames, tel = bench.step(t, dt, wave.next(), True)
    tel_rows += [(tt, d["sender_end"], d["ours_end"], d["beacon_start"]) for tt, d in tel]
    echo += [(tt, dat[3]) for tt, addr, dat in frames if addr == rp.CRZ_EVENTS]
  cols = list(zip(*tel_rows, strict=True))
  return analysis.analyze(cols[0], cols[1], cols[2], cols[3], [e[0] for e in echo], [e[1] for e in echo])


# ---- analysis
@pytest.mark.parametrize("q,covered", [(4, False), (9, False), (14, False), (19, True)])
def test_each_allowed_read_is_found(q, covered):
  read_us = analysis.READ_OFFSET_US + (q - 4) * 1000
  r = record(read_us)
  assert r["outcome"] == "read", r
  assert abs(r["read_us"] - read_us) <= 250, r
  assert (r["q_ms"], r["covered"]) == (q, covered)
  assert r["score"] > 0.9 and r["turns"] >= 1.0


def test_a_read_elsewhere_is_reported_without_a_q():
  r = record(11500)
  assert r["outcome"] == "read" and r["q_ms"] is None and not r["covered"]
  assert abs(r["read_us"] - 11500) <= 250


def test_a_pcm_that_checks_every_frame_loses_none():
  r = record(None)
  assert r["outcome"] == "takes_all" and r["lost_cycles"] == 0


def test_too_little_of_the_drift_is_inconclusive():
  # a tenth of a turn, away from the read: nothing lost, and no claim that nothing would be
  r = record(8930, seconds=25.0)
  assert (r["outcome"], r["why"]) == ("inconclusive", "partial")
  assert analysis.analyze([], [], [], [], [], [])["why"] == "short"


def test_timestamps_wrap():
  # the panda's microsecond timer wraps every 71.6 min: a run across the wrap reads the same
  wrap = 2**32 / 1e6
  r = record(8930, t0=wrap - 100.0)
  assert r["outcome"] == "read" and r["q_ms"] == 9


def test_turns_follow_the_drift():
  se = np.arange(0, 3000) * (PERIOD + 4) + 1000
  bs = (se // PERIOD) * PERIOD
  assert analysis.turns(se, bs) == pytest.approx(-3000 * 4 / PERIOD, abs=0.01)


# ---- raceprobed
class FakeParams:
  def __init__(self):
    self.d: dict = {}

  def get(self, k):
    return self.d.get(k)

  def put(self, k, v, block=False):
    self.d[k] = v

  def put_bool(self, k, v, block=False):
    self.d[k] = bool(v)

  def get_bool(self, k):
    return bool(self.d.get(k))


PROBING = {"mode": "mazda", "param": 40, "errors": 0}


@pytest.fixture(autouse=True)
def zoomlink_root(tmp_path, monkeypatch):
  # every run queues a zoomlink report: keep it in the test's folder
  monkeypatch.setenv("ZOOMLINK_ROOT", str(tmp_path / "zoomlink"))


class Rig:
  def __init__(self, tmp_path, read_us=8930, **kw):
    self.t = 100.0
    self.params = FakeParams()
    self.d = rp.Daemon(self.params, now=lambda: self.t, root=str(tmp_path))
    self.bench = Bench(read_us, **kw)
    self.sim_t = 0.0
    self.request: float | None = None
    self.sent: list[bytes] = []
    self.panda: dict | None = dict(PROBING)
    self.page = True
    self.ids = 0

  def command(self, cmd, age=0.0):
    self.ids += 1
    self.params.put(rp.COMMAND, {"cmd": cmd, "id": self.ids, "t": self.t - age})

  def run(self, seconds, dt=0.01):
    for _ in range(round(seconds / dt)):
      self.t += dt
      self.sim_t += dt
      if self.page:
        self.params.put(rp.PAGE, self.t)
      racing = self.params.get_bool(rp.SESSION) and self.panda == PROBING
      frames, tel = self.bench.step(self.sim_t, dt, self.request, racing)
      out = self.d.tick(frames, tel, self.panda)
      if out is not None:
        self.sent.append(out)
        raw = ((out[2] & 0x03) << 11) | (out[3] << 3) | (out[4] >> 5)
        self.request = raw / 1024 - 4.0

  @property
  def status(self):
    return self.params.get(rp.STATUS)


def test_idle_sends_nothing_and_holds_no_session(tmp_path):
  rig = Rig(tmp_path)
  rig.run(2.0)
  assert rig.sent == [] and not rig.params.get_bool(rp.SESSION)
  assert rig.status["state"] == "idle"


def test_idle_with_no_page_leaves_the_status_alone(tmp_path):
  rig = Rig(tmp_path)
  rig.page = False
  rig.run(5.0)
  first = rig.status
  rig.run(5.0)
  assert rig.status is first, "not rewritten twice a second with nobody on the page"
  rig.page = True
  rig.run(1.0)
  assert rig.status["t"] > first["t"]


def test_start_needs_the_page_and_a_fresh_command(tmp_path):
  rig = Rig(tmp_path)
  rig.page = False
  rig.command("start")
  rig.run(1.0)
  assert rig.d.state == "idle"
  rig.page = True
  rig.command("start", age=rp.COMMAND_FRESH_S + 1)   # left over from before a restart
  rig.run(1.0)
  assert rig.d.state == "idle" and rig.sent == []


@pytest.mark.parametrize("blocker,setup", [
  ("engine", lambda b: setattr(b, "rpm", 0.0)),
  ("park", lambda b: setattr(b, "gear", 4)),
  ("moving", lambda b: setattr(b, "speed", 3.0)),
  ("radar", lambda b: setattr(b, "radar", False)),
  ("mrcc", lambda b: setattr(b, "acc", True)),
])
def test_it_waits_for_the_car_and_starts_when_ready(tmp_path, blocker, setup):
  rig = Rig(tmp_path)
  setup(rig.bench)
  rig.command("start")
  rig.run(3.0)
  assert rig.params.get_bool(rp.SESSION), "the session is what puts the panda in the probe mode"
  assert (rig.status["state"], rig.status["blocker"]) == ("waiting", blocker)
  assert rig.sent == []
  rig.bench.rpm, rig.bench.gear, rig.bench.speed, rig.bench.radar, rig.bench.acc = 800.0, rp.GEAR_PARK, 0.0, True, False
  rig.run(rp.READY_S + 1.0)
  assert rig.status["state"] == "running" and rig.sent


def test_it_waits_for_the_ignition_and_the_panda(tmp_path):
  rig = Rig(tmp_path)
  rig.panda = {"mode": "noOutput", "param": 0, "errors": 0}
  rig.command("start")
  rig.run(2.0)
  assert rig.status["blocker"] == "panda" and rig.sent == []
  rig.d.car.seen.clear()
  rig.d.tick((), (), rig.panda)       # nothing on the bus: the ignition is off
  assert rig.d.blocker == "ignition"


def test_requests_are_a_moving_accel_at_the_radars_rate(tmp_path):
  rig = Rig(tmp_path)
  rig.command("start")
  rig.run(rp.READY_S + 10.0)
  n = len(rig.sent)
  assert 9.5 / rp.SEND_S <= n <= 10.5 / rp.SEND_S
  accels = []
  for f in rig.sent:
    assert len(f) == 8 and f[7] == rp.crz_info_checksum(f)
    assert not (f[4] >> 1) & 1 and not f[5] & 0x04 and not f[6] & 0x50, "no ACC_ACTIVE, no standstill bits"
    accels.append((((f[2] & 0x03) << 11) | (f[3] << 3) | (f[4] >> 5)) / 1024 - 4.0)
  assert -1.0 <= min(accels) < -0.9 and 0.9 < max(accels) <= 1.0
  assert all(a != b for a, b in itertools.pairwise(accels)), "the echo must always move"
  assert rig.status["ours_pct"] > 90


@pytest.mark.parametrize("why,act", [
  ("park", lambda r: setattr(r.bench, "gear", 4)),
  ("moving", lambda r: setattr(r.bench, "speed", 1.0)),
  ("mrcc", lambda r: setattr(r.bench, "acc", True)),
  ("engine", lambda r: setattr(r.bench, "rpm", 0.0)),
  ("panda", lambda r: setattr(r, "panda", {"mode": "silent", "param": 0, "errors": 0})),
])
def test_a_run_ends_when_the_car_is_no_longer_ready(tmp_path, why, act):
  rig = Rig(tmp_path)
  rig.command("start")
  rig.run(rp.READY_S + 3.0)
  act(rig)
  rig.run(0.05)
  sent = len(rig.sent)
  rig.run(rp.LOST_S + 1.0)
  assert len(rig.sent) == sent, "nothing is sent from the moment the car is not ready"
  assert not rig.params.get_bool(rp.SESSION)
  assert (rig.status["state"], rig.status["end"], rig.status["why"]) == ("idle", "interrupted", why)


def test_stop_and_a_closed_page_end_the_run(tmp_path):
  rig = Rig(tmp_path)
  rig.command("start")
  rig.run(rp.READY_S + 2.0)
  rig.command("stop")
  rig.run(1.0)
  assert rig.d.state == "idle" and not rig.params.get_bool(rp.SESSION) and rig.status["end"] == "stopped"
  rig.command("start")
  rig.run(rp.READY_S + 2.0)
  assert rig.d.state == "running"
  rig.page = False
  sent = None
  rig.run(page.FRESH_S + 0.5)  # the heartbeat goes stale
  sent = len(rig.sent)
  rig.run(1.0)
  assert rig.d.state == "idle" and not rig.params.get_bool(rp.SESSION) and len(rig.sent) == sent



def test_a_closed_page_reports_how_far_the_run_got_and_the_page_says_so_after_a_restart(tmp_path):
  from openpilot.sunnypilot.zoomlink import outbox
  rig = Rig(tmp_path)
  rig.command("start")
  rig.run(rp.READY_S + 30.0)
  assert rig.d.state == "running"
  rig.page = False
  rig.run(page.FRESH_S + 1.0)
  assert (rig.status["end"], rig.status["why"]) == ("stopped", "page")
  [name] = os.listdir(outbox.outbox_dir())
  body = outbox.read(os.path.join(outbox.outbox_dir(), name))["body"]
  assert body["state"] == "running" and body["run_s"] >= 30 and body["cycles"] > 0 and "turns" in body
  # going onroad stops raceprobed; the next one still says how the run ended
  d = rp.Daemon(rig.params, now=lambda: rig.t, root=str(tmp_path))
  rig.d, rig.page = d, True
  rig.run(1.0)
  assert (rig.status["end"], rig.status["why"]) == ("stopped", "page")
  assert view.card(rig.status).title == "stopped"


def test_a_process_that_died_in_a_run_says_so(tmp_path):
  rig = Rig(tmp_path)
  rig.command("start")
  rig.run(rp.COMMAND_FRESH_S + 1.0)    # the start command is old by the restart
  assert rig.status["state"] == "running"
  rig.d = rp.Daemon(rig.params, now=lambda: rig.t, root=str(tmp_path))
  rig.run(1.0)
  assert (rig.status["end"], rig.status["why"]) == ("error", "crash")


def test_a_page_hold_keeps_the_updater_off():
  from openpilot.system.manager.process_config import updater
  params = FakeParams()
  assert updater(False, params, None)
  params.put(rp.PAGE, __import__("time").monotonic())
  assert not updater(False, params, None) and not updater(True, params, None)


def test_a_panda_that_does_not_race_is_an_error(tmp_path):
  rig = Rig(tmp_path)
  rig.command("start")
  orig = rig.bench.step
  rig.bench.step = lambda t, dt, req, racing: orig(t, dt, req, False)   # old firmware: the slot never fires
  rig.run(rp.READY_S + rp.NO_RACE_S + 1.0)
  assert (rig.status["end"], rig.status["why"]) == ("error", "no_race")
  assert not rig.params.get_bool(rp.SESSION)


def test_bus_errors_end_the_run(tmp_path):
  rig = Rig(tmp_path)
  rig.command("start")
  rig.run(rp.READY_S + 2.0)
  rig.panda = dict(PROBING, errors=rp.BUS_ERRORS_MAX + 1)
  rig.bench.step = (lambda orig: lambda t, dt, req, racing: orig(t, dt, req, True))(rig.bench.step)
  rig.run(0.5)
  assert (rig.status["end"], rig.status["why"]) == ("error", "bus_errors")


def test_a_full_run_finds_the_read_and_keeps_the_result(tmp_path):
  rig = Rig(tmp_path, read_us=8930)
  rig.command("start")
  rig.run(rp.READY_S + 30.0)
  st = rig.status
  assert st["state"] == "running" and 0.0 < st["progress"] < 1.0 and st["eta_s"] > 60
  rig.run(230.0)
  st = rig.status
  assert st["state"] == "idle" and st["end"] == "done" and not rig.params.get_bool(rp.SESSION)
  r = rig.params.get(rp.RESULT)
  assert r == st["result"]
  # the run's report is queued for zoompilot, and the result names it so the card can say when it has gone
  from openpilot.sunnypilot.zoomlink import outbox
  assert outbox.queued(r["report"]) and outbox.read(os.path.join(outbox.outbox_dir(), r["report"]))["body"]["q_ms"] == 9
  assert (r["outcome"], r["q_ms"], r["covered"]) == ("read", 9, False), r
  assert r["ours_pct"] > 90
  assert [p.name for p in tmp_path.iterdir() if p.suffix == ".npz"] and (tmp_path / "last_result.json").exists()
  # a new daemon (the next offroad) still shows it
  assert rp.Daemon(rig.params, now=lambda: rig.t, root=str(tmp_path)).status(rig.t)["result"] == r


def test_telemetry_parses_pandads_message():
  raw = rp.TELEMETRY.pack(*range(1, 20), 1, 0, 1, 0)
  tel = rp.parse_telemetry(rp.TELEMETRY_MAGIC + raw)
  assert tel["seq"] == 1 and tel["sender_end"] == 7 and tel["beacon_start"] == 9
  # hold_paused stays where readers of the older layout have it; probe took a padding byte
  assert (tel["hold_due"], tel["hold_paused"], tel["probe"]) == (1, 0, 1)
  assert rp.parse_telemetry(raw) is None and rp.parse_telemetry(rp.TELEMETRY_MAGIC + raw[:-1]) is None


# ---- view
def test_the_card_tells_the_driver_what_the_run_waits_on():
  assert view.card({"t": 0, "state": "idle"}).title == "radar race test"
  assert view.buttons({"t": 0, "state": "idle"}) == [("start", True)]
  for blocker in ("ignition", "engine", "park", "moving", "radar", "mrcc", "panda"):
    c = view.card({"state": "waiting", "blocker": blocker})
    assert c.title == view.WAITING[blocker][0]
    assert view.buttons({"state": "waiting", "blocker": blocker}) == [("stop", True)]
  c = view.card({"state": "running", "progress": 0.25, "eta_s": 600})
  assert (c.title, c.sub, c.bar, c.tone) == ("testing", "25% | 10 min left", 0.25, "busy")
  assert view.card({"state": "running", "progress": 0.01}).sub == "1%"


def test_the_card_states_the_result():
  def done(**r):
    return view.card({"state": "idle", "end": "done", "result": r})
  c = done(outcome="read", q_ms=19, covered=True, read_us=18930, score=0.97)
  assert (c.title, c.tone) == ("timing ok", None) and c.detail.startswith("Read 19 (18.93 ms), fit 97%.")
  c = done(outcome="read", q_ms=9, covered=False, read_us=8930, score=0.97)
  assert (c.title, c.tone) == ("timing differs", "warn") and c.detail.startswith("Read 9 (8.93 ms), fit 97%.")
  c = done(outcome="read", q_ms=None, covered=False, read_us=11500, score=0.9)
  assert (c.title, c.tone) == ("timing differs", "warn") and c.detail.startswith("Read (11.50 ms), fit 90%.")
  assert done(outcome="takes_all", cycles=11000).title == "no lost reads"
  for why, text in view.INCONCLUSIVE.items():
    c = done(outcome="inconclusive", why=why)
    assert (c.title, c.detail, c.tone) == ("no result", text, "warn")
  # the last result stays on the card until the next run says otherwise
  assert view.card({"state": "idle", "result": {"outcome": "takes_all", "cycles": 5}}).title == "no lost reads"
  assert view.card({"state": "idle", "end": "interrupted", "why": "park", "result": {"outcome": "takes_all"}}).title == "stopped"
  assert view.card({"state": "idle", "end": "error", "why": "no_race"}).tone == "error"


def test_a_daemon_that_is_not_running_offers_nothing():
  assert view.stale(None, 100.0, 100.0 - view.START_GRACE_S - 1) and not view.stale(None, 100.0, 99.0)
  assert view.stale({"t": 100.0 - view.STALE_S - 1}, 100.0, 0.0)
  # raceprobed leaves an idle status alone with no page: an old one is not stale on the frame the page opens
  assert not view.stale({"t": 0.0}, 100.0, 99.0)
  assert view.card({"state": "running"}, True).title == "not running"
  assert view.buttons({"state": "running"}, True) == [("start", False)]
  assert view.buttons(None) == [("start", False)]


def test_every_blocker_and_ending_has_its_text():
  blockers = {"ignition", "engine", "park", "moving", "radar", "mrcc", "panda"}
  assert set(view.WAITING) == blockers == set(view.INTERRUPTED)
  assert set(view.ERRORS) == {"no_race", "no_telemetry", "bus_errors", "analysis", "crash"}
  assert set(view.INCONCLUSIVE) == {"short", "partial", "contrast", "no_echo"}


def test_the_result_card_says_whether_it_reached_zoompilot():
  r = {"outcome": "read", "q_ms": 9, "covered": False, "read_us": 8930, "score": 0.97, "report": "report-1-race_probe.json"}
  assert view.submission(r, lambda _: False, False) == view.SUBMITTED
  assert view.submission(r, lambda _: True, True) == view.SUBMITTING
  assert view.submission(r, lambda _: True, False) == view.OFFLINE
  # a result from before reports says nothing about it
  assert view.submission({"outcome": "read"}, lambda _: False, True) == ""
  assert view.submission(None, lambda _: False, True) == ""
  st = {"state": "idle", "end": "done", "result": r}
  assert view.card(st, sent=view.OFFLINE)[1::4] == ("connect wifi to submit", None)
  assert view.card(st, sent=view.SUBMITTING)[1::4] == ("submitting to zoompilot...", "busy")
  assert view.card(st).sub == ""
  c = view.card({"state": "idle", "result": {"outcome": "takes_all", "cycles": 5, "time": "t0"}}, sent=view.SUBMITTED)
  assert (c.sub, c.detail) == (view.SUBMITTED, "Every frame taken over 5 cycles. t0")


def test_leaving_park_ends_the_run_then_the_page_closes(tmp_path):
  rig = Rig(tmp_path)
  rig.run(1.0)
  assert "drive" not in rig.status and not view.closes(rig.status)
  rig.command("start")
  rig.run(rp.READY_S + 5.0)
  assert rig.status["state"] == "running"
  rig.bench.gear = 4                        # drive
  rig.run(0.3)
  assert rig.status["drive"] and not view.closes(rig.status), "the run ends first, as interrupted"
  rig.run(rp.LOST_S + 1.0)
  assert (rig.status["end"], rig.status["why"]) == ("interrupted", "park") and view.closes(rig.status)
  rig.bench.gear, rig.bench.speed = rp.GEAR_PARK, 3.0     # rolling in park reads as driving too
  rig.run(1.0)
  assert view.closes(rig.status)
