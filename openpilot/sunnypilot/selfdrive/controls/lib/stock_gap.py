"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The stock cruise's following gap on the solver's stop distance.

stock_follow's gaps are times on top of the brand's STOCK_STOP_DISTANCE, the base the stock cruise was
measured on. The solver adds STOP_DISTANCE instead (less any room radar_stop has earned), so the table
alone follows STOP_DISTANCE - STOCK_STOP_DISTANCE farther back than the stock cruise: 2 m on the Mazda
since c3b106c763 put the solver back on upstream's 6 m. StockGap gives that room back as a follow time:

  t_follow = t_stock - room / v_ego,  so the steady gap is STOP_DISTANCE - room + t_follow * v_ego
                                      = STOCK_STOP_DISTANCE + t_stock * v_ego with the room earned

As a time, the room shrinks with the planned speed along the solver's horizon, so a planned stop still
ends STOP_DISTANCE behind the lead; and it fades out as the car or any lead slows through ROOM_FADE_V,
so the stop itself and everything below a crawl are unchanged.

The room was also the buffer against a wrong, farther radar match (c3b106c763), so it is earned only
while every lead radarState reports is radar matched and agrees with the camera within
max(AGREE_TOL, AGREE_FRAC * dRel): the camera's range error grows with distance (on 000001aa/ab the
radar read a median 1.3 m and a p90 2.8 to 4.7 m farther than the camera at 20 to 60 m), and 10% is
well inside radard's own 25% match window. A radar dropout or a disagreement on the same track holds
the room for HOLD_S (p90 dropout on those drives: 1.0 s); a different track that disagrees drains it at
once. It moves at EARN_RATE and LOSE_RATE, never in one step. Replayed over 000001aa/ab steady
following: a mean 1.66 m of the 2 m earned, 70% of the time all of it. radar_stop's room counts
against it, so no lead is followed closer than the stock cruise's gap.
"""
import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import STOP_DISTANCE
from openpilot.sunnypilot.selfdrive.controls.lib.radar_stop import AGREE_TOL, sensors_agree
from openpilot.sunnypilot.selfdrive.controls.lib.stock_follow import STOCK_STOP_DISTANCE, stock_t_follow

AGREE_FRAC = 0.1  # of dRel: how much farther the radar may read than the camera, above AGREE_TOL
HOLD_S = 1.0  # s a dropout or a same-track disagreement keeps the room
EARN_RATE = 0.5  # m/s: the full 2 m in 4 s
LOSE_RATE = 1.0  # m/s: gone in 2 s
ROOM_FADE_V = (3., 6.)  # m/s of the slower of the car and its leads: none at the first, all from the second


class StockGap:
  def __init__(self, brand: str, dt: float = DT_MDL):
    self.brand = brand
    self.max_room = max(0.0, STOP_DISTANCE - STOCK_STOP_DISTANCE.get(brand, STOP_DISTANCE))
    self.dt = dt
    self.room = 0.0
    self.since_agreed = HOLD_S
    self.track = -1  # the radar track leadOne last agreed on
    self.t_follow: float | None = None

  def _agreed(self, radar_state, model_leads) -> bool:
    leads = [(lead, model_leads[i] if len(model_leads) > i else None)
             for i, lead in enumerate((radar_state.leadOne, radar_state.leadTwo)) if lead.present]
    return bool(leads) and all(sensors_agree(lead, model_lead, max(AGREE_TOL, AGREE_FRAC * lead.dRel)) for lead, model_lead in leads)

  def update(self, gap_bars: int, v_ego: float, radar_state, model_leads, stop_bonus) -> float | None:
    """The follow time for the solver, or None to keep the personality's."""
    t = stock_t_follow(self.brand, gap_bars, v_ego)
    lead = radar_state.leadOne
    if t is None or self.max_room == 0.0:
      self.room, self.since_agreed, self.t_follow = 0.0, HOLD_S, t
      return t

    if self._agreed(radar_state, model_leads):
      self.since_agreed, self.track = 0.0, lead.radarTrackId
    elif lead.present and (not lead.radar or lead.radarTrackId == self.track):
      self.since_agreed += self.dt
    else:
      self.since_agreed = HOLD_S

    target = 0.0
    if self.since_agreed < HOLD_S:
      v_slowest = min([v_ego] + [l.vLead for l in (lead, radar_state.leadTwo) if l.present])
      target = self.max_room * float(np.interp(v_slowest, ROOM_FADE_V, [0.0, 1.0]))
    self.room = min(max(target, self.room - LOSE_RATE * self.dt), self.room + EARN_RATE * self.dt)

    room = max(0.0, self.room - float(np.max(stop_bonus)))
    self.t_follow = t - room / max(v_ego, ROOM_FADE_V[0])
    return self.t_follow
