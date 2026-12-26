"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# UpdateAvailable shows the install button: it has to mean the staged copy is a change from what is installed.
# Runs the updater's own check, download and finalize on real git repos; only the overlay mount is a plain copy.

import os
import shutil
import subprocess
import tempfile

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.updated import updated


class TestUpdateReady(OpenpilotTestCase):
  def setup_method(self):
    tmp = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, tmp)
    self.remote, self.base, self.merged, self.finalized = (os.path.join(tmp, d) for d in ("remote", "base", "merged", "finalized"))

    # none of the developer's git config, e.g. commit signing
    os.environ.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t"})

    os.mkdir(self.remote)
    self.git(self.remote, "init", "-b", "develop")
    self.push("first")
    self.git(self.remote, "branch", "feature")
    self.git(tmp, "clone", self.remote, self.base)
    shutil.copytree(self.base, self.merged, symlinks=True)

    self.params = Params()
    self.params.remove("UpdaterTargetBranch")

  def git(self, cwd, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, stderr=subprocess.STDOUT, encoding="utf8").strip()

  def push(self, msg):
    self.git(self.remote, "commit", "--allow-empty", "-m", msg)

  def updater(self, mocker):
    for name, path in (("BASEDIR", self.base), ("OVERLAY_MERGED", self.merged), ("FINALIZED", self.finalized)):
      mocker.patch.object(updated, name, path)
    return updated.Updater()

  def cycle(self, updater, download):
    """One pass of main()'s loop. Returns (download offered, install offered)."""
    updater.check_for_update()
    if download:
      updater.fetch_update()
    updater.set_params(True, 0, None)
    return self.params.get_bool("UpdaterFetchAvailable"), self.params.get_bool("UpdateAvailable")

  def test_install_waits_for_the_new_version(self, mocker):
    u = self.updater(mocker)
    assert self.cycle(u, download=True) == (False, False), "the background pass stages a copy even when up to date"
    self.push("second")
    assert self.cycle(u, download=False) == (True, False), "a check found it, but the staged copy is what is installed"
    assert self.cycle(u, download=True) == (False, True)
    assert self.git(self.remote, "rev-parse", "--short=7", "HEAD") in self.params.get("UpdaterNewDescription")

  def test_a_downloaded_update_stays_installable_when_a_newer_one_appears(self, mocker):
    u = self.updater(mocker)
    self.push("second")
    assert self.cycle(u, download=True) == (False, True)
    self.push("third")
    assert self.cycle(u, download=False) == (True, True)

  def test_branch_switch_at_the_same_commit(self, mocker):
    u = self.updater(mocker)
    self.cycle(u, download=True)
    self.params.put("UpdaterTargetBranch", "feature", block=True)
    assert self.cycle(u, download=False) == (True, False)
    assert self.cycle(u, download=True) == (False, True), "same commit, but installing changes the branch"
