#!/usr/bin/env python3
"""TX mute means no carrier and no audio, on every kind of radio and bus.

The routing page's TX mute on a link radio (KV4P, IC-7100, Pi4B, D75) set an
attribute nothing read: an announcer still keyed the radio and all its audio
went out (found on the bench, 2026-12-21).
"""
import sys
import time
import types

from _standin import Radio, bus, standin

from audio_bus import _PttWorker
from sources.network import LinkAudioSource

FAILS = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'   {detail}'))
    if not ok:
        FAILS.append(name)


def settle(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ── a real bus, tick thread and routing page command ───────────────────────
gw, web = standin([bus('announcer', ['announcer'], ['usrp_tx']), bus('two', ['bgm'], ['aioc_tx', 'usrp2_tx'])])
one, two_a, two_b = gw._external_plugins['usrp'], gw.th9800_plugin, gw._external_plugins['usrp2']


def mute(sink):
    return web._handle_routing_cmd({'cmd': 'mute', 'id': sink})['muted']


check('mute key', mute('usrp_tx') and one.tx_muted)
gw.announcer_source.on = True
time.sleep(0.5)
check('a muted radio is never keyed', one.keyings == [], one.keyings)
check('the source is still read, so nothing piles up', gw.announcer_source.pulls > 3)
mute('usrp_tx')
check('unmuting while the source plays keys it', settle(lambda: one.ptt_active and one.sent))
mute('usrp_tx')
check('muting in mid-over unkeys it', settle(lambda: not one.ptt_active))
gw.announcer_source.on = False

gw.bgm_source.on = True
check('a bus can key two radios', settle(lambda: two_a.ptt_active and two_b.ptt_active))
mute('aioc_tx')
check('muting the first unkeys only that one', settle(lambda: not two_a.ptt_active) and two_b.ptt_active)
sent = two_b.sent
check('and the other keeps sending', settle(lambda: two_b.sent > sent + 3))
gw.bgm_source.on = False
check('release still works', settle(lambda: not two_b.ptt_active))
gw.bus_manager.stop()

# ── the repeater buses key through the same worker ─────────────────────────
r = Radio('R')
r.tx_muted = True
w = _PttWorker('rep', lambda: [r])
w.request(True)
time.sleep(0.3)
check('the shared PTT worker skips a muted radio', r.keyings == [])
r.tx_muted = False
check('and follows the mute', settle(lambda: r.ptt_active))
w.shutdown()

# ── link radios: one setting for every page, and it is kept ────────────────
sent = []
lgw = types.SimpleNamespace(
    link_endpoint_settings={}, saves=0,
    link_server=types.SimpleNamespace(send_audio_to=lambda n, p: sent.append(n), send_audio=lambda *a: sent.append(a)))
lgw._save_link_settings = lambda: setattr(lgw, 'saves', lgw.saves + 1)
link = LinkAudioSource.__new__(LinkAudioSource)
link.gateway, link.endpoint_name = lgw, 'kv4p_v'
link.tx_audio_boost, link.tx_audio_level = 1.0, 0
link.put_audio(b'\x01\x00' * 2400)
check('an open link radio gets audio', len(sent) == 1, sent)
link.tx_muted = True
link.put_audio(b'\x01\x00' * 2400)
check('a muted one gets none', len(sent) == 1)
check('the mute is saved where the Endpoints page keeps it',
      lgw.link_endpoint_settings == {'kv4p_v': {'tx_muted': True}} and lgw.saves == 1)
lgw.link_endpoint_settings['kv4p_v']['tx_muted'] = False
check('and unmuting there works here', not link.tx_muted)

print(f'FAILED: {FAILS}' if FAILS else 'ALL PASS')
sys.exit(1 if FAILS else 0)
