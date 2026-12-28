"""Test tones into any radio: the Tone 400 / Tone 1k buttons.

One player for every radio the gateway can key and feed audio: the TH-9800,
link endpoints that can transmit (KV4P, D75, IC-7100, AIOC boxes) and the
AllStar plugins. It uses the radio's own PTT and put_audio(), so TX mute, the
TX gain slider, the transmit time-out and the IC-7100's antenna interlock all
apply, and no routing is needed.

A tone never joins a transmission: a radio that is already keyed is refused.
Pressing the button again stops it. Whatever happens, the key is released.
"""

import re
import threading
import time

import numpy as np

import audio_registry
from log_util import log_exc

FREQS = (400, 1000)
SECONDS = 5.0
LEAD_S = 0.3        # keyed before the tone starts, so its start isn't cut off
TAIL_S = 0.3        # keyed after it, while buffered audio plays out
KEY_WAIT_S = 3.0    # a CAT or Bluetooth radio can take this long to key
RATE = 48000
CHUNK = 2400        # 50 ms, like a bus tick
LEVEL = 16000       # about -6 dBFS peak
OWNER = 'test tone'

_lock = threading.Lock()
_playing = {}       # id(radio) -> stop Event


def find_radio(gw, name):
    """A radio by routing id ('aioc', 'kv4p_v', 'usrp2'), endpoint name
    ('Pi4b') or device class ('d75', 'ic7100', 'kv4p'), or None."""
    name = str(name or '')
    eps = list(gw.link_endpoints.items())       # link threads add/remove entries
    radio = (audio_registry.get_radio(gw, name)
             or next((s for n, s in eps if n == name), None)
             or next((s for _, s in eps if getattr(s, 'plugin_type', None) == name), None))
    caps = getattr(radio, '_endpoint_caps', None)
    if radio is None or not hasattr(radio, 'put_audio') or not hasattr(radio, 'execute'):
        return None
    if caps is not None and not (caps.get('ptt') and caps.get('audio_tx')):
        return None
    return radio


def _endpoint(radio):
    return getattr(radio, 'endpoint_name', None)


def _busy(gw, radio):
    """Why a tone can't start now, or ''."""
    if getattr(radio, 'tx_muted', False):
        return 'transmit is muted for this radio'
    ep = _endpoint(radio)
    if ep:
        if (gw._link_last_status.get(ep) or {}).get('mode') == 'data':
            return 'the radio is in packet (data) mode'
        keyed = bool(gw.link_server and gw.link_server.ptt_holders(ep)) or bool(gw._link_ptt_active.get(ep))
    else:
        keyed = bool(getattr(radio, '_ptt_active', False) or getattr(radio, '_tx_keyed', False))
    return 'the radio is already transmitting' if keyed else ''


def _key(gw, radio, on):
    """The radio's answer as a dict. A link endpoint is asked and waited for:
    a plain send says ok before the radio has refused."""
    cmd = {'cmd': 'ptt', 'state': on, 'owner': OWNER}
    ep = _endpoint(radio)
    if ep:
        if not gw.link_server:
            return {'ok': False, 'error': 'link server not running'}
        if on:
            return gw.link_server.send_command_to_and_wait(ep, cmd, timeout=KEY_WAIT_S)
        gw.link_server.send_command_to(ep, cmd)
        return {'ok': True}
    r = radio.execute(cmd)
    return r if isinstance(r, dict) else {'ok': r is not False}


def _still_ours(gw, radio):
    """False once someone let go of the radio for us (PTT off, the time-out)."""
    ep = _endpoint(radio)
    if ep:
        return bool(gw.link_server) and OWNER in gw.link_server.ptt_holders(ep)
    if hasattr(radio, '_ptt_active'):
        return bool(radio._ptt_active)
    return True


def _play(gw, radio, freq, stop, result, answered):
    try:
        r = _key(gw, radio, True)
        result.update(r if r.get('ok') is not False else
                      {'ok': False, 'error': r.get('error') or 'the radio did not key'})
        answered.set()
        if r.get('ok') is False or stop.wait(LEAD_S):
            return
        n = int(SECONDS * RATE)
        x = np.sin(2 * np.pi * freq * np.arange(n) / RATE) * LEVEL
        ramp = np.linspace(0, 1, RATE // 100)       # 10 ms, no click
        x[:len(ramp)] *= ramp
        x[-len(ramp):] *= ramp[::-1]
        pcm = x.astype('<i2').tobytes()
        t0 = time.monotonic() - 2 * CHUNK / RATE    # two chunks ahead: a late one leaves no hole
        for i in range(0, n, CHUNK):
            if stop.wait(max(0.0, t0 + i / RATE - time.monotonic())):
                return
            if getattr(radio, 'tx_muted', False) or not _still_ours(gw, radio):
                return
            radio.put_audio(pcm[i * 2:(i + CHUNK) * 2])
        stop.wait(TAIL_S + 2 * CHUNK / RATE)
    except Exception as e:
        log_exc()
        if not answered.is_set():
            result.update({'ok': False, 'error': str(e)})
    finally:
        # Also after a refusal or a missing answer: the key may still land.
        try:
            _key(gw, radio, False)
        except Exception:
            log_exc()
        with _lock:
            _playing.pop(id(radio), None)
        answered.set()


def toggle(gw, name, freq):
    """Start a tone, or stop the one playing on this radio. Returns
    {'ok', 'playing', 'seconds' | 'error'}."""
    try:
        freq = int(freq)
    except (TypeError, ValueError):
        freq = 0
    if freq not in FREQS:
        return {'ok': False, 'playing': False, 'error': f'tone must be one of {FREQS} Hz'}
    radio = find_radio(gw, name)
    if radio is None:
        shown = re.sub(r'[^\w .-]', '?', str(name or ''))[:40]
        return {'ok': False, 'playing': False, 'error': f'no connected radio "{shown}" that can transmit'}
    with _lock:
        playing = _playing.get(id(radio))
        if playing:
            playing.set()
            return {'ok': True, 'playing': False}
        why = _busy(gw, radio)
        if why:
            return {'ok': False, 'playing': False, 'error': why}
        stop = _playing[id(radio)] = threading.Event()
    result, answered = {}, threading.Event()
    print(f"  [Tone] {freq} Hz into {name} for {SECONDS:g}s")
    threading.Thread(target=_play, args=(gw, radio, freq, stop, result, answered),
                     daemon=True, name='test-tone').start()
    answered.wait(KEY_WAIT_S + 1)
    if result.get('ok') is False or not result:
        err = result.get('error') or 'the radio did not answer'
        print(f"  [Tone] {name} did not key: {err}")
        return {'ok': False, 'playing': False, 'error': err}
    return {'ok': True, 'playing': True, 'seconds': LEAD_S + SECONDS + TAIL_S}
