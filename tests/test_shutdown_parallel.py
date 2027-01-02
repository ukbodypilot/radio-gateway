#!/usr/bin/env python3
"""Shutdown stops independent parts side by side, radios still unkeyed first.

Before (tester, 28 Dec 2026): a stop took ~10 s because every part stopped
one after another: the process supervisor 4.5 s (its children one at a time),
each AllStar plugin 1.5 s, speaker ID 1.1 s. Now the supervisor stops its
children together, and cleanup() runs the supervisor, plugins and
background services as parallel jobs, each with its own time limit.
"""

import contextlib
import io
import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from _gw import stub_gateway  # noqa: E402
from _tmpdirs import mkdtemp  # noqa: E402
import core.lifecycle as lifecycle  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class Rec:
    """Stand-in subsystem: logs each call; some calls take `slow[call]` s."""

    def __init__(self, name, log, slow):
        self._n, self._log, self._slow = name, log, slow

    def __getattr__(self, m):
        if m.startswith('__'):
            raise AttributeError(m)

        def call(*a, **k):
            key = f'{self._n}.{m}'
            time.sleep(self._slow.get(key, 0))
            with LOCK:
                self._log.append(key)
            return True if m == 'is_active' else None
        return call


LOCK = threading.Lock()
SUBSYSTEMS = [
    'process_supervisor', 'loop_recorder', 'stream_output', 'mumble', 'speaker_id',
    'transcriber', 'transcription_log', 'automation_engine', 'web_config_server',
    'input_stream', 'output_stream', 'pyaudio_instance', 'bus_manager', 'th9800_plugin',
    'link_server', 'cat_client',
]


def run_cleanup(slow, plugins=(), limit=None):
    log = []
    h = object.__new__(type('Host', (lifecycle._LifecycleMixin,), {}))
    h.__dict__.update(vars(stub_gateway()))
    for a in SUBSYSTEMS:
        setattr(h, a, Rec(a, log, slow))
    h._external_plugins = {p: Rec(p, log, slow) for p in plugins}
    h.config = types.SimpleNamespace(VERBOSE_LOGGING=False)
    h._status_writer = None
    h._watchdog_active = False
    h.running = True
    h.ptt_active = True
    h._dump_audio_trace = lambda: None
    h.set_ptt_state = lambda s: log.append(f'set_ptt({s})')
    if limit is not None:
        h.SHUTDOWN_JOB_LIMIT = limit
    out = io.StringIO()
    t0 = time.monotonic()
    with contextlib.redirect_stdout(out):
        h.cleanup()
    return log, out.getvalue(), time.monotonic() - t0, h


print("1. slow independent parts overlap")
slow = {'process_supervisor.shutdown_all': 0.6, 'usrp.cleanup': 0.6, 'usrp2.cleanup': 0.6,
        'speaker_id.stop': 0.6, 'loop_recorder.stop': 0.6}
log, out, took, h = run_cleanup(slow, plugins=('usrp', 'usrp2'))
check("five 0.6 s stops take well under their 3 s sum", took < 1.6, f"{took:.2f}s")
check("all of them ran", all(k in log for k in slow), str([k for k in slow if k not in log]))
check("finishes", 'Shutdown complete' in out)
unkeys = ['bus_manager.stop', 'set_ptt(False)', 'th9800_plugin.execute', 'link_server.release_all_ptt']
check("radios are unkeyed before anything else", sorted(log[:4]) == sorted(unkeys), str(log[:6]))
check("running is cleared", h.running is False)
i = log.index
check("supervisor reaped before the stream and Mumble close",
      i('process_supervisor.shutdown_all') < i('stream_output.cleanup') < i('input_stream.close')
      and i('process_supervisor.shutdown_all') < i('mumble.stop'))
check("transcriber stops before speaker ID and the log it feeds",
      i('transcriber.stop') < i('speaker_id.stop') < i('transcription_log.close'))

print("\n2. a stuck part has its own time limit")
log, out, took, _ = run_cleanup({'usrp.cleanup': 5.0}, plugins=('usrp',), limit=0.3)
check("cleanup goes on without it", took < 1.5, f"{took:.2f}s")
check("and names it", 'plugin usrp still stopping' in out, out)
check("the ordered tail still runs", 'pyaudio_instance.terminate' in log and 'Shutdown complete' in out)

print("\n3. the supervisor stops its children together")
import process_supervisor as ps  # noqa: E402

sup = ps.ProcessSupervisor(log_dir=mkdtemp('sup_parallel_'))
for n in ('a', 'b', 'c', 'd'):
    sup.add(n, ['true'], autostart=False)
stopped = []
sup.stop = lambda n, timeout=5.0: (time.sleep(0.5), stopped.append(n))
t0 = time.monotonic()
sup.shutdown_all(timeout=1.0)
took = time.monotonic() - t0
check("four 0.5 s stops in about 0.5 s", took < 1.2, f"{took:.2f}s")
check("every child stopped", sorted(stopped) == ['a', 'b', 'c', 'd'], stopped)


def bad_stop(n, timeout=5.0):
    if n == 'b':
        raise RuntimeError('boom')
    stopped.append(n)


stopped.clear()
sup.stop = bad_stop
out = io.StringIO()
with contextlib.redirect_stdout(out):
    sup.shutdown_all(timeout=1.0)
check("one failing stop doesn't stop the others", sorted(stopped) == ['a', 'c', 'd'], stopped)
check("the failure is named", 'Sup:b' in out.getvalue(), out.getvalue())

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
