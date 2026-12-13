#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Import every non-test module under the given folders and fail on an import that names something in
this tree that is not there (an upstream sync removed or renamed it and fork code still uses it).
A missing third-party package is reported but does not fail: CI does not install every optional one.

  tools/scripts/import_check.py openpilot/selfdrive openpilot/sunnypilot openpilot/system openpilot/common
"""
import importlib
import os
import sys
import traceback

OURS = ("openpilot", "opendbc", "cereal", "jetlink", "panda", "msgq")


def modules(root: str):
  # the list is built before anything is imported: a module that changes directory at import must not cut the walk short
  base = os.getcwd()
  found = []
  for dirpath, dirnames, filenames in os.walk(os.path.join(base, root)):
    dirnames[:] = sorted(d for d in dirnames if d not in ("tests", "test", "__pycache__", "generated", "c_generated_code"))
    for f in sorted(filenames):
      if not f.endswith(".py") or f.startswith("test_") or f == "conftest.py":
        continue
      mod = os.path.relpath(os.path.join(dirpath, f), base)[:-3].replace(os.sep, ".")
      found.append(mod[:-len(".__init__")] if mod.endswith(".__init__") else mod)
  return found


def ours(e: ImportError) -> bool:
  name = getattr(e, "name", None) or ""
  # "cannot import name X from openpilot..." has name = the module it looked in; a missing module of ours has its own name
  return name.split(".")[0] in OURS


def main(roots: list[str]) -> int:
  bad, skipped, n = [], [], 0
  todo = [mod for root in roots for mod in modules(root)]
  for mod in todo:
    n += 1
    try:
      importlib.import_module(mod)
    except ImportError as e:
      (bad if ours(e) else skipped).append((mod, f"{type(e).__name__}: {e}"))
    except SystemExit:
      pass
    except Exception:
      # import-time side effects (hardware, display, params) are not what this checks
      pass
  for mod, err in skipped:
    print(f"skip  {mod}: {err}")
  for mod, err in bad:
    print(f"FAIL  {mod}: {err}")
  print(f"{n} modules, {len(bad)} broken imports, {len(skipped)} missing optional packages")
  return 1 if bad else 0


if __name__ == "__main__":
  try:
    sys.exit(main(sys.argv[1:] or ["openpilot/selfdrive", "openpilot/sunnypilot", "openpilot/system", "openpilot/common"]))
  except Exception:
    traceback.print_exc()
    sys.exit(2)
