#!/usr/bin/env python3
"""SDR watchdog: restart rtl_airband or a tuner's parec that died while running.

Before (checked 2026-12-28): nothing did. The start-up retry gave up after
six tries; a parec that exited ended its reader thread but left the tuner
"active", so the bus never restarted it either; and a crashed rtl_airband
stayed down until the daily restart or a click on the SDR page.

Now a watchdog thread checks every 10 s, restarts with growing waits
(10, 30, 60, 120, 300 s) and at most 5 attempts per component, logs each
one, restarts only parec when only parec died, and stays out of the way
while a deliberate restart holds _restart_lock (and for 30 s after any
restart).
"""

import os
import sys
import tempfile
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from plugins import sdr as sdrmod  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class FakeProc:
    def __init__(self, rc=None):
        self.rc = rc

    def poll(self):
        return self.rc


class FakeTuner:
    def __init__(self, name):
        self.name = name
        self._reader_running = True
        self._parec_proc = FakeProc()
        self.restarts = 0
        self._stream_trace = None

    def parec_died(self):
        return sdrmod._TunerCapture.parec_died(self)

    def restart_parec(self):
        self.restarts += 1
        self._parec_proc = FakeProc()
        return True


def make(count=2, expected=2):
    p = sdrmod.SDRPlugin()
    p._sdr_mode = 'dual'
    p._tuner1, p._tuner2 = FakeTuner('SDR1'), FakeTuner('SDR2')
    p.state = {'count': count}
    p.restarts = []
    p._airband_count = lambda: p.state['count']
    p._airband_expected = lambda: expected

    def restart():
        p.restarts.append(p.state['count'])
        p.state['count'] = expected if p.state.get('heals', True) else 0
        return {'ok': p.state.get('heals', True), 'error': None if p.state.get('heals', True) else 'no'}
    p._restart_now = restart
    p._last_restart_end = -1000.0
    p._sdr_usb_id = lambda: p.state.get('usb', '2-4#36')
    p._stop_rtl_airband = lambda: p.state.update(count=0, stops=p.state.get('stops', 0) + 1)
    return p


print("\n1. real _TunerCapture: a dead parec is noticed")
t = sdrmod._TunerCapture.__new__(sdrmod._TunerCapture)
t._reader_running, t._parec_proc = True, FakeProc(None)
check("running parec is fine", not t.parec_died())
t._parec_proc = FakeProc(1)
check("exited parec is noticed although the tuner still looks active", t.parec_died() and t.active)
t._reader_running = False
check("a tuner stopped on purpose (cleanup) is not", not t.parec_died())

# PipeWire restarting kills parec and is not back yet at the first try: a
# failed setup() leaves _reader_running False, which used to read as healthy.
t = sdrmod._TunerCapture.__new__(sdrmod._TunerCapture)
t.name, t._stream_trace, t.audio_level, t._reader_thread = 'SDR1', None, 0, None
t._chunk_queue = sdrmod._queue_mod.Queue()
t._reader_running, t._parec_proc = True, FakeProc(1)
FakeProc.kill, FakeProc.wait = lambda s: None, lambda s, timeout=None: None
tries, back = [], [False]


def setup():
    tries.append(1)
    if back[0]:
        t._reader_running, t._parec_proc = True, FakeProc(None)
    return back[0]


t.setup = setup
p = sdrmod.SDRPlugin()
p._tuner1, p._airband_stopped, p._last_restart_end = t, True, -1000.0
for now in (0, 10, 20):
    p._watchdog_check(float(now))
check("a failed parec restart is tried again", len(tries) == 2, (len(tries), p._wd_last))
back[0] = True
for now in range(30, 200, 10):
    p._watchdog_check(float(now))
check("...and left alone once it works", len(tries) == 3 and t.active and not t.parec_died(), len(tries))

print("\n2. only parec died: only parec restarts")
p = make()
p._tuner2._parec_proc = FakeProc(-9)
p._watchdog_check(0.0)
check("SDR2 parec restarted", p._tuner2.restarts == 1)
check("SDR1 and rtl_airband left alone", p._tuner1.restarts == 0 and p.restarts == [])
check("logged", any('SDR2' in line and 'parec' in line for line in p._wd_last), p._wd_last)

print("\n3. rtl_airband died: restarted, with growing waits and a limit")
p = make(count=0)
p.state['heals'] = False
t0 = 0.0
p._watchdog_check(t0)
check("first restart at once", len(p.restarts) == 1)
p._last_restart_end = -1000.0
p._watchdog_check(t0 + 5)
check("not again inside the 10 s wait", len(p.restarts) == 1)
times = [t0]
now = t0
for wait in (10, 30, 60, 120):
    now += wait
    p._last_restart_end = -1000.0
    p._watchdog_check(now)
    times.append(now)
check("five attempts on the 10/30/60/120 s schedule", len(p.restarts) == 5, p.restarts)
now += 300
p._last_restart_end = -1000.0
p._watchdog_check(now)
check("gives up after five", len(p.restarts) == 5 and p._wd['airband']['gave_up'])
check("says it gave up", any('giving up' in line for line in p._wd_last))
check("status shows it", p.watchdog_status()['components']['airband']['gave_up'])

