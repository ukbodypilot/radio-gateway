#!/usr/bin/env python3
"""LinkState: link endpoint state pulled out of RadioGateway (2026-12 review).

Pins: the gateway's old names (link_endpoints, _link_last_status ...) read
and write the same objects as gw.link; the link callbacks' bookkeeping
(register, ack, status, disconnect) happens in LinkState's methods; settings
persist through it.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from core.link_state import LINK_ALIASES, LinkState  # noqa: E402
import gateway_core  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


gw = gateway_core.RadioGateway.__new__(gateway_core.RadioGateway)
check("an old name works on an object made with __new__", gw.link_endpoints == {})
check("...and creates gw.link", isinstance(gw.link, LinkState))
for old, field in LINK_ALIASES.items():
    check(f"gw.{old} is gw.link.{field}", getattr(gw, old) is getattr(gw.link, field))
gw.link_endpoints = {'a': 1}
check("assigning the old name sets the LinkState field", gw.link.endpoints == {'a': 1})

ls = LinkState(settings_path=os.path.join(tempfile.mkdtemp(prefix='rg_link_'), 'x', 'link.json'))
ls.endpoint_registered('d75', 'SRC')
check("register sets endpoint, ptt, status, tx level",
      ls.endpoints == {'d75': 'SRC'} and ls.ptt_active == {'d75': False}
      and ls.last_status == {'d75': {}} and ls.tx_levels == {'d75': 0})
check("ptt ack", ls.note_ack('d75', 'ptt', {'ptt': True}) is False and ls.ptt_active['d75'] is True)
check("status ack merges and says so",
      ls.note_ack('d75', 'status', {'status': {'freq': 145.5}}) and ls.last_status['d75']['freq'] == 145.5)
ls.note_ack('d75', 'squelch', {'ok': True, 'squelch': 3})
check("other acks merge their fields, not ok/error", ls.last_status['d75'] == {'freq': 145.5, 'squelch': 3})
ls.note_status('d75', {'ptt_active': False, 'battery': 80})
check("status push merges and updates ptt", ls.ptt_active['d75'] is False and ls.last_status['d75']['battery'] == 80)
ls.display_registered('panel', {'name': 'panel'})
check("display registered", 'panel' in ls.displays and ls.last_status['panel'] == {})
check("forget returns the source and clears everything", ls.forget('d75') == 'SRC'
      and not any('d75' in d for d in (ls.endpoints, ls.ptt_active, ls.last_status, ls.tx_levels)))
ls.forget('panel')
check("forget clears a display", 'panel' not in ls.displays)
ls.settings = {'d75': {'rx_muted': True}}
ls.save_settings()
ls2 = LinkState(settings_path=ls.settings_path)
ls2.load_settings()
check("settings round-trip through the file", ls2.settings == {'d75': {'rx_muted': True}})

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
