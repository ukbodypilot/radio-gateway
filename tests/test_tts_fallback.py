#!/usr/bin/env python3
"""TTS: Edge falls back to Kokoro, /tts reports the real result, no temp files left.

Before (tester, 28 Dec 2026):
  * Microsoft drops Edge connections (close code 1006) and edge-tts retries
    quietly, so a send took 4-13 s or failed outright, with no fallback.
  * POST /tts answered ok before the speech was made, so the page said
    "Sent — playing" even when synthesis failed.
  * speak_text never deleted its tts_* file once queue_file had decoded it,
    and kept it on the queue-failure and exception paths too: 11 were found
    in the gateway's /tmp.
"""

import asyncio
import io
import json
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import _hwstubs  # noqa: E402,F401
import _tmpdirs  # noqa: E402
import numpy as np  # noqa: E402
import text_commands  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


TMP = _tmpdirs.mkdtemp('tts_fallback_')
tempfile.tempdir = TMP          # every NamedTemporaryFile lands where we can count it

MP3 = b'ID3' + b'\x00' * 2000   # passes the MP3 header and size checks


def fake_edge(delay_first=0.0, fail=None):
    """An edge_tts stand-in: stream() yields audio after `delay_first` s, or
    raises `fail`. Records whether the stream was closed."""
    state = {'closed': 0}

    class Communicate:
        def __init__(self, text, voice):
            self.voice = voice

        async def stream(self):
            try:
                await asyncio.sleep(delay_first)
                if fail:
                    raise fail
                yield {'type': 'WordBoundary'}
                yield {'type': 'audio', 'data': MP3[:1000]}
                yield {'type': 'audio', 'data': MP3[1000:]}
            finally:
                state['closed'] += 1

    return types.SimpleNamespace(Communicate=Communicate), state


class FakeKokoro:
    def __init__(self):
        self.calls = []

    def create(self, text, voice, speed, lang):
        self.calls.append(voice)
        return np.zeros(24000, dtype=np.float32), 24000


def make_gw(kokoro=None, fallback=True, wait=0.3, queue_ok=True):
    cfg = types.SimpleNamespace(KOKORO_DEFAULT_VOICE='af_heart', VERBOSE_LOGGING=False,
                                TTS_DEFAULT_VOICE=1, TTS_TARGET_RMS_DB=-16.0,
                                TTS_EDGE_FALLBACK=fallback, TTS_EDGE_WAIT_SECS=wait,
                                TTS_SPEED=1.0, TTS_VOLUME=1.0, TTS_PTT_SETTLE_MS=0)
    queued = []

    def queue_file(path, target_rms_db=None):
        queued.append((path, os.path.exists(path)))
        return queue_ok

    ps = types.SimpleNamespace(volume=1.0, queue_file=queue_file, current_file=None, playlist=[])
    gw = types.SimpleNamespace(config=cfg, _tts_lock=None, _kokoro_instance=kokoro,
                               playback_source=ps, notify=lambda m: None,
                               EDGE_TTS_VOICES={1: ('en-US-AndrewNeural', 'Andrew')},
                               TTS_VOICES={1: ('en', 'com', 'US')})
    gw.queued = queued
    return gw


def leftovers():
    return sorted(f for f in os.listdir(TMP) if f.startswith(('tts_', 'announcer_')))


print("\n1. Edge working: Edge speaks, nothing falls back")
edge, st = fake_edge()
kok = FakeKokoro()
gw = make_gw(kokoro=kok)
gw._tts_backend, gw.tts_engine = 'edge', edge
r = text_commands.render_tts(gw, 'hello', '1', 'edge', edge)
check("Edge renders the file", r.path and open(r.path, 'rb').read() == MP3, r.error)
check("engine reported as edge, no fallback", r.engine == 'edge' and not r.fallback_reason)
check("Kokoro not touched", kok.calls == [])
check("Edge stream closed", st['closed'] == 1)
os.unlink(r.path)

print("\n2. Edge slow to start: Kokoro speaks instead, inside the wait")
edge, st = fake_edge(delay_first=5.0)
kok = FakeKokoro()
gw = make_gw(kokoro=kok, wait=0.3)
import time  # noqa: E402
t0 = time.monotonic()
r = text_commands.render_tts(gw, 'hello', '3', 'edge', edge)
took = time.monotonic() - t0
check("falls back to Kokoro", r.path and r.engine == 'kokoro' and r.path.endswith('.wav'), r.error)
check("reason says Edge was slow", 'no audio within' in r.fallback_reason, r.fallback_reason)
check("did not wait for Edge's 5 s", took < 2.0, f"{took:.2f}s")
check("Kokoro used its default voice, not Edge's number", kok.calls == ['af_heart'], kok.calls)
check("abandoned Edge stream was closed", st['closed'] == 1)
os.unlink(r.path)
check("no stray files after a timeout", leftovers() == [], leftovers())

print("\n3. Edge fails (connection dropped): Kokoro speaks")
edge, _ = fake_edge(fail=ConnectionResetError('WebSocket closed, code 1006'))
kok = FakeKokoro()
gw = make_gw(kokoro=kok)
r = text_commands.render_tts(gw, 'hello', None, 'edge', edge)
check("falls back on failure", r.path and r.engine == 'kokoro', r.error)
check("reason carries Edge's error", '1006' in r.fallback_reason, r.fallback_reason)
os.unlink(r.path)

