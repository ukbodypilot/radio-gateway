#!/usr/bin/env python3
"""Endpoint-side audio: the D75 TX decimator filters before it drops samples,
and the IC-7100 gain soft-clips like every other endpoint.

- D75: 48 kHz -> 8 kHz used to keep every sixth sample, so anything above
  4 kHz (TTS, soundboard) aliased into the Bluetooth SCO band.
- IC-7100: _apply_volume was a hard-clipping Python loop; above 0 dB TX gain
  it flat-topped HF audio. It now uses gateway_link.pcm_apply_gain.
"""
import os
import random
import sys

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.dirname(_here)
sys.path.insert(0, _root)
sys.path.insert(0, os.path.join(_root, 'tools'))
sys.path.insert(0, _here)
import _hwstubs  # noqa: E402,F401
import numpy as np  # noqa: E402
import d75_link_plugin as d75  # noqa: E402
import ic7100_link_plugin as ic  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


def tone(f, n=48000, amp=10000):
    t = np.arange(n) / 48000
    return (amp * np.sin(2 * np.pi * f * t)).astype('<i2')


def through(dec, x, chunk=960):
    return np.frombuffer(b''.join(dec.process_pcm(x[i:i + chunk].tobytes())
                                  for i in range(0, len(x), chunk)), '<i2').astype(float)


def gain_db(y, amp=10000):
    r = np.sqrt(np.mean(y[2000:] ** 2)) / (amp / np.sqrt(2))
    return 20 * np.log10(max(r, 1e-9))


print("1. D75 TX decimator")
for f in (300, 1000, 2500):
    check(f"{f} Hz passes flat", abs(gain_db(through(d75._Decimator(), tone(f)))) < 0.2)
check("3 kHz within 0.5 dB", gain_db(through(d75._Decimator(), tone(3000))) > -0.5)
for f in (4500, 6000, 10000):
    g = gain_db(through(d75._Decimator(), tone(f)))
    check(f"{f} Hz does not alias into the band", g < -50, f'{g:.1f} dB')
dec, x, n, i = d75._Decimator(), tone(1000), 0, 0
random.seed(1)
while i < len(x):
    k = random.randint(1, 700)
    n += len(dec.process_pcm(x[i:i + k].tobytes())) // 2
    i += k
check("odd chunk sizes give exactly one output per six inputs", n == 8000, n)
check("the plugin uses it", d75.D75Plugin()._tx_decim is not None)

print("\n2. IC-7100 gain")
pk = np.array([20000, -20000] * 100, dtype='<i2').tobytes()
out = np.frombuffer(ic._apply_volume(pk, 2.0), '<i2')
check("above unity soft-clips (no flat top at 32767)", int(np.abs(out).max()) < 32767, int(np.abs(out).max()))
check("below unity is a plain multiply",
      np.array_equal(np.frombuffer(ic._apply_volume(pk, 0.5), '<i2'),
                     (np.frombuffer(pk, '<i2') * 0.5).astype('<i2')))
check("shares gateway_link's helper", ic._pcm_apply_gain is not None)

print("\nALL PASS" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
