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

gw = types.SimpleNamespace(_link_last_status={}, _link_ptt_active={})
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

print(f"\n{'ALL PASS' if not FAIL else 'FAILURES: ' + ', '.join(FAIL)}")
sys.exit(1 if FAIL else 0)
