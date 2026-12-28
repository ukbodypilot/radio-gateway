"""What people send as speech, CW or chat never reaches the log (privacy).

Runs with VERBOSE_LOGGING on: that used to print the text of !speak, the web
TTS box and chat; scheduled announcements printed theirs even with it off.
"""
import contextlib
import io
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'tests'), ROOT]
import _hwstubs  # noqa: E402,F401
from _pages import page_text  # noqa: E402
import numpy as np  # noqa: E402
import smart_announce  # noqa: E402
import text_commands  # noqa: E402
from core.mumble_io import _MumbleIOMixin  # noqa: E402

SECRET = 'XYZZYSECRET'
failed = 0


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail and not ok else ''))


def logged(fn):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        fn()
    return out.getvalue()


class Cfg:
    VERBOSE_LOGGING, TTS_SPEED, TTS_VOLUME, TTS_PTT_SETTLE_MS = True, 1.0, 1.0, 0
    KOKORO_DEFAULT_VOICE, TTS_TARGET_RMS_DB, TTS_EDGE_FALLBACK = 'af_heart', -16.0, False
    CW_WPM, CW_FREQUENCY, CW_VOLUME, AUDIO_RATE = 20, 600, 1.0, 48000
    SMART_ANNOUNCE_TOP_TEXT = SMART_ANNOUNCE_TAIL_TEXT = ''


class Kokoro:
    fail = False

    def create(self, text, **k):
        if self.fail:
            raise RuntimeError('engine broke')
        return np.zeros(24000, dtype=np.float32), 24000


said = []


class Gw(_MumbleIOMixin):
    KOKORO_VOICES = {}
    config, tts_engine, _tts_backend, _tts_lock = Cfg, Kokoro(), 'kokoro', None
    playback_source = types.SimpleNamespace(volume=1.0, current_file=None, playlist=[],
                                            queue_file=lambda p, target_rms_db=None: True)
    me = types.SimpleNamespace(send_message=said.append)

    class _Users(dict):
        pass
    mumble = types.SimpleNamespace(users=_Users({7: {'name': 'someone'}}))
    mumble.users.myself = me

    def notify(self, message, level='error'):
        print(message)


gw = Gw()
out = logged(lambda: gw.speak_text_report(SECRET))
check('web TTS: spoken, text not logged', '[TTS] kokoro' in out and SECRET not in out, out)
Kokoro.fail = True
out = logged(lambda: gw.speak_text_report(SECRET))
check('web TTS that fails: text not logged', 'engine broke' in out and SECRET not in out, out)
Kokoro.fail = False

for cmd in ('!speak ', '!cw ', ''):
    msg = types.SimpleNamespace(actor=7, message=cmd + SECRET)
    out = logged(lambda m=msg: text_commands.on_text_message(gw, m))
    check(f'Mumble {cmd.strip() or "chat"!r}: logged without its text',
          '[Mumble Text] someone: ' in out and SECRET not in out and 'Error' not in out, out)
check('the !speak reply still went to the channel', any(SECRET in str(m) for m in said), str(said))

sa = object.__new__(smart_announce.SmartAnnouncementManager)
sa.config, sa.gateway, sa._claude_bin = Cfg, types.SimpleNamespace(
    vad_active=False, playback_source=None, speak_text=lambda t, voice=None: said.append(t)), 'x'
sa._set_activity = lambda *a: None
sa._call_claude_cli = lambda e: SECRET + ' announced'
out = logged(lambda: sa._run_announcement({'id': 1, 'voice': 1}, manual=True))
check('announcement: spoken, text not logged',
      SECRET + ' announced' in said and 'SENDING TO TTS' in out and SECRET not in out, out)

check('log page does not colour CAT lines', "'CAT'" not in page_text('logs.html'))
print('ALL PASS' if not failed else f'{failed} FAILED')
sys.exit(1 if failed else 0)
