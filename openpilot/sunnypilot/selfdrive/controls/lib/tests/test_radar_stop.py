from types import SimpleNamespace

import pytest

from openpilot.cereal import log
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import STOP_DISTANCE
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, KalmanParams, Track, get_lead
from openpilot.sunnypilot.selfdrive.controls.lib import radar_stop
from openpilot.sunnypilot.selfdrive.controls.lib.radar_stop import RadarStopBonus, sensors_agree

MAX_BONUS = radar_stop.stock_stop_bonus('mazda')


CREEP = 2.  # m/s, the car and the lead both


def lead(d_rel=10., present=True, radar=True, track_id=7, model_prob=0.9, v_lead=CREEP):
  return log.RadarState.LeadData(dRel=d_rel, present=present, radar=radar, radarTrackId=track_id, modelProb=model_prob,
                                 vLead=v_lead)


def camera(d_rel=10.):
  return SimpleNamespace(x=[d_rel + RADAR_TO_CAMERA])


def step(bonus, seconds, v_ego=CREEP, a_ego=0., one=None, two=None, model_leads=None):
  one = one if one is not None else lead()
  two = two if two is not None else lead(present=False, radar=False, track_id=-1)
  state = log.RadarState(leadOne=one, leadTwo=two)
  model_leads = model_leads if model_leads is not None else [camera(one.dRel), camera(two.dRel)]
  for _ in range(round(seconds / bonus.dt)):
    bonus.update(v_ego, a_ego, state, model_leads)


def earned():
  bonus = RadarStopBonus(MAX_BONUS)
  step(bonus, 5.)
  assert bonus.bonus[0] == MAX_BONUS
  return bonus


class TestStockStopBonus:
  def test_only_measured_brands_get_room(self):
    assert radar_stop.stock_stop_bonus('mazda') == pytest.approx(STOP_DISTANCE - 4.0)
    assert radar_stop.stock_stop_bonus('honda') == 0.0


class TestEarning:
  def test_agreed_lead_earns_slowly(self):
    bonus = RadarStopBonus(MAX_BONUS)
    step(bonus, 1.)
    assert bonus.bonus[0] == pytest.approx(radar_stop.EARN_RATE * 1.)
    assert bonus.bonus[1] == 0.0
    step(bonus, 4.)
    assert bonus.bonus[0] == MAX_BONUS

  @pytest.mark.parametrize('kwargs', [
    {'v_ego': 0.},
    {'v_ego': radar_stop.CREEP_SPEED, 'one': lead(v_lead=radar_stop.CREEP_SPEED)},
    {'one': lead(v_lead=0.)},
    {'v_ego': CREEP + radar_stop.CLOSING_TOL},
    {'a_ego': radar_stop.EARN_MIN_ACCEL},
    # route 000001a8 t=416.5: the radar matched a stopped car at 17 m, the car braking at 2.4 m/s2
    {'v_ego': 7.4, 'a_ego': -2.4, 'one': lead(d_rel=17., v_lead=-0.5)},
  ], ids=['stopped', 'above creep', 'lead stopped', 'closing', 'braking', 'late match on a stopped car'])
  def test_nothing_is_earned_outside_creep(self, kwargs):
    bonus = RadarStopBonus(MAX_BONUS)
    step(bonus, 5., **kwargs)
    assert bonus.bonus[0] == 0.0

  def test_rolls_in_behind_a_stopped_lead(self):
    bonus = RadarStopBonus(MAX_BONUS)
    step(bonus, 0.5, v_ego=1., a_ego=-1.5, one=lead(d_rel=8., v_lead=0.))
    assert bonus.bonus[0] == pytest.approx(radar_stop.ROLL_IN_RATE * 0.5)

  @pytest.mark.parametrize('kwargs', [
    {'v_ego': radar_stop.ROLL_IN_SPEED},
    {'v_ego': 1., 'one': lead(d_rel=STOP_DISTANCE - MAX_BONUS + radar_stop.ROLL_IN_MARGIN, v_lead=0.)},
  ], ids=['too fast', 'already close'])
  def test_no_roll_in(self, kwargs):
    bonus = RadarStopBonus(MAX_BONUS)
    step(bonus, 5., **{'one': lead(d_rel=8., v_lead=0.), **kwargs})
    assert bonus.bonus[0] == 0.0

  def test_the_room_is_measured_from_the_nearer_sensor(self):
    # the radar reads 1.5 m past the camera: inside the agreement, and that much less room
    bonus = RadarStopBonus(MAX_BONUS)
    step(bonus, 8., one=lead(d_rel=10.), model_leads=[camera(8.5), camera(8.5)])
    assert bonus.bonus[0] == pytest.approx(MAX_BONUS - 1.5, abs=0.01)
    # the camera reading farther costs nothing
    step(bonus, 8., one=lead(d_rel=10.), model_leads=[camera(12.), camera(12.)])
    assert bonus.bonus[0] == pytest.approx(MAX_BONUS, abs=0.01)

  def test_it_fades_above_creep(self):
    bonus = earned()
    step(bonus, 1., v_ego=10., one=lead(v_lead=10.))
    assert bonus.bonus[0] == pytest.approx(MAX_BONUS - radar_stop.EARN_RATE * 1.)
    step(bonus, 1., v_ego=10., one=lead(v_lead=10.))
    assert bonus.bonus[0] == pytest.approx(0.0, abs=1e-9)

  @pytest.mark.parametrize('kwargs', [
    {'v_ego': 0., 'one': lead(v_lead=0.)},
    {'v_ego': 1., 'a_ego': -2., 'one': lead(v_lead=0.)},
  ], ids=['stopped', 'braking to the stop'])
  def test_stopping_holds_what_was_earned(self, kwargs):
    bonus = earned()
    step(bonus, 10., **kwargs)
    assert bonus.bonus[0] == MAX_BONUS

  def test_unmeasured_brand_earns_nothing(self):
    bonus = RadarStopBonus(0.0)
    step(bonus, 5.)
    assert list(bonus.bonus) == [0.0, 0.0]

  def test_leads_earn_apart(self):
    bonus = RadarStopBonus(MAX_BONUS)
    step(bonus, 5., two=lead(d_rel=30., track_id=8, radar=False))
    assert list(bonus.bonus) == [MAX_BONUS, 0.0]


