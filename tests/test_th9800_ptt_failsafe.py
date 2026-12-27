#!/usr/bin/env python3
"""TH-9800: what the page shows is what the radio does, and an unkey gets through.

The PTT button, the web route, the plugin and the CAT server each kept their own
idea of "keyed", and nothing asked the radio. An unkey was sent once, after its
time-out timer had been cancelled. Nothing noticed the AIOC crashing mid-TX.

Pins: a failed unkey is retried and the timer survives it; the AIOC vanishing or
hanging while keyed unkeys the radio (through CAT if its own PTT line is stuck);
the web route acts on real state; RTS can't be switched while keyed; a late or
foreign reply is never taken for this command's; a dead CAT link is reopened.
"""

import collections
import json
import os
import socket
import sys
import tempfile
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from _cfg import stub_config  # noqa: E402
from _gw import stub_gateway  # noqa: E402

import web_routes_radio                              # noqa: E402
from cat_client import RadioCATClient                # noqa: E402
from gateway_link import PttTimeOutTimer             # noqa: E402
from plugins.th9800 import TH9800Plugin, _NoStream   # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class Radio:
    """Radio + relay + AIOC PTT line: keyed by whichever source the relay selects."""
    def __init__(self):
        self.usb, self.cat_key, self.aioc_key, self.deaf = True, False, False, 0

    @property
    def tx(self):
        return self.cat_key if self.usb else self.aioc_key


class Cat:
    """The CAT client as the plugin sees it, over a server that asks the radio."""
    def __init__(self, radio):
        self.r, self.sent, self._radio_tx, self._drain_paused, self.down = radio, [], None, False, False
        self._sock = object()

    def _pause_drain(self):
        self._drain_paused = True

    def set_rts(self, usb):
        self.r.usb = usb

    def query_radio_tx(self):
        self._radio_tx = self.r.tx
        return self._radio_tx

    def ptt(self, on):
        self.sent.append(on)
        self._radio_tx = None
        if self.down:
            return None
        if self.r.deaf:
            self.r.deaf -= 1
        else:
            self.r.cat_key = on
        self._radio_tx = self.r.tx
        return f"CMD{{ptt[{'on' if on else 'off'}]}} radio={self.r.tx} {self.r.tx}"


class Hid:
    """AIOC HID. `dead`: writes fail and the PTT line stays as it was."""
    def __init__(self, radio):
        self.r, self.dead = radio, False

    def write(self, data):
        if self.dead:
            raise OSError(19, 'No such device')
        self.r.aioc_key = bool(data[2])

    def close(self):
        pass


def plugin(method='software', tot=30):
    r = Radio()
    p = TH9800Plugin()
    p._config = stub_config(TX_RADIO='th9800', AIOC_VID=0x1209, AIOC_PID=0x7388,
                                      AUDIO_RATE=48000, AUDIO_CHANNELS=1, AUDIO_CHUNK_SIZE=2400)
    p._gateway = stub_gateway(config=p._config, ptt_active=True, manual_ptt_mode=True)
    p._ptt_method, p._cat_client, p._aioc_device = method, Cat(r), Hid(r)
    p._tot = PttTimeOutTimer(tot, p._tot_expired)
    p.usb = p._aioc_id = '/sys/x#8'
    p._aioc_watch = True
    p._aioc_usb_id = lambda: p.usb
    p._init_aioc = lambda: None         # a reopen finds nothing unless a test says so
    return p, r


def tick(p):
    p._retry_at = 0
    p._ptt_guard_tick()


def test_unkey():
    print("1. an unkey that fails stays owed")
    p, r = plugin()
    check("keyed, radio agrees", p._set_ptt(True) is True and p.ptt_view()['state'] == 'tx')
    r.deaf = 2
    check("failed unkey says so", p._set_ptt(False) is False and r.tx)
    check("still shown as keyed", p.ptt_active and p.ptt_view()['state'] == 'stuck', str(p.ptt_view()))
    check("time-out timer still armed", 'th9800' in p._tot._timers)
    tick(p)
    check("first retry also lost", r.tx and p.ptt_active)
    tick(p)
    check("second gets through", not r.tx and not p.ptt_active and p.ptt_view()['state'] == 'idle')
    check("timer cancelled only now", 'th9800' not in p._tot._timers)
    n = len(p._cat_client.sent)
    tick(p)
    check("then it stops sending", len(p._cat_client.sent) == n)

    p, r = plugin(tot=0.15)
    p._set_ptt(True)
    p._cat_client.down = True
    time.sleep(0.3)
    check("time-out with CAT down: owed, not forgotten", r.tx and p.ptt_active)
    p._cat_client.down = False
    tick(p)
    check("released when CAT returns", not r.tx and not p.ptt_active)
    check("held key still locked out", p._set_ptt(True) is False and not r.tx)
    check("manual PTT toggle reset", p._gateway.manual_ptt_mode is False and not p._gateway.ptt_active)
    p._set_ptt(False)
    check("release unlocks", p._set_ptt(True) is True)
    p._set_ptt(False)

    p, r = plugin()
    p._set_ptt(True)
    r.cat_key = p._cat_client._radio_tx = False
    check("radio stopping by itself is shown", p.ptt_view()['state'] == 'dropped')


