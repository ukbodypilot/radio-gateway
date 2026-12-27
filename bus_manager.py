"""Bus Manager — manages ALL audio buses including the primary listen bus.

All buses (listen, solo, duplex, simplex) are created and ticked by
BusManager in a dedicated daemon thread.  The main audio loop in
gateway_core drains the PCM/MP3 queues for WebSocket and stream push.
"""

from log_util import log_exc
import collections
import dataclasses
import gc
import json
import os
import threading
import time

import numpy as np

from routing_rules import find_sink_conflicts, strip_retired_sinks, RETIRED_SINKS
from pcm_taps import tap_sources, take_chunk as take_tap_chunk
from audio_bus import SoloBus, DuplexRepeaterBus, SimplexRepeaterBus, ListenBus, additive_mix
from audio_util import AudioProcessor, pcm_level, update_level, apply_gain


@dataclasses.dataclass(frozen=True, slots=True)
class TickContext:
    """Per-tick read-side snapshot of gateway state.

    v3.5-C: built once at the start of each bus-tick iteration so the
    bus tick / deliver code reads from a stable view instead of probing
    `self.gateway` live across dozens of attribute lookups. Eliminates
    mid-tick races where a routing reload or config flip half-applies
    while a tick is in flight.

    Mutating state (level meters, _link_ptt_active, _link_tx_levels)
    intentionally NOT in here — those still live on `gw` and are
    written through directly by the tick. Pulling those out belongs
    to v3.5-D ("separate audio-critical state from UI state").
    """
    # Sink target object refs (frozen at tick start)
    mumble: object
    stream_output: object
    transcriber: object
    remote_audio_server: object
    loop_recorder: object
    automation_engine: object
    echolink_source: object
    link_server: object
    web_config_server: object
    th9800_plugin: object
    # kv4p_plugin retained as a proxy field for any in-tick code still
    # calling .audio_level / .execute(). Real per-endpoint TX/RX access
    # goes through link_endpoints below.
    kv4p_plugin: object
    # Routing snapshot (frozenset / dict copy — caller mustn't mutate)
    muted_sinks: frozenset
    sink_gains: dict
    link_endpoints: dict
    link_endpoint_settings: dict
    # Config snapshot (only the fields actually read per tick)
    audio_rate: int
    enable_vad: bool
    radio_to_echolink: bool
    # Diagnostics
    stream_trace: object