class TestLosing:
  @pytest.mark.parametrize('one', [
    lead(radar=False, track_id=-1),  # camera only
    lead(present=False),
    lead(model_prob=0.0),  # radard's low speed override: radar only
    lead(track_id=8),  # another radar track
    lead(d_rel=10. + radar_stop.AGREE_TOL + 0.1),  # the radar puts it farther than the camera does
  ], ids=['camera only', 'no lead', 'radar only', 'new track', 'radar farther'])
  def test_any_failed_check_loses_it_fast(self, one):
    bonus = earned()
    model_leads = [camera(10.), camera(10.)]
    step(bonus, 0.25, one=one, model_leads=model_leads)
    # never in one step
    assert bonus.bonus[0] == pytest.approx(MAX_BONUS - radar_stop.LOSE_RATE * 0.25)
    step(bonus, 0.25, one=one, model_leads=model_leads)
    assert bonus.bonus[0] == pytest.approx(0.0, abs=1e-9)

  def test_agreed_is_the_owning_track_with_both_sensors(self):
    bonus = earned()
    assert bonus.agreed == [True, False]
    step(bonus, 0.05, one=lead(track_id=8))  # agrees with the camera, but the room is another track's
    assert bonus.agreed == [False, False]
    step(bonus, 0.05, one=lead(d_rel=10. + radar_stop.AGREE_TOL + 0.1), model_leads=[camera(10.), camera(10.)])
    assert bonus.agreed == [False, False]

  def test_loses_it_while_stopped_too(self):
    bonus = earned()
    step(bonus, 0.6, v_ego=0., one=lead(radar=False, track_id=-1))
    assert bonus.bonus[0] == 0.0

  def test_radar_closer_than_the_camera_still_agrees(self):
    bonus = earned()
    step(bonus, 2., model_leads=[camera(14.), camera(14.)])
    assert bonus.bonus[0] == MAX_BONUS

  def test_a_new_track_drains_then_earns_from_zero(self):
    bonus = earned()
    step(bonus, 0.5, one=lead(track_id=8))
    assert bonus.bonus[0] == pytest.approx(0.0, abs=1e-9)
    step(bonus, 1., one=lead(track_id=8))
    # within a frame: the drain can end one frame late on float residue
    assert bonus.bonus[0] == pytest.approx(radar_stop.EARN_RATE * 1., abs=radar_stop.EARN_RATE * bonus.dt + 1e-9)

  def test_a_new_track_after_a_dropout_still_drains(self):
    bonus = earned()
    step(bonus, 0.1, one=lead(radar=False, track_id=-1))
    # 0.4 m went in the dropout, the rest drains on the new track
    step(bonus, 0.4, one=lead(track_id=8))
    assert bonus.bonus[0] == pytest.approx(0.0, abs=1e-9)

  def test_the_same_track_after_a_dropout_earns_back(self):
    bonus = earned()
    step(bonus, 0.1, one=lead(radar=False, track_id=-1))
    step(bonus, 1.)
    assert bonus.bonus[0] == MAX_BONUS


class TestRadardContract:
  def test_low_speed_override_lead_never_agrees(self):
    # radard's low speed override hands over the closest radar track with the default modelProb of 0;
    # that 0 is what keeps it from earning the room, so pin it here
    track = Track(5, 0., KalmanParams(DT_MDL))
    track.update(3., 0., 0., 0.)
    vision = log.ModelDataV2.LeadDataV3(x=[11.5] * 6, xStd=[1.] * 6, y=[0.] * 6, yStd=[1.] * 6, v=[0.] * 6, vStd=[1.] * 6,
                                        a=[0.] * 6, aStd=[1.] * 6, prob=0.9)
    radar_lead = log.RadarState.LeadData(**get_lead(0., True, {5: track}, vision, 0., 0.9, None, None))
    assert radar_lead.radar and radar_lead.dRel == pytest.approx(3.)
    assert not sensors_agree(radar_lead, camera(3.))