def test_aioc_crash():
    print("2. the AIOC crashes during a transmission")
    for how in ('gone', 're-enumerated', 'audio stuck', 'audio refused'):
        p, r = plugin()
        p._set_ptt(True)
        if how == 'gone':
            p.usb = None
        elif how == 're-enumerated':
            p.usb = '/sys/x#9'
        elif how == 'audio stuck':
            p._tx_write_started = time.monotonic() - 3
        else:
            p._tx_error_run = 5
        tick(p)
        check(f"CAT keyed, {how}: unkeyed", not r.tx and not p.ptt_active)
        check("  and says why", 'AIOC' in p.ptt_view()['error'], p.ptt_view()['error'])
    p, r = plugin()
    p.usb = None
    check("no key without an AIOC (dead carrier)", p._set_ptt(True) is False and not r.tx)
    p.usb = '/sys/x#9'
    tick(p)
    check("keys again once it is back", p._set_ptt(True) is True and r.tx)
    check("TX audio marked for reopening", p._tx_reopen)
    p._set_ptt(False)

    p, r = plugin('aioc')
    check("AIOC key works", p._set_ptt(True) is True and r.tx and not r.usb)
    check("AIOC release works", p._set_ptt(False) is True and not r.tx and r.usb)
    p._set_ptt(True)
    p._aioc_device.dead = True
    ok = p._set_ptt(False)
    check("AIOC hung with PTT on: CAT releases the radio", ok is True and r.aioc_key and not r.tx, p._ptt_last_error)
    p, r = plugin('aioc')
    p._set_ptt(True)
    dead = p._aioc_device
    dead.dead = True
    p._init_aioc = lambda: (setattr(p, '_aioc_device', Hid(r)), setattr(p, '_hid_stale', False))
    p.usb = '/sys/x#9'
    tick(p)
    check("AIOC re-enumerated: unkeyed, handle replaced", not r.tx and p._aioc_device is not dead)
    check("and keys again", p._set_ptt(True) is True and r.tx)
    p._set_ptt(False)
    p, r = plugin('aioc')
    p._aioc_device.dead = True
    check("failed AIOC key is a failure, line handed back", p._set_ptt(True) is False and r.usb and not r.tx)


def test_tx_stream():
    print("3. TX audio comes back")
    import plugins.th9800 as mod
    p, r = plugin()
    wrote = []

    class Dead:
        def write(self, *a, **k):
            raise OSError('unplugged')
        stop_stream = close = lambda self: None
    p._output_stream, p._tx_queue = Dead(), collections.deque(maxlen=16)
    p._find_alsa_card = lambda name: 3
    real = mod._AplayStream
    mod._AplayStream = lambda card, *a: types.SimpleNamespace(
        write=lambda pcm: wrote.append((card, pcm)), stop_stream=lambda: None, close=lambda: None)
    t = threading.Thread(target=p._tx_writer_loop, daemon=True)
    t.start()
    for _ in range(5):
        p._tx_queue.append(b'old')
    end = time.monotonic() + 3
    while (p._tx_reopen or not p._tx_write_errors) and time.monotonic() < end:
        time.sleep(0.01)
    p._tx_queue.append(b'new')
    time.sleep(0.1)
    p._output_stream = None
    t.join(1)
    mod._AplayStream = real
    check("reopened on the new card", wrote == [(3, b'new')], str(wrote))
    try:
        _NoStream().write(b'')
        check("missing AIOC raises", False)
    except OSError:
        check("missing AIOC raises", True)


