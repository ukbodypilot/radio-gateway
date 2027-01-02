"""KV4P HT radio — endpoint-hosted plugin.

Hosted by tools/link_endpoint.py. The legacy gateway-side variant lived at
the repo root as kv4p_plugin.py and was tightly coupled to gateway_core,
the [kv4p] config section, and gateway_config.txt write-back. This version
takes a plain dict config from the endpoint, persists nothing locally, and
lets the gateway own state (endpoints_state.json) via the status channel.

Run multiple kv4ps by starting multiple endpoints with distinct --name:
  link_endpoint.py --server 127.0.0.1:9700 --name kv4p-vhf --plugin kv4p \\
    --device /dev/kv4p --plugin-config-json '{"default_freq":147.435}'
"""

import collections
import os
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np

# Endpoint imports — gateway_link.py defines EndpointPlugin and is import-safe
# both on the gateway and on an endpoint (it conditionally pulls server bits).
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from audio_util import AudioProcessor, pcm_level  # noqa: E402
try:
    from gateway_link import EndpointPlugin                # noqa: E402
except ImportError:          # an older gateway_link.py (a stray copy in tools/, a partial update)
    from gateway_link import RadioPlugin as EndpointPlugin  # noqa: E402


_FREQ_RANGES = {
    'SA818_VHF': (134.0, 174.0),
    'SA818_UHF': (400.0, 480.0),
    # No detection AND no config override — allow anything and let the
    # radio decide. Avoids the silent-fallback bug where a missing
    # handshake masquerades as a positive VHF detection and blocks UHF
    # commands.
    'UNKNOWN':   (0.0, 99999.0),
}


# log_exc comes from gateway_link (which falls back to its own copy when the
# gateway's log_util is not on this machine). An endpoint still running an
# older gateway_link has neither; stay quiet there rather than fail to start.
try:
    from gateway_link import log_exc
except Exception:
    def log_exc(*_a, **_k):
        pass

def _cfg(d, key, default=None):
    """Read either an unprefixed key ('port') or KV4P_-prefixed legacy key."""
    if key in d:
        return d[key]
    legacy = f'KV4P_{key.upper()}'
    if legacy in d:
        return d[legacy]
    return default


# A radio pause or a stall of the endpoint loop this long is logged. Normal
# spacing is 16-40 ms for radio audio and ~10 ms for the loop.
_PAUSE_LOG_S = 0.15
# Missing audio is replaced by silence for this long. After that the stream
# stops and the gateway starts over with a fresh cushion (it gives up at 2 s).
_MAX_FILL_S = 2.0


