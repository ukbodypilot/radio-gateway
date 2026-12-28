#!/usr/bin/env python3
"""Mumble VAD: one gate per bus, and the release tail survives a second dip.

Before (tester, 28 Dec 2026): the gate for buses other than the primary
listen bus was one envelope in BusManager, shared by every such bus, so
one bus's audio held another's gate open (or shut). The envelope follower
was also written twice (gateway check_vad and BusManager._mumble_sink_vad),
and both kept the time of the FIRST dip below threshold: after a pause and
more speech, the next dip closed the gate at once instead of after
VAD_RELEASE, clipping the end of the over.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
import numpy as np  # noqa: E402
from audio_util import VadGate  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


CFG = types.SimpleNamespace(ENABLE_VAD=True, AUDIO_RATE=48000, AUDIO_CHUNK_SIZE=2400,
                            VAD_ATTACK=0.02, VAD_RELEASE=0.5, VAD_THRESHOLD=-40.0,
                            VAD_MIN_DURATION=0.25)
LOUD = (np.sin(np.arange(2400) / 5.0) * 12000).astype(np.int16).tobytes()
QUIET = np.zeros(2400, dtype=np.int16).tobytes()


def feed(gate, pcm, t):
    return gate.update(pcm, CFG, now=t)


print("\n1. one gate")
g = VadGate()
check("silence stays shut", not feed(g, QUIET, 0.0))
check("speech opens it", feed(g, LOUD, 0.05))
check("disabled VAD always passes", VadGate().update(QUIET, types.SimpleNamespace(ENABLE_VAD=False)))
check("empty chunk is shut", not VadGate().update(b'', CFG))

print("\n2. the release tail after a second dip")
g = VadGate()
t = 0.0
for _ in range(20):                 # 1 s of speech
    feed(g, LOUD, t)
    t += 0.05
for _ in range(10):                 # 0.5 s dip: envelope falls, tail starts
    feed(g, QUIET, t)
    t += 0.05
for _ in range(20):                 # speech again
    feed(g, LOUD, t)
    t += 0.05
first_quiet = None
while t < 10:                       # final dip: gate must hold ~VAD_RELEASE after
    if not feed(g, QUIET, t):       # the envelope drops below threshold
        break
    if g.envelope <= CFG.VAD_THRESHOLD and first_quiet is None:
        first_quiet = t
    t += 0.05
held = t - (first_quiet if first_quiet is not None else t)
check("second dip still gets the full release tail", held >= CFG.VAD_RELEASE - 0.06,
      f"held {held:.2f}s")

print("\n3. BusManager: each bus feeding Mumble has its own gate")
import bus_manager  # noqa: E402

bm = object.__new__(bus_manager.BusManager)
bm.config = CFG
bm._mumble_vad_gates = {}
for i in range(10):
    bm._mumble_sink_vad('radio_a', LOUD)
check("a loud bus is open", bm._mumble_sink_vad('radio_a', LOUD))
check("a quiet bus is shut despite the loud one", not bm._mumble_sink_vad('radio_b', QUIET))
check("two gates", set(bm._mumble_vad_gates) == {'radio_a', 'radio_b'}
      and bm._mumble_vad_gates['radio_a'] is not bm._mumble_vad_gates['radio_b'])

print("\n4. the listen bus keeps the gateway's gate and its published state")
from core.audio_proc import _AudioProcMixin  # noqa: E402

gw = object.__new__(type('G', (_AudioProcMixin,), {}))
gw.config = CFG
gw._listen_vad_gate = VadGate()
gw.vad_active = False
gw.vad_envelope = -90.0
check("check_vad opens on speech", gw.check_vad(LOUD) and gw.vad_active)
check("vad_envelope is published", gw.vad_envelope > CFG.VAD_THRESHOLD, gw.vad_envelope)
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'bus_manager.py'), encoding='utf-8').read()
check("no second envelope follower in BusManager", 'attack_coef' not in src)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
