"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

zoompilot's managed processes, applied to process_config's list by one call.
"""
import glob
import os
import time

from opendbc.car.structs import car
from openpilot.common.hardware import PC
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.system.manager.process import ManagerProcess, NativeProcess, PythonProcess

from openpilot.sunnypilot import jetlink_adapter

AUDIO_PROCESSES = ("micd", "soundd")
ENCODER_PROCESSES = ("encoderd", "stream_encoderd")


class RestartMixin(ManagerProcess):
  """In front of PythonProcess or NativeProcess: manager starts the process
  again after it dies, where start() leaves a proc that has exited in place
  for good.

  One that dies within QUICK_DEATH of its start never got that far (an
  import error, a raise before the owner's loop, a second owner stepping
  aside for a live one), so the next start waits BACKOFF, doubling to
  BACKOFF_MAX, rather than forking manager twice a second for a whole drive.
  One that ran longer is started again on the next loop, and so is one that
  manager itself stopped (shutting_down) but had not reaped yet."""
  QUICK_DEATH = 10.0
  BACKOFF = 10.0
  BACKOFF_MAX = 300.0

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.started_at = 0.0
    self.backoff = 0.0
    self.next_start = 0.0

  def now(self) -> float:
    return time.monotonic()

  def start(self) -> None:
    now = self.now()
    if self.proc is not None and self.proc.exitcode is not None:
      if not self.shutting_down:  # else manager asked for this exit (a non-blocking stop): not a crash
        self.died(now - self.started_at, now)
      super().stop()  # reaps it, logs the exit code and clears proc
    if self.proc is None:
      if now < self.next_start:
        return
      self.started_at = now
    super().start()

  def died(self, lifetime: float, now: float) -> None:
    self.back_off(lifetime, now)
    if self.backoff:
      cloudlog.warning(f"{self.name} died {lifetime:.1f} s after it started, starting it again in {self.backoff:.0f} s")

  def back_off(self, lifetime: float, now: float) -> None:
    if lifetime < self.QUICK_DEATH:
      self.backoff = min(self.BACKOFF_MAX, 2 * self.backoff or self.BACKOFF)
      self.next_start = now + self.backoff
    else:
      self.backoff = 0.0


class RestartingPythonProcess(RestartMixin, PythonProcess):
  """For jetlinkd, which holds the USB gadget for as long as the link is on;
  jetlink's owner adopts what a dead one left and holds a crash loop back
  itself."""


class AudioProcess(RestartingPythonProcess):
  """micd and soundd: started once the sound card exists, which a slow boot can
  register 30 s after manager wants them, longer than their stream retry waits.
  Until then, and through a restart's backoff, they report shouldBeRunning with
  nothing running, so processNotRunning keeps openpilot from engaging silently."""
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.wanted = False

  @staticmethod
  def sound_card_present() -> bool:
    return PC or bool(glob.glob("/dev/snd/pcmC*"))

  def start(self) -> None:
    if self.proc is None and not self.sound_card_present():
      self.wanted = True
      return
    super().start()
    self.wanted = True

  def stop(self, *args, **kwargs):
    self.wanted = False
    return super().stop(*args, **kwargs)

  def get_process_state_msg(self):
    state = super().get_process_state_msg()
    if self.wanted and self.proc is None:
      state.name = self.name
      state.shouldBeRunning = True
    return state


class CrashRestartMixin(RestartMixin):
  """For a process the driver misses at once. The first death is followed by a
  start in the same manager pass; the backoff begins with the next one, if it
  comes within QUICK_DEATH of that start. A stop by manager ends the count, so
  a new drive does not wait out the last one's. Every death manager did not
  ask for is an error event."""
  QUICK_DEATH = 60.0
  REPORT_MISSING: bool  # whether shouldBeRunning stays set while it is dead or waiting, which is processNotRunning

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.wanted = False
    self.restarted = False

  def start(self) -> None:
    proc = self.proc
    super().start()
    if self.proc is not None and self.proc is not proc:
      self.started_at = self.now()  # after the stop of an earlier one, which can block for seconds
    self.wanted = True

  def stop(self, *args, **kwargs):
    if self.proc is not None and self.proc.exitcode is not None and not self.shutting_down:
      self.log_death(self.now() - self.started_at)  # died just before manager stopped wanting it
    self.wanted = self.restarted = False
    self.backoff = self.next_start = 0.0
    return super().stop(*args, **kwargs)

  def died(self, lifetime: float, now: float) -> None:
    if self.restarted:
      self.back_off(lifetime, now)
    self.restarted = True
    self.log_death(lifetime)

  def log_death(self, lifetime: float) -> None:
    assert self.proc is not None
    cloudlog.event("process died", name=self.name, exit_code=self.proc.exitcode, lifetime=lifetime, restart_in=self.backoff, error=True)

  def get_process_state_msg(self):
    state = super().get_process_state_msg()
    if not state.running:
      state.shouldBeRunning = self.REPORT_MISSING and self.wanted
    return state


class UIProcess(CrashRestartMixin, PythonProcess):
  """The driver is told that the screen is gone, even when the next ui starts
  before managerState could show it: one message after each death reports it
  missing. selfdrived soft-disables on that and recovers with the next."""
  REPORT_MISSING = True

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.report_death = False
    self.death_reported = False  # it died between the pass and the message, which showed it

  def died(self, lifetime: float, now: float) -> None:
    super().died(lifetime, now)
    self.report_death = not self.death_reported
    self.death_reported = False

  def stop(self, *args, **kwargs):
    self.report_death = self.death_reported = False
    return super().stop(*args, **kwargs)

  def get_process_state_msg(self):
    state = super().get_process_state_msg()
    if self.report_death:
      state.running = False
      state.shouldBeRunning = True
      self.report_death = False
    elif self.proc is not None and not state.running:
      self.death_reported = True
    return state


class EncoderProcess(CrashRestartMixin, NativeProcess):
  REPORT_MISSING = False  # losing video must not disengage or block engaging


def use_github_runner(started: bool, params: Params, CP: car.CarParams) -> bool:
  return not started and not PC and params.get_bool("EnableGithubRunner") and (
    not params.get_bool("NetworkMetered") and not params.get_bool("GithubRunnerSufficientVoltage"))


def always(started: bool, params: Params, CP: car.CarParams) -> bool:
  return True


def restarting(p: ManagerProcess) -> ManagerProcess:
  """The same process in the class that starts it again, for the ones that have one."""
  if isinstance(p, PythonProcess) and p.name in AUDIO_PROCESSES:
    return AudioProcess(p.name, p.module, p.should_run, enabled=p.enabled)
  if isinstance(p, PythonProcess) and p.name == "ui" and not PC:  # on a PC closing the window ends it
    return UIProcess(p.name, p.module, p.should_run, enabled=p.enabled)
  if isinstance(p, NativeProcess) and p.name in ENCODER_PROCESSES:
    return EncoderProcess(p.name, p.cwd, p.cmdline, p.should_run, enabled=p.enabled)
  return p


def extend_procs(procs: list[ManagerProcess]) -> list[ManagerProcess]:
  """process_config's list with micd, soundd, ui and the encoders in their
  restarting classes, jetlinkd beside the model manager, zoomlinkd, and the
  GitHub runner at the end."""
  procs = [restarting(p) for p in procs]

  # runs onroad too: jetlinkd holds the USB gadget open for as long as the link
  # is enabled. A gadget whose owner exits leaves the bus, and that is the
  # unplug at every ignition edge this arrangement removes
  jetlinkd = RestartingPythonProcess(jetlink_adapter.OWNER, jetlink_adapter.__name__, jetlink_adapter.should_run)
  at = next((i + 1 for i, p in enumerate(procs) if p.name == "models_manager"), len(procs))
  procs.insert(at, jetlinkd)

  # sends the install-base check-in, reports and picked drives to zoompilot's server whenever there is a connection
  procs.append(PythonProcess("zoomlinkd", "openpilot.sunnypilot.zoomlink.zoomlinkd", always, enabled=not PC))

  if os.path.exists("../../../release/ci/github_runner.sh"):
    procs.append(NativeProcess("github_runner_start", "release/ci", ["./github_runner.sh", "start"], use_github_runner))
  return procs
