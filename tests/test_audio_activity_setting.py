"""WEB_AUDIO_ACTIVITY: how the title bar shows audio (off, glow, glow-amber, bar)."""
import json
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'tests'), ROOT]
import _hwstubs  # noqa: E402,F401
import config_schema  # noqa: E402
import web_routes_get  # noqa: E402
from web_server import WebConfigServer  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail and not ok else ''))


def status(value):
    sent = []
    web_routes_get.send_json = lambda handler, data, **k: sent.append(json.loads(json.dumps(data)))
    web_routes_get.handle_status(None, types.SimpleNamespace(
        gateway=None, config=types.SimpleNamespace(WEB_AUDIO_ACTIVITY=value)))
    return sent[0]['audio_activity']


check('default is the amber/red glow', config_schema.DEFAULTS['WEB_AUDIO_ACTIVITY'] == 'glow')
for v in ('off', 'glow', 'glow-amber', 'bar'):
    check(f'/status sends {v}', status(config_schema.coerce('WEB_AUDIO_ACTIVITY', v)) == v)
check('a mistyped value falls back to the glow', status('rainbow') == 'glow')

opts = [o[0] for o in WebConfigServer._SELECT_OPTIONS['WEB_AUDIO_ACTIVITY']]
check('the Settings page offers the four', sorted(opts) == ['bar', 'glow', 'glow-amber', 'off'], opts)

pages = os.path.join(ROOT, 'web_pages')
with open(os.path.join(pages, 'shell.html')) as f:
    html = f.read()
with open(os.path.join(pages, 'shell.js')) as f:
    js = f.read()
check('the menu item is gone', 'act-style' not in html + js and 'toggleActStyle' not in html + js)
check('the title bar follows /status', '_actApply(s.audio_activity' in js)
print('FAIL' if failed else 'PASS')
sys.exit(1 if failed else 0)
