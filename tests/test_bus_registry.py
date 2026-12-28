#!/usr/bin/env python3
"""BusManager: one source registry (audio_registry), sinks by table, routing config parsed once.

1. source_registry() lists every source with the listen-bus priority and
   duck flag it had when sync_listen_bus built its own map; _get_source()
   finds the same objects (and the legacy 'sdr' id).
2. Every passive sink has a delivery method, and a radio TX sink falls
   through to _deliver_radio_tx.
3. _routing() parses the file once per change, hands out copies, and keeps
   the old result when the file is missing or mid-write.
"""
import json
import os
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401
from _cfg import stub_config  # noqa: E402
from _gw import stub_gateway  # noqa: E402
from bus_manager import BusManager  # noqa: E402
import audio_registry  # noqa: E402

FAIL = []
NS = types.SimpleNamespace


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def src(name, **k):
    return NS(name=name, **k)


cfg = stub_config(SDR_DUCK=True, SDR2_DUCK=False, REMOTE_AUDIO_PRIORITY=3, REMOTE_AUDIO_DUCK=True,
                  LINK_AUDIO_PRIORITY=2, LINK_AUDIO_DUCK=True)
sdr = NS(_tuner1=src('t1', sdr_priority=1), _tuner2=src('t2', sdr_priority=1.5))
attrs = {attr: src(sid) for sid, attr, _, _ in audio_registry.GATEWAY_SOURCES}
gw = stub_gateway(config=cfg, sdr_plugin=sdr, **attrs,
                  link_endpoints={'D75': src('d75ep', source_id='d75')},
                  _external_plugins={'usrp': src('usrp', priority=4, duck=True, ptt_control=True)})
bm = BusManager.__new__(BusManager)
bm.gateway, bm.config = gw, cfg

print("1. the source registry")
reg = bm.source_registry()
want = {'sdr1': 11, 'sdr2': 11.5, 'aioc': 1, 'playback': 0, 'bgm': 12, 'announcer': 1, 'netplayer': 2,
        'loop_playback': 10, 'webmic': 0, 'announce': 0, 'monitor': 5, 'mumble_rx': 0,
        'remote_audio': 13, 'echolink': 2, 'd75': 12, 'usrp': 4}
check('every source is listed', set(reg) == set(want), str(sorted(set(reg) ^ set(want))))
check('listen-bus priorities as before', {k: v[1] for k, v in reg.items()} == want,
      str({k: v[1] for k, v in reg.items()}))
ducks = {k for k, v in reg.items() if v[2]}
check('duckable: SDR1, BGM, loop playback, remote audio, endpoints',
      ducks == {'sdr1', 'bgm', 'loop_playback', 'remote_audio', 'd75'}, str(sorted(ducks)))
check('a PTT-controlled plugin is never ducked', reg['usrp'][2] is False)
check('_get_source finds the same objects', all(bm._get_source(k) is v[0] for k, v in reg.items()))
check("legacy 'sdr' is tuner 1", bm._get_source('sdr') is sdr._tuner1)
gw.sdr_plugin = NS(_tuner1=None, _tuner2=None)
check("combined 'sdr' only without tuners", 'sdr' in bm.source_registry() and 'sdr1' not in bm.source_registry())
gw.sdr_plugin = sdr
check('an absent source is not listed', 'playback' not in audio_registry.source_registry(stub_gateway(config=cfg)))
check('a TX sink id finds its radio', audio_registry.get_radio(gw, 'usrp_tx') is gw._external_plugins['usrp']
      and audio_registry.get_radio(gw, 'aioc_tx') is gw.th9800_plugin)
check('get_object finds sources and sinks', audio_registry.get_object(gw, 'echolink') is gw.echolink_source
      and audio_registry.get_object(gw, 'usrp_tx') is gw._external_plugins['usrp'])

print("\n2. sinks")
for sink in ('mumble', 'speaker', 'broadcastify', 'broadcastify_l', 'broadcastify_r',
             'transcription', 'remote_audio_tx'):
    check(f'{sink} has a delivery method', callable(BusManager._SINK_DELIVERY.get(sink)))
spoken = []
gw._speaker_enqueue = spoken.append
bm._busses, bm._bus_processors, bm._bus_config, bm._listen_bus_id = {}, {}, {}, 'listen'
bm._bus_final_tick, bm._pcm_tick, bm._mp3_tick = {}, [], []
bm._meters = {k: 0 for k in ('stream_audio', 'stream_audio_l', 'stream_audio_r', 'mumble_tx',
                             'transcription', 'remote_audio_tx')}
radio = []
bm._deliver_radio_tx = lambda sink_id, *a: radio.append(sink_id)
bm._get_radio_plugin = lambda sid: object() if sid == 'kv4p_vhf_tx' else None
gw.calculate_audio_level = lambda a: 50
ctx = NS(stream_trace=None, muted_sinks=frozenset(), sink_gains={}, mumble=None, stream_output=None,
         transcriber=None, remote_audio_server=None, link_endpoints={}, link_server=None,
         link_endpoint_settings={}, loop_recorder=None)
out = NS(mixed_audio=b'\x01\x00' * 8, audio={'speaker': b'\x01\x00' * 8, 'kv4p_vhf_tx': b'\x01\x00' * 8,
                                             'mumble': b'\x01\x00' * 8, 'nowhere': b'\x01\x00' * 8})
bm._deliver_audio(out, 'solo1', ctx)
check('the speaker sink got the audio', len(spoken) == 1)
check('a radio TX sink goes to _deliver_radio_tx', radio == ['kv4p_vhf_tx'], str(radio))
check('mumble without a Mumble client is skipped quietly', bm._meters['mumble_tx'] == 0)

print("\n3. routing config parsed once")
d = tempfile.mkdtemp(prefix='rg_routing_')
bm._config_path = os.path.join(d, 'routing_config.json')
check('missing file: None', bm._routing() is None)
with open(bm._config_path, 'w') as f:
    json.dump({'busses': [{'id': 'listen', 'type': 'listen'}], 'connections': []}, f)
loads = []
real_load = json.load
json.load = lambda f: loads.append(1) or real_load(f)
a = bm._routing()
b = bm._routing()
check('parsed once for two reads', len(loads) == 1)
a['busses'].clear()
check('each read is a copy', bm._routing()['busses'] == [{'id': 'listen', 'type': 'listen'}])
time.sleep(0.01)
with open(bm._config_path, 'w') as f:
    json.dump({'busses': [], 'connections': [{'type': 'bus-sink', 'from': 'x', 'to': 'y'}]}, f)
check('a changed file is read again', bm._routing()['connections'] and len(loads) == 2)
with open(bm._config_path, 'w') as f:
    f.write('{"busses": [')
check('a half-written file: None', bm._routing() is None)
try:
    bm._routing(strict=True)
    strict_raised = False
except json.JSONDecodeError:
    strict_raised = True
check('strict raises instead', strict_raised)
json.load = real_load

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
