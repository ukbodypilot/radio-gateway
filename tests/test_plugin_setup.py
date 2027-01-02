#!/usr/bin/env python3
"""Every plugin really loads and its setup() runs.

Two start-up faults (2026-12-27) got past the tests and a review: usrp2's
setup() used a name only set on a fallback path (NameError), and the KV4P
endpoint plugin had no fallback for an older gateway_link.py, so its
endpoint crash-looped. Importing a module is not enough; this runs setup().

Each case runs in its own process sealed off the hardware by tests/_offbox.py
(stub hid/pyaudio/serial/kv4p/Bluetooth even where the real ones exist, no
external programs, no /dev, a scratch HOME, fixed ports rebound to free
ones), so it is safe to run on the gateway box while the live gateway runs.

1. In-gateway plugins: plugin_loader.discover_plugins with every one enabled.
   setup() may return False off the box; it must not raise.
2. Endpoint plugins (tools/*_link_plugin.py): import, construct, setup({}).
3. The same endpoint plugins beside an older gateway_link.py that only has
   the RadioPlugin name: import must still work.
"""
import glob
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FAIL = []

_PRELUDE = r'''
import os, sys
ROOT, TOOLS = sys.argv[1], os.path.join(sys.argv[1], 'tools')
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'tests'))
import _offbox
_offbox.seal(rebind_ports=True)
'''

_LOCAL = _PRELUDE + r'''
from _cfg import stub_config
import plugin_loader
ids = [f[:-3] for f in sorted(os.listdir(os.path.join(ROOT, 'plugins')))
       if f.endswith('.py') and not f.startswith('_')]
cfg = stub_config(**{f'ENABLE_{i.upper()}': True for i in ids})
class GW:
    def __init__(self):
        self.config, self.link_endpoints, self._link_ptt_active = cfg, {}, {}
    def __getattr__(self, n):
        return None
out = plugin_loader.discover_plugins(cfg, GW())
print('PLUGINS', ' '.join(ids))
for p in out.values():
    try:
        (getattr(p, 'cleanup', None) or p.teardown)()
    except Exception as e:
        print('cleanup raised', type(e).__name__, e)
sys.stdout.flush(); os._exit(0)
'''

_ENDPOINT = _PRELUDE + r'''
name = sys.argv[2]
sys.path.insert(0, TOOLS)
import importlib
mod = importlib.import_module(name)
import gateway_link
base = getattr(gateway_link, 'EndpointPlugin', None) or gateway_link.RadioPlugin
classes = [v for v in vars(mod).values() if isinstance(v, type) and issubclass(v, base)
           and v is not base and v.__module__ == mod.__name__]
p = classes[0]()
r = p.setup({})
# One write: the plugin's threads print too, and print()'s separate writes
# could be split by theirs.
os.write(1, f'\nSETUP {classes[0].__name__} {r}\n'.encode())
try:
    p.teardown()
except Exception as e:
    print('teardown raised', type(e).__name__, e)
sys.stdout.flush(); os._exit(0)
'''

_OLD_LINK = r'''
import os, sys
old, name = sys.argv[1], sys.argv[2]
sys.path.insert(0, old)                                # the old gateway_link wins
sys.path.insert(1, os.path.join(sys.argv[3], 'tools'))
sys.path.insert(2, sys.argv[3]); sys.path.insert(3, os.path.join(sys.argv[3], 'tests'))
import _offbox
_offbox.seal(rebind_ports=True)
import importlib
importlib.import_module(name)
print('IMPORTED'); sys.stdout.flush(); os._exit(0)
'''


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def run(code, *args, timeout=60):
    try:
        r = subprocess.run([sys.executable, '-c', code, *args], capture_output=True,
                           text=True, timeout=timeout, cwd=tempfile.mkdtemp(prefix='rg_plug_'))
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        return -1, f'timed out after {timeout}s: {(e.stdout or b"")[-400:]!r}'


BAD = ('setup failed', 'Failed to import', 'Traceback', 'NameError', 'ImportError',
       'AttributeError', 'raised')

_SEALED = r'''
import os, sys, socket, subprocess
sys.path.insert(0, os.path.join(sys.argv[1], 'tests'))
home = os.environ.get('HOME')
import _offbox
_offbox.seal(rebind_ports=True)
def refused(fn):
    try:
        fn()
    except OSError:
        return True
    return False
import serial, hid, pyaudio
print('DEV', refused(lambda: open('/dev/ttyUSB0', 'rb')))
print('BT', refused(lambda: socket.socket(getattr(socket, 'AF_BLUETOOTH', 31), socket.SOCK_STREAM, 3)))
print('PROG', refused(lambda: subprocess.run(['true'])))
print('SERIAL', refused(lambda: serial.Serial('/dev/ttyUSB0')))
print('HID', refused(lambda: hid.device()))
print('HOME', os.environ['HOME'] != home)
s = socket.socket(); s.bind(('127.0.0.1', 34001)); print('PORT', s.getsockname()[1] != 34001)
sys.stdout.flush(); os._exit(0)
'''

print("0. the seal holds (tests/_offbox.py)")
rc, out = run(_SEALED, ROOT)
for key, what in (('DEV', 'opening /dev is refused'), ('BT', 'Bluetooth sockets are refused'),
                  ('PROG', 'external programs are refused'), ('SERIAL', 'pyserial is a stub'),
                  ('HID', 'hidapi is a stub'), ('HOME', 'HOME is a scratch folder'),
                  ('PORT', 'a fixed port is rebound to a free one')):
    check(what, f'{key} True' in out, out[-400:])

print("\n1. in-gateway plugins load and run setup()")
rc, out = run(_LOCAL, ROOT)
check('discover_plugins finished', rc == 0 and 'PLUGINS' in out, out[-500:])
bad = [ln for ln in out.splitlines() if any(b in ln for b in BAD)]
check('no plugin failed to import or set up', not bad, '\n'.join(bad[:6]))

print("\n2. endpoint plugins import, construct and run setup()")
endpoint_mods = sorted(os.path.basename(p)[:-3]
                       for p in glob.glob(os.path.join(ROOT, 'tools', '*_link_plugin.py')))
check('found the endpoint plugins', len(endpoint_mods) >= 4, str(endpoint_mods))
for m in endpoint_mods:
    rc, out = run(_ENDPOINT, ROOT, m, timeout=120)
    bad = [ln for ln in out.splitlines() if any(b in ln for b in BAD)]
    check(f'{m}: setup() ran', rc == 0 and 'SETUP ' in out and not bad,
          f'exit {rc}: ' + (('\n'.join(bad[:4])) or out[-800:]))

print("\n3. endpoint plugins beside an older gateway_link.py")
old = tempfile.mkdtemp(prefix='rg_oldlink_')
with open(os.path.join(old, 'gateway_link.py'), 'w') as f:
    f.write('class RadioPlugin:\n    name = "base"\n    def setup(self, config):\n        return True\n'
            '    def teardown(self):\n        pass\n')
for m in endpoint_mods:
    rc, out = run(_OLD_LINK, old, m, ROOT)
    check(f'{m}: imports beside an old gateway_link', rc == 0 and 'IMPORTED' in out, out[-300:])

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
