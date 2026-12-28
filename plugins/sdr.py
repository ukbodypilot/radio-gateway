"""SDR Plugin — RSPduo dual tuner as a single plugin.

Consolidates SDRSource/PipeWireSDRSource (audio capture), RTLAirbandManager
(tuning/process control), and per-tuner AudioProcessor instances into one
self-contained plugin.

The RSPduo dual tuner appears as a single source to the bus system. Internal
master/slave ducking ensures the master tuner's audio takes priority.

See docs/mixer-v2-design.md for architecture.
"""

from log_util import log_exc
import json
import os
import queue as _queue_mod
import subprocess
import threading
import time

import numpy as np

from audio_bus import check_signal_instant, mix_audio_streams
from audio_util import AudioProcessor, rms_to_level, settle_filter_state, update_level
from plugins._base import (
    CAPABILITY_AUDIO_RX, CAPABILITY_FREQUENCY, CAPABILITY_STATUS,
)


# ---------------------------------------------------------------------------
# Sample rates that rtl_airband can turn into 16 kHz NFM audio without drops
# ---------------------------------------------------------------------------

# rtl_airband steps round(sample_rate / 16000) input samples per audio sample
# (rtl_airband.cpp bps). If the ratio isn't a whole number, the audio comes
# out at the wrong rate -- 1 MS/s gives 15873 Hz, 500 kS/s 16129 Hz -- and
# the gateway's buffer slowly empties (drops) or overfills (chops).
_RTL_AIRBAND_WAVE_RATE = 16000

# What SoapySDRPlay3 accepts (Settings.cpp getInputSampleRateAndDecimation):
# dual tuner only 62.5k-2M in powers of two; single tuner adds 96/192/384/768k
# (zero-IF) and anything from 2 to 10.66 MS/s.
_DRIVER_FIXED_RATES_SINGLE = (62500, 96000, 125000, 192000, 250000, 384000,
                              500000, 768000, 1000000, 2000000)
_DRIVER_FIXED_RATES_DUAL = (62500, 125000, 250000, 500000, 1000000, 2000000)


def parse_hhmm(value):
    """'HH:MM' -> (h, m), or None for empty / malformed (= feature off)."""
    try:
        h, m = (int(x) for x in str(value).strip().split(':'))
    except (ValueError, TypeError):
        return None
    if 0 <= h < 24 and 0 <= m < 60:
        return h, m
    return None


def daily_restart_due(now, hhmm, last_date):
    """True once per local day, from HH:MM onwards, if not yet done today.

    `now` is a datetime, `hhmm` a (h, m) tuple, `last_date` the date of the
    last scheduled restart (or None). A gateway started after HH:MM does
    not restart straight away: setup() seeds last_date with today.
    """
    if hhmm is None or last_date == now.date():
        return False
    return (now.hour, now.minute) >= hhmm


def _rate_hz(mhz):
    return int(round(float(mhz) * 1e6))


def sample_rate_problem(mhz, single=True):
    """None if `mhz` is a rate the driver accepts and that divides evenly
    into rtl_airband's 16 kHz audio; otherwise a human-readable reason."""
    try:
        hz = _rate_hz(mhz)
    except (TypeError, ValueError):
        return f'invalid sample rate: {mhz!r}'
    if single:
        ok = hz in _DRIVER_FIXED_RATES_SINGLE or 2000000 <= hz <= 10660000
    else:
        ok = hz in _DRIVER_FIXED_RATES_DUAL
    if not ok:
        return f'{hz / 1e6:g} MS/s is not supported by the SDRplay driver in {"single" if single else "dual"}-tuner mode'
    if hz % _RTL_AIRBAND_WAVE_RATE:
        # C round(): halves go away from zero (Python's round() would give 62 for 62.5)
        real = hz / int(hz / _RTL_AIRBAND_WAVE_RATE + 0.5)
        return (f'{hz / 1e6:g} MS/s does not divide evenly into 16 kHz audio '
                f'(rtl_airband would produce {real:.0f} Hz), which causes audio drops')
    if hz != 2000000:
        # Everything else that divides evenly is zero-IF.  Measured 2026-11-05
        # on the RSPduo: at 384 kS/s both channels read ~-75 dBFS against
        # ~-33 at 2 MS/s low-IF, so the squelch never opened and no audio came
        # out (768k the same).  Cause unproven; refuse until one is verified.
        return (f'{hz / 1e6:g} MS/s is zero-IF, which gave no audio on this RSPduo '
                f'(channel levels ~42 dB down); use 2.0 MS/s')
    return None


# ---------------------------------------------------------------------------
# _VoiceFilter — steep HPF/LPF on a tuner's demodulated audio
# ---------------------------------------------------------------------------

class _VoiceFilter:
    """Butterworth band-limit for one tuner's audio (int16 mono in/out).

    rtl_airband's own `lowpass`/`highpass` options are only handed to the
    LAME MP3 encoder (output.cpp airlame_init) -- its PulseAudio output,
    which is what the gateway reads, is never filtered.  So the LPF/HPF
    fields on the SDR page are applied here instead.

    LPF is 4th-order (24 dB/oct), HPF 2nd-order (12 dB/oct).  A cutoff of 0
    disables that side.  Filter state carries across chunks.
    """

    LPF_ORDER = 4
    HPF_ORDER = 2

    def __init__(self, rate):
        self.rate = rate
        self.spec = None        # (highpass_hz, lowpass_hz) currently built
        self._sos = None
        self._zi = None
        self.rebuilds = 0       # instrumentation: times the filter was (re)designed
        self.errors = 0

    def _build(self, spec):
        from scipy.signal import butter, sosfilt_zi
        hp, lp = spec
        nyq = self.rate / 2.0
        parts = []
        if lp and 0 < lp < nyq * 0.98:
            parts.append(butter(self.LPF_ORDER, lp, 'lowpass', fs=self.rate, output='sos'))
        if hp and 0 < hp < nyq * 0.5:
            parts.append(butter(self.HPF_ORDER, hp, 'highpass', fs=self.rate, output='sos'))
        self.spec = spec
        self.rebuilds += 1
        if not parts:
            self._sos = self._zi = None
            return
        self._sos = np.vstack(parts)
        self._zi = sosfilt_zi(self._sos) * 0.0

    def describe(self):
        if self._sos is None or not self.spec:
            return 'off'
        hp, lp = self.spec
        return f'{int(hp) if hp else 0}-{int(lp) if lp else 0} Hz'

    def process(self, arr, spec):
        """Filter int16/float samples. Returns int16 array."""
        try:
            if spec != self.spec:
                self._build(spec)
            if self._sos is None or len(arr) == 0:
                return arr
            from scipy.signal import sosfilt
            y, self._zi = sosfilt(self._sos, arr.astype(np.float64), zi=self._zi)
            settle_filter_state(self._zi)
            return np.clip(y, -32768, 32767).astype(np.int16)
        except Exception:
            self.errors += 1
            log_exc()
            return arr


# ---------------------------------------------------------------------------
# _TunerCapture — internal audio plumbing for one PipeWire tuner
# ---------------------------------------------------------------------------

