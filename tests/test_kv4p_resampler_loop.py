"""KV4P plugin RX resampler loop settles (PI) instead of swinging the pitch.

Drives get_audio() in simulated time: each call the radio delivers 50 ms of
audio at its own clock (exact, or 13% fast as 1.x firmware's start value
assumes) and the bus takes one 50 ms chunk.
"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tools')]
import numpy as np
from kv4p_link_plugin import KV4PPlugin

failed = False
def check(name, ok, detail=''):
    global failed
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail else ''))
    failed |= not ok

def run(clock, start):
    pl = KV4PPlugin()
    pl._cfg_dict = {}
    pl._chunk_bytes = 2400 * 2
    pl._buf_max = pl._chunk_bytes * 6
    pl._chunk_queue = __import__('collections').deque(maxlen=10**6)
    pl.server_connected = True
    pl._resample_ratio = start
    acc = 0.0
    ratios = []
    for _ in range(400):                       # 20 s
        acc += 2400 * clock
        n = int(acc); acc -= n
        pl._chunk_queue.append(np.zeros(n, dtype=np.int16).tobytes())
        pl.get_audio()
        ratios.append(pl._resample_ratio)
    return np.array(ratios)

for clock, start in ((1.0, 1.0), (1.132, 1.132), (1.0, 1.132)):
    r = run(clock, start)
    tail = r[300:]                             # 15-20 s
    check(f'radio clock x{clock}, start {start}: settles to the clock',
          abs(tail.mean() - clock) < 0.01, f'mean {tail.mean():.4f}')
    check(f'radio clock x{clock}, start {start}: no pitch swing after 15 s',
          (tail.max() - tail.min()) / 2 < 0.01, f'swing +/-{(tail.max() - tail.min()) / 2:.4f}')

print('FAILED' if failed else 'OK'); sys.exit(1 if failed else 0)
