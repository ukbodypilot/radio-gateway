#!/usr/bin/env python3
"""Ways a radio used to be left keyed, or the gateway to be wrong about it.

Real link server, client, endpoint lease, bus worker, plugin and CAT client;
the radios are fakes. Run: python3 tests/test_ptt_hardening.py
"""
import contextlib
import io
import os
import socket
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

from audio_bus import SimplexRepeaterBus, _PttWorker                 # noqa: E402
from cat_client import RadioCATClient                                # noqa: E402
from core.ptt import _PTTMixin                                       # noqa: E402
import gateway_setup                                                 # noqa: E402
import radio_gateway                                                 # noqa: E402
from gateway_link import GatewayLinkClient  # noqa: E402
from link_server import GatewayLinkServer  # noqa: E402
from link_endpoint import PttLease                                   # noqa: E402
from _cfg import stub_config                                         # noqa: E402
from plugins.th9800 import TH9800Plugin                              # noqa: E402

os.chdir(tempfile.mkdtemp())        # cat_client writes cat_debug.log in the cwd
NS = types.SimpleNamespace
failed = 0


def check(name, ok, detail=''):
    global failed
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))
    failed += not ok


def until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        time.sleep(0.02)
    return bool(cond())


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()):
        yield


class Radio:
    """An endpoint plugin. `deaf` = number of unkeys it will not accept."""

    def __init__(self):
        self.tx, self.log, self.deaf, self.delay, self.refuse = False, [], 0, 0, False

    def execute(self, cmd):
        time.sleep(self.delay)
        state = cmd.get('state', not self.tx)
        self.log.append(state)
        if state and self.refuse:
            return {'ok': False, 'error': 'refused'}
        if not state and self.deaf:
            self.deaf -= 1
            return {'ok': False, 'error': 'no ACK'}
        self.tx = state
        return {'ok': True, 'ptt': state}


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def server(port, tot=0):
    v = GatewayLinkServer(port=port, ptt_timeout=tot, on_register=lambda i: None,
                          bind='127.0.0.1', enroll_new=False,
                          enroll_path=os.path.abspath('enroll.json'))
    v.start()
    return v


def endpoint(port, radio, lease=True):
    """lease=False is an endpoint from before PttLease existed."""
    le = PttLease(radio) if lease else None
    heard = le.heard if le else (lambda: None)

    def on_command(cmd):
        heard()
        return le.ptt(cmd) if le else radio.execute(cmd)
    c = GatewayLinkClient('127.0.0.1', port, 'ep', capabilities={'ptt': True}, plugin_name='x',
                          on_command=on_command, on_status=lambda s: heard(),
                          on_disconnect=(lambda: le.release('link lost')) if le else None)
    c.start()
    return c, le


def key(srv, radio):
    assert until(lambda: 'ep' in srv.get_endpoint_names(), 10)
    time.sleep(0.2)
    srv.send_command_to('ep', {'cmd': 'ptt', 'state': True})
    assert until(lambda: radio.tx)


def test_link_loss():
    print("1. an endpoint does not outlive its gateway's key")
    port, r = free_port(), Radio()
    with quiet():
        srv = server(port)
        cl, le = endpoint(port, r)
        key(srv, r)
        r.deaf = 5                      # more than the inline tries
        with srv._endpoints_lock:       # a crash: no goodbye, no unkey sent
            srv._endpoints['ep'].sock.shutdown(socket.SHUT_RDWR)
        ok = until(lambda: not r.tx, 10)
    check("link drops while keyed: unkeyed, retried until accepted", ok, str(r.log))
    with quiet():
        key(srv, r)
        srv.stop()
    check("gateway shutdown unkeys first", until(lambda: not r.tx, 1), str(r.log))
    cl.stop()

    r = Radio()
    with quiet():
        port = free_port()
        srv = server(port)
        cl, _ = endpoint(port, r, lease=False)
        key(srv, r)
        with srv._endpoints_lock:
            srv._endpoints['ep'].sock.shutdown(socket.SHUT_RDWR)
        time.sleep(0.3)
        was = r.tx
        ok = until(lambda: not r.tx, 10)
    check("old endpoint: released when it reconnects", was and ok, f"{was} {r.log}")
    cl.stop()
    srv.stop()

    r = Radio()
    le = PttLease(r)
    le.SILENCE = 0.4
    with quiet():
        le.ptt({'cmd': 'ptt', 'state': True})
        for _ in range(8):
            time.sleep(0.1)
            le.heard()
        held = r.tx
        ok = until(lambda: not r.tx, 2)
    check("heartbeats keep it keyed, silence releases it", held and ok, str(r.log))
    r.log.clear()
    with quiet():
        le.release('again')
    check("nothing is sent when the gateway holds no key (packet, hand mic)", r.log == [])
    le.SILENCE = 60
    with quiet():
        le.ptt({'cmd': 'ptt', 'state': True})
        r.deaf = 4
        le.release('x')
        le.ptt({'cmd': 'ptt', 'state': True})   # a new order while retrying
        time.sleep(1.3)
    check("a new key-up stops the old release from cutting it off", r.tx)


