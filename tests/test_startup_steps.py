#!/usr/bin/env python3
"""Start-up is an ordered list of named steps, and the order holds.

gateway_setup.SETUP_STEPS (setup_audio) and _LifecycleMixin.SUBSYSTEM_STEPS
(run) list every phase. This checks the ordering constraints written next
to them, that no setup_* function is left out of the list, and that a step
that raises is reported while the rest still run.
"""
import inspect
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401
from _gw import stub_gateway  # noqa: E402
import gateway_setup as gs  # noqa: E402
from core.lifecycle import _LifecycleMixin  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def before(steps, a, b):
    names = [n for n, _ in steps]
    check(f'{a} before {b}', a in names and b in names and names.index(a) < names.index(b),
          f'{names}')


print("1. setup_audio steps")
names = [n for n, _ in gs.SETUP_STEPS]
check('names are unique', len(names) == len(set(names)))
check('every step is callable', all(callable(f) for _, f in gs.SETUP_STEPS))
before(gs.SETUP_STEPS, 'SDR', 'TH-9800')
before(gs.SETUP_STEPS, 'TH-9800', 'CAT connect')
before(gs.SETUP_STEPS, 'Gateway link', 'KV4P endpoints')
before(gs.SETUP_STEPS, 'Cloudflare tunnel', 'Google Drive')
listed = {f.__name__ for _, f in gs.SETUP_STEPS}
phases = {n for n, f in inspect.getmembers(gs, inspect.isfunction)
          if n.startswith('setup_') and f.__module__ == 'gateway_setup'}
check('every setup_* phase is in SETUP_STEPS', phases <= listed, str(sorted(phases - listed)))

print("\n2. run() subsystem steps")
sub = _LifecycleMixin.SUBSYSTEM_STEPS
before(sub, 'Speaker ID', 'Transcriber')
for name in ('Loop recorder', 'Automation', 'Transcription log', 'Speaker ID', 'Transcriber'):
    before(sub, name, 'Bus manager')
before(sub, 'Bus manager', 'Plugins')
check('every step is a method of the mixin', all(getattr(_LifecycleMixin, f.__name__, None) is f for _, f in sub))

print("\n3. a step that raises doesn't stop the rest")
gw = stub_gateway()
ran = []


def boom(g):
    raise RuntimeError('step exploded')


gs.run_steps(gw, (('one', lambda g: ran.append(1)), ('two', boom), ('three', lambda g: ran.append(3))), 'test')
check('the steps after it still ran', ran == [1, 3])
rec = {r['name']: r for r in gw._startup_steps}
check('each step is recorded with its time', set(rec) == {'one', 'two', 'three'}
      and all(isinstance(r['seconds'], float) for r in rec.values()))
check('the failure is recorded with its error', not rec['two']['ok'] and 'step exploded' in rec['two']['error']
      and rec['one']['ok'] and rec['three']['ok'])

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
