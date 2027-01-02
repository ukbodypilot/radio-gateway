"""A press or Stop during a clip's decode must cancel that clip.

2027-01-01: a soundboard press held a radio keyed for 22 s. Two presses a few
milliseconds apart queued both clips, and a Stop during the decode was ignored.
"""
import contextlib
import io
import os
import sys
import threading
import time
import types

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from _cfg import stub_config  # noqa: E402
from _tmpdirs import mkdtemp  # noqa: E402
import audio_sources  # noqa: E402
import text_commands  # noqa: E402

RATE = 48000
FAIL = []
d = mkdtemp('playback-cancel-')
PATHS = []
for n in ('a.wav', 'b.wav', 'loop.wav'):
    PATHS.append(os.path.join(d, n))
    open(PATHS[-1], 'wb').close()
A, B, LOOP = PATHS
TONE = (np.sin(np.arange(RATE) * 0.05) * 20000).astype(np.int16)


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' - ' + str(detail) if detail else ''}")
    if not cond:
        FAIL.append(name)


def make():
    """A real source whose decode blocks until the test releases it."""
    cfg = stub_config(
        PLAYBACK_SLOTS=2, PLAYBACK_DIRECTORY=d, ENABLE_SOUNDBOARD=False, PLAYBACK_VOLUME=1.0,
        PLAYBACK_ANNOUNCEMENT_INTERVAL=0, VERBOSE_LOGGING=False, AUDIO_RATE=RATE,
        AUDIO_CHANNELS=1, TTS_PTT_SETTLE_MS=0, PLAYBACK_PTT_SETTLE_MS=0,
        PTT_RELEASE_DELAY=0.5, SOUNDBOARD_CATEGORIES='', SOUNDBOARD_MAX_SECONDS=15)
    gw = types.SimpleNamespace(config=cfg, ptt_active=False, manual_ptt_mode=False, notes=[])
    gw.notify = gw.notes.append
    pb = gw.playback_source = audio_sources.FilePlaybackSource(cfg, gw)
    pb.entered, pb.release = threading.Event(), threading.Event()

    def decode(path, normalize=True, target_rms_db=None):
        pb.entered.set()
        pb.release.wait(5)
        return TONE.tobytes()
    pb._decode_file = decode
    return gw, pb


def press(gw, path):
    text_commands.trigger_playback(
        gw, lambda pb, gen: pb.queue_file(path, gen=gen), label=os.path.basename(path))


def settle():
    end = time.time() + 5
    while time.time() < end and any(t.name == 'Playback-Queue' for t in threading.enumerate()):
        time.sleep(0.005)


def names(pb):
    return [os.path.basename(p) for p, _ in pb.playlist]


print("1. second press while the first clip is decoding")
gw, pb = make()
press(gw, A)
pb.entered.wait(5)
press(gw, B)
pb.release.set()
settle()
check("only the second clip is queued", names(pb) == ['b.wav'], names(pb))
check("no failure notice for the cancelled one", gw.notes == [], gw.notes)

print("2. Stop while the clip is decoding")
gw, pb = make()
press(gw, A)
pb.entered.wait(5)
pb.stop_playback()
pb.release.set()
settle()
check("nothing is queued", names(pb) == [], names(pb))
check("no failure notice", gw.notes == [], gw.notes)

print("3. Stop during a direct queue_file (!play, TTS)")
gw, pb = make()
t = threading.Thread(target=pb.queue_file, args=(A,))
t.start()
pb.entered.wait(5)
pb.stop_playback()
pb.release.set()
t.join(5)
check("nothing is queued", names(pb) == [], names(pb))

print("4. a normal press plays once, unkeys, and is logged")
gw, pb = make()
pb.release.set()
log = io.StringIO()
with contextlib.redirect_stdout(log):
    press(gw, A)
    settle()
    keyed = sum(pb.get_audio(2400)[1] for _ in range(60))
check("keyed for the clip only", keyed == 20, f"{keyed} x 50 ms")
for want in ('Pressed: a.wav', 'Start: a.wav (1.0s)', 'Finished: a.wav'):
    check(f"log has '{want}'", want in log.getvalue())
pb.queue_file(A)
pb.get_audio(2400)
log = io.StringIO()
with contextlib.redirect_stdout(log):
    pb.stop_playback()
check("Stop logs the clip and position", 'Stop (stop): a.wav at 0.1 of 1.0s' in log.getvalue()
      or 'Stop (stop): a.wav at 0.0 of 1.0s' in log.getvalue(), log.getvalue().strip())

print("5. silent tails")
trim = pb._trim_silent_tail
tail = np.concatenate([TONE, np.zeros(3 * RATE, np.int16)])
out = np.frombuffer(trim(tail.tobytes()), np.int16)
check("3 s of silence goes, 150 ms stays", abs(len(out) / RATE - 1.15) < 0.01, len(out) / RATE)
check("the sound itself is untouched", np.array_equal(out[:RATE - 10], TONE[:RATE - 10]))
gap = np.concatenate([TONE, np.zeros(3 * RATE, np.int16), TONE])
check("a gap in the middle stays", trim(gap.tobytes()) == gap.tobytes())
check("all-silent and empty clips pass through",
      trim(bytes(200)) == bytes(200) and trim(b'') == b'')

print("6. a loop file that will not decode leaves loop mode off")
gw, pb = make()
pb._decode_file = lambda *a, **k: None
r = pb.toggle_test_loop('start')
check("reported as failed", not r['ok'] and not pb.loop_active, r)

print("7. a clip from idle waits for the radio to key up")
gw, pb = make()
pb.release.set()
pb.config.PLAYBACK_PTT_SETTLE_MS = 300
pb.config.TTS_PTT_SETTLE_MS = 750
t0 = time.time()
press(gw, A)
settle()
first = [pb.get_audio(2400) for _ in range(4)]
check("keyed, silent, and no audio used up",
      all(p and not any(c) for c, p in first) and pb.file_position == 0)
check("the deadline is 300 ms away", 0.25 < gw._announcement_ptt_delay_until - t0 < 0.7)
pb.queue_file(B)
held = gw._announcement_ptt_delay_until
pb.queue_file(B)
check("a clip queued behind another adds no wait", gw._announcement_ptt_delay_until == held)
gw.announcement_delay_active = False    # what the main loop does at the deadline
check("then the clip plays from its first sample",
      pb.get_audio(2400)[0] == TONE.tobytes()[:4800])
pb.stop_playback()
pb.queue_file(A)
pb.stop_playback()
check("Stop ends the wait", not gw.announcement_delay_active)

print("8. no second wait while the radio is still keyed")
gw._announcement_ptt_delay_until = time.time() - 1
pb._last_keyed = time.monotonic()
press(gw, B)
settle()
check("replacing a playing clip starts at once", not gw.announcement_delay_active)
pb.stop_playback()
gw._announcement_ptt_delay_until = held = time.time() + 5
pb._last_keyed = time.monotonic()
pb.queue_file(B)
check("replacing a clip that was still waiting keeps the original deadline",
      gw.announcement_delay_active and gw._announcement_ptt_delay_until == held)
pb.stop_playback()
pb._last_keyed = time.monotonic() - 1
t0 = time.time()
pb.queue_file(A, target_rms_db=-16)
check("speech from idle keeps 750 ms", 0.7 < gw._announcement_ptt_delay_until - t0 < 1.2)

print('FAILED: ' + ', '.join(FAIL) if FAIL else 'ALL PASS')
sys.exit(1 if FAIL else 0)
