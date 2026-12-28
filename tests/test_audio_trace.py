#!/usr/bin/env python3
"""The audio trace: one field list for the writer and the dump.

1. core/transmit.py builds each row as a TraceRow by name, with every field.
2. The dump's column constants follow TRACE_FIELDS.
3. dump_audio_trace() writes every section from a synthetic recording.
"""
import ast
import collections
import os
import random
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401
import audio_trace as at  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


print("1. the writer names every field")
src = open(os.path.join(ROOT, 'core', 'transmit.py')).read()
calls = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
         and isinstance(n.func, ast.Name) and n.func.id == 'TraceRow']
check('transmit.py builds one TraceRow', len(calls) == 1)
kw = [k.arg for k in calls[0].keywords] if calls else []
check('by name, every field, nothing positional', calls and not calls[0].args and sorted(kw) == sorted(at.TRACE_FIELDS),
      str(set(at.TRACE_FIELDS) ^ set(kw)))

print("\n2. the dump's columns")
check('constants follow the field list', (at.T, at.MXST, at.SDR1_DISC, at.GC_EVENTS) ==
      tuple(at.TRACE_FIELDS.index(n) for n in ('t', 'mixer_state', 'sdr1_disc', 'gc_events')))

print("\n3. a dump from a synthetic recording")
random.seed(5)
rows, t = [], 0.0
for i in range(400):
    t += 0.05 + random.random() * 0.03
    got = random.random() > 0.3
    st = {'sdrs': {'SDR1': {'ducked': random.random() > 0.5, 'inc': got, 'sig': got}},
          'is_ducked': random.random() > 0.5, 'aioc_ducks': random.random() > 0.7,
          'other_active': random.random() > 0.6, 'aioc_gap': random.random() > 0.9}
    v = dict.fromkeys(at.TRACE_FIELDS, 0)
    v.update(t=t, dt=50 + random.random() * 40, mixer_got=got, mixer_sources=random.choice(['', 'SDR1', 'AIOC']),
             mixer_ms=random.random(), outcome=random.choice(['sent', 'ptt']), spk_ok=True, spk_qd=3,
             data_rms=1000.0 if got else 0, data_len=4800 if got else 0, mixer_state=st, rebro='',
             sdr2_sb_after=-1, kv4p_returned_data=False, sdr_q=2, aioc_q=1, sdr2_q=-1)
    rows.append(at.TraceRow(**v))
gw = types.SimpleNamespace(
    _audio_trace=collections.deque(rows), sdr_plugin=None, _audio_trace_t0=1.0, bus_manager=None,
    _trace_events=collections.deque([(2.0, 'key', 'i')]),
    _spk_trace=collections.deque((0.05 * k, 5.0, 10.0, 2, 4800, k % 7 == 0, False) for k in range(200)),
    config=types.SimpleNamespace(AUDIO_CHUNK_SIZE=2400))
out = os.path.join(tempfile.mkdtemp(prefix='rg_trace_'), 'trace.txt')
path = at.dump_audio_trace(gw, out_path=out)
text = open(out).read() if path else ''
for heading in ('TICK TIMING', 'MIXER OUTPUT', 'DOWNSTREAM OUTCOME', 'PER-TICK DETAIL', 'EVENTS', 'SPEAKER THREAD',
                'End of trace (400 main ticks, 200 speaker iterations)'):
    check(f'has {heading}', heading in text)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
