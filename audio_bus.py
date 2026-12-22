"""Audio Bus System — v2.0 mixer replacement.

Bus-based audio routing with priority-based ducking. Replaces the monolithic
AudioMixer class with a generic system where sources and sinks are assigned
to named busses, and bus type determines behaviour.

See docs/mixer-v2-design.md for architecture.
See docs/mixer-v2-progress.md for status.
"""

import collections
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from audio_util import pcm_db, apply_gain, pcm_rms, rms_to_level


# ---------------------------------------------------------------------------
# v3.5-E.1: per-source get_audio() timing
# ---------------------------------------------------------------------------
# All bus types call source.get_audio(chunk_size) on every tick. Sources
# can do real work in get_audio (KV4P Opus decode + adaptive PLL resampler,
# file decode-on-demand, etc.) and any of them can stall the tick. Without
# per-source timing we can't tell which one to convert to push-from-reader-
# thread first.
#
# Module-level dict keyed by source.name. BusManager owns the snapshot
# surface (get_source_stats / /sourcestats / bus_source_stats MCP).
SOURCE_STATS = {}


def _record_source_call(name, dur_ms, returned_audio):
    """Record one source.get_audio() call. Cheap; safe from any thread."""
    s = SOURCE_STATS.get(name)
    if s is None:
        s = {
            'calls': 0,
            'no_audio': 0,        # times get_audio returned None
            'total_ms': 0.0,
            'max_ms': 0.0,
            'last_call_mono': 0.0,
        }
        SOURCE_STATS[name] = s
    s['calls'] += 1
    if returned_audio is None:
        s['no_audio'] += 1
    s['total_ms'] += dur_ms
    if dur_ms > s['max_ms']:
        s['max_ms'] = dur_ms
    s['last_call_mono'] = time.monotonic()


def _timed_get_audio(source, chunk_size):
    """Wrapper around source.get_audio() that records timing into SOURCE_STATS.

    Sources are expected to return (audio_bytes_or_None, ptt_flag). The
    name used for the stats key falls back to the class name if the
    source doesn't expose one.
    """
    _t0 = time.monotonic()
    audio, ptt = source.get_audio(chunk_size)
    _dur_ms = (time.monotonic() - _t0) * 1000
    _name = getattr(source, 'name', None) or type(source).__name__
    _record_source_call(_name, _dur_ms, audio)
    # int16 PCM must be even-length: a ragged chunk from any source would
    # raise in np.frombuffer inside the mix and kill the whole bus tick.
    # This is the single choke point every bus source passes through.
    if (audio is not None and isinstance(audio, (bytes, bytearray, memoryview))
            and len(audio) & 1):
        audio = bytes(audio)[:-1]
    return audio, ptt


# ---------------------------------------------------------------------------
# Module-level audio utilities
# ---------------------------------------------------------------------------

def check_signal_instant(audio_data, threshold_db=-60.0):
    """Check if audio contains signal above threshold (instant, no hysteresis).

    Returns True if RMS level exceeds threshold_db (relative to 16-bit full scale).
    """
    if not audio_data:
        return False
    try:
        return pcm_db(audio_data) > threshold_db
    except Exception:
        return False


def _soft_limit(mixed):
    """Soft tanh limiter: compress peaks above the knee in a float32 array.

    Broadcast-style — signal below the knee passes untouched, peaks above
    it approach full scale asymptotically instead of clipping.
    """
    _KNEE = 24000.0
    _MAX = 32767.0
    abs_mixed = np.abs(mixed)
    over = abs_mixed > _KNEE
    if np.any(over):
        excess = (abs_mixed[over] - _KNEE) / (_MAX - _KNEE)
        compressed = _KNEE + (_MAX - _KNEE) * np.tanh(excess)
        mixed[over] = np.sign(mixed[over]) * compressed
    return mixed


def mix_audio_streams(audio1, audio2):
    """Additive mixing of two PCM streams with soft tanh limiter.

    When the streams differ in length the shorter is padded with silence —
    truncating (the old behaviour) chopped the tail off the longer stream
    whenever any source returned a ragged final chunk.
    """
    arr1 = np.frombuffer(audio1, dtype=np.int16).astype(np.float32)
    arr2 = np.frombuffer(audio2, dtype=np.int16).astype(np.float32)

    if len(arr1) != len(arr2):
        n = max(len(arr1), len(arr2))
        if len(arr1) < n:
            arr1 = np.concatenate([arr1, np.zeros(n - len(arr1), dtype=np.float32)])
        else:
            arr2 = np.concatenate([arr2, np.zeros(n - len(arr2), dtype=np.float32)])

    mixed = arr1 + arr2
    return _soft_limit(mixed).astype(np.int16).tobytes()


def additive_mix(streams):
    """Mix N PCM streams: one int-domain sum, one soft-limiter pass.

    The old pairwise chaining through mix_audio_streams re-compressed the
    earlier pairs on every subsequent mix and made the result depend on
    stream order. Summing once and limiting once treats all streams equally.
    Returns None if no streams provided.
    """
    present = [p for p in streams if p is not None]
    if not present:
        return None
    if len(present) == 1:
        return present[0]
    arrs = [np.frombuffer(p, dtype=np.int16).astype(np.float32) for p in present]
    n = max(len(a) for a in arrs)
    mixed = np.zeros(n, dtype=np.float32)
    for a in arrs:
        mixed[:len(a)] += a
    return _soft_limit(mixed).astype(np.int16).tobytes()


def apply_fade_in(pcm, fade_samples=480):
    """Apply linear fade-in (0→1) over first fade_samples samples (10ms at 48kHz)."""
    arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    fade_len = min(fade_samples, len(arr))
    if fade_len > 0:
        arr[:fade_len] *= np.linspace(0.0, 1.0, fade_len)
    return arr.astype(np.int16).tobytes()


def apply_fade_out(pcm):
    """Apply linear fade-out (1→0) over entire chunk."""
    arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if len(arr) > 0:
        arr *= np.linspace(1.0, 0.0, len(arr))
    return arr.astype(np.int16).tobytes()


# ---------------------------------------------------------------------------
# Off-tick PTT
# ---------------------------------------------------------------------------
#
# Keying a radio blocks: CAT RTS switching plus the HID write measures
# 150-600 ms, and the link-endpoint data-mode path sleeps another 0.5 s on
# top. Done inline on the bus tick that stalls EVERY bus, not just the one
# keying. Worse, firing one thread per transition (the pre-2026-07 SoloBus
# behaviour) gave no ordering guarantee: a slow ON could land after the OFF
# that followed it and leave the transmitter keyed.
#
# _PttWorker fixes both: one thread per radio (or radio group) applying the
# latest requested state in order. PTT is level-based, so intermediate
# transitions coalesce safely.

