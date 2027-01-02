#!/usr/bin/env python3
"""gateway_link.StreamResampler: the one chunked resampler.

Used by the transcriber (48 -> 16 kHz), the AllStar link (8 <-> 48 kHz) and
the D75 endpoint (8 <-> 48 kHz).
1. Its default filter is resample_poly's (scipy firwin, Kaiser 5).
2. Output does not depend on how the stream is chunked, and equals causal
   filtering of the whole stream.
3. Passband flat, images and aliases suppressed; the D75's RX upsampling
   now removes the images linear interpolation left.
4. The users get the right number of samples.
"""
import os
import random
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, HERE)
import _hwstubs  # noqa: E402,F401
from gateway_link import StreamResampler  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def tone(f, rate, secs=1.0, amp=10000.0):
    return (amp * np.sin(2 * np.pi * f * np.arange(int(rate * secs)) / rate)).astype(np.float32)


def level_at(y, f, rate):
    """dB of the component at f relative to a 10000-amplitude sine."""
    y = y[len(y) // 4:]
    t = np.arange(len(y)) / rate
    c = 2 * np.abs(np.mean(y * np.exp(-2j * np.pi * f * t)))
    return 20 * np.log10(max(c / 10000.0, 1e-9))


print("1. the default filter")
try:
    from scipy.signal import firwin
    for up, down in ((1, 3), (6, 1), (1, 6)):
        m = max(up, down)
        ref = firwin(2 * 10 * m + 1, 1.0 / m, window=('kaiser', 5.0))
        check(f'{up}/{down}: same taps as resample_poly', np.allclose(StreamResampler.design(up, down), ref, atol=1e-6))
except ImportError:
    print('  (scipy not installed: skipped)')

print("\n2. chunking does not matter")
random.seed(2)
for up, down in ((1, 3), (6, 1), (1, 6)):
    x = np.random.RandomState(up * 10 + down).randn(24000).astype(np.float32) * 3000
    whole = StreamResampler(up, down).process(x)
    r, parts, i = StreamResampler(up, down), [], 0
    while i < len(x):
        k = random.randint(1, 900)
        parts.append(r.process(x[i:i + k]))
        i += k
    parts = np.concatenate(parts)
    check(f'{up}/{down}: odd chunks give the same output', len(parts) == len(whole) and np.allclose(parts, whole, atol=0.05))
    check(f'{up}/{down}: exact length', len(whole) == len(x) * up // down)
    h = StreamResampler.design(up, down) * up
    z = np.zeros(len(x) * up, dtype=np.float32)
    z[::up] = x
    ref = np.convolve(z, h)[:len(z)][::down]
    check(f'{up}/{down}: equals filtering the whole stream', np.allclose(whole, ref, atol=0.05))
r = StreamResampler(1, 6)
r.process(tone(1000, 48000, 0.1))
r.reset()
check('reset() forgets the last stream', np.abs(r.process(np.zeros(600, np.float32))).max() == 0)

print("\n3. frequency response")
up6 = StreamResampler(6, 1)
y = up6.process(tone(1000, 8000))
check('8->48 kHz: 1 kHz passes flat', abs(level_at(y, 1000, 48000)) < 0.2, f'{level_at(y, 1000, 48000):.2f} dB')
check('8->48 kHz: the image at 7 kHz is gone', level_at(y, 7000, 48000) < -40, f'{level_at(y, 7000, 48000):.1f} dB')
dn6 = StreamResampler(1, 6)
y = dn6.process(tone(1000, 48000))
check('48->8 kHz: 1 kHz passes flat', abs(level_at(y, 1000, 8000)) < 0.2)
y = StreamResampler(1, 6).process(tone(6500, 48000))
check('48->8 kHz: 6.5 kHz does not alias to 1.5 kHz', level_at(y, 1500, 8000) < -40, f'{level_at(y, 1500, 8000):.1f} dB')

print("\n4. the users")
import d75_link_plugin as d75  # noqa: E402
x8 = tone(1000, 8000).astype('<i2').tobytes()
new = np.frombuffer(d75._Upsampler().process_pcm(x8), '<i2').astype(np.float32)
old = np.frombuffer(d75._upsample_np(x8)[0], '<i2').astype(np.float32)
check('D75 RX: 48 kHz out, six per input', len(new) == len(x8) // 2 * 6)
check('D75 RX: the 7 kHz image is far below linear interpolation',
      level_at(new, 7000, 48000) < level_at(old, 7000, 48000) - 20,
      f'{level_at(new, 7000, 48000):.1f} vs {level_at(old, 7000, 48000):.1f} dB')
import transcriber  # noqa: E402
dec = transcriber._StreamDecimator()
check('transcriber: 48 -> 16 kHz', len(dec.process(np.zeros(4800, np.float32))) == 1600)
from plugins.usrp import UsrpPlugin, BUS_CHUNK_SAMPLES  # noqa: E402
p = object.__new__(UsrpPlugin)
p._rx_rs, p._tx_rs = StreamResampler(6, 1), StreamResampler(1, 6)
import collections  # noqa: E402
import threading  # noqa: E402
p._rx48k, p._rx_queue, p._tap_queue = np.zeros(0, np.int16), collections.deque(maxlen=50), collections.deque(maxlen=50)
p.pcm_tap, p.audio_level = False, 0
for _ in range(15):          # 15 x 20 ms frames = 300 ms = 6 bus chunks
    p._feed_rx(np.zeros(160, dtype='<i2'))
check('AllStar RX: 15 frames make 6 bus chunks', len(p._rx_queue) == 6 and len(p._rx48k) == 0,
      f'{len(p._rx_queue)} chunks, {len(p._rx48k)} left')
p.enabled, p.tx_muted, p.tx_audio_boost, p.tx_audio_level = True, False, 1.0, 0
p._tx8k, p._tx_lock = collections.deque(), threading.Lock()
p.put_audio(np.zeros(BUS_CHUNK_SAMPLES, dtype='<i2').tobytes())
check('AllStar TX: a 50 ms chunk gives 400 samples at 8 kHz', sum(a.size for a in p._tx8k) == 400)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
