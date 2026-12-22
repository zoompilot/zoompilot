"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Which angle EPS release users are offered. Its patch and releases.json line ship before the release itself, so that an
EPS already on it is recognised and can be restored; the flash tool offers it for install or update only once
V53_RELEASED is True, and the onroad alert names the release offered.

V53_RELEASED: the one switch for V5.3 (EPS build 0x15, cal_target_r9g). Flip it to True only when all of these hold:
the proof suite has passed, the owner has signed the decision file, the for-car build reproduces the frozen image's
sha256 (session.V53_RESULT_SHA256), and patches/angle_15_r9g.json was made from that car build.
"""
from opendbc.car.mazda.angle import V53_BUILD

V53_RELEASED = False

# the release the flash tool offers and the onroad alert asks for (selfdrived events_zp EPS_UPDATE_TEXT)
OFFERED_NAME = "V5.3" if V53_RELEASED else "V5.2"


def offered(build: int) -> bool:
  """Whether a patch of this build may be offered for install or update."""
  return V53_RELEASED or build < V53_BUILD
