#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

stopsignd: confirms stop signs with the comma's own road cameras, for Stop Sign Assist.

The driving model slows for stop signs but never says it saw one, so Stop Sign Assist infers a sign from the shape of
the plan (a crawl it pulls away from). The model also crawls for things that aren't stop signs (a driveway it can't
pick a path through), and that looks the same. With Confirm Stop Signs on (StopSignCamera), a sign's full stop is only
braked for once this has seen a stop sign.

Adapted from eyezenheim2/openpilot's stopsignd (planted_steering2_yolo, MIT): YOLOX-Nano (Apache 2.0, Megvii; COCO
class 11 is a stop sign) run with onnxruntime on the narrow and wide road cameras in turn, a few frames a second on
two CPU threads, below openpilot's own processes. A sign counts once it's seen, close enough, in HITS_NEEDED checked
frames within HIT_WINDOW s (a red octagon on one frame can be a truck's sticker); the camera that spots it keeps
looking until then. Each check sends one message on SERVICE: bytes (VERSION, stop sign 0/1, score %, box height / 4).
It never starts or adds a stop: it only lets Stop Sign Assist brake for one the model already plans.

No setup: turning Confirm Stop Signs on starts this, and the first time it downloads what it needs into /data/stop_signs
(the model, 3.6 MB, from YOLOX's GitHub release; onnxruntime, ~25 MB, from PyPI, unpacked from its wheel: the comma's
Python has no pip, and running a model needs nothing from onnxruntime's other dependencies). Both are pinned and checked
against their SHA-256. StopSignCameraStatus says how it's going, for the settings screen. On a PC:
  python -m openpilot.sunnypilot.selfdrive.stop_signs.stopsignd setup
Check pictures (PNG/JPEG frames, e.g. from a drive's qcamera.ts) without the car:
  python -m openpilot.sunnypilot.selfdrive.stop_signs.stopsignd check frame1.png frame2.png ...
Live: /dev/shm/stopsign_status.json has the mode, ms per check, the last confirmed sign and recent sightings.
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

PARAM = "StopSignCamera"
SERVICE = 'customReservedRawData1'
VERSION = 1
STATUS_PARAM = "StopSignCameraStatus"
DATA_DIR = Path('/data/stop_signs')
MODEL_URL = 'https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx'
MODEL_SHA256 = 'c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d'
MODEL_PATH = DATA_DIR / 'yolox_nano.onnx'
ORT_VERSION = '1.32.0'
ORT_SHA256 = {  # the wheels tested; other Pythons/machines are checked against PyPI's own digest
  ('cp312', 'aarch64'): 'e36c187006e7a7c8b8d6d57f1a209dd63f52430dca6c282b177718ad6b841054',
  ('cp312', 'x86_64'): '99e1074c4b2197accd5073052a465361be17b89c093b8ffb6e6bd8f986c52df8',
}
ORT_DIR = DATA_DIR / f'onnxruntime-{ORT_VERSION}'
RETRY_S = 60.0
STATUS_PATH = Path('/dev/shm/stopsign_status.json')

SIZE = 416                 # YOLOX-Nano's input
STOP_CLASS = 11            # COCO 'stop sign'
MIN_SCORE = 0.45
MIN_BOX_FRAC = 0.025       # box height / picture height: close enough to be the sign we're stopping for
NMS_IOU = 0.45
HITS_NEEDED, HIT_WINDOW = 2, 2.5  # sightings within this many seconds (a check is ~0.45 s on the comma)...
STRONG_SCORE = 0.7         # ...or one this sure. A sign at the roadside can be in the narrow camera's view for one
                           # check (drive 0000000f, 458.5 s: 0.88 once at 66 ft, then out of frame to the left; waiting
                           # for a second sighting confirmed it 32 ft out at 16 mph, too late to stop gently)
NARROW_SHARE = 2           # of every 3 checks go to the narrow camera: it sees a sign from farther away
CHECK_HZ = 4.0
SHRINK_W = 640             # frames are shrunk to about this wide before YOLOX (its input is 416 anyway)
THREADS = 2
SEEN_KEEP = 10
CAMS = ('narrow', 'wide')


# ------------------------------------------------------------------------------------------------- detection
def letterbox(rgb: np.ndarray, size: int = SIZE) -> tuple[np.ndarray, float]:
  """YOLOX's input: the picture scaled to fit size x size (top-left), padded with 114, BGR, CHW float32."""
  from PIL import Image
  h, w = rgb.shape[:2]
  r = min(size / h, size / w)
  nw, nh = int(round(w * r)), int(round(h * r))
  img = np.asarray(Image.fromarray(rgb).resize((nw, nh), Image.BILINEAR))
  out = np.full((size, size, 3), 114, np.uint8)
  out[:nh, :nw] = img
  return np.ascontiguousarray(out[:, :, ::-1].transpose(2, 0, 1)[None]).astype(np.float32), r


def _grids(size: int = SIZE) -> tuple[np.ndarray, np.ndarray]:
  grids, strides = [], []
  for s in (8, 16, 32):
    n = size // s
    yv, xv = np.meshgrid(np.arange(n), np.arange(n), indexing='ij')
    grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
    strides.append(np.full((n * n, 1), s))
  return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)


GRID, STRIDE = _grids()


def _nms(boxes: np.ndarray, scores: np.ndarray, iou: float = NMS_IOU) -> list[int]:
  order, keep = list(np.argsort(-scores)), []
  while order:
    i = order.pop(0)
    keep.append(i)
    rest = []
    for j in order:
      xx0, yy0 = max(boxes[i, 0], boxes[j, 0]), max(boxes[i, 1], boxes[j, 1])
      xx1, yy1 = min(boxes[i, 2], boxes[j, 2]), min(boxes[i, 3], boxes[j, 3])
      inter = max(0.0, xx1 - xx0) * max(0.0, yy1 - yy0)
      union = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1]) + (boxes[j, 2] - boxes[j, 0]) * (boxes[j, 3] - boxes[j, 1]) - inter
      if inter / max(union, 1e-6) < iou:
        rest.append(j)
    order = rest
  return keep


