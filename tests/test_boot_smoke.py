#!/usr/bin/env python3
"""Boot smoke test: the whole gateway starts, serves its pages and stops.

The gateway is started for real (radio_gateway.Config + RadioGateway.run)
with every radio, network service and hardware feature switched off, the
web server on a free local port, and the process sealed off the hardware by
tests/_offbox.py (stub libraries even where the real ones exist, no external
programs, no /dev, a scratch HOME), so it is safe on the gateway box. It runs
in a scratch copy of the repo made of symlinks, so its logs, state files and
routing config land in a temp folder, never in the real repo (lifecycle
run() deletes old logs in <repo>/logs).

Checks:
1. /status answers within 60 s and is JSON.
2. The main pages and a shared script load, and no start-up step raised.
3. The gateway stops cleanly within 30 s of running = False.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FAIL = []

# Never link these: they are the live box's own state or would be written to.
_SKIP = {'logs', 'gateway_config.txt', 'routing_config.json', '__pycache__', '.git', 'bak'}

# Kept in step with the loop inside _PROBE.
_PATHS = ('/', '/dashboard', '/routing/status', '/config', '/pages/common.js',
          '/routing', '/sdr', '/ic7100', '/pages/shell.js', '/pages/routing.js', '/pages/sdr.js',
          '/pages/ic7100.js')

_PROBE = r'''
import base64, json, os, socket, sys, threading, time, urllib.request
scratch = sys.argv[1]
os.chdir(scratch)
sys.path.insert(0, scratch); sys.path.insert(0, os.path.join(scratch, 'tests'))
import _offbox
_offbox.seal()
s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
# Everything that talks to a radio, a network service or a fixed port is off.
off = ['MUMBLE', 'TH9800', 'CAT_CONTROL', 'SDR', 'SDR2', 'GATEWAY_LINK', 'KV4P', 'D75',
       'CLOUDFLARE_TUNNEL', 'DDNS', 'EMAIL', 'GPS', 'TRANSCRIPTION', 'STREAM_OUTPUT',
       'ADSB', 'USBIP', 'PACKET', 'USRP', 'USRP2', 'AUTOMATION', 'SPEAKER_ID',
       'SMART_ANNOUNCE', 'TTS', 'ANNOUNCE_INPUT', 'SPEAKER_OUTPUT', 'WEB_MIC', 'WEB_MONITOR',
       'ALERT_ENGINE', 'GDRIVE', 'ECHOLINK', 'REPEATER_DB']
with open('gateway_config.txt', 'w') as f:
    f.write('ENABLE_WEB_CONFIG = true\nWEB_CONFIG_PORT = %d\n'
            'WEB_CONFIG_PASSWORD = smoke-test-pw\n' % port)
    f.writelines('ENABLE_%s = false\n' % k for k in off)
# Results go to their own file: the gateway's threads print to stdout too,
# and a line of theirs can land in the middle of one of ours.
results = open(sys.argv[2], 'a')
def say(*a):
    results.write(' '.join(str(x) for x in a) + '\n'); results.flush()
import radio_gateway
from gateway_core import RadioGateway
gw = RadioGateway(radio_gateway.Config('gateway_config.txt'))
t = threading.Thread(target=gw.run, daemon=True); t.start()
auth = 'Basic ' + base64.b64encode(b'user:smoke-test-pw').decode()
def get(path):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (port, path),
                                 headers={'Authorization': auth})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read()
body, err = None, None
for _ in range(120):
    try:
        st, body = get('/status'); break
    except Exception as e:
        err = e; time.sleep(0.5)
if body is None:
    say('STATUS FAIL', err)
else:
    try:
        j = json.loads(body); say('STATUS OK', len(j))
    except Exception as e:
        say('STATUS BADJSON', e, body[:200])
for path in ('/', '/dashboard', '/routing/status', '/config', '/pages/common.js', '/routing', '/sdr', '/ic7100',
             '/pages/shell.js', '/pages/routing.js', '/pages/sdr.js', '/pages/ic7100.js'):
    try:
        st, b = get(path); say('PAGE', path, st, len(b))
    except Exception as e:
        say('PAGE', path, 'ERR', e)
bad = [r['name'] + ': ' + r['error'] for r in gw._startup_steps if not r['ok']]
say('STEPS', len(gw._startup_steps), 'FAILED', '; '.join(bad) if bad else 'none')
gw.running = False
t.join(30)
say('STOPPED', not t.is_alive())
os._exit(0)
'''


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


scratch = tempfile.mkdtemp(prefix='rg_boot_')
for name in os.listdir(ROOT):
    if name not in _SKIP:
        os.symlink(os.path.join(ROOT, name), os.path.join(scratch, name))

try:
    result_file = os.path.join(tempfile.mkdtemp(prefix='rg_boot_res_'), 'results.txt')
    r = subprocess.run([sys.executable, '-c', _PROBE, scratch, result_file], capture_output=True,
                       text=True, timeout=150, cwd=scratch)
    out = open(result_file).read() if os.path.exists(result_file) else ''
    log = r.stdout + r.stderr
except subprocess.TimeoutExpired as e:
    out, log = '', f'timed out: {e.stdout!r}'[-1500:]

lines = out.splitlines()
print("1. the gateway starts and /status answers")
check('/status is JSON', any(ln.startswith('STATUS OK') for ln in lines), log[-1500:])

print("\n2. main pages load")
for path in _PATHS:
    row = next((ln for ln in lines if ln.startswith(f'PAGE {path} ')), '')
    check(f'{path} answers 200', row.split()[2:3] == ['200'], row or 'no answer')

row = next((ln for ln in lines if ln.startswith('STEPS ')), '')
check('every start-up step ran without raising', row.endswith('FAILED none') and int(row.split()[1]) >= 30, row)

print("\n3. the gateway stops cleanly")
check('stopped within 30 s', 'STOPPED True' in lines, log[-600:])
# Off the box there is no sound card list; the TH-9800 plugin (always set up,
# it owns PyAudio) logs that. Anything else swallowed is a real fault.
tb = [ln for ln in log.splitlines() if ('Traceback' in ln or '[swallowed]' in ln)
      and '/proc/asound' not in ln]
check('no tracebacks or swallowed errors during boot', not tb, '\n'.join(tb[:6]))
check('nothing written into the real repo logs/',
      not os.path.islink(os.path.join(scratch, 'logs')))

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