def _apply_ptt_to_radio(radio, state, label='bus'):
    """Apply one PTT state to one radio. Called only from a _PttWorker.

    False means the radio refused or failed. A radio that can't tell counts
    as done.
    """
    try:
        if radio is None:
            return True
        # Link endpoints in data mode have handed their sound card to
        # direwolf — switch back to audio before keying or TX is silent.
        if state and hasattr(radio, 'endpoint_name'):
            _ep_name = radio.endpoint_name
            _gw = getattr(radio, '_gateway', None)
            _ep_status = _gw._link_last_status.get(_ep_name, {}) if _gw else {}
            if _ep_status.get('mode', '') == 'data':
                print(f"  [PTT:{label}] WARNING: {_ep_name} is in DATA mode "
                      f"— auto-switching to audio for TX")
                radio.execute({'cmd': 'mode', 'args': 'audio'})
                time.sleep(0.5)  # let mode switch settle
        if hasattr(radio, 'execute'):
            # The owner lets a radio that an operator is also keying stay
            # keyed when this bus lets go (see PttHolds).
            r = radio.execute({'cmd': 'ptt', 'state': state, 'owner': f'bus:{label}'})
            return not (isinstance(r, dict) and r.get('ok') is False)
        if state and hasattr(radio, 'ptt_on'):
            radio.ptt_on()
        elif not state and hasattr(radio, 'ptt_off'):
            radio.ptt_off()
        return True
    except Exception as e:
        print(f"  [PTT:{label}] error on {type(radio).__name__}: {e}")
        return False


class _PttWorker:
    """Serialised off-tick PTT applier for one radio (or one fan-out group).

    request() never blocks the caller. `applied` is True only once a radio has
    accepted the key, which lags the request by however long that takes —
    callers gate TX audio on it so nothing is transmitted into an unkeyed
    radio. A key-up that fails is retried every RETRY seconds for as long as
    the bus still wants it.
    """

    RETRY = 1.0
    MUTE_POLL = 0.2

    def __init__(self, label, radios_fn):
        self.label = label
        self._radios_fn = radios_fn   # callable -> iterable of radio objects
        self._desired = False
        self._sent = None             # last state sent to the radios
        self._applied = None          # None = nothing applied yet
        self._failed = []             # radios that did not take the key
        self._muted_out = []          # radios left (or taken) off air by tx_muted
        self._retry_at = 0.0
        self._thread = None
        self._running = False
        self._closed = False
        self._evt = threading.Event()

    @property
    def applied(self):
        """True/False once a state has reached the hardware, else None."""
        return self._applied

    def request(self, state):
        """Ask for a PTT state; applied off-tick, latest request wins."""
        if self._closed:
            return      # a straggling tick must not key a bus that is gone
        self._desired = bool(state)
        if self._thread is None or not self._thread.is_alive():
            self._running = True
            self._thread = threading.Thread(
                target=self._loop, daemon=True, name=f"PTT-{self.label}")
            self._thread.start()
        self._evt.set()

    def shutdown(self, timeout=2.5):
        """Stop the worker, unkeying first so a teardown mid-transmission
        doesn't strand the radio keyed (routing reloads call this).

        The worker does the unkeying itself on its way out, so a key-up still
        in flight now is undone even if it outlasts *timeout*.
        """
        self._closed = True
        self._desired = False
        self._running = False
        self._evt.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)

    def _loop(self):
        while True:
            # Read _running before _desired: shutdown() sets them in the other
            # order, so a last pass always sees the final "off".
            last = not self._running
            self._apply(self._desired)
            if last:
                return
            if self._failed:
                wait = self.RETRY
            else:       # while keyed, notice a TX mute promptly
                wait = self.MUTE_POLL if self._desired else 5.0
            self._evt.wait(timeout=wait)
            self._evt.clear()

    def _apply(self, want):
        if want:
            self._follow_mutes()
        if want != self._sent:
            radios = list(self._radios_fn())
            # A TX-muted radio is never keyed: dropping only its audio would
            # leave a dead carrier on the air.
            self._muted_out = [r for r in radios if want and getattr(r, 'tx_muted', False)]
            if self._muted_out:
                radios = [r for r in radios if not getattr(r, 'tx_muted', False)]
        elif want and self._failed and time.monotonic() >= self._retry_at:
            radios = self._failed
        else:
            return
        self._sent = want
        failed = [r for r in radios if not _apply_ptt_to_radio(r, want, self.label)]
        if failed and want and not self._failed:
            print(f"  [PTT:{self.label}] key-up failed, retrying while the bus "
                  f"still wants to transmit")
        # An unkey that fails is the radio's own business: the plugin or the
        # endpoint keeps at it.
        self._failed = failed if want else []
        self._retry_at = time.monotonic() + self.RETRY * 0.9
        if not want:
            self._applied = False
        elif len(failed) < len(radios) or not radios:
            self._applied = True
        elif not self._applied:
            self._applied = False

    def _follow_mutes(self):
        """Mid-transmission: unkey a radio muted since the key-up, key one
        that was unmuted."""
        if not self._sent:
            return
        for r in self._radios_fn():
            muted = bool(getattr(r, 'tx_muted', False))
            held_off = any(r is x for x in self._muted_out)
            if muted and not held_off:
                self._muted_out.append(r)
                self._failed = [x for x in self._failed if x is not r]
                _apply_ptt_to_radio(r, False, self.label)
            elif held_off and not muted:
                self._muted_out = [x for x in self._muted_out if x is not r]
                if not _apply_ptt_to_radio(r, True, self.label):
                    self._failed.append(r)
                    self._retry_at = time.monotonic() + self.RETRY * 0.9


class _PreKeyBuffer:
    """Parks TX audio produced while a PTT key is still being applied.

    With PTT off-tick, audio pushed during the 150-600 ms key-up window
    reaches a radio that isn't transmitting yet and is simply lost — the
    first syllable of every transmission. Chunks wait here and flush in
    order once the key lands.

    Bounded: oldest chunks drop past *max_ms* so a slow or failed key can't
    build unbounded latency. Steady state (key already applied) is a no-op.
    """

    def __init__(self, max_ms=500, rate=48000):
        self._buf = collections.deque()
        self._bytes = 0
        self._max_bytes = int(max_ms * rate * 2 / 1000)  # 16-bit mono

    def hold(self, pcm):
        """Stash a chunk, dropping the oldest if over budget."""
        if not pcm:
            return
        self._buf.append(pcm)
        self._bytes += len(pcm)
        while self._bytes > self._max_bytes and len(self._buf) > 1:
            self._bytes -= len(self._buf.popleft())

    def flush(self):
        """Return everything held (oldest first) and empty the buffer."""
        if not self._buf:
            return b''
        out = b''.join(self._buf)
        self._buf.clear()
        self._bytes = 0
        return out

    def clear(self):
        self._buf.clear()
        self._bytes = 0


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class BusOutput:
    """Output produced by a bus each tick."""
    audio: dict = field(default_factory=dict)           # {sink_name: pcm_bytes}
    ptt: dict = field(default_factory=dict)             # {radio_name: bool}
    active_sources: list = field(default_factory=list)   # source names with audio
    ducked_sources: list = field(default_factory=list)   # source names that were ducked
    status: dict = field(default_factory=dict)           # trace state, extra outputs

    @property
    def mixed_audio(self):
        """Convenience: return the first sink's audio (all sinks get same mix on ListenBus)."""
        for v in self.audio.values():
            return v
        return None


class SourceSlot:
    """Per-source per-bus state. Tracks signal detection, ducking, and inclusion."""

    def __init__(self, source, bus_priority, duckable=True, deterministic=False, routing_id=None):
        self.source = source
        self.bus_priority = bus_priority
        self.duckable = duckable
        self.deterministic = deterministic
        # Routing graph id (e.g. 'sdr1', 'sdr2', 'aioc') — distinct from
        # source.name, used for attributing audio back to the original node.
        self.routing_id = routing_id

        # Signal detection (hysteresis)
        self.has_signal = False
        self.signal_continuous_start = 0.0
        self.last_signal_time = 0.0
        self.last_silence_time = 0.0

        # Inclusion (instant attack + held release)
        self.hold_until = 0.0
        self.prev_included = False

        # Peer ducking
        self.ducked_by_peer = False
        self.duck_cooldown_until = 0.0