def find_stop_signs(out: np.ndarray, ratio: float, img_h: int, min_score: float = MIN_SCORE,
                    min_box_frac: float = MIN_BOX_FRAC) -> list[tuple[float, tuple[int, int, int, int]]]:
  """YOLOX's raw output (3549 x 85) -> [(score, (x0, y0, x1, y1))] of stop signs big enough to be close, best first."""
  scores = out[:, 4] * out[:, 5 + STOP_CLASS]
  keep = np.where(scores >= min_score)[0]
  if not len(keep):
    return []
  xy = (out[keep, :2] + GRID[keep]) * STRIDE[keep]
  wh = np.exp(np.clip(out[keep, 2:4], -10, 10)) * STRIDE[keep]
  boxes = np.concatenate((xy - wh / 2, xy + wh / 2), 1) / ratio
  s = scores[keep]
  found = []
  for i in _nms(boxes, s):
    x0, y0, x1, y1 = (int(v) for v in boxes[i])
    if y1 - y0 >= min_box_frac * img_h:
      found.append((float(s[i]), (x0, y0, x1, y1)))
  return sorted(found, reverse=True)


class Detector:
  def __init__(self, path: Path | None = None, threads: int = THREADS):
    path = path or MODEL_PATH
    ort = import_onnxruntime()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads  # the driving model and the rest of openpilot keep the other cores
    self.sess = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
    self.input = self.sess.get_inputs()[0].name

  def detect(self, rgb: np.ndarray) -> list[tuple[float, tuple[int, int, int, int]]]:
    x, r = letterbox(rgb)
    out = self.sess.run(None, {self.input: x})[0][0]
    return find_stop_signs(out, r, rgb.shape[0])


