"""The Pi panel's level meters move like the web page's level strip (web_pages/shell.html)."""
import os
import re
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'pi_panel'))
tk = types.ModuleType('tkinter')           # no screen or Tk library needed
tk.Canvas = object
tk.font = types.ModuleType('tkinter.font')
sys.modules.update({'tkinter': tk, 'tkinter.font': tk.font})
import rgpanel  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pages import page_text  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")


class Canvas:
    def __init__(self):
        self.items, self.calls = {}, 0

    def create_rectangle(self, *xy, **kw):
        self.items[len(self.items)] = dict(kw, xy=xy)
        return len(self.items) - 1

    def coords(self, item, *xy):
        self.calls += 1
        self.items[item]['xy'] = xy

    def itemconfig(self, item, **kw):
        self.items[item].update(kw)

    def shown(self):
        return [(i['xy'][0], i['xy'][2], i['fill']) for i in self.items.values() if i['state'] == 'normal']


shell = page_text('shell.html')
attack, decay = map(float, re.search(r'ATTACK = ([\d.]+), DECAY = ([\d.]+)', shell).groups())
for name, start, target, k in (('rise', 0, 80, attack), ('fall', 80, 0, decay)):
    web = panel = start
    worst = 0
    for _ in range(30):                    # half a second: 60 Hz there, 30 Hz here
        for _ in range(2):
            web += (target - web) * k
        panel = rgpanel.glide(panel, target, 1 / 30)
        worst = max(worst, abs(web - panel))
    check(f'{name} follows the strip', worst < 1.5, f'(at most {worst:.2f} % apart)')

c = Canvas()
lane = rgpanel.Lane(c, 0, 0, 9, rgpanel.ZONES)
lane.add_mark()
lane.move(0, .03, 9)
check('an idle meter shows nothing', not c.shown(), str(c.shown()))
lane.move(100, 10, 10)
W = rgpanel.METER_W
check('full level fills all three zones', [(a, b) for a, b, _ in c.shown()] ==
      [(0, round(W * .7)), (round(W * .7), round(W * .95)), (round(W * .95), W)], str(c.shown()))
lane.move(40, 10, 11)
check('a lower level is green only, and the peak mark holds',
      [f for *_, f in c.shown()][0] == rgpanel.OK and len(c.shown()) == 2 and lane.peak == 100, str(c.shown()))
lane.move(40, .5, 12)
check('the peak falls after the hold', lane.peak == 100 - rgpanel.PEAK_FALL / 2, str(lane.peak))
before = c.calls
lane.move(40, .001, 12)
check('nothing is redrawn when nothing moves', c.calls - before <= 1)
lane.clear()
check('clear hides everything', not c.shown())

# the dot shows the radio's power, not audio
up = {'connected': True, 'endpoint_status': {}}
for name, args, want in (
        ('IC-7100 switched off, link up', ('ic7100', 'ic7100', {}, dict(up, endpoint_status={'radio_on': False})), (False, 'radio off')),
        ('IC-7100 on', ('ic7100', 'ic7100', {}, dict(up, endpoint_status={'radio_on': True})), (True, '')),
        ('D75 off', ('d75', 'd75', {'d75_radio_connected': False}, up), (False, 'radio off')),
        ('D75 on', ('d75', 'd75', {'d75_radio_connected': True}, up), (True, '')),
        ('AIOC endpoint: unknown', ('pi4b', 'pi4b', {}, up), (None, '')),
        ('AIOC endpoint: heard lately', ('pi4b', 'pi4b', {'radio_on': {'pi4b': True}}, up), (True, '')),
        ('endpoint gone', ('pi4b', 'pi4b', {}, {}), (False, 'offline')),
        ('TH-9800: unknown', ('aioc', None, {'radio_on': {'aioc': None}}, {}), (None, '')),
        ('SDR stopped', ('sdr1', None, {'radio_on': {'sdr1': False}, 'sdr1_enabled': True}, {}), (False, 'offline')),
        ('older gateway', ('sdr1', None, {'sdr1_enabled': True}, {}), (True, ''))):
    got = rgpanel.power(*args)
    check(f'power: {name}', got == want, str(got))

# ... and the gateway's side of it
from types import SimpleNamespace as NS  # noqa: E402
sys.path.insert(0, ROOT)
from gateway_core import RadioGateway  # noqa: E402


def node(state):
    return NS(enabled=True, _ami_health=lambda: (state, None))


import time  # noqa: E402
from audio_util import HeardAudio  # noqa: E402

HOLD = 20       # short: a CI machine has not been up for the real 15 minutes
now = time.monotonic()


def ago(seconds):
    return NS(last=now - seconds)


gw = NS(RADIO_HEARD_SECS=HOLD, cat_client=NS(_last_radio_rx=0), link_endpoints={},
        th9800_plugin=NS(_aioc_available=True, _aioc_fault=lambda: None, heard=NS(last=0)),
        sdr_plugin=NS(airband_running=lambda: True, tuner1_enabled=True, tuner2_enabled=False),
        _external_plugins={'usrp': node('up'), 'usrp2': node('down')})
got = RadioGateway._radio_on(gw)
check('gateway radio_on', got == {'aioc': None, 'sdr1': True, 'sdr2': False, 'usrp': True, 'usrp2': False}, str(got))

for name, audio, cat, want in (('audio lately', ago(HOLD - 15), 0, True), ('CAT lately', NS(last=0), now - HOLD + 15, True),
                               ('both too long ago', ago(HOLD + 1), now - HOLD - 1, None)):
    gw.th9800_plugin.heard, gw.cat_client._last_radio_rx = audio, cat
    got = RadioGateway._radio_on(gw)['aioc']
    check(f'TH-9800: {name}', got is want, str(got))
gw.th9800_plugin._aioc_fault = lambda: 'AIOC is not on USB'
gw.th9800_plugin.heard = ago(1)
check('TH-9800: AIOC unplugged beats audio lately', RadioGateway._radio_on(gw)['aioc'] is False)
gw.link_endpoints = {'Pi4b': NS(plugin_type='aioc', source_id='pi4b', heard=ago(5)),
                     'D75': NS(plugin_type='d75', source_id='d75', heard=ago(5))}
got = RadioGateway._radio_on(gw)
check('a link AIOC is judged by its audio, a D75 is not', got.get('pi4b') is True and 'd75' not in got, str(got))


def heard(levels):
    h = HeardAudio()
    for i, level in enumerate(levels):
        h.note(level, 100 + i * .05)
    return h.last


check('speech counts as heard', heard([60] * 12) > 0)
check('a click, silence or a low hiss does not', not heard([90] * 5 + [0] * 20 + [80] * 5) and not heard([10] * 100))
gw = NS(RADIO_HEARD_SECS=HOLD, cat_client=None, link_endpoints={}, th9800_plugin=None, sdr_plugin=None, _external_plugins={'usrp': node('starting')})
got = RadioGateway._radio_on(gw)
check('gateway radio_on with nothing there', got == {'aioc': False, 'sdr1': False, 'sdr2': False, 'usrp': None, 'usrp2': False}, str(got))
sys.exit(1 if failed else 0)
