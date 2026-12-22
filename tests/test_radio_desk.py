#!/usr/bin/env python3
"""The Radio desk page's choices, turned into wiring on a running BusManager."""
import json
import sys
import time

from _standin import bus, standin

import radio_desk as desk

FAILS = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'   {detail}'))
    if not ok:
        FAILS.append(name)


CLEAN = dict(hpf=True, lpf=True, dfn=True, agc=True, comp=True, dfn_engine='dpdfnet_remote', dfn_mix=1.0)
LIVE = [
    bus('listener', ['aioc'], pcm=True, loop=True, hpf=True, lpf=True, comp=True),
    bus('sdr2', ['sdr2'], ['broadcastify'], loop=True, **CLEAN),
    bus('sdr1', ['sdr1'], ['transcription'], loop=True, **CLEAN),
    bus('as1', ['usrp'], hpf=True, lpf=True, comp=True),
    bus('web_mic', ['webmic']),
    bus('announcer', ['bgm', 'announcer'], ['usrp2_tx']),
]
gw, web = standin(LIVE)
bm, radio2 = gw.bus_manager, gw._external_plugins['usrp2']


def do(cmd, **k):
    return web._handle_desk_cmd({'cmd': cmd, **k})


def row(rid):
    return next(r for r in web._desk_state()['radios'] if r['id'] == rid)


def talker(tid):
    return next(t for t in web._desk_state()['talkers'] if t['id'] == tid)


def edges():
    return {(c['from'], c['to']) for c in web._load_routing_config()[1]}


