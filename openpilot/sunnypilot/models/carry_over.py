"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Keeps each device's model pick across a selector bump (``REQUIRED_JSON_VERSION``) or a catalog that
rebuilt the model, which would otherwise drop every device back to the built-in model.
"""

from openpilot.common.swaglog import cloudlog
from openpilot.cereal import custom
from openpilot.sunnypilot import jetlink_adapter
from openpilot.sunnypilot.models.helpers import ACTIVE_BUNDLE_KEYS, get_selected_bundle

CARRY_OVER_KEY = "ModelManager_CarryOver"
_carry_over_queued: set[str] = set()


def _store(params, pending: dict) -> None:
  if pending:
    params.put(CARRY_OVER_KEY, pending, block=True)
  else:
    params.remove(CARRY_OVER_KEY)


def has_pick(params, source: str) -> bool:
  """Whether the driver has a model picked, one under an older selector version or waiting to come back included."""
  return params.get(ACTIVE_BUNDLE_KEYS[source]) is not None or source in (params.get(CARRY_OVER_KEY) or {})


def clear_pick(params, source: str) -> None:
  """Back to the default, with no earlier pick left waiting to come back."""
  params.remove(ACTIVE_BUNDLE_KEYS[source])
  _store(params, {s: pick for s, pick in (params.get(CARRY_OVER_KEY) or {}).items() if s != source})


def replace_pick(params, source: str, ref: str) -> None:
  """Swap a filled slot's pick for ``ref`` once that has downloaded: the old one runs until then, and a
  model the driver picks meanwhile wins."""
  if (old := params.get(ACTIVE_BUNDLE_KEYS[source])["ref"]) != ref:
    _store(params, (params.get(CARRY_OVER_KEY) or {}) | {source: {"ref": ref, "internalName": "", "replaces": old}})


def carry_over_picks(params, source_bundles: dict[str, list["custom.ModelManagerSP.ModelBundle"]],
                     cleared: dict[str, dict]) -> None:
  """Run after validate_active_bundles, with the picks it cleared: one stored under an older selector
  version no longer parses, and one whose catalog entry changed (a new catalog, or the big-model list
  changing hands between sunnypilot's and jetlink's) no longer matches. Once the catalog lists the
  same model (by ref, else for a big model by its ONNX, which jetlink lists once under its newest ref,
  else by short name) queue that download, which fills the slot again.
  Kept until the slot is filled, so an offline first boot or a download cleared by going onroad tries
  again; queued once per model per process, so a download that keeps failing does not spin."""
  pending = params.get(CARRY_OVER_KEY) or {}
  changed = False
  for source, raw in cleared.items():
    if isinstance(raw, dict) and raw:
      pending.setdefault(source, {"ref": raw.get("ref", ""), "internalName": raw.get("internalName", "")})
      changed = True

  for source, pick in list(pending.items()):
    bundles = source_bundles.get(source) or []
    selected = get_selected_bundle(params, source)
    if selected is not None and selected.ref != pick.get("replaces"):  # downloaded, or the user picked another
      del pending[source]
      changed = True
      continue
    if not bundles:  # offline, or the catalog is not fetched yet
      continue
    match = next((b for b in bundles if pick["ref"] and b.ref == pick["ref"]), None) or \
      _same_onnx(bundles, pick["ref"]) or \
      max((b for b in bundles if b.ref and b.internalName == pick["internalName"]), key=lambda b: b.index, default=None)
    if match is None:
      cloudlog.warning(f"Model pick {pick} is not in the {source} catalog, leaving the default")
      del pending[source]
      changed = True
    elif match.ref not in _carry_over_queued and params.get("ModelManager_DownloadRef") is None:
      _carry_over_queued.add(match.ref)
      params.put("ModelManager_DownloadRef", match.ref)
      cloudlog.warning(f"Carrying the {source} pick {match.displayName} over to the new catalog (queued ref {match.ref})")

  if changed:
    _store(params, pending)


def _same_onnx(bundles: list["custom.ModelManagerSP.ModelBundle"], ref: str) -> "custom.ModelManagerSP.ModelBundle | None":
  """The bundle jetlink's list names a big pick's ONNX under: a recompile is listed once, under its
  newest ref. None while the list is not jetlink's, or for a model it does not list."""
  listed = jetlink_adapter.listed_ref(ref)
  return next((b for b in bundles if b.ref == listed), None) if listed else None
