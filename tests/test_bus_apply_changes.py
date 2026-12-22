#!/usr/bin/env python3
"""A routing change rebuilds the busses it touches and no others."""
import sys
import threading
import time

from _standin import bus, standin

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


gw, web = standin([
    bus('sdr1', ['sdr1'], loop=True),
    bus('announcer', ['announcer'], ['usrp_tx']),
    bus('spare', ['webmic']),
])
bm = gw.bus_manager
tick, before = bm._thread, dict(bm._busses)
one, two = gw._external_plugins['usrp'], gw._external_plugins['usrp2']
gw.sdr_plugin._tuner1.on = gw.announcer_source.on = True
check('running', settle(lambda: gw.loop_recorder.fed.get('sdr1') and one.ptt_active))

fed, n0 = gw.loop_recorder.fed, bm._bm_tick_count
f0 = fed['sdr1']
r = web._handle_routing_cmd({'cmd': 'connect', 'bus': 'spare', 'sink': 'usrp2_tx'})
check('connect goes live by itself', r == {'ok': True}, r)
time.sleep(0.5)
check('the same tick thread is running', bm._thread is tick and tick.is_alive())
check('untouched busses are the same objects', all(bm._busses[i] is before[i] for i in ('sdr1', 'announcer')))
check('the changed one is new', bm._busses['spare'] is not before['spare'])
check('a recording lost nothing', abs((fed['sdr1'] - f0) - (bm._bm_tick_count - n0)) <= 1, (fed['sdr1'] - f0, bm._bm_tick_count - n0))
check('the transmission went on', one.keyings == [True], one.keyings)

web._handle_routing_cmd({'cmd': 'disconnect', 'bus': 'announcer', 'sink': 'usrp_tx'})
check('taking its radio away unkeys it', not one.ptt_active and one.keyings == [True, False], one.keyings)
gw.web_mic_source.on = True
check('the new wire works', settle(lambda: two.ptt_active and two.sent))
web._handle_routing_cmd({'cmd': 'delete_bus', 'id': 'spare'})
check('deleting a bus stops it at once', 'spare' not in bm._busses and not two.ptt_active)
sent = two.sent
time.sleep(0.3)
check('and it stays stopped', two.sent == sent)
check('order follows the file', list(bm._busses) == ['sdr1', 'announcer'])

# A source and a bus may share an id: only the bus's own wires go with it.
web._handle_routing_cmd({'cmd': 'add_bus', 'name': 'mix', 'type': 'solo'})
web._handle_routing_cmd({'cmd': 'disconnect', 'source': 'sdr1', 'bus': 'sdr1'})
web._handle_routing_cmd({'cmd': 'connect', 'source': 'sdr1', 'bus': 'mix'})
web._handle_routing_cmd({'cmd': 'delete_bus', 'id': 'sdr1'})
check('deleting bus sdr1 keeps source sdr1 wired to another bus',
      {'type': 'source-bus', 'from': 'sdr1', 'to': 'mix'} in web._load_routing_config()[1])

# ── saving the whole graph ─────────────────────────────────────────────────
def save(wires, base):
    ups = {}
    for c in wires:
        src = c['type'] == 'source-bus'
        ups.setdefault(c['to'] if src else c['from'], {'sources': [], 'sinks': []})[
            'sources' if src else 'sinks'].append(c['from'] if src else c['to'])
    return web._handle_routing_cmd({'cmd': 'save_all', 'connections': wires, 'bus_updates': ups, 'base': base})


def wires_now():
    return web._load_routing_config()[1]


old = wires_now()
extra = {'type': 'source-bus', 'from': 'playback', 'to': 'mix'}
web._handle_routing_cmd({'cmd': 'connect', 'source': 'netplayer', 'bus': 'mix'})
now = wires_now()
r = save(old + [extra], old)
check('a page older than the last change may not save', not r['ok'] and r.get('stale') and wires_now() == now, r)
r = save(now + [extra], None)
check('nor one that does not say what it started from', r.get('stale') and wires_now() == now, r)
r = save(now + [{'type': 'source-bus', 'from': 'playback', 'to': 'gone'}], now)
check('nor one with wires to a deleted bus', r.get('stale') and wires_now() == now, r)
r = save(now + [extra], now[::-1] + [{'type': 'bus-sink', 'from': 'mix', 'to': 'nul'}])
check('an up-to-date page saves; order and retired sinks do not matter',
      r == {'ok': True} and wires_now() == now + [extra], r)
web._handle_routing_cmd({'cmd': 'toggle_proc', 'bus': 'mix', 'filter': 'agc'})
r = save(now, now + [extra])
check('changes that are not wires do not block a save, and are kept',
      r['ok'] and next(b for b in web._load_routing_config()[0] if b['id'] == 'mix')['processing']['agc'], r)

# ── the primary listen bus still takes the full reload ─────────────────────
n = bm.reloads
web._handle_routing_cmd({'cmd': 'add_bus', 'name': 'main', 'type': 'listen'})
web._handle_routing_cmd({'cmd': 'connect', 'source': 'aioc', 'bus': 'main'})
check('a listen bus change reloads everything', bm.reloads > n and bm.listen_bus is bm._busses['main'])

# ── many threads at once ───────────────────────────────────────────────────
def hammer(i):
    for _ in range(5):
        for cmd in ('connect', 'disconnect'):
            web._handle_routing_cmd({'cmd': cmd, 'source': 'netplayer', 'bus': f'b{i}'})


for i in range(4):
    web._handle_routing_cmd({'cmd': 'add_bus', 'name': f'b{i}', 'type': 'solo'})
threads = [threading.Thread(target=hammer, args=(i,)) for i in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()
c0 = bm._bm_tick_count
time.sleep(0.3)
check('still ticking after a burst of changes', bm._bm_tick_count > c0)
check('one tick thread', sum(t.name == 'BusManager' for t in threading.enumerate()) == 1)
check('no change was lost', len(web._load_routing_config()[0]) == 7, [b['id'] for b in web._load_routing_config()[0]])
bm.stop()
print(f'FAILED: {FAILS}' if FAILS else 'ALL PASS')
sys.exit(1 if FAILS else 0)