class DuckGroup:
    """Cross-tier duck state machine.

    Manages the relationship between "ducker" sources (higher priority, not
    duckable) and "duckee" sources (lower priority, duckable). When duckers
    have signal, duckees are suppressed.

    Handles blob gap hold, transition padding, and reduck inhibit — all the
    proven mechanisms from the v1 mixer, but with no source-name references.
    """

    def __init__(self, switch_padding_time=1.0, reduck_inhibit_time=2.0,
                 blob_gap_hold_time=1.0):
        self.is_ducked = False
        self.prev_signal = False
        self.padding_end_time = 0.0
        self.transition_type = None         # 'out' = duck starting
        self.last_audio_time = 0.0          # for blob gap hold
        self.duck_in_time = 0.0             # for reduck inhibit
        self.duckee_active_at_transition = False

        self.switch_padding_time = switch_padding_time
        self.reduck_inhibit_time = reduck_inhibit_time
        self.blob_gap_hold_time = blob_gap_hold_time

    def update(self, ducker_has_signal, duckee_any_active, current_time):
        """Update duck state. Returns (should_duck, in_padding).

        should_duck: True if duckees should be suppressed this tick.
        in_padding: True if we're in the silence window of a transition.
        """
        # Blob gap hold: if ducker had signal recently, hold the duck state
        if ducker_has_signal:
            self.last_audio_time = current_time
        elif self.is_ducked:
            if current_time - self.last_audio_time < self.blob_gap_hold_time:
                ducker_has_signal = True  # hold through gap

        prev_signal = self.prev_signal
        self.prev_signal = ducker_has_signal

        # Reduck inhibit: block new duck-out for N seconds after duck-in
        reduck_inhibit = (current_time - self.duck_in_time) < self.reduck_inhibit_time

        # Duck-out transition: ducker just became active
        if (not self.is_ducked and ducker_has_signal
                and not prev_signal and not reduck_inhibit):
            self.is_ducked = True
            self.padding_end_time = current_time + self.switch_padding_time
            self.transition_type = 'out'
            self.duckee_active_at_transition = duckee_any_active

        # Duck-in transition: ducker just went inactive
        elif self.is_ducked and not ducker_has_signal and prev_signal:
            self.is_ducked = False
            self.padding_end_time = 0.0
            self.transition_type = None
            self.duck_in_time = current_time  # arm reduck inhibit

        # Compute output
        in_padding = (self.transition_type == 'out'
                      and current_time < self.padding_end_time)

        # During duck-out padding, both ducker and duckee are silenced for
        # a clean transition. After padding expires, only duckees are ducked.
        should_duck = self.is_ducked or in_padding

        return should_duck, in_padding


# ---------------------------------------------------------------------------
# Bus base class
# ---------------------------------------------------------------------------

class AudioBus:
    """Base class for all audio bus types."""

    def __init__(self, name, bus_type, config):
        self.name = name
        self.bus_type = bus_type
        self.config = config
        self.source_slots = []
        self.sink_names = []
        self.enabled = True
        # Tracks the routing_id of the source that contributed the most
        # energy this tick. None when the bus output is silent / mixed
        # with no clear winner. Downstream sinks (transcription) use this
        # to attribute audio back to an upstream node.
        self.last_dominant_source = None

    def add_source(self, source, bus_priority, duckable=True, deterministic=False, routing_id=None):
        """Add a source to this bus with the given priority.

        routing_id is the node id in the routing graph (e.g. 'sdr1'), used
        for attributing audio upstream to the correct source. If omitted,
        falls back to source.name.
        """
        slot = SourceSlot(source, bus_priority, duckable=duckable,
                          deterministic=deterministic, routing_id=routing_id)
        self.source_slots.append(slot)
        self.source_slots.sort(key=lambda s: s.bus_priority)

    def remove_source(self, name):
        """Remove a source by name."""
        self.source_slots = [s for s in self.source_slots if s.source.name != name]

    def add_sink(self, sink_name):
        """Register a sink that receives this bus's output."""
        if sink_name not in self.sink_names:
            self.sink_names.append(sink_name)

    @staticmethod
    def _send_tx(radio, pcm):
        """Push TX audio to a radio, whichever interface it exposes."""
        if radio is None or not pcm:
            return
        if hasattr(radio, 'put_audio'):
            radio.put_audio(pcm)
        elif hasattr(radio, 'write_tx_audio'):
            radio.write_tx_audio(pcm)

    def get_source(self, name):
        """Get a source by name (backward compat with AudioMixer)."""
        for slot in self.source_slots:
            if slot.source.name == name:
                return slot.source
        return None

    def get_source_slot(self, name):
        """Get a SourceSlot by source name."""
        for slot in self.source_slots:
            if slot.source.name == name:
                return slot
        return None

    @property
    def sources(self):
        """List of source objects (backward compat with AudioMixer)."""
        return [slot.source for slot in self.source_slots]

    def tick(self, chunk_size):
        """Process one audio cycle. Override in subclasses."""
        raise NotImplementedError


# ---------------------------------------------------------------------------
# ListenBus — replaces AudioMixer._mix_simultaneous
# ---------------------------------------------------------------------------

