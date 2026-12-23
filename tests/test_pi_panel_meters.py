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


shell = open(os.path.join(ROOT, 'web_pages', 'shell.html')).read()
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


gw = NS(th9800_plugin=NS(_aioc_available=True, _aioc_fault=lambda: None),
        sdr_plugin=NS(airband_running=lambda: True, tuner1_enabled=True, tuner2_enabled=False),
        _external_plugins={'usrp': node('up'), 'usrp2': node('down')})
got = RadioGateway._radio_on(gw)
check('gateway radio_on', got == {'aioc': None, 'sdr1': True, 'sdr2': False, 'usrp': True, 'usrp2': False}, str(got))
gw = NS(th9800_plugin=None, sdr_plugin=None, _external_plugins={'usrp': node('starting')})
got = RadioGateway._radio_on(gw)
check('gateway radio_on with nothing there', got == {'aioc': False, 'sdr1': False, 'sdr2': False, 'usrp': None, 'usrp2': False}, str(got))
sys.exit(1 if failed else 0)
