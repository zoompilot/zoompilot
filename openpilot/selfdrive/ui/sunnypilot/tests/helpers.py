"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Helpers the tici and mici settings tests share; the window and params
fixtures are in ../conftest.py.
"""


def wait_until(condition, timeout: float = 2.0):
  """The panels write with a non-blocking put(), which lands on a background thread."""
  import time
  deadline = time.monotonic() + timeout
  while not condition():
    assert time.monotonic() < deadline, "timed out"
    time.sleep(0.005)


def render(widget, width: int = 800, height: int = 600):
  """Drive one frame through Widget.render, which calls _update_state."""
  import raylib_nb as rl
  return widget.render(rl.Rectangle(0, 0, width, height))


def touch(draw, x: float, y: float, pressed: bool = False, released: bool = False, ago: float = 0.0):
  """One frame with one touch event in it, made `ago` seconds back."""
  import time
  from unittest import mock
  from openpilot.system.ui.lib.application import MouseEvent, MousePos, gui_app
  event = MouseEvent(MousePos(x, y), 0, pressed, released, not released, time.monotonic() - ago)
  with mock.patch.object(gui_app, "_mouse_events", [event]):
    draw()


class Drawn:
  """What a frame draws, to find text that is cut, covered or over the edge. Text is measured as it is drawn: its ink, not its line."""

  def __init__(self, monkeypatch):
    import raylib_nb as rl
    from openpilot.system.ui.lib.text_measure import measure_text_cached
    self.texts: list[tuple] = []
    self.pictures: list[tuple] = []
    text, ex, pro = rl.draw_text_ex, rl.draw_texture_ex, rl.draw_texture_pro

    def draw_text(font, t, pos, size, spacing, color):
      m = measure_text_cached(font, t, size, spacing)
      self.texts.append((t, pos.x, pos.y + 0.17 * m.y, pos.x + m.x, pos.y + (0.96 if set(t) & set("gjpqy,") else 0.82) * m.y))
      text(font, t, pos, size, spacing, color)

    def draw_ex(tex, pos, rotation, scale, color):
      self.pictures.append((pos.x, pos.y, pos.x + tex.width * scale, pos.y + tex.height * scale))
      ex(tex, pos, rotation, scale, color)

    def draw_pro(tex, src, dst, origin, rotation, color):
      if abs(src.width) >= tex.width and abs(src.height) >= tex.height:      # a piece of a texture is a card's background
        self.pictures.append((dst.x - origin.x, dst.y - origin.y, dst.x - origin.x + dst.width, dst.y - origin.y + dst.height))
      pro(tex, src, dst, origin, rotation, color)
    for name, f in (("draw_text_ex", draw_text), ("draw_texture_ex", draw_ex), ("draw_texture_pro", draw_pro)):
      monkeypatch.setattr(rl, name, f)

  def wrong(self, draw, want: list[str], area: tuple[float, float, float, float]) -> list[str]:
    """Draw one frame: what is wrong with its text in area (x0, y0, x1, y1). want: what must be there in full."""
    self.texts.clear()
    self.pictures.clear()
    draw()

    def meets(p, q):
      return p[0] < q[2] and p[2] > q[0] and p[1] < q[3] and p[3] > q[1]

    def inside(p, q):
      return p[0] >= q[0] - 1 and p[2] <= q[2] + 1 and p[1] >= q[1] - 1 and p[3] <= q[3] + 1
    seen = [d for d in self.texts if d[0].strip() and meets(d[1:], area)]
    have = "".join("".join(d[0] for d in seen).split())
    bad = [f"cut or missing: {t!r}" for t in want if "".join(t.split()) not in have]
    for i, (t, *box) in enumerate(seen):
      if not inside(box, area):
        bad.append(f"off the edge: {t!r} {[round(v) for v in box]}")
      bad += [f"touches a picture: {t!r}" for p in self.pictures if meets(box, p) and not inside(box, p)]
      bad += [f"overlaps: {t!r} and {u!r}" for u, *other in seen[:i] if len(t) > 1 and len(u) > 1 and meets(box, other)]
    return bad


def jetlink_status(**fields):
  """jetlink's snapshot as the UI's params pass takes it, nothing to show unless
  a field says so. A link turned on reads as USB unless the mode is given."""
  from jetlink.openpilot import Status
  base = {'enabled': False, 'mode': 'usb' if fields.get('enabled') else 'off', 'transport': 'USB', 'present': False,
          'port': None, 'ready': False, 'reason': None, 'progress': None, 'model': None, 'default_model': None}
  return Status(**{**base, **fields})