class ListenBus(AudioBus):
    """Monitor bus: mix multiple sources with priority-based ducking.

    Sources are partitioned into two tiers:
    - Ducker tier (duckable=False): Radio RX, file playback, announcements, etc.
      When these have signal, duckee tier is suppressed.
    - Duckee tier (duckable=True): SDRs, remote audio, link endpoints, etc.
      Among duckees, lower bus_priority ducks higher (peer ducking).

    Preserves all proven mechanisms: hysteresis attack/release, blob gap hold,
    transition padding, reduck inhibit, peer duck cooldown, fade-in/fade-out.
    """

    def __init__(self, name, config):
        super().__init__(name, 'listen', config)

        # Cross-tier duck state machine
        self.duck_group = DuckGroup(
            switch_padding_time=getattr(config, 'SWITCH_PADDING_TIME', 1.0),
            reduck_inhibit_time=getattr(config, 'REDUCK_INHIBIT_TIME', 2.0),
            blob_gap_hold_time=1.0,
        )

        # Config for signal detection
        self.signal_attack_time = getattr(config, 'SIGNAL_ATTACK_TIME', 2.0)
        self.signal_release_time = getattr(config, 'SIGNAL_RELEASE_TIME', 3.0)
        self.signal_threshold_db = getattr(config, 'SDR_SIGNAL_THRESHOLD', -60.0)
        self.duck_cooldown_time = getattr(config, 'SDR_DUCK_COOLDOWN', 3.0)
        self.verbose = getattr(config, 'VERBOSE_LOGGING', False)

        # Backward compat
        self.call_count = 0
        self.mixing_mode = 'simultaneous'
        self._last_trace_state = {}

    def get_status(self):
        """Get status of all sources (backward compat with AudioMixer)."""
        return [slot.source.get_status() for slot in self.source_slots]

    # -- Signal detection with hysteresis --

    def _update_signal_hysteresis(self, slot, audio_data, current_time):
        """Update slot's hysteresis signal state. Returns slot.has_signal.

        Attack: signal must be continuously present for signal_attack_time.
        Release: silence must persist for signal_release_time.
        Any chunk of silence resets the attack timer.
        """
        signal_now = check_signal_instant(audio_data, self.signal_threshold_db)

        if signal_now:
            slot.last_signal_time = current_time
            if slot.signal_continuous_start == 0.0:
                slot.signal_continuous_start = current_time
        else:
            slot.last_silence_time = current_time
            slot.signal_continuous_start = 0.0

        if not slot.has_signal:
            if slot.signal_continuous_start > 0.0:
                duration = current_time - slot.signal_continuous_start
                if duration >= self.signal_attack_time:
                    slot.has_signal = True
                    if self.verbose:
                        print(f"  [Bus:{self.name}] {slot.source.name} ACTIVATED "
                              f"(continuous signal for {duration:.2f}s)")
        else:
            time_since = current_time - slot.last_signal_time
            if time_since >= self.signal_release_time:
                slot.has_signal = False
                if self.verbose:
                    print(f"  [Bus:{self.name}] {slot.source.name} RELEASED "
                          f"(silent for {time_since:.2f}s)")

        return slot.has_signal

    # -- Main tick --

    def tick(self, chunk_size):
        """Process one audio cycle through the 6-phase mixing pipeline."""
        self.call_count += 1
        current_time = time.monotonic()

        ptt_audio = None
        non_ptt_audio = None
        ptt_required = False
        active_sources = []
        ducked_sources = []

        ducker_slots = [s for s in self.source_slots
                        if not s.duckable and s.source.enabled]
        duckee_slots = [s for s in self.source_slots
                        if s.duckable and s.source.enabled]

        # ── Phase 1: Collect ducker (non-duckable) audio ──
        for slot in ducker_slots:
            audio, ptt = _timed_get_audio(slot.source, chunk_size)
            if audio is None:
                continue
            # Apply per-source gain (routing page slider)
            _boost = getattr(slot.source, 'audio_boost', 1.0)
            if _boost != 1.0 and audio:
                audio = apply_gain(audio, _boost)
            active_sources.append(slot.source.name)
            if ptt and slot.source.ptt_control:
                ptt_required = True
                ptt_audio = audio if ptt_audio is None else mix_audio_streams(ptt_audio, audio)
            else:
                non_ptt_audio = audio if non_ptt_audio is None else mix_audio_streams(non_ptt_audio, audio)

        # ── Phase 2: Cross-tier duck decision ──
        ducker_active = (ptt_audio is not None) or (non_ptt_audio is not None)
        radio_has_signal = False

        if ducker_active:
            # PTT sources are deterministic — immediately active
            ptt_is_active = ptt_audio is not None
            # Non-PTT ducker audio (Radio RX) uses hysteresis
            non_ptt_has_signal = False
            if non_ptt_audio is not None:
                # Use a virtual slot name for the ducker-tier hysteresis
                if not hasattr(self, '_ducker_rx_slot'):
                    self._ducker_rx_slot = SourceSlot(None, -1, duckable=False)
                non_ptt_has_signal = self._update_signal_hysteresis(
                    self._ducker_rx_slot, non_ptt_audio, current_time)
            ducker_active = ptt_is_active or non_ptt_has_signal
            radio_has_signal = non_ptt_has_signal

        duckee_any_active = any(s.prev_included for s in duckee_slots)
        should_duck, in_padding = self.duck_group.update(
            ducker_active, duckee_any_active, current_time)

        # During duck-out padding, silence the ducker audio too for clean transition
        if in_padding and self.duck_group.duckee_active_at_transition:
            non_ptt_audio_for_mix = None
        else:
            non_ptt_audio_for_mix = non_ptt_audio

        # ── Phase 3: Fetch duckee audio (always drain buffers) ──
        duckee_audio = {}
        for slot in duckee_slots:
            audio, _ptt = _timed_get_audio(slot.source, chunk_size)
            # Apply per-source gain (routing page slider)
            _boost = getattr(slot.source, 'audio_boost', 1.0)
            if _boost != 1.0 and audio:
                audio = apply_gain(audio, _boost)
            if should_duck:
                # Partial duck, opt-in. A source exposing `duck_level` (linear
                # gain 0-1) is ATTENUATED rather than dropped, so it stays
                # audible under the ducker — broadcast-style, used by the BGM
                # bed. Every other source has no such attribute and keeps the
                # original hard-mute behaviour exactly.
                _dl = getattr(slot.source, 'duck_level', None)
                if _dl is not None and audio is not None:
                    duckee_audio[slot] = apply_gain(audio, float(_dl))
                    ducked_sources.append(slot.source.name)
                else:
                    duckee_audio[slot] = None  # ducked — discard
                    if audio is not None:
                        ducked_sources.append(slot.source.name)
            else:
                duckee_audio[slot] = audio

        # ── Phase 4: Peer ducking + signal + hold + fades ──
        # Reset prev_included on duck-in (forces fade-in when duckees resume)
        if not self.duck_group.is_ducked and self.duck_group.duck_in_time == current_time:
            for slot in duckee_slots:
                slot.prev_included = False

        to_include = {}  # slot -> processed audio
        # slot -> 'fi'/'fo', recorded AS the fade is applied. The trace used to
        # derive these afterwards from slot.prev_included, which the same
        # branch had already overwritten — so both flags read False forever,
        # exactly when you'd be reading the trace to debug a fade.
        _faded = {}

        for slot in sorted(duckee_audio.keys(), key=lambda s: s.bus_priority):
            audio = duckee_audio[slot]

            if audio is None and should_duck:
                continue  # cross-tier ducked, already counted

            # Update hysteresis for this slot
            if audio is not None:
                self._update_signal_hysteresis(slot, audio, current_time)

            # Peer ducking: higher-priority duckee with hysteresis signal ducks this one
            peer_ducked = False
            if not should_duck:
                for other in sorted(duckee_audio.keys(), key=lambda s: s.bus_priority):
                    if other.bus_priority >= slot.bus_priority:
                        break
                    if other is slot:
                        continue
                    if other.has_signal:
                        peer_ducked = True
                        break

                # Cooldown: recently-unducked slot gets immunity
                if peer_ducked and current_time < slot.duck_cooldown_until:
                    peer_ducked = False

            # Track peer duck transitions for cooldown
            if slot.ducked_by_peer and not peer_ducked and not should_duck:
                slot.duck_cooldown_until = current_time + self.duck_cooldown_time
            slot.ducked_by_peer = peer_ducked

            if peer_ducked:
                ducked_sources.append(slot.source.name)
                continue

            if audio is None:
                continue

            # Signal detection for inclusion (instant attack + held release)
            has_instant = check_signal_instant(audio, self.signal_threshold_db)
            if has_instant:
                slot.hold_until = current_time + self.signal_release_time

            hold_active = current_time < slot.hold_until
            include = has_instant or hold_active

            # Sole-source fallback: if this is the only duckee with signal, include it
            if not include and not should_duck:
                any_other_included = any(
                    s is not slot and (check_signal_instant(duckee_audio.get(s), self.signal_threshold_db)
                                       or current_time < s.hold_until)
                    for s in duckee_audio.keys()
                    if duckee_audio.get(s) is not None and not s.ducked_by_peer
                )
                if not any_other_included and has_instant:
                    include = True

            if include:
                if not slot.prev_included:
                    # First inclusion after silence/duck — fade in
                    audio = apply_fade_in(audio)
                    _faded[slot] = 'fi'
                slot.prev_included = True
                to_include[slot] = audio
                if slot.source.name not in active_sources:
                    active_sources.append(slot.source.name)
            elif slot.prev_included:
                # Was included, now excluded — fade out
                audio = apply_fade_out(audio)
                _faded[slot] = 'fo'
                slot.prev_included = False
                to_include[slot] = audio
                if slot.source.name not in active_sources:
                    active_sources.append(slot.source.name)
            else:
                slot.prev_included = False

        # Dominant-source attribution: pick the slot with the highest energy
        # this tick (among those actually contributing to the bus output).
        # Falls back to the ducker-tier source when no duckee is included.
        # Used downstream by the transcription sink to tag transcripts with
        # the actual upstream radio/tuner rather than the bus id.
        _dominant_id = None
        _dominant_db = -120.0
        for _slot, _audio in to_include.items():
            if _audio is None:
                continue
            _db = pcm_db(_audio)
            if _db > _dominant_db:
                _dominant_db = _db
                _dominant_id = _slot.routing_id or getattr(_slot.source, 'name', None)
        if _dominant_id is None and ptt_audio is None and non_ptt_audio is not None:
            # Ducker-tier supplied audio but no duckee contributed — attribute
            # to the first ducker slot that had audio.
            for _slot in ducker_slots:
                if _slot.routing_id or getattr(_slot.source, 'name', None):
                    _dominant_id = _slot.routing_id or _slot.source.name
                    break
        self.last_dominant_source = _dominant_id

        # ── Phase 5: Mix included duckees ──
        duckee_pcm_list = [a for a in to_include.values() if a is not None]
        duckee_mix = additive_mix(duckee_pcm_list)

        # ── Phase 6: Final assembly ──
        if ptt_audio is not None:
            mixed_audio = ptt_audio
        elif non_ptt_audio_for_mix is not None and duckee_mix is not None:
            mixed_audio = mix_audio_streams(non_ptt_audio_for_mix, duckee_mix)
        elif non_ptt_audio_for_mix is not None:
            mixed_audio = non_ptt_audio_for_mix
        elif duckee_mix is not None:
            mixed_audio = duckee_mix
        else:
            mixed_audio = None

        # rx_audio: non-PTT audio for concurrent RX during PTT
        rx_audio = non_ptt_audio if ptt_required else None

        # Build trace state (backward compat with gateway_core trace recording)
        self._last_trace_state = {
            'dk': self.duck_group.is_ducked,
            'hold': current_time - self.duck_group.last_audio_time < self.duck_group.blob_gap_hold_time if self.duck_group.is_ducked else False,
            'pad': in_padding,
            'tOut': self.duck_group.transition_type == 'out',
            'ducks': should_duck,
            'radio_sig': radio_has_signal,
            'other_active': ducker_active,
            'aioc_gap': not ducker_active and self.duck_group.is_ducked,
            'reduck_inhibit': (current_time - self.duck_group.duck_in_time) < self.duck_group.reduck_inhibit_time,
            'sdrs': {},
        }
        for slot in duckee_slots:
            self._last_trace_state['sdrs'][slot.source.name] = {
                'ducked': slot.source.name in ducked_sources,
                'signal': slot.has_signal,
                'hold_inc': current_time < slot.hold_until,
                'included': slot in to_include,
                'fi': _faded.get(slot) == 'fi',   # fade-in fired this tick
                'fo': _faded.get(slot) == 'fo',   # fade-out fired this tick
            }

        # Build output
        audio_dict = {sink: mixed_audio for sink in self.sink_names}
        if not self.sink_names:
            audio_dict['_default'] = mixed_audio

        return BusOutput(
            audio=audio_dict,
            ptt={'_ptt_required': ptt_required},
            active_sources=active_sources,
            ducked_sources=ducked_sources,
            status={
                'rx_audio': rx_audio,
                'trace': self._last_trace_state,
            },
        )


