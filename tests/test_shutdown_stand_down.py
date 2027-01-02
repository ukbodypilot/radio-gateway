#!/usr/bin/env python3
"""The TH-9800 audio reader and Broadcastify stand down once the gateway stops.

Before (tester, 28 Dec 2026): during shutdown both kept trying to reconnect.
systemd's SIGTERM goes to the whole service, so arecord and the stream's
encoder die with the gateway; the TH-9800 reader saw arecord exit and reopened
it, and Broadcastify saw a drop and started reconnecting, while the rest of the
gateway was stopping. The signal handler sets gateway.running = False first,
but neither loop looked at it (the SDR watchdog, in the monitor loop, does).
"""

import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


print("\n1. TH-9800 reader: arecord killed by the shutdown is not reopened")
import plugins.th9800 as th  # noqa: E402

opens = []


class DeadStdout:
    def read(self, n):
        return b''              # arecord was killed: EOF


class FakeProc:
    pid = 4242
    stdout = DeadStdout()

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


def run_reader(gateway_running_after_open):
    p = object.__new__(th.TH9800Plugin)
    p._config = types.SimpleNamespace(AUDIO_CHUNK_SIZE=2400, AUDIO_RATE=48000,
                                      AUDIO_CHANNELS=1, AIOC_DEVICE_NAME='All-In-One')
    gw = types.SimpleNamespace(running=True)
    p._gateway = gw
    p._rx_running = True
    p._stream_restart_count = 0
    p._find_alsa_card = lambda name: 1
    opens.clear()

    def fake_popen(*a, **k):
        opens.append(a)
        gw.running = gateway_running_after_open
        if len(opens) >= 3:
            p._rx_running = False      # bound the "before" behaviour
        return FakeProc()

    real_popen, real_sleep = th.subprocess.Popen, th.time.sleep
    th.subprocess.Popen = fake_popen
    th.time.sleep = lambda s: None
    try:
        t = threading.Thread(target=p._rx_reader_loop, daemon=True)
        t.start()
        t.join(3)
    finally:
        th.subprocess.Popen, th.time.sleep = real_popen, real_sleep
    return t.is_alive(), len(opens)


alive, n = run_reader(gateway_running_after_open=False)
check("reader exits once the gateway is stopping", not alive)
check("arecord opened once, not reopened", n == 1, f"{n} opens")
alive, n = run_reader(gateway_running_after_open=True)
check("while running, a dead arecord is still reopened", n >= 2, f"{n} opens")

print("\n2. Broadcastify: a drop during shutdown starts no reconnect")
from sources.stream_output import StreamOutputSource as S  # noqa: E402


def bare_stream(gw):
    s = object.__new__(S)
    S._init_recovery(s)
    s.gateway = gw
    s._was_connected = True
    s.connected = False
    s._encoder = None
    return s


gw = types.SimpleNamespace(running=False)
s = bare_stream(gw)
s._trigger_reconnect()
check("no owner thread started while the gateway is stopping", s._supervisor_thread is None)
check("standing down", s._standing_down)

gw.running = True
s = bare_stream(gw)
started = []
s._owner_loop = lambda: started.append(1)
s._trigger_reconnect()
time.sleep(0.05)
check("while running, a drop still wakes the owner", started == [1])

gw = types.SimpleNamespace(running=True)
s = bare_stream(gw)
s.SUPERVISOR_INTERVAL = 0.05
attempts = []
s._attempt = lambda forced=False: attempts.append(forced)
t = threading.Thread(target=s._owner_loop, daemon=True)
t.start()
s._wake.set()
time.sleep(0.2)
gw.running = False
time.sleep(0.2)
check("a running owner exits once the gateway stops", not t.is_alive())
check("and reports shutdown", s.state == 'shutdown', s.state)
bare = object.__new__(S)
S._init_recovery(bare)
check("a stream with no gateway (tests, tools) is not standing down", not bare._standing_down)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
