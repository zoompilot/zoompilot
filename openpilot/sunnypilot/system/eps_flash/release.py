"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Which angle EPS release users are offered. Its patch and releases.json line ship before the release itself, so that an
EPS already on it is recognised and can be restored; the flash tool offers it for install or update only once its
switch is True, and the onroad alert names the release offered.

V53_RELEASED: the one switch for V5.3 (EPS build 0x15, cal_target_r9g). Flip it to True only when all of these hold:
the proof suite has passed, the owner has signed the decision file, the for-car build reproduces the frozen image's
sha256 (session.V53_RESULT_SHA256), and patches/angle_15_r9g.json was made from that car build.

V6_RELEASED: the same switch for V6 (EPS build 0x16 and later), under the same conditions for each V6 image. It never
offers V6 on its own: V5.3's switch stays as it is.

V6_TEST_FILE: the owner's test switch (D11 K5). While V6 is not released, a device with this file takes V6 only from
an explicit command (one that names a rom or a stage, eps_flash/cmd.py); the page itself never offers V6.
"""
import os

from opendbc.car.mazda.angle import V53_BUILD, V6_BUILD

V53_RELEASED = False
V6_RELEASED = False

# V6's images (one build): K-S0 keeps the stock ROM table and never writes block 0x10000; R-S0, R-S1, R-S2 carry the
# raised ROM table. Only the calibration sets the cave raises (D02 section 7, cave QUAL_SETS 0x0120) are offered R,
# and only when the set read the same on two reads; every other set, or an unread one, gets K-S0. R-S1 and R-S2 are
# cal-only images over R-S0, for a unit already on R. The highest stage per set: set 8 (CX-9, CX-8) takes S2 only after
# a logged S1 drive on a CX-9 (D02 section 7), so it stops at S1 here until that is ruled.
V6_QUAL_SETS = (5, 8)
V6_MAX_STAGE = {5: 2, 8: 1}

V6_TEST_FILE = "/data/eps_flash/v6_test"

# the release the flash tool offers and the onroad alert asks for (selfdrived events_zp EPS_UPDATE_TEXT)
OFFERED_NAME = "V6" if V6_RELEASED else "V5.3" if V53_RELEASED else "V5.2"


def offered(build: int, explicit: bool = False) -> bool:
  """Whether a patch of this build may be offered for install or update. explicit: the command named a rom or a stage
  (never the page's own offers)."""
  if build >= V6_BUILD:
    return V6_RELEASED or (explicit and os.path.isfile(V6_TEST_FILE))
  return V53_RELEASED or build < V53_BUILD
