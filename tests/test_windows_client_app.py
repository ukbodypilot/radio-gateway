#!/usr/bin/env python3
"""Windows client, the rest: the page server, the commands behind the page,
self-update with rollback, and the bundle the gateway serves."""
import base64
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'windows_client'), ROOT]
from rgclient import config, core, gateway, server, update, win  # noqa: E402

FAILS = []


def check(name, ok, detail=''):
    print(("PASS " if ok else "FAIL ") + name + ('' if ok else f'   {detail}'))
    if not ok:
        FAILS.append(name)


# ── the gateway's side of updates ──────────────────────────────────────────
import web_routes_get as routes  # noqa: E402


class Reply:
    """Stands in for the request handler."""
    def __init__(self):
        self.wfile, self.body = self, b''

    def send_response(self, _c): pass
    def send_header(self, *_a): pass
    def end_headers(self): pass
    def write(self, b): self.body += b


def served(fn):
    r = Reply(); fn(r, None)
    return json.loads(r.body)


info, files = served(routes.handle_winclient_version), served(routes.handle_winclient_files)
check('the gateway offers the client', info['format'] == 2 and 'rgclient/app.py' in files and 'rgclient/ui/index.html' in files)
check('with its styles and fonts', 'rgclient/ui/rig.css' in files and any(n.endswith('600.woff2') for n in files))
check('old clients find nothing to overwrite', not {'windows_audio_client.py', 'windows_audio_gui.py'} & set(files))
check('no launcher in it: the exe could not use one', 'launcher.py' not in files)


class Web(http.server.BaseHTTPRequestHandler):
    version, files, posts, status = info, files, [], 200

    protocol_version = 'HTTP/1.1'
    gets, connections = 0, 0

    def setup(self):
        super().setup(); Web.connections += 1

    def log_message(self, *_a): pass

    def do_GET(self):
        Web.gets += 1
        data = {'/api/winclient/version': Web.version, '/api/winclient/files': Web.files}.get(self.path, {'radios': []})
        body = json.dumps(data).encode()
        self.send_response(Web.status); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        Web.posts.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        body = b'{"ok": false, "error": "That bus is a duplex bus"}'
        self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)


web = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Web)
threading.Thread(target=web.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{web.server_port}'

tmp = tempfile.mkdtemp()
folder, seed = os.path.join(tmp, 'client'), os.path.join(tmp, 'seed')
for d in (folder, seed):
    os.makedirs(os.path.join(d, 'rgclient')); open(os.path.join(d, 'rgclient', 'app.py'), 'w').write('OLD = 1\n')
old = update.tree(folder)

Web.files = dict(files, **{'rgclient/app.py': base64.b64encode(b'broken').decode()})
check('a damaged download changes nothing', not update.at_start(folder, BASE) and update.tree(folder) == old)
bad = {k: base64.b64decode(v) for k, v in files.items()}; bad['rgclient/app.py'] = b'def ('
Web.files, Web.version = {k: base64.b64encode(v).decode() for k, v in bad.items()}, {'format': 2, 'version': update.digest(bad)}
check('code that does not compile changes nothing', not update.at_start(folder, BASE) and update.tree(folder) == old)
evil = {'../escape.py': b'x = 1\n'}
Web.files, Web.version = {k: base64.b64encode(v).decode() for k, v in evil.items()}, {'format': 2, 'version': update.digest(evil)}
check('a file outside the folder is refused', not update.at_start(folder, BASE) and not os.path.exists(os.path.join(tmp, 'escape.py')))
Web.version = {'version': 'abc', 'files': {}}
check('an older gateway: no update', update.check(folder, BASE)[0] == 'none')
Web.files, Web.version = files, info
check('a good update is installed', update.at_start(folder, BASE) and update.digest(update.tree(folder)) == info['version'])
check('and is then current', update.check(folder, BASE)[0] == 'current')
check('no gateway: starts anyway', not update.at_start(folder, 'http://127.0.0.1:9'))

update.begin(folder, seed); update.confirm(folder)
for _ in range(2):
    update.begin(folder, seed)                  # two starts that never showed a window
check('two failed starts: still the new version', update.digest(update.tree(folder)) == info['version'])
update.begin(folder, seed)
check('the third goes back', update.tree(folder) == old)
check('and does not fetch the bad version again', update.check(folder, BASE)[0] == 'bad' and not update.at_start(folder, BASE))
Web.version = {'format': 2, 'version': 'f' * 16}
check('but takes the next one', update.check(folder, BASE)[0] == 'new')
Web.version = info

# ── the page and its commands ──────────────────────────────────────────────
s = config.Settings(tempfile.mkdtemp())
c = core.Client(types.SimpleNamespace(), s)
srv = server.Server(c)


def http_(path, body=None, token=srv.token, host=None):
    req = urllib.request.Request(f'http://127.0.0.1:{srv.server_port}{path}', None if body is None else json.dumps(body).encode(),
                                 {'X-Token': token, **({'Host': host} if host else {})})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b''


check('page needs the token', http_('/')[0] == 403 and http_('/?t=' + srv.token)[0] == 200)
check('commands need the token', http_('/', {'cmd': 'set', 'values': {'duck': 1}}, token='x')[0] == 403 and s['duck'] == 25)
check('another host name is refused', http_('/', {'cmd': 'tone'}, host='evil.example')[0] == 403)
check('styles and fonts are found', http_('/rig.css')[0] == 200 and http_('/fonts/DSEG7Classic-Bold.woff2')[0] == 200)
check('nothing outside the page folder', http_('/../server.py')[0] == 404 and http_('/%2e%2e/server.py')[0] == 404)


def cmd(**m):
    return json.loads(http_('/', m)[1])


check('a setting is stored', cmd(cmd='set', values={'duck': 40})['ok'] and s['duck'] == 40)
check('out of range is held to the range', cmd(cmd='set', values={'mic_gain_db': 99})['ok'] and s['mic_gain_db'] == 20)
check('unknown and wrong settings are refused', not cmd(cmd='set', values={'nope': 1})['ok'] and not cmd(cmd='set', values={'latch': 'yes'})['ok'])
check('a pasted web address becomes a host', cmd(cmd='set', values={'gateway_host': ' http://10.1.2.3:8080/x '})['ok'] and s['gateway_host'] == '10.1.2.3')
check('unknown command', not cmd(cmd='__init__')['ok'])
check('state can be sent', set(c.state()) >= {'set', 'gw', 'talk', 'dev', 'radios'} and json.dumps(c.state()))
r = cmd(cmd='talk', key='down')
check("talk without a connection says why and doesn't key", not r['ok'] and 'Not connected' in r['error'] and not c.talk.active())

c.sender.connected = True; c.devices.slots['mic'].state = 'ok'
check('talk', cmd(cmd='talk', key='down')['ok'] and c.talk.active())
check('turning the mic off lets go', cmd(cmd='set', values={'mic_on': False})['ok'] and not c.talk.active())
r = cmd(cmd='talk', key='down')
check('and talk then says why not', r['error'] == 'The microphone is off.' and not c.talk.active() and c.state()['talk']['blocked'] == r['error'], r)
cmd(cmd='set', values={'mic_on': True}); cmd(cmd='talk', key='down')
check('changing the latch setting lets go', cmd(cmd='set', values={'latch': True})['ok'] and not c.talk.active())
cmd(cmd='talk', key='down')
check('latched', c.talk.active() and c.talk.held('latch'))
cmd(cmd='talk', key='up')
check('letting the button go keeps a latch', c.talk.active())
s.set(gateway_host='127.0.0.1', web_port=web.server_port)
r = cmd(cmd='talk_to', sink='aioc_tx')
check("the gateway's refusal is passed on", r['error'] == 'That bus is a duplex bus', r)
check('choosing a radio ends the over', not c.talk.active())
check('only the asked half is sent', Web.posts[-1] == {'cmd': 'client_route', 'talk': 'aioc_tx'}, Web.posts)
s.set(latch=False)

g = c.gateway
for status, want in ((200, 'ok'), (404, 'old'), (401, 'login')):
    Web.status = status
    poll = gateway.GatewayPoll(lambda: BASE); poll.start(); time.sleep(0.4); poll.stop()
    check(f'gateway answer {status} means {want}', poll.api == want, poll.api)
Web.status = 200

Web.gets = Web.connections = 0
poll = gateway.GatewayPoll(lambda: BASE); poll.start(); time.sleep(1.0); poll.stop()
check('levels are asked for 20 times a second, over one connection', 17 <= Web.gets <= 21 and Web.connections == 1, (Web.gets, Web.connections))
g.data = {'radios': [dict(id='a', level=40, tx_level=70, keyed=False, online=True), dict(id='b', level=40, tx_level=70, keyed=True, online=True),
                     dict(id='c', level=40, keyed=False, online=False), dict(id='d', level=40, keyed=True, online=True)]}
check('a keyed radio shows what it sends', c.radio_levels() == {'a': [40, False], 'b': [70, True], 'c': [0, False], 'd': [0, True]}, c.radio_levels())
check('levels are not part of the state', not any('level' in r for r in c.state()['radios']))
g.data = {}

k = win.Hotkey(s, c.talk)
k.step(True); a = c.talk.active(); k.step(False)
check('hotkey holds and lets go', a and not c.talk.active())
s.set(latch=True); k.step(True); k.step(False); a = c.talk.active(); k.step(True); k.step(False)
check('hotkey latches', a and not c.talk.active())

# ── every module of the bundle is there, and the launcher can find it ──────
src = open(os.path.join(ROOT, 'windows_client', 'launcher.py')).read()
need = [ln for ln in open(os.path.join(ROOT, 'windows_client', 'requirements.txt')) if ln.strip() and ln[0] != '#']
mods = {'pywebview': 'webview', 'pillow': 'PIL'}
check('the exe is told about every library', all(mods.get(n.strip(), n.strip()) in src for n in need if n.strip() != 'pyinstaller'))
shutil.rmtree(tmp)

print("FAILED: %s" % FAILS if FAILS else "ALL PASS")
sys.stdout.flush()
os._exit(1 if FAILS else 0)
