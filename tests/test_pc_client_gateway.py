#!/usr/bin/env python3
"""Gateway side of the Windows client: the talk key and the Hear/Talk routing."""
import json
import os
import socket
import struct
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _hwstubs  # noqa: E402,F401
from _cfg import stub_config  # noqa: E402
from _gw import stub_gateway  # noqa: E402
import numpy as np  # noqa: E402
import pc_client as pc  # noqa: E402
from routing_rules import find_sink_conflicts  # noqa: E402
from sources.network import RemoteAudioSource  # noqa: E402
from web.routing_cmds import _RoutingCmdsMixin  # noqa: E402

FAILS = []


def check(name, ok, detail=''):
    print(("PASS " if ok else "FAIL ") + name + ('' if ok else f'   {detail}'))
    if not ok:
        FAILS.append(name)


# ── talk key over a real socket ────────────────────────────────────────────
cfg = stub_config(
    REMOTE_AUDIO_PRIORITY=2, REMOTE_AUDIO_DUCK=False, AUDIO_CHUNK_SIZE=2400,
    REMOTE_AUDIO_JITTER_PREFILL=2, REMOTE_AUDIO_DISPLAY_GAIN=1.0,
    REMOTE_AUDIO_AUDIO_BOOST=1.0, REMOTE_AUDIO_PORT=0, VERBOSE_LOGGING=False)
s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
src = RemoteAudioSource(cfg, types.SimpleNamespace(tx_muted=False, rx_muted=False))
src.TALK_TIMEOUT_S, src.MAX_TALK_S = 0.4, 1.0
src.setup_audio(port_override=port)
c = socket.create_connection(('127.0.0.1', port))
LOUD = np.full(2400, 8000, dtype=np.int16).tobytes()


def send(payload):
    c.sendall(struct.pack('>I', len(payload)) + payload)


def talk(on):
    send(b'RGC1' + json.dumps({'talk': on}).encode())


def pull(n=3):
    """Send n chunks, read them back: [(has audio, ptt flag), ...]"""
    for _ in range(n):
        send(LOUD)
    time.sleep(0.1)
    return [(a is not None, p) for a, p in (src.get_audio(2400) for _ in range(n))]


check('audio without a talk key never asserts PTT', pull() == [(True, False)] * 3)
talk(True)
check('talking asserts PTT', pull() == [(True, True)] * 3)
check('status says talking', src.talk_status()['talking'])
talk(False)
check('release drops PTT, program audio still flows', pull() == [(True, False)] * 3)
talk(True); time.sleep(0.6)
check('lost refreshes: no PTT and no audio', pull() == [(False, False)] * 3, src.talk_status())
check('counted as lost', src.talk_lost == 1)
talk(True)
check('a refresh brings it back', pull() == [(True, True)] * 3)
t0 = time.monotonic()
while time.monotonic() - t0 < 1.2:
    talk(True); src.get_audio(2400); time.sleep(0.1)
check('an over past the limit is cut although refreshes continue',
      pull() == [(False, False)] * 3 and src.talk_limited == 1, src.talk_status())
talk(False); talk(True)
check('release resets the limit', pull() == [(True, True)] * 3)
for junk in (b'RGC1', b'RGC1{', b'RGC1[]', b'RGC1{"talk', b'\x00\x00'):
    send(junk)
check('junk control frames are harmless', pull() == [(True, True)] * 3)
c.close(); time.sleep(0.2)
check('a closed connection drops the key', not src.talk_status()['talking'])
src.cleanup()


# ── the gateway dials back as soon as the PC appears ───────────────────────
from sources.network import RemoteAudioServer  # noqa: E402
srv = RemoteAudioServer(stub_config(REMOTE_AUDIO_HOST='127.0.0.1', REMOTE_AUDIO_PORT=1))
srv._running = True
t0 = time.monotonic(); srv.peer_host_fn = lambda: '1.2.3.4' if time.monotonic() - t0 > 0.6 else None
srv._wait_retry(30)
check('retry wait ends when the PC connects', time.monotonic() - t0 < 2)
t0 = time.monotonic(); srv.peer_host_fn = lambda: '1.2.3.4'
srv._wait_retry(0.7)
check('but not when it was already there', time.monotonic() - t0 >= 0.69)


# ── routing plans ──────────────────────────────────────────────────────────
def edge(a, b):
    kind = 'source-bus' if b in ('rx', 'tx', 'mix', 'lis', 'pc_talk', 'pc_hear') else 'bus-sink'
    return {'type': kind, 'from': a, 'to': b}


BUS = [{'id': 'rx', 'type': 'solo'}, {'id': 'tx', 'type': 'solo'}, {'id': 'mix', 'type': 'solo'},
       {'id': 'lis', 'type': 'listen'}]
CON = [edge('ic7100', 'rx'), edge('rx', 'remote_audio_tx'), edge('webmic', 'tx'),
       edge('tx', 'ic7100_tx'), edge('sdr1', 'mix'), edge('sdr2', 'mix'), edge('lis', 'kv4p_tx'),
       edge('lis', 'mumble')]
IDS = {'ic7100', 'sdr1', 'sdr2', 'kv4p', 'aioc'}


def key(conns):
    return {(x['from'], x['to']) for x in conns}


r = pc.current_route(CON, IDS)
check('reads the current route', r == {'hear': 'ic7100', 'hear_bus': 'rx', 'talk': []}, r)
n = pc.plan_talk(BUS, CON, 'ic7100_tx')
check('talk joins the bus the radio already has',
      key(n) - key(CON) == {('remote_audio', 'tx')} and key(CON) <= key(n))
