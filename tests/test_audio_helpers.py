#!/usr/bin/env python3
"""Shared audio helpers (2026-12 review, "duplicated audio helpers").

Before:
  * meter fall-off `max(0, int(level * 0.7))` was hand-copied in ~25 places;
  * source boosts (EchoLink, BGM, Net Player, speaker, CW ...) hard-clipped
    with np.clip while sink gain soft-clipped with tanh, so pushing a source
    past 100% sounded harsher than pushing a sink;
  * TTS synthesis was written twice (text_commands.speak_text and
    announcer.synthesize), Kokoro language map included.
"""

import os
import re
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import _hwstubs  # noqa: E402,F401
import numpy as np  # noqa: E402
import audio_util  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


print("\n1. decay_level")
for lv in (0, 1, 37, 99, 100):
    for f in (0.5, 0.7, 0.8, 0.9):
        if audio_util.decay_level(lv, f) != max(0, int(lv * f)):
            check(f"decay_level({lv}, {f})", False)
check("same numbers as the hand-rolled formula", True)

# No gateway-side copy left. tools/ (endpoint code on the Pis and the MX)
# can't import a new helper from a possibly older audio_util, so it's exempt.
_SKIP = {'.git', 'tests', 'tools', 'ftm150-re', 'windows_client', 'bak', '.claude'}
_PAT = re.compile(r"level\w*\s*=\s*(max\(0,\s*)?int\([^)]*\*\s*0\.\d+\)")
left = []
for root, dirs, files in os.walk(REPO):
    dirs[:] = [d for d in dirs if d not in _SKIP]
    for fn in files:
        if fn.endswith('.py') and fn != 'audio_util.py':
            path = os.path.join(root, fn)
            for i, line in enumerate(open(path, encoding='utf-8', errors='ignore'), 1):
                if _PAT.search(line):
                    left.append(f"{os.path.relpath(path, REPO)}:{i}")
check("no hand-rolled meter decay outside tools/", not left, left[:5])

print("\n2. apply_gain: one clipping shape for sources and sinks")
loud = (np.sin(np.linspace(0, 20, 4800)) * 30000).astype(np.int16)
hard = np.clip(loud.astype(np.float32) * 2.0, -32768, 32767).astype(np.int16)
soft = audio_util.apply_gain(loud.astype(np.float32), 2.0)
check("float input comes back int16", soft.dtype == np.int16, soft.dtype)
check("2x boost rounds off instead of flat-topping",
      np.sum(np.abs(hard) >= 32767) > 100 and np.sum(np.abs(soft) >= 32767) < 10)
ramped = loud.astype(np.float32) * 0.5
out = audio_util.apply_gain(ramped, 1.0)
check("gain 1.0 on a float array (BGM fade ramp) still returns int16",
      out.dtype == np.int16 and np.array_equal(out, ramped.astype(np.int16)))
b = loud.tobytes()
check("gain 1.0 on bytes is a no-op", audio_util.apply_gain(b, 1.0) is b)
quiet = audio_util.apply_gain(loud, 0.5)
check("below unity stays linear", np.array_equal(quiet, (loud.astype(np.float32) * 0.5).astype(np.int16)))

print("\n3. one TTS renderer for speak_text and the announcer")
import text_commands  # noqa: E402
import announcer  # noqa: E402

calls = []


class FakeKokoro:
    def create(self, text, voice, speed, lang):
        calls.append(('kokoro', voice, lang))
        return np.zeros(2400, dtype=np.float32), 24000


cfg = types.SimpleNamespace(KOKORO_DEFAULT_VOICE='bf_emma', VERBOSE_LOGGING=False,
                            TTS_DEFAULT_VOICE=1, TTS_TARGET_RMS_DB=-20)
decoded = []
ps = types.SimpleNamespace(_decode_file=lambda path, target_rms_db: decoded.append(path) or b'\x01\x00' * 10)
gw = types.SimpleNamespace(config=cfg, _tts_lock=None, _tts_backend='kokoro', tts_engine=FakeKokoro(),
                           playback_source=ps, EDGE_TTS_VOICES={1: ('en-US-Andrew', 'Andrew')},
                           TTS_VOICES={1: ('en', 'com', 'US')})
path, err = text_commands.render_tts_file(gw, 'hello', 'jf_alpha', 'kokoro', gw.tts_engine)
check("Kokoro renders a file with the voice's language",
      path and os.path.exists(path) and calls[-1] == ('kokoro', 'jf_alpha', 'ja'), (path, err, calls))
os.unlink(path)
path, err = text_commands.render_tts_file(gw, 'hello', '', 'kokoro', gw.tts_engine)
check("blank voice means the default", calls[-1] == ('kokoro', 'bf_emma', 'en-gb'), calls[-1])
os.unlink(path)
pcm, err = announcer.synthesize(gw, 'net in five minutes', voice='af_heart')
check("announcer goes through the same renderer", calls[-1] == ('kokoro', 'af_heart', 'en-us') and pcm, err)
check("announcer's temp file is removed", decoded and not os.path.exists(decoded[-1]))


class BadGtts:
    def __init__(self, *a, **k):
        raise OSError('network down')


path, err = text_commands.render_tts_file(gw, 'hi', 1, 'gtts', BadGtts)
check("a failing backend returns an error, leaves no file", path is None and 'network down' in err, err)
src = open(os.path.join(REPO, 'announcer.py'), encoding='utf-8').read()
check("announcer has no backend code of its own", 'engine.create(' not in src and 'Communicate(' not in src)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
