"""Text command handlers -- Mumble chat commands, keyboard dispatch, TTS.

Extracted from gateway_core.py. These are command dispatchers that
parse user input and call gateway methods.

Each function takes ``gw`` (the RadioGateway instance) as its first
parameter instead of ``self``.
"""

from log_util import log_exc
import asyncio
import os
import re
import tempfile
import threading
import time
from html import unescape

import numpy as np

from audio_util import apply_gain, generate_cw_pcm


# ---------------------------------------------------------------------------
# TTS
# ---------------------------------------------------------------------------

def _resolve_voice_index(gw, voice, table):
    """Resolve a requested voice to a valid integer key in `table`.

    The edge and gTTS voice tables are keyed by INT, but the web UI sends the
    selection as a STRING (_get_tts_voices publishes 'value': str(k), and JSON
    keeps it a string all the way into handle_tts). The old check was
    `voice if isinstance(voice, int) else <config default>`, so every web
    request failed the isinstance test and silently fell back to
    TTS_DEFAULT_VOICE — which is why every edge voice came out as Andrew no
    matter what you picked. Kokoro was unaffected because it tests for str.

    Also tolerates a stale selection from the other backend: right after a hot
    engine switch the dropdown may still hold e.g. 'af_heart', which is not a
    valid index here, so fall back to the configured default rather than raise.
    """
    n = None
    # bool is an int subclass — exclude it before the int check.
    if isinstance(voice, int) and not isinstance(voice, bool):
        n = voice
    elif isinstance(voice, str) and voice.strip().lstrip('+').isdigit():
        n = int(voice.strip())
    if n is None or n not in table:
        try:
            n = int(gw.config.TTS_DEFAULT_VOICE)
        except (TypeError, ValueError):
            n = 1
    return n if n in table else 1


# Kokoro voice ids start with a letter naming the language (af_heart = US
# English, bf_emma = UK English, jf_alpha = Japanese ...).
KOKORO_LANGS = {'a': 'en-us', 'b': 'en-gb', 'j': 'ja', 'z': 'zh', 'e': 'es',
                'f': 'fr-fr', 'h': 'hi', 'i': 'it', 'p': 'pt-br'}


def tts_snapshot(gw):
    """(backend, engine), read together. apply_tts_engine() swaps them as a
    unit under _tts_lock; reading them apart mid-swap could pair 'kokoro' with
    the edge module. A snapshot, not a held lock, so a hot-swap never waits
    for a long synthesis."""
    tts = getattr(gw, 'tts', None)
    if tts is not None:
        return tts.snapshot()
    lock = getattr(gw, '_tts_lock', None)     # hand-made test stand-ins
    if lock is not None:
        with lock:
            return gw._tts_backend, gw.tts_engine
    return gw._tts_backend, gw.tts_engine


class TtsRender:
    """What one synthesis produced: the file (caller owns it) or the error,
    which engine actually spoke, how long it took and, when Edge was
    replaced by Kokoro, why."""

    __slots__ = ('path', 'error', 'engine', 'seconds', 'fallback_reason')

    def __init__(self, path=None, error=None, engine='', seconds=0.0, fallback_reason=''):
        self.path = path
        self.error = error
        self.engine = engine
        self.seconds = seconds
        self.fallback_reason = fallback_reason

    def summary(self):
        """One log line: engine, time, and the fallback reason if any."""
        line = f"{self.engine or '?'} {self.seconds:.1f}s"
        if self.fallback_reason:
            line += f" (Edge {self.fallback_reason}, used Kokoro)"
        return line


async def _edge_stream_to_file(engine, text, voice, path, first_audio_secs):
    """Write Edge's audio to `path`, giving up if no audio has arrived after
    `first_audio_secs`. Microsoft drops connections (close code 1006) and
    edge-tts retries quietly, so a send that will eventually work can still
    take 4-13 s; the first chunk is the moment it is known to be working."""
    stream = engine.Communicate(text, voice).stream()
    got_audio = False
    try:
        with open(path, 'wb') as f:
            while True:
                try:
                    if got_audio:
                        chunk = await stream.__anext__()
                    else:
                        chunk = await asyncio.wait_for(stream.__anext__(), first_audio_secs)
                except StopAsyncIteration:
                    break
                if chunk.get('type') == 'audio' and chunk.get('data'):
                    f.write(chunk['data'])
                    got_audio = True
    finally:
        await stream.aclose()
    if not got_audio:
        raise RuntimeError('no audio received')


def _edge_save(gw, text, voice, engine, path):
    """Synthesise with Edge into `path`. Raises TimeoutError when Edge is
    slow to start, anything else when it fails."""
    n = _resolve_voice_index(gw, voice, gw.EDGE_TTS_VOICES)
    edge_voice, voice_desc = gw.EDGE_TTS_VOICES.get(n, gw.EDGE_TTS_VOICES[1])
    if gw.config.VERBOSE_LOGGING:
        print(f"[TTS] Calling Edge TTS (voice {n}: {voice_desc})...")
    wait = float(gw.config.TTS_EDGE_WAIT_SECS)
    asyncio.run(_edge_stream_to_file(engine, text, edge_voice, path, wait))