# ---------------------------------------------------------------------------
# Future bus types (stubs)
# ---------------------------------------------------------------------------

class SoloBus(AudioBus):
    """Standalone control of a single radio with its own source/sink pipeline.

    One radio plugin sits at the center:
    - TX sources (webmic, announcements, file playback) → mixed → radio.put_audio()
    - Radio.get_audio() → routed to all registered sinks

    PTT is controlled by whichever TX source has ptt_control=True and is
    producing audio. When PTT audio stops, PTT releases after a hold time.

    Sources are added with add_source(). The radio is set with set_radio().
    Sinks are added with add_sink().
    """

    def __init__(self, name, config):
        super().__init__(name, 'solo', config)
        self._radio = None          # Primary radio plugin (handles RX + TX)
        self._tx_only = False       # If True, radio is TX-only (don't call get_audio)
        self._tx_sources = []       # SourceSlots for TX sources (webmic, announce, etc.)
        # Extra TX-only radios: the solo bus fans TX audio + PTT out to each
        # in addition to self._radio. Populated when the bus has multiple
        # *_tx sinks wired up (e.g. announce → grunge → ftm_tx + aioc_tx).
        # [(plugin, routing_id), ...]
        self._extra_tx_radios = []
        self._ptt_active = False
        self._ptt_hold_until = 0.0
        self._ptt_release_delay = float(getattr(config, 'PTT_RELEASE_DELAY', 1.0))
        # Level (0-100) at which TX audio keys the radio on its own, for
        # sources that never assert the PTT flag. Defaults to the link
        # endpoints' existing threshold so both sink kinds behave alike; 0
        # disables and restores flag-only keying. See Phase 2 in tick().
        self._auto_ptt_level = float(getattr(
            config, 'AUTO_PTT_THRESHOLD',
            getattr(config, 'LINK_AUTO_PTT_THRESHOLD', 10)))
        self.call_count = 0
        # Serialised off-tick PTT for every TX radio on this bus (primary +
        # extras), applied strictly in request order. See _PttWorker.
        self._ptt = _PttWorker(
            self.name,
            lambda: [r for r in ([self._radio]
                                 + [x for x, _ in self._extra_tx_radios])
                     if r is not None],
        )
        # TX audio produced while the key is still being applied.
        self._prekey = _PreKeyBuffer(
            max_ms=float(getattr(config, 'PTT_PREKEY_BUFFER_MS', 500)),
            rate=int(getattr(config, 'AUDIO_RATE', 48000)),
        )

    def set_radio(self, radio_plugin, routing_id=None):
        """Set the primary radio plugin at the center of this bus.

        routing_id is the node id in the routing graph (e.g. 'aioc') —
        used by downstream sinks to attribute audio.
        """
        self._radio = radio_plugin
        self._radio_routing_id = routing_id

    def add_extra_tx_radio(self, radio_plugin, routing_id=None):
        """Register an additional TX-only radio that mirrors the primary.

        When the bus keys PTT or pushes TX audio, every extra radio gets
        the same call. Lets one source (e.g. Announcements) simulcast to
        multiple radios on a single solo bus.
        """
        if radio_plugin is None or radio_plugin is self._radio:
            return
        # Dedupe — same plugin shouldn't be registered twice.
        for existing, _ in self._extra_tx_radios:
            if existing is radio_plugin:
                return
        self._extra_tx_radios.append((radio_plugin, routing_id))

    def add_tx_source(self, source, bus_priority=0, routing_id=None):
        """Add a TX source (webmic, announcements, etc.) that feeds the radio.

        routing_id is the node id in the routing graph (e.g. 'sdr2') — used
        for dominant-source attribution when the bus has no radio and a
        tx_source is effectively the bus's audio producer.
        """
        slot = SourceSlot(source, bus_priority, duckable=False,
                          deterministic=source.ptt_control, routing_id=routing_id)
        self._tx_sources.append(slot)
        self._tx_sources.sort(key=lambda s: s.bus_priority)

    def _fire_ptt(self, state):
        """Request a PTT state; applied off-tick by the serialised worker."""
        self._ptt.request(state)

    def shutdown(self):
        """Unkey and stop the PTT worker. Called by BusManager on
        stop/reload — without this every routing reload leaks a worker
        thread (same failure mode as the denoise-worker leak fixed in
        reload()) and could strand a keyed transmitter."""
        self._ptt.shutdown()
        self._prekey.clear()

    def tick(self, chunk_size):
        """Process one audio cycle.

        1. Collect audio from TX sources → mix → send to radio via put_audio()
        2. Get audio from radio via get_audio() → deliver to sinks
        3. Manage PTT state
        """
        self.call_count += 1
        current_time = time.monotonic()

        active_sources = []
        ptt_needed = False
        tx_audio = None
        # Track dominant tx_source by RMS — used for attribution when this
        # solo bus has no radio (SDR2 → solo tester → recording sink case:
        # tx_source IS effectively the bus's audio producer, not a mic).
        _tx_dominant_id = None
        _tx_dominant_db = -120.0

        # ── Phase 1: Collect TX source audio ──
        for slot in self._tx_sources:
            if not slot.source.enabled:
                continue
            audio, ptt = _timed_get_audio(slot.source, chunk_size)
            if audio is None:
                continue
            # Apply per-source gain
            _boost = getattr(slot.source, 'audio_boost', 1.0)
            if _boost != 1.0:
                audio = apply_gain(audio, _boost)
            # Track loudest contributor for dominant-source attribution.
            _db = pcm_db(audio)
            if _db > _tx_dominant_db:
                _tx_dominant_db = _db
                _tx_dominant_id = slot.routing_id or getattr(slot.source, 'name', None)
            active_sources.append(slot.source.name)
            if ptt and slot.source.ptt_control:
                ptt_needed = True
            if tx_audio is None:
                tx_audio = audio
            else:
                tx_audio = mix_audio_streams(tx_audio, audio)

        # ── Phase 2: PTT management ──
        # Level-triggered fallback. A source that never asserts the PTT flag
        # -- RemoteAudioSource ends every path with `return raw, False` --
        # could still key a LINK endpoint, because bus_manager's deliver loop
        # keys those from audio level alone (LINK_AUTO_PTT_THRESHOLD). A
        # plugin radio such as the TH-9800 owns no such path: it is keyed
        # ONLY from here, so the identical source produced audio on the bus,
        # moved every meter, and never once keyed the radio. Same bus type,
        # same wiring, silently different behaviour depending on whether the
        # sink happened to be a link endpoint or a plugin.
        #
        # Closed here rather than by adding a level trigger to the deliver
        # loop: this bus already owns _PttWorker for its radios, and a second
        # keyer on the same radio is the two-owners bug all over again.
        #
        # Gated on _tx_only. When the radio came from a SOURCE it is RX+TX,
        # and keying it on the level of audio it just received would key it
        # from its own receiver. tx_muted is honoured so this cannot newly
        # key a radio the operator has muted.
        _ptt_trigger = 'flag'
        _tx_open = any(not getattr(r, 'tx_muted', False)
                       for r in [self._radio] + [x for x, _ in self._extra_tx_radios]
                       if r is not None)
        if not _tx_open:
            ptt_needed = False      # every radio on this bus is TX-muted
        if (not ptt_needed and tx_audio is not None and self._radio is not None
                and self._auto_ptt_level > 0 and self._tx_only and _tx_open):
            if rms_to_level(pcm_rms(tx_audio)) >= self._auto_ptt_level:
                ptt_needed = True
                _ptt_trigger = 'level'

        # PTT calls (CAT RTS switch, HID write) can block for 150-600ms,
        # stalling ALL buses.  Fire-and-forget in a background thread.
        if ptt_needed:
            self._ptt_hold_until = current_time + self._ptt_release_delay
            if not self._ptt_active and self._radio:
                self._ptt_active = True
                print(f"  [SoloBus:{self.name}] PTT ON via {self._radio.name if hasattr(self._radio, 'name') else type(self._radio).__name__} ({_ptt_trigger})")
                self._fire_ptt(True)

        if self._ptt_active and current_time > self._ptt_hold_until:
            self._ptt_active = False
            self._fire_ptt(False)

        # ── Phase 3: Send TX audio to all registered radios ──
        # PTT is applied off-tick, so early chunks would otherwise be pushed
        # into a radio that hasn't keyed yet and be lost. Hold them until
        # the key lands, then send them ahead of the live chunk.
        if self._ptt_active:
            if self._ptt.applied:
                # Flush on the first tick after the key lands even if this
                # tick produced nothing — otherwise a transmission that ends
                # inside the key-up window is stranded in the buffer.
                _out = self._prekey.flush() + (tx_audio or b'')
                if _out:
                    for _r in ([self._radio] + [r for r, _ in self._extra_tx_radios]):
                        self._send_tx(_r, _out)
            elif tx_audio is not None:
                self._prekey.hold(tx_audio)
        else:
            # Unkeyed — anything still held belongs to a transmission that
            # ended before its key landed; don't replay it on the next one.
            self._prekey.clear()

        # ── Phase 4: Get RX audio from radio (skip during TX and if TX-only) ──
        rx_audio = None
        if self._radio and not self._tx_only and not self._ptt_active:
            rx_audio, _rx_ptt = _timed_get_audio(self._radio, chunk_size)
            if rx_audio is not None:
                # Apply per-source gain
                _boost = getattr(self._radio, 'audio_boost', 1.0)
                if _boost != 1.0:
                    rx_audio = apply_gain(rx_audio, _boost)
                active_sources.append(self._radio.name)

        # ── Phase 5: Build output ──
        # If no radio, route TX audio directly to sinks (e.g. Mumble TX as sink)
        # For tx_only buses, use tx_audio so sink level bars show activity
        _output_audio = rx_audio if (self._radio and not getattr(self, '_tx_only', False)) else tx_audio
        # Dominant-source attribution. Solo bus RX comes from exactly one
        # radio when present. When there's no radio (source → solo → sink
        # pattern, e.g. SDR2 → tester → recording), fall back to the
        # loudest tx_source from Phase 1 so downstream consumers (the
        # transcription sink) can still tag audio with its true origin.
        if rx_audio is not None and self._radio:
            self.last_dominant_source = self._radio_routing_id or getattr(self._radio, 'name', None)
        elif _tx_dominant_id is not None:
            self.last_dominant_source = _tx_dominant_id
        else:
            self.last_dominant_source = None
        audio_dict = {sink: _output_audio for sink in self.sink_names}
        if not self.sink_names:
            audio_dict['_default'] = _output_audio

        return BusOutput(
            audio=audio_dict,
            ptt={self._radio.name if self._radio else '_radio': self._ptt_active},
            active_sources=active_sources,
            ducked_sources=[],
            status={
                'tx_audio_active': tx_audio is not None,
                'ptt_active': self._ptt_active,
                'rx_audio': rx_audio,
            },
        )


