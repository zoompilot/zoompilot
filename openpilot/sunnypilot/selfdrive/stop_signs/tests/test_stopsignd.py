"""stopsignd's pieces that don't need onnxruntime or the model: messages, confirming, camera turns, frames."""
import numpy as np

from openpilot.sunnypilot.selfdrive.stop_signs import stopsignd as s


def test_messages_round_trip():
  assert not s.parse(s.payload([]))
  assert s.parse(s.payload([(0.7, (10, 20, 40, 60))]))
  raw = s.payload([(0.734, (10, 20, 40, 60))])
  assert raw == bytes((s.VERSION, 1, 73, 10))
  assert not s.parse(bytes((s.VERSION + 1, 1, 73, 10)))  # another version is ignored
  assert not s.parse(b'')


def test_one_unsure_sighting_is_not_a_sign():
  c = s.Confirm()
  assert not c.update(0.5, 0.0)             # one red octagon, not sure (a truck's sticker)
  assert not c.update(0.0, 0.5)
  assert c.update(0.5, 1.0)                 # seen again within the window: a sign
  c = s.Confirm()
  c.update(0.5, 0.0)
  assert not c.update(0.5, 3.0)             # too far apart


def test_one_sure_sighting_is_a_sign():
  # drive 0000000f, 458.5 s: 0.88 once, then the sign left the narrow camera's view
  assert s.Confirm().update(0.88, 0.0)
  assert not s.Confirm().update(0.69, 0.0)


def test_cameras_take_turns_until_one_sees_a_sign():
  t = s.Turns()
  assert [t.pick(0.0, s.CAMS) for _ in range(6)] == ['narrow', 'narrow', 'wide'] * 2  # the narrow one sees further
  t.result('narrow', True, False, 1.0)      # narrow spotted one: it keeps looking
  assert [t.pick(1.2, s.CAMS) for _ in range(3)] == ['narrow'] * 3
  t.result('narrow', True, True, 1.5)       # confirmed: back to turns
  assert {t.pick(1.6, s.CAMS) for _ in range(3)} == {'narrow', 'wide'}
  assert t.pick(0.0, ['wide']) == 'wide'    # no narrow camera: wide only
  assert t.pick(0.0, []) is None


def test_nv12_frames_shrink_to_rgb():
  w, h, stride = 1928, 1208, 2048
  uv_offset = stride * h
  data = np.zeros(uv_offset + stride * h // 2, np.uint8)
  data[:uv_offset] = 120                    # mid grey
  data[uv_offset:] = 128
  rgb = s.nv12_to_rgb(data, w, h, stride, uv_offset)
  assert rgb.dtype == np.uint8 and rgb.shape[2] == 3
  assert 416 <= rgb.shape[1] <= 720 and rgb.shape[0] == len(range(0, h, 4))  # about SHRINK_W, at least YOLOX's 416
  assert np.allclose(rgb, (120 - 16) * 1.164, atol=1)  # grey stays grey


def test_find_stop_signs_reads_yolox_output():
  out = np.zeros((len(s.GRID), 85), np.float32)
  i = 100                                   # one cell, a confident stop sign, 40 px tall at scale 1
  out[i, 4], out[i, 5 + s.STOP_CLASS] = 0.9, 0.9
  out[i, 2:4] = np.log(40.0 / s.STRIDE[i, 0])
  found = s.find_stop_signs(out, 1.0, 416)
  assert len(found) == 1 and abs(found[0][0] - 0.81) < 1e-6
  assert not s.find_stop_signs(out, 1.0, 416 * 100)  # too small for the picture: far away
  out[i, 5 + s.STOP_CLASS] = 0.3            # unsure
  assert not s.find_stop_signs(out, 1.0, 416)
