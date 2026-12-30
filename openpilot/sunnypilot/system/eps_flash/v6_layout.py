"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Where V6 has its bytes: the one place of the kit that says so. block1.py, patch.py and session.py take everything from here, so a new
build of V6 is a change of this file alone. From the builder's cave_regions.py and the set's torque table; ends exclusive.

Compared with the final image (session.V6_RESULT_SHA256): tests/test_eps_flash_v6_real.py, test_v6s_places_are_the_lists.
"""
# The LKAS torque table exists twice: the application's and the monitor's. Each is nine speeds, then nine values, s16 big-endian
APP_AXIS, MON_AXIS = (0x5665A, 0x5666C), (0x1D11A, 0x1D12C)
APP_TABLE, MON_TABLE = (0x5666C, 0x5667E), (0x1D12C, 0x1D13E)
# V6's own nine speeds (raw 0.5 km/h; 20 40 45 50 60 80 100 110 120 km/h). Only these, in both copies, or stock's
V6_AXIS = (40, 80, 90, 100, 120, 160, 200, 220, 240)
CRC_B_WORD = (0x1FFE4, 0x1FFE8)
SUM_WORD = (0x5FF80, 0x5FF82)
LETTER = (0x37F17, 0x37F18)            # of its part number: D

# The code. The 16 or more bytes beside each place are its guards and stay 0xFF: they are in no list here
CODE_1 = (0x4BB00, 0x4EFFC)            # V5.x's place too
CODE_2 = (0x5B1DC, 0x5BFE4)
CODE_3 = (0x574B0, 0x57BA0)
CODE_4 = (0x479F0, 0x48000)
CODE = (CODE_1, CODE_2, CODE_3, CODE_4)
GUARDS = ((0x479E0, 0x479F0), (0x4EFFC, 0x4F00C), (0x5749E, 0x574B0), (0x57BE8, 0x57C00), (0x5B1CC, 0x5B1DC), (0x5BFF0, 0x5C000))
# The calibration: the main block, cal6 and cal53
CAL_MAIN, CAL6, CAL53 = (0x4F00C, 0x50000), (0x57BA0, 0x57BE8), (0x5BFE4, 0x5BFF0)
CAL_RANGES = (CAL_MAIN, CAL6, CAL53, SUM_WORD)

# The sign of every image of ours in its part number ("+"), and the words that lead into the code
SIGN = (0x37ED7, 0x37ED8)
HOOKS = ((0x42C78, 0x42C7C), (0x48C00, 0x48C04), (0x490CC, 0x490D0))
# In block 0x10000: the monitor's table with its speeds and the CRC-B word
BLOCK1_MAY_CHANGE = ((MON_AXIS[0], MON_TABLE[1]), CRC_B_WORD)
# Everywhere V6 may differ from the unit's own stock dump, and the 64 KB blocks in which it must: these four, no more and no fewer
V6_RANGES = (*BLOCK1_MAY_CHANGE, SIGN, LETTER, *HOOKS, (APP_AXIS[0], APP_TABLE[1]), *CODE, *CAL_RANGES)
V6_BLOCKS = (0x10000, 0x30000, 0x40000, 0x50000)
