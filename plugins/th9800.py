"""TH-9800 Radio Plugin — AIOC USB audio + HID PTT + CAT control.

The TH-9800 radio uses multiple hardware interfaces:
- AIOC USB device for audio I/O (PyAudio) and PTT (HID GPIO)
- RadioCATClient for radio control (TCP to external th9800-cat.service)
- Relay controllers for alternative PTT and radio power button
- AudioProcessor for RX processing (gate/HPF/LPF)

This plugin owns all TH-9800 hardware. The gateway core just ticks busses
and delivers audio to sinks.

See docs/mixer-v2-design.md for architecture.
"""

from log_util import log_exc
import collections
import glob
import os
import struct
import subprocess
import threading
import time
import queue as _queue_mod

import numpy as np

from audio_util import AudioProcessor, HeardAudio, pcm_level
from cat_client import RadioCATClient
from ptt import RelayController, GPIORelayController
from plugins._base import (
    CAPABILITY_AUDIO_RX, CAPABILITY_AUDIO_TX, CAPABILITY_PTT,
    CAPABILITY_FREQUENCY, CAPABILITY_STATUS, CAPABILITY_CAT,
)


class _AplayStream:
    """TX output through aplay, used once the AIOC has come back from a crash.

    PortAudio only sees new cards after a full terminate/init, which would also
    kill the speaker stream that shares it.
    """

    def __init__(self, card, rate, channels, chunk):
        self._p = subprocess.Popen(
            ['aplay', '-q', '-D', f'hw:{card},0', '-f', 'S16_LE', '-r', str(rate),
             '-c', str(channels), '-t', 'raw', '--buffer-size', str(chunk * 4)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, bufsize=0)
        try:
            import fcntl
            # A default 64 KB pipe would hold 0.7 s of audio.
            fcntl.fcntl(self._p.stdin, fcntl.F_SETPIPE_SZ, 4096)
        except Exception:
            log_exc()

    def write(self, pcm):
        view = memoryview(pcm)
        while view:
            view = view[self._p.stdin.write(view):]

    def stop_stream(self):
        pass

    def close(self):
        self._p.kill()
        self._p.wait(timeout=2)
        self._p.stdin.close()


class _NoStream:
    """Stands in while the AIOC is missing."""

    def write(self, pcm):
        raise OSError('AIOC is not on USB')

    def stop_stream(self):
        pass

    close = stop_stream


class TH9800Plugin:
    """TH-9800 radio plugin — AIOC + CAT + relays.

    Audio path:
      RX: AIOC USB mic → PyAudio blocking read → _rx_reader_loop → get_audio()
      TX: put_audio() → PyAudio output stream → AIOC USB speaker → radio mic

    PTT methods (configurable):
      - 'aioc': AIOC HID GPIO (default) — requires RTS relay switching
      - 'relay': CH340 USB relay module
      - 'software': CAT TCP !ptt command

    Migrated to ``plugins/`` in Phase 2.B. The class is duck-typed against
    ``plugins._base.RadioPlugin`` — no inheritance from the legacy
    ``gateway_link.RadioPlugin`` (that base targets link-endpoint plugins
    running on remote hosts, not gateway-resident plugins).
    """

    # ── New plugin contract metadata ────────────────────────────────
    PLUGIN_ID = 'th9800'
    PLUGIN_NAME = 'TH-9800'
    CAPABILITIES = {
        CAPABILITY_AUDIO_RX, CAPABILITY_AUDIO_TX, CAPABILITY_PTT,
        CAPABILITY_FREQUENCY, CAPABILITY_STATUS, CAPABILITY_CAT,
    }

    # Backward-compat surface for code that still reads ``name`` or
    # ``capabilities`` (lowercase dict). Drop once all callers migrate.
    name = "th9800"
    capabilities = {
        "audio_rx": True,
        "audio_tx": True,
        "ptt": True,
        "frequency": True,
        "ctcss": False,
        "power": False,
        "rx_gain": False,
        "tx_gain": False,
        "smeter": False,
        "status": True,
    }

    # A TX write blocked this long, or this many failing in a row, means the
    # AIOC has hung without leaving the bus. One bus tick is 50 ms.
    TX_STALL_SECS = 2.0
    TX_ERROR_LIMIT = 5

    # AIOC health. Which USB device we opened ("path#devnum"; a crash and
    # re-enumeration changes devnum), and what still needs reopening.
    _aioc_id = None
    _aioc_watch = False
    _hid_stale = False
    _tx_reopen = False
    _tx_write_started = 0.0
    _tx_error_run = 0
    _aioc_losses = 0
    # Unkey retry schedule (see _ptt_guard_tick)
    _retry_at = 0.0
    _retry_n = 0
    _unkey_from_tot = False
    _guard_wake = None
    _guard_stop = False
    _guard_thread = None
    _radio_poll_at = 0.0
    _ptt_holds = None
    setup_busy = False      # gateway_setup is configuring the radio over CAT
    _failure_logged_at = 0.0

    def __init__(self):
        self._config = None
        self._gateway = None  # reference for VAD, calculate_audio_level, etc.

        # AIOC hardware
        self._aioc_device = None
        self._pyaudio = None
        self._input_stream = None
        self._output_stream = None
        self._aioc_available = False
        self._tx_queue = None           # TX audio queue for non-blocking writes
        # TX path instrumentation. put_audio() feeds a deque(maxlen=16) that
        # SILENTLY discards the oldest chunk when the writer thread falls
        # behind, and it bypasses BusManager._enqueue_sink, so aioc_tx never
        # appears in /sinkstats -- a stall or an overflow here was completely
        # invisible. A 50/50 mark-space stutter on 2026-08-22 could not be
        # attributed to starvation vs USB contention for exactly this reason.
        self._tx_enqueued = 0
        self._tx_drops = 0            # chunks displaced unsent by maxlen
        self._tx_written = 0
        self._tx_depth_max = 0
        self._tx_write_ms_max = 0.0   # worst single _output_stream.write()
        self._tx_write_ms_total = 0.0
        self._tx_write_errors = 0
        self._tx_drops_logged = False
        self._tx_thread = None

        # CAT control
        self._cat_client = None

        # Relay controllers
        self._relay_ptt = None
        self._relay_radio = None
        self._relay_charger = None

        # PTT state
        self._ptt_active = False
        self._ptt_method = 'aioc'
        self._ptt_channel = 3
        self._ptt_change_time = 0.0
        # Serialises the whole check-then-act + multi-step key sequence.
        # _set_ptt has four concurrent entry points (SoloBus PTT worker,
        # main-loop SDR rebroadcast, manual/web/MCP PTT, repeater bus ticks)
        # and the AIOC path is RTS-switch → HID-write → RTS-restore. Without
        # this, an interleaved key/unkey could leave RTS in Radio-Controlled
        # with the CAT drain paused (CAT dead until the next cycle) or apply
        # the OFF before a slow ON completed — a stuck transmitter.
        self._ptt_lock = threading.RLock()
        # Transmit time-out timer (PTT_TIMEOUT_SECONDS), built in setup().
        # Covers every keying path because they all end in _set_ptt.
        self._tot = None
        # Did the last applied PTT state actually reach the radio? Only the
        # software (CAT) path can currently tell; relay/AIOC report nothing.
        self._ptt_ok = True
        self._ptt_failures = 0
        self._ptt_last_error = ''

        # Audio processing
        self._processor = None

        # Bus compat
        self.enabled = True
        self.ptt_control = True
        self.priority = 1
        self.volume = 1.0
        self.duck = False  # not duckable — it's the primary radio
        self.muted = False
        self.tx_muted = False
        self.audio_level = 0
        self.heard = HeardAudio()
        self.tx_audio_level = 0
        self.audio_boost = 1.0
        self.tx_audio_boost = 1.0

        # Stream health (reader thread manages lifecycle)
        self._last_audio_capture_time = 0
        self._stream_restart_count = 0
        self._stream_trace = None  # set by gateway after setup

    def setup(self, config, gateway=None):
        """Initialize all TH-9800 hardware: AIOC, CAT, relays, audio streams."""
        if isinstance(config, dict):
            return False

        self._config = config
        self._gateway = gateway
        from gateway_link import PttTimeOutTimer
        self._tot = PttTimeOutTimer(getattr(config, 'PTT_TIMEOUT_SECONDS', 180),
                                    self._tot_expired)
        self._ptt_method = str(getattr(config, 'PTT_METHOD', 'aioc')).lower()
        self._ptt_channel = int(getattr(config, 'AIOC_PTT_CHANNEL', 3))

        # Audio processing
        self._processor = AudioProcessor("radio", config)
        self._sync_processor()

        # Initialize AIOC HID device
        self._init_aioc()

        # Initialize PyAudio and audio streams (simple blocking reader, no callback)
        have_audio = self._init_audio_streams()
        if not have_audio:
            if not getattr(config, 'ENABLE_CAT_CONTROL', False):
                print("  TH-9800: audio stream init failed")
                return False
            # There is a radio, just no AIOC yet. Run without it: CAT works,
            # keying is refused, and audio opens when the AIOC turns up.
            print("  TH-9800: no AIOC audio yet -- starting with CAT only")
            self._start_tx_writer(_NoStream())
            self._tx_reopen = True

        # Start RX reader thread
        # Small queue (3 chunks = 150ms) keeps latency tight.
        # Reader discards oldest on overflow, consumer always gets fresh audio.
        self._rx_queue = _queue_mod.Queue(maxsize=3)
        self._rx_queue_primed = False  # flush stale data on first consumer read
        self._rx_running = True
        self._rx_thread = threading.Thread(target=self._rx_reader_loop, daemon=True, name="TH9800-rx")
        self._rx_thread.start()
        print("  TH-9800: RX reader started")
        # Initialize CAT client
        self._init_cat()

        # Initialize relays
        self._init_relays()

        self._aioc_id = self._aioc_usb_id()
        self._aioc_watch = self._aioc_id is not None or not have_audio
        self._guard_wake = threading.Event()
        self._guard_thread = threading.Thread(target=self._ptt_guard_loop,
                                              daemon=True, name="TH9800-ptt-guard")
        self._guard_thread.start()
        return True

    def teardown(self):
        """Clean up all hardware resources."""
        # Stop RX reader
        self._rx_running = False

        # Unkey PTT
        if self.ptt_active:
            self._set_ptt(False)
        self._guard_stop = True
        if self._guard_wake:
            self._guard_wake.set()

        # Close CAT
        if self._cat_client:
            try:
                self._cat_client.close()
            except Exception:
                pass

        # Close relays
        for relay in [self._relay_ptt, self._relay_radio, self._relay_charger]:
            if relay:
                try:
                    relay.close()
                except Exception:
                    pass

        # Close audio streams
        for stream in [self._input_stream, self._output_stream]:
            if stream:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass

        # Close AIOC HID
        if self._aioc_device:
            try:
                self._aioc_device.close()
            except Exception:
                pass

        # Terminate PyAudio
        if self._pyaudio:
            try:
                self._pyaudio.terminate()
            except Exception:
                pass

    # -- Standard plugin interface --

    def get_audio(self, chunk_size=None):
        """Get RX audio from the blocking reader queue."""
        if not self.enabled or self.muted:
            return None, False

        # First consumer read: flush stale chunks that accumulated before
        # the BusManager started ticking.
        if not self._rx_queue_primed:
            self._rx_queue_primed = True
            _flushed = 0
            while self._rx_queue.qsize() > 1:
                try:
                    self._rx_queue.get_nowait()
                    _flushed += 1
                except _queue_mod.Empty:
                    break
            if _flushed:
                print(f"  [TH9800-RX] Flushed {_flushed} stale chunks from queue")

        data = None
        _qd = self._rx_queue.qsize()
        try:
            data = self._rx_queue.get_nowait()
        except _queue_mod.Empty:
            self.audio_level = max(0, int(self.audio_level * 0.7))
            _st = self._stream_trace
            if _st:
                _st.record('aioc_rx', 'queue_get', None, _qd, 'empty')
            return None, False

        # Level metering
        try:
            self.audio_level = pcm_level(data, self.audio_level)
        except Exception:
            log_exc()

        _st = self._stream_trace
        if _st:
            _st.record('aioc_rx', 'queue_get', data, _qd)

        return data, data is not None

    def put_audio(self, pcm):
        """Queue TX audio for non-blocking write to AIOC output stream."""
        if not self._output_stream or self.tx_muted or self._tx_queue is None:
            return
        try:
            # Apply TX boost from routing page slider
            if self.tx_audio_boost != 1.0:
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
                pcm = np.clip(arr * self.tx_audio_boost, -32768, 32767).astype(np.int16).tobytes()
            if self._config.OUTPUT_VOLUME != 1.0:
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
                pcm = np.clip(arr * self._config.OUTPUT_VOLUME, -32768, 32767).astype(np.int16).tobytes()
            # Queue for writer thread — never blocks the caller.
            # The drop has to be detected UP FRONT: a full deque displaces its
            # oldest element on append without telling anyone.
            _qd = len(self._tx_queue)
            if _qd >= self._tx_queue.maxlen:
                self._tx_drops += 1
                if not self._tx_drops_logged:
                    self._tx_drops_logged = True
                    print(f"  [TH-9800] TX queue full ({_qd}/{self._tx_queue.maxlen}) "
                          f"— dropping audio; the writer thread is not keeping up "
                          f"with the AIOC. Further drops are counted in "
                          f"tx_drops rather than logged.")
            if _qd > self._tx_depth_max:
                self._tx_depth_max = _qd
            self._tx_enqueued += 1
            self._tx_queue.append(pcm)
            _st = self._stream_trace
            if _st:
                _st.record('aioc_tx', 'queue_put', pcm, _qd)
            # TX level metering
            self.tx_audio_level = pcm_level(pcm, self.tx_audio_level)
        except Exception as e:
            if getattr(self._config, 'VERBOSE_LOGGING', False):
                print(f"  [TH-9800] TX write error: {e}")

    def _start_tx_writer(self, stream):
        self._output_stream = stream
        self._tx_queue = collections.deque(maxlen=16)
        self._tx_thread = threading.Thread(target=self._tx_writer_loop, daemon=True, name="TH9800-tx")
        self._tx_thread.start()

    def _tx_writer_loop(self):
        """Dedicated thread for writing TX audio to AIOC output stream.

        Decouples put_audio() from the blocking stream.write() so the main
        audio loop isn't stalled by USB I/O contention with the RX reader.
        """
        while self._output_stream:
            if self._tx_reopen:
                # Only this thread touches the stream: closing a PortAudio
                # stream under a blocked write() crashes the process.
                self._reopen_output()
                continue
            try:
                pcm = self._tx_queue.popleft()
            except IndexError:
                time.sleep(0.005)  # 5ms idle poll
                continue
            _st = self._stream_trace
            if _st:
                _st.record('aioc_tx', 'hw_write', pcm, len(self._tx_queue))
            _t0 = time.monotonic()
            self._tx_write_started = _t0
            try:
                try:
                    self._output_stream.write(pcm, exception_on_overflow=False)
                except TypeError:
                    self._output_stream.write(pcm)
                self._tx_written += 1
                self._tx_error_run = 0
            except Exception:
                self._tx_write_errors += 1
                self._tx_error_run += 1
                if self._aioc_watch and self._tx_error_run >= self.TX_ERROR_LIMIT:
                    self._tx_reopen = True
            self._tx_write_started = 0.0
            # Timed even on failure: a write that blocks and THEN raises is
            # exactly the USB-contention case worth seeing. The RX reader holds
            # the same hw: device via arecord and is not gated during PTT.
            _ms = (time.monotonic() - _t0) * 1000.0
            self._tx_write_ms_total += _ms
            if _ms > self._tx_write_ms_max:
                self._tx_write_ms_max = _ms

    def _reopen_output(self):
        """Replace the TX stream after the AIOC vanished. Writer thread only."""
        old, self._output_stream = self._output_stream, _NoStream()
        self._tx_queue.clear()      # belongs to a transmission that is over
        try:
            old.stop_stream()
            old.close()
        except Exception:
            pass
        card = self._find_alsa_card(
            str(getattr(self._config, 'AIOC_DEVICE_NAME', 'All-In-One')).lower())
        if card is None or self._aioc_usb_id() is None:
            time.sleep(0.5)         # _tx_reopen stays set: try again
            return
        try:
            self._output_stream = _AplayStream(
                card, self._config.AUDIO_RATE, self._config.AUDIO_CHANNELS,
                self._config.AUDIO_CHUNK_SIZE)
        except Exception as e:
            print(f"  [TH-9800] TX audio reopen failed: {e}")
            time.sleep(0.5)
            return
        self._tx_error_run = 0
        self._tx_reopen = False
        print(f"  [TH-9800] TX audio reopened on hw:{card},0")

    def execute(self, cmd):
        """Handle commands: ptt, mute, status, power_relay."""
        if not isinstance(cmd, dict):
            return {"ok": False, "error": "invalid command"}
        action = cmd.get('cmd', '')

        if action == 'ptt':
            state = bool(cmd.get('state', False))
            ok = self._set_ptt(state, owner=cmd.get('owner'))
            if ok is False:
                return {"ok": False, "ptt": self._ptt_active,
                        "error": self._ptt_last_error or 'PTT not confirmed'}
            return {"ok": True, "ptt": state}
        elif action == 'mute':
            self.muted = not self.muted
            return {"ok": True, "muted": self.muted}
        elif action == 'status':
            return {"ok": True, "status": self.get_status()}
        elif action == 'power_relay':
            return self._pulse_power_relay()
        return {"ok": False, "error": f"unknown command: {action}"}

    def get_status(self):
        """Return status dict."""
        d = {
            'plugin': self.name,
            'aioc_available': self._aioc_available,
            'ptt_active': self._ptt_active,
            'ptt_confirmed': self._ptt_ok,
            'ptt_failures': self._ptt_failures,
            'ptt_last_error': self._ptt_last_error,
            'ptt_method': self._ptt_method,
            'ptt': self.ptt_view(),
            'aioc_losses': self._aioc_losses,
            'audio_level': self.audio_level,
            'tx_audio_level': getattr(self, 'tx_audio_level', 0),
            'muted': self.muted,
            'stream_restarts': self._stream_restart_count,
            # TX path health. drops > 0 means audio was discarded before it
            # ever reached the radio; tx_write_ms_max in the tens of ms means
            # the AIOC write is stalling (one bus tick is 50 ms).
            'tx_enqueued': self._tx_enqueued,
            'tx_drops': self._tx_drops,
            'tx_written': self._tx_written,
            'tx_depth_max': self._tx_depth_max,
            'tx_depth_now': len(self._tx_queue) if self._tx_queue is not None else 0,
            'tx_write_ms_max': round(self._tx_write_ms_max, 2),
            'tx_write_ms_avg': round(
                self._tx_write_ms_total / self._tx_written, 3) if self._tx_written else 0.0,
            'tx_write_errors': self._tx_write_errors,
        }
        if self._cat_client:
            d['cat_connected'] = self._cat_client.connected
            d['cat_serial'] = getattr(self._cat_client, '_serial_connected', False)
            try:
                d.update(self._cat_client.get_radio_state())
            except Exception:
                log_exc()
        return d

    # -- Backward compat --

    @property
    def input_stream(self):
        return self._input_stream

    @property
    def ptt_active(self):
        """Keyed, or not yet known to have been released."""
        return self._ptt_active or not self._ptt_ok

    def ptt_view(self):
        """PTT for people: what we asked for AND what the radio says."""
        radio = getattr(self._cat_client, '_radio_tx', None) if self._cat_client else None
        if self._ptt_active:
            state = ('failed' if not self._ptt_ok else
                     {True: 'tx', False: 'dropped', None: 'unconfirmed'}[radio])
        elif not self._ptt_ok:
            state = 'stuck'
        else:
            state = 'elsewhere' if radio else 'idle'
        return {'on': self.ptt_active, 'radio': radio, 'state': state,
                'by': self._holds().holders('th9800'),
                'error': self._ptt_last_error}

    def ptt_on(self):
        self._set_ptt(True)

    def ptt_off(self):
        self._set_ptt(False)

    def check_watchdog(self):
        """No-op — stream lifecycle is fully managed by _rx_reader_loop."""
        pass

    def cleanup(self):
        self.teardown()

    # -- Internal: AIOC hardware init --

    def _init_aioc(self):
        """Open AIOC HID device for GPIO PTT."""
        try:
            import hid
            _vid = getattr(self._config, 'AIOC_VID', 0x1209)
            _pid = getattr(self._config, 'AIOC_PID', 0x7388)
            vid = int(str(_vid), 16) if isinstance(_vid, str) else int(_vid)
            pid = int(str(_pid), 16) if isinstance(_pid, str) else int(_pid)
            self._aioc_device = hid.Device(vid=vid, pid=pid)
            self._aioc_available = True
            self._hid_stale = False
            print(f"  TH-9800: AIOC HID opened ({self._aioc_device.product})")
        except Exception as e:
            print(f"  TH-9800: AIOC HID not found ({e})")
            self._aioc_device = None
            self._aioc_available = False

    def _aioc_usb_id(self):
        """'<sysfs path>#<devnum>' of the AIOC, or None if it is not on USB."""
        def read(path):
            try:
                with open(path) as fh:
                    return fh.read().strip()
            except OSError:
                return ''
        if self._aioc_id:       # still where it was? (cheap common case)
            path = self._aioc_id.rpartition('#')[0]
            num = read(path + '/devnum')
            if f'{path}#{num}' == self._aioc_id:
                return self._aioc_id
        def hex4(v):
            return f"{int(str(v), 16) if isinstance(v, str) else int(v):04x}"
        want = (hex4(getattr(self._config, 'AIOC_VID', 0x1209)),
                hex4(getattr(self._config, 'AIOC_PID', 0x7388)))
        for vid_file in glob.glob('/sys/bus/usb/devices/*/idVendor'):
            path = os.path.dirname(vid_file)
            if (read(vid_file), read(path + '/idProduct')) == want:
                num = read(path + '/devnum')
                if num:
                    return f'{path}#{num}'
        return None

    def _reopen_hid(self):
        """Drop a dead PTT handle and open the AIOC again. Needs _ptt_lock."""
        if self._aioc_device:
            try:
                self._aioc_device.close()
            except Exception:
                pass
        self._init_aioc()
        if self._gateway is not None:
            self._gateway.aioc_device = self._aioc_device
        return self._aioc_device is not None

    def _init_audio_streams(self):
        """Initialize PyAudio and open AIOC output stream.

        The input stream is opened by _rx_reader_loop which owns its
        full lifecycle (open, read, close, restart).  Only the output
        stream (gateway → radio mic) is opened here.
        """
        try:
            import pyaudio
            self._pyaudio = pyaudio.PyAudio()

            input_idx, output_idx = self._find_aioc_device()
            if input_idx is None:
                print("  TH-9800: AIOC audio device not found")
                return False

            rate = self._config.AUDIO_RATE
            channels = self._config.AUDIO_CHANNELS
            chunk = self._config.AUDIO_CHUNK_SIZE
            fmt = pyaudio.paInt16

            # Output stream (gateway → radio mic)
            self._output_stream = self._pyaudio.open(
                format=fmt, channels=channels, rate=rate,
                output=True, output_device_index=output_idx,
                frames_per_buffer=chunk)

            self._start_tx_writer(self._output_stream)

            # Input stream opened by reader thread — not here
            print(f"  TH-9800: Audio output opened (device {output_idx})")
            return True
        except Exception as e:
            print(f"  TH-9800: Audio init error: {e}")
            return False

    def _rx_reader_loop(self):
        """Read audio from AIOC via arecord subprocess (raw ALSA).

        WirePlumber disables the AIOC so PipeWire/PyAudio/sounddevice all
        read DC silence even when specifying hw:N,0.  The only reliable
        path is arecord which uses raw ALSA without the PipeWire ALSA plugin.

        This thread owns the subprocess lifecycle: start, read stdout, kill,
        restart.  The only interface to the rest of the system is self._rx_queue.
        """

        chunk_size = self._config.AUDIO_CHUNK_SIZE
        chunk_bytes = chunk_size * 2  # 16-bit mono
        rate = self._config.AUDIO_RATE
        channels = self._config.AUDIO_CHANNELS
        name_match = str(getattr(self._config, 'AIOC_DEVICE_NAME', 'All-In-One')).lower()
        _missing = False

        while self._rx_running:
            # ── Phase 1: Find ALSA device and start arecord ──
            proc = None
            alsa_card = self._find_alsa_card(name_match)
            if alsa_card is None:
                if not _missing:
                    _missing = True
                    print("  [TH9800-RX] AIOC not found in /proc/asound/cards — checking every 5s")
                time.sleep(5)
                continue
            _missing = False

            alsa_dev = f"hw:{alsa_card},0"
            try:
                proc = subprocess.Popen(
                    ['arecord', '-D', alsa_dev, '-f', 'S16_LE',
                     '-r', str(rate), '-c', str(channels), '-t', 'raw',
                     '--buffer-size', str(chunk_size * 4)],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._input_stream = proc  # expose for is_active() checks
                self._stream_restart_count += 1
                print(f"  [TH9800-RX] arecord opened on {alsa_dev} pid={proc.pid} (restart #{self._stream_restart_count})")
            except Exception as e:
                print(f"  [TH9800-RX] Failed to start arecord on {alsa_dev}: {e} — retrying in 2s")
                time.sleep(2)
                continue

            # ── Phase 2: Read loop — read fixed-size chunks from stdout ──
            _consecutive_errors = 0
            while self._rx_running:
                try:
                    data = proc.stdout.read(chunk_bytes)
                    if not data or len(data) == 0:
                        break  # arecord died

                    self._last_audio_capture_time = time.time()
                    _consecutive_errors = 0

                    chunk = data
                    if len(chunk) < chunk_bytes:
                        chunk = chunk + b'\x00' * (chunk_bytes - len(chunk))

                    _st = self._stream_trace
                    if _st:
                        _st.record('aioc_rx', 'arecord_read', chunk)

                    # Track level on RAW audio (before processing)
                    # Apply audio processing (HPF, gate, etc.)
                    if self._processor:
                        chunk = self._processor.process(chunk)

                    # Compute level AFTER processing so gate squelches noise to zero
                    try:
                        self.audio_level = pcm_level(chunk, self.audio_level)
                        self.heard.note(self.audio_level)
                    except Exception:
                        log_exc()

                    if _st:
                        _st.record('aioc_rx', 'post_proc', chunk)

                    # Queue for get_audio()
                    _qd = self._rx_queue.qsize()
                    _overflow = False
                    try:
                        self._rx_queue.put_nowait(chunk)
                    except _queue_mod.Full:
                        _overflow = True
                        try:
                            self._rx_queue.get_nowait()
                        except _queue_mod.Empty:
                            pass
                        try:
                            self._rx_queue.put_nowait(chunk)
                        except _queue_mod.Full:
                            pass

                    if _st:
                        _st.record('aioc_rx', 'queue_put', chunk, _qd,
                                   'overflow' if _overflow else '')

                except Exception as e:
                    _consecutive_errors += 1
                    if _consecutive_errors <= 3:
                        print(f"  [TH9800-RX] Read error: {e} [{_consecutive_errors}]")
                    if _consecutive_errors >= 5:
                        print(f"  [TH9800-RX] {_consecutive_errors} consecutive errors — killing arecord")
                        break
                    time.sleep(0.1)

            # ── Phase 3: Kill arecord and retry ──
            self._input_stream = None
            if proc:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
            if self._rx_running:
                print("  [TH9800-RX] arecord stopped — reopening in 1s")
                time.sleep(1)

    def _find_aioc_device(self):
        """Find AIOC audio device indices.

        WirePlumber disables the AIOC (99-disable-loopback.conf) so
        PipeWire/PyAudio can't see it by name.  We scan /proc/asound/cards
        for the ALSA card number, then match PyAudio devices by 'hw:N'.
        Falls back to PyAudio name search if ALSA scan fails.
        """
        if not self._pyaudio:
            return None, None
        name_match = str(getattr(self._config, 'AIOC_DEVICE_NAME', 'All-In-One')).lower()

        # Pass 1: find ALSA card number from /proc/asound/cards.
        # This is the reliable path — immune to PipeWire/WirePlumber state.
        alsa_card = self._find_alsa_card(name_match)
        if alsa_card is not None:
            hw_prefix = f"(hw:{alsa_card},"
            for i in range(self._pyaudio.get_device_count()):
                try:
                    info = self._pyaudio.get_device_info_by_index(i)
                    if hw_prefix in info.get('name', ''):
                        print(f"  [TH9800] AIOC found: ALSA card {alsa_card} → PyAudio device {i}: {info['name']}")
                        return i, i
                except Exception:
                    continue
            # hw: device not in PyAudio list — reinitialize to force rescan
            try:
                import pyaudio as _pa_mod
                self._pyaudio.terminate()
                self._pyaudio = _pa_mod.PyAudio()
                print(f"  [TH9800] PyAudio reinitialized — rescanning for AIOC hw:{alsa_card}")
                for i in range(self._pyaudio.get_device_count()):
                    try:
                        info = self._pyaudio.get_device_info_by_index(i)
                        if hw_prefix in info.get('name', '') or name_match in info.get('name', '').lower():
                            print(f"  [TH9800] AIOC found after rescan → device {i}: {info['name']}")
                            return i, i
                    except Exception:
                        continue
            except Exception as e:
                print(f"  [TH9800] PyAudio reinit failed: {e}")

        # Pass 2: fallback — PyAudio name search (works if WirePlumber hasn't disabled it)
        for i in range(self._pyaudio.get_device_count()):
            try:
                info = self._pyaudio.get_device_info_by_index(i)
                if name_match in info.get('name', '').lower():
                    return i, i
            except Exception:
                continue

        return None, None

    @staticmethod
    def _find_alsa_card(name_match):
        """Find ALSA card number by scanning /proc/asound/cards."""
        try:
            with open('/proc/asound/cards') as f:
                for line in f:
                    if name_match in line.lower():
                        # Line format: " 2 [AllInOneCable  ]: USB-Audio - ..."
                        card_num = line.strip().split()[0]
                        if card_num.isdigit():
                            return int(card_num)
        except Exception:
            log_exc()
        return None

    # -- Internal: CAT client --

    def _init_cat(self):
        """Connect to TH-9800 CAT TCP server."""
        if not getattr(self._config, 'ENABLE_CAT_CONTROL', False):
            return
        try:
            host = str(getattr(self._config, 'CAT_HOST', 'localhost'))
            port = int(getattr(self._config, 'CAT_PORT', 9800))
            password = str(getattr(self._config, 'CAT_PASSWORD', ''))
            verbose = getattr(self._config, 'VERBOSE_LOGGING', False)
            self._cat_client = RadioCATClient(host, port, password, verbose=verbose)
            if self._cat_client.connect():
                print(f"  TH-9800: CAT connected ({host}:{port})")
            else:
                print(f"  TH-9800: CAT connection failed -- will keep trying")
                self._cat_client._open_serial = True
                self._cat_client.retry_in_background()
            self._cat_client.start_background_drain()
        except Exception as e:
            print(f"  TH-9800: CAT error: {e}")
            self._cat_client = None

    # -- Internal: relay controllers --

    def _init_relays(self):
        """Initialize relay controllers for PTT, radio power, charger."""
        # PTT relay (alternative to AIOC GPIO). PTT_METHOD = relay is the
        # documented switch; ENABLE_PTT_RELAY (in no schema or form) used to be
        # the only one, so choosing 'relay' on the form never opened the relay
        # and every key-up silently did nothing. It is still honoured.
        if self._ptt_method == 'relay' or getattr(self._config, 'ENABLE_PTT_RELAY', False):
            try:
                device = str(self._config.PTT_RELAY_DEVICE)
                baud = int(getattr(self._config, 'PTT_RELAY_BAUD', 9600))
                self._relay_ptt = RelayController(device, baud)
                self._relay_ptt.open()
                print(f"  TH-9800: PTT relay on {device}")
            except Exception as e:
                print(f"  TH-9800: PTT relay error: {e}")

        # Radio power button relay
        if getattr(self._config, 'ENABLE_RELAY_RADIO', False):
            try:
                device = str(self._config.RELAY_RADIO_DEVICE)
                baud = int(getattr(self._config, 'RELAY_RADIO_BAUD', 9600))
                self._relay_radio = RelayController(device, baud)
                self._relay_radio.open()
                print(f"  TH-9800: Radio power relay on {device}")
            except Exception as e:
                print(f"  TH-9800: Radio relay error: {e}")

        # Charger relay (GPIO or serial)
        if getattr(self._config, 'ENABLE_RELAY_CHARGER', False):
            try:
                # The form sets RELAY_CHARGER_CONTROL (gpio|serial) and
                # CHARGER_RELAY_GPIO; this used to read RELAY_CHARGER_GPIO, a
                # name in no schema, so both were ignored. The old name still
                # wins when a config file sets it.
                gpio = getattr(self._config, 'RELAY_CHARGER_GPIO', None)
                if not gpio and str(self._config.RELAY_CHARGER_CONTROL).strip().lower() == 'gpio':
                    gpio = self._config.CHARGER_RELAY_GPIO
                if gpio not in (None, ''):
                    self._relay_charger = GPIORelayController(int(gpio))
                else:
                    device = str(self._config.RELAY_CHARGER_DEVICE)
                    baud = int(getattr(self._config, 'RELAY_CHARGER_BAUD', 9600))
                    self._relay_charger = RelayController(device, baud)
                self._relay_charger.open()
                print(f"  TH-9800: Charger relay ready")
            except Exception as e:
                print(f"  TH-9800: Charger relay error: {e}")

    # -- Internal: PTT --

    def _tot_expired(self, _key):
        print(f"  [TH9800] PTT time-out ({self._tot.limit:g}s) -- forcing unkey")
        self._force_unkey(f'time-out after {self._tot.limit:g}s', _from_tot=True)

    def _force_unkey(self, why, _from_tot=False):
        """Unkey on our own initiative, and tell the gateway it happened."""
        self._set_ptt(False, _from_tot=_from_tot)
        self._ptt_last_error = f'unkeyed: {why}'
        gw = self._gateway
        if gw is not None and (getattr(gw, '_ptt_radio', None) or 'th9800') == 'th9800':
            # Otherwise the manual-PTT key still thinks it is on and the next
            # press "releases" a radio that is already released.
            gw.ptt_active = False
            gw.manual_ptt_mode = False
            try:
                import metrics as _m
                _m.bus_ptt_active.labels(bus='th9800').set(0)
            except Exception:
                log_exc()

    def _holds(self):
        if self._ptt_holds is None:
            from gateway_link import PttHolds
            self._ptt_holds = PttHolds()
        return self._ptt_holds

    def _set_ptt(self, state_on, _from_tot=False, owner=None):
        """Key/unkey using configured PTT method.

        *owner* names a bus. Its release leaves the radio keyed while an
        operator or another bus is holding; a release with no owner (a person,
        the time-out, a fault) always unkeys. See PttHolds.

        Serialised on _ptt_lock: the check-then-act on _ptt_active plus the
        multi-step AIOC sequence must not interleave between the several
        threads that key this radio (see _ptt_lock in __init__). Callers are
        all off-tick or already tolerant of the 150-600ms this can take.

        An unkey that fails stays owed: _ptt_guard_tick retries it until it
        gets through, and the time-out timer keeps running until then.
        """
        _tot = getattr(self, '_tot', None)
        with self._ptt_lock:
            if state_on:
                fault = None if self._ptt_active else (
                    'radio is still being set up after the restart' if self.setup_busy
                    else self._aioc_fault())
                if fault:
                    self._note_ptt_failure(True, fault)
                    return False
                if _tot is not None and not _tot.allow_key('th9800'):
                    self._ptt_last_error = 'locked after the time-out: release, then key again'
                    return False  # timed out and still held: stay unkeyed
                self._holds().key('th9800', owner)
            elif not self._holds().release('th9800', owner):
                return True
            # Skip the no-op only when the state we are already in actually
            # REACHED the radio. After a failure, repeating the same request
            # must retry rather than return "already there" -- that guard is
            # how the CAT server's own stale mirror silently swallowed keys.
            if state_on == self._ptt_active and self._ptt_ok:
                if not state_on and not _from_tot and _tot is not None:
                    _tot.released('th9800')
                return True
            first_try = state_on or self._ptt_active
            if self._ptt_method == 'relay':
                ok = self._ptt_via_relay(state_on)
            elif self._ptt_method == 'software':
                ok = self._ptt_via_software(state_on)
            else:
                ok = self._ptt_via_aioc(state_on)
            # None = the method can't tell; only False is a known failure.
            self._ptt_ok = True if ok is None else bool(ok)
            # _ptt_active tracks what we ASKED for, and is updated even when
            # the key failed: the unkey that follows must always be attempted.
            # "Not active, not ok" is an unkey still owed, see ptt_active.
            self._ptt_active = state_on
            self._ptt_change_time = time.monotonic()
            if self._ptt_ok:
                self._ptt_last_error = ''
            if not state_on:
                if first_try:
                    self._retry_n = 0
                    self._unkey_from_tot = _from_tot
                if self._ptt_ok:
                    if _tot is not None and not (_from_tot or self._unkey_from_tot):
                        _tot.released('th9800')
                else:
                    self._retry_at = time.monotonic() + min(0.25 * 2 ** self._retry_n, 5.0)
                    self._retry_n += 1
            if self._guard_wake is not None:
                self._guard_wake.set()
            return self._ptt_ok

    # -- Internal: PTT guard --

    def _aioc_fault(self):
        """Why the AIOC can't carry a transmission right now, or None."""
        if not self._aioc_watch:
            return None
        if self._aioc_usb_id() is None:
            return 'AIOC is not on USB'
        started = self._tx_write_started
        if started and time.monotonic() - started > self.TX_STALL_SECS:
            return 'AIOC audio is stuck'
        return None

    def _ptt_guard_loop(self):
        """Watches the AIOC and finishes unkeys that failed."""
        while not self._guard_stop:
            self._guard_wake.wait(0.2 if self.ptt_active else 1.0)
            self._guard_wake.clear()
            if self._guard_stop:
                return
            try:
                self._ptt_guard_tick()
            except Exception:
                log_exc()
            if self.ptt_active:
                time.sleep(0.05)

    def _ptt_guard_tick(self):
        now = time.monotonic()
        fault = None
        if self._aioc_watch:
            usb = self._aioc_usb_id()
            if usb != self._aioc_id:
                if self._aioc_id is not None:
                    self._aioc_losses += 1
                    fault = 'AIOC dropped off USB'
                print(f"  [TH-9800] AIOC {'lost' if usb is None else 'is back'} on USB "
                      f"({self._aioc_id} -> {usb})")
                self._aioc_id = usb
                self._hid_stale = self._tx_reopen = True
            fault = fault or self._aioc_fault()
            if not fault and self._tx_error_run >= self.TX_ERROR_LIMIT:
                fault = 'AIOC is refusing TX audio'
        if fault and self._ptt_active:
            # Whichever way it is keyed: no AIOC means no audio, so staying
            # keyed is a dead carrier at best and an unkeyable radio at worst.
            print(f"  [TH-9800] {fault} while keyed -- forcing unkey")
            self._force_unkey(fault)
        elif not self._ptt_active and not self._ptt_ok and now >= self._retry_at:
            with self._ptt_lock:
                if not self._ptt_active and not self._ptt_ok:   # not re-keyed meanwhile
                    if self._set_ptt(False):
                        print("  [TH-9800] PTT release got through on retry")
        if self._hid_stale and self._aioc_id is not None:
            with self._ptt_lock:
                if not self._ptt_active:
                    self._reopen_hid()
        if (self._ptt_active and self._ptt_method == 'aioc' and self._cat_client
                and now >= self._radio_poll_at):
            # The drain is paused during an AIOC key, so ask.
            self._radio_poll_at = now + 1.0
            with self._ptt_lock:
                if self._ptt_active:
                    self._cat_client.query_radio_tx()

    def _hid_ptt(self, state_on, reopen=True):
        """Write the AIOC PTT line. True if the AIOC took it."""
        bit = 1 << (self._ptt_channel - 1)
        data = struct.pack("<BBBBB", 0, 0, bit if state_on else 0, bit, 0)
        for attempt in (1, 2):
            if self._aioc_device and not self._hid_stale:
                try:
                    self._aioc_device.write(data)
                    return True
                except Exception as e:
                    print(f"  [TH-9800] PTT AIOC {'key' if state_on else 'unkey'} failed: {e}")
            if attempt == 2 or not reopen or not self._reopen_hid():
                return False
        return False

    def _ptt_via_aioc(self, state_on):
        """PTT via AIOC HID GPIO with RTS relay switching.

        RTS drives a relay that connects the radio's TX serial line to either
        the USB dongle (USB Controlled — CAT works) or the radio front panel
        (Radio Controlled — required for AIOC PTT to key at all). Key-on
        switches to Radio Controlled and pauses the CAT drain; unkey restores
        both, on every path.

        The relay is also the way out when the AIOC has crashed with its PTT
        line stuck on: once the serial line is back on USB the radio no longer
        hears the front panel, and a CAT release unkeys it.
        """
        if state_on:
            if self._cat_client:
                self._cat_client._pause_drain()
                try:
                    self._cat_client.set_rts(False)  # Radio Controlled
                except Exception as e:
                    print(f"  [TH-9800] RTS switch failed: {e}")
            if self._hid_ptt(True):
                return True
            # It may have keyed and died before answering, so release properly
            # rather than assuming we are not transmitting.
            self._note_ptt_failure(True, 'AIOC did not take the key command')
            self._ptt_via_aioc(False)
            return False

        hid_ok = self._hid_ptt(False, reopen=False)
        cat_ok = None
        if self._cat_client:
            self._restore_cat_rts()
            cat_ok = self._ptt_via_software(False)
        if not hid_ok:
            # Off before the relay next goes to the front panel, or that alone
            # would key the radio.
            hid_ok = self._hid_ptt(False)
        radio = getattr(self._cat_client, '_radio_tx', None) if self._cat_client else None
        if cat_ok or (hid_ok and radio is not True):
            return True
        self._note_ptt_failure(False, 'TRANSMITTER MAY STILL BE KEYED')
        return False

    def _restore_cat_rts(self):
        """Hand the serial relay back to USB Controlled and resume CAT drain.

        Safe to call when CAT is absent or already restored.
        """
        if not self._cat_client:
            return
        try:
            self._cat_client.set_rts(True)  # USB Controlled
        except Exception as e:
            print(f"  [TH-9800] RTS restore failed: {e}")
        finally:
            self._cat_client._drain_paused = False

    def _ptt_via_relay(self, state_on):
        """PTT via CH340 USB relay."""
        if not self._relay_ptt:
            return None
        # The relay keys through the front panel, like the AIOC does, so the
        # serial line has to be in Radio Controlled for the duration.
        if state_on and self._cat_client:
            self._cat_client._pause_drain()
            try:
                self._cat_client.set_rts(False)
            except Exception as e:
                print(f"  [TH-9800] RTS switch failed: {e}")
        ok = self._relay_ptt.set_state(state_on)
        if not state_on or ok is False:
            self._restore_cat_rts()
        if ok is False:
            self._note_ptt_failure(state_on, 'PTT relay did not answer')
            return False
        return None

    def _ptt_via_software(self, state_on):
        """PTT via CAT TCP !ptt command. Returns True only if the radio agreed.

        The reply used to be thrown away, so a key that never happened was
        indistinguishable from one that did: _set_ptt marked the radio keyed,
        execute() returned {"ok": True}, and the dashboard, /status and MCP all
        reported a transmission that did not exist. The server has plenty to
        say -- "serial not connected" when the FTDI link is down (which RF
        ingress on 2m does to this radio), or the resulting PTT state -- and
        none of it was being read.

        The reply is echoed, e.g. `CMD{ptt[off]} radio=False False`, so the state is the
        LAST whitespace token; the echo itself contains "on"/"off" and must not
        be matched on.
        """
        if not self._cat_client:
            self._note_ptt_failure(state_on, 'no CAT client')
            return False
        try:
            resp = self._cat_client.ptt(state_on)
        except Exception as e:
            self._note_ptt_failure(state_on, f'CAT error: {e}')
            return False

        if not resp:
            self._note_ptt_failure(state_on, 'no reply from CAT server')
            return False
        if 'serial not connected' in resp.lower():
            self._note_ptt_failure(state_on, 'serial not connected')
            return False
        token = resp.strip().split()[-1].strip().lower()
        if token not in ('true', 'false'):
            self._note_ptt_failure(state_on, f'unparsable reply: {resp!r}')
            return False
        if (token == 'true') != bool(state_on):
            # The CAT server waits for the radio's own TX icon and resends
            # before it answers, so this is the radio's word, not a mirror.
            if 'radio controlled' in resp.lower():
                self._note_ptt_failure(
                    state_on, 'relay is in Radio Controlled (press Toggle RTS)')
                return False
            self._note_ptt_failure(
                state_on, f'radio reports PTT={token}, asked for {state_on}')
            return False
        self._ptt_last_error = ''
        return True

    def _note_ptt_failure(self, state_on, why):
        """Record and log a PTT that did not reach the radio."""
        self._ptt_failures += 1
        error = f"{'key' if state_on else 'unkey'}: {why}"
        # A bus retries a failed key every second; say it once, then now and then.
        now = time.monotonic()
        if error != self._ptt_last_error or now - self._failure_logged_at > 15:
            self._failure_logged_at = now
            print(f"  [TH-9800] PTT {'ON' if state_on else 'OFF'} FAILED — {why} "
                  f"(failures={self._ptt_failures})")
        self._ptt_last_error = error

    def _pulse_power_relay(self):
        """Momentary pulse on radio power relay."""
        if not self._relay_radio:
            return {"ok": False, "error": "no radio relay"}
        try:
            self._relay_radio.set_state(True)
            time.sleep(0.5)
            self._relay_radio.set_state(False)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- Internal: processing sync --

    def _sync_processor(self):
        """Sync config flags into the AudioProcessor."""
        if not self._processor or not self._config:
            return
        p = self._processor
        p.enable_noise_gate = getattr(self._config, 'ENABLE_NOISE_GATE', True)
        p.gate_threshold = getattr(self._config, 'NOISE_GATE_THRESHOLD', -50)
        p.gate_attack = getattr(self._config, 'NOISE_GATE_ATTACK', 0.01)
        p.gate_release = getattr(self._config, 'NOISE_GATE_RELEASE', 0.1)
        p.enable_hpf = getattr(self._config, 'ENABLE_HIGHPASS_FILTER', True)
        p.hpf_cutoff = getattr(self._config, 'HIGHPASS_CUTOFF_FREQ', 300)
        p.enable_lpf = getattr(self._config, 'ENABLE_LOWPASS_FILTER', False)
        p.lpf_cutoff = getattr(self._config, 'LOWPASS_CUTOFF_FREQ', 3000)

