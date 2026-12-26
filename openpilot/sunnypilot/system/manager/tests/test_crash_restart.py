"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

ui, encoderd and stream_encoderd come back after they die: with real children, then the backoff and
the state messages on a fake clock.
"""
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from openpilot.common.hardware import PC
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.manager.process import NativeProcess, PythonProcess, ensure_running
from openpilot.system.manager.process_config import always_run, managed_processes
from openpilot.sunnypilot.system.manager import processes
from openpilot.sunnypilot.system.manager.processes import AudioProcess, EncoderProcess, RestartingPythonProcess, UIProcess

CRASHES = "def main():\n  raise SystemExit(3)\n"
RUNS = "import time\n\ndef main():\n  time.sleep(60)\n"


def run_pass(p, wanted=True):
  ensure_running([p], wanted, None, None)


def only_wanted(started, params, CP):
  return started


def wait_for(condition):
  end = time.monotonic() + 30.
  while not condition():
    assert time.monotonic() < end
    time.sleep(0.01)


def wait_dead(proc):
  wait_for(lambda: proc.exitcode is not None)


class RecordEvents(OpenpilotTestCase):
  def setup_method(self):
    self.events = []
    self._fixture("monkeypatch").setattr(processes.cloudlog, "event", lambda event, **kwargs: self.events.append((event, kwargs)))


class TestRealProcesses(RecordEvents):
  def python_process(self, source):
    # the children are spawned on a Mac: they import it from the path they inherit
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    Path(folder.name, "fake_child.py").write_text(source)
    sys.path.insert(0, folder.name)
    self.addCleanup(sys.path.remove, folder.name)
    p = UIProcess("fake_ui", "fake_child", only_wanted)
    self.addCleanup(p.stop)
    return p

  def native_process(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.up = Path(folder.name, "up")
    p = EncoderProcess("fake_encoderd", ".", ["sh", "-c", ': > "$0"; exec sleep 60', str(self.up)], only_wanted)
    self.addCleanup(p.stop)
    return p

  def wait_up(self):
    """past its start-up, where a SIGINT can get lost"""
    wait_for(self.up.exists)
    self.up.unlink()

  def test_killed_python_process_is_back_in_one_pass(self):
    p = self.python_process(RUNS)
    run_pass(p)
    first = p.proc
    os.kill(first.pid, signal.SIGKILL)
    wait_dead(first)
    run_pass(p)
    assert p.proc is not None and p.proc.pid != first.pid and p.proc.is_alive()
    assert [(name, e["name"], e["exit_code"]) for name, e in self.events] == [("process died", "fake_ui", -signal.SIGKILL)]
    assert self.events[0][1]["error"] and 0. <= self.events[0][1]["lifetime"] < 10.

  def test_crashing_python_process_backs_off(self):
    p = self.python_process(CRASHES)
    run_pass(p)
    for _ in range(2):
      wait_dead(p.proc)
      run_pass(p)
    assert p.proc is None and p.backoff == 10.
    assert [e["exit_code"] for _, e in self.events] == [3, 3]
    for _ in range(5):
      run_pass(p)
    assert p.proc is None and len(self.events) == 2

  def test_killed_native_process_is_back_in_one_pass(self):
    p = self.native_process()
    run_pass(p)
    first = p.proc
    os.kill(first.pid, signal.SIGKILL)
    wait_dead(first)
    run_pass(p)
    assert p.proc is not None and p.proc.pid != first.pid and p.proc.is_alive()
    assert [(name, e["name"], e["exit_code"]) for name, e in self.events] == [("process died", "fake_encoderd", -signal.SIGKILL)]

  def test_a_stop_is_not_a_death(self):
    p = self.native_process()
    run_pass(p)
    self.wait_up()
    run_pass(p, False)
    # a second onroad before the stop was reaped
    run_pass(p)
    self.wait_up()
    assert p.proc is not None and p.proc.is_alive()
    run_pass(p, False)
    wait_dead(p.proc)
    run_pass(p, False)
    assert p.proc is None and not self.events

  def test_dead_while_not_wanted_stays_dead(self):
    p = self.native_process()
    run_pass(p)
    os.kill(p.proc.pid, signal.SIGKILL)
    wait_dead(p.proc)
    for _ in range(3):
      run_pass(p, False)
    assert p.proc is None
    assert [e["exit_code"] for _, e in self.events] == [-signal.SIGKILL]  # still an unasked death


class FakeClock:
  """Children that never fork, on a clock set by hand."""
  t = 1000.
  starts = 0

  def now(self) -> float:
    return self.t

  def run_for(self, seconds, exit_code=1):
    """time passes, and with an exit code the process dies at the end of it"""
    self.t += seconds
    if exit_code is not None:
      self.proc.exitcode = exit_code


class FakeUI(FakeClock, UIProcess):
  pass


class FakeEncoder(FakeClock, EncoderProcess):
  pass


def fake_start(self):
  if self.shutting_down:
    self.stop()
  if self.proc is None:
    self.starts += 1
    proc = SimpleNamespace(exitcode=None, pid=self.starts)
    proc.is_alive = lambda: proc.exitcode is None
    self.proc = proc


def fake_stop(self, retry=True, block=True, sig=None):
  if self.proc is None:
    return
  if not block and self.proc.exitcode is None:
    self.shutting_down = True
    return
  self.proc = None
  self.shutting_down = False


class TestBackoff(RecordEvents):
  def setup_method(self):
    monkeypatch = self._fixture("monkeypatch")
    self.events = []
    monkeypatch.setattr(processes.cloudlog, "event", lambda event, **kwargs: self.events.append((event, kwargs)))
    for cls in (PythonProcess, NativeProcess):
      monkeypatch.setattr(cls, "start", fake_start)
      monkeypatch.setattr(cls, "stop", fake_stop)

  @staticmethod
  def fakes():
    return FakeUI("fake", "openpilot.fake", only_wanted), FakeEncoder("fake", ".", ["fake"], only_wanted)

  def assert_waits(self, p, seconds):
    run_pass(p)
    assert p.proc is None
    p.t += seconds - 0.125
    run_pass(p)
    assert p.proc is None
    p.t += 0.125
    run_pass(p)
    assert p.proc is not None

  def test_first_death_is_immediate_then_the_wait_doubles_to_the_cap(self):
    for p in self.fakes():
      run_pass(p)
      p.run_for(9.875)  # encoderd's watchdog fires about here on a start-up hang
      run_pass(p)
      assert p.proc is not None and p.starts == 2
      for wait in (10., 20., 40., 80., 160., 300., 300.):
        p.run_for(59.875)
        self.assert_waits(p, wait)

  def test_a_long_run_clears_the_count(self):
    for p in self.fakes():
      run_pass(p)
      p.run_for(1.)
      run_pass(p)
      for wait in (10., 20.):
        p.run_for(1.)
        self.assert_waits(p, wait)
      p.run_for(60.125)
      starts = p.starts
      run_pass(p)
      assert p.starts == starts + 1  # the first death again
      p.run_for(1.)
      self.assert_waits(p, 10.)

  def test_long_runs_are_always_restarted_at_once(self):
    for p in self.fakes():
      run_pass(p)
      for n in range(5):
        p.run_for(3600.)
        run_pass(p)
        assert p.starts == n + 2

  def test_every_death_is_logged_once(self):
    for p in self.fakes():
      self.events.clear()
      run_pass(p)
      for lifetime, exit_code in ((300., -11), (5., 1), (7., 0)):
        p.run_for(lifetime, exit_code)
        for _ in range(3):
          run_pass(p)
        p.t = max(p.t, p.next_start)
        run_pass(p)
      assert [name for name, _ in self.events] == ["process died"] * 3
      assert [(e["name"], e["exit_code"], round(e["lifetime"], 1), e["error"]) for _, e in self.events] == [
        ("fake", -11, 300., True), ("fake", 1, 5., True), ("fake", 0, 7., True)]

  def test_no_restart_while_not_wanted_and_a_new_drive_starts_clean(self):
    for p in self.fakes():
      run_pass(p)
      for _ in range(2):
        p.run_for(1.)
        run_pass(p)
      assert p.proc is None and p.backoff == 10.
      starts = p.starts
      for _ in range(100):
        p.t += 1.
        run_pass(p, False)
      assert p.starts == starts
      # wanted again: at once, with the first death free
      run_pass(p)
      p.run_for(1.)
      run_pass(p)
      assert p.proc is not None and p.starts == starts + 2

  def test_lifetime_counts_from_a_restart_after_an_unreaped_stop(self):
    for p in self.fakes():
      self.events.clear()
      run_pass(p)
      p.run_for(3600., None)
      run_pass(p, False)
      assert p.shutting_down
      run_pass(p)
      p.run_for(2.)
      run_pass(p)
      assert [e["lifetime"] for _, e in self.events] == [2.]

  def test_encoder_is_never_reported_missing(self):
    _, p = self.fakes()
    run_pass(p)
    state = p.get_process_state_msg()
    assert state.running and state.shouldBeRunning
    p.run_for(1.)
    state = p.get_process_state_msg()  # dead, not reaped yet: died between the pass and the message
    assert not state.running and not state.shouldBeRunning and state.exitCode == 1
    run_pass(p)
    p.run_for(1.)
    run_pass(p)
    state = p.get_process_state_msg()  # waiting
    assert p.proc is None and not state.running and not state.shouldBeRunning and state.name == "fake"

  def test_ui_is_reported_missing_while_it_is(self):
    p, _ = self.fakes()
    run_pass(p)
    p.run_for(1.)
    state = p.get_process_state_msg()
    assert not state.running and state.shouldBeRunning
    run_pass(p)
    p.run_for(1.)
    run_pass(p)
    state = p.get_process_state_msg()
    assert p.proc is None and not state.running and state.shouldBeRunning and state.name == "fake"
    run_pass(p, False)
    assert not p.get_process_state_msg().shouldBeRunning
    run_pass(p)
    run_pass(p, False)  # asked to stop, not dead yet
    assert not p.get_process_state_msg().shouldBeRunning


  def test_ui_reports_each_death_in_one_message(self):
    p, encoder = self.fakes()

    def missing(p):
      state = p.get_process_state_msg()
      return not state.running and state.shouldBeRunning

    run_pass(p)
    assert not missing(p)
    for _ in range(3):
      p.run_for(100.)  # restarted in the pass that finds it dead
      run_pass(p)
      assert p.proc is not None and p.proc.is_alive()
      assert [missing(p) for _ in range(3)] == [True, False, False]

    # died after the pass: that message showed it, the next one is normal
    p.run_for(100.)
    assert missing(p)
    run_pass(p)
    assert not missing(p)
    # and the one after that is reported again
    p.run_for(100.)
    run_pass(p)
    assert [missing(p) for _ in range(2)] == [True, False]

    # waiting: missing until it is back
    p.run_for(1.)
    run_pass(p)
    assert p.proc is None and all(missing(p) for _ in range(3))
    p.t = p.next_start
    run_pass(p)
    assert p.proc is not None and not missing(p)

    # a stop drops a report that was not sent
    p.run_for(100.)
    run_pass(p)
    run_pass(p, False)
    assert not missing(p)

    run_pass(encoder)
    encoder.run_for(100.)
    run_pass(encoder)
    assert not missing(encoder) and encoder.get_process_state_msg().running


class TestManagedProcesses(OpenpilotTestCase):
  def test_only_these_restart(self):
    expected = {
      "encoderd": EncoderProcess, "stream_encoderd": EncoderProcess,
      "micd": AudioProcess, "soundd": AudioProcess, "jetlinkd": RestartingPythonProcess,
    } | ({} if PC else {"ui": UIProcess})
    assert {name: type(p) for name, p in managed_processes.items() if isinstance(p, processes.RestartMixin)} == expected
    for name in ("card", "controlsd", "selfdrived", "pandad"):
      assert type(managed_processes[name]) is PythonProcess, name

  def test_only_the_class_changed(self):
    encoderd, stream = (managed_processes[name] for name in ("encoderd", "stream_encoderd"))
    assert (encoderd.cwd, encoderd.cmdline, encoderd.enabled) == ("openpilot/system/loggerd", ["./encoderd"], True)
    assert (stream.cwd, stream.cmdline, stream.enabled) == ("openpilot/system/loggerd", ["./encoderd", "--stream"], True)

  def test_ui_restarts_on_a_device_only(self):
    # closing the window on a PC must not bring it back
    stock = PythonProcess("ui", "openpilot.selfdrive.ui.ui", always_run)
    monkeypatch = self._fixture("monkeypatch")
    monkeypatch.setattr(processes, "PC", True)
    assert processes.restarting(stock) is stock
    monkeypatch.setattr(processes, "PC", False)
    ui = processes.restarting(stock)
    assert type(ui) is UIProcess
    assert (ui.name, ui.module, ui.should_run, ui.enabled) == (stock.name, stock.module, always_run, True)
