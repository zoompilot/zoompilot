"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

One EPS flash command from a shell (D11 K7), V6 (--rom R) included: the page's "update to V6" sends the same.

  PYTHONPATH=/data/openpilot /usr/local/venv/bin/python3 -m openpilot.sunnypilot.system.eps_flash.cmd update --rom R

The EPS firmware page must be open on the device: it holds the device offroad and sets EpsFlashListen, which the rest
gate's bus-quiet check needs. The command is refused unless epsflashd's status is fresh (under 2 s old) and no
operation is running. It writes EpsFlashCommand, prints the status lines until the operation ends, and exits 0 when it
succeeded. V6 needs /data/eps_flash/v6_test on the device, with
the sha256 of the V6 image in it (release.V6_TEST_FILE).
"""
import argparse
import sys
import time

from openpilot.sunnypilot.system.eps_flash.epsflashd import COMMAND, PAGE_ACTIONS, STATUS
from openpilot.sunnypilot.system.eps_flash.page import stamp

FRESH_S = 2.0
START_S = 10.0       # epsflashd takes a command within one loop pass; this long without it running: not taken
DONE = ("done", "failed", "fatal")


def parse(argv):
  ap = argparse.ArgumentParser(prog="eps_flash.cmd", description="Send one command to epsflashd and follow it.")
  ap.add_argument("action", choices=PAGE_ACTIONS)
  ap.add_argument("--rom", choices=("R",))
  ap.add_argument("--build", choices=("0x14", "0x15"), help="install --build 0x14: V5.2 from stock; update --build 0x15: lifts the hold on its update")
  args = ap.parse_args(argv)
  if args.build is not None and (args.action, args.build, args.rom) not in (("install", "0x14", None), ("update", "0x15", None)):
    ap.error("--build goes with install 0x14 or update 0x15")
  return args


def command(args, cmd_id: int) -> dict:
  cmd = {"cmd": args.action, "id": cmd_id, **stamp()}       # epsflashd drops a command without the time it was given
  if args.rom is not None:
    cmd["rom"] = args.rom
  if args.build is not None:
    cmd["build"] = int(args.build, 16)
  return cmd


def ready(status, now: float) -> str | None:
  """Why a command may not be sent now, or None."""
  if not isinstance(status, dict) or not isinstance(status.get("t"), (int, float)):
    return "no status from epsflashd: open the EPS firmware page on the device"
  if not 0.0 <= now - status["t"] < FRESH_S:
    return f"epsflashd's status is {now - status['t']:.1f} s old: open the EPS firmware page on the device"
  if status.get("busy"):
    return "an operation is running: wait for it to end"
  return None


def main(argv=None, params=None, now=time.monotonic, sleep=time.sleep, out=print, cmd_id=None, timeout_s=3 * 3600.0,
         wall=time.time) -> int:  # noqa: TID251  (wall: the status's op_started is wall time)
  args = parse(argv)
  if params is None:
    from openpilot.common.params import Params
    params = Params()
  status = params.get(STATUS)
  why = ready(status, now())
  if why is not None:
    out(f"refused: {why}")
    return 2
  sent_t, sent_wall = now(), wall()
  params.put(COMMAND, command(args, time.monotonic_ns() if cmd_id is None else cmd_id))
  out(f"sent {args.action}" + (f" rom {args.rom}" if args.rom is not None else ""))
  seen: list[str] = list(status.get("lines") or [])       # the last operation's lines are not this one's
  started = False
  while True:
    st = params.get(STATUS)
    st = st if isinstance(st, dict) else {}
    for line in st.get("lines") or []:
      if line not in seen:
        seen.append(line)
        out(line)
    fresh = isinstance(st.get("t"), (int, float)) and st["t"] > sent_t
    # an operation shorter than one status publish (0.5 s) is seen by its op_started (every action but identify)
    if fresh and (st.get("busy") or (st.get("action") == args.action and (st.get("op_started") or 0) >= sent_wall - 1.0)):
      started = True
    if fresh and started and not st.get("busy") and st.get("state") in DONE:
      res = st.get("result") or {}
      out(("OK: " if res.get("ok") else "FAILED: ") + str(res.get("msg")))
      return 0 if res.get("ok") else 1
    if not started and now() - sent_t > START_S:
      out("epsflashd did not take the command (is the EPS firmware page open?)")
      return 1
    if now() - sent_t > timeout_s:
      out("no end after the timeout: check the page")
      return 1
    sleep(0.2)


if __name__ == "__main__":
  sys.exit(main())
