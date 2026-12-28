"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import unittest

from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.modeld_v2.helpers import _unlinked


class TestLoadCache(OpenpilotTestCase):
  def test_what_a_run_linked_is_left_out(self):
    # on a comma it is gpu buffers, which tinygrad does not pickle: the cache was never written and every start rebuilt the model
    from tinygrad import Tensor, TinyJit
    jit = TinyJit(lambda x: (x * 2 + 1).realize())
    if not hasattr(jit, 'free_intermediates') or not hasattr(jit, 'run'):
      raise unittest.SkipTest("this tinygrad's CapturedJit leaves them out itself")
    x = Tensor([1., 2., 3.]).realize()
    for _ in range(3):
      jit(x=x)
    assert jit._linked is not None

    stored = _unlinked(jit.run)
    assert stored.__self__._linked is None and stored.__self__.captured is jit.captured
    assert jit._linked is not None  # the one in use keeps its own
    assert stored([x.uop], {}).tolist() == [3., 5., 7.]

  def test_another_capture_is_stored_as_it_is(self):
    captured = object()
    assert _unlinked(captured) is captured


if __name__ == "__main__":
  unittest.main()