class DuplexRepeaterBus(AudioBus):
    """Full duplex cross-link between two radios.

    Side A and Side B are radio plugins. Audio flows both directions
    simultaneously:
      A.get_audio() → B.put_audio()  (A's RX becomes B's TX)
      B.get_audio() → A.put_audio()  (B's RX becomes A's TX)

    PTT on each side is keyed whenever the OTHER side has RX audio.
    Both directions can be active at the same time (full duplex —
    radios must be on different frequencies).

    Optional sinks can be attached to receive a mix of both sides
    (e.g. for recording the cross-link).
    """

    def __init__(self, name, config):
        super().__init__(name, 'duplex_repeater', config)
        self._side_a = None         # Radio plugin
        self._side_b = None         # Radio plugin
        self._a_ptt_active = False
        self._b_ptt_active = False
        self._a_ptt_hold_until = 0.0
        self._b_ptt_hold_until = 0.0
        self._ptt_hold_time = float(getattr(config, 'REPEATER_PTT_HOLD', 1.0))
        self._signal_threshold = float(getattr(config, 'SDR_SIGNAL_THRESHOLD', -60.0))
        self.call_count = 0
        # Per-side off-tick PTT. Keying inline used to stall every bus on
        # the gateway for the 150-600 ms a CAT/HID key takes; each side also
        # needs its own worker so a slow radio on one side can't delay the
        # other. Cross-linked audio waits in _prekey_* until its side's key
        # actually lands (see _PreKeyBuffer).
        _rate = int(getattr(config, 'AUDIO_RATE', 48000))
        _prekey_ms = float(getattr(config, 'PTT_PREKEY_BUFFER_MS', 500))
        self._ptt_a = _PttWorker(f"{name}:A", lambda: [self._side_a])
        self._ptt_b = _PttWorker(f"{name}:B", lambda: [self._side_b])
        self._prekey_a = _PreKeyBuffer(max_ms=_prekey_ms, rate=_rate)
        self._prekey_b = _PreKeyBuffer(max_ms=_prekey_ms, rate=_rate)

    def set_side_a(self, radio_plugin):
        """Set the Side A radio plugin."""
        self._side_a = radio_plugin

    def set_side_b(self, radio_plugin):
        """Set the Side B radio plugin."""
        self._side_b = radio_plugin

    def shutdown(self):
        """Unkey both sides and stop their PTT workers (BusManager stop/reload)."""
        self._ptt_a.shutdown()
        self._ptt_b.shutdown()
        self._prekey_a.clear()
        self._prekey_b.clear()

    def tick(self, chunk_size):
        """Process one audio cycle — cross-link both directions.

        1. Get RX audio from both sides
        2. Route A's RX → B's TX (with PTT)
        3. Route B's RX → A's TX (with PTT)
        4. Deliver mixed audio to sinks (for recording/monitoring)
        """
        self.call_count += 1
        current_time = time.monotonic()
        active_sources = []

        # ── Phase 1: Get RX audio from both sides ──
        a_rx = None
        b_rx = None

        if self._side_a:
            a_rx, _a_ptt = _timed_get_audio(self._side_a, chunk_size)
            if a_rx is not None:
                active_sources.append(self._side_a.name)

        if self._side_b:
            b_rx, _b_ptt = _timed_get_audio(self._side_b, chunk_size)
            if b_rx is not None:
                active_sources.append(self._side_b.name)

        # ── Phase 2: A's RX → B's TX ──
        a_has_signal = check_signal_instant(a_rx, self._signal_threshold) if a_rx else False

        if a_has_signal:
            self._b_ptt_hold_until = current_time + self._ptt_hold_time
            if not self._b_ptt_active and self._side_b:
                # Key B's PTT (applied off-tick)
                self._b_ptt_active = True
                self._ptt_b.request(True)

        if self._b_ptt_active and self._side_b:
            if self._ptt_b.applied:
                # Flush even on a tick with no new RX — a transmission that
                # ends inside the key-up window would otherwise be stranded.
                _out = self._prekey_b.flush() + (a_rx or b'')
                if _out:
                    self._send_tx(self._side_b, _out)
            elif a_rx is not None:
                self._prekey_b.hold(a_rx)   # key still in flight

        if self._b_ptt_active and current_time > self._b_ptt_hold_until:
            # Release B's PTT
            self._b_ptt_active = False
            self._prekey_b.clear()
            if self._side_b:
                self._ptt_b.request(False)

        # ── Phase 3: B's RX → A's TX ──
        b_has_signal = check_signal_instant(b_rx, self._signal_threshold) if b_rx else False

        if b_has_signal:
            self._a_ptt_hold_until = current_time + self._ptt_hold_time
            if not self._a_ptt_active and self._side_a:
                # Key A's PTT (applied off-tick)
                self._a_ptt_active = True
                self._ptt_a.request(True)

        if self._a_ptt_active and self._side_a:
            if self._ptt_a.applied:
                # Flush even on a tick with no new RX (see side B above).
                _out = self._prekey_a.flush() + (b_rx or b'')
                if _out:
                    self._send_tx(self._side_a, _out)
            elif b_rx is not None:
                self._prekey_a.hold(b_rx)   # key still in flight

        if self._a_ptt_active and current_time > self._a_ptt_hold_until:
            # Release A's PTT
            self._a_ptt_active = False
            self._prekey_a.clear()
            if self._side_a:
                self._ptt_a.request(False)

        # ── Phase 4: Build output ──
        # Mix both RX streams for sink delivery (recording/monitoring)
        if a_rx is not None and b_rx is not None:
            mixed = mix_audio_streams(a_rx, b_rx)
        elif a_rx is not None:
            mixed = a_rx
        elif b_rx is not None:
            mixed = b_rx
        else:
            mixed = None

        audio_dict = {sink: mixed for sink in self.sink_names}
        if not self.sink_names:
            audio_dict['_default'] = mixed

        a_name = self._side_a.name if self._side_a else 'A'
        b_name = self._side_b.name if self._side_b else 'B'

        return BusOutput(
            audio=audio_dict,
            ptt={
                a_name: self._a_ptt_active,
                b_name: self._b_ptt_active,
            },
            active_sources=active_sources,
            ducked_sources=[],
            status={
                'a_rx_signal': a_has_signal,
                'b_rx_signal': b_has_signal,
                'a_ptt': self._a_ptt_active,
                'b_ptt': self._b_ptt_active,
            },
        )