def settle(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


start = web._load_routing_config()

# ── reading a setup made by hand ───────────────────────────────────────────
json.dumps(web._desk_state())
check('listen and record read back', row('aioc')['listen'] and row('aioc')['record'] and not row('sdr1')['listen'])
check('sound presets recognised', (row('aioc')['sound'], row('sdr1')['sound'], row('usrp2')['sound']) == ('Light', 'Clean', 'Raw'))
check('sinks read back', row('sdr2')['sinks'] == ['broadcastify'] and row('sdr1')['sinks'] == ['transcription'])
check('talkers read back', talker('announcements')['targets'] == ['usrp2_tx'] and talker('mic')['targets'] == [])

# ── listening ──────────────────────────────────────────────────────────────
others = {i: b for i, b in bm._busses.items()}
r = do('listen', radio='sdr1', on=True)
check('listen to one switches the other off', r['ok'] and row('sdr1')['listen'] and not row('aioc')['listen'], r)
check('and is live at once', bm._bus_config['sdr1']['pcm'] and not bm._bus_config['listener']['pcm'])
check('without rebuilding a bus', all(bm._busses[i] is b for i, b in others.items()))
do('listen', radio='aioc', on=True, only=False)
check('mixing keeps both', row('sdr1')['listen'] and row('aioc')['listen'])

# ── a radio with no bus yet ────────────────────────────────────────────────
r = do('record', radio='usrp2', on=True)
made = row('usrp2')['bus']
check('recording a radio with no bus makes one', r['ok'] and made in bm._busses
      and desk.own_bus(*web._load_routing_config()[:2], 'usrp2')['id'] == made, r)
radio2.on = True
check('and it records', settle(lambda: gw.loop_recorder.fed.get(made)))
radio2.on = False
check('the busses already running were left alone', all(bm._busses[i] is b for i, b in others.items()))
do('record', radio='usrp2', on=False)
check('record off closes the recording', made in gw.loop_recorder.stopped)
check('its bus stays for next time', row('usrp2')['bus'] == made)

# ── exclusive sinks move ───────────────────────────────────────────────────
r = do('sink', radio='usrp', sink='broadcastify', on=True)
check('Broadcastify moves to the new radio', r['ok'] and ('as1', 'broadcastify') in edges() and ('sdr2', 'broadcastify') not in edges(), r)
do('sink', radio='usrp', sink='transcription', on=True)
check('transcription takes several', {('as1', 'transcription'), ('sdr1', 'transcription')} <= edges())
do('sink', radio='usrp', sink='transcription', on=False)
check('and drops one at a time', ('sdr1', 'transcription') in edges() and ('as1', 'transcription') not in edges())

# ── sound ──────────────────────────────────────────────────────────────────
do('sound', radio='usrp', preset='Clean')
proc = bm._bus_config['as1']
check('Clean copies the denoise set up elsewhere', proc['dfn'] and proc['dfn_engine'] == 'dpdfnet_remote' and proc['dfn_mix'] == 1.0, proc)
do('filter', radio='usrp', filter='agc', on=False)
check('one filter off is Custom', row('usrp')['sound'] == 'Custom' and not bm._bus_processors['as1'].enable_agc)

# ── on air ─────────────────────────────────────────────────────────────────
r = do('air', talker='mic', sink='usrp2_tx')
check('a second talker joins the bus the radio has', r['ok'] and ('webmic', 'announcer') in edges() and ('webmic', 'web_mic') not in edges(), r)
gw.web_mic_source.on = True
check('and keys it', settle(lambda: radio2.ptt_active and radio2.sent > 2))
do('air', talker='mic', sink=None)
check('off air unkeys it', settle(lambda: not radio2.ptt_active))
sent = radio2.sent
time.sleep(0.4)
check('and nothing more is sent', radio2.sent == sent)
gw.web_mic_source.on = False
check('announcements stayed on that radio', talker('announcements')['targets'] == ['usrp2_tx'])
do('air', talker='mic', sink='usrp_tx')
check('the mic goes back to its own bus', ('webmic', 'web_mic') in edges() and ('web_mic', 'usrp_tx') in edges())
do('air', talker='announcements', sink='aioc_tx')
check('announcements move as a pair', {('announcer', 'announcer'), ('bgm', 'announcer'), ('announcer', 'aioc_tx')} <= edges()
      and talker('announcements')['targets'] == ['aioc_tx'])
do('air', talker='pc', sink='usrp2_tx')
do('air', talker='sounds', sink='usrp2_tx')
check('a talker joining the PC takes the PC along', set(talker('pc')['targets'] + talker('sounds')['targets']) == {'usrp2_tx'}
      and 'pc_talk' not in bm._busses)
web._handle_routing_cmd({'cmd': 'client_route', 'talk': None})
check('so the PC letting go leaves it on air', talker('sounds')['targets'] == ['usrp2_tx'] and not talker('pc')['targets'])

# ── what it refuses ────────────────────────────────────────────────────────
n = len(web._desk_undo)
web._handle_routing_cmd({'cmd': 'connect', 'source': 'sdr2', 'bus': 'as1'})
r = do('record', radio='usrp', on=True)
check('a radio on a mix is left to the editor', not r['ok'] and 'mixed' in r['error'] and row('usrp')['mixed_on'] == 'as1', r)
for bad in (dict(cmd='record', radio='nope', on=True), dict(cmd='sink', radio='aioc', sink='usrp_tx', on=True),
            dict(cmd='air', talker='mic', sink='remote_audio_tx'), dict(cmd='sound', radio='aioc', preset='Loud'), dict(cmd='x')):
    r = web._handle_desk_cmd(bad)
    check(f'refused: {bad}', not r['ok'] and r['error'])
check('refusals leave no undo step', len(web._desk_undo) == n)
r = do('undo')
check('undo refuses after a change made elsewhere', not r['ok'] and not web._desk_undo, r)

# ── undo and scenes ────────────────────────────────────────────────────────
web._save_routing_config(start[0], start[1])
web._reload_routing()
do('scene_save', name='Everyday')
base = desk.snapshot(*web._load_routing_config()[:2])
do('listen', radio='usrp', on=True)
do('sink', radio='usrp', sink='broadcastify', on=True)
do('air', talker='mic', sink='usrp_tx')
check('a change marks the scene', web._desk_state()['scene_changed'])
do('scene_save', name='Net')
do('scene', name='Everyday')
now = desk.snapshot(*web._load_routing_config()[:2])
check('a scene puts everything back', desk.same(now, base) and web._desk_state()['scene'] == 'Everyday' and not web._desk_state()['scene_changed'])
check('and the running busses match', set(bm._busses) == {b['id'] for b in base['busses']})
do('undo')
check('undo goes back to the scene before', web._desk_state()['scene'] == 'Net' and row('usrp')['listen'])
for _ in range(3):
    do('undo')
check('undo steps all the way back', desk.same(desk.snapshot(*web._load_routing_config()[:2]), base) and not do('undo')['ok'])
do('scene_delete', name='Net')
check('scenes can be deleted', web._desk_state()['scenes'] == ['Everyday'])

# ── a radio the Windows client is hearing ──────────────────────────────────
c = desk.snapshot([bus('pc_hear', ['usrp2'], ['remote_audio_tx'])],
                  [{'type': 'source-bus', 'from': 'usrp2', 'to': 'pc_hear'}, {'type': 'bus-sink', 'from': 'pc_hear', 'to': 'remote_audio_tx'}])
b, w = desk.set_record(c['busses'], c['connections'], 'usrp2', 'AllStar 2', True)
check("its new bus takes the PC's feed over", {(x['from'], x['to']) for x in w} == {('usrp2', 'allstar_2'), ('allstar_2', 'remote_audio_tx')}, w)
check('names', [desk.pretty(x) for x in ('kv4p_vhf', 'ic7100', 'TH-9800', 'AllStar 1')] == ['KV4P VHF', 'IC7100', 'TH-9800', 'AllStar 1'])

bm.stop()
print(f'FAILED: {FAILS}' if FAILS else 'ALL PASS')
sys.exit(1 if FAILS else 0)
