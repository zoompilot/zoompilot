"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Who this device is to zoomlink: the comma device key in /persist/comma (id_ecdsa on the comma 4, id_rsa on older
devices). It is there on every device, comma registered or not, and survives reinstalls, so it needs no sign-up.

- device id: the server takes the first 16 hex of sha256 over the public key (DER); the device never needs it
- support name: two adjectives and a noun from the same hash ("calm brave otter"), what a user gives on Discord.
  About 17 million names, so with thousands of devices two may share one: the admin page lists both, and the
  Discord tag tells them apart.
"""
import base64
import hashlib
import os
from functools import cache

from cryptography.hazmat.primitives import serialization

from openpilot.common.api.base import BaseApi

HERE = os.path.dirname(__file__)


@cache
def _words(name: str) -> list[str]:
  with open(os.path.join(HERE, name)) as f:
    return f.read().split()


def public_key_der(public_pem: str) -> bytes:
  text = public_pem.strip()
  key = serialization.load_ssh_public_key(text.encode()) if text.startswith("ssh-") else serialization.load_pem_public_key(text.encode())
  return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def support_name(der: bytes) -> str:
  adjectives, nouns = _words("adjectives.txt"), _words("nouns.txt")
  n = int.from_bytes(hashlib.sha256(b"zoomlink name\0" + der).digest()[:8], "big")
  n, a = divmod(n, len(adjectives))
  n, b = divmod(n, len(adjectives) - 1)
  n, c = divmod(n, len(nouns))
  b += b >= a   # two different adjectives
  return f"{adjectives[a]} {adjectives[b]} {nouns[c]}"


class Identity:
  def __init__(self, der: bytes):
    self.pk = base64.b64encode(der).decode()
    self.name = support_name(der)


@cache
def load() -> Identity | None:
  _, _, public_key = BaseApi.get_key_pair()
  return Identity(public_key_der(public_key)) if public_key else None


def name() -> str:
  """The support name for the UI, or "" on a device without a key."""
  ident = load()
  return ident.name if ident else ""
