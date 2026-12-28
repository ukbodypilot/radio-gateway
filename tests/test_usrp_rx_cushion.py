"""AllStar receive: 20 ms frames into 50 ms bus ticks leave no hole in an over."""
import collections
import os
import sys
import types

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _hwstubs  # noqa: E402,F401
import plugins.usrp as usrp  # noqa: E402

now = [0.0]
usrp.time = types.SimpleNamespace(monotonic=lambda: now[0])


def run(frames, phase, jitter):
    """(holes, chunks heard) for one over; every tick is up to `jitter` s late, the first one most."""
    p = usrp.UsrpPlugin.__new__(usrp.UsrpPlugin)
    p.enabled, p.muted, p.pcm_tap, p.audio_level = True, False, False, 0
    p._rx48k = np.zeros(0, np.int16)
    p._rx_queue = collections.deque(maxlen=usrp.RX_QUEUE_MAX)
    p._rx_queue_primed = True
    p._rx_rs = usrp.StreamResampler(usrp.RATE_RATIO, 1)
    p._last_rx_mono = 0.0
    got, i = [], 0
    for k in range(int(frames * 0.02 / 0.05) + 12):
        now[0] = phase + k * 0.05 + jitter * (4 - k * 7 % 5) / 4
        while i < frames and i * 0.02 <= now[0]:
            p._feed_rx(np.full(160, 1000, np.int16))
            p._last_rx_mono = i * 0.02
            i += 1
        got.append(p.get_audio()[0] is not None)
    on = [k for k, g in enumerate(got) if g]
    return (on[-1] - on[0] + 1 - len(on) if on else 0), len(on)


bad = 0
for name, frames, want in (('5 s over', 250, 100), ('0.1 s over', 5, 2), ('0.06 s over', 3, 1)):
    r = [run(frames, ph / 1000, 0.008) for ph in range(0, 50, 2)]
    ok = all(h == 0 and n == want for h, n in r)
    print(('PASS ' if ok else 'FAIL ') + f'{name}: no holes and all played, at every tick phase', '' if ok else r)
    bad += not ok
sys.exit(1 if bad else 0)