class _TunerCapture:
    """Audio capture for a single PipeWire tuner stream.

    Runs a parec subprocess reading from a PipeWire monitor, queues chunks,
    and provides processed mono PCM via get_chunk().
    """

    def __init__(self, name, config, sink_name, processor, filter_spec=None):
        self.name = name
        # Callable -> (highpass_hz, lowpass_hz), read each chunk so a new
        # setting takes effect on the next Apply without recreating the tuner.
        self._filter_spec = filter_spec
        self.config = config
        self._pw_sink_name = sink_name
        self.processor = processor
        self.audio_level = 0
        self.muted = False
        self.enabled = True
        # Bus compat — allows direct registration as a source node
        self.ptt_control = True
        self.duck = config.SDR_DUCK
        self.priority = 2
        self.sdr_priority = 1
        self.volume = 1.0
        self._parec_proc = None
        self._reader_thread = None
        self._reader_running = False
        self._chunk_queue = _queue_mod.Queue(maxsize=16)
        self._stream_trace = None  # set by gateway

        self._audio_rate = config.AUDIO_RATE
        self._chunk_size = config.AUDIO_CHUNK_SIZE
        self._chunk_bytes = self._chunk_size * 2 * 2  # stereo 16-bit = 4 bytes/sample
        self.voice_filter = _VoiceFilter(self._audio_rate)
        # Diagnostics
        self._overflows = 0
        self._underruns = 0
        self._last_get_time = 0.0
        self._get_gaps = []  # recent gaps > 60ms
        # Browser PCM monitor tap (SDR1/SDR2 buttons, see pcm_taps.py). The
        # tap follows the BUS this tuner is routed to: the bus manager sends
        # that bus's processed output (HPF/LPF/denoise/AGC) to
        # the browser, so the routing-page processing buttons are audible.
        self.pcm_tap = False
        self.tap_from_bus = True
        self.tap_bus = None            # bus id the tap last followed (status)
        self.tap_chunks = 0            # chunks handed to the tap (status)

    def setup(self):
        """Start parec subprocess and reader thread. Returns True on success."""
        monitor_name = f"{self._pw_sink_name}.monitor"

        # Verify monitor exists, auto-create sink if missing
        try:
            result = subprocess.run(['pactl', 'list', 'short', 'sources'],
                                    capture_output=True, text=True, timeout=5)
            if monitor_name not in result.stdout:
                print(f"[{self.name}] PipeWire monitor '{monitor_name}' not found, creating sink...")
                create_result = subprocess.run([
                    'pw-cli', 'create-node', 'adapter',
                    '{ factory.name=support.null-audio-sink'
                    f' node.name={self._pw_sink_name}'
                    ' media.class=Audio/Sink'
                    ' object.linger=true'
                    ' audio.position=[FL,FR] }'
                ], capture_output=True, text=True, timeout=5)
                if create_result.returncode != 0:
                    print(f"[{self.name}] Failed to create sink: {create_result.stderr.strip()}")
                    return False
                time.sleep(1)
                result = subprocess.run(['pactl', 'list', 'short', 'sources'],
                                        capture_output=True, text=True, timeout=5)
                if monitor_name not in result.stdout:
                    print(f"[{self.name}] Sink created but monitor still not found")
                    return False
                print(f"[{self.name}] Sink '{self._pw_sink_name}' created")
        except Exception as e:
            print(f"[{self.name}] Failed to check PipeWire sources: {e}")
            return False

        # Start parec
        try:
            self._parec_proc = subprocess.Popen([
                'parec',
                '--device=' + monitor_name,
                '--format=s16le',
                '--rate=' + str(self._audio_rate),
                '--channels=2',
                '--latency-msec=50',
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except FileNotFoundError:
            print(f"[{self.name}] parec not found")
            return False
        except Exception as e:
            print(f"[{self.name}] Failed to start parec: {e}")
            return False

        # Reader thread
        self._reader_running = True
        self._reader_thread = threading.Thread(
            target=self._reader_loop, daemon=True, name=f"{self.name}-reader")
        self._reader_thread.start()

        # Wait for first data
        deadline = time.monotonic() + 2.0
        while self._chunk_queue.qsize() < 2 and time.monotonic() < deadline:
            time.sleep(0.01)

        if self._chunk_queue.qsize() > 0:
            print(f"[{self.name}] PipeWire capture active (monitor: {monitor_name})")
            return True
        else:
            print(f"[{self.name}] No audio received from PipeWire after 2s")
            self._reader_running = False
            if self._parec_proc:
                self._parec_proc.kill()
            return False

    def _reader_loop(self):
        """Read fixed-size chunks from parec stdout and queue them."""
        chunk_bytes = self._chunk_bytes
        proc = self._parec_proc
        while self._reader_running and proc and proc.poll() is None:
            try:
                data = proc.stdout.read(chunk_bytes)
                if not data:
                    break
                if len(data) < chunk_bytes:
                    data += b'\x00' * (chunk_bytes - len(data))
                # Track level in reader thread (works without bus)
                try:
                    arr = np.frombuffer(data, dtype=np.int16)
                    if len(arr) >= 2:
                        mono = ((arr.reshape(-1, 2).astype(np.int32)[:, 0] + arr.reshape(-1, 2).astype(np.int32)[:, 1]) >> 1).astype(np.float32)
                    else:
                        mono = arr.astype(np.float32)
                    rms = float(np.sqrt(np.mean(mono * mono))) if len(mono) > 0 else 0.0
                    dg = getattr(self.config, 'SDR2_DISPLAY_GAIN' if '2' in self.name else 'SDR_DISPLAY_GAIN', 1.0)
                    _lv = rms_to_level(rms, gain=dg)
                    self.audio_level = update_level(self.audio_level, _lv)
                except Exception:
                    log_exc()
                _qd = self._chunk_queue.qsize()
                _overflow = False
                try:
                    self._chunk_queue.put_nowait(data)
                except _queue_mod.Full:
                    _overflow = True
                    self._overflows += 1
                    _st2 = self._stream_trace
                    if _st2:
                        _sid2 = 'sdr2_rx' if '2' in self.name else 'sdr1_rx'
                        _st2.record(_sid2, 'overflow', data, _qd, f'dropped_oldest qd={_qd}')
                    try:
                        self._chunk_queue.get_nowait()
                    except _queue_mod.Empty:
                        pass
                    try:
                        self._chunk_queue.put_nowait(data)
                    except _queue_mod.Full:
                        pass
                _st = self._stream_trace
                if _st:
                    _sid = 'sdr2_rx' if '2' in self.name else 'sdr1_rx'
                    _st.record(_sid, 'parec_read', data, _qd,
                               'overflow' if _overflow else '')
            except Exception:
                if self._reader_running:
                    time.sleep(0.01)

    def get_chunk(self):
        """Get one processed mono PCM chunk. Returns bytes or None."""
        if not self.enabled or not self._reader_running:
            return None

        now = time.monotonic()
        if self._last_get_time > 0:
            gap = (now - self._last_get_time) * 1000
            if gap > 60:
                self._get_gaps.append(gap)
                if len(self._get_gaps) > 50:
                    self._get_gaps = self._get_gaps[-50:]
        self._last_get_time = now

        # Take one chunk
        data = None
        try:
            data = self._chunk_queue.get_nowait()
        except _queue_mod.Empty:
            self._underruns += 1
            _st = self._stream_trace
            if _st:
                _sid = 'sdr2_rx' if '2' in self.name else 'sdr1_rx'
                _st.record(_sid, 'underrun', b'', self._chunk_queue.qsize(), 'empty')

        # Slow drain: if queue is deeper than target, pull one extra chunk
        # to gradually reduce latency without creating audible skips.
        # Target ~3 chunks (150ms) — drain 1 extra when above 4.
        _drained = False
        if data is not None and self._chunk_queue.qsize() > 4:
            try:
                data = self._chunk_queue.get_nowait()
                _drained = True
            except _queue_mod.Empty:
                pass

        if data is None:
            # Underrun: zero-fill so the bus sees a chunk every tick instead
            # of a gap. With `continuous = true` (the default since
            # 2026-11-13) rtl_airband writes exact zeros while the squelch is
            # closed, so this mostly covers start-up and a channel someone set
            # back to continuous = false, where parec stalls during
            # squelch-closed and the queue drains. Emitting silence here
            # decouples bus cadence from rtl_airband's output cadence. Zero
            # samples → level meter reads 0, so levels stay clean.
            if self.muted or not self.processor:
                # Keep old behaviour when muted or unconfigured
                pass
            else:
                mono_silence = b'\x00' * (self._chunk_size * 2)
                self.audio_level = update_level(self.audio_level, 0)
                _st = self._stream_trace
                if _st:
                    _sid = 'sdr2_rx' if '2' in self.name else 'sdr1_rx'
                    _st.record(_sid, 'zerofill', mono_silence,
                               self._chunk_queue.qsize(), 'underrun')
                return mono_silence
            return None

        if _drained:
            _st = self._stream_trace
            if _st:
                _sid = 'sdr2_rx' if '2' in self.name else 'sdr1_rx'
                _st.record(_sid, 'slow_drain', data, self._chunk_queue.qsize(), f'qd_after={self._chunk_queue.qsize()}')

        # Muted: consume but discard
        if self.muted:
            self.audio_level = update_level(self.audio_level, 0)
            return None

        # Stereo→mono
        arr = np.frombuffer(data, dtype=np.int16)
        if len(arr) >= 2:
            stereo = arr.reshape(-1, 2).astype(np.int32)
            arr = ((stereo[:, 0] + stereo[:, 1]) >> 1).astype(np.int16)
            raw = arr.tobytes()
        else:
            raw = data

        # Level metering + audio boost
        if len(arr) > 0:
            farr = arr.astype(np.float32)
            rms = float(np.sqrt(np.mean(farr * farr)))
            display_gain_key = 'SDR2_DISPLAY_GAIN' if '2' in self.name else 'SDR_DISPLAY_GAIN'
            display_gain = getattr(self.config, display_gain_key, 1.0)
            _lv = rms_to_level(rms, gain=display_gain)
            self.audio_level = update_level(self.audio_level, _lv)

            # Audio boost
            boost_key = 'SDR2_AUDIO_BOOST' if '2' in self.name else 'SDR_AUDIO_BOOST'
            audio_boost = getattr(self.config, boost_key, 1.0)
            if audio_boost != 1.0:
                arr = np.clip(farr * audio_boost, -32768, 32767).astype(np.int16)
                raw = arr.tobytes()

        # Steep HPF/LPF from the SDR page (rtl_airband doesn't filter pulse output)
        if self._filter_spec is not None and len(arr) > 0:
            try:
                spec = self._filter_spec()
            except Exception:
                log_exc()
                spec = None
            if spec is not None:
                arr = self.voice_filter.process(arr, spec)
                raw = arr.tobytes()

        # Apply audio processing (HPF, LPF, gate)
        if self.processor:
            raw = self.processor.process(raw)

        _st = self._stream_trace
        if _st:
            _sid = 'sdr2_rx' if '2' in self.name else 'sdr1_rx'
            _st.record(_sid, 'get_chunk', raw, self._chunk_queue.qsize())

        return raw

    def cleanup(self):
        """Stop parec and reader thread, drain queue for clean restart."""
        self._reader_running = False
        if self._parec_proc:
            try:
                self._parec_proc.kill()
                self._parec_proc.wait(timeout=2)
            except Exception:
                pass
            self._parec_proc = None
        if self._reader_thread and self._reader_thread.is_alive():
            try:
                self._reader_thread.join(timeout=1.0)
            except Exception:
                pass
        self._reader_thread = None
        while True:
            try:
                self._chunk_queue.get_nowait()
            except _queue_mod.Empty:
                break
        self.audio_level = 0

    def get_audio(self, chunk_size=None):
        """Bus-compatible audio interface. Returns (pcm_bytes_or_none, ptt_flag)."""
        chunk = self.get_chunk()
        return chunk, chunk is not None

    @property
    def active(self):
        return self._reader_running and self._parec_proc is not None

    def parec_died(self):
        """The capture is meant to be running but its parec has exited.
        (The reader thread ends with it, but `active` stays true, so nothing
        else notices: the bus only starts a tuner that isn't active.)"""
        proc = self._parec_proc
        if self._reader_running and proc is not None:
            self.restart_failed = False         # started again, here or by the bus
            return proc.poll() is not None
        return self.restart_failed

    # The last watchdog restart didn't take. A failed setup() leaves the tuner
    # looking stopped on purpose, so without this the first failure was the last try.
    restart_failed = False

    def restart_parec(self):
        """Stop what is left of this capture and start parec again."""
        self.cleanup()
        ok = self.setup()
        self.restart_failed = not ok
        return ok


# ---------------------------------------------------------------------------
# SDRPlugin — the main plugin class
# ---------------------------------------------------------------------------

class SDRPlugin:
    """RSPduo dual tuner plugin.

    Manages two tuners (master + slave) as a single audio source.
    Internal ducking: master audio always flows, slave only when master is quiet.
    Absorbs RTLAirbandManager (process control, config generation, tuning).

    Migrated to ``plugins/`` in Phase 2.C. Duck-typed against
    ``plugins._base.RadioPlugin`` Protocol.
    """

    # ── New plugin contract metadata ────────────────────────────────
    PLUGIN_ID = 'sdr'
    PLUGIN_NAME = 'RSPduo SDR'
    CAPABILITIES = {
        CAPABILITY_AUDIO_RX, CAPABILITY_FREQUENCY, CAPABILITY_STATUS,
    }

    # Backward-compat surface — same convention as TH-9800.
    name = "sdr_rspduo"
    capabilities = {
        "audio_rx": True,
        "audio_tx": False,
        "ptt": False,
        "frequency": True,
        "ctcss": False,
        "power": False,
        "rx_gain": False,
        "tx_gain": False,
        "smeter": False,
        "status": True,
    }

    # RTL-Airband config paths
    CONFIG_PATH = '/etc/rtl_airband/rspduo_gateway.conf'
    CONFIG_PATH_SDR2 = '/etc/rtl_airband/rspduo_gateway2.conf'
    CONFIG_PATH_SINGLE = '/etc/rtl_airband/rspduo_single.conf'
    # rtl_airband's own counters (pulse underflows, output overruns, input
    # buffer overflows, squelch activity). metrics.py reads every
    # /dev/shm/rtl_airband_stats*.txt and exports rg_airband_*.
    AIRBAND_STATS_PATH = '/dev/shm/rtl_airband_stats.txt'
    AIRBAND_STATS_PATH_SDR1 = '/dev/shm/rtl_airband_stats_sdr1.txt'
    AIRBAND_STATS_PATH_SDR2 = '/dev/shm/rtl_airband_stats_sdr2.txt'
    AIRBAND_STATS_INTERVAL_S = 2      # needs rtl_airband >= 7 (default 15 s before)
    # Target PulseAudio stream latency. rtl_airband writes 125 ms blocks; the
    # server default (~145 ms) leaves ~20 ms of slack before each write.
    # Needs the patched rtl_airband (tools/rtl_airband/); older builds ignore it.
    AIRBAND_PULSE_BUFFER_MS = 250
    # Each pulse output also gets `rate_match = true` (patched rtl_airband):
    # the RSPduo's sample clock runs ~35-60 ppm slow against PipeWire's, so a
    # continuous stream drained and underflowed every ~8 min -- the 43 ms
    # drops (proved 2026-11-14 from pulse_latency_ms). rate_match adds or drops
    # one sample (windowed-sinc stretch of a whole batch) to hold the latency.
    # The RSPduo mode is given twice: `rspduo_mode` is what our installed
    # SoapySDRPlay3 (dual-tuner-submodes branch) reads, `mode` is what upstream
    # master renamed it to. Each module ignores the other's key, so either one
    # can be installed. Both tested on the RSPduo 2026-12-22.
    MASTER_DEVICE_STRING = "driver=sdrplay,rspduo_mode=4,mode=MA"
    SLAVE_DEVICE_STRING = "driver=sdrplay,rspduo_mode=8,mode=SL"
    SINGLE_DEVICE_STRING = "driver=sdrplay,rspduo_mode=1,mode=ST"

    ANTENNAS = ['Tuner 1 50 ohm', 'Tuner 1 Hi-Z', 'Tuner 2 50 ohm']
    MODULATIONS = ['nfm', 'am']
    # Only rates that pass sample_rate_problem() (no audio drops).
    SAMPLE_RATES = [2.0]   # dual tuner: the only one that divides into 16 kHz
    SINGLE_SAMPLE_RATES = [2.0]   # zero-IF rates gave no audio (see sample_rate_problem)
    MAX_SINGLE_CHANNELS = 2

    # All tunable settings with (type, default)
    _SETTING_KEYS = {
        'frequency': (float, 446.64),
        'modulation': (str, 'nfm'),
        'sample_rate': (float, 2.56),
        'antenna': (str, 'Tuner 1 50 ohm'),
        'gain_mode': (str, 'agc'),
        'rfgr': (int, 4),
        'ifgr': (int, 40),
        'agc_setpoint': (int, -30),
        'squelch_threshold': (int, 0),
        'correction': (float, 0.0),
        'tau': (int, 200),
        'ampfactor': (float, 1.0),
        'lowpass': (int, 2500),
        'highpass': (int, 100),
        'channel_bw': (float, 0.0),
        'bias_t': (bool, False),
        'rf_notch': (bool, False),
        'dab_notch': (bool, False),
        'iq_correction': (bool, True),
        'external_ref': (bool, False),
        'continuous': (bool, True),
        # SDR2 (Tuner 2)
        'frequency2': (float, 462.550),
        'modulation2': (str, 'nfm'),
        'gain_mode2': (str, 'agc'),
        'rfgr2': (int, 4),
        'ifgr2': (int, 40),
        'agc_setpoint2': (int, -30),
        'squelch_threshold2': (int, 0),
        'tau2': (int, 200),
        'ampfactor2': (float, 1.0),
        'lowpass2': (int, 2500),
        'highpass2': (int, 100),
        'channel_bw2': (float, 0.0),
        'continuous2': (bool, True),
    }

    def __init__(self):
        super().__init__()
        self._config = None
        self._gateway_dir = None
        self._channels_path = None

        # Scheduled daily rtl_airband + sdrplay restart (SDR_DAILY_RESTART_TIME)
        self._restart_lock = threading.Lock()
        self._daily_restart_last_date = None
        self._daily_restart_count = 0
        self._airband_pid = 0
        self._daily_restart_last = None      # 'YYYY-mm-dd HH:MM:SS ok|error...'
        self._daily_restart_deferred_s = 0

        # Watchdog (_watchdog_check): restarts rtl_airband or a tuner's parec
        # when one dies while running. {component: {'attempts', 'next_at',
        # 'healthy_since', 'gave_up'}}; components 'airband', 'SDR1', 'SDR2'.
        self._wd = {}
        self._wd_last = []                   # recent watchdog actions, for status
        self._airband_stopped = False        # 'stop' command: leave it stopped
        self._airband_seen_full = False      # saw every expected process since last start
        self._last_restart_end = 0.0         # monotonic; any restart, deliberate or not
        self._wd_stop = threading.Event()
        # The receiver on USB (_wd_check_usb)
        self._usb_id = None                  # what rtl_airband was started on
        self._usb_seen = False               # an SDRplay receiver was on USB this run
        self._usb_gone = False               # ...and is unplugged now

        # Tuner captures
        self._gateway = None  # set in setup(); used only by the PCM tap
        self._tuner1 = None  # master
        self._tuner2 = None  # slave

        # Processing
        self._processor1 = None
        self._processor2 = None

        # Internal ducking (master ducks slave)
        self._signal_threshold = -60.0
        self._master_has_signal_hyst = False
        self._master_signal_continuous_start = 0.0
        self._master_last_signal_time = 0.0
        self._signal_attack_time = 2.0
        self._signal_release_time = 3.0

        # Bus compat attributes
        self.enabled = True
        self.ptt_control = True
        self.priority = 2
        self.volume = 1.0
        self.duck = True  # can be ducked by higher-priority sources
        self.sdr_priority = 1
        self.audio_level = 0
        self._sdr_order = 'sdr1'
        self._master_name = 'SDR1'

        # Set defaults for all tuning settings
        for key, (typ, default) in self._SETTING_KEYS.items():
            setattr(self, key, default)

        # Single-tuner mode state
        self._sdr_mode = 'dual'       # 'dual' or 'single'
        self._single_centerfreq = 446.70
        self._single_sample_rate = 2.0
        self._single_channels = []    # list of channel dicts
        self._single_antenna = 'Tuner 1 50 ohm'
        self._single_gain_mode = 'agc'
        self._single_rfgr = 4
        self._single_ifgr = 40
        self._single_agc_setpoint = -30
        self._single_correction = 0.0
        self._single_tau = 75
        self._single_bias_t = False
        self._single_rf_notch = False
        self._single_dab_notch = False
        self._single_iq_correction = True
        self._single_external_ref = False

    def setup(self, config, gateway=None):
        """Initialize the SDR plugin: load settings, start rtl_airband, open audio captures.

        ``gateway`` is kept only so the PCM tap can clear other taps
        (pcm_taps.set_tap); audio itself is self-contained (rtl_airband +
        PipeWire).
        """
        if isinstance(config, dict):
            # Called from link endpoint style — not our use case
            return False
        self._gateway = gateway

        self._config = config
        self._gateway_dir = os.path.dirname(
            getattr(config, '_config_path', '') or os.path.join(os.getcwd(), 'gateway_config.txt'))
        self._channels_path = os.path.join(self._gateway_dir, 'sdr_channels.json')

        # Load persisted tuning
        self._load_settings()

        # Signal detection config
        self._signal_threshold = config.SDR_SIGNAL_THRESHOLD
        self._signal_attack_time = config.SIGNAL_ATTACK_TIME
        self._signal_release_time = config.SIGNAL_RELEASE_TIME

        # Create processing chains (isolated IIR filter state per tuner)
        self._processor1 = AudioProcessor("sdr", config)
        self._processor2 = AudioProcessor("sdr2", config)
        self._sync_processor(self._processor1, config)
        self._sync_processor(self._processor2, config)

        # Bus compat
        self.duck = config.SDR_DUCK

        # Determine sink names
        sdr1_device = config.SDR_DEVICE_NAME
        sdr2_device = config.SDR2_DEVICE_NAME
        sink1 = sdr1_device.split(':', 1)[1] if ':' in sdr1_device else sdr1_device
        sink2 = sdr2_device.split(':', 1)[1] if ':' in sdr2_device else sdr2_device

        # SDR priority order: 'sdr1' / 'sdr2' pick which tuner ducks the other,
        # 'equal' mixes both. Unknown values fall back to 'sdr1'.
        sdr_order = str(config.SDR_PRIORITY_ORDER).strip().lower()
        if sdr_order not in ('sdr1', 'sdr2', 'equal'):
            sdr_order = 'sdr1'
        self._sdr_order = sdr_order
        if sdr_order == 'sdr2':
            self._master_name = 'SDR2'
        else:
            self._master_name = 'SDR1'

        # Start rtl_airband if not already running — retry in background if first attempt fails
        try:
            _chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
            _already_running = _chk.returncode == 0
        except Exception:
            _already_running = False
        # Persisted mode from sdr_channels.json takes priority.
        # SDR_MODE config key only used as fallback if no persisted mode exists.
        if self._sdr_mode not in ('dual', 'single'):
            self._sdr_mode = str(config.SDR_MODE).lower()

        if _already_running:
            print(f"  rtl_airband already running (adopted, mode={self._sdr_mode})")
        elif self._sdr_mode == 'single':
            print("  Starting rtl_airband (single-tuner mode)...")
            try:
                self._write_config_single()
                self._start_rtl_airband_single_only()
            except Exception as e:
                print(f"  Warning: rtl_airband single start issue: {e}")
        else:
            print("  Starting rtl_airband processes...")
            try:
                self._write_config()
                self._write_config_sdr2()
                self._start_rtl_airband_only()
            except Exception as e:
                print(f"  Warning: rtl_airband start issue: {e}")
            # Verify it started — if not, retry in background
            try:
                _chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
                if _chk.returncode != 0:
                    print("  rtl_airband not running — retrying in background")
                    def _retry():
                        for attempt in range(6):
                            time.sleep(10)
                            try:
                                _c = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
                                if _c.returncode == 0:
                                    print(f"  [SDR] rtl_airband started (attempt {attempt+1})")
                                    return
                                # Restart sdrplay service — it can be "active" but non-functional
                                if attempt % 2 == 0:
                                    print(f"  [SDR] Restarting sdrplay service (attempt {attempt+1})")
                                    subprocess.run(['sudo', 'systemctl', 'restart', 'sdrplay.service'],
                                                   capture_output=True, timeout=10)
                                    time.sleep(5)
                                self._start_rtl_airband_only()
                                _c = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
                                if _c.returncode == 0:
                                    print(f"  [SDR] rtl_airband started on retry {attempt+1}")
                                    return
                            except Exception:
                                log_exc()
                        print("  [SDR] rtl_airband failed after 6 retries")
                    threading.Thread(target=_retry, daemon=True, name="SDR-retry").start()
            except Exception:
                log_exc()

        # Create tuner captures
        enable_sdr1 = config.ENABLE_SDR
        enable_sdr2 = (config.ENABLE_SDR2 and self._sdr_mode == 'dual') or \
                      (self._sdr_mode == 'single' and len(self._single_channels) >= 2)

        success = False

        if enable_sdr1:
            self._tuner1 = _TunerCapture('SDR1', config, sink1, self._processor1, filter_spec=lambda: self._voice_filter_spec(1))
            if self._tuner1.setup():
                print(f"  SDR1: {self.frequency:.3f} MHz {self.modulation.upper()}")
                success = True
            else:
                print("  SDR1: audio capture failed")
                self._tuner1 = None

        if enable_sdr2:
            self._tuner2 = _TunerCapture('SDR2', config, sink2, self._processor2, filter_spec=lambda: self._voice_filter_spec(2))
            if self._tuner2.setup():
                print(f"  SDR2: {self.frequency2:.3f} MHz {self.modulation2.upper()}")
                success = True
            else:
                print("  SDR2: audio capture failed")
                self._tuner2 = None

        self._apply_tuner_priorities()

        # Set initial mute state
        if self._tuner1:
            self._tuner1.muted = config.SDR_MUTE_DEFAULT
        if self._tuner2:
            self._tuner2.muted = config.SDR2_MUTE_DEFAULT

        # PipeWire link guard — remove unauthorized links to SDR sinks
        self._guard_sdr_links()
        # Run guard periodically in background
        def _link_guard_loop():
            while True:
                time.sleep(30)
                try:
                    self._guard_sdr_links()
                except Exception:
                    log_exc()
        threading.Thread(target=_link_guard_loop, daemon=True, name="SDR-LinkGuard").start()

        # Daily restart: the RSPduo / sdrplay API degrades over days (looping,
        # broken audio on 2026-11-06, cleared only by an SDR restart).
        if parse_hhmm(config.SDR_DAILY_RESTART_TIME) is not None:
            import datetime
            self._daily_restart_last_date = datetime.date.today()
            threading.Thread(target=self._daily_restart_loop, daemon=True,
                             name="SDR-DailyRestart").start()

        self._last_restart_end = time.monotonic()      # start-up counts as a restart
        threading.Thread(target=self._watchdog_loop, daemon=True, name="SDR-Watchdog").start()

        return success

    def _guard_sdr_links(self):
        """Disconnect any unauthorized PipeWire links to SDR capture sinks.

        Only rtl_airband should feed the SDR sinks. Anything else (e.g. PortAudio
        speaker output auto-linked by WirePlumber) causes feedback.
        """
        try:
            result = subprocess.run(['pw-link', '-l'], capture_output=True, text=True, timeout=5)
            if result.returncode != 0:
                return
        except Exception:
            log_exc()
            return

        lines = result.stdout.splitlines()
        _allowed_sources = {'rtl_airband'}
        _sdr_sinks = {'sdr_capture', 'sdr_capture2'}
        _current_sink = None
        _bad_links = []

        for line in lines:
            stripped = line.strip()
            # Sink header: "sdr_capture:playback_FL"
            if not stripped.startswith('|') and ':' in stripped:
                parts = stripped.split(':')
                _current_sink = parts[0]
                _current_port = parts[1] if len(parts) > 1 else ''
                continue
            # Input link: "  |<- source_name:output_port"
            if stripped.startswith('|<-') and _current_sink in _sdr_sinks:
                source_ref = stripped[4:].strip()  # "source_name:output_port"
                source_name = source_ref.split(':')[0]
                if source_name not in _allowed_sources:
                    _bad_links.append((source_ref, f"{_current_sink}:{_current_port}"))

        for src, dst in _bad_links:
            try:
                subprocess.run(['pw-link', '-d', src, dst],
                               capture_output=True, timeout=5)
                print(f"  [SDR LinkGuard] Removed unauthorized link: {src} → {dst}")
            except Exception:
                log_exc()

    def _apply_tuner_priorities(self):
        """Set each tuner's sdr_priority from SDR_PRIORITY_ORDER.

        The bus registers the tuners as separate sources and ducks the one
        with the higher sdr_priority while the other has signal. The slave
        gets 1.5 rather than 2 so it still sorts ahead of sources that sit
        at 2 (kv4p, remote audio at priority 2), as both tuners did before.
        'equal' leaves both at 1, so neither ducks the other.
        """
        slave_prio = 1 if self._sdr_order == 'equal' else 1.5
        for name, tuner in (('SDR1', self._tuner1), ('SDR2', self._tuner2)):
            if tuner is not None:
                tuner.sdr_priority = 1 if name == self._master_name else slave_prio

    def teardown(self):
        """Stop rtl_airband and clean up audio captures."""
        self._wd_stop.set()
        if self._tuner1:
            self._tuner1.cleanup()
        if self._tuner2:
            self._tuner2.cleanup()
        self._stop_rtl_airband()

    # -- Standard plugin interface (bus calls these) --

    def get_audio(self, chunk_size=None):
        """Get one chunk of mixed/ducked audio from both tuners.

        Returns (pcm_bytes_or_none, ptt_flag). ptt_flag is True when audio is present.
        """
        if not self.enabled:
            return None, False

        # Single mode with 2 channels: same ducking as dual mode (fall through)
        # Single mode with 1 channel: simple path
        if self._sdr_mode == 'single' and not self._tuner2:
            audio = self._tuner1.get_chunk() if self._tuner1 else None
            self.audio_level = self._tuner1.audio_level if self._tuner1 and audio else 0
            _st = getattr(self, '_stream_trace_plugin', None) or (self._tuner1._stream_trace if self._tuner1 else None)
            if _st and audio is None and self._tuner1:
                _st.record('sdr_single', 'get_audio_empty', b'', self._tuner1._chunk_queue.qsize() if self._tuner1 else -1)
            return audio, audio is not None

        current_time = time.monotonic()

        # Pull audio from both tuners
        master_audio = self._tuner1.get_chunk() if self._tuner1 else None
        slave_audio = self._tuner2.get_chunk() if self._tuner2 else None

        # Determine which is master/slave based on priority order
        if self._master_name == 'SDR2':
            master_audio, slave_audio = slave_audio, master_audio

        # Sync processors
        if self._config:
            self._sync_processor(self._processor1, self._config)
            self._sync_processor(self._processor2, self._config)

        # Master/slave ducking
        master_has_signal = check_signal_instant(master_audio, self._signal_threshold)
        master_has_signal_hyst = self._update_master_hysteresis(master_has_signal, current_time)

        if master_audio is not None and slave_audio is not None:
            # Both have audio — duck slave if master has signal
            if master_has_signal_hyst and self._sdr_order != 'equal':
                # Master active — use master only
                output = master_audio
            else:
                # Master quiet — mix both
                output = mix_audio_streams(master_audio, slave_audio)
        elif master_audio is not None:
            output = master_audio
        elif slave_audio is not None:
            output = slave_audio
        else:
            # Update combined level
            self.audio_level = 0
            return None, False

        # Update combined audio level for bus status
        if self._tuner1 and self._tuner2:
            self.audio_level = max(self._tuner1.audio_level, self._tuner2.audio_level)
        elif self._tuner1:
            self.audio_level = self._tuner1.audio_level
        elif self._tuner2:
            self.audio_level = self._tuner2.audio_level

        return output, output is not None

    def execute(self, cmd):
        """Handle commands: tune, restart, stop, mute, status, and single-mode operations."""
        if isinstance(cmd, dict):
            action = cmd.get('cmd', '')
        else:
            return {"ok": False, "error": "invalid command"}

        # Everything that kills or restarts rtl_airband runs under
        # _restart_lock, so the watchdog never mistakes a deliberate restart
        # for a crash (it skips its check while the lock is held).
        if action in self._RESTARTING_CMDS:
            with self._restart_lock:
                if action != 'stop':
                    self._airband_stopped = False   # anything that starts it again
                try:
                    return self._execute(action, cmd)
                finally:
                    self._last_restart_end = time.monotonic()
                    self._airband_seen_full = False
        return self._execute(action, cmd)

    _RESTARTING_CMDS = frozenset({'tune', 'tune2', 'restart', 'stop', 'set_mode', 'single_tune',
                                  'single_add_channel', 'single_remove_channel',
                                  'single_update_channel'})

    def _execute(self, action, cmd):
        # Dual-mode commands
        if action == 'tune':
            return self._apply_settings(**{k: v for k, v in cmd.items() if k != 'cmd'})
        elif action == 'tune2':
            return self._apply_settings_sdr2(**{k: v for k, v in cmd.items() if k != 'cmd'})
        elif action == 'restart':
            self._airband_stopped = False
            return self._restart_now()
        elif action == 'stop':
            self._airband_stopped = True
            self._stop_rtl_airband()
            return {"ok": True}
        elif action == 'mute':
            tuner = cmd.get('tuner', 1)
            if tuner == 1 and self._tuner1:
                self._tuner1.muted = not self._tuner1.muted
                return {"ok": True, "muted": self._tuner1.muted}
            elif tuner == 2 and self._tuner2:
                self._tuner2.muted = not self._tuner2.muted
                return {"ok": True, "muted": self._tuner2.muted}
            return {"ok": False, "error": f"tuner {tuner} not available"}
        elif action == 'status':
            return {"ok": True, "status": self.get_status()}
        # Single-mode commands
        elif action == 'set_mode':
            return self._switch_mode(cmd.get('mode', 'dual'))
        elif action == 'single_tune':
            return self._apply_single_settings(cmd)
        elif action == 'single_add_channel':
            return self._add_single_channel(cmd)
        elif action == 'single_remove_channel':
            return self._remove_single_channel(cmd.get('index', -1), cmd.get('freq'))
        elif action == 'single_update_channel':
            return self._update_single_channel(cmd.get('index', -1), cmd)
        elif action == 'set_voice_filter':
            return self._set_voice_filter(cmd)
        elif action == 'pcm_tap':
            return self._set_pcm_tap(cmd)
        return {"ok": False, "error": f"unknown command: {action}"}

    def _restart_now(self):
        """Full restart for the current mode. Caller holds _restart_lock."""
        if self._sdr_mode == 'single':
            return self._restart_rtl_airband_single()
        return self._restart_rtl_airband()

    # Wait for both tuners to go quiet before the daily restart, but never
    # longer than this, so a stuck-open squelch can't postpone it forever.
    DAILY_RESTART_MAX_DEFER_S = 900
    DAILY_RESTART_QUIET_LEVEL = 5

    def _tuners_busy(self):
        return any(t is not None and t.audio_level > self.DAILY_RESTART_QUIET_LEVEL
                   for t in (self._tuner1, self._tuner2))

    def _daily_restart_loop(self):
        import datetime
        while True:
            time.sleep(30)
            try:
                hhmm = parse_hhmm(self._config.SDR_DAILY_RESTART_TIME)
                if not daily_restart_due(datetime.datetime.now(), hhmm,
                                         self._daily_restart_last_date):
                    continue
                waited = 0
                while self._tuners_busy() and waited < self.DAILY_RESTART_MAX_DEFER_S:
                    time.sleep(5)
                    waited += 5
                self._daily_restart_deferred_s = waited
                self._daily_restart_last_date = datetime.date.today()
                if not self._restart_lock.acquire(blocking=False):
                    continue  # a manual restart is running; that counts
                try:
                    print(f"  [SDR] Scheduled daily restart (deferred {waited}s for signal)")
                    res = self._restart_now()
                finally:
                    self._last_restart_end = time.monotonic()
                    self._airband_seen_full = False
                    self._airband_stopped = False
                    self._restart_lock.release()
                self._daily_restart_count += 1
                stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                self._daily_restart_last = (f"{stamp} ok" if res.get('ok')
                                            else f"{stamp} error: {res.get('error')}")
                print(f"  [SDR] Daily restart: {self._daily_restart_last}")
            except Exception:
                log_exc()

    # ── Watchdog: restart what died ──────────────────────────────
    # Nothing restarted rtl_airband or a tuner's parec if one died while the
    # gateway ran: the start-up retry gives up after six tries, and the bus
    # only starts a tuner capture that isn't "active" (a dead parec still is).
    WATCHDOG_INTERVAL_S = 10
    WATCHDOG_GRACE_S = 30          # after any restart (processes come up over ~15 s)
    WATCHDOG_BACKOFF_S = (10, 30, 60, 120, 300)
    WATCHDOG_MAX_ATTEMPTS = 5      # then give up and say so; a healthy spell resets
    WATCHDOG_RESET_AFTER_S = 600   # this long healthy clears the attempt count

    def _watchdog_loop(self):
        while not self._wd_stop.wait(self.WATCHDOG_INTERVAL_S):
            try:
                self._watchdog_check(time.monotonic())
            except Exception:
                log_exc()

    @staticmethod
    def _airband_count():
        """Live (non-zombie) rtl_airband processes, from /proc."""
        n = 0
        for pid in os.listdir('/proc'):
            if not pid.isdigit():
                continue
            try:
                with open(f'/proc/{pid}/stat') as f:
                    comm, rest = f.read().split('(', 1)[1].rsplit(')', 1)
            except (OSError, IndexError):
                continue
            if comm == 'rtl_airband' and rest.split()[0] != 'Z':
                n += 1
        return n

    def _airband_expected(self):
        if self._sdr_mode == 'single':
            return 1
        return 2 if os.path.exists(self.CONFIG_PATH_SDR2) else 1

    def _wd_note(self, msg):
        import datetime
        line = f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        print(f"  [SDR Watchdog] {msg}")
        self._wd_last = (self._wd_last + [line])[-10:]

    def _wd_due(self, comp, now):
        """Record a failure of comp; True when a restart attempt may run now."""
        st = self._wd.setdefault(comp, {'attempts': 0, 'next_at': 0.0,
                                        'healthy_since': None, 'gave_up': False})
        st['healthy_since'] = None
        if st['gave_up']:
            return False
        if st['attempts'] >= self.WATCHDOG_MAX_ATTEMPTS:
            st['gave_up'] = True
            self._wd_note(f"{comp}: still down after {st['attempts']} restarts; giving up "
                          f"(a restart from the SDR page or the daily restart tries again)")
            return False
        return now >= st['next_at']

    def _wd_attempted(self, comp, now, ok):
        st = self._wd[comp]
        st['attempts'] += 1
        wait = self.WATCHDOG_BACKOFF_S[min(st['attempts'], len(self.WATCHDOG_BACKOFF_S)) - 1]
        st['next_at'] = now + wait
        self._wd_note(f"{comp}: restart {st['attempts']}/{self.WATCHDOG_MAX_ATTEMPTS} "
                      f"{'ok' if ok else 'failed'}; next try no sooner than {wait}s")

    def _wd_healthy(self, comp, now):
        st = self._wd.get(comp)
        if not st:
            return
        if st['healthy_since'] is None:
            st['healthy_since'] = now
        elif now - st['healthy_since'] >= self.WATCHDOG_RESET_AFTER_S and st['attempts']:
            self._wd_note(f"{comp}: healthy for {self.WATCHDOG_RESET_AFTER_S // 60} min; "
                          f"restart count cleared")
            self._wd.pop(comp, None)

    def _watchdog_check(self, now):
        """One pass. Skips while a deliberate restart holds _restart_lock and
        for WATCHDOG_GRACE_S after any restart, and while the gateway shuts
        down: systemd stops rtl_airband along with it, which is no crash."""
        if not getattr(self._gateway, 'running', True):
            return
        if not self._restart_lock.acquire(blocking=False):
            return                      # daily / retune / page restart running
        try:
            if now - self._last_restart_end < self.WATCHDOG_GRACE_S:
                # The SDRplay service loads the receiver's firmware as it
                # starts, which gives it a new USB number: look again after.
                self._usb_id = None
                if self._sdr_usb_id():
                    self._usb_gone = False
                return
            if not self._wd_check_usb(now):
                self._wd_check_airband(now)
            for tuner in (self._tuner1, self._tuner2):
                if tuner is None:
                    continue
                if tuner.parec_died():
                    if self._wd_due(tuner.name, now):
                        rc = tuner._parec_proc.poll() if tuner._parec_proc else None
                        self._wd_note(f"{tuner.name}: parec exited (code {rc}); restarting only parec")
                        ok = tuner.restart_parec()
                        if ok:
                            tuner._stream_trace = getattr(self._gateway, '_stream_trace', None)
                        self._wd_attempted(tuner.name, now, ok)
                else:
                    self._wd_healthy(tuner.name, now)
        finally:
            self._restart_lock.release()

    USB_DEVICES = '/sys/bus/usb/devices'

    def _sdr_usb_id(self):
        """'<port>#<devnum>' of the SDRplay receiver(s) on USB, None if there is none."""
        import glob
        found = []
        for vid_file in glob.glob(os.path.join(self.USB_DEVICES, '*', 'idVendor')):
            dev = os.path.dirname(vid_file)
            try:
                with open(vid_file) as f:
                    if f.read().strip() != '1df7':
                        continue
                with open(os.path.join(dev, 'devnum')) as f:
                    found.append(f"{os.path.basename(dev)}#{f.read().strip()}")
            except OSError:                 # unplugged while we looked
                continue
        return ' '.join(sorted(found)) or None

    def _wd_check_usb(self, now):
        """Receiver unplugged or replugged? True when that is dealt with here.

        rtl_airband doesn't exit when its receiver goes: it logs 'readStream
        failed' about a thousand times a second and stays silent, also after
        the receiver is back (2026-12-28). So its process count says nothing.
        """
        if self._airband_stopped:
            self._usb_id = None
            return False
        cur = self._sdr_usb_id()
        if cur is None:
            if not self._usb_seen:          # not a receiver we can see on USB
                return False
            if not self._usb_gone:
                self._usb_gone = True
                self._wd_note("the SDR receiver is unplugged; waiting for it to come back")
            if self._airband_count():
                self._stop_rtl_airband()
            return True                     # restarting without it is no use
        self._usb_seen = True
        replugged = self._usb_gone or (self._usb_id is not None and cur != self._usb_id)
        self._usb_id, self._usb_gone = cur, False
        if not replugged:
            return False
        self._wd.pop('airband', None)       # a fresh start: all attempts again
        self._wd_due('airband', now)
        self._wd_note("the SDR receiver was replugged; restarting rtl_airband")
        self._wd_restart_airband(now)
        return True

    def _wd_check_airband(self, now):
        if self._airband_stopped:
            return
        have, want = self._airband_count(), self._airband_expected()
        if have >= want:
            self._airband_seen_full = True
            self._wd_healthy('airband', now)
            return
        # One of two missing counts only once both were seen running since the
        # last start: on a box where the SDR2 process never comes up, a full
        # restart every few minutes would only cut SDR1 off each time.
        if have and not self._airband_seen_full:
            return
        if not self._wd_due('airband', now):
            return
        self._wd_note(f"rtl_airband: {have} of {want} processes running; restarting rtl_airband")
        self._wd_restart_airband(now)

    def _wd_restart_airband(self, now):
        try:
            res = self._restart_now()
        except Exception as e:
            res = {'ok': False, 'error': str(e)}
        self._last_restart_end = time.monotonic()
        self._airband_seen_full = False
        self._wd_attempted('airband', now, bool(res.get('ok')))
        if not res.get('ok'):
            self._wd_note(f"rtl_airband: restart error: {res.get('error')}")

    def watchdog_status(self):
        return {
            'components': {k: {'attempts': v['attempts'], 'gave_up': v['gave_up']}
                           for k, v in self._wd.items()},
            'recent': list(self._wd_last),
            'airband_stopped': self._airband_stopped,
            'receiver_unplugged': self._usb_gone,
        }

    def _set_pcm_tap(self, cmd):
        """Monitor one tuner in the browser PCM stream (SDR1/SDR2 buttons).

        Does NOT touch routing. Exclusive with AS1/AS2 and the other tuner —
        see pcm_taps.set_tap. Refuses when the tuner's capture isn't running
        (not routed to any bus): with no bus there is no output to carry, so
        it would light the button and play nothing.
        """
        from pcm_taps import set_tap, parse_on
        try:
            n = int(cmd.get('tuner', 1))
        except (ValueError, TypeError):
            return {'ok': False, 'error': 'tuner must be 1 or 2'}
        tuner = self.get_tuner(n) if n in (1, 2) else None
        if tuner is None:
            return {'ok': False, 'error': f'SDR{n} not available', 'pcm_tap': False}
        want = parse_on(cmd.get('on', ''))
        if want and not tuner.active:
            return {'ok': False, 'pcm_tap': False,
                    'error': f'SDR{n} capture is not running (not routed to a bus)'}
        set_tap(getattr(self, '_gateway', None), tuner, want)
        return {'ok': True, 'tuner': n, 'pcm_tap': tuner.pcm_tap}

    def _set_voice_filter(self, cmd):
        """Change a tuner's HPF/LPF live -- no rtl_airband restart.

        The filter runs in the gateway (_VoiceFilter), and each tuner reads its
        spec per chunk, so updating the stored value is all it takes.
        tuner: 1 or 2 (single mode: channel 1 or 2).
        """
        try:
            tuner = int(cmd.get('tuner', 1))
            hp = int(float(cmd['highpass']))
            lp = int(float(cmd['lowpass']))
        except (KeyError, ValueError, TypeError):
            return {'ok': False, 'error': 'tuner, highpass and lowpass are required numbers'}
        if tuner not in (1, 2):
            return {'ok': False, 'error': f'invalid tuner: {tuner}'}
        if not (0 <= hp <= 1000) or not (0 <= lp <= 8000):
            return {'ok': False, 'error': 'highpass must be 0-1000 Hz, lowpass 0-8000 Hz'}
        if lp and hp and lp <= hp:
            return {'ok': False, 'error': 'lowpass must be above highpass'}
        if self._sdr_mode == 'single':
            if tuner - 1 >= len(self._single_channels):
                return {'ok': False, 'error': f'no channel {tuner}'}
            ch = self._single_channels[tuner - 1]
            ch['highpass'], ch['lowpass'] = hp, lp
        elif tuner == 1:
            self.highpass, self.lowpass = hp, lp
        else:
            self.highpass2, self.lowpass2 = hp, lp
        self._save_settings()
        return {'ok': True, 'tuner': tuner, 'highpass': hp, 'lowpass': lp}

    def airband_running(self):
        """Is rtl_airband alive? Cheap enough for /status, which is read every second."""
        def alive(pid):
            try:
                with open(f'/proc/{pid}/stat') as f:
                    comm, rest = f.read().split('(', 1)[1].rsplit(')', 1)
                return comm == 'rtl_airband' and rest.split()[0] != 'Z'
            except (OSError, IndexError):       # it ended
                return False
        if not alive(self._airband_pid):
            self._airband_pid = next((p for p in os.listdir('/proc') if p.isdigit() and alive(p)), 0)
        return bool(self._airband_pid)

    def get_status(self):
        """Return full status dict for web UI and status bar."""
        alive = False
        try:
            result = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
            alive = result.returncode == 0
        except Exception:
            log_exc()

        d = {key: getattr(self, key) for key in self._SETTING_KEYS}
        d['process_alive'] = alive
        d['plugin'] = self.name
        d['daily_restart_time'] = self._config.SDR_DAILY_RESTART_TIME if self._config else ''
        d['daily_restart_count'] = self._daily_restart_count
        d['watchdog'] = self.watchdog_status()
        d['daily_restart_last'] = self._daily_restart_last
        d['daily_restart_deferred_s'] = self._daily_restart_deferred_s

        if self._tuner1:
            d['audio_level'] = self._tuner1.audio_level
            d['tuner1_muted'] = self._tuner1.muted
            d['tuner1_active'] = self._tuner1.active
            d['tuner1_pcm_tap'] = self._tuner1.pcm_tap
            d['tuner1_tap_chunks'] = self._tuner1.tap_chunks
            d['tuner1_tap_bus'] = self._tuner1.tap_bus
        else:
            d['audio_level'] = 0
            d['tuner1_muted'] = True
            d['tuner1_active'] = False
            d['tuner1_pcm_tap'] = False

        if self._tuner2:
            d['audio_level2'] = self._tuner2.audio_level
            d['tuner2_muted'] = self._tuner2.muted
            d['tuner2_active'] = self._tuner2.active
            d['tuner2_pcm_tap'] = self._tuner2.pcm_tap
            d['tuner2_tap_chunks'] = self._tuner2.tap_chunks
            d['tuner2_tap_bus'] = self._tuner2.tap_bus
        else:
            d['audio_level2'] = 0
            d['tuner2_muted'] = True
            d['tuner2_active'] = False
            d['tuner2_pcm_tap'] = False

        d['master_ducking_slave'] = self._master_has_signal_hyst

        # Per-tuner diagnostics
        for _ti, _tc in enumerate([self._tuner1, self._tuner2]):
            if _tc:
                _pfx = f'tuner{_ti+1}_'
                d[_pfx + 'overflows'] = _tc._overflows
                d[_pfx + 'underruns'] = _tc._underruns
                d[_pfx + 'queue_depth'] = _tc._chunk_queue.qsize()
                d[_pfx + 'get_gaps'] = _tc._get_gaps[-10:] if _tc._get_gaps else []
                _vf = _tc.voice_filter
                d[_pfx + 'voice_filter'] = _vf.describe()
                d[_pfx + 'voice_filter_rebuilds'] = _vf.rebuilds
                d[_pfx + 'voice_filter_errors'] = _vf.errors

        # Mode field (always present)
        d['sdr_mode'] = self._sdr_mode
        if self._sdr_mode == 'single':
            # Override unprefixed fields for UI compatibility
            d['center_freq'] = self._single_centerfreq
            d['sample_rate'] = self._single_sample_rate
            d['gain_mode'] = self._single_gain_mode
            d['rfgr'] = self._single_rfgr
            d['ifgr'] = self._single_ifgr
            d['agc_setpoint'] = self._single_agc_setpoint
            d['correction'] = self._single_correction
            d['tau'] = self._single_tau
            d['bias_t'] = self._single_bias_t
            d['rf_notch'] = self._single_rf_notch
            d['dab_notch'] = self._single_dab_notch
            d['iq_correction'] = self._single_iq_correction
            d['external_ref'] = self._single_external_ref
            d['antenna'] = self._single_antenna
            # Prefixed fields for band visualization
            d['single_centerfreq'] = self._single_centerfreq
            d['single_sample_rate'] = self._single_sample_rate
            d['single_channels'] = self._single_channels
            d['single_band_low'] = self._single_centerfreq - self._single_sample_rate / 2.0
            d['single_band_high'] = self._single_centerfreq + self._single_sample_rate / 2.0
            d['single_antenna'] = self._single_antenna
            d['single_gain_mode'] = self._single_gain_mode
            d['single_rfgr'] = self._single_rfgr
            d['single_ifgr'] = self._single_ifgr
            d['single_agc_setpoint'] = self._single_agc_setpoint
            d['single_correction'] = self._single_correction
            d['single_tau'] = self._single_tau
            d['single_bias_t'] = self._single_bias_t
            d['single_rf_notch'] = self._single_rf_notch
            d['single_dab_notch'] = self._single_dab_notch
            d['single_iq_correction'] = self._single_iq_correction
            d['single_external_ref'] = self._single_external_ref

        return d

    # -- Per-tuner accessors --

    def get_tuner(self, n):
        """Get tuner 1 or 2. Returns _TunerCapture or None."""
        return self._tuner1 if n == 1 else self._tuner2

    @property
    def tuner1_level(self):
        return self._tuner1.audio_level if self._tuner1 else 0

    @property
    def tuner2_level(self):
        return self._tuner2.audio_level if self._tuner2 else 0

    @property
    def tuner1_muted(self):
        return self._tuner1.muted if self._tuner1 else True

    @tuner1_muted.setter
    def tuner1_muted(self, val):
        if self._tuner1:
            self._tuner1.muted = val

    @property
    def tuner2_muted(self):
        return self._tuner2.muted if self._tuner2 else True

    @tuner2_muted.setter
    def tuner2_muted(self, val):
        if self._tuner2:
            self._tuner2.muted = val

    @property
    def tuner1_enabled(self):
        return self._tuner1 is not None and self._tuner1.enabled

    @property
    def tuner2_enabled(self):
        return self._tuner2 is not None and self._tuner2.enabled

    @property
    def input_stream(self):
        """Truthy if any tuner is active."""
        return (self._tuner1 and self._tuner1.active) or (self._tuner2 and self._tuner2.active)

    @property
    def muted(self):
        """SDR1 muted state."""
        return self._tuner1.muted if self._tuner1 else True

    @muted.setter
    def muted(self, val):
        if self._tuner1:
            self._tuner1.muted = val

    def check_watchdog(self):
        """No-op — PipeWire tuners don't need ALSA watchdog."""
        pass

    def cleanup(self):
        """Clean up both tuners."""
        self.teardown()

    # -- Internal: master/slave hysteresis --

    def _update_master_hysteresis(self, signal_now, current_time):
        """Track whether master has sustained signal (for slave ducking)."""
        if signal_now:
            self._master_last_signal_time = current_time
            if self._master_signal_continuous_start == 0.0:
                self._master_signal_continuous_start = current_time
        else:
            self._master_signal_continuous_start = 0.0

        if not self._master_has_signal_hyst:
            if self._master_signal_continuous_start > 0.0:
                duration = current_time - self._master_signal_continuous_start
                if duration >= self._signal_attack_time:
                    self._master_has_signal_hyst = True
        else:
            time_since = current_time - self._master_last_signal_time
            if time_since >= self._signal_release_time:
                self._master_has_signal_hyst = False

        return self._master_has_signal_hyst

    # -- Internal: sample rate --

    def _dual_rate_hz(self):
        """Dual tuner runs at 2 MS/s: the driver only offers powers of two up
        to 2 MS/s there, and only 2 MS/s divides into 16 kHz audio."""
        rate = min(self.sample_rate, 2.0)
        prob = sample_rate_problem(rate, single=False)
        if prob:
            print(f"  [SDR] {prob} -- using 2 MS/s")
            return 2000000
        return _rate_hz(rate)

    def _single_rate_hz(self):
        prob = sample_rate_problem(self._single_sample_rate, single=True)
        if prob:
            print(f"  [SDR] {prob} -- using 2 MS/s")
            return 2000000
        return _rate_hz(self._single_sample_rate)

    # -- Internal: voice filter spec --

    def _voice_filter_spec(self, n):
        """(highpass_hz, lowpass_hz) for tuner n (1 or 2) in the current mode.

        Single mode: channel n-1 feeds sink sdr_capture / sdr_capture2.
        Dual mode: SDR1 uses highpass/lowpass, SDR2 highpass2/lowpass2.
        """
        if self._sdr_mode == 'single':
            if n - 1 >= len(self._single_channels):
                return None
            ch = self._single_channels[n - 1]
            return (float(ch.get('highpass', 100) or 0), float(ch.get('lowpass', 2500) or 0))
        if n == 1:
            return (float(self.highpass), float(self.lowpass))
        return (float(self.highpass2), float(self.lowpass2))

    # -- Internal: processor sync --

    @staticmethod
    def _sync_processor(proc, config):
        """Sync config flags into an AudioProcessor instance."""
        proc.enable_noise_gate = config.SDR_PROC_ENABLE_NOISE_GATE
        proc.gate_threshold = config.SDR_PROC_NOISE_GATE_THRESHOLD
        proc.gate_attack = config.SDR_PROC_NOISE_GATE_ATTACK
        proc.gate_release = config.SDR_PROC_NOISE_GATE_RELEASE
        proc.enable_hpf = config.SDR_PROC_ENABLE_HPF
        proc.hpf_cutoff = config.SDR_PROC_HPF_CUTOFF
        proc.enable_lpf = config.SDR_PROC_ENABLE_LPF
        proc.lpf_cutoff = config.SDR_PROC_LPF_CUTOFF

    # -- Internal: tuning settings persistence --

    def _load_settings(self):
        """Load persisted tuning state from JSON."""
        try:
            if self._channels_path and os.path.exists(self._channels_path):
                with open(self._channels_path, 'r') as f:
                    data = json.load(f)
                # Mode
                self._sdr_mode = data.get('mode', 'dual')
                # Dual settings (unchanged)
                saved = data.get('current', {})
                if 'bandwidth' in saved and 'sample_rate' not in saved:
                    saved['sample_rate'] = saved.pop('bandwidth')
                for key, (typ, default) in self._SETTING_KEYS.items():
                    if key in saved:
                        try:
                            setattr(self, key, typ(saved[key]))
                        except (ValueError, TypeError):
                            log_exc()
                # Single-tuner settings
                single = data.get('single', {})
                if single:
                    self._single_centerfreq = float(single.get('centerfreq', self._single_centerfreq))
                    self._single_sample_rate = float(single.get('sample_rate', self._single_sample_rate))
                    self._single_channels = single.get('channels', [])
                    for attr in ('antenna', 'gain_mode'):
                        if attr in single:
                            setattr(self, f'_single_{attr}', str(single[attr]))
                    for attr in ('rfgr', 'ifgr', 'agc_setpoint', 'tau'):
                        if attr in single:
                            setattr(self, f'_single_{attr}', int(single[attr]))
                    for attr in ('correction',):
                        if attr in single:
                            setattr(self, f'_single_{attr}', float(single[attr]))
                    for attr in ('bias_t', 'rf_notch', 'dab_notch', 'iq_correction', 'external_ref'):
                        if attr in single:
                            setattr(self, f'_single_{attr}', bool(single[attr]))
        except Exception:
            log_exc()

    def _save_settings(self):
        """Persist current tuning state to JSON (both dual and single sections)."""
        try:
            if self._channels_path:
                data = {
                    'mode': self._sdr_mode,
                    'current': {k: getattr(self, k) for k in self._SETTING_KEYS},
                    'single': {
                        'centerfreq': self._single_centerfreq,
                        'sample_rate': self._single_sample_rate,
                        'channels': self._single_channels,
                        'antenna': self._single_antenna,
                        'gain_mode': self._single_gain_mode,
                        'rfgr': self._single_rfgr,
                        'ifgr': self._single_ifgr,
                        'agc_setpoint': self._single_agc_setpoint,
                        'correction': self._single_correction,
                        'tau': self._single_tau,
                        'bias_t': self._single_bias_t,
                        'rf_notch': self._single_rf_notch,
                        'dab_notch': self._single_dab_notch,
                        'iq_correction': self._single_iq_correction,
                        'external_ref': self._single_external_ref,
                    },
                }
                with open(self._channels_path, 'w') as f:
                    json.dump(data, f, indent=2)
        except Exception as e:
            print(f"  [SDR] Failed to save settings: {e}")

    # -- Internal: rtl_airband config generation --

    def _write_config(self):
        """Generate SDR1 (Master/Tuner 1) rtl_airband config file."""
        gain_line = ''
        if self.gain_mode == 'manual':
            gain_line = f'  gain = "RFGR={self.rfgr},IFGR={self.ifgr}";'

        settings_parts = [
            f'biasT_ctrl={str(self.bias_t).lower()}',
            f'rfnotch_ctrl={str(self.rf_notch).lower()}',
            f'dabnotch_ctrl={str(self.dab_notch).lower()}',
            f'iqcorr_ctrl={str(self.iq_correction).lower()}',
            f'extref_ctrl={str(self.external_ref).lower()}',
            f'agc_setpoint={self.agc_setpoint}',
        ]
        device_settings = ','.join(settings_parts)
        sample_rate = self._dual_rate_hz()

        ch_opts = ''
        if self.squelch_threshold != 0:
            ch_opts += f'      squelch_threshold = {self.squelch_threshold};\n'
        if self.ampfactor != 1.0:
            ch_opts += f'      ampfactor = {self.ampfactor};\n'
        if self.lowpass != 2500:
            ch_opts += f'      lowpass = {self.lowpass};\n'
        if self.highpass != 100:
            ch_opts += f'      highpass = {self.highpass};\n'
        if self.channel_bw > 0:
            ch_opts += f'      bandwidth = {int(self.channel_bw)};\n'

        dev_opts = ''
        if self.correction != 0.0:
            dev_opts += f'  correction = {self.correction};\n'
        if self.tau != 200:
            dev_opts += f'  tau = {self.tau};\n'
        if self.antenna:
            dev_opts += f'  antenna = "{self.antenna}";\n'

        conf = f'''# Auto-generated by SDRPlugin (SDR1 — Master / Tuner 1)
{self._airband_globals(self.AIRBAND_STATS_PATH_SDR1)}devices:
({{
  type = "soapysdr";
  device_string = "{self.MASTER_DEVICE_STRING}";
  device_settings = "{device_settings}";
  mode = "multichannel";
  centerfreq = {self.frequency};
  sample_rate = {sample_rate};
{gain_line}
{dev_opts}
  channels:
  (
    {{
      freq = {self.frequency};
      modulation = "{self.modulation}";
{ch_opts}      outputs: (
        {{
          type = "pulse";
          stream_name = "SDR {self.frequency:.3f} MHz";
          sink = "sdr_capture";
          continuous = {str(self.continuous).lower()};
          buffer_ms = {self.AIRBAND_PULSE_BUFFER_MS};
          rate_match = true;
        }}
      );
    }}
  );
}});
'''
        proc = subprocess.run(
            ['sudo', 'tee', self.CONFIG_PATH],
            input=conf.encode(), capture_output=True, timeout=5
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to write config: {proc.stderr.decode()}")

    def _write_config_sdr2(self):
        """Generate SDR2 (Slave/Tuner 2) rtl_airband config file."""
        gain_line = ''
        if self.gain_mode2 == 'manual':
            gain_line = f'  gain = "RFGR={self.rfgr2},IFGR={self.ifgr2}";\n'

        device_settings = f'agc_setpoint={self.agc_setpoint2}'
        sample_rate = self._dual_rate_hz()

        ch_opts = ''
        if self.squelch_threshold2 != 0:
            ch_opts += f'      squelch_threshold = {self.squelch_threshold2};\n'
        if self.ampfactor2 != 1.0:
            ch_opts += f'      ampfactor = {self.ampfactor2};\n'
        if self.lowpass2 != 2500:
            ch_opts += f'      lowpass = {self.lowpass2};\n'
        if self.highpass2 != 100:
            ch_opts += f'      highpass = {self.highpass2};\n'
        if self.channel_bw2 > 0:
            ch_opts += f'      bandwidth = {int(self.channel_bw2)};\n'

        dev_opts = ''
        if self.tau2 != 200:
            dev_opts += f'  tau = {self.tau2};\n'

        conf = f'''# Auto-generated by SDRPlugin (SDR2 — Slave / Tuner 2)
{self._airband_globals(self.AIRBAND_STATS_PATH_SDR2)}devices:
({{
  type = "soapysdr";
  device_string = "{self.SLAVE_DEVICE_STRING}";
  device_settings = "{device_settings}";
  mode = "multichannel";
  centerfreq = {self.frequency2};
  sample_rate = {sample_rate};
{gain_line}{dev_opts}
  channels:
  (
    {{
      freq = {self.frequency2};
      modulation = "{self.modulation2}";
{ch_opts}      outputs: (
        {{
          type = "pulse";
          stream_name = "SDR2 {self.frequency2:.3f} MHz";
          sink = "sdr_capture2";
          continuous = {str(self.continuous2).lower()};
          buffer_ms = {self.AIRBAND_PULSE_BUFFER_MS};
          rate_match = true;
        }}
      );
    }}
  );
}});
'''
        proc = subprocess.run(
            ['sudo', 'tee', self.CONFIG_PATH_SDR2],
            input=conf.encode(), capture_output=True, timeout=5
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to write SDR2 config: {proc.stderr.decode()}")

    # -- Internal: rtl_airband process management --
    #
    # rtl_airband is launched WITHOUT '-e'. In rtl_airband, '-e' only means
    # "log to stderr" together with '-F' (foreground); on its own it sets the
    # log destination to NONE, so every message -- pulse underflows, SoapySDR
    # device errors, buffer overflows -- was silently dropped (found
    # 2026-11-14 chasing 43 ms SDR drops). Without '-e' it daemonizes as
    # before and logs to syslog: `journalctl -t rtl_airband`.

    def _restart_rtl_airband(self):
        """Kill and restart rtl_airband processes."""
        try:
            self._write_config()
            self._write_config_sdr2()

            subprocess.run(['sudo', 'killall', '-9', 'rtl_airband'],
                           capture_output=True, timeout=5)
            time.sleep(1)

            # Restart SDRplay API
            try:
                subprocess.run(['sudo', 'systemctl', 'stop', 'sdrplay.service'],
                               capture_output=True, timeout=3)
            except subprocess.TimeoutExpired:
                pass
            subprocess.run(['sudo', 'killall', '-9', 'sdrplay_apiService'],
                           capture_output=True, timeout=3)
            # 2s (not 1s): libusb needs a beat to release the RSPduo's
            # interface handles before the next sdrplay_apiService start
            # re-claims them. Shorter gaps triggered the "device still
            # referenced" warning + SEGV cascade on 2026-04-19.
            time.sleep(2)
            subprocess.run(['sudo', 'systemctl', 'start', 'sdrplay.service'],
                           capture_output=True, timeout=10)
            time.sleep(5)

            # Start SDR1 (Master)
            subprocess.Popen(['rtl_airband', '-c', self.CONFIG_PATH],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            alive = False
            for _ in range(5):
                time.sleep(1)
                chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
                if chk.returncode == 0:
                    alive = True
                    break
            if not alive:
                return {'ok': False, 'error': 'rtl_airband (SDR1) failed to start'}

            # Start SDR2 (Slave)
            time.sleep(3)
            if os.path.exists(self.CONFIG_PATH_SDR2):
                subprocess.Popen(['rtl_airband', '-c', self.CONFIG_PATH_SDR2],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(2)

            self._save_settings()
            return {'ok': True}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def _start_rtl_airband_only(self):
        """Start rtl_airband processes without restarting sdrplay API service.

        Used during initial setup — assumes sdrplay_apiService is already running.
        The heavy _restart_rtl_airband() (which kills sdrplay API) is only for
        explicit tune/restart commands from the UI.
        """
        # Wait for sdrplay_apiService to be ready
        for _w in range(15):
            chk = subprocess.run(['systemctl', 'is-active', 'sdrplay.service'],
                                 capture_output=True, text=True, timeout=2)
            if chk.stdout.strip() == 'active':
                time.sleep(2)  # Extra settle time after service reports active
                break
            time.sleep(1)
        else:
            print("  Warning: sdrplay.service not active — starting it")
            subprocess.run(['sudo', 'systemctl', 'start', 'sdrplay.service'],
                           capture_output=True, timeout=10)
            time.sleep(8)  # sdrplay needs time to initialize hardware

        # Start SDR1 (Master) — capture stderr briefly to diagnose failures
        _sdr1_err = subprocess.PIPE
        _sdr1_proc = subprocess.Popen(['rtl_airband', '-c', self.CONFIG_PATH],
                         stdout=subprocess.DEVNULL, stderr=_sdr1_err)
        alive = False
        for _ in range(5):
            time.sleep(1)
            chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
            if chk.returncode == 0:
                alive = True
                break
        if not alive:
            _err = ''
            try:
                _err = _sdr1_proc.stderr.read(2048).decode(errors='replace') if _sdr1_proc.stderr else ''
            except Exception:
                log_exc()
            print(f"  Warning: rtl_airband (SDR1) failed to start")
            if _err:
                print(f"  SDR1 stderr: {_err[:500]}")
            return

        # Start SDR2 (Slave) — must start after Master
        time.sleep(3)
        if os.path.exists(self.CONFIG_PATH_SDR2):
            subprocess.run(['rtl_airband', '-c', self.CONFIG_PATH_SDR2],
                           capture_output=True, timeout=10)
            time.sleep(2)
            chk2 = subprocess.run(['pgrep', '-c', 'rtl_airband'], capture_output=True, timeout=2)
            count = int(chk2.stdout.decode().strip()) if chk2.returncode == 0 else 0
            if count < 2:
                print("  Warning: rtl_airband (SDR2) failed to start")

    def _start_rtl_airband_single_only(self):
        """Start single rtl_airband process without restarting sdrplay API service."""
        # Wait for sdrplay_apiService
        for _w in range(15):
            chk = subprocess.run(['systemctl', 'is-active', 'sdrplay.service'],
                                 capture_output=True, text=True, timeout=2)
            if chk.stdout.strip() == 'active':
                time.sleep(2)
                break
            time.sleep(1)
        else:
            print("  Warning: sdrplay.service not active — starting it")
            subprocess.run(['sudo', 'systemctl', 'start', 'sdrplay.service'],
                           capture_output=True, timeout=10)
            time.sleep(8)

        # Start single rtl_airband
        subprocess.Popen(['rtl_airband', '-c', self.CONFIG_PATH_SINGLE],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        alive = False
        for _ in range(5):
            time.sleep(1)
            chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
            if chk.returncode == 0:
                alive = True
                break
        if not alive:
            print("  Warning: rtl_airband (single) failed to start")

    def _stop_rtl_airband(self):
        """Stop all rtl_airband processes."""
        subprocess.run(['sudo', 'killall', '-9', 'rtl_airband'],
                       capture_output=True, timeout=5)

    def _apply_settings(self, **kwargs):
        """Update SDR1 tuning and restart."""
        if 'sample_rate' in kwargs:
            prob = sample_rate_problem(min(float(kwargs['sample_rate']), 2.0), single=False)
            if prob:
                return {'ok': False, 'error': prob}
        for key, (typ, _default) in self._SETTING_KEYS.items():
            if key in kwargs:
                try:
                    setattr(self, key, typ(kwargs[key]))
                except (ValueError, TypeError):
                    log_exc()
        return self._restart_rtl_airband()

    def _apply_settings_sdr2(self, **kwargs):
        """Update SDR2 tuning and restart."""
        sdr2_keys = {k for k in self._SETTING_KEYS if k.endswith('2')}
        for key in sdr2_keys:
            if key in kwargs:
                typ = self._SETTING_KEYS[key][0]
                try:
                    setattr(self, key, typ(kwargs[key]))
                except (ValueError, TypeError):
                    log_exc()
        return self._restart_rtl_airband()

    # ── Single-tuner mode ───────────────────────────────────────────────────

    def _airband_globals(self, stats_path):
        """Top-level rtl_airband settings shared by every generated config."""
        return (f'stats_filepath = "{stats_path}";\n'
                f'stats_update_interval = {float(self.AIRBAND_STATS_INTERVAL_S)};\n')

    def _write_config_single(self):
        """Generate single-tuner multi-channel rtl_airband config."""
        if not self._single_channels:
            raise RuntimeError("No channels configured for single-tuner mode")
        print(f"  [SDR] Writing single config: center={self._single_centerfreq:.3f} MHz, "
              f"sr={self._single_sample_rate} MHz, {len(self._single_channels)} ch")

        # Normalize channel keys (UI may send 'frequency' instead of 'freq')
        for ch in self._single_channels:
            if 'frequency' in ch and 'freq' not in ch:
                ch['freq'] = ch.pop('frequency')
            if 'squelch' in ch and 'squelch_threshold' not in ch:
                ch['squelch_threshold'] = ch.pop('squelch')

        # Validate all channels fit within bandwidth
        half_bw = self._single_sample_rate / 2.0
        for ch in self._single_channels:
            offset = abs(ch['freq'] - self._single_centerfreq)
            if offset > half_bw:
                raise RuntimeError(
                    f"Channel {ch['freq']:.3f} MHz is {offset:.3f} MHz from center "
                    f"({self._single_centerfreq:.3f} MHz) but bandwidth is only "
                    f"+/-{half_bw:.3f} MHz")

        # Device settings
        settings_parts = [
            f'biasT_ctrl={str(self._single_bias_t).lower()}',
            f'rfnotch_ctrl={str(self._single_rf_notch).lower()}',
            f'dabnotch_ctrl={str(self._single_dab_notch).lower()}',
            f'iqcorr_ctrl={str(self._single_iq_correction).lower()}',
            f'extref_ctrl={str(self._single_external_ref).lower()}',
            f'agc_setpoint={self._single_agc_setpoint}',
        ]
        gain_line = ''
        if self._single_gain_mode == 'manual':
            gain_line = f'  gain = "RFGR={self._single_rfgr},IFGR={self._single_ifgr}";'

        dev_opts = ''
        if self._single_correction != 0.0:
            dev_opts += f'  correction = {self._single_correction};\n'
        if self._single_antenna:
            dev_opts += f'  antenna = "{self._single_antenna}";\n'

        # Build channels block
        channel_blocks = []
        for i, ch in enumerate(self._single_channels):
            ch_opts = ''
            sq = ch.get('squelch_threshold', 0)
            if sq != 0:
                ch_opts += f'      squelch_threshold = {sq};\n'
            amp = ch.get('ampfactor', 1.0)
            if amp != 1.0:
                ch_opts += f'      ampfactor = {float(amp)};\n'
            lp = ch.get('lowpass', 2500)
            if lp != 2500:
                ch_opts += f'      lowpass = {int(lp)};\n'
            hp = ch.get('highpass', 100)
            if hp != 100:
                ch_opts += f'      highpass = {int(hp)};\n'
            cbw = ch.get('channel_bw', 0.0)
            if cbw > 0:
                ch_opts += f'      bandwidth = {int(cbw)};\n'
            tau = ch.get('tau', self._single_tau)
            if tau != 200:
                ch_opts += f'      tau = {int(tau)};\n'
            continuous = ch.get('continuous', True)
            label = ch.get('label', f'Ch{i+1}')

            # Route each channel to its own PipeWire sink for independent audio
            sink_name = 'sdr_capture' if i == 0 else f'sdr_capture{i + 1}'

            block = (
                f'    {{\n'
                f'      freq = {ch["freq"]};\n'
                f'      modulation = "{ch.get("modulation", "nfm")}";\n'
                f'{ch_opts}'
                f'      outputs: (\n'
                f'        {{\n'
                f'          type = "pulse";\n'
                f'          stream_name = "SDR {label} {ch["freq"]:.3f} MHz";\n'
                f'          sink = "{sink_name}";\n'
                f'          continuous = {str(continuous).lower()};\n'
                f'          buffer_ms = {self.AIRBAND_PULSE_BUFFER_MS};\n'
                f'          rate_match = true;\n'
                f'        }}\n'
                f'      );\n'
                f'    }}'
            )
            channel_blocks.append(block)

        channels_str = ',\n'.join(channel_blocks)

        conf = (
            f'# Auto-generated by SDRPlugin (Single Tuner Mode)\n'
            f'{self._airband_globals(self.AIRBAND_STATS_PATH)}'
            f'devices:\n'
            f'({{\n'
            f'  type = "soapysdr";\n'
            f'  device_string = "{self.SINGLE_DEVICE_STRING}";\n'
            f'  device_settings = "{",".join(settings_parts)}";\n'
            f'  mode = "multichannel";\n'
            f'  centerfreq = {self._single_centerfreq};\n'
            f'  sample_rate = {self._single_rate_hz()};\n'
            f'{gain_line}\n'
            f'{dev_opts}'
            f'  channels:\n'
            f'  (\n'
            f'{channels_str}\n'
            f'  );\n'
            f'}});\n'
        )
        proc = subprocess.run(
            ['sudo', 'tee', self.CONFIG_PATH_SINGLE],
            input=conf.encode(), capture_output=True, timeout=5
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to write single config: {proc.stderr.decode()}")

    def _restart_rtl_airband_single(self):
        """Kill and restart rtl_airband in single-tuner mode."""
        _t0 = time.monotonic()
        try:
            self._write_config_single()
            print(f"  [SDR] Single config written: {len(self._single_channels)} channels, center={self._single_centerfreq} MHz, sr={self._single_sample_rate} MHz")

            subprocess.run(['sudo', 'killall', '-9', 'rtl_airband'],
                           capture_output=True, timeout=5)
            time.sleep(1)

            # Restart SDRplay API
            try:
                subprocess.run(['sudo', 'systemctl', 'stop', 'sdrplay.service'],
                               capture_output=True, timeout=3)
            except subprocess.TimeoutExpired:
                pass
            subprocess.run(['sudo', 'killall', '-9', 'sdrplay_apiService'],
                           capture_output=True, timeout=3)
            # See _restart_rtl_airband(): 2s grace for libusb to release
            # USB handles avoids the SEGV cascade during rapid mode switches.
            time.sleep(2)
            subprocess.run(['sudo', 'systemctl', 'start', 'sdrplay.service'],
                           capture_output=True, timeout=10)
            time.sleep(5)

            # Start single rtl_airband process
            subprocess.Popen(['rtl_airband', '-c', self.CONFIG_PATH_SINGLE],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            alive = False
            for _ in range(5):
                time.sleep(1)
                chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
                if chk.returncode == 0:
                    alive = True
                    break
            if not alive:
                return {'ok': False, 'error': 'rtl_airband (single) failed to start'}

            # Verify exactly ONE process
            chk = subprocess.run(['pgrep', '-c', 'rtl_airband'], capture_output=True, timeout=2)
            count = int(chk.stdout.decode().strip()) if chk.returncode == 0 else 0

            self._save_settings()
            _elapsed = (time.monotonic() - _t0) * 1000
            print(f"  [SDR] Single restart complete: {count} process(es), {_elapsed:.0f}ms")
            return {
                'ok': True,
                'mode': 'single',
                'process_count': count,
                'channels': len(self._single_channels),
                'restart_ms': round(_elapsed),
            }
        except Exception as e:
            _elapsed = (time.monotonic() - _t0) * 1000
            print(f"  [SDR] Single restart FAILED after {_elapsed:.0f}ms: {e}")
            return {'ok': False, 'error': str(e)}

    def _switch_mode(self, new_mode):
        """Switch between 'dual' and 'single' mode. Stops all processes first."""
        _t0 = time.monotonic()
        print(f"  [SDR] Mode switch: {self._sdr_mode} → {new_mode}")
        if new_mode not in ('dual', 'single'):
            return {'ok': False, 'error': f'Invalid mode: {new_mode}'}
        if new_mode == self._sdr_mode:
            return {'ok': True, 'mode': self._sdr_mode, 'message': 'Already in this mode'}

        # Step 1: Stop everything
        self._stop_rtl_airband()
        time.sleep(1)

        # Verify stopped
        chk = subprocess.run(['pgrep', 'rtl_airband'], capture_output=True, timeout=2)
        if chk.returncode == 0:
            # Force kill
            subprocess.run(['sudo', 'killall', '-9', 'rtl_airband'], capture_output=True, timeout=5)
            time.sleep(1)

        # Step 2: Clean up current captures
        if self._tuner1:
            self._tuner1.cleanup()
            self._tuner1 = None
        if self._tuner2:
            self._tuner2.cleanup()
            self._tuner2 = None

        # Step 3: Switch mode
        old_mode = self._sdr_mode
        self._sdr_mode = new_mode
        self._save_settings()

        # Step 4: Restart in new mode
        if new_mode == 'single':
            result = self._restart_rtl_airband_single()
        else:
            result = self._restart_rtl_airband()

        if not result.get('ok'):
            # Rollback
            self._sdr_mode = old_mode
            self._save_settings()
            return {'ok': False, 'error': f'Mode switch failed: {result.get("error", "unknown")}',
                    'mode': old_mode}

        # Step 5: Re-setup captures
        config = self._config
        sdr1_device = config.SDR_DEVICE_NAME
        sink1 = sdr1_device.split(':', 1)[1] if ':' in sdr1_device else sdr1_device

        if new_mode == 'single':
            self._tuner1 = _TunerCapture('SDR-Ch1', config, sink1, self._processor1, filter_spec=lambda: self._voice_filter_spec(1))
            self._tuner1.setup()
            if len(self._single_channels) >= 2:
                sdr2_device = config.SDR2_DEVICE_NAME
                sink2 = sdr2_device.split(':', 1)[1] if ':' in sdr2_device else sdr2_device
                self._tuner2 = _TunerCapture('SDR-Ch2', config, sink2, self._processor2, filter_spec=lambda: self._voice_filter_spec(2))
                self._tuner2.setup()
            else:
                self._tuner2 = None
        else:
            sdr2_device = config.SDR2_DEVICE_NAME
            sink2 = sdr2_device.split(':', 1)[1] if ':' in sdr2_device else sdr2_device
            self._tuner1 = _TunerCapture('SDR1', config, sink1, self._processor1, filter_spec=lambda: self._voice_filter_spec(1))
            self._tuner1.setup()
            if config.ENABLE_SDR2:
                self._tuner2 = _TunerCapture('SDR2', config, sink2, self._processor2, filter_spec=lambda: self._voice_filter_spec(2))
                self._tuner2.setup()

        # Step 6: Closed-loop verification
        chk = subprocess.run(['pgrep', '-c', 'rtl_airband'], capture_output=True, timeout=2)
        count = int(chk.stdout.decode().strip()) if chk.returncode == 0 else 0
        expected = 1 if new_mode == 'single' else 2

        _elapsed = (time.monotonic() - _t0) * 1000
        print(f"  [SDR] Mode switch complete: {new_mode}, {count} processes, {_elapsed:.0f}ms")
        return {
            'ok': True,
            'mode': new_mode,
            'process_count': count,
            'expected_processes': expected,
            'capture_active': self._tuner1.active if self._tuner1 else False,
            'switch_ms': round(_elapsed),
        }

    def _apply_single_settings(self, cmd):
        """Update single-mode device settings and restart."""
        if 'sample_rate' in cmd:
            prob = sample_rate_problem(cmd['sample_rate'], single=True)
            if prob:
                return {'ok': False, 'error': prob}
            cmd['sample_rate'] = float(cmd['sample_rate'])
        self._sdr_mode = 'single'
        for attr in ('centerfreq', 'sample_rate', 'antenna', 'gain_mode',
                     'correction', 'tau'):
            if attr in cmd:
                setattr(self, f'_single_{attr}', cmd[attr])
        for attr in ('rfgr', 'ifgr', 'agc_setpoint'):
            if attr in cmd:
                setattr(self, f'_single_{attr}', int(cmd[attr]))
        for attr in ('bias_t', 'rf_notch', 'dab_notch', 'iq_correction', 'external_ref'):
            if attr in cmd:
                setattr(self, f'_single_{attr}', bool(cmd[attr]))
        if 'channels' in cmd:
            # Normalize channel keys
            chs = []
            for ch in cmd['channels']:
                if 'frequency' in ch and 'freq' not in ch:
                    ch['freq'] = ch.pop('frequency')
                if 'squelch' in ch and 'squelch_threshold' not in ch:
                    ch['squelch_threshold'] = ch.pop('squelch')
                chs.append(ch)
            self._single_channels = chs
        return self._restart_rtl_airband_single()

    def _add_single_channel(self, cmd):
        """Add a channel to single-mode config."""
        if len(self._single_channels) >= self.MAX_SINGLE_CHANNELS:
            return {'ok': False, 'error': f'Maximum {self.MAX_SINGLE_CHANNELS} channels'}
        freq = cmd.get('freq')
        if not freq:
            return {'ok': False, 'error': 'freq required'}
        freq = float(freq)
        # Validate fits in bandwidth
        half_bw = self._single_sample_rate / 2.0
        if abs(freq - self._single_centerfreq) > half_bw:
            return {'ok': False, 'error': (
                f'{freq:.3f} MHz outside tunable band '
                f'({self._single_centerfreq - half_bw:.3f} - '
                f'{self._single_centerfreq + half_bw:.3f} MHz)')}
        ch = {
            'freq': freq,
            'modulation': cmd.get('modulation', 'nfm'),
            'squelch_threshold': int(cmd.get('squelch_threshold', -26)),
            'label': cmd.get('label', f'Ch {len(self._single_channels) + 1}'),
            'tau': int(cmd.get('tau', self._single_tau)),
            'ampfactor': float(cmd.get('ampfactor', 1.0)),
            'lowpass': int(cmd.get('lowpass', 2500)),
            'highpass': int(cmd.get('highpass', 100)),
            'channel_bw': float(cmd.get('channel_bw', 0.0)),
            'continuous': bool(cmd.get('continuous', True)),
        }
        self._single_channels.append(ch)
        return self._restart_rtl_airband_single()

    def _remove_single_channel(self, index, freq=None):
        """Remove a channel by index. With `freq` (MHz, as the page saw it) the
        channel at that index must still be on it: a page whose list was out
        of date could otherwise remove a different channel."""
        try:
            index = int(index)
        except (ValueError, TypeError):
            return {'ok': False, 'error': f'Invalid channel index: {index}'}
        if index < 0 or index >= len(self._single_channels):
            return {'ok': False, 'error': f'Invalid channel index: {index}'}
        if len(self._single_channels) <= 1:
            return {'ok': False, 'error': 'Cannot remove last channel'}
        if freq is not None:
            ch = self._single_channels[index]
            have = ch.get('frequency', ch.get('freq'))
            try:
                if have is None or abs(float(have) - float(freq)) > 0.0005:
                    return {'ok': False, 'error': f'Channel {index + 1} is now {have} MHz, not {freq}: '
                                                  'reload the page and try again'}
            except (TypeError, ValueError):
                return {'ok': False, 'error': f'Invalid frequency: {freq}'}
        self._single_channels.pop(index)
        return self._restart_rtl_airband_single()

    def _update_single_channel(self, index, cmd):
        """Update a specific channel's settings."""
        try:
            index = int(index)
        except (ValueError, TypeError):
            return {'ok': False, 'error': f'Invalid channel index: {index}'}
        if index < 0 or index >= len(self._single_channels):
            return {'ok': False, 'error': f'Invalid channel index: {index}'}
        ch = self._single_channels[index]
        for key in ('freq', 'modulation', 'squelch_threshold', 'ampfactor',
                     'lowpass', 'highpass', 'channel_bw',
                     'tau', 'continuous', 'label'):
            if key in cmd:
                ch[key] = cmd[key]
        return self._restart_rtl_airband_single()
