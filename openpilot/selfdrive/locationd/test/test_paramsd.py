import random
import numpy as np

from openpilot.common.test import OpenpilotTestCase
from openpilot.cereal import messaging
from openpilot.selfdrive.locationd.paramsd import retrieve_initial_vehicle_params
from openpilot.selfdrive.locationd.models.car_kf import CarKalman
from openpilot.common.params import Params
from opendbc.car.structs import car


def get_random_vehicle_parameters(CP):
  msg = messaging.new_message("vehicleParameters")
  msg.vehicleParameters.steerRatio = (random.random() + 0.5) * CP.steerRatio
  msg.vehicleParameters.stiffnessFactor = random.random()
  msg.vehicleParameters.angleOffsetAverageDeg = random.random()
  msg.vehicleParameters.debugFilterState.std = [random.random() for _ in range(CarKalman.P_initial.shape[0])]
  return msg


class TestParamsd(OpenpilotTestCase):
  def test_read_saved_params(self):
    params = Params()

    CP = car.CarParams(carFingerprint="HONDA_CIVIC", steerRatio=15.38)

    msg = get_random_vehicle_parameters(CP)
    params.put("LiveParametersV2", msg.to_bytes(), block=True)
    params.put("CarParamsPrevRoute", CP.to_bytes(), block=True)

    sr, sf, offset, p_init = retrieve_initial_vehicle_params(params, CP, replay=True, debug=True)
    np.testing.assert_allclose(sr, msg.vehicleParameters.steerRatio)
    np.testing.assert_allclose(sf, msg.vehicleParameters.stiffnessFactor)
    np.testing.assert_allclose(offset, msg.vehicleParameters.angleOffsetAverageDeg)
    np.testing.assert_equal(p_init.shape, CarKalman.P_initial.shape)
    np.testing.assert_allclose(np.diagonal(p_init), msg.vehicleParameters.debugFilterState.std)

  def test_changed_vehicle_model_resets_steer_ratio(self):
    params = Params()
    model = {"steerRatio": 18.1, "wheelbase": 2.7, "centerToFront": 1.1, "tireStiffnessFrontPerMass": 100., "tireStiffnessRearPerMass": 120.}
    last_CP = car.CarParams(carFingerprint="MAZDA_CX5_2022", **model)

    msg = get_random_vehicle_parameters(last_CP)
    params.put("LiveParametersV2", msg.to_bytes(), block=True)
    params.put("CarParamsPrevRoute", last_CP.to_bytes(), block=True)

    for changed in ({"steerRatio": 16.6}, {"tireStiffnessFrontPerMass": 51.8, "tireStiffnessRearPerMass": 62.2}):
      CP = car.CarParams(carFingerprint="MAZDA_CX5_2022", **{**model, **changed})
      sr, sf, offset, p_init = retrieve_initial_vehicle_params(params, CP, replay=True, debug=True)
      np.testing.assert_allclose(sr, CP.steerRatio)
      np.testing.assert_allclose(sf, 1.0)
      np.testing.assert_allclose(offset, msg.vehicleParameters.angleOffsetAverageDeg)
      assert p_init is None
      assert params.get("LiveParametersV2") is not None

    sr, _, _, p_init = retrieve_initial_vehicle_params(params, last_CP, replay=True, debug=True)
    np.testing.assert_allclose(sr, msg.vehicleParameters.steerRatio)
    assert p_init is not None
