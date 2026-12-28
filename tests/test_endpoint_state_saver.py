"""KV4P settings are saved on change only, and never on the link reader thread (it also takes in the audio)."""
import json
import os
import sys
import tempfile
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _hwstubs  # noqa: E402,F401
import endpoints_state as es  # noqa: E402
import gateway_setup  # noqa: E402

FAIL = []


def check(name, ok, detail=''):
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ''))
    if not ok:
        FAIL.append(name)


def wait(cond, secs=5.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


tmp = tempfile.mkdtemp()
path = os.path.join(tmp, 'state.json')
real_save = es.save_state
writes = []          # thread that did each write
gate = threading.Event()
gate.set()
fail_next = [0]


def spy_save(state, p=path):
    writes.append(threading.current_thread())
    gate.wait(10)
    if fail_next[0]:
        fail_next[0] -= 1
        return False
    return real_save(state, p)


es.save_state = spy_save
es.StateSaver.RETRY_S = 0.05
es.StateSaver.__init__.__defaults__ = (path,)   # the gateway's own callbacks, on a scratch file

from core.link_state import LinkState  # noqa: E402
_ls0 = LinkState()
gw = types.SimpleNamespace(link=_ls0, _link_last_status=_ls0.last_status, _link_ptt_active=_ls0.ptt_active)
on_status = gateway_setup._make_link_callbacks(gw)[3]
status = {'frequency': '146.520000', 'tx_frequency': 0, 'squelch': 4, 'ctcss_tx': 0,
          'high_power': True, 'audio_boost': 1.0, 'smeter': 3}


def disk():
    return es.load_state(path).get('kv4p-v', {})


print("1. a new endpoint is saved")
on_status('kv4p-v', dict(status))
check("settings reach the file", wait(lambda: disk().get('frequency') == 146.52), str(disk()))
check("the S-meter is not saved", 'smeter' not in disk())

print("2. unchanged statuses write nothing")
n = len(writes)
for i in range(200):
    on_status('kv4p-v', dict(status, smeter=i % 9))
time.sleep(0.2)
check("200 statuses, 0 writes", len(writes) == n, f"{len(writes) - n} writes")

print("3. a change is saved, and a stuck disk does not hold up the caller")
gate.clear()
t0 = time.monotonic()
on_status('kv4p-v', dict(status, squelch=2))
wait(lambda: len(writes) > n)
on_status('kv4p-v', dict(status, squelch=3))     # changes again while the write hangs
took = time.monotonic() - t0
check("the reader thread returns at once", took < 1.0, f"{took:.2f} s")
gate.set()
check("the latest value ends up on disk", wait(lambda: disk().get('squelch') == 3), str(disk()))
check("other settings are kept", disk().get('frequency') == 146.52)
check("no write on the calling thread", threading.current_thread() not in writes)

print("4. a failed write is tried again")
fail_next[0] = 2
on_status('kv4p-v', dict(status, squelch=5))
check("saved after two failures", wait(lambda: disk().get('squelch') == 5), str(disk()))

print("5. after a restart, the same settings are not written again")
n = len(writes)
saver = es.StateSaver(path)
saver.note('kv4p-v', es.extract_state_from_status(dict(status, squelch=5)))
time.sleep(0.2)
check("already on disk: 0 writes", len(writes) == n)
with open(path) as f:
    other = json.load(f)
other['kv4p-u'] = {'frequency': 446.0}
real_save(other, path)
saver.note('kv4p-v', {'squelch': 1})
wait(lambda: disk().get('squelch') == 1)
check("another endpoint's settings survive", es.load_state(path).get('kv4p-u') == {'frequency': 446.0})

print("6. a KV4P that reconnects before its restore keeps its settings")
gateway_setup._RESTORE_SETTLE_S = 0.3
mine = {'frequency': 146.52, 'tx_frequency': 146.52, 'squelch': 4, 'ctcss_tx': 13, 'ctcss_rx': 13,
        'bandwidth': 1, 'high_power': True, 'audio_boost': 500}
defaults = dict(mine, ctcss_tx=0, ctcss_rx=0, audio_boost=100)
real_save({'kv4p-v': dict(mine)}, path)
es.get_endpoint.__defaults__ = (path,)
sent = []


class FakeSource:
    def __init__(self, *a, **k):
        pass

    def setup_audio(self):
        pass


import audio_sources  # noqa: E402
audio_sources.LinkAudioSource = FakeSource
_ls = LinkState()
_ls.server = types.SimpleNamespace(send_command_to=lambda name, c: sent.append(c))
gw = types.SimpleNamespace(
    config=None, link=_ls, _link_last_status=_ls.last_status, _link_ptt_active=_ls.ptt_active,
    _link_tx_levels=_ls.tx_levels, link_endpoints=_ls.endpoints,
    link_displays=_ls.displays, link_endpoint_settings=_ls.settings, _stream_trace=None, bus_manager=None,
    packet_plugin=None, link_server=_ls.server)
on_register, on_disconnect, _, on_status = gateway_setup._make_link_callbacks(gw)
info = {'name': 'kv4p-v', 'plugin': 'kv4p', 'capabilities': {'audio_rx': True}}
on_register(info)
on_status('kv4p-v', dict(defaults))
time.sleep(0.2)
on_disconnect('kv4p-v')
on_register(info)
on_status('kv4p-v', dict(defaults))
check("the restore goes out", wait(lambda: any(c['cmd'] == 'boost' for c in sent)), str(sent))
tones = [c for c in sent if c['cmd'] == 'ctcss']
check("once, with the saved tones", len(tones) == 1 and tones[0]['tx'] == 13 and tones[0]['rx'] == 13, str(tones))
check("the defaults were not saved", disk().get('ctcss_tx') == 13 and disk().get('audio_boost') == 500, str(disk()))
check("changes are saved again afterwards", wait(
    lambda: on_status('kv4p-v', dict(mine, ctcss_tx=5)) or disk().get('ctcss_tx') == 5), str(disk()))

print(f"\n{'ALL PASS' if not FAIL else 'FAILURES: ' + ', '.join(FAIL)}")
sys.exit(1 if FAIL else 0)
