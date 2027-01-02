#!/usr/bin/env python3
"""/status is built from one part per subsystem (core/status.py).

1. No two parts write the same key (a later one would silently win).
2. A part that raises loses only its own keys, and is named in
   'status_errors'; the rest of /status still answers.
3. The keys the web pages read are all there.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


os.chdir(tempfile.mkdtemp(prefix='rg_status_'))
with open('gateway_config.txt', 'w') as f:
    f.write('ENABLE_MUMBLE = false\n')
import radio_gateway  # noqa: E402
from gateway_core import RadioGateway  # noqa: E402

gw = RadioGateway(radio_gateway.Config('gateway_config.txt'))

print("1. parts don't overlap")
seen, overlap = {}, []
for name, part in gw.STATUS_PARTS:
    for k in part(gw):
        if k in seen:
            overlap.append(f'{k} ({seen[k]} and {name})')
        seen[k] = name
check('every key comes from one part', not overlap, ', '.join(overlap))
full = gw.get_status_dict()
check('get_status_dict is the union of the parts', set(full) == set(seen))
check('no status_errors when nothing fails', 'status_errors' not in full)

print("\n2. a failing part costs only its own keys")
real = gw.cat_client


class Broken:
    def __getattr__(self, n):
        raise RuntimeError('cat client broke')


gw.cat_client = Broken()
d = gw.get_status_dict()
gw.cat_client = real
cat_keys = {k for k, v in seen.items() if v == 'cat'}
check('the cat part is named in status_errors', d.get('status_errors') == ['cat'], str(d.get('status_errors')))
check('its keys are missing', not (cat_keys & set(d)))
check('every other key is still there', set(seen) - cat_keys <= set(d))

print("\n3. keys the pages read")
for k in ('ptt_active', 'link_endpoints', 'radio_on', 'sdr1_level', 'usrp_enabled', 'files', 'tts_voices',
          'stream_connected', 'kv4p_endpoints', 'notifications', 'startup_failed'):
    check(f'{k} present', k in full)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