def _render_one(gw, text, voice, backend, engine, path):
    """Drive one backend into `path`. Raises on failure."""
    if backend == 'kokoro':
        import soundfile as sf
        voice_id = voice if isinstance(voice, str) and voice and not voice.isdigit() \
            else str(gw.config.KOKORO_DEFAULT_VOICE)
        lang = KOKORO_LANGS.get(voice_id[0], 'en-us') if voice_id else 'en-us'
        if gw.config.VERBOSE_LOGGING:
            print(f"[TTS] Kokoro voice={voice_id} lang={lang}")
        samples, sample_rate = engine.create(text, voice=voice_id, speed=1.0, lang=lang)
        sf.write(path, samples, sample_rate)
    elif backend == 'edge':
        _edge_save(gw, text, voice, engine, path)
    else:
        # gTTS — Google Translate voices (robotic but reliable)
        n = _resolve_voice_index(gw, voice, gw.TTS_VOICES)
        lang, tld, voice_desc = gw.TTS_VOICES.get(n, gw.TTS_VOICES[1])
        if gw.config.VERBOSE_LOGGING:
            print(f"[TTS] Calling gTTS (voice {n}: {voice_desc})...")
        engine(text, lang=lang, tld=tld, slow=False).save(path)


def _new_temp(prefix, backend):
    tmp = tempfile.NamedTemporaryFile(suffix='.wav' if backend == 'kokoro' else '.mp3',
                                      delete=False, prefix=prefix)
    tmp.close()
    return tmp.name


def _unlink_quietly(path):
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass


def _fallback_kokoro(gw):
    """The Kokoro engine to fall back to, built on first need; None if
    Kokoro can't be used here (no model files, not installed)."""
    tts = getattr(gw, 'tts', None)
    holder = tts if tts is not None else gw
    attr = 'kokoro_instance' if tts is not None else '_kokoro_instance'
    engine = getattr(holder, attr, None)
    if engine is not None:
        return engine
    try:
        from gateway_setup import _make_kokoro
        engine = _make_kokoro(gw)
    except Exception as e:
        print(f"[TTS] Kokoro fallback unavailable: {e}")
        return None
    setattr(holder, attr, engine)
    return engine


def render_tts(gw, text, voice, backend, engine, prefix='tts_'):
    """Synthesise `text` to a temp file. Returns a TtsRender.

    The one place each backend is driven; speak_text (queues for playback)
    and the announcer (keeps the PCM to replay) both use it. On Edge, a
    failure or no audio within TTS_EDGE_WAIT_SECS falls back to Kokoro
    (TTS_EDGE_FALLBACK). The caller owns render.path.
    voice: a Kokoro voice id on Kokoro, a voice number (int or digit string)
    on edge/gTTS; anything else means the configured default.
    """
    t0 = time.monotonic()
    path = _new_temp(prefix, backend)
    try:
        _render_one(gw, text, voice, backend, engine, path)
        return TtsRender(path=path, engine=backend, seconds=time.monotonic() - t0)
    except Exception as e:
        _unlink_quietly(path)
        if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
            reason = f"gave no audio within {float(gw.config.TTS_EDGE_WAIT_SECS):g}s"
        else:
            reason = f"failed: {e}"
        error = f"{backend} {reason}"
    if backend != 'edge' or not gw.config.TTS_EDGE_FALLBACK:
        return TtsRender(error=error, engine=backend, seconds=time.monotonic() - t0)
    kokoro = _fallback_kokoro(gw)
    if kokoro is None:
        return TtsRender(error=error + '; no Kokoro to fall back to', engine=backend,
                         seconds=time.monotonic() - t0)
    print(f"[TTS] Edge {reason}; falling back to Kokoro")
    path = _new_temp(prefix, 'kokoro')
    try:
        _render_one(gw, text, None, 'kokoro', kokoro, path)
    except Exception as e:
        _unlink_quietly(path)
        return TtsRender(error=f"{error}; Kokoro fallback failed too: {e}", engine='kokoro',
                         seconds=time.monotonic() - t0, fallback_reason=reason)
    return TtsRender(path=path, engine='kokoro', seconds=time.monotonic() - t0,
                     fallback_reason=reason)


def render_tts_file(gw, text, voice, backend, engine, prefix='tts_'):
    """render_tts() as (path, error), for callers that only need the file."""
    r = render_tts(gw, text, voice, backend, engine, prefix=prefix)
    return r.path, r.error