class BusManager:
    """Manages additional audio busses from routing_config.json."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.config = gateway.config
        self._busses = {}          # id → AudioBus instance
        self._bus_processors = {}  # id → AudioProcessor instance
        self._bus_sigs = {}        # id → _bus_signature() it was built from
        self._bus_config = {}      # id → bus config dict (processing, pcm, mp3, loop)
        self._running = False
        self._thread = None
        # Serialises reload(). Link endpoints register on their own threads
        # and the routing page reloads from an HTTP thread; two reloads
        # interleaving cleared the bus dict under a running tick ("dictionary
        # changed size during iteration", 2026-11-08) and could leave two
        # tick threads mixing at once.
        self._reload_lock = threading.RLock()
        self.reloads = 0            # instrumentation: completed reloads
        self.stale_tick_exits = 0   # tick threads that found themselves superseded
        self._config_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), 'routing_config.json')
        self._tick_interval = 0.05  # 50ms = 20 ticks/sec (matches main loop)
        # Tick at which the one-shot startup collect+freeze runs (see _tick_loop).
        # 1200 ticks = ~60 s: generous headroom over the ~2 s the transcriber
        # needs to load Silero + the ASR model on its own thread, and over the
        # "Loading <model>... attempt 1/3" retry path, while still
        # landing well before the first gen-2 at tick 12000 (~10 min). Must
        # stay a multiple of 1200 so it consumes a gen-1 slot instead of
        # adding a collect.
        self._FREEZE_AT_TICK = 1200
        # Shared PCM/MP3 buffer — BusManager deposits mixed audio here,
        # main loop picks it up and mixes with listen bus output before pushing.
        self._pcm_queue = collections.deque(maxlen=8)  # thread-safe bounded deque
        self._mp3_queue = collections.deque(maxlen=8)
        # Per-tick staging — collected during each bus's _deliver_audio, mixed
        # and flushed once at end of tick. Prevents multiple buses routed to
        # pcm/mp3 from interleaving their chunks into the downstream consumer.
        # Invariant: mutated only from the single bus-tick thread. Do not
        # append or clear from HTTP handlers, link readers, or any other thread.
        self._pcm_tick = []
        # Final (processed + delayed) output of every bus this tick, by bus
        # id. Bus-following PCM taps (SDR1/SDR2) read from here.
        self._bus_final_tick = {}
        self._mp3_tick = []
        self._bus_levels = {}       # bus_id → audio level (0-100) for routing page

        # ── Primary listen bus state ──────────────────────────────────────
        self.listen_bus = None              # Primary ListenBus instance
        self._listen_bus_id = None          # Primary listen bus ID from routing config
        self._listen_vad_pass = True        # VAD state, computed each tick

        # ── Audio quality diagnostics ──────────────────────────────────────
        self._bm_tick_count = 0           # tick counter for cross-clock correlation
        self._bm_tick_mono = (0, 0.0)     # (tick_number, monotonic_time) at last tick
        self._tick_trace = collections.deque(maxlen=6000)  # per-tick timing records
        self._gc_events = collections.deque(maxlen=200)    # GC pause records

        # ── v3.5-A: Per-sink off-tick drain queues ─────────────────────────
        # Sinks that previously blocked the bus tick now enqueue here; a per-
        # sink daemon thread drains and calls the actual sink. Started lazily
        # on first enqueue. Bounded (maxlen=8) — when the consumer falls
        # behind, oldest chunks drop (audio gap > runaway latency).
        self._sink_queues = {}    # sink_id -> deque[payload tuple]
        self._sink_events = {}    # sink_id -> threading.Event (drain wakeup)
        self._sink_threads = {}   # sink_id -> threading.Thread

        # ── v3.5-A++: per-sink counters for diagnostics ────────────────────
        # Without these the off-tick model hides sink stalls and queue
        # overflows from the tick-time diagnostics that previously caught
        # them. Surfaced via get_sink_stats() and the bus_sink_stats MCP
        # tool. Memory rule: instrument first, debug after.
        self._sink_stats = {}     # sink_id -> dict (enqueued/drops/drained/...)
        # Per-tick slots for the dual-channel Broadcastify feed. Written by
        # _deliver_audio as each bus delivers, drained once per tick by
        # _flush_broadcastify_stereo. Only ever touched from the tick thread.
        self._bcfy_ch = {'left': None, 'right': None}

        # ── v3.5-D: tick-owned level meters ────────────────────────────────
        # Read-modify-write level state used to live on the gateway object
        # (gw.mumble_tx_level etc.) — every tick read it back from gw to
        # do the envelope smoothing. Now BusManager owns the canonical
        # values; we mirror to gw once per tick at the end of the loop so
        # existing UI consumers (status JSON, level bars) keep working.
        self._meters = {
            'stream_audio': 0,
            'stream_audio_l': 0,   # dual-channel feed, left
            'stream_audio_r': 0,   # dual-channel feed, right
            'mumble_tx': 0,
            'transcription': 0,
            'remote_audio_tx': 0,
        }
        # Per-link-endpoint TX levels. Was gw._link_tx_levels — now owned
        # here, mirrored to gw post-tick.
        self._link_tx_meters = {}

        # ── Mumble sink VAD ────────────────────────────────────────────────
        # The listen bus VAD (self._listen_vad_pass, computed in
        # _handle_listen_tick) only applies to listen-bus mumble. When mumble
        # is wired off a solo / repeater bus, the source feed (e.g. AIOC mic
        # capturing radio audio) is continuous even when the radio is
        # squelched, and pre-v3.5-A had no gate either — fixed here by giving
        # the mumble sink its own envelope-follower with the same VAD config
        # thresholds as the listen-bus path. Independent state so different
        # buses sharing this gate don't fight the listen-bus envelope.
        self._mumble_vad_envelope = -90.0
        self._mumble_vad_active = False
        self._mumble_vad_open_time = 0.0
        self._mumble_vad_close_time = 0.0

    def get_bus_sinks(self):
        """Return per-bus connected sink IDs from routing config.

        Returns dict: {bus_id: set of sink_ids}
        """
        sinks = {}
        try:
            with open(self._config_path) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return sinks
        for bus_cfg in data.get('busses', []):
            sinks[bus_cfg['id']] = set()
        for c in data.get('connections', []):
            if c['type'] == 'bus-sink':
                bus_id = c['from']
                if bus_id in sinks:
                    sinks[bus_id].add(c['to'])
        return sinks

    def drain_pcm(self):
        """Return and clear the accumulated PCM audio from non-listen busses.

        Multiple queued chunks are SEQUENTIAL ticks' audio — they are
        concatenated in order. (They used to go through additive_mix, which
        summed them on top of each other: every clock-drift double-drain
        overlaid two consecutive 50ms chunks and dropped 50ms of timeline.)
        """
        if not self._pcm_queue:
            return None
        # Drain deque atomically — popleft is thread-safe on CPython
        chunks = []
        while self._pcm_queue:
            try:
                chunks.append(self._pcm_queue.popleft())
            except IndexError:
                break
        if not chunks:
            return None
        # DIAG: log when we drain multiple chunks (indicates clock drift)
        if not hasattr(self, '_pcm_drain_count'):
            self._pcm_drain_count = 0
            self._pcm_drain_multi = 0
            self._pcm_drain_zero = 0
            self._pcm_drain_diag = time.time()
        self._pcm_drain_count += 1
        if len(chunks) > 1:
            self._pcm_drain_multi += 1
        self._last_pcm_drain_n = len(chunks)  # exposed for trace
        if time.time() - self._pcm_drain_diag > 10.0:
            if self.config.VERBOSE_LOGGING:
                print(f"  [PCM-DIAG] drains={self._pcm_drain_count} multi={self._pcm_drain_multi} ({self._pcm_drain_multi*100//max(1,self._pcm_drain_count)}% double)")
            self._pcm_drain_count = 0
            self._pcm_drain_multi = 0
            self._pcm_drain_diag = time.time()
        return b''.join(chunks)

    def drain_mp3(self):
        """Return and clear the accumulated MP3-path audio from non-listen busses.

        Sequential chunks are concatenated (see drain_pcm) — this feeds the
        live MP3 encoder, where overlaying consecutive chunks was audible.
        """
        if not self._mp3_queue:
            return None
        chunks = []
        while self._mp3_queue:
            try:
                chunks.append(self._mp3_queue.popleft())
            except IndexError:
                break
        return b''.join(chunks) if chunks else None

    # ── v3.5-A: off-tick sink delivery ──────────────────────────────────
    @staticmethod
    def _new_sink_stats():
        return {
            'enqueued': 0,         # total payloads accepted
            'drops': 0,            # times the deque was at maxlen on enqueue
            'drained': 0,          # total payloads sent to _do_sink_send
            'errors': 0,           # exceptions during _do_sink_send
            'drain_total_ms': 0.0, # cumulative drain-side wall time
            'drain_max_ms': 0.0,   # worst single _do_sink_send call
            'depth_max': 0,        # peak queue depth observed at enqueue
            'last_send_mono': 0.0, # monotonic timestamp of last successful send
        }

    def _flush_broadcastify_stereo(self, chunk_size):
        """Interleave the per-tick broadcastify_l / broadcastify_r slots.

        Called once at the END of the tick, after every bus has delivered, so
        both channels describe the same 50 ms of wall-clock time. Emits a
        single enqueue so the two channels can never be separated by the
        bounded sink queue.

        A side with no audio this tick is filled with silence rather than
        skipped: MP3 has no way to express "this channel has nothing", and a
        short write would leave the encoder mid-frame and swap the channels
        for the rest of the connection.
        """
        left = self._bcfy_ch.get('left')
        right = self._bcfy_ch.get('right')
        if left is None and right is None:
            return          # neither side routed this tick — keepalive covers it
        self._bcfy_ch['left'] = None
        self._bcfy_ch['right'] = None
        n = chunk_size
        out = np.zeros((n, 2), dtype=np.int16)
        for idx, buf in ((0, left), (1, right)):
            if not buf:
                continue    # silence, already zero
            samples = np.frombuffer(buf, dtype=np.int16)
            # Trim or zero-pad to exactly one tick. Buses are expected to
            # deliver chunk_size samples, but a source mid-restart can hand
            # over a short buffer, and truncating one channel while the other
            # is full length is precisely how the two drift apart.
            k = min(len(samples), n)
            out[:k, idx] = samples[:k]
        self._enqueue_sink('broadcastify', (out.tobytes(),))

    def _enqueue_sink(self, sink_id, payload):
        """Stage a sink call to run off-tick on the per-sink drain thread.

        First call for a sink_id starts its drain thread. The queue is
        bounded — if the consumer can't keep up, the OLDEST payload drops
        (deque maxlen). Audio gap is preferable to runaway latency for
        every sink we currently route.
        """
        q = self._sink_queues.get(sink_id)
        if q is None:
            q = collections.deque(maxlen=8)
            evt = threading.Event()
            self._sink_queues[sink_id] = q
            self._sink_events[sink_id] = evt
            self._sink_stats[sink_id] = self._new_sink_stats()
            t = threading.Thread(
                target=self._sink_drain_loop,
                args=(sink_id, q, evt),
                name=f'SinkDrain-{sink_id}',
                daemon=True,
            )
            self._sink_threads[sink_id] = t
            t.start()
        # Detect drop *before* the append — deque silently displaces
        # the oldest when at maxlen, so we have to check up front.
        _stats = self._sink_stats.setdefault(sink_id, self._new_sink_stats())
        _depth = len(q)
        if _depth >= q.maxlen:
            _stats['drops'] += 1
        if _depth > _stats['depth_max']:
            _stats['depth_max'] = _depth
        _stats['enqueued'] += 1
        q.append(payload)
        self._sink_events[sink_id].set()

    def _sink_drain_loop(self, sink_id, q, evt):
        """Drain a sink queue until BusManager.stop() clears _running."""
        _stats = self._sink_stats.setdefault(sink_id, self._new_sink_stats())
        while self._running:
            evt.wait(timeout=0.1)
            evt.clear()
            while q:
                try:
                    payload = q.popleft()
                except IndexError:
                    break
                _t0 = time.monotonic()
                try:
                    self._do_sink_send(sink_id, payload)
                    _dur_ms = (time.monotonic() - _t0) * 1000
                    _stats['drained'] += 1
                    _stats['drain_total_ms'] += _dur_ms
                    if _dur_ms > _stats['drain_max_ms']:
                        _stats['drain_max_ms'] = _dur_ms
                    _stats['last_send_mono'] = time.monotonic()
                except Exception as e:
                    _stats['errors'] += 1
                    _flag = f'_sink_err_{sink_id}'
                    if not getattr(self, _flag, False):
                        setattr(self, _flag, True)
                        print(f"  [BusManager] Sink '{sink_id}' send error: {e}")

    def get_source_stats(self):
        """Snapshot per-source get_audio() timing.

        v3.5-E.1: companion to get_sink_stats. Surfaces how long each
        source spends in get_audio() per bus tick, where it gets called
        from every bus that lists it (so a source on two buses shows
        2× the call rate). Useful for picking which sources to convert
        to push-from-reader-thread (E.2) based on evidence rather than
        guesswork.

        Returned per source name:
        - calls / no_audio: total calls, of which returned None
        - total_ms / max_ms / avg_ms: cumulative + worst-single + mean
        - idle_s: seconds since last call (None if never called)

        Smoking guns:
        - max_ms in tens of ms → that source can stall the bus tick
        - avg_ms > 1 ms with calls per second × buses-it-feeds → it's
          eating real CPU on the tick
        """
        from audio_bus import SOURCE_STATS
        out = {}
        _now = time.monotonic()
        for name, s in SOURCE_STATS.items():
            d = dict(s)
            d['avg_ms'] = (d['total_ms'] / d['calls']) if d['calls'] else 0.0
            d['idle_s'] = (_now - d['last_call_mono']) if d['last_call_mono'] else None
            out[name] = d
        return out

    def get_sink_stats(self):
        """Snapshot per-sink drain stats for status / MCP consumption.

        Returns a dict keyed by sink_id, each value a dict with:
        - enqueued / drops / drained / errors: counters since process start
        - drain_total_ms / drain_max_ms: cumulative + worst-single drain
          time (peer-thread cost; not on the bus tick)
        - depth_max: peak queue depth observed at enqueue (out of maxlen=8)
        - depth_now: current queue depth at snapshot time
        - drain_avg_ms: drain_total_ms / drained (when drained > 0)
        - idle_s: seconds since last successful send
        - thread_alive: whether the drain thread is still running

        Drops > 0 means audio was discarded because the consumer fell
        behind. drain_max_ms in the seconds is the smoking gun for a
        sink stall. errors > 0 with first error printed once on stdout.
        """
        out = {}
        _now = time.monotonic()
        for sink_id, q in self._sink_queues.items():
            s = dict(self._sink_stats.get(sink_id, self._new_sink_stats()))
            s['depth_now'] = len(q)
            s['drain_avg_ms'] = (s['drain_total_ms'] / s['drained']) if s['drained'] else 0.0
            s['idle_s'] = (_now - s['last_send_mono']) if s['last_send_mono'] else None
            t = self._sink_threads.get(sink_id)
            s['thread_alive'] = bool(t and t.is_alive())
            out[sink_id] = s
        return out

    def _do_sink_send(self, sink_id, payload):
        """Dispatch a queued sink payload to the actual sink call.

        Runs on the per-sink drain thread, NOT the bus tick. Add a branch
        per sink as we convert each one off-tick (v3.5-A).
        """
        gw = self.gateway
        if sink_id == 'broadcastify':
            (audio,) = payload
            so = getattr(gw, 'stream_output', None)
            if so is not None:
                so.send_audio(audio)
        elif sink_id == 'automation_recorder':
            (audio,) = payload
            ae = getattr(gw, 'automation_engine', None)
            if ae is not None and getattr(ae, 'recorder', None) is not None:
                ae.recorder.feed(audio)
        elif sink_id == 'echolink_legacy':
            (audio,) = payload
            _el = getattr(gw, 'echolink_source', None)
            if _el is not None:
                _el.send_audio(audio)
        elif sink_id == 'mumble':
            (audio,) = payload
            mumble = getattr(gw, 'mumble', None)
            if mumble is None:
                return
            so = getattr(mumble, 'sound_output', None)
            ef = getattr(so, 'encoder_framesize', None) if so else None
            if so is None or ef is None:
                return
            # 20 ms frames = 960 samples = 1920 bytes at 48 kHz mono.
            # pymumble requires whole-frame writes; partials get appended
            # to the in-flight last frame and confuse downstream encoding.
            frame_bytes = int(ef * gw.config.AUDIO_RATE * 2)
            buf = getattr(self, '_mumble_drain_buf', b'') + audio
            while len(buf) >= frame_bytes:
                so.add_sound(buf[:frame_bytes])
                buf = buf[frame_bytes:]
            self._mumble_drain_buf = buf
        # Additional sinks added incrementally as v3.5-A progresses.

    def _build_tick_context(self):
        """Snapshot the read-side gateway state at the start of a tick.

        See TickContext for the contract. Cheap — getattr lookups + two
        small copies (muted_sinks set, sink_gains dict). Once per tick,
        not once per bus.
        """
        gw = self.gateway
        cfg = gw.config
        # frozenset/dict copies so the tick can't observe mid-iteration
        # mutation if the web UI / MCP toggles a sink mute or gain.
        return TickContext(
            mumble=getattr(gw, 'mumble', None),
            stream_output=getattr(gw, 'stream_output', None),
            transcriber=getattr(gw, 'transcriber', None),
            remote_audio_server=getattr(gw, 'remote_audio_server', None),
            loop_recorder=getattr(gw, 'loop_recorder', None),
            automation_engine=getattr(gw, 'automation_engine', None),
            echolink_source=getattr(gw, 'echolink_source', None),
            link_server=getattr(gw, 'link_server', None),
            web_config_server=getattr(gw, 'web_config_server', None),
            th9800_plugin=getattr(gw, 'th9800_plugin', None),
            kv4p_plugin=getattr(gw, 'kv4p_plugin', None),
            muted_sinks=frozenset(getattr(gw, '_muted_sinks', ()) or ()),
            sink_gains=dict(getattr(gw, '_sink_gains', {}) or {}),
            link_endpoints=dict(getattr(gw, 'link_endpoints', {}) or {}),
            link_endpoint_settings=dict(getattr(gw, 'link_endpoint_settings', {}) or {}),
            audio_rate=int(cfg.AUDIO_RATE),
            enable_vad=bool(cfg.ENABLE_VAD),
            radio_to_echolink=bool(cfg.RADIO_TO_ECHOLINK),
            stream_trace=getattr(gw, '_stream_trace', None),
        )

    def _mumble_sink_vad(self, audio):
        """Sink-side VAD gate for mumble TX from non-listen buses.

        Mirrors the envelope-follower in gateway_core.check_vad but holds
        its own state so it doesn't fight the listen-bus envelope. Used
        by the mumble branch in _deliver_audio for solo / repeater buses
        that don't have a bus-wide VAD pass flag.

        Returns True when the gateway should transmit this chunk to
        mumble, False otherwise. When VAD is disabled, always returns
        True (matches gw.check_vad behavior).
        """
        cfg = self.config
        if not cfg.ENABLE_VAD:
            return True
        if not audio:
            return False
        from audio_util import pcm_db
        db_level = pcm_db(audio)
        chunks_per_second = max(1.0, cfg.AUDIO_RATE / cfg.AUDIO_CHUNK_SIZE)
        attack_coef = 1.0 / (cfg.VAD_ATTACK * chunks_per_second)
        release_coef = 1.0 / (cfg.VAD_RELEASE * chunks_per_second)
        if db_level > self._mumble_vad_envelope:
            self._mumble_vad_envelope += (db_level - self._mumble_vad_envelope) * min(1.0, attack_coef)
        else:
            self._mumble_vad_envelope += (db_level - self._mumble_vad_envelope) * min(1.0, release_coef)
        now = time.monotonic()
        if self._mumble_vad_envelope > cfg.VAD_THRESHOLD:
            if not self._mumble_vad_active:
                self._mumble_vad_active = True
                self._mumble_vad_open_time = now
                self._mumble_vad_close_time = 0.0
            return True
        # Below threshold
        if not self._mumble_vad_active:
            self._mumble_vad_close_time = 0.0
            return False
        # Active — honour minimum-duration and release-tail like check_vad
        if now - self._mumble_vad_open_time < cfg.VAD_MIN_DURATION:
            return True
        if self._mumble_vad_close_time == 0.0:
            self._mumble_vad_close_time = now
        if now - self._mumble_vad_close_time < cfg.VAD_RELEASE:
            return True
        self._mumble_vad_active = False
        self._mumble_vad_close_time = 0.0
        return False

    def get_listen_bus_id(self):
        """Return the ID of the first listen-type bus in routing config."""
        try:
            with open(self._config_path) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return 'listen'
        for bus_cfg in data.get('busses', []):
            if bus_cfg.get('type') == 'listen':
                return bus_cfg['id']
        return 'listen'

    def is_bus_muted(self, bus_id):
        """Check if a bus is muted."""
        return self._bus_config.get(bus_id, {}).get('muted', False)

    def sync_listen_bus(self):
        """Reconcile primary listen bus sources with routing config.

        Called at startup, after routing config save, and when a new
        source becomes available (e.g. link endpoint connects).
        """
        if not self.listen_bus:
            return
        gw = self.gateway
        import re as _re

        # Build source_map: source_id → (plugin, priority, duckable)
        source_map = {}
        if gw.sdr_plugin:
            _sdr = gw.sdr_plugin
            _has_tuners = False
            # Register tuner captures as separate source nodes for independent routing.
            # Each tuner's sdr_priority comes from SDR_PRIORITY_ORDER (1 for the
            # tuner that wins, 1.5 for the one it ducks, 1 for both on 'equal').
            if getattr(_sdr, '_tuner1', None):
                source_map['sdr1'] = (_sdr._tuner1, 10 + getattr(_sdr._tuner1, 'sdr_priority', 1),
                                      gw.config.SDR_DUCK)
                _has_tuners = True
            if getattr(_sdr, '_tuner2', None):
                source_map['sdr2'] = (_sdr._tuner2, 10 + getattr(_sdr._tuner2, 'sdr_priority', 1),
                                      gw.config.SDR2_DUCK)
                _has_tuners = True
            # Only register combined 'sdr' if no individual tuners (backward compat)
            if not _has_tuners:
                source_map['sdr'] = (_sdr, 11, gw.config.SDR_DUCK)
        if getattr(gw, 'th9800_plugin', None):
            source_map['aioc'] = (gw.th9800_plugin, 1, False)
        # kv4p has no in-core source any more — each kv4p endpoint registers
        # itself via gw.link_endpoints below and gets a routing id like
        # 'kv4p_vhf' / 'kv4p_uhf' from the generic endpoint loop. The legacy
        # bare 'kv4p' source id is gone.
        if getattr(gw, 'playback_source', None):
            source_map['playback'] = (gw.playback_source, 0, False)
        # BGM is duckable (it is the bed). Announcer is NOT duckable and is
        # higher priority, which is what makes it the ducker of the pair.
        if getattr(gw, 'bgm_source', None):
            source_map['bgm'] = (gw.bgm_source, 12, True)
        if getattr(gw, 'announcer_source', None):
            source_map['announcer'] = (gw.announcer_source, 1, False)
        # Net Player is a ducker (not duckable): while an intro plays, RX and
        # BGM on the same bus get out of its way, like the announcer.
        if getattr(gw, 'netplayer_source', None):
            source_map['netplayer'] = (gw.netplayer_source, 2, False)
        if getattr(gw, 'loop_playback_source', None):
            source_map['loop_playback'] = (gw.loop_playback_source, 10, True)
        if getattr(gw, 'web_mic_source', None):
            source_map['webmic'] = (gw.web_mic_source, 0, False)
        if getattr(gw, 'announce_input_source', None):
            source_map['announce'] = (gw.announce_input_source, 0, False)
        if getattr(gw, 'web_monitor_source', None):
            source_map['monitor'] = (gw.web_monitor_source, 5, False)
        if getattr(gw, 'mumble_source', None):
            source_map['mumble_rx'] = (gw.mumble_source, 0, False)
        if getattr(gw, 'remote_audio_source', None):
            source_map['remote_audio'] = (gw.remote_audio_source,
                                          int(gw.config.REMOTE_AUDIO_PRIORITY) + 10,
                                          gw.config.REMOTE_AUDIO_DUCK)
        if getattr(gw, 'echolink_source', None):
            source_map['echolink'] = (gw.echolink_source, 2, False)
        # Link endpoints — use pre-computed source_id from registration
        for name, src in gw.link_endpoints.items():
            _sid = getattr(src, 'source_id', None) or _re.sub(r'[^a-z0-9_]', '_', name.lower())
            source_map[_sid] = (src,
                                int(gw.config.LINK_AUDIO_PRIORITY) + 10,
                                gw.config.LINK_AUDIO_DUCK)
        # External plugins (auto-discovered from plugins/)
        for pid, plugin in getattr(gw, '_external_plugins', {}).items():
            _prio = getattr(plugin, 'priority', 5)
            _duck = getattr(plugin, 'duck', True) if not getattr(plugin, 'ptt_control', False) else False
            source_map[pid] = (plugin, _prio, _duck)

        # Read routing config to find which sources connect to listen bus
        try:
            with open(self._config_path) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return

        # Two separate sets:
        #  - tuner_needed: sources whose capture process must be running
        #    (any bus consumes them — listen, solo, duplex, simplex).
        #    Previously we only counted listen-bus connections, which
        #    meant e.g. SDR2 wired to a solo bus had its tuner stopped as
        #    "not routed" (bug in dual-tuner mode with a solo-bus SDR2).
        #  - should_be_on: sources that specifically belong on the listen
        #    bus (used below for add/remove, which should NOT pull
        #    solo-bus sources into the listen bus).
        tuner_needed = set()
        should_be_on = set()
        _listen_id = self._listen_bus_id
        for c in data.get('connections', []):
            if c['type'] == 'source-bus' and c['from'] in source_map:
                tuner_needed.add(c['from'])
                if c['to'] == _listen_id:
                    should_be_on.add(c['from'])

        # Reconcile SDR tuner parec lifecycle with routing:
        # an unrouted tuner keeps parec running and overflows its queue forever,
        # wasting CPU and competing with routed tuners for pipewire scheduling.
        if gw.sdr_plugin:
            for _sid, _attr in (('sdr1', '_tuner1'), ('sdr2', '_tuner2')):
                _tuner = getattr(gw.sdr_plugin, _attr, None)
                if _tuner is None:
                    continue
                _needed = _sid in tuner_needed
                if _needed and not _tuner.active:
                    if _tuner.setup():
                        _tuner._stream_trace = getattr(gw, '_stream_trace', None)
                        print(f"  [sync] Started SDR tuner capture: {_sid}")
                    else:
                        print(f"  [sync] Failed to start SDR tuner capture: {_sid}")
                elif not _needed and _tuner.active:
                    _tuner.cleanup()
                    print(f"  [sync] Stopped SDR tuner capture: {_sid} (not routed)")

        # Current sources on listen bus
        _before = {s.source.name for s in self.listen_bus.source_slots}

        # Add missing
        for sid in should_be_on:
            plugin, prio, duck = source_map[sid]
            if plugin.name not in _before:
                _det = getattr(plugin, 'ptt_control', False)
                self.listen_bus.add_source(plugin, bus_priority=prio, duckable=duck, deterministic=_det, routing_id=sid)
                print(f"  [sync] Added {sid} to listen bus (prio={prio} duck={duck} det={_det})")

        # Remove extras (only for sources we manage)
        for sid, (plugin, _, _) in source_map.items():
            if sid not in should_be_on and plugin.name in _before:
                self.listen_bus.remove_source(plugin.name)
                print(f"  [sync] Removed {sid} from listen bus")

        _after = {s.source.name for s in self.listen_bus.source_slots}
        if _before != _after:
            print(f"  [sync] Listen bus sources: {_after}")

    def start(self):
        """Load config and start the bus tick loop."""
        self._load_and_create_busses()
        self.sync_listen_bus()
        if not self._busses:
            print("  [BusManager] No busses configured")
            return
        self._running = True
        self._thread = threading.Thread(target=self._tick_loop_owning_gc, daemon=True,
                                        name="BusManager")
        self._thread.start()
        _types = ', '.join(f'{b.bus_type}:{bid}' for bid, b in self._busses.items())
        print(f"  [BusManager] Started with {len(self._busses)} bus(ses): {_types}")

    def stop(self):
        """Stop the tick loop and the per-sink drain threads."""
        self._running = False
        # Wake any sleeping sink drains so they observe _running=False
        for evt in self._sink_events.values():
            evt.set()
        # Join the tick thread BEFORE unkeying: bus.shutdown() drives PTT to
        # off, and a tick still in flight would happily re-request ON right
        # after, stranding a keyed transmitter through the reload.
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        # Stop per-bus PTT workers (solo + repeater buses), unkeying first.
        # Without this each routing reload leaks a worker thread, same as
        # the denoise-worker leak handled in reload().
        for _bus in self._busses.values():
            if hasattr(_bus, 'shutdown'):
                try:
                    _bus.shutdown()
                except Exception:
                    log_exc()
        for t in self._sink_threads.values():
            if t.is_alive():
                t.join(timeout=0.5)
        # Clear sink registries so the next start() lazy-inits fresh
        # drain threads. Without this, reload() leaves dead Thread objects
        # in self._sink_threads — _enqueue_sink sees a non-None entry,
        # skips creation, and appends to a deque nothing drains. v3.5-A
        # regression: routing reloads silently broke broadcastify/mumble.
        self._sink_queues.clear()
        self._sink_events.clear()
        self._sink_threads.clear()
        self._sink_stats.clear()
        # Drop any partial Mumble frame. pymumble needs whole 20 ms frames, so
        # the drain accumulates a remainder between calls; carrying it across a
        # routing reload spliced the tail of the old session's audio onto the
        # front of the new one.
        self._mumble_drain_buf = b''
        # Deregister the GC callback the tick loop installed. _tick_loop appends
        # it on every entry, so without this each routing reload left another
        # live copy behind: every collect was then observed N times, inflating
        # rg_gc_pause_ms_count and rg_gc_pause_overrun_total by the number of
        # reloads and printing the overrun warning N times. Observed 2026-07-27
        # with two registrations — the counter read 8 for 4 actual overruns.
        # (Pause *averages* were unaffected; each copy timed the same collect.)
        try:
            while self._gc_callback in gc.callbacks:
                gc.callbacks.remove(self._gc_callback)
        except (ValueError, AttributeError):
            pass

    def reload(self):
        """Reload config and recreate busses."""
        # Unkey all auto-PTT endpoints before tearing down buses
        with self._reload_lock:
            self._release_all_ptt()
            self.stop()
            # Stop every per-bus denoise worker before dropping the processors.
            # Without this the old AudioProcessor's _dn_thread stays alive as a
            # daemon — wakes every 500 ms, finds an empty queue, goes back to
            # sleep — so each reload leaks a thread. They don't burn CPU but
            # accumulate across many reloads.
            for _proc in self._bus_processors.values():
                try:
                    _proc._dn_stop_worker()
                except Exception:
                    log_exc()
            self._bus_processors.clear()
            self._busses.clear()
            self.start()
            self.reloads += 1
            try:
                import metrics as _m
                _m.bus_reloads_total.inc()
            except Exception:
                log_exc()

    def apply_changes(self):
        """Match the running buses to routing_config.json, touching only the
        ones whose wiring changed.

        reload() stops the tick for everybody, so one new wire used to cut the
        Broadcastify feed, every recording and any transmission. Here the tick
        keeps running: a changed bus is muted, given two ticks to fall quiet,
        unkeyed, dropped and rebuilt. Falls back to reload() when nothing is
        running yet, or when the primary listen bus is involved, whose sources
        sync_listen_bus() owns.
        """
        with self._reload_lock:
            t = self._thread
            if not (self._running and t is not None and t.is_alive()):
                return self.reload()
            with open(self._config_path) as f:
                data = json.load(f)
            cfgs = {b['id']: b for b in data.get('busses', [])}
            conns = strip_retired_sinks(data.get('connections', []))
            new = {bid: self._bus_signature(b, conns) for bid, b in cfgs.items()}
            stale = [bid for bid in self._busses if self._bus_sigs.get(bid) != new.get(bid)]
            fresh = {bid for bid in cfgs if bid in stale or bid not in self._busses}
            if any(b.bus_type == 'listen' for i, b in self._busses.items() if i in stale) or \
                    any(cfgs[i]['type'] == 'listen' for i in fresh):
                return self.reload()

            for bid in stale:
                self._bus_config[bid] = {**self._bus_config.get(bid, {}), 'muted': True}
            if stale:
                seen, t0 = self._bm_tick_count, time.monotonic()
                while self._bm_tick_count < seen + 2 and time.monotonic() - t0 < 0.5:
                    time.sleep(0.01)
            for bid in stale:
                bus = self._busses.pop(bid)
                if hasattr(bus, 'shutdown'):
                    try:
                        bus.shutdown()
                    except Exception:
                        log_exc()
                proc = self._bus_processors.pop(bid, None)
                if proc is not None:
                    try:
                        proc._dn_stop_worker()
                    except Exception:
                        log_exc()
                for d in (self._bus_config, self._bus_levels, self._bus_sigs):
                    d.pop(bid, None)
            for bid, bus_cfg in cfgs.items():
                if bid in self._busses:
                    self._set_processing(bid, bus_cfg.get('name', bid), bus_cfg)
            if fresh:
                self._load_and_create_busses(only=fresh)
            # Config order decides which bus a tuner on two buses is tapped from.
            self._busses = {bid: self._busses[bid] for bid in cfgs if bid in self._busses}
            self.sync_listen_bus()
            if stale or fresh:
                print(f"  [BusManager] Applied: rebuilt {sorted(fresh)}, removed "
                      f"{sorted(set(stale) - fresh)}, {len(self._busses) - len(fresh)} untouched")

    def _release_all_ptt(self):
        """Send PTT-off to all endpoints with active auto-PTT."""
        gw = self.gateway
        if not hasattr(self, '_sink_ptt_hold'):
            return
        for _ep, _until in list(self._sink_ptt_hold.items()):
            if gw._link_ptt_active.get(_ep, False):
                try:
                    self._auto_ptt(_ep, False)
                except Exception:
                    log_exc()
            self._sink_ptt_hold[_ep] = 0

    def _auto_ptt(self, ep, state, force=False):
        """Key or release a link endpoint for a bus whose audio feeds it.

        Releases leave a radio alone that an operator is also keying, unless
        *force* (the safety timeout).
        """
        srv = self.gateway.link_server
        cmd = {'cmd': 'ptt', 'state': state}
        if not force:
            cmd['owner'] = 'bus:auto'
        srv.send_command_to(ep, cmd)
        self.gateway._link_ptt_active[ep] = bool(srv.ptt_holders(ep))

    def update_radio_reference(self, source_id):
        """Hot-swap a bus's radio reference when a link endpoint reconnects.

        Finds any bus whose radio matches *source_id* (sanitised) and
        replaces it with the current object from gw.link_endpoints.
        Also re-checks the routing config to catch TX-only buses where
        the old radio object may have been garbage collected on disconnect.
        No bus teardown — just swaps the pointer.
        """
        import json as _json
        gw = self.gateway
        new_radio = None
        ep_name = None
        for name, src in gw.link_endpoints.items():
            if getattr(src, 'source_id', None) == source_id:
                new_radio = src
                ep_name = name
                break
        if not new_radio:
            return

        # Load routing config to find which buses use this endpoint
        _tx_sink_id = source_id + '_tx'
        try:
            with open(self._config_path) as f:
                cfg = _json.load(f)
            connections = cfg.get('connections', [])
        except Exception:
            connections = []

        # Find bus IDs that have this endpoint as source or TX sink
        _bus_ids_for_ep = set()
        for c in connections:
            if c['type'] == 'source-bus' and c['from'] == source_id:
                _bus_ids_for_ep.add(c['to'])
            if c['type'] == 'bus-sink' and c['to'] == _tx_sink_id:
                _bus_ids_for_ep.add(c['from'])

        for bus_id, bus in self._busses.items():
            # Match by endpoint_name on current radio (if it's still alive)
            if hasattr(bus, '_radio') and bus._radio is not None:
                old_id = getattr(bus._radio, 'endpoint_name', '')
                if old_id == ep_name:
                    bus.set_radio(new_radio)
                    print(f"  [BusManager] Hot-swapped radio on bus '{bus_id}': {ep_name}")
                    continue
            # Match by routing config (catches stale/None radio references)
            if bus_id in _bus_ids_for_ep and hasattr(bus, '_radio'):
                bus.set_radio(new_radio)
                print(f"  [BusManager] Hot-swapped radio on bus '{bus_id}': {ep_name} (from routing)")
            # Also check TX source slots
            for slot in getattr(bus, '_tx_sources', []):
                old_id = getattr(slot.source, 'endpoint_name', '')
                if old_id == ep_name:
                    slot.source = new_radio
                    print(f"  [BusManager] Hot-swapped TX source on bus '{bus_id}': {ep_name}")

    def _load_and_create_busses(self, only=None):
        """Read routing_config.json and create bus instances (all, or the ids
        in *only*)."""
        try:
            with open(self._config_path) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return

        busses = data.get('busses', [])
        connections = data.get('connections', [])

        # One-time migration: strip retired sinks (routing_rules.RETIRED_SINKS):
        # 'recording' (a v1 stub; the per-bus R button is the real recorder)
        # and 'nul' (retired 2026-11-14 — a bus needs no sink to run). Drops
        # their bus→sink edges, their entry in each bus's sinks list, and
        # their Drawflow node.
        _before_conns = len(connections)
        connections = strip_retired_sinks(connections)
        for _b in busses:
            if any(s in RETIRED_SINKS for s in _b.get('sinks', [])):
                _b['sinks'] = [s for s in _b['sinks'] if s not in RETIRED_SINKS]
        _drawflow = data.get('layout', {}).get('drawflow', {}).get('Home', {}).get('data', {})
        _stripped_nodes = []
        for _nk in list(_drawflow.keys()):
            _n = _drawflow.get(_nk) or {}
            if ('sink' in (_n.get('class') or '').split()
                    and (_n.get('data') or {}).get('id') in RETIRED_SINKS):
                del _drawflow[_nk]
                _stripped_nodes.append(_nk)
        if _before_conns != len(connections) or _stripped_nodes:
            print(f"  [BusManager] Migration: removed retired sink(s) "
                  f"({_before_conns - len(connections)} connection(s), "
                  f"{len(_stripped_nodes)} node(s))")
            data['connections'] = connections
            try:
                from atomic_json import save_json
                save_json(self._config_path, data)
            except Exception as _e:
                print(f"  [BusManager] Migration save failed: {_e}")

        # Warn, do NOT refuse. The save paths reject new conflicts, so a
        # config that reaches here with one was hand-edited or predates the
        # rule -- and refusing to build the graph would take the whole
        # gateway down over a routing mistake. Loud on stdout is enough,
        # and it names the sink so the fix is obvious.
        for _cf in find_sink_conflicts(connections):
            print(f"  [BusManager] WARNING: sink '{_cf['sink']}' is fed by "
                  f"{len(_cf['busses'])} buses ({', '.join(_cf['busses'])}) — "
                  f"they will NOT mix. Expect interleaved audio, and on a TX "
                  f"sink a radio left unkeyed mid-transmission.")

        for bus_cfg in busses:
            bus_id = bus_cfg['id']
            if only is not None and bus_id not in only:
                continue
            bus_type = bus_cfg['type']
            bus_name = bus_cfg.get('name', bus_id)

            # Create the bus
            if bus_type == 'solo':
                bus = SoloBus(bus_name, self.config)
                _solo_radio = None
                # Find the radio from RX sources (e.g. aioc → bus)
                for c in connections:
                    if c['type'] == 'source-bus' and c['to'] == bus_id:
                        radio = self._get_radio_plugin(c['from'])
                        if radio:
                            _solo_radio = radio
                            bus.set_radio(radio, routing_id=c['from'])
                            print(f"  [BusManager] {bus_name}: radio from source {c['from']}")
                            break
                # TX-only sinks (e.g. aioc_tx) — set first as primary radio,
                # register remaining *_tx sinks as extras so PTT + audio fan
                # out to every wired radio.
                if not _solo_radio:
                    for c in connections:
                        if c['type'] == 'bus-sink' and c['from'] == bus_id and c['to'].endswith('_tx'):
                            radio = self._get_radio_plugin(c['to'])
                            if radio:
                                _solo_radio = radio
                                bus.set_radio(radio, routing_id=c['to'])
                                bus._tx_only = True  # Don't call get_audio()
                                print(f"  [BusManager] {bus_name}: TX-only radio from sink {c['to']}")
                                break
                # Register additional *_tx sinks as extra TX radios (simulcast).
                # Skips the one already set as the primary radio.
                for c in connections:
                    if c['type'] == 'bus-sink' and c['from'] == bus_id and c['to'].endswith('_tx'):
                        radio = self._get_radio_plugin(c['to'])
                        if radio and radio is not _solo_radio:
                            bus.add_extra_tx_radio(radio, routing_id=c['to'])
                            print(f"  [BusManager] {bus_name}: +extra TX radio {c['to']}")
                # Add TX sources (skip the radio itself)
                for c in connections:
                    if c['type'] == 'source-bus' and c['to'] == bus_id:
                        source = self._get_source(c['from'])
                        if source and source is not _solo_radio:
                            bus.add_tx_source(source, routing_id=c['from'])
                # Add non-radio sinks (and radio TX sink for level display)
                for c in connections:
                    if c['type'] == 'bus-sink' and c['from'] == bus_id:
                        sink_id = c['to']
                        bus.add_sink(sink_id)

            elif bus_type == 'duplex':
                bus = DuplexRepeaterBus(bus_name, self.config)
                sides = []
                for c in connections:
                    if c['type'] == 'source-bus' and c['to'] == bus_id:
                        radio = self._get_radio_plugin(c['from'])
                        if radio:
                            sides.append(radio)
                if len(sides) >= 2:
                    bus.set_side_a(sides[0])
                    bus.set_side_b(sides[1])
                elif len(sides) == 1:
                    bus.set_side_a(sides[0])
                # Add sinks
                for c in connections:
                    if c['type'] == 'bus-sink' and c['from'] == bus_id:
                        bus.add_sink(c['to'])

            elif bus_type == 'simplex':
                bus = SimplexRepeaterBus(bus_name, self.config)
                sides = []
                for c in connections:
                    if c['type'] == 'source-bus' and c['to'] == bus_id:
                        radio = self._get_radio_plugin(c['from'])
                        if radio:
                            sides.append(radio)
                if len(sides) >= 2:
                    bus.set_side_a(sides[0])
                    bus.set_side_b(sides[1])
                elif len(sides) == 1:
                    bus.set_side_a(sides[0])
                for c in connections:
                    if c['type'] == 'bus-sink' and c['from'] == bus_id:
                        bus.add_sink(c['to'])

            elif bus_type == 'listen':
                bus = ListenBus(bus_name, self.config)
                # Primary listen bus: sources are added by sync_listen_bus()
                # which uses the priority map for correct values.
                # Secondary listen buses: add sources from routing config directly.
                _primary_id = self.get_listen_bus_id()
                if bus_id == _primary_id:
                    self.listen_bus = bus
                    self._listen_bus_id = bus_id
                else:
                    for c in connections:
                        if c['type'] == 'source-bus' and c['to'] == bus_id:
                            source = self._get_source(c['from'])
                            if source:
                                _duck = getattr(source, 'duck', True)
                                _prio = getattr(source, 'sdr_priority', getattr(source, 'priority', 5))
                                _det = getattr(source, 'ptt_control', False)
                                bus.add_source(source, bus_priority=_prio, duckable=_duck, deterministic=_det, routing_id=c['from'])
                # Add sinks for all listen buses
                for c in connections:
                    if c['type'] == 'bus-sink' and c['from'] == bus_id:
                        bus.add_sink(c['to'])
            else:
                continue

            self._set_processing(bus_id, bus_name, bus_cfg)
            # Published last: a tick may pick it up at once.
            self._bus_sigs[bus_id] = self._bus_signature(bus_cfg, connections)
            self._busses[bus_id] = bus

            print(f"  [BusManager] Created {bus_type} bus: {bus_name}")

    @staticmethod
    def _bus_signature(bus_cfg, connections):
        """What a bus object is built from. Same signature = no rebuild needed."""
        bus_id = bus_cfg['id']
        return (bus_cfg['type'],
                tuple(c['from'] for c in connections
                      if c['type'] == 'source-bus' and c['to'] == bus_id),
                tuple(c['to'] for c in connections
                      if c['type'] == 'bus-sink' and c['from'] == bus_id))

    def _set_processing(self, bus_id, bus_name, bus_cfg):
        """Apply a bus's mute and processing settings, to a new bus or a
        running one."""
        proc_cfg = bus_cfg.get('processing', {})
        proc_cfg['muted'] = bus_cfg.get('muted', False)
        self._bus_config[bus_id] = proc_cfg
        # The bus noise gate ('gate') was replaced by AGC and the notch
        # removed on 2026-11-13; stale 'gate'/'notch' keys are ignored. Source-
        # level gates (TH-9800, SDR, KV4P, D75) are untouched.
        running = self._bus_processors.get(bus_id)
        if running or any(proc_cfg.get(k) for k in ('agc', 'comp', 'hpf', 'lpf', 'dfn')):
            proc = running or AudioProcessor(f"bus_{bus_id}", self.config)
            proc.enable_agc = proc_cfg.get('agc', False)
            proc.enable_comp = proc_cfg.get('comp', False)
            proc.enable_hpf = proc_cfg.get('hpf', False)
            proc.enable_lpf = proc_cfg.get('lpf', False)
            proc.enable_dfn = proc_cfg.get('dfn', False)
            proc.dfn_mix = max(0.0, min(1.0, float(proc_cfg.get('dfn_mix', 0.5))))
            # Denoise bypass threshold (dBFS). Missing key → -60
            # (historical hardcoded value — behavior unchanged).
            proc.dfn_bypass_db = max(-90.0, min(-20.0,
                float(proc_cfg.get('dfn_bypass_db', -60.0))))
            # A missing or removed engine ('rnnoise', 'deepfilternet')
            # maps to the default; set_dfn_engine rejects anything else
            # without killing the bus. A stale 'dfn_atten_db' key in an
            # old routing_config.json is ignored.
            proc.set_dfn_engine(str(proc_cfg.get('dfn_engine', '')))
            self._bus_processors[bus_id] = proc
            # Start the denoise worker now: it builds its own stream
            # (a private ONNX session) on its
            # own thread, so that cost lands neither on startup nor on
            # the first live audio tick.
            if proc.enable_dfn:
                proc._dn_ensure_worker()
            _tags = [k.upper() if k != 'dfn' else f"DFN({proc.dfn_engine})"
                     for k in ('hpf', 'lpf', 'dfn', 'agc', 'comp')
                     if proc_cfg.get(k)]
            if not running:
                print(f"  [BusManager] {bus_name}: processing [{' '.join(_tags)}]")

    def _get_radio_plugin(self, sink_id):
        """Get a radio plugin by its sink ID (e.g. 'kv4p_vhf_tx' → endpoint)."""
        gw = self.gateway
        if sink_id in ('aioc_tx', 'aioc') and getattr(gw, 'th9800_plugin', None):
            return gw.th9800_plugin
        # External plugins (auto-discovered): TX sink is '<pid>_tx', RX is '<pid>'.
        _ext = getattr(gw, '_external_plugins', {})
        if sink_id.endswith('_tx') and sink_id[:-3] in _ext:
            return _ext[sink_id[:-3]]
        if sink_id in _ext:
            return _ext[sink_id]
        # Link endpoint lookup by source_id or sink_id (covers all kv4p
        # endpoints as kv4p_vhf / kv4p_vhf_tx / kv4p_uhf / kv4p_uhf_tx)
        for name, src in gw.link_endpoints.items():
            if getattr(src, 'sink_id', None) == sink_id:
                return src
            if getattr(src, 'source_id', None) == sink_id:
                return src
        return None

    def _get_source(self, source_id):
        """Get a source object by its ID."""
        gw = self.gateway
        if source_id == 'sdr1' and gw.sdr_plugin and getattr(gw.sdr_plugin, '_tuner1', None):
            return gw.sdr_plugin._tuner1
        elif source_id == 'sdr2' and gw.sdr_plugin and getattr(gw.sdr_plugin, '_tuner2', None):
            return gw.sdr_plugin._tuner2
        elif source_id == 'sdr' and gw.sdr_plugin:
            # Legacy: return tuner1 if available, else combined plugin
            if getattr(gw.sdr_plugin, '_tuner1', None):
                return gw.sdr_plugin._tuner1
            return gw.sdr_plugin
        # 'kv4p' as a bare source_id no longer exists — kv4p endpoints
        # appear as 'kv4p_vhf' / 'kv4p_uhf' and are handled by the link
        # endpoint loop below.
        elif source_id == 'aioc' and getattr(gw, 'th9800_plugin', None):
            return gw.th9800_plugin
        elif source_id == 'bgm' and getattr(gw, 'bgm_source', None):
            return gw.bgm_source
        elif source_id == 'announcer' and getattr(gw, 'announcer_source', None):
            return gw.announcer_source
        elif source_id == 'netplayer' and getattr(gw, 'netplayer_source', None):
            return gw.netplayer_source
        elif source_id == 'playback' and getattr(gw, 'playback_source', None):
            return gw.playback_source
        elif source_id == 'loop_playback' and getattr(gw, 'loop_playback_source', None):
            return gw.loop_playback_source
        elif source_id == 'webmic' and getattr(gw, 'web_mic_source', None):
            return gw.web_mic_source
        elif source_id == 'announce' and getattr(gw, 'announce_input_source', None):
            return gw.announce_input_source
        elif source_id == 'monitor' and getattr(gw, 'web_monitor_source', None):
            return gw.web_monitor_source
        elif source_id == 'mumble_rx' and getattr(gw, 'mumble_source', None):
            return gw.mumble_source
        elif source_id == 'remote_audio' and getattr(gw, 'remote_audio_source', None):
            return gw.remote_audio_source
        # External plugins (auto-discovered from plugins/ directory)
        _ext = getattr(gw, '_external_plugins', {})
        if source_id in _ext:
            return _ext[source_id]
        # Link endpoint lookup by source_id
        for name, src in gw.link_endpoints.items():
            if getattr(src, 'source_id', None) == source_id:
                return src
        return None

    def _deliver_audio(self, bus_output, bus_id, ctx):
        """Deliver a bus's audio output to connected sinks + PCM/MP3 streams.

        v3.5-C: read-side state comes from `ctx` (TickContext), built once
        per tick. Writes (level meters, _link_tx_levels, _link_ptt_active,
        calculate_audio_level method calls) still target `gw` directly —
        those move in v3.5-D.
        """
        _t_deliver_start = time.monotonic()
        gw = self.gateway
        bus_cfg = self._bus_config.get(bus_id, {})
        _st = ctx.stream_trace
        _is_listen = (bus_id == self._listen_bus_id)
        _audio_level = None  # cached: all sinks get same processed audio

        # Apply bus processing ONCE (IIR filters are stateful — must not run per-sink).
        _proc = self._bus_processors.get(bus_id)
        _processed_audio = None
        if _proc and bus_output.mixed_audio is not None:
            _t_proc = time.monotonic()
            _processed_audio = _proc.process(bus_output.mixed_audio)
            _proc_ms = (time.monotonic() - _t_proc) * 1000
            if _st and _proc_ms > 5:
                _st.record(f'{bus_id}_deliver', 'processing', bus_output.mixed_audio,
                           -1, f'{_proc_ms:.1f}ms')
            # Replace per-sink audio refs (most busses send same mixed audio to all sinks)
            for sink_id in list(bus_output.audio):
                if bus_output.audio[sink_id] is not None:
                    bus_output.audio[sink_id] = _processed_audio
        elif (_proc and bus_output.audio
              and isinstance(self._busses.get(bus_id), (SoloBus, ListenBus))):
            # Bus went quiet: play out what the denoise delay line still
            # holds (the last DN_LAG chunks of the burst) instead of
            # stranding it. Solo/listen buses send ONE mix to every sink and
            # key .audio by sink even when the values are None, so this
            # reaches the same sinks. Repeater buses route per side — never
            # fill their sinks blindly.
            _flushed = _proc.flush()
            if _flushed is not None:
                _processed_audio = _flushed
                for sink_id in list(bus_output.audio):
                    bus_output.audio[sink_id] = _flushed

        # Listen bus: decay sink levels when no audio
        if _is_listen and bus_output.mixed_audio is None:
            self._meters['stream_audio'] = max(0, int(self._meters['stream_audio'] * 0.7))
            self._meters['stream_audio_l'] = max(0, int(self._meters['stream_audio_l'] * 0.7))
            self._meters['stream_audio_r'] = max(0, int(self._meters['stream_audio_r'] * 0.7))
            self._meters['mumble_tx'] = max(0, int(self._meters['mumble_tx'] * 0.7))
            self._meters['transcription'] = max(0, int(self._meters['transcription'] * 0.7))

        for sink_id, audio in bus_output.audio.items():
            if audio is None:
                continue
            if sink_id in ctx.muted_sinks:
                continue

            # Apply per-sink gain (passive sinks like mumble, broadcastify, speaker).
            # Tanh soft-clip for gain > 1 so pushing sliders past 100% rolls
            # off cleanly instead of flat-topping into square-wave harmonics.
            _sg = ctx.sink_gains.get(sink_id)
            if _sg is not None and _sg != 1.0:
                audio = apply_gain(audio, _sg)

            # Compute level once for level-tracking sinks
            if _audio_level is None:
                _audio_level = gw.calculate_audio_level(audio)

            _t_sink = time.monotonic()

            # Passive sinks
            if sink_id == 'mumble' and ctx.mumble:
                # Listen-bus mumble: gate via the bus-wide VAD pass flag
                # computed in _handle_listen_tick. Non-listen-bus mumble
                # (solo / repeater) has no bus-wide VAD, so we apply a
                # sink-side envelope-follower so squelch-hiss off the AIOC
                # mic doesn't show as continuous TX in the Mumble channel.
                if _is_listen:
                    _gate_pass = self._listen_vad_pass
                else:
                    _gate_pass = self._mumble_sink_vad(audio)
                if not _gate_pass:
                    self._meters['mumble_tx'] = max(0, int(self._meters['mumble_tx'] * 0.7))
                    continue
                # v3.5-A: pymumble add_sound runs off-tick on
                # SinkDrain-mumble. Frame buffering moved drain-side
                # too (only one thread mutates the accumulator).
                # pymumble.SoundOutput is internally thread-safe.
                self._enqueue_sink('mumble', (audio,))
                _prev = self._meters['mumble_tx']
                self._meters['mumble_tx'] = update_level(_prev, _audio_level)
                if _st and _st.active:
                    _st.record(f'{bus_id}_deliver', 'mumble', audio, -1, 'enq')
            elif sink_id == 'speaker':
                gw._speaker_enqueue(audio)
                if _st:
                    _st.record(f'{bus_id}_deliver', 'speaker', audio)
            elif sink_id in ('broadcastify_l', 'broadcastify_r') and ctx.stream_output is not None:
                # Dual-channel feed. Park this side in a per-tick slot rather
                # than enqueueing it — the two channels come from DIFFERENT
                # buses and must be sample-aligned before interleaving.
                # _flush_broadcastify_stereo() combines them at the end of the
                # tick and enqueues ONE payload, so both channels always travel
                # through a single bounded queue. That is what keeps them in
                # sync: with a queue each, one side dropping a chunk (maxlen=8)
                # would offset the channels permanently, and the drift would be
                # invisible until someone noticed the two receivers had
                # separated by seconds.
                _side = 'left' if sink_id.endswith('_l') else 'right'
                self._bcfy_ch[_side] = audio
                if ctx.stream_output.connected:
                    # Per-channel meters: the whole point of a dual feed is that
                    # the two sides carry different receivers, so a shared meter
                    # would show the same bar on both nodes and hide exactly the
                    # asymmetry you want to see. 'stream_audio' stays as the
                    # aggregate for the dashboard and the Prometheus
                    # bus_audio_level{bus=stream} series.
                    _mk = 'stream_audio_l' if _side == 'left' else 'stream_audio_r'
                    self._meters[_mk] = _audio_level
                    self._meters['stream_audio'] = max(
                        self._meters.get('stream_audio_l', 0),
                        self._meters.get('stream_audio_r', 0))
                if _st and _st.active:
                    _st.record(f'{bus_id}_deliver', sink_id, audio, -1, 'slot')
            elif sink_id == 'broadcastify' and ctx.stream_output is not None:
                # v3.5-A: send_audio runs off-tick on SinkDrain-broadcastify.
                # Level meter still updates here so the UI tracks tick-aligned.
                self._enqueue_sink('broadcastify', (audio,))
                # Update the level meter whenever broadcastify is actually
                # receiving audio, regardless of which bus delivered it.
                # The pre-v2.0 `_is_listen` gate here was a holdover from
                # the era when broadcastify always lived on the listen bus.
                if ctx.stream_output.connected:
                    self._meters['stream_audio'] = _audio_level
                if _st and _st.active:
                    _st.record(f'{bus_id}_deliver', 'broadcastify', audio, -1, 'enq')
            elif sink_id == 'transcription' and ctx.transcriber is not None:
                try:
                    _bus_obj = self._busses.get(bus_id)
                    _upstream = getattr(_bus_obj, 'last_dominant_source', None) if _bus_obj else None
                    ctx.transcriber.feed(audio, source_id=bus_id, upstream_source=_upstream)
                    _prev = self._meters['transcription']
                    self._meters['transcription'] = update_level(_prev, _audio_level)
                except Exception as _te:
                    # Log once so future regressions are visible instead of silent.
                    if not hasattr(self, '_trans_err_logged'):
                        self._trans_err_logged = True
                        print(f"  [Transcribe] feed error: {_te}")
            elif sink_id == 'remote_audio_tx' and ctx.remote_audio_server is not None:
                if ctx.remote_audio_server.connected:
                    try:
                        _t_ra = time.monotonic()
                        ctx.remote_audio_server.send_audio(audio)
                        _ra_ms = (time.monotonic() - _t_ra) * 1000
                        if _st:
                            _extra = f'remote_tx {_ra_ms:.1f}ms' if _ra_ms > 5 else ''
                            _st.record(f'{bus_id}_deliver', 'remote_audio_tx', audio, -1, _extra)
                        _prev = self._meters['remote_audio_tx']
                        self._meters['remote_audio_tx'] = update_level(_prev, _audio_level)
                    except Exception:
                        log_exc()

            # Radio TX sinks — SoloBus Phase 3 already calls put_audio(),
            # so here we only track TX level for the routing page display.
            # Listen bus: actually send audio to link endpoints via link_server.
            elif sink_id == 'aioc_tx' or self._get_radio_plugin(sink_id):
                for _eln, _els in ctx.link_endpoints.items():
                    if getattr(_els, 'sink_id', None) == sink_id:
                        # Send audio to link endpoint for TX
                        # Skip if the bus already sent via put_audio (solo bus Phase 3)
                        _bus_obj = self._busses.get(bus_id)
                        _already_sent = (hasattr(_bus_obj, '_tx_only') and _bus_obj._tx_only
                                         and hasattr(_bus_obj, '_ptt_active') and _bus_obj._ptt_active)
                        if not _already_sent and ctx.link_server is not None:
                            _ep_settings = ctx.link_endpoint_settings.get(_eln, {})
                            if not _ep_settings.get('tx_muted', False):
                                try:
                                    ctx.link_server.send_audio_to(_eln, audio)
                                    if _st and _st.active:
                                        _st.record(f'{bus_id}_deliver', f'link_tx:{_eln}', audio)
                                except Exception:
                                    log_exc()
                                # Auto-PTT: track hold timer (actual send deferred to tick loop)
                                if not hasattr(self, '_sink_ptt_hold'):
                                    self._sink_ptt_hold = {}
                                # Level (0-100) the bus output must reach to key
                                # a link endpoint, and how long the key is held
                                # after the last qualifying chunk. Both were
                                # hardcoded (10 / 0.5 s); a quiet source could
                                # never key, and a source with gaps re-keyed
                                # constantly. Tune via gateway_config.txt.
                                _ptt_threshold = float(self.config.LINK_AUTO_PTT_THRESHOLD)
                                _ptt_hold_s = float(self.config.LINK_AUTO_PTT_HOLD)
                                if _audio_level is not None and _audio_level >= _ptt_threshold:
                                    if not hasattr(self, '_sink_ptt_start'):
                                        self._sink_ptt_start = {}
                                    if not hasattr(self, '_sink_ptt_pending'):
                                        self._sink_ptt_pending = {}
                                    self._sink_ptt_hold[_eln] = time.monotonic() + _ptt_hold_s
                                    if not gw._link_ptt_active.get(_eln, False):
                                        self._sink_ptt_pending[_eln] = True
                                        self._sink_ptt_start[_eln] = time.monotonic()
                        # Track TX level for routing display
                        _prev = self._link_tx_meters.get(_eln, 0)
                        self._link_tx_meters[_eln] = update_level(_prev, _audio_level or 0)
                        break

        # Per-bus PCM/MP3: deposit processed audio into shared buffer.
        proc_cfg = bus_cfg
        mixed = _processed_audio if _processed_audio is not None else bus_output.mixed_audio
        if mixed is not None:
            self._bus_final_tick[bus_id] = mixed
            if proc_cfg.get('pcm', False):
                # Stage for per-tick mixing — actual queue.append + WS push
                # happens once at end of tick after all buses have delivered.
                self._pcm_tick.append(mixed)
                if _st and _st.active:
                    _st.record(f'{bus_id}_pcm', 'stage', mixed,
                               len(self._pcm_tick))
            if proc_cfg.get('mp3', False):
                self._mp3_tick.append(mixed)
            # Loop recording: feed processed audio to LoopRecorder
            if proc_cfg.get('loop', False):
                _lr = ctx.loop_recorder
                if _lr:
                    # Sync per-bus retention from routing config
                    _lh = proc_cfg.get('loop_hours', 0)
                    if _lh and _lh != _lr.get_retention(bus_id):
                        _lr.set_retention(bus_id, _lh)
                    _t_lr = time.monotonic()
                    _lr.feed(bus_id, mixed)
                    _lr_ms = (time.monotonic() - _t_lr) * 1000
                    if _st and _lr_ms > 5:
                        _st.record(f'{bus_id}_deliver', 'loop_rec', mixed,
                                   -1, f'{_lr_ms:.1f}ms')

        # Total deliver timing
        _deliver_total = (time.monotonic() - _t_deliver_start) * 1000
        if _st and _deliver_total > 10:
            _st.record(f'{bus_id}_deliver', 'total', bus_output.mixed_audio,
                       -1, f'{_deliver_total:.1f}ms')

    def _handle_listen_tick(self, output, chunk_size, ctx):
        """Handle listen-bus-specific post-tick work.

        Called from _tick_loop after the primary listen bus tick, before
        _deliver_audio.  Handles: health flags, ducked states, click
        suppression, VAD, EchoLink, automation.
        """
        gw = self.gateway
        data = output.mixed_audio

        # Health flags
        if data is not None:
            gw.last_audio_capture_time = time.time()
            gw.audio_capture_active = True
        else:
            gw.audio_capture_active = False

        # Ducked states for status bar
        gw.sdr_ducked = 'SDR1' in output.ducked_sources
        gw.sdr2_ducked = 'SDR2' in output.ducked_sources
        gw.remote_audio_ducked = 'SDRSV' in output.ducked_sources

        # Mixer trace state (read by status monitor and trace dump)
        if hasattr(self.listen_bus, '_last_trace_state'):
            gw._last_mixer_trace_state = self.listen_bus._last_trace_state.copy()

        # VAD (computed here, used by _deliver_audio for mumble gating)
        _audio_for_vad = data
        _proc = self._bus_processors.get(self._listen_bus_id)
        # VAD should run on processed audio if a processor exists,
        # but processing hasn't been applied yet (done in _deliver_audio).
        # For now, run on raw mixer output — matches old behavior.
        self._listen_vad_pass = (
            gw.check_vad(_audio_for_vad)
            if (ctx.enable_vad and _audio_for_vad)
            else True
        )

        # Click suppression on mixer output
        if data and len(data) >= 16:
            _arr = np.frombuffer(data, dtype=np.int16)
            _diffs = np.abs(np.diff(_arr.astype(np.int32)))
            _clicks = np.where(_diffs > 8000)[0]
            if len(_clicks) > 0:
                _farr = _arr.astype(np.float32)
                for _idx in _clicks:
                    _lo = max(0, _idx - 2)
                    _hi = min(len(_farr) - 1, _idx + 3)
                    if _hi - _lo >= 2:
                        _farr[_lo:_hi+1] = np.linspace(_farr[_lo], _farr[_hi], _hi - _lo + 1)
                _fixed = np.clip(_farr, -32768, 32767).astype(np.int16).tobytes()
                for sink_id in list(output.audio):
                    if output.audio[sink_id] is not None:
                        output.audio[sink_id] = _fixed

        # Automation recorder — v3.5-A: drained off-tick on
        # SinkDrain-automation_recorder (writes to lame ffmpeg stdin).
        if data is not None:
            ae = ctx.automation_engine
            if ae and ae.recorder.is_recording():
                self._enqueue_sink('automation_recorder', (data,))

        # EchoLink (legacy — not in routing config, checked by config flag).
        # v3.5-A: drained off-tick on SinkDrain-echolink_legacy.
        if data is not None and ctx.echolink_source is not None and ctx.radio_to_echolink:
            self._enqueue_sink('echolink_legacy', (data,))

    def _gc_callback(self, phase, info):
        """Record GC pause events for diagnostics.

        CPython collects with the GIL held, so this duration is the pause
        EVERY thread sees, not just the one that called collect(). The tick
        loop deliberately collects at the end of its body so the pause is
        absorbed by the sleep window — an overrun past the tick interval is
        the case that actually costs audio, so it's counted separately.
        """
        if phase == 'start':
            self._gc_start = time.monotonic()
        elif phase == 'stop' and hasattr(self, '_gc_start'):
            dur_ms = (time.monotonic() - self._gc_start) * 1000
            _gen = info.get('generation', -1)
            self._gc_events.append((time.monotonic(), _gen, dur_ms))
            try:
                import metrics as _m
                _m.gc_pause_ms.labels(generation=str(_gen)).observe(dur_ms)
                if dur_ms > self._tick_interval * 1000:
                    _m.gc_pause_overrun_total.inc()
                    print(f"  [BusManager] GC gen-{_gen} pause {dur_ms:.0f}ms "
                          f"exceeded the {self._tick_interval*1000:.0f}ms tick "
                          f"interval — a tick was delayed")
            except Exception:
                log_exc()

    def dump_tick_trace(self):
        """Return tick trace data for analysis.  Called by audio_trace dump."""
        return list(self._tick_trace)

    def _log_tick_error(self, bus_id, exc):
        """Log a per-bus tick exception without flooding the log.

        This runs at 20 Hz: a persistent error used to print a full
        traceback every tick (~1.7M a day, to both the journal and the log
        file). Now: a traceback the first time an error message is seen for
        a bus, then one summary line a minute while it keeps happening.
        """
        if not hasattr(self, '_tick_err_state'):
            self._tick_err_state = {}
        if len(self._tick_err_state) > 200:
            self._tick_err_state.clear()  # messages that embed changing values
        key = (bus_id, f'{type(exc).__name__}: {exc}')
        now = time.monotonic()
        st = self._tick_err_state.get(key)
        if st is None:
            self._tick_err_state[key] = [now, 0]
            print(f"  [BusManager] {bus_id} tick error: {exc}")
            import traceback; traceback.print_exc()
            return
        st[1] += 1
        if now - st[0] >= 60.0:
            print(f"  [BusManager] {bus_id} tick error repeated {st[1]}x "
                  f"in the last {now - st[0]:.0f}s: {exc}")
            st[0], st[1] = now, 0

    def _tick_loop_owning_gc(self):
        """Run the tick loop, and hand GC back to the interpreter when it ends.

        The tick loop disables automatic collection process-wide and runs it
        manually. If the loop stops -- a reload, stop(), or an exception --
        nothing else collects, so automatic GC must come back on here.
        """
        try:
            self._tick_loop()
        finally:
            gc.enable()

    def _tick_loop(self):
        """Main bus tick loop — runs all non-primary busses.

        Uses accumulative timing (matching the main audio loop) to prevent
        systematic clock drift.  Previous code reset next_tick after each
        iteration, causing period = tick_interval + processing_time.
        """
        chunk_size = self.config.AUDIO_CHUNK_SIZE

        # ── Thread priority ─────────────────────────────────────────────
        # v2.0 moved ALL mixing, source reads and sink delivery onto this
        # thread, and the SCHED_RR elevation with it; audio_transmit_loop,
        # which now only drains queues, runs at normal priority, so the thread doing
        # the actual audio work isn't starved by transcription / denoise /
        # web threads under load.
        #
        # SCHED_RESET_ON_FORK: Linux threads inherit their creator's policy,
        # so every thread started from the tick (TranscribeFeed, SinkDrain-*,
        # PTT-*) silently ran SCHED_RR too and could preempt rtl_airband /
        # sdrplay_apiService (found 2026-11-14). With the flag, threads this
        # one creates start as normal SCHED_OTHER threads; only the tick is RT.
        try:
            os.sched_setscheduler(0, os.SCHED_RR | os.SCHED_RESET_ON_FORK, os.sched_param(10))
            print("  [BusManager] Tick thread: SCHED_RR (realtime, priority 10)")
        except (PermissionError, OSError, AttributeError):
            try:
                os.nice(-10)
                print("  [BusManager] Tick thread: nice -10")
            except (PermissionError, OSError):
                pass  # best-effort

        # ── GC control: disable automatic collection in this hot path ──
        gc.disable()
        # The collect+freeze is DEFERRED to the tick body (_FREEZE_AT_TICK), not
        # done here. Freezing at loop entry only captures what has been
        # allocated by this instant, and the expensive graphs are allocated
        # later: RadioTranscriber.start() returns immediately and loads Silero
        # VAD + Moonshine ONNX on its own thread ~2 s afterwards, and
        # discover_plugins() + reload() also run after start(). Measured
        # 2026-07-27 over 2h23m with the freeze here: every one of 14 gen-2
        # collects took ~63 ms against a 50 ms tick, i.e. delayed a tick every
        # 10 minutes. Building those subsystems earlier does NOT fix it — the
        # allocation is late, not the construction — so the freeze waits
        # instead. See core/lifecycle.py for why the build order still matters
        # for gen-0/gen-1.
        gc.callbacks.append(self._gc_callback)
        print("  [BusManager] GC disabled in tick loop; manual gen-0/5s, gen-1/60s, gen-2/10min")

        # ── Accumulative self-clock (matches gateway_core.audio_transmit_loop) ──
        _next_tick = time.monotonic()
        _prev_tick_time = _next_tick
        _tick_num = 0

        # A tick thread that outlives stop()'s 2 s join (stalled in a sink)
        # must not resume beside its replacement once start() sets _running
        # again, so it also checks that it is still the current thread.
        _me = threading.current_thread()
        while self._running:
            if self._thread is not _me:
                self.stale_tick_exits += 1
                try:
                    import metrics as _m
                    _m.bus_stale_tick_exits_total.inc()
                except Exception:
                    log_exc()
                print("  [BusManager] superseded tick thread exiting")
                break
            _tick_num += 1
            # ── Timing: sleep until next tick, accumulate (never reset) ──
            _now = time.monotonic()
            if _next_tick > _now:
                time.sleep(_next_tick - _now)
            elif _now - _next_tick > self._tick_interval:
                # Snap forward: skip ALL missed ticks, don't play catch-up.
                # Without this, after a 600ms stall the loop runs 12 ticks
                # back-to-back with 0ms gaps, causing TX stutter.
                _missed = int((_now - _next_tick) / self._tick_interval)
                _next_tick = _now
                if self._tick_trace is not None:
                    self._tick_trace.append((
                        _now, 0.0, 0.0, _tick_num,
                        len(self._pcm_queue),
                        {'_stall_skip': _missed},
                    ))
            _next_tick += self._tick_interval

            _tick_start = time.monotonic()
            _tick_dt = (_tick_start - _prev_tick_time) * 1000  # ms since last tick
            _prev_tick_time = _tick_start

            # Cross-clock correlation: main loop reads this to measure drift
            self._bm_tick_count = _tick_num
            self._bm_tick_mono = (_tick_num, _tick_start)

            # ── Per-bus tick + deliver ──────────────────────────────────────
            _bus_timings = {}
            gw = self.gateway
            # v3.5-C: snapshot the read-side gateway state once for the
            # whole tick so deliver / listen-tick code observes a stable
            # view of routing + config + sink target refs.
            ctx = self._build_tick_context()
            self._bus_final_tick.clear()
            # A copy: apply_changes() adds and drops buses while this runs.
            for bus_id, bus in list(self._busses.items()):
                try:
                    # Skip muted busses
                    if self._bus_config.get(bus_id, {}).get('muted', False):
                        self._bus_levels[bus_id] = 0
                        continue
                    _t0 = time.monotonic()
                    output = bus.tick(chunk_size)
                    _t_tick = (time.monotonic() - _t0) * 1000

                    # ── Listen bus specific handling ──
                    if bus_id == self._listen_bus_id:
                        self._handle_listen_tick(output, chunk_size, ctx)

                    # Track bus output level
                    _mixed = output.mixed_audio
                    if _mixed is not None:
                        _prev = self._bus_levels.get(bus_id, 0)
                        _lv = pcm_level(_mixed, current=_prev)
                    else:
                        _tx_active = output.status.get('tx_audio_active', False)
                        _lv = 50 if _tx_active else 0
                        _prev = self._bus_levels.get(bus_id, 0)
                    self._bus_levels[bus_id] = _lv

                    _t1 = time.monotonic()
                    self._deliver_audio(output, bus_id, ctx)
                    _t_deliver = (time.monotonic() - _t1) * 1000

                    _bus_timings[bus_id] = (_t_tick, _t_deliver, _lv)

                    # Stream trace: record bus tick + deliver with timing
                    if ctx.stream_trace and (_t_tick > 5 or _t_deliver > 5):
                        ctx.stream_trace.record(f'{bus_id}_bus', 'tick_slow',
                                   output.mixed_audio, -1,
                                   f'tick={_t_tick:.1f}ms deliver={_t_deliver:.1f}ms')

                except Exception as e:
                    self._log_tick_error(bus_id, e)

            # ── Dual-channel Broadcastify: combine L/R for THIS tick ────────
            # Must run after every bus has delivered, so both channels cover
            # the same 50 ms. Outside the per-bus try/except on purpose: it is
            # not owned by any one bus, and a failure here would otherwise be
            # attributed to whichever bus happened to be last.
            try:
                self._flush_broadcastify_stereo(chunk_size)
            except Exception as e:
                if not hasattr(self, '_bcfy_err_logged'):
                    self._bcfy_err_logged = True
                    print(f"  [BusManager] broadcastify stereo combine error: {e}")

            # ── v3.5-D: publish tick-owned meters to gateway ───────────────
            # BusManager owns the canonical level values; one-shot mirror
            # per tick keeps existing UI consumers (status JSON, level bars,
            # link endpoint /level field) reading from gw without each
            # consumer learning a new attribute path.
            gw.stream_audio_level = self._meters['stream_audio']
            gw.stream_audio_l_level = self._meters['stream_audio_l']
            gw.stream_audio_r_level = self._meters['stream_audio_r']
            gw.mumble_tx_level = self._meters['mumble_tx']
            gw.transcription_audio_level = self._meters['transcription']
            gw.remote_audio_tx_level = self._meters['remote_audio_tx']
            try:
                import metrics as _m
                _m.bus_audio_level.labels(bus='stream').set(self._meters['stream_audio'] / 100.0)
                _m.bus_audio_level.labels(bus='mumble_tx').set(self._meters['mumble_tx'] / 100.0)
                _m.bus_audio_level.labels(bus='transcription').set(self._meters['transcription'] / 100.0)
                _m.bus_audio_level.labels(bus='remote_audio_tx').set(self._meters['remote_audio_tx'] / 100.0)
                for _eln, _lv in self._link_tx_meters.items():
                    _m.bus_audio_level.labels(bus=f'link_{_eln}').set(_lv / 100.0)
            except Exception:
                log_exc()
            # Reuse the dict in-place so anything holding a reference still works.
            _gw_link_tx = getattr(gw, '_link_tx_levels', None)
            if _gw_link_tx is not None:
                _gw_link_tx.clear()
                _gw_link_tx.update(self._link_tx_meters)
            else:
                gw._link_tx_levels = dict(self._link_tx_meters)

            # ── Flush per-tick PCM/MP3: mix contributions from all buses ──
            # Multiple buses routed to pcm/mp3 are mixed (summed with soft
            # limiter) into one chunk per tick rather than interleaved.
            # Browser monitor taps. EXCLUSIVE with the bus mix: the PCM stream
            # carries either the routing-selected buses, or one tapped node —
            # never both. Mixing them meant pressing AS1 also brought in every
            # bus with 'P' set, which is not what "monitor this node" means.
            # Selecting a tap therefore discards this tick's bus contributions.
            # Taps are bus-following (SDR tuners and AllStar nodes,
            # tap_from_bus=True): they carry the PROCESSED output of the bus
            # the source is routed to — the same audio a 'P' sink on that bus
            # would get, so the source gain slider and the bus's D/C/...
            # buttons are audible. An AllStar node on no bus falls back to its
            # own raw queue (pcm_taps.take_chunk).
            _taps = [src for src in tap_sources(gw) if src.pcm_tap]
            if _taps:
                self._pcm_tick.clear()
                for _plg in _taps:
                    _tapped = take_tap_chunk(self._busses, self._bus_final_tick, _plg)
                    if _tapped:
                        self._pcm_tick.append(_tapped)

            if self._pcm_tick:
                # Same-tick contributions from different buses ARE mixed
                # (they're simultaneous) — additive_mix sums once and
                # limits once instead of the old pairwise chaining.
                _pcm_out = additive_mix(self._pcm_tick)
                self._pcm_queue.append(_pcm_out)
                _wcs = getattr(gw, 'web_config_server', None)
                if _wcs and _wcs._ws_clients:
                    _wcs.push_ws_audio(_pcm_out)
                self._pcm_tick.clear()
            if self._mp3_tick:
                _mp3_out = additive_mix(self._mp3_tick)
                self._mp3_queue.append(_mp3_out)
                self._mp3_tick.clear()

            # ── Auto-PTT key/release for link endpoint TX sinks ─────────
            # PTT commands sent here (outside deliver) to avoid blocking tick
            if not hasattr(self, '_sink_ptt_start'):
                self._sink_ptt_start = {}
            if not hasattr(self, '_sink_ptt_pending'):
                self._sink_ptt_pending = {}
            # Send pending PTT-on commands
            for _ptt_ep in list(self._sink_ptt_pending):
                if self._sink_ptt_pending.pop(_ptt_ep, False):
                    try:
                        self._auto_ptt(_ptt_ep, True)
                    except Exception:
                        log_exc()
            # Auto-PTT time-out: the same PTT_TIMEOUT_SECONDS as manual keying
            # (it was a separate hard-coded 180 s). With the time-out set to
            # 0 (off) this bus backstop stays at 180 s, as before: auto-PTT
            # follows audio, and stuck audio must not hold a radio forever.
            _PTT_SAFETY_TIMEOUT = float(self.config.PTT_TIMEOUT_SECONDS or 0) or 180.0
            if hasattr(self, '_sink_ptt_hold'):
                _now_ptt = time.monotonic()
                for _ptt_ep, _ptt_until in list(self._sink_ptt_hold.items()):
                    # Safety timeout: force unkey after _PTT_SAFETY_TIMEOUT
                    _ptt_start = self._sink_ptt_start.get(_ptt_ep, 0)
                    if _ptt_start > 0 and _now_ptt - _ptt_start > _PTT_SAFETY_TIMEOUT:
                        if gw._link_ptt_active.get(_ptt_ep, False):
                            print(f"  [BusManager] PTT time-out ({_PTT_SAFETY_TIMEOUT:g} s) on {_ptt_ep} — forcing unkey")
                            try:
                                self._auto_ptt(_ptt_ep, False, force=True)
                            except Exception:
                                log_exc()
                        self._sink_ptt_hold[_ptt_ep] = 0
                        self._sink_ptt_start[_ptt_ep] = 0
                        continue
                    # Normal release after hold timer
                    if _ptt_until > 0 and _now_ptt > _ptt_until:
                        if gw._link_ptt_active.get(_ptt_ep, False):
                            try:
                                self._auto_ptt(_ptt_ep, False)
                            except Exception:
                                log_exc()
                        self._sink_ptt_hold[_ptt_ep] = 0
                        self._sink_ptt_start[_ptt_ep] = 0

            # ── Periodic TX level decay (every 4 ticks ≈ 200ms) ──────────
            # Ensures link/radio TX bars clear after playback even when
            # the routing page is not open (routing/levels is not polled).
            if _tick_num % 4 == 0:
                for _ln in list(self._link_tx_meters):
                    self._link_tx_meters[_ln] = max(0, int(self._link_tx_meters[_ln] * 0.8))
                # Decay each link endpoint's own tx_audio_level (covers all
                # kv4p endpoints + any other endpoint-hosted radio).
                for _src in (getattr(gw, 'link_endpoints', {}) or {}).values():
                    _cur = getattr(_src, 'tx_audio_level', 0)
                    if _cur:
                        _src.tx_audio_level = max(0, int(_cur * 0.8))
                if getattr(gw, 'th9800_plugin', None):
                    gw.th9800_plugin.tx_audio_level = max(
                        0, int(getattr(gw.th9800_plugin, 'tx_audio_level', 0) * 0.8))

            _tick_total = (time.monotonic() - _tick_start) * 1000

            # ── Record trace row ───────────────────────────────────────────
            self._tick_trace.append((
                _tick_start,          # 0: monotonic timestamp
                _tick_dt,             # 1: actual interval (ms), target=50.0
                _tick_total,          # 2: total processing time (ms)
                _tick_num,            # 3: tick number
                len(self._pcm_queue), # 4: PCM queue depth after deposit
                _bus_timings,         # 5: {bus_id: (tick_ms, deliver_ms, level)}
            ))

            # ── Manual GC ────────────────────────────────────────────────
            # gc.disable() only stops AUTOMATIC collection. With just a
            # gen-0 sweep, cyclic garbage promoted to gen-1/gen-2 was never
            # freed for the life of the process (the only full collect in
            # the codebase runs in transcriber.stop()) — unbounded RSS
            # growth. Escalating cadence keeps every generation bounded.
            #
            # DO NOT "optimise" this onto a background thread. CPython
            # collects with the GIL held, so a collect from any thread
            # stops every thread — measured 2026-07-27: a 41 ms gen-2
            # collect stalled an unrelated thread for 42 ms. Running it
            # here, as the LAST thing in the tick body, is what makes it
            # cheap: the pause is spent out of the ~45 ms sleep window
            # instead of landing at a random point mid-tick. Pauses are
            # recorded by _gc_callback (rg_gc_pause_ms) and an overrun past
            # the tick interval increments rg_gc_pause_overrun_total.
            if _tick_num == self._FREEZE_AT_TICK:
                # One-shot: sweep everything startup allocated — including the
                # async model loads that a freeze at loop entry misses — then
                # move the survivors into the permanent generation so no later
                # gen-2 walks them again. Measured 2026-07-27: this full collect
                # cost 135 ms ONCE (it sweeps a minute of accumulated startup
                # heap, so it is dearer than a steady-state gen-2 — do not size
                # it from those), froze 427045 objects, and dropped steady-state
                # gen-2 from ~63 ms to ~4.4 ms, i.e. inside the tick budget.
                # It increments rg_gc_pause_overrun_total by 1 at startup; that
                # single overrun is expected, not a regression. It takes
                # this tick's slot in the chain rather than adding work: a full
                # collect supersedes the gen-1 sweep that would otherwise run
                # here (_FREEZE_AT_TICK is a multiple of the 1200-tick gen-1
                # cadence). Anything allocated after this point stays
                # collectable, which is correct — it is runtime state, not
                # startup state.
                gc.collect()
                gc.freeze()
                print(f"  [BusManager] GC: froze {gc.get_freeze_count()} startup "
                      f"objects at tick {_tick_num} "
                      f"({_tick_num * self._tick_interval:.0f}s)")
            elif _tick_num % 12000 == 0:    # ~10 min: full collect
                gc.collect(2)
            elif _tick_num % 1200 == 0:     # ~60 s: gen-1
                gc.collect(1)
            elif _tick_num % 100 == 0:      # ~5 s: gen-0
                gc.collect(0)
