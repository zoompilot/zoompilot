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

V6 (EPS build 0x16) is one raised image for the owner's test car (D17a). The page never offers it: V6 is taken only by an
explicit command (eps_flash/cmd.py --rom R) on a V5.3 unit, and only while V6_TEST_FILE holds the sha256 of the very image this
software pins: the owner's yes is for one image, never for the next one. V6_RELEASED would drop the need for that file; what the
page would then offer is not decided (D17a K11), so it stays False. Nothing confirmed for V5.3 counts here.
"""
from opendbc.car.mazda.angle import V53_BUILD, V6_BUILD

V53_RELEASED = False
V6_RELEASED = False

# The calibration sets V6 is offered for, only when the set read the same on two reads (session.qualified_set): the owner's
# car's. Every other set, or an unread one, stays on V5.3 (D17a).
V6_QUAL_SETS = (5,)

# True while V6 values are placeholders: its CAL_ID and rows in opendbc (angle.CAL_IDS_V6, mazda_angle.h, angle_v6.V6_ROWS)
# and session.V6_RESULT_SHA256, V53_TO_V6_RANGES and V53_TO_V6_BLOCKS. While it is True the kit writes no V6 image, whatever is
# pinned (session.v6_pin), and a test keeps V6 unpinned and any V6 patch out of patches/.
V6_PLACEHOLDERS = True

# made by the owner by hand: the image's sha256 (64 characters) and nothing else
V6_TEST_FILE = "/data/eps_flash/v6_test"

# the release the flash tool offers and the onroad alert asks for (selfdrived events_zp EPS_UPDATE_TEXT)
OFFERED_NAME = "V5.3" if V53_RELEASED else "V5.2"


def offered(build: int) -> bool:
  """Whether a patch of this build may be offered for install or update. V6 never: it is asked for by command (v6_refusal)."""
  return build < V6_BUILD and (V53_RELEASED or build < V53_BUILD)


def v6_refusal(pinned: str | None) -> str | None:
  """Why the command gets no V6 image here, or None. pinned: the one this software names (session.V6_RESULT_SHA256)."""
  if V6_PLACEHOLDERS:
    return "V6 is not offered here: this software still has placeholders for its values"
  if pinned is None:
    return "V6 is not offered here: this software names no V6 image"
  if V6_RELEASED:
    return None
  try:
    with open(V6_TEST_FILE, encoding="ascii", errors="replace") as f:
      said = f.read(1024).strip()
  except OSError:
    return "V6 is not offered here: it needs " + V6_TEST_FILE
  if said != pinned:
    return f"V6 is not offered here: {V6_TEST_FILE} does not hold the sha256 of the V6 image this software names ({pinned[:12]}...)"
  return None