def _apply_tts_speed(gw, path):
    """Re-time `path` in place by TTS_SPEED (ffmpeg atempo). Leaves the
    original on any failure."""
    tts_speed = float(gw.config.TTS_SPEED)
    if tts_speed == 1.0 or not 0.5 <= tts_speed <= 3.0:
        return
    import subprocess as sp
    speed_path = path + '.speed.mp3'
    # ffmpeg atempo range is 0.5-2.0; chain filters for values outside
    filters = []
    remaining = tts_speed
    while remaining > 2.0:
        filters.append('atempo=2.0')
        remaining /= 2.0
    filters.append(f'atempo={remaining:.4f}')
    try:
        sp.run(['ffmpeg', '-y', '-i', path, '-filter:a', ','.join(filters), speed_path],
               capture_output=True, timeout=30)
        if os.path.exists(speed_path) and os.path.getsize(speed_path) > 500:
            os.replace(speed_path, path)
            if gw.config.VERBOSE_LOGGING:
                print(f"[TTS] Speed adjusted to {tts_speed}x")
        else:
            print("[TTS] ⚠ Speed adjustment failed, using original")
    except Exception as speed_err:
        print(f"[TTS] ⚠ Speed adjustment error: {speed_err}")
    finally:
        _unlink_quietly(speed_path)


def _check_audio_file(path):
    """None if `path` looks like playable audio, else why not. Catches the
    HTML error page gTTS hands back when rate-limited."""
    size = os.path.getsize(path)
    if size < 1000:
        return f"file too small ({size} bytes)"
    if path.endswith('.wav'):
        return None
    with open(path, 'rb') as f:
        header = f.read(10)
    if header.startswith(b'<!DOCTYPE') or header.startswith(b'<html'):
        return "got an HTML error page, not audio (rate limit or network block)"
    is_mp3 = header.startswith(b'ID3') or (len(header) >= 2 and header[0] == 0xFF
                                           and (header[1] & 0xE0) == 0xE0)
    if not is_mp3:
        return f"not a valid MP3 (header: {header.hex()})"
    return None


def speak_text_report(gw, text, voice=None):
    """Synthesise `text` and queue it to transmit. Returns a dict:
    ok, error, engine (the one that actually spoke), seconds (synthesis
    time) and fallback (why Edge was replaced by Kokoro, or '').

    voice: a voice number on edge/gTTS, a Kokoro voice id on Kokoro;
    None means TTS_DEFAULT_VOICE / KOKORO_DEFAULT_VOICE.
    """
    report = {'ok': False, 'error': '', 'engine': '', 'seconds': 0.0, 'fallback': ''}
    _backend, _engine = tts_snapshot(gw)
    if not _engine:
        report['error'] = "TTS not available (install edge-tts or gtts)"
        gw.notify(report['error'])
        return report
    ps = gw.playback_source
    if not ps:
        report['error'] = "playback source not available"
        gw.notify("TTS failed: " + report['error'])
        return report

    if gw.config.VERBOSE_LOGGING:
        print(f"\n[TTS] Generating speech ({len(text)} chars)")
    r = render_tts(gw, text, voice, _backend, _engine, prefix='tts_')
    report.update(engine=r.engine, seconds=round(r.seconds, 2), fallback=r.fallback_reason)
    if r.path is None:
        report['error'] = r.error
        print(f"[TTS] ✗ {r.error} ({r.summary()})")
        return report
    print(f"[TTS] {r.summary()}, {len(text)} chars")

    # The file is only needed until queue_file has decoded it to PCM, so it
    # is removed on every path out of here (it used to stay in /tmp).
    try:
        _apply_tts_speed(gw, r.path)
        bad = _check_audio_file(r.path)
        if bad:
            report['error'] = f"{r.engine} {bad}"
            print(f"[TTS] ✗ {report['error']}")
            return report

        # Boost playback volume for TTS; reset to 1.0 when the file ends.
        original_volume = ps.volume
        ps.volume = gw.config.TTS_VOLUME
        if not ps.queue_file(r.path, target_rms_db=gw.config.TTS_TARGET_RMS_DB):
            ps.volume = original_volume
            report['error'] = "could not queue the audio for playback"
            print(f"[TTS] ✗ {report['error']}")
            return report

        # Pre-key PTT before audio starts so the relay has time to settle.
        # Only needed when nothing else is playing — if PTT is already held
        # from a previous TTS the relay is already closed and no delay is needed.
        if not ps.current_file and len(ps.playlist) == 1:
            _settle = float(gw.config.TTS_PTT_SETTLE_MS) / 1000.0
            gw._announcement_ptt_delay_until = time.time() + _settle
            gw.announcement_delay_active = True
            if gw.config.VERBOSE_LOGGING:
                print(f"[TTS] PTT pre-key delay: {int(_settle*1000)}ms")
        report['ok'] = True
        return report
    except Exception as e:
        report['error'] = f"{type(e).__name__}: {e}"
        print(f"[TTS] Error: {report['error']}")
        return report
    finally:
        _unlink_quietly(r.path)


def speak_text(gw, text, voice=None):
    """Generate TTS audio from text and queue it to transmit. True if queued."""
    return speak_text_report(gw, text, voice=voice)['ok']


# ---------------------------------------------------------------------------
# Mumble text-message command dispatcher
# ---------------------------------------------------------------------------

