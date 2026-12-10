"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The EPS boot's level 01 security secret is never stored in this tree: boot_secrets.py reads it from the unit's own
dump at unlock time, in memory, and nothing logs it. This test finds the secret the same way, from a local stock
dump (EPS_STOCK_DUMP, skipped when absent: the dump is never in the tree), and fails if any tracked file holds it
as raw bytes, hex in any case with or without separators or 0x / \\x prefixes, either byte order, decimal byte
lists, or one 40-bit integer. It also checks the derived key against the boot's own key routine (lfsr_key).
"""
import os
import re
import subprocess

import pytest

from openpilot.sunnypilot.system.eps_flash import boot_secrets as B

DUMP = os.environ.get("EPS_STOCK_DUMP", "/Volumes/Transcend/Developer/mazda_re/modules/eps/ksd5/in/2025CX5_EPS.bin")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5))
_NON_HEX = re.compile(rb"0x|\\x|[^0-9a-f]")


def forms(secret: bytes) -> tuple[list[bytes], list[bytes], list[re.Pattern]]:
  """(raw byte strings, hex strings to find in a file's hex-only stream, regexes over the raw text)."""
  raw = [secret, secret[::-1]]
  hexes = [secret.hex().encode(), secret[::-1].hex().encode()]
  dec = [re.compile(rb"\b" + rb"[\s,;:]+".join(str(b).encode() for b in s) + rb"\b") for s in (secret, secret[::-1])]
  num = [re.compile(rb"\b" + str(int.from_bytes(s, "big")).encode() + rb"\b") for s in (secret, secret[::-1])]
  return raw, hexes, dec + num


def hits(data: bytes, secret: bytes) -> list[str]:
  raw, hexes, pats = forms(secret)
  out = [f"raw{i}" for i, r in enumerate(raw) if r in data]
  stream = _NON_HEX.sub(b"", data.lower())
  out += [f"hex{i}" for i, h in enumerate(hexes) if h in stream]
  out += [f"pattern{i}" for i, p in enumerate(pats) if p.search(data)]
  return out


def tracked_files(root: str) -> list[str]:
  out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--recurse-submodules"], capture_output=True, check=True).stdout
  return [os.path.join(root, f) for f in out.decode().split("\0") if f]


@pytest.fixture(scope="module")
def secret():
  if not os.path.exists(DUMP):
    pytest.skip("no local stock EPS dump (EPS_STOCK_DUMP)")
  with open(DUMP, "rb") as f:
    img = f.read()
  return B.find_secret(img)


def test_hits_finds_every_form():
  s = bytes([0x12, 0xAB, 0x05, 0xC3, 0x7E])
  for text in (s, b"x" + s.hex().upper().encode(), b"12 ab 05 c3 7e", b"b'\\x12\\xab\\x05\\xc3\\x7e'",
               b"{0x12, 0xAB, 0x05, 0xC3, 0x7E}", b"7e:c3:05:ab:12", b"[18, 171, 5, 195, 126]",
               str(int.from_bytes(s, "big")).encode()):
    assert hits(text, s), text
  assert hits(b"nothing here 12 ab 05", s) == []


def test_no_tracked_file_holds_the_secret(secret):
  bad = []
  for path in tracked_files(ROOT):
    if not os.path.isfile(path) or os.path.islink(path):
      continue
    with open(path, "rb") as f:
      h = hits(f.read(), secret)
    if h:
      bad.append(f"{os.path.relpath(path, ROOT)}: {', '.join(h)}")
  assert not bad, "the EPS secret is in tracked files (forms only, never the value):\n" + "\n".join(bad)


def test_the_secret_read_from_the_dump_makes_the_boot_key(secret):
  # the key routine's own known answer (the boot accepts it in the emulator rehearsals, which unlock with it)
  sec = B.BootSecrets(open(DUMP, "rb").read())
  seed = bytes([0x01, 0x02, 0x03])
  assert sec.key(seed) == B.lfsr_key(seed, secret)
