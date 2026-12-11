"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A closer stop behind a lead that both the radar and the camera see, on brands whose stock radar cruise
was measured stopping closer than upstream's STOP_DISTANCE.

Upstream stops STOP_DISTANCE behind every lead, and that stays the default: a camera-only lead, an
unmeasured brand and any failed check all land on it. A lead earns the brand's room under it (the
bonus, which moves the lead's obstacle back in long_mpc) only while every check holds:

- radard matched it to a radar track and the camera sees it. radard's low speed override can pick a
  radar track the camera never confirmed; that lead never earns the bonus.
- the radar puts it no more than AGREE_TOL farther than the camera does. radard accepts a match
  anywhere within max(5 m, 25%) of the camera's distance, so a match to a farther object would
  otherwise spend the room the bonus takes away.
- it is the radar track it has been. A new track is a new object: what the old one earned drains
  away before the new one earns any.

The bonus is earned slowly and only while moving, so a match that arrives late never pulls the stop
point in under a stopped car, and it goes quickly, never in one step, on any failed check.
"""
import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import STOP_DISTANCE
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA
from openpilot.sunnypilot.selfdrive.controls.lib.stock_follow import STOCK_STOP_DISTANCE

# Radar distance minus camera distance a lead may show and still earn the bonus, m. Equal to the
# Mazda bonus: the radar may claim no more extra room than the bonus gives away. Over 97 h of Mazda
# logs the radar reads a median 0.2 m farther than the camera under 15 m, and 99.5% of engaged
# frames below 3 m/s pass (99.3% at standstill).
AGREE_TOL = 2.0
MIN_MODEL_PROB = 0.5  # radard's own bar for a camera lead
# The rates and the speed floor, replayed over 600 logged Mazda segments: 47 of 52 stops behind a radar
# lead arrive with the full bonus (38 at 0.5 m/s and a 1 m/s floor, which stop-and-go creep rarely
# passes). The bonus held at a disagreement only on its way out, never past 0.5 s.
EARN_RATE = 1.0  # m/s: the full 2 m takes 2 s of agreement
LOSE_RATE = 4.0  # m/s: gone in 0.5 s
EARN_MIN_SPEED = 0.3  # m/s: below this an earned bonus holds but nothing more is earned


def stock_stop_bonus(brand: str) -> float:
  """The room under STOP_DISTANCE a brand's stock radar cruise stops in, 0 where none was measured."""
  return max(0.0, STOP_DISTANCE - STOCK_STOP_DISTANCE.get(brand, STOP_DISTANCE))


def sensors_agree(lead, model_lead) -> bool:
  if model_lead is None or not (lead.present and lead.radar and lead.modelProb > MIN_MODEL_PROB):
    return False
  return lead.dRel - (model_lead.x[0] - RADAR_TO_CAMERA) < AGREE_TOL


class RadarStopBonus:
  def __init__(self, max_bonus: float, dt: float = DT_MDL):
    self.max_bonus = max_bonus
    self.dt = dt
    self.bonus = np.zeros(2)
    # the radar track each lead's room belongs to; another track takes it over only once it has drained
    self.owners = [-1, -1]

  def update(self, v_ego: float, radar_state, model_leads) -> np.ndarray:
    """Steps the room of radarState's leadOne and leadTwo against modelV2.leadsV3."""
    if self.max_bonus == 0.0:
      return self.bonus
    for i, lead in enumerate((radar_state.leadOne, radar_state.leadTwo)):
      track = lead.radarTrackId if lead.present and lead.radar else -1
      if self.bonus[i] == 0.0 and track >= 0:
        self.owners[i] = track
      model_lead = model_leads[i] if len(model_leads) > i else None

      if track != self.owners[i] or not sensors_agree(lead, model_lead):
        target, rate = 0.0, LOSE_RATE
      elif v_ego > EARN_MIN_SPEED:
        target, rate = self.max_bonus, EARN_RATE
      else:
        continue
      step = rate * self.dt
      self.bonus[i] = min(max(target, self.bonus[i] - step), self.bonus[i] + step)
    return self.bonus