def plugin(delay=0.0, ok=True):
    p = TH9800Plugin()
    p._config, p._ptt_method, p.log = stub_config(TX_RADIO='th9800'), 'software', []

    def soft(state):
        time.sleep(delay)
        p.log.append(state)
        return p.ok
    p.ok, p._ptt_via_software = ok, soft
    return p


class Gw(_PTTMixin):
    def __init__(self, p, tx):
        self.config, self.th9800_plugin = stub_config(TX_RADIO=tx), p
        self.manual_ptt_mode, self.ptt_active = True, False
        self.link_endpoints, self.sent = {}, []
        self.link_server = NS(send_command_to=lambda n, c: self.sent.append((n, c['state'])))


def test_worker():
    print("2. a bus going away, and key-ups that fail")
    p = plugin(0.4)
    w = _PttWorker('t', lambda: [p])
    w.request(True)
    time.sleep(0.1)
    w.shutdown()
    check("reload during the key-up: unkeyed", p.log == [True, False] and not p._ptt_active, str(p.log))
    p = plugin(0.4)
    w = _PttWorker('t', lambda: [p])
    w.request(True)
    time.sleep(0.1)
    w.shutdown(timeout=0.05)
    check("...even when it outlasts the shutdown", until(lambda: p.log == [True, False], 2), str(p.log))
    w.request(True)
    time.sleep(0.1)
    check("a closed worker can't key", p.log == [True, False], str(p.log))

    r = Radio()
    r.refuse = True
    w = _PttWorker('t', lambda: [r])
    w.RETRY = 0.1
    with quiet():
        w.request(True)
        time.sleep(0.25)
        not_yet = w.applied
        r.refuse = False
        ok = until(lambda: w.applied, 2)
    check("failed key-up is not reported as applied", not not_yet)
    check("and is retried until it works", ok and r.tx, str(r.log))
    w.request(False)
    check("released", until(lambda: not r.tx))
    r.refuse = True
    r.log.clear()
    with quiet():
        w.request(True)
        until(lambda: r.log)
        w.request(False)
        time.sleep(0.4)
    check("giving up after a failed key-up still sends the unkey", r.log[-1] is False, str(r.log))
    n = len(r.log)
    time.sleep(0.3)
    check("and stops retrying", len(r.log) == n)
    w.shutdown()

    good, bad = Radio(), Radio()
    bad.refuse = True
    w = _PttWorker('t', lambda: [good, bad])
    w.RETRY = 0.1
    with quiet():
        w.request(True)
        time.sleep(0.4)
    check("one radio failing doesn't hold back the other", w.applied and good.log == [True], str(good.log))
    w.shutdown()

    bus = SimplexRepeaterBus('s', stub_config(SIMPLEX_TAIL_TIME=0.0))
    bus.KEY_WAIT = 0.3
    loud = b'\x00\x40' * 2400
    feed = {'a': loud}
    dead = Radio()
    dead.refuse, dead.name = True, 'b'
    dead.get_audio, dead.put_audio = (lambda n: (None, False)), (lambda pcm: dead.log.append('audio'))
    bus.set_side_a(NS(name='a', get_audio=lambda n: (feed['a'], False)))
    bus.set_side_b(dead)
    with quiet():
        bus.tick(2400)
        feed['a'] = None
        ok = until(lambda: bus.tick(2400) and bus._state == bus.IDLE and dead.log, 3)
        time.sleep(0.1)
    check("store-and-forward gives up on a radio that won't key", ok, bus._state)
    check("and never plays into it", 'audio' not in dead.log, str(dead.log))
    bus.shutdown()


