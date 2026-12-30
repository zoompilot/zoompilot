"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Which cars show the longitudinal rows at the top of Cruise, on both UIs.
"""


def longitudinal_reachable(ui_state) -> bool:
  """openpilot longitudinal control is on or one switch away: the alpha switch, or a Mazda's switch back from
  its own cruise. Before the first drive the car is unknown, so the rows show."""
  offer = ui_state.long_offer
  return ui_state.CP is None or offer.on or offer.alpha_switch or offer.stock_switch
