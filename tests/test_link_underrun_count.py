#!/usr/bin/env python3
"""rg_link_audio_underruns_total counts dropouts, not the end of a transmission.

A link endpoint stops sending when its squelch closes. The gateway used to
count every empty 50 ms read for the 2 s before it un-primed, ~40 per squelch
closing. A gap counts only once audio resumes within those 2 s.
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _hwstubs  # noqa: E402,F401
from _cfg import stub_config  # noqa: E402
import sources.network as net  # noqa: E402

FAILS = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)


# Fake clock (one tick = 50 ms) and fake counter: no sleeping, and it runs
# where prometheus_client is not installed.
now = [1000.0]
net.time = types.SimpleNamespace(monotonic=lambda: now[0])
counted = {}


class _Counter:
    def labels(self, endpoint):
        self._ep = endpoint
        return self

    def inc(self, n=1):
        counted[self._ep] = counted.get(self._ep, 0) + n


sys.modules['metrics'] = types.SimpleNamespace(link_audio_underruns_total=_Counter())

CHUNK = b'\x10\x00' * 2400
cfg = stub_config(AUDIO_CHUNK_SIZE=2400, AUDIO_CHANNELS=1, LINK_JITTER_PREFILL=4)


def source():
    counted.clear()
    src = net.LinkAudioSource(cfg, None, 'ep')
    src.server_connected = True
    return src


def tick(src, n=1):
    """n bus ticks; returns how many gave audio."""
    got = 0
    for _ in range(n):
        now[0] += 0.05
        got += src.get_audio(2400)[0] is not None
    return got


def talk(src, chunks=4):
    for _ in range(chunks):
        src.push_audio(CHUNK)
    return tick(src, chunks)


def total():
    return counted.get('ep', 0)


src = source()
check("audio flows", talk(src) == 4)
check("flowing audio counts nothing", total() == 0)
tick(src, 60)
check("squelch closing counts nothing", total() == 0)
check("un-primed after 2 s of quiet", src._jitter_primed is False)
check("next transmission plays", talk(src) == 4)
check("next transmission counts nothing", total() == 0)

src = source()
talk(src)
tick(src, 5)
check("gap not counted while still open", total() == 0)
src.push_audio(CHUNK)
check("audio resumes without re-priming", tick(src) == 1)
check("dropout counts each lost tick", total() == 5)
tick(src, 3)
src.push_audio(CHUNK)
tick(src)
check("second dropout adds only its own ticks", total() == 8)

src = source()
talk(src)
tick(src, 5)
src.server_connected = False
tick(src)
src.server_connected = True
talk(src)
check("gap ended by a disconnect is not counted", total() == 0)

src = source()
talk(src)
tick(src, 5)
src.muted = True
tick(src)
src.muted = False
src.push_audio(CHUNK)
tick(src)
check("gap ended by a mute is not counted", total() == 0)

src = source()
talk(src)
tick(src, 5)
src.flush_buffers()
talk(src)
check("gap ended by a flush is not counted", total() == 0)

print("FAILED: %s" % FAILS if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
