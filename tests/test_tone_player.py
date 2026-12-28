#!/usr/bin/env python3
"""Test tones into any radio (tone_player.py): right audio, and always unkeyed."""

import os
import sys
import threading
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from _gw import stub_gateway  # noqa: E402
import tone_player as tt  # noqa: E402

failed = 0
tt.SECONDS, tt.LEAD_S, tt.TAIL_S = 0.6, 0.05, 0.05


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class Radio:
    """Like a plugin radio: the TH-9800."""
    tx_muted = False

    def __init__(self, answer=None):
        self._ptt_active, self.log, self.pcm, self.answer = False, [], b'', answer

    def execute(self, cmd):
        self.log.append(cmd['state'])
        if cmd['state'] and self.answer:
            return self.answer
        self._ptt_active = cmd['state']
        return {'ok': True}

    def put_audio(self, pcm):
        self.pcm += pcm if self._ptt_active else b''


class Link:
    """The link server's side of an endpoint."""
    def __init__(self, answer):
        self.answer, self.held, self.sent = answer, set(), []

    def send_command_to_and_wait(self, ep, cmd, timeout):
        self.held.add(cmd['owner'])
        self.sent.append(True)
        return self.answer

    def send_command_to(self, ep, cmd):
        self.held.discard(cmd['owner'])
        self.sent.append(False)

    def ptt_holders(self, ep):
        return sorted(self.held)


class Endpoint:
    tx_muted, plugin_type, source_id, sink_id, endpoint_name = False, 'ic7100', 'ic7100', 'ic7100_tx', 'IC7100'

    def __init__(self, **caps):
        self._endpoint_caps, self.pcm = {'ptt': True, 'audio_tx': True, **caps}, b''

    def execute(self, cmd):
        raise AssertionError('an endpoint is asked through the link server, and waited for')

    def put_audio(self, pcm):
        self.pcm += pcm


def gateway(radio=None, ep=None, answer=None, plugins=None):
    return stub_gateway(th9800_plugin=radio, link_endpoints={'IC7100': ep} if ep else {},
                        link_server=Link(answer or {'ok': True, 'ptt': True}),
                        _link_last_status={}, _link_ptt_active={}, _external_plugins=plugins or {})


def done():
    for _ in range(300):
        if not tt._playing:
            return True
        time.sleep(0.01)
    return False


print("\n1. a plugin radio")
for freq in tt.FREQS:
    r = Radio()
    g = gateway(r)
    t0 = time.monotonic()
    res = tt.toggle(g, 'aioc', freq)
    check("the page hears that it plays", res.get('ok') and res.get('playing'), res)
    check("it finishes", done())
    took = time.monotonic() - t0
    x = np.frombuffer(r.pcm, '<i2').astype(float)
    peak = abs(np.fft.rfft(x)).argmax() * 48000 / len(x)
    check(f"{freq} Hz, whole length, in real time", abs(peak - freq) < 3 and len(x) == 28800
          and 0.6 < took < 1.2, (peak, len(x), took))
    check("keyed once, released once", r.log == [True, False], r.log)

print("\n2. it never keys when it shouldn't")
r = Radio()
r._ptt_active = True
check("already transmitting: refused, and left keyed",
      'already' in tt.toggle(gateway(r), 'aioc', 400).get('error', '') and r.log == [])
r = Radio()
r.tx_muted = True
check("TX-muted: refused", 'muted' in tt.toggle(gateway(r), 'aioc', 400).get('error', '') and r.log == [])
check("unknown radio: refused", not tt.toggle(gateway(Radio()), 'nope', 400)['ok'])
check("other frequencies: refused", not tt.toggle(gateway(Radio()), 'aioc', 1750)['ok'])
check("an endpoint without transmit: refused",
      not tt.toggle(gateway(ep=Endpoint(audio_tx=False)), 'ic7100', 400)['ok'])
g = gateway(ep=Endpoint())
g._link_last_status['IC7100'] = {'mode': 'data'}
check("packet mode: refused", 'packet' in tt.toggle(g, 'ic7100', 400).get('error', '') and g.link_server.sent == [])

print("\n3. it always lets go")
r = Radio()
g = gateway(r)
tt.toggle(g, 'aioc', 400)
time.sleep(0.2)
res = tt.toggle(g, 'aioc', 1000)
check("a second press stops it", res == {'ok': True, 'playing': False} and done() and r.log == [True, False], (res, r.log))
check("...early", len(r.pcm) < 28800 * 2)
r = Radio()
r.put_audio = lambda pcm: 1 / 0
tt.toggle(gateway(r), 'aioc', 400)
check("audio that fails still unkeys", done() and r.log == [True, False], r.log)
r = Radio(answer={'ok': False, 'error': 'AIOC missing'})
res = tt.toggle(gateway(r), 'aioc', 400)
check("a failed key is reported and released", res.get('error') == 'AIOC missing' and done()
      and r.log == [True, False] and not r.pcm, (res, r.log))
r = Radio()
tt.toggle(gateway(r), 'aioc', 400)
time.sleep(0.2)
r._ptt_active, n = False, len(r.pcm)
check("PTT off by someone else ends it", done() and len(r.pcm) == n)

print("\n4. link endpoints")
ep = Endpoint()
g = gateway(ep=ep)
for name in ('ic7100', 'IC7100', 'ic7100_tx'):
    check(f"found as {name}", tt.find_radio(g, name) is ep)
res = tt.toggle(g, 'ic7100', 1000)
check("plays and releases", res['ok'] and done() and g.link_server.sent == [True, False]
      and len(ep.pcm) == 57600 and not g.link_server.held, (res, g.link_server.sent))
ep = Endpoint()
g = gateway(ep=ep, answer={'ok': False, 'error': 'TX interlock: HF antenna not enabled'})
res = tt.toggle(g, 'ic7100', 400)
check("the antenna interlock's refusal reaches the page", 'interlock' in res.get('error', '')
      and done() and not ep.pcm and not g.link_server.held, res)

print("\n5. the AllStar plugins, by routing id")
one, two = Radio(), Radio()
tt.toggle(gateway(plugins={'usrp': one, 'usrp2': two}), 'usrp2', 400)
check("the tone goes to the panel's own node", done() and two.pcm and not one.pcm)

print("\n6. two presses at once start one tone")
r = Radio()
g = gateway(r)
ts = [threading.Thread(target=tt.toggle, args=(g, 'aioc', 400)) for _ in range(2)]
[t.start() for t in ts]
[t.join() for t in ts]
check("keyed once", done() and r.log == [True, False], r.log)

print("\n7. every radio page has the buttons")
pages = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web_pages')
for page, radio in (('radio.html', 'aioc'), ('kv4p.html', 'kv4p'), ('d75.html', 'd75'), ('ic7100.html', 'ic7100')):
    check(page, f'data-tones="{radio}"' in open(os.path.join(pages, page), encoding='utf-8').read())
for page in sorted(os.listdir(pages)):
    text = open(os.path.join(pages, page), encoding='utf-8').read() if page.endswith('.html') else ''
    if 'data-tones=' in text:
        check(f"{page} loads the script that makes them", '<script src="/pages/common.js">' in text)
check("usrp.html", 'tone(1000)' in open(os.path.join(pages, 'usrp.html'), encoding='utf-8').read())

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
