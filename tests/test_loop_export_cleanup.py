"""LoopRecorder.export_range must not leave temp files behind when ffmpeg
fails or times out (/tmp is RAM on the gateway)."""
import glob
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from _tmpdirs import mkdtemp  # noqa: E402
import loop_recorder  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail else ''}")
    if not cond:
        FAIL.append(name)


base = mkdtemp('loopexport-')
lr = loop_recorder.LoopRecorder.__new__(loop_recorder.LoopRecorder)
lr._sample_rate = 48000
tmpdir = mkdtemp('loopexport-tmp-')
tempfile.tempdir = tmpdir
now = time.time()
segs = [{'path': os.path.join(base, 'a.mp3'), 'start': now - 600, 'end': now - 300, 'size': 1},
        {'path': os.path.join(base, 'b.mp3'), 'start': now - 300, 'end': now, 'size': 1}]


def leftovers():
    return glob.glob(os.path.join(tmpdir, '*'))


for label, fake_run in (
        ('ffmpeg times out', lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired('ffmpeg', 120))),
        ('ffmpeg writes nothing', lambda *a, **k: None)):
    for n in (1, 2):
        lr.get_segments = lambda *a, n=n: segs[:n]
        real = loop_recorder.subprocess.run
        loop_recorder.subprocess.run = fake_run
        try:
            out = lr.export_range('bus1', now - 500, now - 100, fmt='mp3')
        finally:
            loop_recorder.subprocess.run = real
        check(f'{label}, {n} segment(s): returns None', out is None, repr(out))
        check(f'{label}, {n} segment(s): no temp files left', not leftovers(), str(leftovers()))

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