def test_owners():
    print("3. who is keying")
    p = plugin()
    gw = Gw(p, 'th9800')
    w = _PttWorker('ann', lambda: [p])
    gw.set_ptt_state(True)
    w.request(True)
    until(lambda: w.applied)
    check("both listed", p.ptt_view()['by'] == ['bus:ann', 'operator'], str(p.ptt_view()))
    w.request(False)
    time.sleep(0.2)
    check("announcement ending leaves the operator keyed", p._ptt_active and p.log == [True], str(p.log))
    gw.set_ptt_state(False)
    check("operator's release unkeys", not p._ptt_active and p.log == [True, False])
    w.request(True)
    until(lambda: p._ptt_active)
    p.execute({'cmd': 'ptt', 'state': False})
    check("operator can stop a bus", not p._ptt_active, str(p.ptt_view()))
    w.shutdown()

    sent = []
    srv = GatewayLinkServer(port=0, ptt_timeout=0.3)
    srv._send_to = lambda n, f, payload: sent.append(payload.decode())
    srv.send_command_to('ep', {'cmd': 'ptt', 'state': True})
    srv.send_command_to('ep', {'cmd': 'ptt', 'state': True, 'owner': 'bus:x'})
    r = srv.send_command_to('ep', {'cmd': 'ptt', 'state': False, 'owner': 'bus:x'})
    check("same for endpoints", r is False and 'false' not in ''.join(sent), str(sent))
    check("the owner stays on the gateway", 'owner' not in ''.join(sent))
    with quiet():
        ok = until(lambda: 'false' in ''.join(sent), 2)
    check("the time-out overrides everyone", ok and srv.ptt_holders('ep') == [])
    t0 = time.monotonic()
    r = srv.send_command_to_and_wait('ep', {'cmd': 'ptt', 'state': True})
    check("a locked-out key says so at once", not r['ok'] and 'time-out' in r['error']
          and time.monotonic() - t0 < 1, str(r))


def test_tx_radio():
    print("4. manual PTT goes to the radio that was chosen")
    p = plugin()
    gw = Gw(p, 'd75')
    with quiet():
        gw.set_ptt_state(True)
    check("d75 missing: nothing keyed, toggle reset",
          p.log == [] and not gw.ptt_active and not gw.manual_ptt_mode, str(p.log))
    gw.link_endpoints = {'hand': NS(plugin_type='d75')}
    gw.set_ptt_state(True)
    check("d75 present: keyed, TH-9800 left alone", gw.sent == [('hand', True)] and p.log == [])
    gw.set_ptt_state(False)
    gw.config.TX_RADIO = 'th9800'
    gw.set_ptt_state(True)
    gw.config.TX_RADIO = 'd75'
    gw.set_ptt_state(False)
    check("changed while keyed: the keyed radio is released",
          p.log == [True, False] and len(gw.sent) == 2, f"{p.log} {gw.sent}")


def fake_cat_server(port, seen, conns):
    s = socket.create_server(('127.0.0.1', port))

    def run():
        while True:
            c, _ = s.accept()
            conns.append(c)
            for line in c.makefile():
                line = line.strip()
                seen.append(line)
                echo = 'CMD{' + line[1:].replace(' ', '[', 1) + (']}' if ' ' in line else '}')
                c.sendall((('Login Successful' if line.startswith('!pass') else
                            echo + {'!serial status': ' serial disconnected',
                                    '!serial connect': ' serial connected',
                                    '!rts True': ' True'}.get(line, ' ?')) + '\n').encode())
    threading.Thread(target=run, daemon=True).start()


