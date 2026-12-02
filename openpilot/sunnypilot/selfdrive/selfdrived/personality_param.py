"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import threading

from openpilot.common.params import Params

KEY = "LongitudinalPersonality"


class PersonalityParam:
  """LongitudinalPersonality between selfdrived's loop and its params thread.

  Upstream's loop writes a distance button step with a non-blocking put while the params thread
  reads the param every 0.1 s and assigns it straight back. A read that lands before the async
  write does hands the old personality back for a cycle. Here the params thread does the write
  itself, before its next read, and a read that began before the latest step is dropped."""

  def __init__(self, params: Params):
    self.params = params
    self._lock = threading.Lock()
    self._pending: int | None = None  # a step not yet written
    self._steps = 0
    self._read: int | None = None  # the last read no step has overtaken

  def put(self, personality: int) -> None:
    """selfdrived's loop: a button step. Written by the next sync()."""
    with self._lock:
      self._pending = personality
      self._steps += 1
      self._read = None

  def get(self, personality: int) -> int:
    """selfdrived's loop: the param as last read, or the loop's own value while a step is unwritten."""
    read = self._read
    return personality if read is None else read

  def sync(self) -> None:
    """The params thread: write a pending step, then read the param."""
    with self._lock:
      pending, steps = self._pending, self._steps
    if pending is not None:
      self.params.put(KEY, pending, block=True)
      with self._lock:
        if self._steps == steps:
          self._pending = None
    value = self.params.get(KEY, return_default=True)
    with self._lock:
      if self._steps == steps:
        self._read = value
