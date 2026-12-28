"""The KV4P endpoint's own high-pass filter works (2026-12-28).

Its stand-in config had no AUDIO_RATE, so the filter raised on every chunk and
passed the audio through; the exception was swallowed until errors got logged.
"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'tests'), ROOT, os.path.join(ROOT, 'tools')]
import _hwstubs  # noqa: E402,F401
import numpy as np  # noqa: E402
import kv4p_link_plugin as mod  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail and not ok else ''))


p = mod.KV4PPlugin()
p._setup_codec = lambda: False      # stop setup() before it opens a radio
p.setup({'port': '/dev/null'})


def level_after(freq):
    """How much of a tone is left after the plugin's own processor (1.0 = all)."""
    t = np.arange(48000) / 48000.0
    x = (np.sin(2 * np.pi * freq * t) * 10000).astype(np.int16)
    out = b''.join(p._processor.process(x[i:i + 2400].tobytes()) for i in range(0, 48000, 2400))
    y = np.frombuffer(out, dtype=np.int16).astype(float)[4800:]
    return float(np.sqrt(np.mean(y ** 2)) / (10000 / np.sqrt(2)))


hum, voice = level_after(60), level_after(1500)
check('60 Hz hum is cut by the 300 Hz high-pass', hum < 0.3, f'{hum:.2f}')
check('1500 Hz voice passes', voice > 0.9, f'{voice:.2f}')
print('ALL PASS' if not failed else f'{failed} FAILED')
sys.exit(1 if failed else 0)
