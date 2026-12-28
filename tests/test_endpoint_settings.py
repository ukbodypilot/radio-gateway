#!/usr/bin/env python3
"""Endpoint plugins share their gain and settings-file helpers.

gateway_link.py has clamp_gain_db, db_to_linear, save_settings_json and
load_settings_json; the D75 and IC-7100 plugins use them, with their own
copies for an endpoint running an older gateway_link.py. Both copies must
behave the same.
"""
import importlib
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401
import gateway_link  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def exercise(label, m):
    check(f'{label}: gains held to +/-20 dB', m.clamp_gain_db(35) == 20 and m.clamp_gain_db(-99) == -20
          and m.clamp_gain_db('3.5') == 3.5 and m.clamp_gain_db(None) == 0)
    check(f'{label}: 6 dB is about x2', abs(m.db_to_linear(6) - 1.995) < 0.01 and m.db_to_linear(0) == 1)
    d = tempfile.mkdtemp(prefix='rg_eps_')
    path = os.path.join(d, 'sub', 'settings.json')
    check(f'{label}: a missing file is None', m.load_settings_json(path) is None)
    m.save_settings_json(path, {'rx_gain_db': 4.0})
    check(f'{label}: saved and read back', m.load_settings_json(path) == {'rx_gain_db': 4.0})
    check(f'{label}: no temp file left', os.listdir(os.path.dirname(path)) == ['settings.json'])
    with open(path, 'w') as f:
        f.write('{"rx_gain')
    check(f'{label}: a damaged file is None', m.load_settings_json(path) is None)


print("1. gateway_link's helpers")
exercise('gateway_link', gateway_link)

print("\n2. the plugins' fallback copies (older gateway_link)")
saved = {n: getattr(gateway_link, n) for n in ('clamp_gain_db', 'db_to_linear',
                                                 'save_settings_json', 'load_settings_json')}
for n in saved:
    delattr(gateway_link, n)
try:
    for mod in ('d75_link_plugin', 'ic7100_link_plugin'):
        sys.modules.pop(mod, None)
        m = importlib.import_module(mod)
        check(f'{mod} uses its own copy', m.clamp_gain_db.__module__ == mod)
        exercise(mod, m)
finally:
    for n, f in saved.items():
        setattr(gateway_link, n, f)

print("\n3. with a current gateway_link they use the shared ones")
for mod in ('d75_link_plugin', 'ic7100_link_plugin'):
    sys.modules.pop(mod, None)
    m = importlib.import_module(mod)
    check(f'{mod} uses gateway_link', m.save_settings_json is gateway_link.save_settings_json)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