check('and reads back', pc.current_route(n, IDS)['talk'] == ['ic7100_tx'])
n2 = pc.plan_talk(BUS, n, 'aioc_tx')
check('talk to a radio without a bus makes one and leaves the old radio',
      key(n2) - key(CON) == {('remote_audio', 'pc_talk'), ('pc_talk', 'aioc_tx')})
busses = pc.apply_plan(BUS, n2)
made = next(b for b in busses if b['id'] == 'pc_talk')
check('the new bus is listed with its ends',
      made['type'] == 'solo' and made['sources'] == ['remote_audio'] and made['sinks'] == ['aioc_tx'])
n3 = pc.plan_talk(busses, n2, None)
check('talk to nobody restores the original edges', key(n3) == key(CON))
check('and drops the bus again', all(b['id'] != 'pc_talk' for b in pc.apply_plan(busses, n3)))
try:
    pc.plan_talk(BUS, CON, 'kv4p_tx'); check('a listen bus is refused', False)
except ValueError:
    check('a listen bus is refused', True)
keep = CON + [edge('remote_audio', 'mix')]
check('PC audio wired elsewhere on purpose is kept', ('remote_audio', 'mix') in key(pc.plan_talk(BUS, keep, 'ic7100_tx')))

h = pc.plan_hear(BUS, CON, 'sdr1')
check('a radio sharing a bus gets its own, not the mix',
      {('sdr1', 'pc_hear'), ('pc_hear', 'remote_audio_tx')} == key(h) - key(CON))
check('only one bus feeds the PC', not find_sink_conflicts(h))
check('hear reads back', pc.current_route(h, IDS)['hear'] == 'sdr1')
check('back to a radio with its own bus', key(pc.plan_hear(BUS, h, 'ic7100')) == key(CON))
check('hear nothing', key(pc.plan_hear(BUS, CON, None)) == key(CON) - {('rx', 'remote_audio_tx')})


class Web(_RoutingCmdsMixin):
    gateway = None
    saves = reloads = 0

    def _load_routing_config(self):
        return [dict(b) for b in BUS], list(self.con), None

    def _save_routing_config(self, busses, connections, layout=None):
        self.con, self.saves = connections, self.saves + 1

    def _reload_routing(self):
        self.reloads += 1
        return {'ok': True}


w = Web(); w.con = list(CON)
check('command applies both halves at once',
      w._handle_routing_cmd({'cmd': 'client_route', 'hear': 'sdr2', 'talk': 'ic7100_tx'})['ok']
      and w.saves == 1 and w.reloads == 1
      and pc.current_route(w.con, IDS) == {'hear': 'sdr2', 'hear_bus': 'pc_hear', 'talk': ['ic7100_tx']})
w._handle_routing_cmd({'cmd': 'client_route', 'talk': 'ic7100_tx'})
check('choosing the same radio again does not reload', w.reloads == 1)
bad = w._handle_routing_cmd({'cmd': 'client_route', 'talk': 'kv4p_tx'})
check('a refusal says why and saves nothing', not bad['ok'] and 'listen bus' in bad['error'] and w.saves == 1)

# ── status row for each kind of radio ──────────────────────────────────────
NS = types.SimpleNamespace
ep = lambda sid, **k: NS(source_id=sid, sink_id=sid + '_tx', audio_level=7, server_connected=True,
                         _endpoint_caps={'ptt': True}, **k)
gw = stub_gateway(th9800_plugin=NS(audio_level=3, ptt_active=True), link_endpoints={'IC7100': ep('ic7100'), 'D75': ep('d75'), 'K': ep('k')},
        cat_client=NS(get_radio_state=lambda: {'left': {'display': '147435', 'icons': {'MAIN': False}},
                                               'right': {'display': '437450', 'icons': {'MAIN': True}}}),
        _link_last_status={'IC7100': {'radio_on': True, 'freq': 147.435, 'mode': 'FM'}, 'D75': {'plugin': 'd75'},
                           'K': {'frequency': '146.520000'}},
        _link_ptt_active={'IC7100': True}, link_endpoint_settings={'K': {'tx_muted': True}},
        sdr_plugin=NS(_tuner1=NS(audio_level=9), _tuner2=None, frequency=446.76, modulation='nfm'),
        _external_plugins={'usrp': NS(CAPABILITIES={'audio_rx', 'audio_tx'}, PLUGIN_NAME='AllStar 1 (USRP)', node='1234', audio_level=1)},
        remote_audio_source=src)
rows = {r['id']: r for r in pc.client_state(gw, CON)['radios']}
check('TH-9800 shows its main side', rows['aioc']['freq'] == '437.450' and rows['aioc']['keyed'])
check('IC-7100 frequency, mode, keyed', (rows['ic7100']['freq'], rows['ic7100']['mode'], rows['ic7100']['keyed']) == ('147.435', 'FM', True))
check('a D75 with no radio is off', not rows['d75']['online'] and rows['d75']['note'] == 'Radio off')
check('text frequency and TX mute', rows['k']['freq'] == '146.520' and rows['k']['tx_muted'])
check('an SDR can be heard, not talked to', rows['sdr1']['sink'] is None and rows['sdr1']['freq'] == '446.760')
check('an AllStar node shows its number', rows['usrp']['note'] == 'Node 1234' and rows['usrp']['sink'] == 'usrp_tx')
json.dumps(rows)

print("FAILED: %s" % FAILS if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
