#!/usr/bin/env python3
"""Audio, PTT and plugin code: an exception that can hide a fault is logged.

Before (tester, 28 Dec 2026): about 120 handlers swallowed exceptions with
`pass` (or a bare `return`). Most guard a close() or kill() during teardown
and are harmless, but some hid real faults with nothing in the log, e.g.:
  * the HPF, LPF and noise gate returned the audio unprocessed on any error,
    every tick, so a broken filter just turned itself off;
  * a failed USRP sendto dropped AllStar transmit audio;
  * the loop recorder's writer stopped on an encoder error;
  * a malformed status frame from an endpoint was thrown away.
Those now call log_exc(), which prints once per call site per 5 minutes, so
a fault inside the 50 ms audio loop can't flood the log.

This pins it: in the files below, a broad handler (Exception, OSError or
bare) that only passes / returns / breaks must either guard teardown calls
or log.
"""

import ast
import contextlib
import io
import os
import re
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import _hwstubs  # noqa: E402,F401

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


FILES = ['audio_util.py', 'audio_bus.py', 'bus_manager.py', 'link_server.py', 'core/transmit.py',
         'core/audio_proc.py', 'loop_recorder.py', 'radio_automation.py', 'endpoints_state.py',
         'sources/network.py', 'sources/playback.py', 'sources/stream_output.py',
         'plugins/sdr.py', 'plugins/usrp.py', 'plugins/th9800.py', 'plugins/packet.py']
# A try whose every statement is teardown or bookkeeping may swallow quietly.
TEARDOWN = re.compile(r'\.(close|kill|terminate|wait|join|unlink|remove|shutdown|cleanup|'
                      r'stop_stream|set|clear|cancel|release|flush|get_nowait|put_nowait|'
                      r'stop|rmdir|recv|recvfrom|sendall)\(|^os\.\w+\(|^(\w+\.)?sleep\(|^import ')
# Lookups where failure is the normal "not there" answer (device scans, /proc,
# optional saved files) and the caller carries on with a default.
# Counts as reviewed on 28 Dec 2026; lower them as handlers are logged.
EXPECTED = {'plugins/sdr.py': 4, 'plugins/th9800.py': 4, 'plugins/usrp.py': 3,
            'sources/network.py': 4, 'sources/playback.py': 1, 'sources/stream_output.py': 3,
            'link_server.py': 6, 'loop_recorder.py': 3, 'bus_manager.py': 1}


def quiet_handlers(path):
    tree = ast.parse(open(os.path.join(REPO, path), encoding='utf-8').read())
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Try):
            continue
        for h in n.handlers:
            t = ast.unparse(h.type) if h.type else 'bare'
            if not re.search(r'Exception|OSError|bare', t):
                continue
            calls_something = any(isinstance(x, ast.Call) for s in h.body for x in ast.walk(s))
            if calls_something:
                continue
            body = [ast.unparse(s).split('\n')[0] for s in n.body]
            if all(TEARDOWN.search(b) for b in body):
                continue
            out.append(h.lineno)
    return out


print("1. no new silent handlers in audio / PTT / plugin code")
for f in FILES:
    found = quiet_handlers(f)
    allowed = EXPECTED.get(f, 0)
    check(f"{f}: {len(found)} quiet handler(s), at most {allowed}", len(found) <= allowed,
          f"lines {found}")

print("\n2. a failing filter is logged, once per site per interval")
import log_util  # noqa: E402
import audio_util  # noqa: E402

cfg = types.SimpleNamespace(AUDIO_RATE=48000, AUDIO_CHUNK_SIZE=2400)
proc = object.__new__(audio_util.AudioProcessor)
proc.config = cfg
proc.hpf_cutoff = 'not a number'     # makes the filter design raise
proc.highpass_state = None
pcm = b'\x01\x00' * 2400
out = io.StringIO()
log_util._last.clear()
with contextlib.redirect_stdout(out):
    r1 = proc._apply_hpf(pcm)
    r2 = proc._apply_hpf(pcm)
check("audio still passes through", r1 == pcm and r2 == pcm)
check("logged once, not every tick", out.getvalue().count('[swallowed]') == 1, out.getvalue())

print("\n3. a failed USRP send is logged")
import plugins.usrp as usrp  # noqa: E402
import numpy as np  # noqa: E402


class DeadSock:
    def sendto(self, *a):
        raise OSError(101, 'Network is unreachable')


p = object.__new__(usrp.UsrpPlugin)
p._seq = 0
p._sock = DeadSock()
p.remote_host, p.remote_port = '192.0.2.1', 34001
p.pkts_tx = 0
send = next(v for k, v in vars(usrp.UsrpPlugin).items()
            if callable(v) and 'sendto' in (getattr(v, '__code__', None) and v.__code__.co_names or ()))
out = io.StringIO()
log_util._last.clear()
with contextlib.redirect_stdout(out):
    try:
        send(p, np.zeros(160, dtype=np.int16), True)
    except TypeError:
        send(p, np.zeros(160, dtype=np.int16))
check("network error is logged", 'Network is unreachable' in out.getvalue(), out.getvalue())

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
