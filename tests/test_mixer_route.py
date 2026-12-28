#!/usr/bin/env python3
"""POST /mixer, action by action (characterisation).

Written before splitting handle_mixer (277 lines, one if/elif per action)
into one function per action (tester, 28 Dec 2026: split the longest
functions only where tests cover them). Pins every action's reply and
side effect so the split can be checked against it.
"""

import io
import json
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
import web_routes_audio as wra  # noqa: E402
import kv4p_endpoints  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class Handler:
    def __init__(self, body):
        raw = json.dumps(body).encode()
        self.headers = {'Content-Length': str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()

    def send_response(self, code):
        self.code = code

    def send_header(self, *a):
        pass

    def end_headers(self):
        pass


class Proc:
    def __init__(self, active):
        self.active = active

    def get_active_list(self):
        return list(self.active)


def make_gw():
    src = lambda **k: types.SimpleNamespace(**k)  # noqa: E731
    sources = {
        'sdr': src(duck=True, audio_boost=1.0, muted=False),
        'd75': src(duck=False, audio_boost=1.5, muted=False),
        'kv4p': src(duck=False, audio_boost=1.0, muted=False),
        'remote': src(duck=True, audio_boost=2.0, muted=False),
        'nodeck': src(),
    }
    saved = []
    toggles = []
    ep = src(source_id='link_hilltop', muted=False, _jitter_prefill=4,
             set_jitter_prefill=lambda v: max(1, min(20, int(v))))
    gw = types.SimpleNamespace(
        config=types.SimpleNamespace(ENABLE_AGC=False, ENABLE_ECHO_CANCELLATION=False,
                                     ENABLE_VAD=True, INPUT_VOLUME=1.0),
        tx_muted=False, rx_muted=False, sdr_muted=False, sdr2_muted=False,
        remote_audio_muted=False, announce_input_muted=False, speaker_muted=False,
        sdr_plugin=sources['sdr'], remote_audio_source=sources['remote'],
        announce_input_source=src(muted=False), tx_talkback=False,
        link_endpoints={'Hilltop': ep}, link_endpoint_settings={},
        _save_link_settings=lambda: saved.append(1),
        radio_processor=Proc(['hpf']), sdr_processor=Proc([]), d75_processor=Proc(['gate']),
        handle_proc_toggle=lambda s, f, state=None: toggles.append((s, f, state)),
        get_status_dict=lambda: {'tx_muted': False, 'rx_muted': True, 'sdr1_level': 42,
                                 'volume': 1.2, 'vad_enabled': True, 'sdr1_duck': True,
                                 'manual_ptt': False},
    )
    gw._sources, gw._saved, gw._toggles = sources, saved, toggles
    return gw


wra._resolve_source = lambda gw, sid: gw._sources.get(sid)
kv4p_endpoints.first_endpoint = lambda gw: gw._sources['kv4p']


def post(gw, body):
    h = Handler(body)
    wra.handle_mixer(h, types.SimpleNamespace(gateway=gw))
    return json.loads(h.wfile.getvalue())


print("\n1. status")
gw = make_gw()
d = post(gw, {'action': 'status'})
check("ok with every section", d['ok'] and set(d) >= {'mutes', 'levels', 'volume', 'duck', 'ducked',
                                                       'flags', 'boost', 'processing'}, d)
check("mutes and levels from the status dict", d['mutes']['rx'] is True and d['levels']['sdr1'] == 42)
check("duck read from the sources", d['duck']['sdr2'] is True and d['duck']['d75'] is False)
check("boost in percent", d['boost'] == {'d75': 150, 'kv4p': 100, 'remote': 200}, d['boost'])
check("processing lists", d['processing'] == {'radio': ['hpf'], 'sdr': [], 'd75': ['gate'], 'kv4p': []})
check("flags", d['flags']['vad'] is True and d['flags']['agc'] is False)
check("no gateway", post(None, {'action': 'status'}) == {'ok': False, 'error': 'no gateway'})

print("\n2. mute / unmute / toggle")
gw = make_gw()
check("global toggle mutes both", post(gw, {'action': 'toggle', 'source': 'global'}) == {'ok': True, 'muted': True}
      and gw.tx_muted and gw.rx_muted)
check("global unmute", post(gw, {'action': 'unmute', 'source': 'global'})['muted'] is False and not gw.tx_muted)
d = post(gw, {'action': 'mute', 'source': 'sdr1'})
check("sdr1 mute sets the flag and the plugin", d == {'ok': True, 'source': 'sdr1', 'muted': True}
      and gw.sdr_muted and gw.sdr_plugin.muted)
d = post(gw, {'action': 'toggle', 'source': 'kv4p'})
check("kv4p toggles its endpoint's own mute", d['muted'] is True and gw._sources['kv4p'].muted)
d = post(gw, {'action': 'toggle', 'source': 'link_rx:Hilltop'})
check("link_rx toggles, mirrors and saves", d == {'ok': True, 'muted': True}
      and gw.link_endpoints['Hilltop'].muted and gw.link_endpoint_settings['Hilltop']['rx_muted']
      and gw._saved)
d = post(gw, {'action': 'mute', 'source': 'link_tx:Hilltop'})
check("link_tx sets tx_muted only", d['muted'] is True and gw.link_endpoint_settings['Hilltop']['tx_muted'])
check("link_rx with no name", post(gw, {'action': 'mute', 'source': 'link_rx:'})['error'] == 'missing endpoint name')
d = post(gw, {'action': 'unmute', 'source': 'link_hilltop'})
check("by source id", d == {'ok': True, 'source': 'link_hilltop', 'muted': False}
      and not gw.link_endpoints['Hilltop'].muted)
check("unknown source", post(gw, {'action': 'mute', 'source': 'nope'})['error'] == 'unknown source: nope')

print("\n3. jitter_prefill, volume")
gw = make_gw()
check("read", post(gw, {'action': 'jitter_prefill', 'endpoint': 'Hilltop'}) ==
      {'ok': True, 'endpoint': 'Hilltop', 'chunks': 4, 'ms': 200})
d = post(gw, {'action': 'jitter_prefill', 'endpoint': 'link_hilltop', 'chunks': 99})
check("set by source id, clamped, saved", d == {'ok': True, 'endpoint': 'Hilltop', 'chunks': 20, 'ms': 1000}
      and gw.link_endpoint_settings['Hilltop']['jitter_prefill'] == 20)
check("unknown endpoint", 'unknown link endpoint' in post(gw, {'action': 'jitter_prefill', 'endpoint': 'x'})['error'])
check("volume clamped", post(gw, {'action': 'volume', 'value': 9})['volume'] == 3.0 and gw.config.INPUT_VOLUME == 3.0)
check("volume read", post(gw, {'action': 'volume'}) == {'ok': True, 'volume': 3.0})

print("\n4. duck, boost")
gw = make_gw()
check("duck toggle", post(gw, {'action': 'duck', 'source': 'd75'}) == {'ok': True, 'source': 'd75', 'duck': True})
check("duck set", post(gw, {'action': 'duck', 'source': 'd75', 'state': False})['duck'] is False)
check("duck unsupported", 'duck not supported' in post(gw, {'action': 'duck', 'source': 'nodeck'})['error'])
d = post(gw, {'action': 'boost', 'source': 'd75', 'value': 900})
check("boost clamped to 500%", d == {'ok': True, 'source': 'd75', 'boost_pct': 500})
check("boost unsupported", 'boost not supported' in post(gw, {'action': 'boost', 'source': 'nodeck'})['error'])

print("\n5. flags")
gw = make_gw()
check("vad toggle", post(gw, {'action': 'flag', 'flag': 'vad'}) == {'ok': True, 'flag': 'vad', 'enabled': False})
check("agc set", post(gw, {'action': 'flag', 'flag': 'agc', 'state': True})['enabled'] is True and gw.config.ENABLE_AGC)
check("echo cancel toggle", post(gw, {'action': 'flag', 'flag': 'echo_cancel'})['enabled'] is True)
check("talkback toggle", post(gw, {'action': 'flag', 'flag': 'talkback'})['enabled'] is True and gw.tx_talkback)
check("rebroadcast retired", post(gw, {'action': 'flag', 'flag': 'rebroadcast'})['ok'] is False)
check("unknown flag", post(gw, {'action': 'flag', 'flag': 'x'})['error'] == 'unknown flag: x')

print("\n6. processing, unknown action, bad body")
gw = make_gw()
d = post(gw, {'action': 'processing', 'source': 'd75', 'filter': 'hpf', 'state': True})
check("toggles and reads back", d == {'ok': True, 'source': 'd75', 'active': ['gate']}
      and gw._toggles == [('d75', 'hpf', True)])
check("kv4p has no processor here", post(gw, {'action': 'processing', 'source': 'kv4p', 'filter': 'lpf'})['active'] == [])
check("bad source", 'source must be one of' in post(gw, {'action': 'processing', 'source': 'x', 'filter': 'hpf'})['error'])
check("bad filter", 'filter must be one of' in post(gw, {'action': 'processing', 'source': 'radio', 'filter': 'x'})['error'])
check("unknown action", post(gw, {'action': 'x'})['error'] == 'unknown action: x')
h = Handler({})
h.rfile = io.BytesIO(b'not json')
h.headers = {'Content-Length': '8'}
wra.handle_mixer(h, types.SimpleNamespace(gateway=gw))
check("bad body is an error reply", json.loads(h.wfile.getvalue())['ok'] is False)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
