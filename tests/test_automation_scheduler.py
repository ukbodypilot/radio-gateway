#!/usr/bin/env python3
"""The automation scheme parser and scheduler (radio_automation.py).

Runs the real SchemeParser and AutomationEngine._check_tasks with the clock
passed in, and records which tasks would start instead of starting them.
"""
import os
import random
import sys
import tempfile
import threading
import types
import contextlib
import io
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _hwstubs  # noqa: E402,F401
from radio_automation import AutomationEngine, SchemeParser  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + str(detail) if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


P = SchemeParser()
print("1. schedules")
sc = P.parse_schedule('every 2h')
check('fixed interval', sc.type == 'interval' and sc.interval_min == sc.interval_max == 7200)
sc = P.parse_schedule('every 30-90m')
check('random range', sc.interval_min == 1800 and sc.interval_max == 5400
      and all(1800 <= sc.next_interval() <= 5400 for _ in range(50)))
sc = P.parse_schedule('every 1.5h')
check('fractional hours', sc.interval_min == 5400)
sc = P.parse_schedule('at 07:30 jitter=10m')
check('daily with jitter', sc.type == 'daily' and (sc.at_hour, sc.at_minute, sc.jitter) == (7, 30, 600))
with contextlib.redirect_stdout(io.StringIO()):
    sc = P.parse_schedule('whenever')
check('unknown falls back to hourly', sc.type == 'interval' and sc.interval_min == 3600)

print("\n2. options")
o = P.parse_options('freq=146.52 duration=5m record=yes max_runs=3 label="Morning net" pl=off')
check('types', o == {'freq': 146.52, 'duration': '5m', 'record': True, 'max_runs': 3,
                     'label': 'Morning net', 'pl': False}, o)

print("\n3. scheme file")
with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as f:
    f.write("# comment\n\nNet | at 19:00 | SDR | tune_and_listen | freq=146.52\n"
            "Scan | every 2-3h | th9800 | scan_repeaters\nbroken | every 1h\n")
    scheme = f.name
with contextlib.redirect_stdout(io.StringIO()):
    tasks = P.parse(scheme)
check('two tasks, short line skipped', [t.name for t in tasks] == ['Net', 'Scan'], tasks)
check('radio and action lower-cased', (tasks[0].radio, tasks[0].action) == ('sdr', 'tune_and_listen'))
check('options parsed', tasks[0].options == {'freq': 146.52})


def engine(lines, start='00:00', end='23:59'):
    with open(scheme, 'w') as f:
        f.write('\n'.join(lines) + '\n')
    e = AutomationEngine.__new__(AutomationEngine)
    e._config = types.SimpleNamespace(AUTOMATION_START_TIME=start, AUTOMATION_END_TIME=end)
    e._parser = P
    e._tasks, e._task_state = [], {}
    e._lock = threading.Lock()
    e._scheme_file = scheme
    e.started = []
    e._launch = lambda t: e.started.append(t.name)
    with contextlib.redirect_stdout(io.StringIO()):
        e.reload_scheme()
    return e


print("\n4. interval tasks")
e = engine(['A | every 10m | sdr | tune_only'])
first = e._task_state['A']['next_run']
e._check_tasks(now_mono=first - 1, now_dt=datetime(2026, 1, 1, 12, 0))
check('not due before next_run', e.started == [])
e._check_tasks(now_mono=first, now_dt=datetime(2026, 1, 1, 12, 0))
check('due at next_run', e.started == ['A'])
check('next run moved on by the interval', e._task_state['A']['next_run'] == first + 600)
e._check_tasks(now_mono=first + 1, now_dt=datetime(2026, 1, 1, 12, 0))
check('not started twice', e.started == ['A'])
e = engine(['A | every 10m | sdr | tune_only | start_now=true'])
e._check_tasks(now_mono=e._task_state['A']['next_run'], now_dt=datetime(2026, 1, 1, 12, 0))
check('start_now runs on the first check', e.started == ['A'])
e = engine(['A | every 10m | sdr | tune_only | max_runs=2'])
e._task_state['A']['run_count'] = 2
e._check_tasks(now_mono=1e12, now_dt=datetime(2026, 1, 1, 12, 0))
check('max_runs reached: no more runs', e.started == [])
nr = e._task_state['A']['next_run'] = 123.0
with contextlib.redirect_stdout(io.StringIO()):
    e.reload_scheme()
check('reload keeps a task\'s next run', e._task_state['A']['next_run'] == nr)

print("\n5. daily tasks")
e = engine(['D | at 07:30 | sdr | tune_only'])
e._check_tasks(now_mono=0, now_dt=datetime(2026, 1, 1, 7, 29, 59))
check('not before the time', e.started == [])
e._check_tasks(now_mono=0, now_dt=datetime(2026, 1, 1, 7, 30))
check('at the time', e.started == ['D'])
e._check_tasks(now_mono=0, now_dt=datetime(2026, 1, 1, 9, 0))
check('once a day', e.started == ['D'])
e._check_tasks(now_mono=0, now_dt=datetime(2026, 1, 2, 7, 30, 5))
check('again the next day', e.started == ['D', 'D'])

# Jitter is drawn once a day. Run the 30 s checks across the window on many
# days: the start times should spread evenly over +-10 min, not bunch early.
random.seed(1)
offsets = []
for day in range(1, 201):
    e = engine(['J | at 12:00 jitter=10m | sdr | tune_only'])
    for step in range(-20 * 2, 20 * 2 + 1):           # 11:40 to 12:20, every 30 s
        sec = step * 30
        e._check_tasks(now_mono=0, now_dt=datetime(2026, 1, 1, 12, 0) + timedelta(seconds=sec))
        if e.started:
            offsets.append(sec)
            break
mean = sum(offsets) / len(offsets)
check('every day ran once inside the window', len(offsets) == 200 and all(-600 <= o <= 630 for o in offsets))
check('jittered start times centre on the set time (mean within 2 min)', abs(mean) < 120, f'mean {mean:.0f} s')

print("\n6. time window")
e = engine(['A | every 1m | sdr | tune_only | start_now=true'], start='22:00', end='06:00')
e._check_tasks(now_mono=1e12, now_dt=datetime(2026, 1, 1, 12, 0))
check('outside an overnight window: nothing runs', e.started == [])
e._check_tasks(now_mono=1e12, now_dt=datetime(2026, 1, 1, 23, 0))
check('inside it before midnight', e.started == ['A'])
check('inside it after midnight', e._in_time_window(datetime(2026, 1, 2, 5, 59)))
check('a bad window setting does not stop automation', engine([], start='x')._in_time_window(datetime(2026, 1, 1)))

os.unlink(scheme)
print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
