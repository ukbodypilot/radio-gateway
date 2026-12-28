#!/usr/bin/env python3
"""The web route tables in web/handler.py all point somewhere real.

Each entry is 'module:function' (g, s, p, l, k), resolved at request time,
so a typo or a function moved to another module only shows as a 500 when
someone opens that page. This resolves every entry now, and checks that no
prefix route is hidden behind an earlier one and no page is listed twice.
"""
import importlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401
from web.handler import GatewayRequestHandler as H  # noqa: E402

FAIL = []
MODS = {'g': 'web_routes_get', 's': 'web_routes_stream', 'p': 'web_routes_post',
        'l': 'web_routes_loop', 'k': 'web_routes_speakers'}


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def entries():
    for method in ('GET', 'POST'):
        for kind in ('EXACT', 'QEXACT'):
            for path, target in getattr(H, f'_{method}_{kind}').items():
                yield method, path, target
        for path, target in getattr(H, f'_{method}_PREFIX'):
            yield method, path, target


print("1. every route resolves to a function")
bad = []
n = 0
for method, path, target in entries():
    n += 1
    m, _, fn = target.partition(':')
    try:
        ok = callable(getattr(importlib.import_module(MODS[m]), fn))
    except (KeyError, ImportError, AttributeError):
        ok = False
    if not ok:
        bad.append(f'{method} {path} -> {target}')
check(f'{n} routes, all resolve', not bad, '; '.join(bad))

print("\n2. no prefix route is hidden behind an earlier one")
for method in ('GET', 'POST'):
    pfx = [p for p, _ in getattr(H, f'_{method}_PREFIX')]
    hidden = [f'{b} (behind {a})' for i, b in enumerate(pfx) for a in pfx[:i] if b.startswith(a)]
    check(f'{method}: every prefix can be reached', not hidden, '; '.join(hidden))

print("\n3. a path is in one table only")
for method in ('GET', 'POST'):
    ex, qx = set(getattr(H, f'_{method}_EXACT')), set(getattr(H, f'_{method}_QEXACT'))
    check(f'{method}: exact and query-stripped tables do not overlap', not (ex & qx), str(ex & qx))

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