class KV4PPlugin(EndpointPlugin):
    """KV4P HT radio plugin (endpoint-hosted, multi-instance capable)."""

    name = "kv4p"
    capabilities = {
        "audio_rx": True,
        "audio_tx": True,
        "ptt": True,
        "frequency": True,
        "ctcss": True,
        "power": True,
        "rx_gain": False,
        "tx_gain": False,
        "smeter": True,
        "status": True,
    }

    def __init__(self):
        super().__init__()
        self._config = SimpleNamespace()
        self._port = None
        self._verbose = False

        self._radio = None
        self._connected = False
        self._reconnects = 0          # successful reconnects since start
        self._reconnect_attempts = 0  # failed tries in the current outage
        self._serial_connected = False
        self._lock = threading.Lock()
        self._connect_lock = threading.Lock()
        self._stop = False
        self._poll_thread = None

        self._frequency = 146.520
        self._tx_frequency = 146.520
        self._squelch = 4
        self._bandwidth = 1
        self._ctcss_tx = 0
        self._ctcss_rx = 0
        self._high_power = True
        self._signal = 0
        self._transmitting = False
        self._firmware_version = 0
        self._rf_module = 'UNKNOWN'   # until handshake or config override
        self._rf_module_override = None  # populated in setup() from config
        self._smeter_enabled = False
        self._ptt_on_state = False

        self._dc_remover = None
        self._dc_remover_frame = None
        self._vol_ramp = None

        # 16 frames: 0.64 s of 1.x (40 ms) or 0.25 s of 2.x (15.6 ms) audio. Bigger
        # lets a backlog build before the bus starts reading, which the
        # resampler then plays sharp while it drains.
        self._chunk_queue = collections.deque(maxlen=16)
        self._sub_buffer = b''
        self._chunk_bytes = 4800
        self._resample_ratio = 1.132
        self._resample_pos = 0.0
        self._buf_max = 0
        # Output pacing: one chunk per chunk-time on our own clock, see get_audio.
        self._clock = time.monotonic
        self._last_audio_out = 0.0
        self._next_out = None         # when the next chunk is due; None = stopped
        self._rx_primed = False       # buffer reached its target since it last ran dry
        self._last_poll = None
        # Pause logging (see _note_rx_arrival)
        self._spoke_v2 = False        # this board has answered as firmware 2.x
        self._silent_opens = 0        # connects in a row without any answer
        self._rx_last = None          # last radio audio; None = don't measure the next gap
        self._pause = None            # pause being measured: [ended, gap_s, audio_s since]
        self._rx_health = {'rx_pauses': 0, 'rx_pause_max_ms': 0,
                           'loop_stalls': 0, 'loop_stall_max_ms': 0}
        self.server_connected = False
        # Live meters (S-meter, RX/TX audio level) ride on the status: the
        # endpoint default of 10 s left the /kv4p bars ~10 s stale.
        self.status_interval = 0.25
        self.audio_level = 0
        self.tx_audio_level = 0
        self.audio_boost = 1.0

        self._processor = None

        # Bus compat (used by EndpointPlugin base; harmless on endpoint)
        self.enabled = True
        self.ptt_control = True
        self.priority = 2
        self.volume = 1.0
        self.duck = True
        self.sdr_priority = 2
        self.muted = False
        self.tx_muted = False

        self._recording_file = None

        # Marks status as dirty so StatusReporter pushes an update immediately.
        # Gateway listens for these to persist freq/CTCSS/power to its
        # endpoints_state.json keyed by endpoint name.
        self._status_dirty = False

    # ── Setup / teardown ────────────────────────────────────────────

    def setup(self, config):
        # Endpoint passes a dict; convert to attribute access for code reuse.
        if isinstance(config, dict):
            cfg_dict = dict(config)
        else:
            # Allow object/namespace input (used by unit tests)
            cfg_dict = {k: getattr(config, k) for k in dir(config)
                        if not k.startswith('_')}

        self._cfg_dict = cfg_dict
        # AudioProcessor reads AUDIO_RATE; without it the HPF raised on every
        # chunk and passed the audio through unfiltered.
        self._config = SimpleNamespace(**{**cfg_dict, 'AUDIO_RATE': 48000})
        self._verbose = bool(_cfg(cfg_dict, 'verbose', False))
        self._port = str(_cfg(cfg_dict, 'port', _cfg(cfg_dict, 'device', '/dev/ttyUSB0')))

        chunk_size = int(_cfg(cfg_dict, 'audio_chunk_size', 2400))
        channels = int(_cfg(cfg_dict, 'audio_channels', 1))
        self._chunk_bytes = chunk_size * channels * 2
        self._buf_max = self._chunk_bytes * 6

        self.duck = bool(_cfg(cfg_dict, 'audio_duck', True))
        self.sdr_priority = int(_cfg(cfg_dict, 'audio_priority', 2))
        self.audio_boost = float(_cfg(cfg_dict, 'audio_boost', 1.0))
        self.muted = False

        # Initial radio state from config
        self._frequency = float(_cfg(cfg_dict, 'default_freq',
                                     _cfg(cfg_dict, 'freq', 146.520)))
        tx_freq = float(_cfg(cfg_dict, 'tx_freq', 0))
        self._tx_frequency = tx_freq if tx_freq > 0 else self._frequency
        self._squelch = int(_cfg(cfg_dict, 'squelch', 4))
        self._bandwidth = int(_cfg(cfg_dict, 'bandwidth', 1))
        self._ctcss_tx = int(_cfg(cfg_dict, 'ctcss_tx', 0))
        self._ctcss_rx = int(_cfg(cfg_dict, 'ctcss_rx', 0))
        self._high_power = bool(_cfg(cfg_dict, 'high_power', True))

        # Optional config override for the RF module. Use when the firmware
        # handshake doesn't reply (e.g. KV4P-HT v2.0e UHF boards) so we
        # don't get stuck in the 'UNKNOWN' fallback. Recognised values:
        # 'SA818_VHF', 'SA818_UHF'. Sets _rf_module immediately so freq
        # validation works before the radio is even connected.
        _ovr = str(_cfg(cfg_dict, 'rf_module', '') or '').strip().upper()
        if _ovr in _FREQ_RANGES and _ovr != 'UNKNOWN':
            self._rf_module_override = _ovr
            self._rf_module = _ovr
            print(f"  [KV4P] rf_module override from config: {_ovr}",
                  flush=True)

        # Reuse the gateway audio processing chain — the AudioProcessor class
        # is plain library code and works equally well endpoint-side.
        self._processor = AudioProcessor("kv4p", self._config)
        self._sync_processor()

        if not self._setup_codec():
            return False
        # A failed first connect (radio unplugged, port missing, cold SA818)
        # must not end the endpoint: the poll loop keeps retrying.
        if not self._connect_radio():
            print("  [KV4P] first connect failed; retrying in the background",
                  flush=True)
        self._start_polling()
        return True

    def teardown(self):
        self._stop = True
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=2.0)
        if self._radio:
            try:
                self._radio.close()
            except Exception:
                pass
        self._connected = False
        self._serial_connected = False

    # ── Standard plugin interface ───────────────────────────────────

    def get_audio(self, chunk_size=None):
        if not self.enabled or not self.server_connected:
            self._next_out = self._last_poll = None
            return None, False

        now = self._clock()
        if self._last_poll is not None and now - self._last_poll > _PAUSE_LOG_S:
            ms = int((now - self._last_poll) * 1000)
            self._rx_health['loop_stalls'] += 1
            self._rx_health['loop_stall_max_ms'] = max(self._rx_health['loop_stall_max_ms'], ms)
            print(f"  [{time.strftime('%H:%M:%S')}] [KV4P] endpoint audio loop stalled {ms} ms",
                  flush=True)
        self._last_poll = now

        while self._chunk_queue:
            self._sub_buffer += self._chunk_queue.popleft()

        # link_endpoint polls every ~10 ms, not once per chunk. Taking a chunk
        # whenever one was ready kept the buffer below its target, which held
        # the ratio at its 0.95 floor: 5% low in pitch, and 21 chunks a second
        # sent to a gateway that plays 20. So hand out one per chunk-time.
        chunk_s = self._chunk_bytes / 2 / 48000
        if not self._rx_primed and len(self._sub_buffer) >= self._chunk_bytes * 3:
            self._rx_primed = True
            if self._next_out is None:
                self._next_out = now
        if self._next_out is None or now < self._next_out:
            return None, False
        if now - self._next_out > _MAX_FILL_S:
            self._next_out = now if self._rx_primed else None
            if not self._rx_primed:
                return None, False
        if not self._rx_primed:
            return self._fill_silence(chunk_s, now)

        # Adaptive PLL: keep buffer near target. PI loop: _resample_ratio is
        # the integral (tracks the radio's clock offset); the proportional
        # term damps it. Integral-only never settled: it swung the ratio, and
        # so the pitch, by about +/-4.5% with a ~10 s period (measured
        # 2026-12-10). With the damping it settles in ~10 s to +/-0.4%.
        buf_target = self._chunk_bytes * 3
        buf_now = len(self._sub_buffer)
        buf_error = (buf_now - buf_target) / buf_target if buf_target > 0 else 0
        integral = max(0.95, min(1.25, self._resample_ratio + buf_error * 0.002))
        ratio = max(0.95, min(1.25, integral + buf_error * 0.06))

        n_input_samples = len(self._sub_buffer) // 2
        out_samples_needed = self._chunk_bytes // 2
        input_needed = int(self._resample_pos
                           + out_samples_needed * ratio) + 2
        if n_input_samples < input_needed:
            # Ran dry: refill to the target before playing on.
            self._rx_primed = False
            return self._fill_silence(chunk_s, now)
        self._resample_ratio = integral
        self._next_out += chunk_s
        self._last_audio_out = now

        in_samples = np.frombuffer(self._sub_buffer, dtype=np.int16).astype(np.float32)
        positions = self._resample_pos + np.arange(out_samples_needed) * ratio
        indices = positions.astype(np.intp)
        fracs = positions - indices
        np.clip(indices, 0, n_input_samples - 2, out=indices)
        out = in_samples[indices] * (1.0 - fracs) + in_samples[indices + 1] * fracs

        consumed_samples = int(positions[-1]) + 1
        self._resample_pos = positions[-1] + ratio - consumed_samples
        self._sub_buffer = self._sub_buffer[consumed_samples * 2:]

        if len(self._sub_buffer) > self._buf_max:
            excess = (len(self._sub_buffer) - self._buf_max + 1) & ~1
            self._sub_buffer = self._sub_buffer[excess:]
            self._resample_pos = 0.0

        pcm_data = np.clip(out, -32768, 32767).astype(np.int16).tobytes()

        if self.muted:
            self.audio_level = int(self.audio_level * 0.7)
            return None, False

        if self._dc_remover:
            pcm_data = self._dc_remover.process(pcm_data)

        try:
            display_gain = float(_cfg(self._cfg_dict, 'audio_display_gain', 1.0))
            self.audio_level = pcm_level(pcm_data, self.audio_level, gain=display_gain)
        except Exception:
            log_exc()

        if self.audio_boost != 1.0:
            arr = np.frombuffer(pcm_data, dtype=np.int16).astype(np.float32)
            pcm_data = np.clip(arr * self.audio_boost, -32768, 32767).astype(np.int16).tobytes()

        if self._processor:
            self._sync_processor()
            pcm_data = self._processor.process(pcm_data)

        if self._recording_file:
            try:
                self._recording_file.write(pcm_data)
            except Exception:
                log_exc()

        return pcm_data, False

    def _fill_silence(self, chunk_s, now):
        """A due chunk with no radio audio for it: send silence instead.

        Our output no longer runs fast, so nothing else would refill the
        gateway's jitter cushion after a gap, and every later hiccup would
        become a dropout. Stops once the radio has been quiet for a while
        (transmitting, unplugged).
        """
        self.audio_level = int(self.audio_level * 0.9)
        if now - self._last_audio_out > _MAX_FILL_S:
            self._next_out = None
            return None, False
        self._next_out += chunk_s
        if self.muted:
            return None, False
        return b'\x00' * self._chunk_bytes, False

    def put_audio(self, pcm_48k):
        # The library frames and encodes for whichever firmware is connected
        # (Opus on 1.x, 16 kHz ADPCM on 2.x).
        if not self._radio or self.tx_muted:
            return
        try:
            self.tx_audio_level = pcm_level(pcm_48k, self.tx_audio_level)
        except Exception:
            log_exc()
        try:
            self._radio.send_pcm(pcm_48k)
        except Exception:
            log_exc()

    def _validate_freq(self, freq):
        lo, hi = _FREQ_RANGES.get(self._rf_module, (0, 9999))
        # Firmware 2.x reports the module's real range in its HELLO.
        h = getattr(self._radio, 'hello2', None)
        if h is not None and not self._rf_module_override and h.version.max_freq > 0:
            lo, hi = h.version.min_freq, h.version.max_freq
        if not (lo <= freq <= hi):
            return f"{freq:.4f} MHz out of range for {self._rf_module} ({lo:.0f}-{hi:.0f} MHz)"
        return None

    def execute(self, cmd):
        if not isinstance(cmd, dict):
            return {"ok": False, "error": "invalid command"}
        action = cmd.get('cmd', '')

        if action == 'freq' or action == 'frequency':
            freq = float(cmd.get('frequency', self._frequency))
            tx_freq = float(cmd.get('tx_frequency', 0))
            err = self._validate_freq(freq)
            if err:
                return {"ok": False, "error": err}
            if tx_freq > 0:
                err = self._validate_freq(tx_freq)
                if err:
                    return {"ok": False, "error": f"TX {err}"}
            self._frequency = freq
            self._tx_frequency = tx_freq if tx_freq > 0 else freq
            self._apply_group()
            self._status_dirty = True
            return {"ok": True}
        if action == 'squelch':
            self._squelch = max(0, min(8, int(cmd.get('level', self._squelch))))
            self._apply_group(); self._status_dirty = True
            return {"ok": True}
        if action == 'ctcss':
            if 'tx' in cmd: self._ctcss_tx = int(cmd['tx'])
            if 'rx' in cmd: self._ctcss_rx = int(cmd['rx'])
            self._apply_group(); self._status_dirty = True
            return {"ok": True}
        if action == 'bandwidth':
            self._bandwidth = 1 if cmd.get('wide', True) else 0
            self._apply_group(); self._status_dirty = True
            return {"ok": True}
        if action == 'power':
            self._high_power = bool(cmd.get('high', True))
            if self._radio:
                try: self._radio.set_power(self._high_power)
                except Exception:
                    log_exc()
            self._status_dirty = True
            return {"ok": True}
        if action == 'boost':
            self.audio_boost = max(0.0, min(5.0, float(cmd.get('value', 1.0))))
            self._status_dirty = True
            return {"ok": True}
        if action == 'ptt':
            # Explicit state if provided; otherwise toggle from current TX
            # state. The web GUI's PTT button sends a bare {cmd:'ptt'} and
            # expects toggle — defaulting to False made every click mean
            # "PTT off" so the radio never actually keyed.
            if 'state' in cmd:
                return self._set_ptt(bool(cmd['state']))
            return self._set_ptt(not self._ptt_on_state)
        if action == 'mute':
            self.muted = not self.muted
            return {"ok": True, "muted": self.muted}
        if action == 'connect':
            return {"ok": self._connect_radio()}
        if action == 'reconnect':
            if self._radio:
                try: self._radio.close()
                except Exception: pass
            self._connected = False
            self._serial_connected = False
            return {"ok": self._connect_radio()}
        if action == 'testtone':
            self._send_test_tone(cmd)
            return {"ok": True, "msg": "test tone started"}
        if action == 'capture':
            return self._handle_capture(cmd)
        if action == 'status':
            return {"ok": True, "status": self.get_status()}
        return {"ok": False, "error": f"unknown command: {action}"}

    def get_status(self):
        return {
            'plugin': self.name,
            'connected': self._connected,
            'serial_connected': self._serial_connected,
            'frequency': f'{self._frequency:.6f}',
            'tx_frequency': f'{self._tx_frequency:.6f}',
            'squelch': self._squelch,
            'bandwidth': self._bandwidth,
            'ctcss_tx': self._ctcss_tx,
            'ctcss_rx': self._ctcss_rx,
            'high_power': self._high_power,
            'signal': self._signal,
            'transmitting': self._transmitting,
            'firmware_version': self._firmware_version,
            'protocol': getattr(self._radio, 'protocol', None),
            'reconnects': self._reconnects,
            'reconnect_attempts': self._reconnect_attempts,
            'link_stats': dict(getattr(self._radio, 'stats', {}) or {}),
            'rx_health': dict(self._rx_health),
            'rf_module': self._rf_module,
            'smeter_enabled': self._smeter_enabled,
            'audio_connected': self.server_connected,
            'audio_level': self.audio_level,
            'audio_boost': int(self.audio_boost * 100),
            'muted': self.muted,
        }

    # ── Radio internals ─────────────────────────────────────────────

    SILENT_OPENS_MAX = 3

    def _connect_radio(self):
        # One connect at a time: the poll loop and the web connect/reconnect
        # actions can both get here.
        with self._connect_lock:
            return self._connect_radio_locked()

    def _connect_radio_locked(self):
        try:
            sys.path.insert(0, os.path.expanduser('~/kv4p-ht-python'))
            from kv4p.radio import KV4PRadio
            self._radio = KV4PRadio(self._port)
            self._radio.on_rx_pcm = self._on_rx_pcm
            self._radio.on_smeter = self._on_smeter
            self._radio.on_phys_ptt = self._on_phys_ptt
            self._radio.on_device_state = self._on_device_state

            # open() resets the ESP32 and detects 1.x or 2.x firmware from its
            # boot HELLO; 2.x sends it only after the radio module answers.
            ver = self._radio.open(handshake_timeout=20)
            if getattr(self._radio, 'protocol', None) == 2:
                self._spoke_v2 = True
            if ver and getattr(ver, 'is_valid', False):
                self._silent_opens = 0
            else:
                # No answer at all. The library then assumes old 1.x firmware,
                # but a 2.x board that missed its start-up (replugged,
                # 2026-12-28) looks the same, and would sit there "connected"
                # and deaf. Fail the connect: the next one resets the board.
                # A board never heard as 2.x may really be a silent 1.x one,
                # so that one is accepted after SILENT_OPENS_MAX tries.
                self._silent_opens += 1
                if self._spoke_v2 or self._silent_opens < self.SILENT_OPENS_MAX:
                    raise RuntimeError(f"the radio didn't answer (try {self._silent_opens}); "
                                       f"resetting it and trying again")
            self._connected = True
            self._serial_connected = True

            # Three sources for _rf_module, in priority order:
            #   1. Config override (rf_module = SA818_UHF/VHF) — always wins
            #      so a known-good UHF board with a silent firmware still works
            #   2. Real handshake response (ver.is_valid True)
            #   3. Fallback 'UNKNOWN' — _validate_freq then allows anything
            #      and we let the radio accept/reject. Better than silently
            #      pretending we detected SA818_VHF.
            if ver and getattr(ver, 'is_valid', False):
                self._firmware_version = ver.firmware_version
                if not self._rf_module_override:
                    self._rf_module = (ver.rf_module_type.name
                                       if hasattr(ver.rf_module_type, 'name')
                                       else 'UNKNOWN')
            else:
                # No real handshake. Keep firmware_version=0 honestly.
                # _rf_module stays at the override (if any) or 'UNKNOWN'.
                print(f"  [KV4P] No VERSION handshake; rf_module={self._rf_module} "
                      f"(override={self._rf_module_override!r})", flush=True)

            # The adaptive resampler's 1.132 start suits 1.x firmware's audio
            # clock. 2.x sends 16 kHz ADPCM derived from an exact 48 kHz, so
            # start at 1.0 rather than play sharp until the loop pulls it down.
            if getattr(self._radio, 'protocol', None) == 2:
                self._resample_ratio = 1.0
                self._resample_pos = 0.0

            for _label, _f in [('RX', self._frequency), ('TX', self._tx_frequency)]:
                _err = self._validate_freq(_f)
                if _err:
                    print(f"  [KV4P] WARNING: {_label} {_err}")

            self._rx_last = self._pause = None   # a reconnect is not a pause
            self._apply_group()
            time.sleep(0.3)

            from kv4p.protocol import FiltersConfig
            self._radio.set_filters(FiltersConfig(
                pre_emphasis=True, highpass=True, lowpass=True))
            self._radio.set_power(self._high_power)

            if bool(_cfg(self._cfg_dict, 'smeter', True)):
                self._radio.enable_smeter(True)
                self._smeter_enabled = True

            print(f"  [KV4P] Connected: fw v{self._firmware_version} "
                  f"({self._radio.protocol}.x protocol), {self._rf_module}")
            print(f"  [KV4P] Tuned to {self._frequency:.4f} MHz")
            return True
        except Exception as e:
            print(f"  [KV4P] connect error: {e}")
            self._connected = False
            self._serial_connected = False
            # Release the port, or every retry fails on our own open handle.
            if self._radio is not None:
                try:
                    self._radio.close()
                except Exception:
                    pass
            return False

    def _setup_codec(self):
        # The codec lives in kv4p-ht-python now (Opus for 1.x firmware, ADPCM
        # for 2.x); only the gateway-side DSP is set up here.
        try:
            sys.path.insert(0, os.path.expanduser('~/kv4p-ht-python'))
            from kv4p.audio import DCOffsetRemover, VolumeRamp
            self._dc_remover_frame = DCOffsetRemover(decay_time=0.02, sample_rate=48000)
            self._dc_remover = DCOffsetRemover(decay_time=0.25, sample_rate=48000)
            self._vol_ramp = VolumeRamp(alpha=0.05, threshold=0.7)
            self.server_connected = True
            try:
                import opuslib  # noqa: F401
            except ImportError:
                print("  [KV4P] opuslib not installed: 1.x firmware audio will not work "
                      "(2.x firmware does not need it)")
            print("  [KV4P] DSP initialized")
            return True
        except Exception as e:
            print(f"  [KV4P] codec init error: {e}")
            return False

    def _on_device_state(self, ds):
        # Firmware 2.x can release PTT itself (TX watchdog, 200 s runaway
        # limit). The library adopts that; mirror it so the next key works.
        radio = self._radio
        if radio is not None and self._ptt_on_state and not radio.ptt_requested:
            print("  [KV4P] radio released PTT itself; following it")
            self._ptt_on_state = False
            self._transmitting = False
            self._status_dirty = True

    def _note_rx_arrival(self, pcm):
        """Log pauses in the radio's audio, and whether it was late or lost.

        The radio streams all the time except while transmitting, squelch
        closed or not. A second after a pause, audio that was only held up
        (USB, a busy reader thread) has arrived in a burst; lost audio has not.
        """
        now = self._clock()
        last, self._rx_last = self._rx_last, now
        if self._transmitting or self._ptt_on_state:
            self._rx_last = self._pause = None
            return
        dur = len(pcm) / 2 / 48000
        if last is not None and now - last > _PAUSE_LOG_S and self._pause is None:
            self._pause = [now, now - last, 0.0]
        p = self._pause
        if p is None:
            return
        p[2] += dur
        if now - p[0] < 1.0:
            return
        self._pause = None
        gap_ms = int(p[1] * 1000)
        lost_ms = max(0, int((p[1] + now - p[0] - p[2]) * 1000))
        h = self._rx_health
        h['rx_pauses'] += 1
        h['rx_pause_max_ms'] = max(h['rx_pause_max_ms'], gap_ms)
        when = time.strftime('%H:%M:%S', time.localtime(time.time() - (now - p[0])))
        print(f"  [{when}] [KV4P] no radio audio for {gap_ms} ms, then it came back; "
              f"about {lost_ms} ms never arrived", flush=True)

    def _on_rx_pcm(self, pcm):
        if not self.enabled:
            return
        try:
            self._note_rx_arrival(pcm)
            try:
                self.audio_level = pcm_level(pcm, self.audio_level)
            except Exception:
                log_exc()
            if len(self._chunk_queue) >= self._chunk_queue.maxlen:
                self._chunk_queue.popleft()
            self._chunk_queue.append(pcm)
        except Exception:
            log_exc()

    def _on_smeter(self, rssi):
        self._signal = rssi

    def _on_phys_ptt(self, pressed):
        if self._verbose:
            print(f"[KV4P] Physical PTT {'pressed' if pressed else 'released'}")

    def _apply_group(self):
        if not self._radio:
            return
        sys.path.insert(0, os.path.expanduser('~/kv4p-ht-python'))
        from kv4p.protocol import GroupConfig
        group = GroupConfig(
            tx_freq=self._tx_frequency,
            rx_freq=self._frequency,
            bandwidth=self._bandwidth,
            ctcss_tx=self._ctcss_tx,
            squelch=self._squelch,
            ctcss_rx=self._ctcss_rx,
        )
        try:
            self._radio.tune(group)
            time.sleep(0.2)
            self._radio.tune(group)
        except Exception as e:
            print(f"  [KV4P] tune error: {e}")

    def _set_ptt(self, state_on):
        if not self._radio:
            return {"ok": False, "error": "not connected"}
        if state_on == self._ptt_on_state:
            return {"ok": True}
        try:
            if state_on:
                self._radio.ptt_on()          # also clears the library's TX buffer
            else:
                self._radio.ptt_off()
            self._ptt_on_state = state_on
            self._transmitting = state_on
            self._status_dirty = True
            return {"ok": True, "ptt": state_on}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _start_polling(self):
        self._stop = False
        self._poll_thread = threading.Thread(
            target=self._poll_func, daemon=True, name="KV4P-poll")
        self._poll_thread.start()

    def _poll_func(self):
        reconnect_interval = float(_cfg(self._cfg_dict, 'reconnect_interval', 5.0))
        while not self._stop:
            for _ in range(20):
                if self._stop:
                    return
                time.sleep(0.1)
            lost = self._radio is not None and not self._radio._running
            if lost or not self._connected:
                if lost and self._connected:
                    print("\n[KV4P] Radio connection lost, attempting reconnect...")
                self._connected = False
                self._serial_connected = False
                if self._radio is not None:
                    try:
                        self._radio.close()
                    except Exception:
                        pass
                time.sleep(reconnect_interval)
                if self._stop:
                    return
                self._reconnect_attempts += 1
                if self._connect_radio():
                    print(f"  [KV4P] reconnected after "
                          f"{self._reconnect_attempts} attempt(s)", flush=True)
                    self._reconnects += 1
                    self._reconnect_attempts = 0

    def _sync_processor(self):
        if not self._processor or not self._config:
            return
        p = self._processor
        c = self._cfg_dict
        p.enable_noise_gate = bool(_cfg(c, 'proc_enable_noise_gate', False))
        p.gate_threshold = float(_cfg(c, 'proc_noise_gate_threshold', -40))
        p.gate_attack = float(_cfg(c, 'proc_noise_gate_attack', 0.01))
        p.gate_release = float(_cfg(c, 'proc_noise_gate_release', 0.1))
        p.enable_hpf = bool(_cfg(c, 'proc_enable_hpf', True))
        p.hpf_cutoff = float(_cfg(c, 'proc_hpf_cutoff', 300))
        p.enable_lpf = bool(_cfg(c, 'proc_enable_lpf', False))
        p.lpf_cutoff = float(_cfg(c, 'proc_lpf_cutoff', 3000))

    def _send_test_tone(self, cmd):
        freq = int(cmd.get('frequency', 440))
        duration = float(cmd.get('duration', 2.0))
        def _run():
            try:
                t = np.arange(int(48000 * duration)) / 48000.0
                tone = (np.sin(2 * np.pi * freq * t) * 16000).astype(np.int16)
                chunk = 2400                       # 50 ms, like the gateway's tick
                self._set_ptt(True)
                time.sleep(0.3)
                t0 = time.monotonic()
                for n, i in enumerate(range(0, len(tone), chunk)):
                    if not self._ptt_on_state:
                        break
                    self._radio.send_pcm(tone[i:i + chunk].tobytes())
                    delay = t0 + (n + 1) * chunk / 48000.0 - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                time.sleep(0.3)
                self._set_ptt(False)
            except Exception as e:
                print(f"[KV4P] Test tone error: {e}")
                self._set_ptt(False)
        threading.Thread(target=_run, daemon=True, name="KV4P-testtone").start()

    def _handle_capture(self, cmd):
        if self._recording_file:
            try:
                self._recording_file.close()
            except Exception:
                pass
            self._recording_file = None
            return {"ok": True, "recording": False}
        try:
            path = cmd.get('path', '/tmp/kv4p_capture.raw')
            self._recording_file = open(path, 'wb')
            return {"ok": True, "recording": True, "path": path}
        except Exception as e:
            return {"ok": False, "error": str(e)}