def _cmd_speak(gw, args):
    """!speak [voice] <text>: speak text on air, or list voices when empty.

    The optional first word picks a voice: a Kokoro voice id on Kokoro, or a
    number from the active backend's table on edge / gTTS. Anything else is
    treated as part of the text.
    """
    if args:
        voice = None
        speak_txt = args
        speak_parts = args.split(None, 1)
        if len(speak_parts) == 2:
            tok = speak_parts[0]
            if gw._tts_backend == 'kokoro' and tok in gw.KOKORO_VOICES:
                voice = tok
                speak_txt = speak_parts[1]
            elif tok.isdigit():
                v = int(tok)
                # Validate against the ACTIVE backend's table. This used
                # to always check TTS_VOICES (gTTS), so on edge any
                # number above the gTTS table size was rejected and
                # silently spoken in the default voice instead.
                _tbl = gw.EDGE_TTS_VOICES if gw._tts_backend == 'edge' else gw.TTS_VOICES
                if v in _tbl:
                    voice = v
                    speak_txt = speak_parts[1]
        if speak_text(gw, speak_txt, voice=voice):
            v_info = f" (voice {voice})" if voice else ""
            gw.send_text_message(f"Speaking{v_info}: {speak_txt[:50]}...")
        else:
            gw.send_text_message("TTS not available")
    else:
        if gw._tts_backend == 'kokoro':
            voices = " | ".join(f"{k}={v}" for k, v in list(gw.KOKORO_VOICES.items())[:6])
            gw.send_text_message(f"Usage: !speak [voice_id] <text>\nVoices (first 6): {voices}")
        elif gw._tts_backend == 'edge':
            # Label is index 1 in the edge tuple, 2 in the gTTS tuple.
            voices = " | ".join(f"{k}={v[1]}" for k, v in list(gw.EDGE_TTS_VOICES.items())[:8])
            gw.send_text_message(f"Usage: !speak [voice#] <text>\n"
                                 f"Voices (first 8 of {len(gw.EDGE_TTS_VOICES)}): {voices}")
        else:
            voices = " | ".join(f"{k}={v[2]}" for k, v in gw.TTS_VOICES.items())
            gw.send_text_message(f"Usage: !speak [voice#] <text> — Voices: {voices}")


def _cmd_play(gw, args):
    """!play <slot>: queue the announcement file on that playback slot."""
    # Multi-digit now that slots run past 9. `args in '0123456789'`
    # was a substring test, so it also matched '' and '123' — the
    # latter would have raised a KeyError below.
    if args and args.strip().isdigit() and \
            args.strip() in gw.playback_source.file_status:
        key = args.strip()
        if gw.playback_source:
            path = gw.playback_source.file_status[key]['path']
            filename = gw.playback_source.file_status[key].get('filename', '')
            if path:
                gw.playback_source.queue_file(path, trim_tail=True)
                gw.send_text_message(f"Playing: {filename}")
            else:
                gw.send_text_message(f"No file on key {key}")
        else:
            gw.send_text_message("Playback not available")
    else:
        gw.send_text_message("Usage: !play <0-9>")


def _cmd_cw(gw, args):
    """!cw <text>: render text as Morse with the CW_* settings and play it.

    The tone goes to a temporary WAV that the playback source queues; the
    file is removed here only if queueing fails.
    """
    if not args:
        gw.send_text_message("Usage: !cw &lt;text&gt;")
    else:
        pcm = generate_cw_pcm(args, gw.config.CW_WPM,
                              gw.config.CW_FREQUENCY, 48000)
        if gw.config.CW_VOLUME != 1.0:
            pcm = apply_gain(pcm.astype(np.float32), gw.config.CW_VOLUME)
        import wave
        tmp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False, prefix='cw_')
        tmp.close()
        with wave.open(tmp.name, 'wb') as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(48000)
            wf.writeframes(pcm.tobytes())
        if gw.playback_source and gw.playback_source.queue_file(tmp.name):
            gw.send_text_message(f"CW: {args}")
        else:
            gw.send_text_message("CW: playback unavailable")
            os.unlink(tmp.name)


