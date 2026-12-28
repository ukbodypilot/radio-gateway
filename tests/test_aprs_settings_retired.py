#!/usr/bin/env python3
"""The four APRS transmit settings are retired, not silently ignored.

Found in the December 2026 dead-code sweep: PACKET_APRS_COMMENT,
PACKET_APRS_SYMBOL, PACKET_APRS_BEACON_INTERVAL and PACKET_DIGIPEAT were
on the web form and read into the packet plugin, and nothing used them.
The live TNC (direwolf started by the IC-7100 endpoint) sends no beacon and
has no DIGIPEAT line, so the form offered switches that did nothing.
Wiring them up would start transmitting beacons and digipeating
(PACKET_DIGIPEAT defaulted to true), so they are retired instead: off the
form and the example config, listed in RETIRED, and an existing config
that still has them loads as before.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import _hwstubs  # noqa: E402,F401
import config_schema as cs  # noqa: E402
from _tmpdirs import mkdtemp  # noqa: E402

failed = 0
KEYS = ('PACKET_APRS_COMMENT', 'PACKET_APRS_SYMBOL', 'PACKET_APRS_BEACON_INTERVAL', 'PACKET_DIGIPEAT')


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


on_form = {k for _, _, keys in cs.LAYOUT for k in keys}
for k in KEYS:
    check(f"{k}: no default, not on the form, listed as retired",
          k not in cs.DEFAULTS and k not in on_form and k in cs.RETIRED)
example = open(os.path.join(REPO, 'examples', 'gateway_config.txt'), encoding='utf-8').read()
check("gone from the example config", not any(k in example for k in KEYS))
plugin = open(os.path.join(REPO, 'plugins', 'packet.py'), encoding='utf-8').read()
check("the packet plugin no longer reads them", not any(k in plugin for k in KEYS))

from radio_gateway import Config  # noqa: E402
path = os.path.join(mkdtemp('aprs-retired-'), 'gateway_config.txt')
with open(path, 'w') as f:
    f.write("[packet]\nPACKET_CALLSIGN = N0CALL\nPACKET_DIGIPEAT = true\nPACKET_APRS_SYMBOL = /#\n")
c = Config(path)
check("an old config with them still loads", c.PACKET_CALLSIGN == 'N0CALL')

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
