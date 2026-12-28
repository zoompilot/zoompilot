"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The cost of torqued's restore: the points load in bulk, with the result of the per-point loop, and
before the process goes real-time.
"""
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.locationd import torqued
from openpilot.selfdrive.locationd.torqued import MIN_BUCKET_POINTS, MIN_POINTS_TOTAL, POINTS_PER_BUCKET, STEER_BUCKET_BOUNDS, TorqueBuckets
from openpilot.sunnypilot.selfdrive.locationd.tests.speed_dep_helpers import make_cache, make_cp

EDGES = sorted({x for bounds in STEER_BUCKET_BOUNDS for x in bounds})


def _buckets(points_per_bucket=POINTS_PER_BUCKET):
  return TorqueBuckets(x_bounds=STEER_BUCKET_BOUNDS, min_points=MIN_BUCKET_POINTS.tolist(), min_points_total=MIN_POINTS_TOTAL,
                       points_per_bucket=points_per_bucket, rowsize=3)


def _loop_load(buckets, points):
  """the per-point loop load_points replaces"""
  for point in points:
    buckets.add_point(*point)


def _random_points(rng, n):
  """steer past both ends of the buckets, on every edge and a rounding step either side of it, NaN and inf"""
  special = np.array([*EDGES, *np.nextafter(EDGES, -1), *np.nextafter(EDGES, 1), np.nan, np.inf, -np.inf, 0.0, -0.0])
  steer = np.where(rng.random(n) < 0.2, rng.choice(special, n), rng.uniform(-0.6, 0.6, n))
  lat_accel = np.where(rng.random(n) < 0.02, np.nan, rng.normal(size=n))
  return np.column_stack([steer, lat_accel]).tolist()


def _assert_same(actual, expected):
  assert list(actual.buckets) == list(expected.buckets)
  for bounds, queue in expected.buckets.items():
    got = actual.buckets[bounds].arr
    np.testing.assert_array_equal(got, queue.arr)
    assert got.dtype == queue.arr.dtype and got.shape == queue.arr.shape


def test_load_is_not_point_by_point(monkeypatch):
  # 8 full speed bins took 2 to 4 s of CPU on the device that way
  def add_point(*args):
    raise AssertionError("point by point")

  monkeypatch.setattr(TorqueBuckets, "add_point", add_point)
  buckets = _buckets()
  buckets.load_points([[0.05, 1.0], [0.15, 2.0]])
  assert len(buckets) == 2


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("maxlen", (1, 7, 50, POINTS_PER_BUCKET))
@pytest.mark.parametrize("sizes", ((0,), (1,), (300,), (3000,), (200, 0, 3000), (3000, 90, 1), (30, 30, 30)))
def test_load_matches_the_loop(seed, maxlen, sizes):
  rng = np.random.default_rng(seed)
  bulk, loop = _buckets(maxlen), _buckets(maxlen)
  for n in sizes:  # each load after the first appends to buckets that already hold points
    points = _random_points(rng, n)
    bulk.load_points(points)
    _loop_load(loop, points)
    _assert_same(bulk, loop)
  # and learning goes on from the same state
  for point in _random_points(rng, 100):
    bulk.add_point(*point)
    loop.add_point(*point)
  _assert_same(bulk, loop)


def test_full_buckets_keep_the_last_points():
  steer = np.concatenate([np.full(2 * POINTS_PER_BUCKET, (lo + hi) / 2) for lo, hi in STEER_BUCKET_BOUNDS])
  points = np.column_stack([steer, np.arange(len(steer))])
  bulk, loop = _buckets(), _buckets()
  bulk.load_points(points.tolist())
  _loop_load(loop, points.tolist())
  _assert_same(bulk, loop)
  assert [len(q) for q in bulk.buckets.values()] == [POINTS_PER_BUCKET] * len(STEER_BUCKET_BOUNDS)


def test_loaded_buckets_own_their_points():
  points = np.array(_random_points(np.random.default_rng(0), 500))
  buckets = _buckets(20)
  buckets.load_points(points)
  before = buckets.get_points()
  points[:] = 0.0
  np.testing.assert_array_equal(buckets.get_points(), before)
  arrays = [q.arr for q in buckets.buckets.values()]
  assert all(a.flags.owndata and a.base is None and a.flags.writeable for a in arrays)


def test_malformed_points_raise():
  # the caller drops the cache on it, as it did on the loop's TypeError
  with pytest.raises((TypeError, ValueError)):
    _buckets().load_points([[0.1, 0.2, 0.3], [0.1, 0.2, 0.3]])


def test_main_goes_real_time_after_the_restore(fake_params, monkeypatch):
  """Restoring at real-time priority kept the kernel off its core for seconds, and the video encoder died of it."""
  class Done(Exception):
    pass

  class FakeSubMaster:
    def __init__(self, *args, **kwargs):
      pass

    def update(self):
      calls.append("loop")
      raise Done

  calls = []
  build, load = torqued.TorqueEstimator.__init__, TorqueBuckets.load_points

  def record_build(self, *args, **kwargs):
    build(self, *args, **kwargs)
    calls.append("built")

  def record_load(self, points):
    calls.append("load")
    load(self, points)

  cp_bytes = make_cp().to_bytes()
  for key in ("CarParams", "LiveTorqueCarParams"):
    fake_params.put(key, cp_bytes)
  fake_params.put("LiveTorqueParameters", make_cache().to_bytes())
  monkeypatch.setattr(torqued.messaging, "PubMaster", lambda *args: None)
  monkeypatch.setattr(torqued.messaging, "SubMaster", FakeSubMaster)
  monkeypatch.setattr(torqued, "config_realtime_process", lambda cores, priority: calls.append(("realtime", cores, priority)))
  monkeypatch.setattr(torqued.TorqueEstimator, "__init__", record_build)
  monkeypatch.setattr(TorqueBuckets, "load_points", record_load)

  with pytest.raises(Done):
    torqued.main()
  assert calls == ["load", "built", ("realtime", [0, 1, 2, 3], 5), "loop"]


def test_main_caches_once_a_minute(fake_params, monkeypatch):
  """Every 240 frames was every 12 s, each a quarter of a second at real-time priority, the first on the frame after
  the restore."""
  class Done(Exception):
    pass

  class FakeSubMaster:
    frame = -1
    updated: dict = {}

    def __init__(self, *args, **kwargs):
      pass

    def update(self):
      self.frame += 1
      if self.frame == 150 * 20:
        raise Done
      frames.append(self.frame)

    def all_checks(self):
      return False

  frames, writes = [], []
  fake_params.put("CarParams", make_cp().to_bytes())
  monkeypatch.setattr(torqued.messaging, "PubMaster", lambda *args: SimpleNamespace(send=lambda *a: None))
  monkeypatch.setattr(torqued.messaging, "SubMaster", FakeSubMaster)
  monkeypatch.setattr(torqued, "config_realtime_process", lambda *args: None)
  monkeypatch.setattr(torqued.TorqueEstimator, "get_msg", lambda self, **kwargs: None)
  monkeypatch.setattr(torqued, "write_cache", lambda *args: writes.append(frames[-1]))
  with pytest.raises(Done):
    torqued.main()
  assert writes == [60 * 20, 120 * 20]


def test_a_short_drive_leaves_an_old_cache_with_its_own_car(fake_params):
  """A cache from before LiveTorqueCarParams, a changed tune, and a drive that ends before the first write: the next
  start must not take the old cache for this car's."""
  old, new = make_cp(friction=0.1), make_cp(friction=0.2)
  fake_params.put("LiveTorqueParameters", make_cache().to_bytes())
  fake_params.put("CarParamsPrevRoute", old.to_bytes())
  torqued.keep_cache_car_params(fake_params)
  fake_params.put("CarParamsPrevRoute", new.to_bytes())
  torqued.keep_cache_car_params(fake_params)
  assert torqued.cache_car_params(fake_params) == old.to_bytes()
