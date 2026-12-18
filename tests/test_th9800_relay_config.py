#!/usr/bin/env python3
"""TH-9800 relays follow the config keys the web form actually sets.

Until 2026-12-18 the PTT relay opened only on ENABLE_PTT_RELAY (in no schema
or form), so PTT_METHOD = relay keyed nothing; and the charger relay read
RELAY_CHARGER_GPIO, so RELAY_CHARGER_CONTROL / CHARGER_RELAY_GPIO were ignored.
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _hwstubs  # noqa: E402,F401
import config_schema  # noqa: E402
import plugins.th9800 as th  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class FakeSerial:
    def __init__(self, device, baud):
        self.kind, self.where = 'serial', device

    def open(self):
        return True


class FakeGPIO:
    def __init__(self, pin):
        self.kind, self.where = 'gpio', pin

    def open(self):
        return True


th.RelayController, th.GPIORelayController = FakeSerial, FakeGPIO


def relays(ptt_method='aioc', **over):
    cfg = types.SimpleNamespace(**config_schema.DEFAULTS)
    for k, v in over.items():
        setattr(cfg, k, v)
    p = th.TH9800Plugin.__new__(th.TH9800Plugin)
    p._config = cfg
    p._ptt_method = ptt_method
    p._relay_ptt = p._relay_radio = p._relay_charger = None
    p._init_relays()
    return p


check('PTT_METHOD = relay opens the PTT relay', relays('relay')._relay_ptt is not None)
check('PTT_METHOD = aioc leaves it closed', relays('aioc')._relay_ptt is None)
check('legacy ENABLE_PTT_RELAY still opens it', relays('aioc', ENABLE_PTT_RELAY=True)._relay_ptt is not None)

c = relays(ENABLE_RELAY_CHARGER=True, RELAY_CHARGER_CONTROL='gpio', CHARGER_RELAY_GPIO=17)._relay_charger
check('charger control = gpio uses CHARGER_RELAY_GPIO', c and c.kind == 'gpio' and c.where == 17, repr(vars(c)))
c = relays(ENABLE_RELAY_CHARGER=True, RELAY_CHARGER_CONTROL='serial')._relay_charger
check('charger control = serial uses the serial device', c and c.kind == 'serial')
c = relays(ENABLE_RELAY_CHARGER=True, RELAY_CHARGER_CONTROL='serial', RELAY_CHARGER_GPIO=5)._relay_charger
check('legacy RELAY_CHARGER_GPIO still wins', c and c.kind == 'gpio' and c.where == 5)
check('charger relay off stays off', relays()._relay_charger is None)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