def _cmd_status(gw, args):
    """!status: reply with uptime, host load, radio, sources, Mumble,
    processing and network addresses as one text message.
    """
    import psutil

    s = []
    s.append("━━━ GATEWAY STATUS ━━━")

    # Uptime
    uptime_s = int(time.time() - gw.start_time)
    days, rem = divmod(uptime_s, 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    uptime_str = f"{days}d {hours}h {mins}m" if days else f"{hours}h {mins}m"
    s.append(f"Uptime: {uptime_str}")

    # Host — CPU, RAM, Disk
    cpu = psutil.cpu_percent(interval=0.1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage('/')
    load1, load5, load15 = os.getloadavg()
    s.append(f"\n📊 HOST:")
    s.append(f"  CPU: {cpu:.0f}%  Load: {load1:.1f} / {load5:.1f} / {load15:.1f}")
    try:
        temps = psutil.sensors_temperatures()
        cpu_temp = temps.get('cpu_thermal', temps.get('coretemp', [{}]))[0]
        s.append(f"  Temp: {cpu_temp.current:.0f}°C")
    except Exception:
        log_exc()
    s.append(f"  RAM: {mem.used // (1024**2)}M / {mem.total // (1024**2)}M ({mem.percent:.0f}%)")
    s.append(f"  Disk: {disk.used // (1024**3)}G / {disk.total // (1024**3)}G ({disk.percent:.0f}%)")

    # Radio
    mutes = []
    if gw.tx_muted: mutes.append("TX")
    if gw.rx_muted: mutes.append("RX")
    if gw.tx_muted and gw.rx_muted: mutes.append("ALL")
    ptt = "TX" if gw.ptt_active else "Idle"
    if gw.manual_ptt_mode: ptt += " (manual)"
    s.append(f"\n📻 RADIO:")
    s.append(f"  PTT: {ptt}  Muted: {', '.join(mutes) if mutes else 'None'}")

    # Sources
    sources = []
    if gw.radio_source:
        sources.append(f"AIOC ({'muted' if gw.tx_muted else 'active'})")
    if gw.sdr_plugin:
        sources.append(f"SDR1 ({'muted' if gw.sdr_muted else 'active'})")
    if gw.sdr_plugin:
        sources.append(f"SDR2 ({'muted' if gw.sdr2_muted else 'active'})")
    if gw.remote_audio_source:
        sources.append(f"Remote ({'muted' if gw.remote_audio_muted else 'active'})")
    if gw.announce_input_source:
        sources.append(f"Announce ({'muted' if gw.announce_input_muted else 'active'})")
    if sources:
        s.append(f"  Sources: {', '.join(sources)}")

    # Mumble
    ch = gw.config.MUMBLE_CHANNEL if gw.config.MUMBLE_CHANNEL else "Root"
    users = len(gw.mumble.users) if gw.mumble else 0
    s.append(f"\n💬 MUMBLE:")
    s.append(f"  Channel: {ch}  Users: {users}")

    # Processing — compact, per-source
    proc = []
    if gw.config.ENABLE_VAD: proc.append("VAD")
    radio_active = gw.radio_processor.get_active_list()
    if radio_active:
        proc.append(f"Radio[{','.join(radio_active)}]")
    sdr_active = gw.sdr_processor.get_active_list()
    if sdr_active:
        proc.append(f"SDR[{','.join(sdr_active)}]")
    if proc:
        s.append(f"\n🎛️ Processing: {' | '.join(proc)}")

    # Network
    s.append(f"\n🌐 NETWORK:")
    for iface_name, addrs in psutil.net_if_addrs().items():
        for addr in addrs:
            if addr.family.name == 'AF_INET' and addr.address != '127.0.0.1':
                s.append(f"  {iface_name}: {addr.address}")

    s.append("━━━━━━━━━━━━━━━━━━━━━━")
    gw.send_text_message("\n".join(s))


def _cmd_files(gw, args):
    """!files: list the station ID and announcement slots that have a file."""
    if gw.playback_source:
        lines = ["=== Announcement Files ==="]
        found = False
        for key in gw.playback_source.slot_keys(include_station_id=True):
            info = gw.playback_source.file_status[key]
            if info['exists']:
                label = "Station ID" if key == '0' else f"Slot {key}"
                playing = " [PLAYING]" if info['playing'] else ""
                lines.append(f"  {label}: {info['filename']}{playing}")
                found = True
        if not found:
            lines.append("  No files loaded")
        gw.send_text_message("\n".join(lines))
    else:
        gw.send_text_message("Playback not available")


def _cmd_stop(gw, args):
    """!stop: stop playback and clear the playback queue."""
    if gw.playback_source:
        gw.playback_source.stop_playback()
        gw.send_text_message("Playback stopped")
    else:
        gw.send_text_message("Playback not available")


def _cmd_restart(gw, args):
    """!restart: ask the main loop to exit and restart the gateway."""
    gw.send_text_message("Gateway restarting...")
    gw.restart_requested = True
    gw.running = False


def _cmd_mute(gw, args):
    """!mute: mute TX (Mumble to radio)."""
    gw.tx_muted = True
    gw.send_text_message("TX muted (Mumble → Radio)")


def _cmd_unmute(gw, args):
    """!unmute: unmute TX."""
    gw.tx_muted = False
    gw.send_text_message("TX unmuted")


def _cmd_id(gw, args):
    """!id: play the station ID file on slot 0."""
    if gw.playback_source:
        info = gw.playback_source.file_status['0']
        if info['path']:
            gw.playback_source.queue_file(info['path'], trim_tail=True)
            gw.send_text_message(f"Playing station ID: {info['filename']}")
        else:
            gw.send_text_message("No station ID file on slot 0")
    else:
        gw.send_text_message("Playback not available")


def _cmd_smart(gw, args):
    """!smart [N]: trigger smart announcement N, or list them when no N."""
    if not gw.smart_announce or not gw.smart_announce._claude_bin:
        gw.send_text_message("Smart announcements not configured")
    elif args and args.isdigit():
        entry_id = int(args)
        if gw.smart_announce.trigger(entry_id):
            gw.send_text_message(f"Triggering smart announcement #{entry_id}...")
        else:
            gw.send_text_message(f"No smart announcement #{entry_id}")
    else:
        entries = gw.smart_announce.get_entries()
        if entries:
            lines = [f"#{e['id']}: every {e['interval']}s, voice {e['voice']}, "
                     f"~{e['target_secs']}s — {e['prompt'][:50]}" for e in entries]
            gw.send_text_message("Smart announcements:\n" + "\n".join(lines)
                                   + "\n\nUsage: !smart <N> to trigger")
        else:
            gw.send_text_message("No smart announcements configured")


def _cmd_endpoints(gw, args):
    """!endpoints / !ep: list link endpoints with their last reported health."""
    eps = gw.link_endpoints
    if not eps:
        gw.send_text_message("No link endpoints connected")
    else:
        lines = ["=== Link Endpoints ==="]
        for name, src in eps.items():
            sid = getattr(src, 'source_id', '?')
            plugin = getattr(src, 'plugin_type', '?')
            status = gw._link_last_status.get(name, {})
            cpu = status.get('cpu_pct', '?')
            ram = status.get('ram_pct', '?')
            temp = status.get('cpu_temp_c', '?')
            ver = status.get('code_version', '?')[:8]
            uptime = status.get('uptime', 0)
            h, m = int(uptime) // 3600, (int(uptime) % 3600) // 60
            lines.append(f"  {name} [{plugin}] sid={sid} "
                         f"CPU:{cpu}% RAM:{ram}% {temp}C "
                         f"Up:{h}h{m:02d}m v={ver}")
        gw.send_text_message("\n".join(lines))


def _cmd_loop(gw, args):
    """!loop: report how many buses and segments the loop recorder holds."""
    if gw.loop_recorder:
        lr = gw.loop_recorder
        buses = lr.get_active_buses() if hasattr(lr, 'get_active_buses') else []
        total = sum(lr.get_segment_count(b) for b in buses) if hasattr(lr, 'get_segment_count') else 0
        gw.send_text_message(f"Loop recorder: {len(buses)} buses, {total} segments")
    else:
        gw.send_text_message("Loop recorder not active")


def _cmd_help(gw, args):
    """!help: reply with the command list."""
    help_text = [
        "=== Gateway Commands ===",
        "!speak [voice#] <text> - TTS broadcast (voices 1-9)",
        "!smart [N]    - List or trigger smart announcement",
        "!cw <text>    - Send Morse code on radio",
        "!play <0-9>   - Play announcement by slot",
        "!files        - List loaded announcement files",
        "!stop         - Stop playback and clear queue",
        "!mute         - Mute TX (Mumble → Radio)",
        "!unmute       - Unmute TX",
        "!id           - Play station ID (slot 0)",
        "!endpoints    - Show connected link endpoints",
        "!loop         - Loop recorder status",
        "!restart      - Restart the gateway",
        "!status       - Show gateway status",
        "!help         - Show this help"
    ]
    gw.send_text_message("\n".join(help_text))


# Mumble text command -> handler(gw, args).
_TEXT_COMMANDS = {
    '!speak': _cmd_speak,
    '!play': _cmd_play,
    '!cw': _cmd_cw,
    '!status': _cmd_status,
    '!files': _cmd_files,
    '!stop': _cmd_stop,
    '!restart': _cmd_restart,
    '!mute': _cmd_mute,
    '!unmute': _cmd_unmute,
    '!id': _cmd_id,
    '!smart': _cmd_smart,
    '!endpoints': _cmd_endpoints,
    '!ep': _cmd_endpoints,
    '!loop': _cmd_loop,
    '!help': _cmd_help,
}


def on_text_message(gw, text_message):
    """
    Handle incoming text messages from Mumble users

    Supports commands:
        !speak [voice#] <text>  - Generate TTS and broadcast on radio (voices 1-9)
        !play <0-9>    - Play announcement file by slot number
        !files         - List loaded announcement files
        !stop          - Stop playback and clear queue
        !mute          - Mute TX (Mumble → Radio)
        !unmute        - Unmute TX
        !id            - Play station ID (shortcut for !play 0)
        !cw <text>     - Send Morse code on radio
        !smart [N]     - List or trigger smart announcements
        !endpoints/!ep - Show connected link endpoints
        !loop          - Loop recorder status
        !restart       - Restart the gateway
        !status        - Show gateway status
        !help          - Show available commands

    Handlers live in _TEXT_COMMANDS.
    """
    try:
        # Debug: Print when text is received (if verbose)
        if gw.config.VERBOSE_LOGGING:
            print(f"\n[Mumble Text] Message received from user {text_message.actor}")

        # Get sender info
        sender = gw.mumble.users[text_message.actor]
        sender_name = sender['name']
        # Mumble sends messages as HTML — strip tags and decode entities
        raw_msg = text_message.message
        message = unescape(re.sub(r'<[^>]+>', '', raw_msg)).strip()

        if gw.config.VERBOSE_LOGGING:
            # The command word only: what follows !speak or !cw is private.
            what = message.split(None, 1)[0] if message.startswith('!') else 'chat'
            print(f"[Mumble Text] {sender_name}: {what} ({len(message)} chars)")

        # Ignore if not a command
        if not message.startswith('!'):
            if gw.config.VERBOSE_LOGGING:
                print(f"[Mumble Text] Not a command (doesn't start with !), ignoring")
            return

        # Parse command
        parts = message.split(None, 1)  # Split on first space
        command = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        # Handle commands
        handler = _TEXT_COMMANDS.get(command)
        if handler is None:
            gw.send_text_message(f"Unknown command. Try !help")
        else:
            handler(gw, args)

    except Exception as e:
        if gw.config.VERBOSE_LOGGING:
            print(f"\n[Text Command] Error: {e}")


# ---------------------------------------------------------------------------
# Keyboard / web-key command dispatcher
# ---------------------------------------------------------------------------

def trigger_playback(gw, queue_fn, label="playback", volume=None):
    """Shared playback trigger used by soundboard keys and the fart synth.

    Handles the immediate stop and the background enqueue, which a newer press
    or a stop cancels. `queue_fn(pb, gen) -> bool` does the actual enqueue (e.g.
    ``pb.queue_file(path, gen=gen)`` or ``pb.queue_pcm(data, gen=gen)``). `volume`
    overrides the playback gain for this clip (None = leave as-is)."""
    pb = gw.playback_source
    if not pb:
        return

    # Stop current playback immediately, then enqueue in a background thread so
    # the HTTP/keyboard caller returns fast. Any later stop or press raises the
    # stop number, which cancels this clip even if it is half decoded.
    print(f"[Playback] Pressed: {label}")
    gen = pb.stop_playback(reason='new press')

    def _bg_play():
        """Enqueue the clip unless a newer press or a stop has superseded it."""
        try:
            with pb._play_lock:
                if pb._stop_gen != gen:
                    print(f"[Playback] Cancelled before loading: {label}")
                    return
                if volume is not None:
                    pb.volume = volume
                if not queue_fn(pb, gen) and pb._stop_gen == gen:
                    gw.notify(f"Playback failed: {label}")
        except Exception as e:
            print(f"\n[Playback] Error in background playback enqueue: {e}")
            gw.notify(f"Playback error: {e}")
    threading.Thread(target=_bg_play, daemon=True, name="Playback-Queue").start()


def handle_key(gw, char):
    """Process a key command (called by keyboard loop and web UI)."""
    char = char.lower()

    if char == 't':
        gw.tx_muted = not gw.tx_muted
        gw._trace_events.append((time.monotonic(), 'tx_mute', 'on' if gw.tx_muted else 'off'))
    elif char == 'r':
        gw.rx_muted = not gw.rx_muted
        gw._trace_events.append((time.monotonic(), 'rx_mute', 'on' if gw.rx_muted else 'off'))
    elif char == 'm':
        if gw.tx_muted and gw.rx_muted:
            gw.tx_muted = False
            gw.rx_muted = False
        else:
            gw.tx_muted = True
            gw.rx_muted = True
        gw._trace_events.append((time.monotonic(), 'global_mute', f'tx={gw.tx_muted} rx={gw.rx_muted}'))
    elif char == 's':
        if gw.sdr_plugin:
            gw.sdr_muted = not gw.sdr_muted
            gw.sdr_plugin.tuner1_muted = gw.sdr_muted
            gw._trace_events.append((time.monotonic(), 'sdr_mute', 'on' if gw.sdr_muted else 'off'))
    elif char == 'd':
        if gw.sdr_plugin:
            gw.sdr_plugin.duck = not gw.sdr_plugin.duck
    elif char == 'x':
        if gw.sdr_plugin:
            gw.sdr2_muted = not gw.sdr2_muted
            gw.sdr_plugin.tuner2_muted = gw.sdr2_muted
            gw._trace_events.append((time.monotonic(), 'sdr2_mute', 'on' if gw.sdr2_muted else 'off'))
    elif char == 'c':
        if gw.remote_audio_source:
            gw.remote_audio_muted = not gw.remote_audio_muted
            gw.remote_audio_source.muted = gw.remote_audio_muted
            gw._trace_events.append((time.monotonic(), 'remote_mute', 'on' if gw.remote_audio_muted else 'off'))
    elif char == 'k':
        if gw.remote_audio_server:
            gw.remote_audio_server.reset()
            gw._trace_events.append((time.monotonic(), 'remote_reset', 'server'))
        elif gw.remote_audio_source:
            gw.remote_audio_source.reset()
            gw._trace_events.append((time.monotonic(), 'remote_reset', 'client'))
    elif char == 'v':
        gw.config.ENABLE_VAD = not gw.config.ENABLE_VAD
    elif char == ',':
        gw.config.INPUT_VOLUME = max(0.1, gw.config.INPUT_VOLUME - 0.1)
    elif char == '.':
        gw.config.INPUT_VOLUME = min(3.0, gw.config.INPUT_VOLUME + 0.1)
    elif char == 'n':
        gw.config.ENABLE_NOISE_GATE = not gw.config.ENABLE_NOISE_GATE
        gw._sync_radio_processor()
    elif char == 'f':
        gw.config.ENABLE_HIGHPASS_FILTER = not gw.config.ENABLE_HIGHPASS_FILTER
        gw._sync_radio_processor()
    elif char == 'a':
        if gw.announce_input_source:
            gw.announce_input_muted = not gw.announce_input_muted
            gw.announce_input_source.muted = gw.announce_input_muted
    elif char == 'g':
        gw.config.ENABLE_AGC = not gw.config.ENABLE_AGC
    elif char == 'e':
        gw.config.ENABLE_ECHO_CANCELLATION = not gw.config.ENABLE_ECHO_CANCELLATION
    elif char == 'p':
        if gw.aioc_device or str(gw.config.PTT_METHOD).lower() != 'aioc':
            gw.manual_ptt_mode = not gw.manual_ptt_mode
            gw._pending_ptt_state = gw.manual_ptt_mode
            gw._trace_events.append((time.monotonic(), 'ptt', 'on' if gw.manual_ptt_mode else 'off'))
    elif char == 'j':
        if gw.relay_radio and not gw._relay_radio_pressing:
            def _pulse_power():
                """Hold the radio power relay for one second, like a button press."""
                gw._relay_radio_pressing = True
                gw.relay_radio.set_state(True)
                gw._trace_events.append((time.monotonic(), 'relay_radio', 'press'))
                time.sleep(1.0)
                gw.relay_radio.set_state(False)
                gw._relay_radio_pressing = False
                gw._trace_events.append((time.monotonic(), 'relay_radio', 'release'))
            threading.Thread(target=_pulse_power, daemon=True).start()
    elif char == 'h':
        if gw.relay_charger:
            new_state = not gw.relay_charger_on
            gw.relay_charger.set_state(new_state)
            gw.relay_charger_on = new_state
            gw._charger_manual = True
            gw._trace_events.append((time.monotonic(), 'relay_charger', f'manual_{"on" if new_state else "off"}'))
    elif char == 'o':
        if gw.speaker_stream:
            gw.speaker_muted = not gw.speaker_muted
            gw._trace_events.append((time.monotonic(), 'spk_mute', 'on' if gw.speaker_muted else 'off'))
    elif char == 'y':
        import kv4p_endpoints
        kv4p = kv4p_endpoints.first_endpoint(gw)
        if kv4p:
            # Toggle mute on the first connected kv4p endpoint
            new_state = not kv4p.muted
            kv4p.muted = new_state
            gw._trace_events.append((time.monotonic(), 'kv4p_mute', 'on' if new_state else 'off'))
    elif char == 'l':
        if gw.cat_client:
            def _send_cat_config():
                """Re-send the CAT setup from config to the radio."""
                try:
                    gw.cat_client._stop = False
                    gw.cat_client.setup_radio(gw.config)
                except Exception:
                    log_exc()
            threading.Thread(target=_send_cat_config, daemon=True, name="CAT-ManualConfig").start()
    elif char.isdigit():
        # A physical keypress is one character, so the keyboard can only reach
        # slots 0-9 however many are configured. The web UI posts the slot id as
        # a string, so multi-digit slots arrive here too and must work.
        #
        # This used to be `char in '0123456789'`, a SUBSTRING test: '12' passed
        # (it is a substring) but '13' did not, so slots would have worked or
        # not depending on whether their digits happened to be adjacent.
        if gw.playback_source and char in gw.playback_source.file_status:
            stored_path = gw.playback_source.file_status[char]['path']
            if stored_path:
                _vol = gw.config.PLAYBACK_VOLUME
                trigger_playback(
                    gw,
                    lambda pb, gen, _p=stored_path: pb.queue_file(_p, gen=gen, trim_tail=True),
                    label=os.path.basename(stored_path),
                    volume=_vol,
                )
    elif char == '-':
        if gw.playback_source:
            gw.playback_source.stop_playback()
    elif char in ('[', ']', '\\'):
        slot = {'[': 1, ']': 2, '\\': 3}[char]
        if gw.smart_announce and gw.smart_announce._claude_bin:
            gw.smart_announce.trigger(slot)
    elif char == '@':
        if gw.email_notifier:
            print(f"\n[Email] Sending status email...")
            threading.Thread(target=gw.email_notifier.send_startup_status,
                             daemon=True, name="email-manual").start()
        else:
            print(f"\n[Email] Not configured")
    elif char == 'q':
        print(f"\n[WebUI] Restarting gateway...")
        gw.restart_requested = True
        gw.running = False