def post(gw, **cmd):
    out = []
    h = types.SimpleNamespace(send_response=lambda *a: None, send_header=lambda *a: None,
                              end_headers=lambda: None, wfile=types.SimpleNamespace(write=out.append))
    body = json.dumps(cmd).encode()
    h.headers, h.rfile = {'Content-Length': str(len(body))}, types.SimpleNamespace(read=lambda n: body)
    fn = web_routes_radio.handle_catcmd
    fn(h, types.SimpleNamespace(gateway=gw))
    return json.loads(b''.join(out))


def test_web():
    print("4. the web button acts on real state")
    p, r = plugin()
    gw = p._gateway
    gw.th9800_plugin, gw.cat_client = p, p._cat_client
    d = post(gw, cmd='MIC_PTT', state=True)
    check("key", d['ok'] and d['ptt']['state'] == 'tx' and r.tx, str(d))
    d = post(gw, cmd='TOGGLE_RTS')
    check("RTS refused while keyed", not d['ok'] and 'Transmitting' in d['error'], str(d))
    p._tot_expired('th9800')
    d = post(gw, cmd='MIC_PTT', state=False)
    check("release after a time-out stays released", d['ok'] and not d['ptt']['on'] and not r.tx, str(d))
    p._set_ptt(True)                    # a bus keys it
    d = post(gw, cmd='MIC_PTT')
    check("old page's toggle releases what a bus keyed", d['ok'] and not r.tx, str(d))
    r.deaf = 1
    d = post(gw, cmd='MIC_PTT', state=True)
    check("a failed key is reported and not left held",
          not d['ok'] and d['error'] and not d['ptt']['on'] and not p.ptt_active, str(d))


def test_client():
    print("5. CAT client: replies and a dying server")
    srv = socket.create_server(('127.0.0.1', 0))
    seen, conns = [], []

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            conns.append(c)
            threading.Thread(target=talk, args=(c,), daemon=True).start()

    def talk(c):
        for line in c.makefile('rb'):
            cmd = line.decode().strip()
            if cmd.startswith('!pass'):
                c.sendall(b'Login Successful\n')
                continue
            seen.append(cmd)
            name, _, arg = cmd[1:].partition(' ')
            echo = f'CMD{{{name}[{arg}]}}' if arg else f'CMD{{{name}}}'
            if cmd == '!ptt off':
                c.sendall(b'CMD{ptt[on]} radio=True True\n\n')   # late answer to the key
                c.sendall(b'\xaa\xfd\x02\x15\x00\x17\n')         # TX icon off
                c.sendall(f'{echo} radio=False False\n'.encode())
            elif cmd == '!ptt on':
                c.sendall(f'{echo} radio=True True\n'.encode())
            else:
                c.sendall(f'{echo} serial connected\n'.encode())
    threading.Thread(target=serve, daemon=True).start()
    tmp = tempfile.TemporaryDirectory()
    os.chdir(tmp.name)              # connect() opens cat_debug.log here
    cat = RadioCATClient('127.0.0.1', srv.getsockname()[1], 'x')
    check("connects", cat.connect())
    cat.start_background_drain()
    check("key reply", (cat.ptt(True) or '').endswith('radio=True True') and cat._radio_tx is True)
    r = cat.ptt(False)
    check("late reply to the key is not taken for the release", r == 'CMD{ptt[off]} radio=False False', repr(r))
    check("radio state follows", cat._radio_tx is False)
    conns[0].shutdown(socket.SHUT_RDWR)
    time.sleep(0.8)
    r = cat.ptt(False)
    check("link reopened and the release sent", r is not None and len(conns) == 2, f"{r!r} {len(conns)}")
    cat._parse_radio_packet(b'\x15\x81')
    check("radio's own TX icon is followed", cat._radio_tx is True)
    cat._ptt_wanted = True
    cat._parse_radio_packet(bytes([0x04, 0xC0, 0, 0, 0, 0, 0, 8]))
    check("full icon set while keyed doesn't clear it", cat._radio_tx is True)
    cat._ptt_wanted = False
    cat._parse_radio_packet(bytes([0x04, 0xC0, 0, 0, 0, 0, 0, 8]))
    check("after a release it does", cat._radio_tx is False)
    srv.close()
    cat.close()
    os.chdir('/')
    tmp.cleanup()


if __name__ == '__main__':
    test_unkey()
    test_aioc_crash()
    test_tx_stream()
    test_web()
    test_client()
    print("\nALL PASS" if not failed else f"\n{failed} FAILED")
    sys.exit(1 if failed else 0)
