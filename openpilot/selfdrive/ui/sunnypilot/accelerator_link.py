"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The user's say over the Jetlink setting, shared by the mici and tici models panels:
Off, USB (a Jetson, a Linux PC or a Mac) or iOS (an iPhone), stored as an
index into the adapter's MODES. The small model is picked as ever: manager
runs whichever modeld that bundle needs and the link joins it, so the setting
never changes which modeld runs. Everything else here reads ui_state.jetlink,
the snapshot the params pass takes, and what the models panels say of the big
models jetlink runs.
"""
import re
import time
from dataclasses import dataclass

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot import jetlink_adapter
from openpilot.sunnypilot.jetlink_adapter import KEYS, MODES
from openpilot.system.ui.lib.multilang import tr

LINK_MODE_TITLES = {"off": "Off", "usb": "USB", "ios": "iOS"}


def link_mode() -> str:
  """The setting as stored, one of MODES: the panel shows it even when
  jetlink cannot run, so a link that will not start can be turned off."""
  index = ui_state.params.get(KEYS.link, return_default=True)
  return MODES[index] if isinstance(index, int) and 0 <= index < len(MODES) else "off"


def link_toggle_meaningful() -> bool:
  """Offered wherever jetlink is checked out, as the chestnut slot is offered
  whether or not a board is fitted, except beside a chestnut, which runs the
  big model itself; and while the setting is on, whatever else. Presence
  cannot be the gate: with the link off there is no gadget for a Jetson to
  enumerate, so the toggle that turns it on would wait for the thing it enables."""
  if link_mode() != "off":
    return True
  return not ui_state.chestnut_present and ui_state.jetlink is not None


def link_status() -> str:
  """One line under the toggle: what is on the comma's USB-C port right now.

  jetlink knows a Jetson, or a phone, and the transport says which. Below that
  only the CC pin speaks: it says a cable with a host behind it is plugged in,
  not what the host is. Empty where the kernel does not expose it, rather
  than claiming an empty port.
  """
  jetlink = ui_state.jetlink
  if link_mode() == "wifi":
    # set over SSH, with no button of its own: the one place the panels say it
    return tr("Jetlink over {}, set over SSH.").format(jetlink.transport if jetlink is not None else "Wi-Fi")
  port = jetlink.port_state if jetlink is not None else None
  if port == "connected":
    return f"{tr('Jetlink connected:')} {jetlink.transport}."
  return {"empty": tr("Nothing on the USB port."), "device": tr("A device is on the USB port.")}.get(port, "")


def big_model_progress() -> tuple[str, float, str] | None:
  """(stage, 0..1, message) while jetlink is working, else None. The message
  is carried because a stage like "waiting for jetlink" has no meaningful fraction,
  and it names the cable once jetlink counts enough link drops to blame it"""
  jetlink = ui_state.jetlink
  progress = jetlink.progress if jetlink is not None else None
  if not progress:
    return None
  stage = str(progress.get('stage', ''))
  if stage in ('', 'ready'):
    return None
  msg = tr(str(progress.get('msg', '')))
  if drops := progress.get('drops'):
    # on iOS the phone app is the other suspect
    hint = tr("check cable or app") if jetlink.mode == 'ios' else tr("check cable")
    msg = tr("{}, {} ({} drops)").format(msg, hint, drops)
  return stage, float(progress.get('frac', 0.0)), msg


@dataclass(frozen=True)
class BigModelTask:
  """What the models card says while jetlink gets the pick ready, in the shape the
  small model's download has: a verb, the model, a bar and one short line."""
  title: str              # the verb, the card's header: one word that fits at 48 px
  name: str               # the pick, undated
  detail: str             # one short line: numbers, or the one thing to do
  frac: float | None      # the bar, None where there is nothing to measure
  tone: str               # 'busy' shimmers, 'warn' amber, 'error' red


# a catalog name's build date, " (November 3, 2026)"
_DATED = re.compile(r"\s*\([A-Za-z]+ \d{1,2}, \d{4}\)$")


def undated(name: str) -> str:
  """A catalog name without its build date: the picker's folders group and order
  the models already, and the date wraps a mici button to three lines."""
  return _DATED.sub("", name)


# stages whose fraction is bytes moved, for the speed and time left
_TRANSFERS = ('download', 'upload')
_BUILD_CODES = ('patch', 'parse', 'convert', 'compile', 'build')


