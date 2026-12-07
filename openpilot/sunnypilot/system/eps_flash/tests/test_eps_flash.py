"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash without CAN or firmware: the patch format, what the page offers, the gates, the TX allowlist,
the CCP reader's restart rules, the page's view model and epsflashd's command flow. The flash itself
against the real boot and driver is rehearsed in the emulator (zoompilot-research eps_angle/flash_device).
"""
import json
import os
import random
import threading
import time
from types import SimpleNamespace

import pytest

from openpilot.sunnypilot.system.eps_flash import canio, ccp, epsflashd, patch as P, session as S, view

SIZE = P.SIZE


def image(seed=1) -> bytes:
  return random.Random(seed).randbytes(SIZE)


def patched(stock: bytes, edits) -> bytes:
  b = bytearray(stock)
  for a, d in edits:
    b[a:a + len(d)] = d
  return bytes(b)


@pytest.fixture
def stock(monkeypatch):
  img = image()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  return img


@pytest.fixture
def m1(stock):
  return patched(stock, [(0x30010, b"\x01\x02\x03"), (0x37ED7, b"+"), (0x37F17, b"+"), (0x5FF80, b"\xAA\xBB")])


def store_with_backup(tmp_path, code: bytes, ok=True) -> S.Store:
  st = S.Store(str(tmp_path), "VIN1")
  with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
    f.write(code)
  st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(code), "code_ok": ok})
  return st


# ------------------------------------------------------------------ patch

class TestPatch:
  def test_round_trip(self, stock, m1):
    p = P.make(stock, m1, "TEST-ONLY-x.bin")
    assert p["test_only"] and p["changed_bytes"] == 7
    assert P.apply(p, stock) == m1

  def test_for_car_needs_the_flag_and_a_name_without_test_only(self, stock, m1):
    assert P.make(stock, m1, "car.bin", for_car=True)["test_only"] is False
    assert P.make(stock, m1, "TEST-ONLY-car.bin", for_car=True)["test_only"] is True
    assert P.make(stock, m1, "car.bin")["test_only"] is True

  def test_wrong_dump_refused(self, stock, m1):
    p = P.make(stock, m1, "x")
    with pytest.raises(P.PatchError, match="not the stock image"):
      P.apply(p, patched(stock, [(0x20000, b"\x00")]))

  def test_wrong_result_sha_refused(self, stock, m1):
    p = P.make(stock, m1, "x")
    p["result_sha256"] = "0" * 64
    with pytest.raises(P.PatchError, match="result sha256"):
      P.apply(p, stock)

  @pytest.mark.parametrize("addr", [0x0, 0x7FFF, 0x8000, 0xBFFF])
  def test_boot_and_eeprom_emulation_area_never_patched(self, stock, addr):
    with pytest.raises(P.PatchError, match="outside the application area"):
      P.make(stock, patched(stock, [(addr, bytes([stock[addr] ^ 1]))]), "x")
    p = P.make(stock, patched(stock, [(0x30000, bytes([stock[0x30000] ^ 1]))]), "x")
    p["runs"].append([f"0x{addr:X}", "00"])
    with pytest.raises(P.PatchError, match="outside the application area"):
      P.check(p)

  def test_load_rejects_other_files(self, tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"format": "other"}))
    with pytest.raises(P.PatchError):
      P.load(str(f))


# ------------------------------------------------------------------ offers

APP_STOCK = {"where": "app", "f188": "KSD5-3210X-C-00", "modified": False}
APP_M1 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "verified": True}
BOOT = {"where": "boot", "f188": "KJ01-3210X-A-00"}


class TestOffers:
  def test_no_backup_offers_backup_only(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, S.Store(str(tmp_path), "V"), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert (o["backup"], o["flash"], o["restore"], o["resume"]) == (True, False, False, False)
    assert o["why"]["flash"] == "back up first"

  def test_stock_backup_offers_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert o["flash"] and not o["restore"] and o["patch"]["result_sha256"] == P.sha256(m1)

  def test_test_only_patch_never_offered_on_hardware(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "TEST-ONLY"))], hardware=True)
    assert not o["flash"]

  def test_dump_not_stock_never_offers_flash(self, tmp_path, stock, m1):
    other = patched(stock, [(0x20000, b"\x00\x00")])
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, other), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["flash"] and "never flashed" in o["why"]["flash"]

  def test_dump_failing_its_checks_never_offers_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock, ok=False), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["flash"]

  def test_modified_unit_offers_restore_not_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_M1, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert o["restore"] and not o["flash"]

  def test_modified_f188_alone_is_not_trusted(self, tmp_path, stock, m1):
    p = [("p", P.make(stock, m1, "x"))]
    for v in (False, None):
      o = S.offers({**APP_M1, "verified": v}, store_with_backup(tmp_path, stock), p, hardware=False)
      assert not o["restore"] and not o["flash"]

  @pytest.mark.parametrize("lock,offered", [("first", "release"), ("later", "repair")])
  def test_refused_erase_offers_release_or_repair_only(self, tmp_path, stock, m1, lock, offered):
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "flash", "phase": "aborted after erase", "lock_refusal": lock})
    o = S.offers(BOOT, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert [k for k in ("backup", "flash", "restore", "resume", "release", "repair") if o[k]] == [offered]
    assert names(view.buttons({"identity": BOOT, "offers": o})) == ["identify", offered]

  def test_boot_offers_resume_and_restore_only(self, tmp_path, stock, m1):
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "flash", "phase": "erased"})
    o = S.offers(BOOT, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert (o["backup"], o["flash"], o["restore"], o["resume"]) == (False, False, True, True)

  def test_boot_without_own_dump_offers_nothing(self, tmp_path, stock, m1):
    o = S.offers(BOOT, S.Store(str(tmp_path), "V"), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not any(o[k] for k in ("backup", "flash", "restore", "resume"))

  def test_restore_never_writes_a_patch_result_back(self, tmp_path, stock, m1):
    st = store_with_backup(tmp_path, m1)      # the only dump was taken after the flash
    o = S.offers(APP_M1, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["restore"]


# ------------------------------------------------------------------ gates

OK_PANDA = {"ignition": True, "safety": epsflashd.ELM327, "param": 1, "voltage": 13600}


def gates(**kw):
  a = {"device_started": False, "panda": OK_PANDA, "running": set(), "volts": [13600] * 10, "min_mv": S.VOLTAGE_ERASE_MV,
       "brand": "mazda", "need_elm327": True}
  a.update(kw)
  return epsflashd.gate_problems(**a)


class TestGates:
  def test_all_met(self):
    assert gates() == []

  @pytest.mark.parametrize("kw,text", [
    ({"device_started": True}, "onroad"),
    ({"device_started": None}, "no deviceState"),
    ({"running": {"controlsd", "ui"}}, "controls running: controlsd"),
    ({"running": {"card"}}, "controls running: card"),
    ({"panda": {**OK_PANDA, "ignition": False}}, "ignition off"),
    ({"panda": None}, "no panda"),
    ({"brand": "toyota"}, "not a Mazda"),
    ({"panda": {**OK_PANDA, "safety": 0}}, "flash safety mode"),
    ({"panda": {**OK_PANDA, "param": 0}}, "flash safety mode"),
    ({"volts": []}, "no battery voltage"),
    ({"volts": [13600, 12490, 13600]}, "battery 12.49 V, need 12.5 V"),
  ])
  def test_each_gate(self, kw, text):
    g = gates(**kw)
    assert len(g) == 1 and text in g[0], g

  def test_engine_off_battery_backs_up_but_never_erases(self):
    engine_off = [12120, 12300, 12450]          # pre-crank pandaStates median 12.12 V
    assert gates(volts=engine_off, min_mv=S.VOLTAGE_BACKUP_MV) == []
    assert "battery" in gates(volts=engine_off, min_mv=S.VOLTAGE_ERASE_MV)[0]

  def test_elm327_only_required_once_the_session_is_set(self):
    assert gates(panda={**OK_PANDA, "safety": 0}, need_elm327=False) == []

  def test_voltage_only(self):
    assert gates(device_started=True, panda=None, brand=None, voltage_only=True) == []


# ------------------------------------------------------------------ TX allowlist

class Recorder:
  hardware = False

  def __init__(self):
    self.sent = []

  def send(self, a, d):
    self.sent.append((a, bytes(d)))

  def recv(self, t):
    return None

  def now(self):
    return 0.0

  def sleep(self, s):
    pass


class TestTx:
  @pytest.mark.parametrize("arb", [0x730, 0x6B0])
  def test_allowed(self, arb):
    r = Recorder()
    canio.GuardedTransport(r).send(arb, bytes(8))
    assert r.sent == [(arb, bytes(8))]

  @pytest.mark.parametrize("arb,data,bus", [
    (0x731, bytes(8), 0), (0x7DF, bytes(8), 0), (0x243, bytes(8), 0), (0x6B1, bytes(8), 0),
    (0x730, bytes(7), 0), (0x730, bytes(8), 1), (0x6B0, bytes(8), 2),
  ])
  def test_refused(self, arb, data, bus):
    with pytest.raises(canio.TxRefused):
      canio.check_tx(arb, data, bus)
    r = Recorder()
    if bus == 0:
      with pytest.raises(canio.TxRefused):
        canio.GuardedTransport(r).send(arb, data)
      assert r.sent == []


# ------------------------------------------------------------------ CCP reader

class FakeCcp:
  """A CCP slave with the KSD5 application's translation rules: SET_MTA into 0x10000-0x3FFFF lands in
  0x5xxxx; into 0x5FC00-0x5FDFF a RAM pointer; sequential UPLOAD reads through. Drops chosen replies."""
  hardware = False

  def __init__(self, mem: bytes, drop=()):
    self.mem, self.mta, self.q, self.t = mem, 0, [], 0.0
    self.drop = set(drop)
    self.n_upload = 0
    self.cros = []

  def send(self, arb, d):
    assert arb == ccp.CRO_ID
    self.cros.append(bytes(d))
    cmd, ctr = d[0], d[1]
    rep = bytearray([0xFF, 0, ctr, 0, 0, 0, 0, 0])
    if cmd == ccp.SET_MTA:
      a = int.from_bytes(d[4:8], "big")
      if ccp.ALIAS_LO <= a < ccp.ALIAS_HI:
        a = 0x50000 | (a & 0xFFFF)
      elif ccp.INDIRECT_LO <= a < ccp.INDIRECT_HI:
        a = 0xFFF81000
      self.mta = a
    elif cmd == ccp.SHORT_UP:
      rep[3:7] = self.mta.to_bytes(4, "big")
    elif cmd == ccp.UPLOAD:
      k = d[2]
      rep[3:3 + k] = self.mem[self.mta:self.mta + k] if self.mta < len(self.mem) else bytes(k)
      self.mta += k
      self.n_upload += 1
      if self.n_upload in self.drop:
        return
    elif cmd == ccp.GET_VERSION:
      rep[3:5] = b"\x02\x01"
    self.q.append((ccp.DTO_ID, bytes(rep)))

  def recv(self, timeout_s):
    if self.q:
      return self.q.pop(0)
    self.t += timeout_s
    return None

  def now(self):
    return self.t

  def sleep(self, s):
    self.t += s


class TestCcp:
  def test_never_sends_a_write_or_program_command(self):
    rd = ccp.CcpReader(FakeCcp(bytes(16)))
    for cmd in (0x03, 0x18, 0x10, 0x22, 0x07, 0x05, 0x0E):        # DNLOAD, PROGRAM, CLEAR_MEMORY, ..
      with pytest.raises(ccp.CcpError, match="read-only"):
        rd.send([cmd, 0])

  def test_reads_through_the_alias_window_from_0xff00(self):
    mem = image(2)[:0x60000]
    f = FakeCcp(mem)
    rd = ccp.CcpReader(f)
    assert rd.read(0x10000 - 0x20, 0x60) == mem[0xFFE0:0x10040]
    f2 = FakeCcp(mem)
    out = ccp.CcpReader(f2).read(0x10100, 0x20)
    assert out == mem[0x10100:0x10120]
    assert f2.cros[0][4:8] == (0xFF00).to_bytes(4, "big")      # SET_MTA restarted below the window

  def test_lost_reply_restarts_and_the_data_is_exact(self):
    mem = image(3)[:0x60000]
    f = FakeCcp(mem, drop={7, 40})
    rd = ccp.CcpReader(f)
    assert rd.read(0x5FB80, 0x200) == mem[0x5FB80:0x5FD80]      # crosses the indirection window
    assert rd.restarts == 2

  def test_restart_limit(self):
    f = FakeCcp(bytes(0x60000), drop=set(range(1, 10000)))
    with pytest.raises(ccp.NoResponse):
      ccp.CcpReader(f).read(0x30000, 0x100, max_restarts=3)

  def test_mta_readback_mismatch_refused(self):
    f = FakeCcp(bytes(0x60000))
    f.send = (lambda orig: (lambda a, d: (orig(a, d), setattr(f, "mta", f.mta + 1) if d[0] == ccp.SET_MTA else None)))(f.send)
    with pytest.raises(ccp.CcpError, match="MTA0 reads back"):
      ccp.CcpReader(f).set_mta(0x30000)


# ------------------------------------------------------------------ view model

def names(bt):
  return [a for a, _, _ in bt]


class TestView:
  """One short title and at most one short line per state; numbers only where they matter."""

  def test_idle(self):
    assert names(view.buttons(None)) == ["identify"]
    assert view.cards(None) == [("EPS", "not read yet")]

  def test_stock_without_backup_greys_flash_with_the_reason(self):
    st = {"identity": APP_STOCK, "gates_erase": [], "gates_backup": [],
          "offers": {"backup": True, "flash": False, "why": {"flash": "back up first"}}}
    assert view.buttons(st) == [("identify", True, ""), ("backup", True, ""), ("flash", False, "back up first")]
    assert view.cards(st) == [("stock EPS", "back up first")]

  def test_stock_with_backup_offers_flash(self):
    st = {"identity": APP_STOCK, "gates_erase": [], "gates_backup": [], "backup": {"ts": "t"},
          "offers": {"backup": True, "flash": True}}
    assert view.buttons(st) == [("identify", True, ""), ("backup", True, ""), ("flash", True, "")]
    assert view.cards(st) == [("stock EPS", "")]

  def test_an_unmet_gate_is_the_one_line_and_greys_without_a_hint(self):
    st = {"identity": APP_STOCK, "gates_erase": ["battery 12.12 V, need 12.5 V (engine running or a charger)"],
          "gates_backup": [], "backup": {"ts": "t"}, "offers": {"backup": True, "flash": True}}
    assert view.cards(st) == [("stock EPS", "start the engine")]
    assert ("flash", False, "") in view.buttons(st)

  def test_boot_shows_resume_and_restore_only(self):
    st = {"identity": BOOT, "offers": {"backup": True, "flash": True, "restore": True, "resume": True}}
    assert names(view.buttons(st)) == ["identify", "resume", "resume_restore"]
    assert view.cards(st) == [("EPS in its boot", "no steering assist")]

  def test_interrupted_at_start_without_a_read(self):
    st = {"identity": None, "interrupted": True, "offers": {"flash": True, "restore": True, "resume": True}}
    assert names(view.buttons(st)) == ["identify", "resume", "resume_restore"]

  def test_fatal_says_what_to_do(self):
    st = {"state": "fatal", "result": {"ok": False, "fatal": True, "msg": "FATAL: stopped after an erase: x. y"}}
    assert view.cards(st)[0] == ("EPS in its boot", "ignition off 10 s, then on")

  def test_confirm_and_busy(self):
    assert names(view.buttons({"state": "await_confirm", "busy": True})) == ["confirm", "decline"]
    assert names(view.buttons({"busy": True, "action": "flash"})) == []
    assert names(view.buttons({"busy": True, "action": "backup", "log": "/x.log"})) == ["cancel", "log"]
    st = {"state": "await_confirm", "confirm": {"erase": ["0x50000", "0x30000", "0x40000"], "cycles": {"0x50000": 1}}}
    assert view.cards(st) == [("erase 3 blocks?", "erase #2 of 90")]

  def test_every_action_with_a_slider_has_a_short_question(self):
    for a in ("backup", "flash", "restore", "resume", "resume_restore", "release", "repair"):
      title, line = view.CONFIRM[a]
      assert title.endswith("?") and len(title) <= view.LINE_MAX and len(line) <= view.LINE_MAX
    assert view.CONFIRM["flash"][0] == "Erase and flash EPS?"

  def test_progress_is_block_and_percent_and_crc_a_mark(self):
    st = {"busy": True, "state": "running", "action": "flash", "step": "writing 0x40000",
          "progress": {"what": "0x40000", "done": 32768, "total": 65536},
          "blocks": {"0x30000": {"state": "written", "crc": "15DF", "want": "15DF"},
                     "0x40000": {"state": "writing"},
                     "0x50000": {"state": "erased", "crc": "0001", "want": "A6FF"}}}
    assert view.cards(st) == [("flashing", "block 2/3, 50%"), ("blocks", "ok, writing, bad")]

  def test_long_messages_drop_words_never_overflow(self):
    t = view.short("stopped, nothing erased: 0x20000-0x2FFFF holds unexpected content (CRC 9A78, want EF4E)")
    assert t == "nothing erased" and len(t) <= view.LINE_MAX
    assert len(view.short("a" * 10 + " " + "b" * 40)) <= view.LINE_MAX

  def test_every_state_fits_one_line(self):
    states = [{}, {"state": "fatal"}, {"state": "failed", "result": {"msg": "x" * 80}},
              {"identity": APP_M1}, {"identity": {**APP_M1, "verified": False}}, {"identity": BOOT}]
    for st in states:
      for title, line in view.cards(st):
        assert len(title) <= view.LINE_MAX and len(line) <= view.LINE_MAX and "\n" not in line


# ------------------------------------------------------------------ daemon

class FakeParams:
  def __init__(self, d=None):
    self.d = dict(d or {})

  def get(self, k):
    return self.d.get(k)

  def put(self, k, v):
    self.d[k] = v

  def get_bool(self, k):
    return bool(self.d.get(k, False))

  def put_bool(self, k, v):
    self.d[k] = bool(v)

  def remove(self, k):
    self.d.pop(k, None)


class FakeSM:
  def __init__(self, started=False, panda=OK_PANDA, running=()):
    self.started, self.p, self.running = started, panda, running
    self.recv_frame = {"deviceState": 1, "pandaStates": 1, "managerState": 1}
    self.updated = {"pandaStates": True}

  def update(self, t):
    pass

  def __getitem__(self, k):
    if k == "deviceState":
      return SimpleNamespace(started=self.started)
    if k == "pandaStates":
      p = self.p
      return [SimpleNamespace(ignitionLine=p["ignition"], ignitionCan=False, safetyModel=p["safety"],
                              safetyParam=p["param"], voltage=p["voltage"])]
    return SimpleNamespace(processes=[SimpleNamespace(name=n, running=True) for n in self.running])


def daemon(tmp_path, monkeypatch, **sm):
  params = FakeParams({"CarVin": "JM3TEST0000000001"})
  d = epsflashd.Daemon(params=params, sm=FakeSM(**sm), transport_factory=Recorder, store_root=str(tmp_path),
                       patch_dirs=())
  monkeypatch.setattr(d, "brand", lambda: "mazda")
  return d, params


def wait(d, s=3.0):
  end = time.monotonic() + s
  while d.worker is not None and d.worker.is_alive() and time.monotonic() < end:
    time.sleep(0.01)


class TestDaemon:
  def test_command_runs_once_per_id_and_session_param_brackets_it(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch)
    seen = []

    def fake_identify(ctx, listen_s=0.0):
      seen.append(params.get_bool(epsflashd.SESSION))
      return dict(APP_STOCK)
    monkeypatch.setattr(S, "identify", fake_identify)
    for _ in range(3):
      params.put(epsflashd.COMMAND, {"cmd": "identify", "id": 7})
      d.step()
      wait(d)
    assert seen == [True]
    assert params.get_bool(epsflashd.SESSION) is False
    snap = d.snapshot()
    assert snap["state"] == "done" and snap["identity"]["f188"] == "KSD5-3210X-C-00"
    assert snap["offers"]["backup"] and not snap["offers"]["flash"]
    assert os.path.exists(snap["log"]) and "OK: EPS: KSD5-3210X-C-00" in open(snap["log"]).read()

  def test_session_aborts_if_pandad_never_switches_to_elm327(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch, panda={**OK_PANDA, "safety": 0})
    monkeypatch.setattr(d, "_wait_elm327", lambda timeout_s=5.0: False)
    d.handle({"cmd": "identify"})
    wait(d)
    assert d.result == {"ok": False, "msg": "pandad did not put the panda in the flash safety mode (ELM327)", "fatal": False}
    assert params.get_bool(epsflashd.SESSION) is False

  def test_confirm_decline_and_timeout(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    answers = []

    def ask():
      answers.append(d._confirm({}))
    for cmd in ("confirm", "decline", "cancel"):
      t = threading.Thread(target=ask)
      t.start()
      time.sleep(0.05)
      d.handle({"cmd": cmd})
      t.join(2)
    assert answers == [True, False, False]
    monkeypatch.setattr(S, "CONFIRM_TIMEOUT_S", 0.05)
    d.cancel_flag.clear()
    assert d._confirm({}) is False

  def test_no_second_session_while_one_runs(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    gate = threading.Event()
    calls = []

    def slow(ctx, listen_s=0.0):
      calls.append(1)
      gate.wait(2)
      return dict(APP_STOCK)
    monkeypatch.setattr(S, "identify", slow)
    d.handle({"cmd": "identify"})
    time.sleep(0.05)
    d.handle({"cmd": "flash"})
    assert d.snapshot()["busy"] and d.snapshot()["offers"] == {}
    gate.set()
    wait(d)
    assert calls == [1] and d.action == "identify"

  def test_gates_read_from_the_bus(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch, started=True, running=("controlsd",))
    d.update()
    g = d.gates(S.VOLTAGE_ERASE_MV)
    assert any("onroad" in x for x in g) and any("controlsd" in x for x in g)

  def test_interrupted_journal_offers_resume_before_any_read(self, tmp_path, monkeypatch, stock, m1):
    d, _ = daemon(tmp_path, monkeypatch)
    st = d.store()
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(stock)
    st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(stock), "code_ok": True})
    st.set_journal({"direction": "flash", "phase": "erased"})
    snap = d.snapshot()
    assert snap["interrupted"] and names(view.buttons(snap)) == ["identify", "resume", "resume_restore"]
    assert not snap["offers"]["flash"]

  @pytest.mark.parametrize("phase,want", [("done", False), ("aborted before erase", False), ("started", True),
                                          ("erased", True), ("aborted after erase", True), ("written", True),
                                          ("written, application not confirmed", True)])
  def test_interrupted(self, phase, want):
    assert epsflashd.interrupted({"phase": phase}) is want
    assert epsflashd.interrupted(None) is False


# ------------------------------------------------------------------ backup first

def ctx_for(tmp_path, tr, patches=()):
  st = S.Store(str(tmp_path), "VIN1")
  return S.Ctx(tr, st, S.Status(), list(patches), lambda mv, voltage_only=False: [], lambda s: True, lambda: False,
               lambda on: None)


class FlippingCcp(FakeCcp):
  """The second code pass reads one byte differently (an unstable read)."""

  def __init__(self, mem, flip_after):
    super().__init__(bytearray(mem))
    self.flip_after = flip_after

  def send(self, arb, d):
    super().send(arb, d)
    if self.n_upload == self.flip_after:
      self.mem[0x20000] ^= 0xFF


class TestBackupFirst:
  def test_flash_without_a_backup_sends_nothing(self, tmp_path, stock, m1):
    r = Recorder()
    with pytest.raises(S.Abort, match="back up first"):
      S.run_flash(ctx_for(tmp_path, r, [("p", P.make(stock, m1, "x"))]), "flash")
    assert r.sent == []

  def test_restore_without_a_backup_sends_nothing(self, tmp_path, stock, m1):
    r = Recorder()
    with pytest.raises(S.Abort, match="back up first"):
      S.run_flash(ctx_for(tmp_path, r, [("p", P.make(stock, m1, "x"))]), "restore")
    assert r.sent == []

  def test_flash_with_a_non_stock_backup_sends_nothing(self, tmp_path, stock, m1):
    r = Recorder()
    ctx = ctx_for(tmp_path, r, [("p", P.make(stock, m1, "x"))])
    other = patched(stock, [(0x20000, b"\x00")])
    with open(os.path.join(ctx.store.dumps, "c.bin"), "wb") as f:
      f.write(other)
    ctx.store.add_backup({"ts": "t", "code": "c.bin", "code_sha256": P.sha256(other), "code_ok": True})
    with pytest.raises(S.Abort, match="not the stock image"):
      S.run_flash(ctx, "flash")
    assert r.sent == []

  def test_backup_with_passes_that_differ_is_not_recorded(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    per_pass = 0x60000 // 5 + 1
    f = FlippingCcp(stock, flip_after=per_pass + 10)
    ctx = ctx_for(tmp_path, f)
    with pytest.raises(S.Abort, match="two code passes differ"):
      S.run_backup(ctx)
    assert ctx.store.backups() == []
    assert len([n for n in os.listdir(ctx.store.dumps) if "_code_" in n]) == 2      # both kept for a look

  def test_backup_with_equal_passes_is_recorded_with_both_dumps(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    ctx = ctx_for(tmp_path, FakeCcp(stock))
    e = S.run_backup(ctx)
    assert e["code_sha256"] == P.sha256(stock) and e["code_is"] == "stock"
    assert ctx.store.backups() == [e]
    for k in ("code", "code_2", "data", "data_2"):
      assert os.path.exists(os.path.join(ctx.store.dumps, e[k]))
