#!/usr/bin/env python3
"""link_endpoint.main(), end to end with a fake plugin and link client.

Written before splitting main() (429 lines; tester, 28 Dec 2026: split the
longest functions only where tests cover them). Runs main() in a child
process (it installs signal handlers and may os.execv) and pins what it
does: the client it builds, commands and their ACKs, PTT through the lease,
restart and reboot, audio with gain, the status reporter, and teardown.
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), 'tools')

CHILD = r'''
import json, os, signal, sys, threading
sys.path.insert(0, sys.argv.pop(1))
import link_endpoint as le

rec = {'execv': [], 'acks': [], 'executed': [], 'sent': [], 'popen': [], 'events': []}


class Plugin:
    name = 'fake'
    capabilities = {'audio_rx': True, 'audio_tx': True, 'ptt': True}
    status_interval = 7

    def __init__(self):
        self.reads = 0
        self.setups = 0

    def setup(self, cfg):
        self.setups += 1
        rec['config'] = cfg

    def get_audio(self):
        self.reads += 1
        if self.reads == 3:
            os.kill(os.getpid(), signal.SIGTERM)
        return (b'\x10\x00' * 4, False) if self.reads <= 2 else (None, False)

    def put_audio(self, pcm):
        rec['events'].append('put_audio')

    def execute(self, cmd):
        rec['executed'].append(cmd.get('cmd'))
        return {'ok': True}

    def teardown(self):
        rec['events'].append('teardown')


class Exec(Exception):
    pass


def fake_execv(exe, argv):
    rec['execv'].append(argv[1:])
    raise Exec()


class Client:
    def __init__(self, host, port, name, **kw):
        rec['client'] = {'host': host, 'port': port, 'name': name,
                         'plugin_name': kw['plugin_name'], 'ws_url': kw['ws_url'],
                         'caps': sorted(kw['capabilities'])}
        self.kw = kw
        self.connected = True

    def send_ack(self, cmd, result, cmd_id=None):
        rec['acks'].append([cmd, result.get('ok'), cmd_id])

    def send_audio(self, pcm):
        rec['sent'].append(pcm.hex())

    def start(self):
        rec['events'].append('client.start')
        on = self.kw['on_command']
        on({'cmd': 'ptt', 'state': True, '_cmd_id': 7})
        on({'cmd': 'status'})
        on({'cmd': 'ptt', 'state': False})
        try:
            on({'cmd': 'restart', '_cmd_id': 9})
        except Exec:
            pass
        on({'cmd': 'reboot_host'})
        self.kw['on_audio'](b'\x00\x01')
        self.kw['on_status']({'type': 'heartbeat'})

    def stop(self):
        rec['events'].append('client.stop')


class Reporter:
    def __init__(self, client, plugin, interval):
        rec['reporter_interval'] = interval

    def start(self):
        rec['events'].append('reporter.start')

    def stop(self):
        rec['events'].append('reporter.stop')


le.load_plugin = lambda name: Plugin()
le.GatewayLinkClient = Client
le.StatusReporter = Reporter
le._link_secret = lambda: None
le.os.execv = fake_execv
le.time.sleep = lambda s: None
import subprocess as _sp
_sp.Popen = lambda argv, *a, **k: rec['popen'].append(argv)
threading.Thread.start = (lambda orig: lambda self: None if self.name in ('update-check', 'ptt-watch') else orig(self))(threading.Thread.start)
sys.argv = ['link_endpoint.py', '--server', '10.0.0.5:9700', '--name', 'garage', '--no-update',
            '--gain', '2.0', '--plugin-config-json', '{"squelch": 2}']
le.main()
print('RESULT ' + json.dumps(rec))
'''

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


p = subprocess.run([sys.executable, '-c', CHILD, TOOLS], capture_output=True, text=True, timeout=60)
line = next((x for x in p.stdout.splitlines() if x.startswith('RESULT ')), None)
check("main() ran to the end", line is not None, p.stdout[-2000:] + p.stderr[-2000:])
if line:
    r = json.loads(line[len('RESULT '):])
    print("\n1. set-up")
    check("client built for the server and name",
          r['client'] == {'host': '10.0.0.5', 'port': 9700, 'name': 'garage', 'plugin_name': 'fake',
                          'ws_url': None, 'caps': ['audio_rx', 'audio_tx', 'ptt']}, r['client'])
    check("plugin config merges --plugin-config-json",
          r['config'] == {'device': '', 'rate': 48000, 'gain': 2.0, 'squelch': 2}, r['config'])
    check("status reporter uses the plugin's interval", r['reporter_interval'] == 7)
    print("\n2. commands")
    check("commands reach the plugin (restart and reboot don't)",
          r['executed'] == ['ptt', 'status', 'ptt'], r['executed'])
    check("ACKs carry the command id",
          r['acks'][:3] == [['ptt', True, 7], ['status', True, None], ['ptt', True, None]], r['acks'])
    check("restart ACKs, then re-executes with the same argv",
          ['restart', True, 9] in r['acks'] and r['execv'] and r['execv'][0][1:3] == ['--server', '10.0.0.5:9700'],
          (r['acks'], r['execv']))
    check("reboot ACKs and runs sudo reboot", ['reboot_host', True, None] in r['acks']
          and r['popen'] == [['sudo', 'reboot']], (r['acks'], r['popen']))
    print("\n3. audio and teardown")
    check("audio from the gateway goes to the plugin", 'put_audio' in r['events'])
    check("captured audio sent with gain applied", r['sent'] == ['2000' * 4] * 2, r['sent'])
    check("order: client starts, reporter starts, then all stop",
          r['events'][0] == 'client.start' and r['events'][-3:] == ['reporter.stop', 'client.stop', 'teardown'],
          r['events'])

print("\n4. the capture loop's DIAG line: only anomalies and a ~5 min heartbeat")
import contextlib  # noqa: E402
import io  # noqa: E402
sys.path.insert(0, TOOLS)
import link_endpoint as le  # noqa: E402

D = le._AudioLoopDiag
d = D(0.0)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    for i in range(1, D.HEARTBEAT_EVERY):
        d.read(5)
        d.tick(i * D.INTERVAL)
check("nominal intervals print nothing", out.getvalue() == '', out.getvalue())
with contextlib.redirect_stdout(out):
    d.read(5)
    d.tick(D.HEARTBEAT_EVERY * D.INTERVAL)
check("the 30th prints a heartbeat", out.getvalue().count('(heartbeat)') == 1, out.getvalue())
out = io.StringIO()
with contextlib.redirect_stdout(out):
    d.read(120)
    d.sent(30)
    d.tick((D.HEARTBEAT_EVERY + 1) * D.INTERVAL)
check("a slow read and send print at once", 'slow_read=1' in out.getvalue()
      and 'slow_send=1' in out.getvalue() and 'heartbeat' not in out.getvalue(), out.getvalue())
check("counters reset each interval", d.reads == 0 and d.max_read == 0.0)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