print("\n4. deliberate restarts are left alone")
p = make(count=0)
p._restart_lock.acquire()
p._watchdog_check(0.0)
p._restart_lock.release()
check("no action while _restart_lock is held", p.restarts == [])
p._last_restart_end = 100.0
p._watchdog_check(110.0)
check("no action in the 30 s after a restart", p.restarts == [])
p._last_restart_end = -1000.0
p._airband_stopped = True
p._watchdog_check(200.0)
check("'stop' from the SDR page keeps it stopped", p.restarts == [])
calls = []
p2 = make()
p2._execute = lambda action, cmd: calls.append(p2._restart_lock.locked()) or {'ok': True}
for action in ('tune', 'tune2', 'restart', 'set_mode', 'single_tune', 'stop'):
    p2.execute({'cmd': action})
check("tune/retune/restart/mode/stop all run under _restart_lock", calls == [True] * 6, calls)
p2.execute({'cmd': 'restart'})
check("a restart after a stop lets the watchdog watch again", p2._airband_stopped is False)

print("\n5. one of two processes missing")
p = make(count=1)
p._watchdog_check(0.0)
check("not restarted before both were seen running (SDR2 that never starts)", p.restarts == [])
p.state['count'] = 2
p._watchdog_check(10.0)
p.state['count'] = 1
p._watchdog_check(20.0)
check("restarted once both had been running and one died", p.restarts == [1])

print("\n6. a healthy spell clears the count")
p = make(count=0)
p._watchdog_check(0.0)
p._last_restart_end = -1000.0
p._watchdog_check(10.0)
p._watchdog_check(10.0 + p.WATCHDOG_RESET_AFTER_S + 1)
check("count cleared after ten healthy minutes", 'airband' not in p._wd, p._wd)

print("\n7. the watchdog thread stops on teardown")
p = make()
p._wd_stop = threading.Event()
p.WATCHDOG_INTERVAL_S = 0.01
th = threading.Thread(target=p._watchdog_loop, daemon=True)
th.start()
p._wd_stop.set()
th.join(1)
check("loop exits", not th.is_alive())

p = make(count=0)
p._gateway = types.SimpleNamespace(running=False)
p.state['usb'] = None
p._tuner1._parec_proc = FakeProc(0)
p._watchdog_check(0.0)
check("gateway shutting down: nothing is restarted", p.restarts == [] and p._tuner1.restarts == 0 and p._wd_last == [])
p._gateway.running, p.state['usb'] = True, '2-4#36'
p._watchdog_check(10.0)
check("...and a running gateway is watched", p.restarts == [0] and p._tuner1.restarts == 1)

print("\n8. receiver unplugged and replugged (rtl_airband keeps running, silent)")
p = make()
p._watchdog_check(0.0)
p._watchdog_check(10.0)
check("plugged in: nothing happens", p.restarts == [] and 'stops' not in p.state)
p.state['usb'] = None
for now in range(20, 900, 10):
    p._watchdog_check(float(now))
check("unplugged: rtl_airband stopped once, no restarts", p.state['stops'] == 1 and p.restarts == [], p.state)
check("status and one log line say so", p.watchdog_status()['receiver_unplugged']
      and sum('unplugged' in line for line in p._wd_last) == 1, p._wd_last)
p.state['usb'] = '2-3#40'
p._watchdog_check(900.0)
check("back: restarted at once", p.restarts == [0] and not p._usb_gone, p.restarts)
p.state['usb'] = '2-3#41'                   # firmware loaded by the restart
p._last_restart_end = 900.0
for now in range(905, 1200, 10):
    p._watchdog_check(float(now))
check("the new number the restart itself causes is not a replug", p.restarts == [0], p.restarts)
p.state['usb'] = '2-3#42'
p._watchdog_check(1200.0)
check("a replug quicker than the check is noticed", p.restarts == [0, 2], p.restarts)
p = make()
p.state['usb'] = None
p._watchdog_check(0.0)
check("no receiver ever seen on USB: left as before", 'stops' not in p.state and p.restarts == [])
p = make()
p._watchdog_check(0.0)
p.state.update(usb=None, heals=False)
p._watchdog_check(10.0)
p.state['usb'] = '2-4#50'
p._watchdog_check(20.0)
p._last_restart_end = -1000.0
p._watchdog_check(30.0)
check("a restart that fails after the replug is tried again", len(p.restarts) == 2, p.restarts)
p = make()
p._watchdog_check(0.0)
p._airband_stopped, p.state['usb'] = True, None
p._watchdog_check(10.0)
p.state['usb'] = '2-4#51'
p._watchdog_check(20.0)
check("stopped on the SDR page: stays stopped", p.restarts == [])

with tempfile.TemporaryDirectory() as d:
    for port, vid, num in (('2-4', '1df7', '36'), ('2-3', '1546', '35')):
        os.mkdir(os.path.join(d, port))
        for name, val in (('idVendor', vid), ('devnum', num)):
            with open(os.path.join(d, port, name), 'w') as f:
                f.write(val + '\n')
    p = sdrmod.SDRPlugin()
    p.USB_DEVICES = d
    check("finds the receiver by its USB vendor", p._sdr_usb_id() == '2-4#36', p._sdr_usb_id())
    p.USB_DEVICES = os.path.join(d, '2-3')
    check("...and says None without one", p._sdr_usb_id() is None)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