class SimplexRepeaterBus(AudioBus):
    """Half-duplex store-and-forward between two radios.

    Only one direction active at a time:
    1. Side A receives → audio buffers
    2. A's signal drops → tail timer expires → buffer plays out on B's TX
    3. Then reverses: B receives → buffers → plays out on A's TX

    State machine:
      IDLE     → A or B has signal → RECEIVING_A or RECEIVING_B
      RECEIVING_A → A signal drops → TAIL_A (wait for tail timer)
      TAIL_A   → tail expires → PLAYING_B (transmit buffer on B)
      PLAYING_B → buffer empty → IDLE
      (mirror for B→A direction)

    Configurable tail timer (how long to wait after RX before TX).
    Optional courtesy tone between RX and TX (not yet implemented).
    """

    # States
    IDLE = 'idle'
    RECEIVING_A = 'rx_a'
    RECEIVING_B = 'rx_b'
    TAIL_A = 'tail_a'       # A stopped, waiting before TX on B
    TAIL_B = 'tail_b'       # B stopped, waiting before TX on A
    PLAYING_B = 'play_b'    # Playing buffered A audio on B's TX
    PLAYING_A = 'play_a'    # Playing buffered B audio on A's TX

    KEY_WAIT = 10.0         # give up on a side that won't key, and drop its audio

    def __init__(self, name, config):
        super().__init__(name, 'simplex_repeater', config)
        self._side_a = None
        self._side_b = None
        self._state = self.IDLE
        self._signal_threshold = float(getattr(config, 'SDR_SIGNAL_THRESHOLD', -60.0))
        self._tail_time = float(getattr(config, 'SIMPLEX_TAIL_TIME', 1.0))
        self._tail_expire = 0.0
        self._buffer = []           # list of PCM chunks
        self._buffer_pos = 0        # playback position in buffer
        self._key_deadline = 0.0
        self._max_buffer_secs = float(getattr(config, 'SIMPLEX_MAX_BUFFER', 30.0))
        self._max_buffer_chunks = 0  # set in first tick
        self._ptt_active_a = False
        self._ptt_active_b = False
        self.call_count = 0
        # Per-side off-tick PTT (see _PttWorker). Buffer playback is gated on
        # worker.applied, so store-and-forward never starts talking into a
        # radio that hasn't keyed yet — the audio is already buffered, so
        # waiting the extra key-up ticks costs nothing but a little delay.
        self._ptt_a = _PttWorker(f"{name}:A", lambda: [self._side_a])
        self._ptt_b = _PttWorker(f"{name}:B", lambda: [self._side_b])

    def set_side_a(self, radio_plugin):
        self._side_a = radio_plugin

    def set_side_b(self, radio_plugin):
        self._side_b = radio_plugin

    def shutdown(self):
        """Unkey both sides and stop their PTT workers (BusManager stop/reload)."""
        self._ptt_a.shutdown()
        self._ptt_b.shutdown()

    def tick(self, chunk_size):
        """Process one audio cycle through the simplex state machine."""
        self.call_count += 1
        current_time = time.monotonic()
        active_sources = []

        if self._max_buffer_chunks == 0:
            # ~20 chunks/sec at 50ms each
            self._max_buffer_chunks = int(self._max_buffer_secs * 20)

        # Get RX audio from both sides (always drain to avoid stale buffers)
        a_rx, _a_ptt = _timed_get_audio(self._side_a, chunk_size) if self._side_a else (None, False)
        b_rx, _b_ptt = _timed_get_audio(self._side_b, chunk_size) if self._side_b else (None, False)

        a_has_signal = check_signal_instant(a_rx, self._signal_threshold) if a_rx else False
        b_has_signal = check_signal_instant(b_rx, self._signal_threshold) if b_rx else False

        if a_rx is not None:
            active_sources.append(self._side_a.name if self._side_a else 'A')
        if b_rx is not None:
            active_sources.append(self._side_b.name if self._side_b else 'B')

        playback_audio = None  # audio being played out this tick

        # ── State machine ──
        if self._state == self.IDLE:
            if a_has_signal:
                self._state = self.RECEIVING_A
                self._buffer = []
                self._buffer.append(a_rx)
            elif b_has_signal:
                self._state = self.RECEIVING_B
                self._buffer = []
                self._buffer.append(b_rx)

        elif self._state == self.RECEIVING_A:
            if a_has_signal:
                if len(self._buffer) < self._max_buffer_chunks:
                    self._buffer.append(a_rx)
            else:
                # Signal dropped — start tail timer
                self._state = self.TAIL_A
                self._tail_expire = current_time + self._tail_time

        elif self._state == self.TAIL_A:
            if a_has_signal:
                # Signal came back — resume receiving
                self._state = self.RECEIVING_A
                if a_rx and len(self._buffer) < self._max_buffer_chunks:
                    self._buffer.append(a_rx)
            elif current_time >= self._tail_expire:
                # Tail expired — start playing on B
                self._state = self.PLAYING_B
                self._buffer_pos = 0
                # Key B's PTT (applied off-tick; playback waits for it)
                self._ptt_active_b = True
                self._key_deadline = current_time + self.KEY_WAIT
                if self._side_b:
                    self._ptt_b.request(True)

        elif self._state == self.PLAYING_B:
            if (self._side_b and not self._ptt_b.applied
                    and current_time < self._key_deadline):
                pass  # key still in flight — hold playback, don't lose audio
            elif self._buffer_pos < len(self._buffer) and (
                    not self._side_b or self._ptt_b.applied):
                pcm = self._buffer[self._buffer_pos]
                self._buffer_pos += 1
                self._send_tx(self._side_b, pcm)
                playback_audio = pcm
            else:
                # Buffer exhausted — unkey B, return to idle
                self._ptt_active_b = False
                if self._side_b:
                    self._ptt_b.request(False)
                self._buffer = []
                self._state = self.IDLE

        elif self._state == self.RECEIVING_B:
            if b_has_signal:
                if len(self._buffer) < self._max_buffer_chunks:
                    self._buffer.append(b_rx)
            else:
                self._state = self.TAIL_B
                self._tail_expire = current_time + self._tail_time

        elif self._state == self.TAIL_B:
            if b_has_signal:
                self._state = self.RECEIVING_B
                if b_rx and len(self._buffer) < self._max_buffer_chunks:
                    self._buffer.append(b_rx)
            elif current_time >= self._tail_expire:
                self._state = self.PLAYING_A
                self._buffer_pos = 0
                self._ptt_active_a = True
                self._key_deadline = current_time + self.KEY_WAIT
                if self._side_a:
                    self._ptt_a.request(True)

        elif self._state == self.PLAYING_A:
            if (self._side_a and not self._ptt_a.applied
                    and current_time < self._key_deadline):
                pass  # key still in flight — hold playback, don't lose audio
            elif self._buffer_pos < len(self._buffer) and (
                    not self._side_a or self._ptt_a.applied):
                pcm = self._buffer[self._buffer_pos]
                self._buffer_pos += 1
                self._send_tx(self._side_a, pcm)
                playback_audio = pcm
            else:
                self._ptt_active_a = False
                if self._side_a:
                    self._ptt_a.request(False)
                self._buffer = []
                self._state = self.IDLE

        # ── Build output ──
        # Sinks get whatever is currently active (RX or playback)
        sink_audio = playback_audio or a_rx or b_rx
        audio_dict = {sink: sink_audio for sink in self.sink_names}
        if not self.sink_names:
            audio_dict['_default'] = sink_audio

        a_name = self._side_a.name if self._side_a else 'A'
        b_name = self._side_b.name if self._side_b else 'B'

        return BusOutput(
            audio=audio_dict,
            ptt={
                a_name: self._ptt_active_a,
                b_name: self._ptt_active_b,
            },
            active_sources=active_sources,
            ducked_sources=[],
            status={
                'state': self._state,
                'buffer_chunks': len(self._buffer),
                'buffer_pos': self._buffer_pos,
                'a_signal': a_has_signal,
                'b_signal': b_has_signal,
                'a_ptt': self._ptt_active_a,
                'b_ptt': self._ptt_active_b,
            },
        )
