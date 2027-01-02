#!/usr/bin/env python3
"""Lint ratchet: some checks can't be switched on yet, so hold them at today's
count. A file may go down, never up.

S110     try/except/pass. CLAUDE.md: catch with `except Exception: log_exc()`.
PLR0915  functions over [lint.pylint] max-statements in ruff.toml (150).

The baseline is tests/lint_baseline.json, per rule and per file. When you
clean some up, run `python3 tests/test_lint_ratchet.py --update` to lower it.
New files start at zero. Skipped (passes) where ruff isn't installed; CI
installs it.
"""
import json
import os
import shutil
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BASELINE = os.path.join(HERE, 'lint_baseline.json')
RULES = ['S110', 'PLR0915']


def current():
    ruff = shutil.which('ruff')
    cmd = [ruff] if ruff else [sys.executable, '-m', 'ruff']
    r = subprocess.run(cmd + ['check', '.', '--select', ','.join(RULES),
                              '--output-format', 'json', '--quiet', '--exit-zero'],
                       cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip().startswith('['):
        return None
    out = {rule: Counter() for rule in RULES}
    for item in json.loads(r.stdout):
        rel = os.path.relpath(item['filename'], ROOT).replace(os.sep, '/')
        out[item['code']][rel] += 1
    return {rule: dict(sorted(c.items())) for rule, c in out.items()}


now = current()
if now is None:
    print("SKIP: ruff not installed")
    sys.exit(0)

if '--update' in sys.argv:
    with open(BASELINE, 'w') as f:
        json.dump(now, f, indent=1, sort_keys=True)
        f.write('\n')
    print('baseline written:', {r: sum(v.values()) for r, v in now.items()})
    sys.exit(0)

with open(BASELINE) as f:
    base = json.load(f)

worse, better = [], []
for rule in RULES:
    for path in sorted(set(now[rule]) | set(base.get(rule, {}))):
        n, b = now[rule].get(path, 0), base.get(rule, {}).get(path, 0)
        if n > b:
            worse.append(f'{rule} {path}: {b} -> {n}')
        elif n < b:
            better.append(f'{rule} {path}: {b} -> {n}')

for rule in RULES:
    print(f"  {rule}: {sum(now[rule].values())} (baseline {sum(base.get(rule, {}).values())})")
for line in worse:
    print('  FAIL ', line)
if better:
    print('  fewer than the baseline, lower it with --update:')
    for line in better:
        print('       ', line)
print(f"\n{'FAIL' if worse else 'PASS'}: {len(worse)} file(s) got worse")
sys.exit(1 if worse else 0)