class _Rate:
  """Bytes a second over one transfer, from the fraction's ticks: jetlink reports
  whole percents, so the rate is a smoothed slope, reset when the transfer changes."""
  SMOOTH = 0.3

  def __init__(self):
    self.key = None
    self.last: tuple[float, float] | None = None
    self.speed = 0.0

  def update(self, key, done: float) -> float:
    now = time.monotonic()
    if key != self.key or self.last is None or done < self.last[1]:
      self.key, self.last, self.speed = key, (now, done), 0.0
      return 0.0
    t0, d0 = self.last
    if done > d0 and now > t0:
      inst = (done - d0) / (now - t0)
      self.speed = inst if self.speed == 0.0 else self.speed + self.SMOOTH * (inst - self.speed)
      self.last = (now, done)
    elif now - t0 > 10.0:
      self.speed = 0.0   # nothing for ten seconds: stalled, whatever the last slope said
    return self.speed


_rate = _Rate()


def _minutes(seconds: float) -> str:
  return tr("{} min").format(round(seconds / 60)) if seconds >= 90 else tr("{} s").format(max(1, round(seconds)))


def _transfer_line(frac: float, total_mb: int | None, speed: float) -> str:
  parts = [f"{frac * 100:.0f}%"]
  if speed > 0:
    mbps = speed / 2 ** 20
    parts.append(f"{mbps:.1f} MB/s" if mbps < 10 else f"{mbps:.0f} MB/s")
    if total_mb:
      parts.append(_minutes(total_mb * 2 ** 20 * (1 - frac) / speed))
  elif total_mb:
    parts.append(f"{total_mb} MB")
  return " | ".join(parts)


# the comma's own download (jetlink's fetch record) while it moves bytes, and while it waits
_FETCH_ACTIVE = ('downloading', 'verifying', 'retrying')
_FETCH_WAITING = ('waiting_wifi', 'offline', 'failed')


def fetch_state() -> str | None:
  """The comma's own download of the pick: its record's state, or None."""
  jetlink = ui_state.jetlink
  record = getattr(jetlink, 'fetch', None) if jetlink is not None else None
  return str(record.get('state')) if isinstance(record, dict) and record.get('state') else None


def _fetch_task(record: dict, name: str) -> BigModelTask:
  state = str(record.get('state'))
  got, total = int(record.get('got') or 0), int(record.get('total') or 0)
  frac = min(1.0, got / total) if total else 0.0
  if state == 'downloading':
    parts = [f"{frac * 100:.0f}%"]
    if (speed := float(record.get('speed') or 0)) > 0:
      mbps = speed / 2 ** 20
      parts.append(f"{mbps:.1f} MB/s" if mbps < 10 else f"{mbps:.0f} MB/s")
      if record.get('eta_s') is not None:
        parts.append(_minutes(float(record['eta_s'])))
    elif total:
      parts.append(f"{total >> 20} MB")
    return BigModelTask(tr("downloading"), name, " | ".join(parts), frac, 'busy')
  if state == 'verifying':
    return BigModelTask(tr("checking"), name, f"{frac * 100:.0f}%", frac, 'busy')
  if state == 'retrying':
    return BigModelTask(tr("retrying"), name, tr("again in {}").format(_minutes(record.get('retry_s') or 0)), frac, 'warn')
  if state == 'waiting_wifi':
    return BigModelTask(tr("paused"), name, tr("waiting for wi-fi"), frac if frac > 0 else None, 'warn')
  if state == 'offline':
    return BigModelTask(tr("paused"), name, tr("no internet"), frac if frac > 0 else None, 'warn')
  return BigModelTask(tr("failed"), name, tr("tries again soon"), None, 'error')