print("\n4. fallback off, or no Kokoro: the real error comes back")
edge, _ = fake_edge(fail=ConnectionResetError('code 1006'))
gw = make_gw(kokoro=FakeKokoro(), fallback=False)
r = text_commands.render_tts(gw, 'hello', None, 'edge', edge)
check("TTS_EDGE_FALLBACK=false: error, no file", r.path is None and '1006' in r.error, r.error)
gw = make_gw(kokoro=None)
import gateway_setup  # noqa: E402
_real = gateway_setup._make_kokoro
gateway_setup._make_kokoro = lambda g: (_ for _ in ()).throw(RuntimeError('model files missing'))
r = text_commands.render_tts(gw, 'hello', None, 'edge', edge)
gateway_setup._make_kokoro = _real
check("no Kokoro: error says so", r.path is None and 'no Kokoro' in r.error, r.error)
check("nothing left behind", leftovers() == [], leftovers())

print("\n5. Kokoro and gTTS never fall back")
gw = make_gw(kokoro=FakeKokoro())


class BadGtts:
    def __init__(self, *a, **k):
        raise OSError('network down')


r = text_commands.render_tts(gw, 'hello', 1, 'gtts', BadGtts)
check("gTTS failure is reported as gTTS", r.path is None and r.engine == 'gtts' and 'network down' in r.error)

print("\n6. speak_text_report: real result, temp file always removed")
edge, _ = fake_edge()
gw = make_gw(kokoro=FakeKokoro())
gw._tts_backend, gw.tts_engine = 'edge', edge
rep = text_commands.speak_text_report(gw, 'hello there', voice='1')
check("ok with engine and time", rep['ok'] and rep['engine'] == 'edge' and rep['seconds'] >= 0, rep)
check("file existed when queued", gw.queued and gw.queued[-1][1])
check("file gone after queueing", leftovers() == [], leftovers())

edge, _ = fake_edge(delay_first=5.0)
gw = make_gw(kokoro=FakeKokoro(), wait=0.2)
gw._tts_backend, gw.tts_engine = 'edge', edge
rep = text_commands.speak_text_report(gw, 'hello there')
check("fallback reported", rep['ok'] and rep['engine'] == 'kokoro' and rep['fallback'], rep)
check("no file left after fallback", leftovers() == [], leftovers())

gw = make_gw(kokoro=FakeKokoro(), queue_ok=False)
gw._tts_backend, gw.tts_engine = 'edge', fake_edge()[0]
rep = text_commands.speak_text_report(gw, 'hello')
check("queue failure is not ok", not rep['ok'] and 'queue' in rep['error'], rep)
check("no file left after a queue failure", leftovers() == [], leftovers())

gw = make_gw(kokoro=FakeKokoro())
gw._tts_backend, gw.tts_engine = 'edge', fake_edge()[0]
gw.playback_source.queue_file = lambda p, target_rms_db=None: 1 / 0
rep = text_commands.speak_text_report(gw, 'hello')
check("exception is reported", not rep['ok'] and 'ZeroDivisionError' in rep['error'], rep)
check("no file left after an exception", leftovers() == [], leftovers())
bare = make_gw()
bare._tts_backend, bare.tts_engine = 'edge', None
check("speak_text still returns a bool", text_commands.speak_text(bare, 'x') is False)

print("\n7. POST /tts answers with the result, not a blanket ok")
import web_routes_text  # noqa: E402


class Handler:
    def __init__(self, body):
        raw = json.dumps(body).encode()
        self.headers = {'Content-Length': str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *a):
        pass

    def end_headers(self):
        pass


def post_tts(gateway, body):
    h = Handler(body)
    web_routes_text.handle_tts(h, types.SimpleNamespace(gateway=gateway))
    return json.loads(h.wfile.getvalue())


fail_gw = types.SimpleNamespace(tts_engine=object(), speak_text_report=lambda t, voice=None: {
    'ok': False, 'error': 'edge failed: code 1006; no Kokoro to fall back to',
    'engine': 'edge', 'seconds': 4.2, 'fallback': ''})
d = post_tts(fail_gw, {'text': 'hi'})
check("a failed synthesis comes back not ok", d['ok'] is False and '1006' in d['error'], d)
ok_gw = types.SimpleNamespace(tts_engine=object(), speak_text_report=lambda t, voice=None: {
    'ok': True, 'error': '', 'engine': 'kokoro', 'seconds': 1.1, 'fallback': 'gave no audio within 3s'})
d = post_tts(ok_gw, {'text': 'hi'})
check("fallback reaches the page", d['ok'] and d['engine'] == 'kokoro' and d['fallback'] and 'error' not in d, d)
check("empty text refused", post_tts(ok_gw, {'text': ' '})['error'] == 'no text provided')
page = open(os.path.join(REPO, 'web_pages', 'dash_operate.html'), encoding='utf-8').read()
check("Operate page shows engine and fallback", 'd.fallback' in page and 'd.engine' in page)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