# ------------------------------------------------------------------------------------------------- confirming
class Confirm:
  """A stop sign in HITS_NEEDED checked frames within HIT_WINDOW s, or once at STRONG_SCORE."""
  def __init__(self, needed: int = HITS_NEEDED, window: float = HIT_WINDOW, strong: float = STRONG_SCORE):
    self.needed, self.window, self.strong = needed, window, strong
    self.hits: list[float] = []

  def update(self, seen, now: float) -> bool:
    """seen: the best stop sign's score this check (0 or False for none)."""
    self.hits = [t for t in self.hits if now - t <= self.window]
    if seen:
      self.hits.append(now)
    return bool(seen) and (float(seen) >= self.strong or len(self.hits) >= self.needed)


class Turns:
  """The cameras take turns, one frame a check, the narrow one NARROW_SHARE of every 3; once one sees a stop sign it keeps
  looking until the sign is confirmed or HIT_WINDOW passes (whoever spots it gets the second look too)."""
  def __init__(self, cams=CAMS, hold: float = HIT_WINDOW):
    self.cams, self.hold = tuple(cams), hold
    self.order = ('narrow',) * NARROW_SHARE + ('wide',) * (3 - NARROW_SHARE)
    self.i = 0
    self.locked: str | None = None
    self.locked_until = 0.0

  def pick(self, now: float, available) -> str | None:
    cams = [c for c in self.cams if c in available]
    if not cams:
      return None
    if self.locked in cams and now < self.locked_until:
      return self.locked
    self.locked = None
    order = [c for c in self.order if c in cams] or cams
    cam = order[self.i % len(order)]
    self.i += 1
    return cam

  def result(self, cam: str, found: bool, confirmed: bool, now: float) -> None:
    if confirmed:
      self.locked = None
    elif found and self.locked is None:
      self.locked, self.locked_until = cam, now + self.hold