def big_model_task() -> BigModelTask | None:
  """The card's say while the pick is on its way to the Jetson, else None.

  The comma's own download comes first while it moves bytes: onroad it is the
  only thing happening to the pick. Then the provisioning run's or the join's
  step, by its progress code, which names the step, rather than its message,
  which is a sentence for a wider screen. Then a download that waits, then a
  pick that is downloaded and only waits for the Jetson."""
  jetlink = ui_state.jetlink
  if jetlink is None:
    return None
  name = undated(jetlink.model or "").lower()
  record = getattr(jetlink, 'fetch', None)
  fetching = fetch_state()
  if fetching in _FETCH_ACTIVE:
    return _fetch_task(record, name)
  progress = jetlink.progress
  stage = str(progress.get('stage', '')) if progress else ''
  if stage in ('', 'ready') or (stage == 'waiting' and fetching in _FETCH_WAITING):
    if fetching in _FETCH_WAITING:
      return _fetch_task(record, name)
    if getattr(jetlink, 'downloaded', False):
      return BigModelTask(tr("downloaded"), name, tr("builds when parked") if ui_state.started else tr("sends to jetson"),
                          1.0, 'busy')
    return None
  code = str(progress.get('code') or stage)
  frac = float(progress.get('frac', 0.0))
  args = progress.get('args') or {}
  drops = progress.get('drops') or 0

  if stage in _TRANSFERS and code in ('downloading', 'download', 'upload'):
    total_mb = args.get('total_mb')
    speed = _rate.update((code, name), frac * (total_mb or 0) * 2 ** 20) if total_mb else 0.0
    # 'download' is the Jetson fetching it itself, 'downloading' the comma: the same step to the driver
    return BigModelTask(tr("sending") if code == 'upload' else tr("downloading"), name, _transfer_line(frac, total_mb, speed),
                        frac, 'busy')
  if code == 'download_stalled':
    return BigModelTask(tr("retrying"), name, tr("again in {}").format(_minutes(args.get('retry_s', 0))), frac, 'warn')
  if code == 'download_failed':
    return BigModelTask(tr("paused"), name, tr("tries again soon"), None, 'warn')
  if code in _BUILD_CODES:
    eta = args.get('eta_s')
    line = f"{frac * 100:.0f}%" + (f" | {_minutes(eta)}" if eta else "")
    return BigModelTask(tr("building"), name, line, frac, 'busy')
  if code in ('load', 'warm'):
    return BigModelTask(tr("loading"), name, tr("on jetson"), None, 'busy')
  if code == 'waiting_for_host' and getattr(jetlink, 'downloaded', False):
    code = 'downloaded_waiting_host'   # the comma's own download finished since the run said so
  if code == 'waiting_for_host':
    return BigModelTask(tr("waiting"), name, tr("turn on the jetson"), None, 'warn')
  if code in ('waiting_wifi', 'offline'):
    return BigModelTask(tr("paused"), name, tr("waiting for wi-fi") if code == 'waiting_wifi' else tr("no internet"), None, 'warn')
  if code == 'downloaded_waiting_host':
    return BigModelTask(tr("downloaded"), name, tr("builds when jetson is on"), 1.0, 'warn')
  if code == 'reconnecting' or drops:
    hint = tr("check cable or app") if jetlink.mode == 'ios' else tr("check cable")
    return BigModelTask(tr("reconnecting"), name, f"{hint} | {drops}x" if drops else hint, None, 'warn')
  if code == 'ready_waiting_window':
    return BigModelTask(tr("ready"), name, tr("re-engage to switch"), None, 'busy')
  if code in ('connecting', 'finding_model'):
    return BigModelTask(tr("connecting"), name, tr("to jetson"), None, 'busy')
  if stage == 'failed':
    return BigModelTask(tr("failed"), name, tr("tries again soon"), None, 'error')
  return BigModelTask(tr(stage), name, tr(str(progress.get('msg', ''))), frac if frac > 0 else None, 'busy')


def cancel_target() -> str | None:
  """The ref to go back to when an install is cancelled: the model the Jetson
  built last, which drives until the pick is ready. None without one, or
  with nothing being installed."""
  jetlink = ui_state.jetlink
  if jetlink is None or ui_state.chestnut_present or big_model_task() is None:
    return None
  return getattr(jetlink, 'standin_ref', None)


def standin_model() -> str | None:
  """The big model jetlink drives while the pick is still being downloaded or
  built: the last one the Jetson built. None with a chestnut fitted."""
  return None if ui_state.chestnut_present else getattr(ui_state.jetlink, 'standin', None)


def big_model_note(ref: str, name: str = "") -> str | None:
  """What jetlink says of one big model for the picker's list: the step it is on
  for the pick being installed, else built on the Jetson, or downloaded to the
  comma. None with a chestnut fitted."""
  if ui_state.chestnut_present or ui_state.jetlink is None:
    return None
  task = big_model_task()
  if task is not None and name and undated(name).lower() == task.name:
    return f"{task.title} {task.frac * 100:.0f}%" if task.frac else task.title
  return {'ready': tr("ready on Jetson"), 'downloaded': tr("downloaded")}.get(jetlink_adapter.model_state(ref))
