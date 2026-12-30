"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

At V6's freeze (EPS_V6_FREEZE=1) a skipped V6 test counts as failed, here as in opendbc.
"""
from opendbc.car.mazda.tests.conftest import pytest_make_collect_report, pytest_runtest_makereport  # noqa: F401
