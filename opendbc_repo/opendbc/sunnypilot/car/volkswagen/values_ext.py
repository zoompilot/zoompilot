"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""


class VolkswagenSafetyFlagsSP:
  # MEB on stock ACC: no ACC_18/ACC_19/TA_01, GRA_ACC_01 for cancel and, while engaged, the set
  # speed buttons. Set means the stricter mode, so a panda that lacks it never allows less.
  MEB_STOCK_ACC = 1