# ------------------------------------------------------------------------------------------------- messages
def payload(found) -> bytes:
  """One check: version, stop sign confirmed 0/1, score in %, box height / 4 (px, capped at 255)."""
  if not found:
    return bytes((VERSION, 0, 0, 0))
  score, (_, y0, _, y1) = found[0]
  return bytes((VERSION, 1, min(100, int(round(score * 100))), min(255, max(0, (y1 - y0) // 4))))


def parse(raw: bytes) -> bool:
  """A message reports a confirmed stop sign."""
  return len(raw) >= 2 and raw[0] == VERSION and raw[1] == 1


# ------------------------------------------------------------------------------------------------- frames
def nv12_to_rgb(data: np.ndarray, width: int, height: int, stride: int, uv_offset: int, target_w: int = SHRINK_W) -> np.ndarray:
  """A camera VisionBuf (NV12) shrunk by an even step to about target_w wide, as RGB. Sampling every step-th pixel
  is plenty for a 416 detector and costs next to nothing."""
  step = max(2, int(round(width / target_w / 2)) * 2)
  y = data[:height * stride].reshape(height, stride)[::step, :width:step].astype(np.float32)
  uv = data[uv_offset:uv_offset + (height // 2) * stride].reshape(height // 2, stride)[::step // 2, :width]
  u = uv[:, 0::2][:, ::step // 2][:y.shape[0], :y.shape[1]].astype(np.float32) - 128.0
  v = uv[:, 1::2][:, ::step // 2][:y.shape[0], :y.shape[1]].astype(np.float32) - 128.0
  yf = (y - 16.0) * 1.164
  rgb = np.stack((yf + 1.596 * v, yf - 0.392 * u - 0.813 * v, yf + 2.017 * u), -1)
  return np.clip(rgb, 0, 255).astype(np.uint8)


def write_status(status: dict, path: Path = STATUS_PATH) -> None:
  try:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(status))
    os.replace(tmp, path)
  except OSError:
    pass


# ------------------------------------------------------------------------------------------------- daemon
def main() -> None:
  from msgq.visionipc import VisionIpcClient
  from openpilot.cereal import messaging
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog

  params = Params()
  last_status = None

  def status(text: str) -> None:
    nonlocal last_status
    if text != last_status:
      params.put(STATUS_PARAM, text)
      last_status = text

  pm = messaging.PubMaster([SERVICE])
  try:
    os.nice(10)  # below openpilot's own processes
  except OSError:
    pass

  streams = {'narrow': VisionStreamType.VISION_STREAM_NARROW_ROAD, 'wide': VisionStreamType.VISION_STREAM_WIDE_ROAD}
  clients = {c: VisionIpcClient("camerad", st, True) for c, st in streams.items()}  # conflate: newest frame only
  last_frame_id = dict.fromkeys(streams, -1)
  turns, confirm = Turns(), Confirm()
  det, next_try, mode = None, 0.0, 'starting'
  ms_avg, last_stop, seen = None, None, []
  errors, last_error, next_error_log = 0, None, 0.0
  cloudlog.info("stopsignd: started")
  while True:
    now = time.monotonic()
    if det is None:
      if now >= next_try:
        try:
          setup(status)
          det = Detector()
          status("ready")
          cloudlog.info("stopsignd: model loaded")
        except Exception as e:  # offline, a bad download: try again in a minute
          mode = f'not ready: {e!r}'[:200]
          status("couldn't download, will retry: " + (str(e) or type(e).__name__)[:80])
          cloudlog.warning(f"stopsignd: {mode}")
          next_try = now + RETRY_S
    else:
      available = [c for c, cl in clients.items() if cl.is_connected() or cl.connect(False)]
      cam = turns.pick(now, available)
      buf = clients[cam].recv(timeout_ms=100) if cam else None
      if cam is None or buf is None or clients[cam].frame_id == last_frame_id[cam]:
        mode = 'waiting for the road cameras'
        if not available:
          status("ready")  # offroad: the cameras aren't running
          time.sleep(1.0)
      else:
        status("ready: watching the road cameras")
        last_frame_id[cam] = clients[cam].frame_id
        mode = 'checking ' + ' + '.join(available)
        try:
          rgb = nv12_to_rgb(np.frombuffer(buf.data, dtype=np.uint8), buf.width, buf.height, buf.stride, buf.uv_offset)
          t0 = time.monotonic()
          found = det.detect(rgb)
          ms = 1000 * (time.monotonic() - t0)
          ms_avg = ms if ms_avg is None else 0.9 * ms_avg + 0.1 * ms
          stop = confirm.update(found[0][0] if found else 0.0, now)
          turns.result(cam, bool(found), stop, now)
          if found:
            seen = (seen + [{'t': round(time.time(), 1), 'cam': cam, 'score': round(found[0][0], 2),  # noqa: TID251
                             'h': found[0][1][3] - found[0][1][1], 'confirmed': stop}])[-SEEN_KEEP:]
          if stop:
            last_stop = {'t': round(time.time(), 1), 'cam': cam, 'score': round(found[0][0], 2)}  # noqa: TID251
          msg = messaging.new_message(None, valid=True)
          setattr(msg, SERVICE, payload(found if stop else []))
          pm.send(SERVICE, msg)
        except Exception as e:
          errors += 1
          last_error = repr(e)[:200]
          if now >= next_error_log:  # once a minute, not every frame
            cloudlog.exception(f"stopsignd: check failed ({errors} so far)")
            next_error_log = now + 60.0
    write_status({'mode': mode, 'ms': None if ms_avg is None else round(ms_avg), 'last_stop': last_stop,
                  'seen': seen, 'errors': errors, 'last_error': last_error})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - now)))


# ------------------------------------------------------------------------------------------------- setup
def _sha256(path: Path) -> str:
  h = hashlib.sha256()
  with open(path, 'rb') as f:
    for chunk in iter(lambda: f.read(1 << 20), b''):
      h.update(chunk)
  return h.hexdigest()


def _download(url: str, dest: Path, sha256: str) -> None:
  """url to dest, only if its SHA-256 matches (written to a .partial first, so a cut download never counts)."""
  dest.parent.mkdir(parents=True, exist_ok=True)
  tmp = dest.with_name(dest.name + '.partial')
  urllib.request.urlretrieve(url, tmp)
  got = _sha256(tmp)
  if got != sha256:
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"{dest.name}: checksum mismatch ({got[:12]})")
  tmp.replace(dest)


def ensure_model(path: Path | None = None) -> Path:
  path = path or MODEL_PATH
  if not path.exists() or _sha256(path) != MODEL_SHA256:
    _download(MODEL_URL, path, MODEL_SHA256)
  return path


def _wheel_tags() -> tuple[str, str]:
  return f"cp{sys.version_info.major}{sys.version_info.minor}", platform.machine()


def ensure_onnxruntime(lib_dir: Path | None = None) -> Path:
  """onnxruntime unpacked from its PyPI wheel into lib_dir (no pip on the comma)."""
  lib_dir = lib_dir or ORT_DIR
  if (lib_dir / 'onnxruntime' / '__init__.py').exists():
    return lib_dir
  py, machine = _wheel_tags()
  with urllib.request.urlopen(f'https://pypi.org/pypi/onnxruntime/{ORT_VERSION}/json', timeout=30) as r:
    files = json.load(r)['urls']
  name = f'-{py}-{py}-manylinux_2_28_{machine}.whl'  # e.g. onnxruntime-1.32.0-cp312-cp312-manylinux_2_28_aarch64.whl
  match = [f for f in files if f['filename'].endswith(name)]
  if not match:
    raise RuntimeError(f"no onnxruntime {ORT_VERSION} for {py} {machine}")
  sha = ORT_SHA256.get((py, machine), match[0]['digests']['sha256'])
  wheel = lib_dir.with_name(lib_dir.name + '.whl')
  _download(match[0]['url'], wheel, sha)
  tmp = lib_dir.with_name(lib_dir.name + '.partial')
  shutil.rmtree(tmp, ignore_errors=True)
  with zipfile.ZipFile(wheel) as z:
    z.extractall(tmp)
  shutil.rmtree(lib_dir, ignore_errors=True)
  tmp.replace(lib_dir)
  wheel.unlink(missing_ok=True)
  return lib_dir


def import_onnxruntime():
  try:
    import onnxruntime  # a PC with it installed
    return onnxruntime
  except ImportError:
    pass
  if str(ORT_DIR) not in sys.path:
    sys.path.insert(0, str(ORT_DIR))
  # the folder may have appeared since the last try: drop Python's cached "nothing here" for it
  import importlib
  sys.path_importer_cache.pop(str(ORT_DIR), None)
  importlib.invalidate_caches()
  import onnxruntime
  return onnxruntime


def setup(status=lambda s: None) -> Path:
  """Everything the detector needs, downloaded and checked once."""
  if not MODEL_PATH.exists() or _sha256(MODEL_PATH) != MODEL_SHA256:
    status("downloading the stop sign model (4 MB)")
  model = ensure_model()
  try:
    import_onnxruntime()
  except ImportError:
    status("downloading the detector (25 MB)")
    ensure_onnxruntime()
    import_onnxruntime()
  return model


# ------------------------------------------------------------------------------------------------- check


def check(pictures: list[Path], model: Path | None = None, fps: float = 4.0) -> list[tuple[str, list, bool]]:
  """Run the detector and the confirmation over pictures as if they were consecutive checks fps apart."""
  from PIL import Image
  det, confirm, rows = Detector(model), Confirm(), []
  for i, p in enumerate(pictures):
    rgb = np.asarray(Image.open(p).convert('RGB'))
    found = det.detect(rgb)
    rows.append((str(p), found, confirm.update(found[0][0] if found else 0.0, i / fps)))
  return rows


if __name__ == "__main__":
  ap = argparse.ArgumentParser()
  sub = ap.add_subparsers(dest='cmd')
  sub.add_parser('setup', help='download the YOLOX-Nano model (once)')
  ck = sub.add_parser('check', help='look for stop signs in pictures')
  ck.add_argument('pictures', nargs='+', type=Path)
  ck.add_argument('--model', type=Path, default=None)
  ck.add_argument('--fps', type=float, default=4.0)
  args = ap.parse_args()
  if args.cmd == 'setup':
    print(setup(print))
  elif args.cmd == 'check':
    for name, found, confirmed in check(args.pictures, args.model, args.fps):
      if found:
        print(name, f"stop sign {found[0][0]:.2f} h={found[0][1][3] - found[0][1][1]}px", "CONFIRMED" if confirmed else "")
  else:
    sys.exit(main())