def test_start_without():
    print("5. starting before the CAT server or the AIOC is there")
    port, seen = free_port(), []
    p = TH9800Plugin()
    cfg = stub_config(ENABLE_TH9800=True, CAT_HOST='127.0.0.1', CAT_PORT=port, CAT_PASSWORD='x',
             AUDIO_RATE=48000, AUDIO_CHANNELS=1, AUDIO_CHUNK_SIZE=2400, AIOC_VID=0xDEAD,
             AIOC_PID=0xBEEF, AIOC_DEVICE_NAME='no such card', PTT_METHOD='software',
             ENABLE_HIGHPASS_FILTER=False, HIGHPASS_CUTOFF_FREQ=500,
             ENABLE_LOWPASS_FILTER=True, LOWPASS_CUTOFF_FREQ=2500)
    p._init_audio_streams = lambda: False
    with quiet():
        ok = p.setup(cfg)
    c = p._cat_client
    check("plugin runs without the AIOC", ok is True)
    check("CAT client kept, not shown as connected", c is not None and not c.connected
          and not p.get_status()['cat_connected'])
    r = p.execute({'cmd': 'ptt', 'state': True})
    check("keying refused, with the reason", not r['ok'] and 'AIOC' in r['error'], str(r))
    q = p._processor
    check("filter settings are used", (q.enable_hpf, q.hpf_cutoff, q.enable_lpf, q.lpf_cutoff)
          == (False, 500, True, 2500))
    conns = []
    fake_cat_server(port, seen, conns)
    with quiet():
        ok = until(lambda: c.connected and c._rts_usb, 12)
    check("connects by itself, opens the serial port", ok and '!serial connect' in seen, str(seen))
    # Wait for each reconnect to FINISH: it sets _open_serial as its last step,
    # which used to overwrite the next round's value now and then.
    finished, reopen = [], c.reopen

    def tracked():
        ok = reopen()
        if ok and '!serial status' in seen:
            finished.append(1)
        return ok
    c.reopen = tracked
    for closed_by_us in (False, True):
        c._open_serial = not closed_by_us
        seen.clear()
        finished.clear()
        with quiet():
            conns[-1].shutdown(socket.SHUT_RDWR)        # the server restarts, its port closed
            until(lambda: finished, 15)
        check("CAT server restarts: " + ("serial port left closed if the operator closed it" if closed_by_us
                                         else "serial port opened again"),
              '!serial status' in seen and ('!serial connect' in seen) != closed_by_us, str(seen))
    with quiet():
        p.teardown()


def test_split_packet():
    print("6. a radio packet containing a newline byte, split across reads")
    a, b = socket.socketpair()
    c, got = RadioCATClient('x', 0), []
    c._sock, c._parse_radio_packet = a, lambda d: got.append(bytes(d))
    body = bytes([3, 0x0A, 0x11, 0x22])
    cs = len(body)
    for x in body:
        cs ^= x
    data = b'\xAA\xFD\x04' + body + bytes([cs]) + b'\n'

    def srv():
        b.recv(100)
        for i in range(len(data)):
            b.sendall(data[i:i + 1])
            time.sleep(0.005)
        b.sendall(b'CMD{ptt[off]} radio=False False\n')
    threading.Thread(target=srv, daemon=True).start()
    r = c._send_cmd('!ptt off')
    check("packet intact", got == [body], str(got))
    check("reply intact", r == 'CMD{ptt[off]} radio=False False', str(r))


def test_restart():
    print("7. a restart doesn't wait for the TH-9800")
    p, go, log = plugin(), threading.Event(), []
    real = gateway_setup._cat_connect
    cat = NS(connected=True)

    def slow(gw, c):
        log.append(c)
        go.wait(5)
        raise OSError('serial gone')
    gateway_setup._cat_connect = slow
    with quiet():
        t0 = time.monotonic()
        gateway_setup.setup_cat_connect(NS(cat_client=cat, th9800_plugin=p))
        took = time.monotonic() - t0
        check_busy = p.execute({'cmd': 'ptt', 'state': True})
        off = p.execute({'cmd': 'ptt', 'state': False})
        go.set()
        until(lambda: not p.setup_busy)
        after = p.execute({'cmd': 'ptt', 'state': True})
    gateway_setup._cat_connect = real
    check("CAT setup runs in the background", took < 1 and log == [cat], f"{took:.1f}s")
    check("keying refused meanwhile, with the reason",
          not check_busy['ok'] and 'set up' in check_busy['error'], str(check_busy))
    check("an unkey is not", off['ok'])
    check("allowed afterwards, even if the setup failed", after['ok'] and p.log == [True], str(after))

    ran = []
    real_run = radio_gateway.subprocess.run
    radio_gateway.subprocess.run = lambda argv, **k: ran.append(argv)
    try:
        radio_gateway._cleanup_services(stub_config(ENABLE_TH9800=True))
    finally:
        radio_gateway.subprocess.run = real_run
    stop = [a for a in ran if 'th9800-cat.service' in a]
    check("stopping the CAT service never waits (systemd deadlock)",
          len(stop) == 1 and '--no-block' in stop[0], str(ran))


for t in (test_link_loss, test_worker, test_owners, test_tx_radio, test_start_without, test_split_packet,
          test_restart):
    t()
print("\nALL PASS" if not failed else f"\n{failed} FAILED")
sys.stdout.flush()
os._exit(1 if failed else 0)
