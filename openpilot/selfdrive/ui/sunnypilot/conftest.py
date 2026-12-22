"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import pytest


@pytest.fixture(scope="module")
def gui(request):
  """A hidden raylib window and an isolated params dir, once per module: widgets need
  textures. A module picks the big or the mici UI by setting BIG before its imports."""
  import raylib_nb as rl
  from openpilot.common.prefix import OpenpilotPrefix

  with OpenpilotPrefix():
    rl.set_config_flags(rl.FLAG_WINDOW_HIDDEN)
    from openpilot.system.ui.lib.application import gui_app
    gui_app.init_window(request.module.__name__.rsplit(".", 1)[-1], fps=30)
    yield gui_app
    gui_app.close()


@pytest.fixture
def params(gui):
  """Isolated params for the UI, in the module's window (big or mici)."""
  from openpilot.common.params import Params
  from openpilot.selfdrive.ui.ui_state import ui_state

  p = Params()
  ui_state.params = p
  # on device update_params() runs every frame before anything draws, so attributes it
  # sets (always_offroad, screensaver_enabled, ...) exist by render time. Without this a
  # layout reading one of them fails in the test for a reason the device never sees.
  ui_state.update_params()
  return p


@pytest.fixture
def mazda_car(params, monkeypatch):
  """Put a Mazda on file as the last start left it, with the car's longitudinal settings, and have the UI read
  them as its params pass does. The module shares one params dir, so the settings are cleared after."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.sunnypilot.selfdrive.car.tests.fakes import mazda_cp

  keys = ("MazdaAlphaLong", "MazdaStockCruise", "MazdaRadarMode", "AlphaLongitudinalEnabled")

  def put(settings=None, **car):
    for key in keys:
      params.remove(key)
    for key, value in (settings or {}).items():
      params.put(key, value, block=True)
    # through monkeypatch, so what the params pass derives from the car is put back with it
    for name in ("CP", "long_offer", "has_longitudinal_control"):
      monkeypatch.setattr(ui_state, name, mazda_cp(**car) if name == "CP" else getattr(ui_state, name))
    ui_state.update_long_offer()
    return ui_state.CP

  yield put
  for key in keys:
    params.remove(key)
