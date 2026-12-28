"""Extracted from gateway_core.py during Phase 1.A.

Methods kept class-bound; the original code freely reads/writes self.*
attributes that are initialised in RadioGateway.__init__, so composing
back via inheritance keeps the runtime semantics identical without
threading attribute references through arguments.
"""

import collections
import time

from audio_trace import TraceRow



class _TransmitMixin:
    def _get_cross_clock_drift_ms(self):
        """Measure drift between main loop and BusManager clocks.

        Compares wall-clock timestamps of the most recent tick from each.
        Positive = BM ticked after main (BM lagging).
        """
        if not self.bus_manager:
            return 0.0
        bm_tick, bm_mono = self.bus_manager._bm_tick_mono
        if bm_tick == 0 or bm_mono == 0.0:
            return 0.0
        # Both clocks target 50ms ticks. Compare when they last ticked.
        main_mono = time.monotonic()  # we're inside the main tick right now
        return (main_mono - bm_mono) * 1000  # ms since BM last ticked

    def audio_transmit_loop(self):
        """Continuously capture audio from sources and send to Mumble via mixer"""
        # Normal priority on purpose. All mixing, source reads and sink
        # delivery moved to the BusManager tick thread, which runs SCHED_RR
        # itself. What is left here (queued PTT, MP3 stream handoff, trace)
        # can wait a few ms, and at equal realtime priority this loop could
        # delay the tick doing the real audio work.
        if self.config.VERBOSE_LOGGING:
            print("✓ Audio transmit thread started (with mixer)")

        # ── GC: BusManager's tick thread owns collection ──
        # gc.disable() is process-wide. It is NOT called here: BusManager
        # disables it while its tick loop runs and re-enables it when the loop
        # ends. Disabling it here too meant that with no busses configured
        # (tick loop never started) nothing ever collected.
        import gc as _gc
        # Bounded — the callback fires on every manual collect (~every 5s
        # forever); a plain list grew without limit.
        self._gc_events_main = collections.deque(maxlen=200)
        def _gc_cb(phase, info):
            if phase == 'start':
                _gc_cb._t0 = time.monotonic()
            elif phase == 'stop' and hasattr(_gc_cb, '_t0'):
                dur_ms = (time.monotonic() - _gc_cb._t0) * 1000
                self._gc_events_main.append((time.monotonic(), info.get('generation', -1), dur_ms))
        _gc.callbacks.append(_gc_cb)
        print("  Audio thread: GC owned by BusManager tick loop")

        consecutive_errors = 0
        max_consecutive_errors = 10

        # 50ms self-clock: the main loop runs at this cadence regardless of
        # whether sources return data.  Sources are non-blocking; this tick
        # replaces the old pacing that was inside AIOCRadioSource.get_audio().
        _TICK = self.config.AUDIO_CHUNK_SIZE / self.config.AUDIO_RATE  # 0.05s
        _next_tick = time.monotonic()
        _prev_tick_time = time.monotonic()
        _trace = self._audio_trace  # local ref for speed
        _out_last_sample = 0  # output-side discontinuity tracking
        _out_disc = 0.0       # output-side sample jump at chunk boundary

        while self.running:
            self._tx_loop_tick += 1
            # ── 50ms self-clock ──────────────────────────────────────────────
            _now = time.monotonic()
            _slept = 0.0
            if _next_tick > _now:
                _slept = _next_tick - _now
                time.sleep(_slept)
            elif _now - _next_tick > _TICK:
                _next_tick = _now  # snap forward after stall
            _next_tick += _TICK
            _tick_start = time.monotonic()
            _tick_dt = (_tick_start - _prev_tick_time) * 1000  # ms since last tick
            _prev_tick_time = _tick_start

            # Trace defaults — overwritten inside the try body as we progress
            _tr_outcome = '?'
            _tr_mumble_ms = 0.0
            _tr_spk_ok = False
            _tr_spk_qd = -1
            _tr_data_rms = 0.0
            _tr_mixer_got = False
            _tr_mixer_ms = 0.0
            _tr_mixer_state = {}
            _tr_sdr_q = -1
            _tr_sdr_sb = -1
            _tr_sdr2_q = -1
            _tr_sdr2_sb = -1
            _tr_aioc_q = -1
            _tr_aioc_sb = -1
            _tr_sdr_prebuf = False
            _tr_sdr2_prebuf = False
            _out_disc = 0.0  # reset per tick
            _tr_rebro = ''  # 22: retired (legacy SDR rebroadcast) — slot kept
                            # so the trace CSV column indices stay stable
            _tr_sv_ms = 0.0   # RemoteAudioServer send_audio cumulative time (ms)
            _tr_sv_sent = 0   # number of send_audio calls this tick
            active_sources = []

            try:
                # ── Apply pending PTT state change ───────────────────────────────
                # The keyboard thread queues PTT changes here instead of calling
                # set_ptt_state() directly.  Applying it now (between audio reads)
                # keeps the HID write off the USB bus while input_stream.read() is
                # blocking, eliminating the USB contention that causes an audio click.
                pending_ptt = self._pending_ptt_state
                if pending_ptt is not None:
                    self._pending_ptt_state = None
                    self.set_ptt_state(pending_ptt)
                    self._ptt_change_time = time.monotonic()  # Tell get_audio to fade in next chunk

                # AIOC stream health now handled by TH9800Plugin.check_watchdog()

                # Safety: clear announcement delay if its timer has expired.
                # This handles the case where stop_playback() is called during
                # the delay window — the PTT branch (which normally clears the
                # flag) never runs when ptt_required is False, so without this
                # check the flag stays True and the next announcement skips its
                # first chunk on load.
                if self.announcement_delay_active and time.time() >= self._announcement_ptt_delay_until:
                    self.announcement_delay_active = False

                # ── All bus ticks + sink delivery handled by BusManager ──
                # Main loop drains queues for SDR rebroadcast TX and WebSocket push.
                data = None  # no longer produced here; kept for trace compat
                if not self.bus_manager:
                    self.audio_capture_active = False
                    continue

                # Drain PCM/MP3 for WebSocket push
                _bm_pcm = self.bus_manager.drain_pcm()
                _bm_mp3 = self.bus_manager.drain_mp3()
                self._last_pcm_drain_n = getattr(self.bus_manager, '_last_pcm_drain_n', 0)

                # Read listen bus state for trace
                _lbid = getattr(self.bus_manager, '_listen_bus_id', None)
                if _lbid:
                    _tr_mixer_got = self.bus_manager._bus_levels.get(_lbid, 0) > 0
                    _tr_mixer_state = self._last_mixer_trace_state
                # Populate trace source breakdown from active busses (non-zero level).
                # Under v2.0 bus routing the legacy per-source mixer list is empty,
                # so without this the trace shows SOURCE BREAKDOWN: (none) 100%.
                _bm_levels = getattr(self.bus_manager, '_bus_levels', None)
                if _bm_levels:
                    active_sources = [bid for bid, lvl in _bm_levels.items() if lvl > 0]

                # Legacy SDR rebroadcast (SDR-only mix -> AIOC TX, keyed from
                # this loop) was retired 2026-07-27. It had been transmitting a
                # dead carrier since f9c3dfe (2026-03-30) moved AIOC TX audio
                # into TH9800Plugin, leaving gw.output_stream permanently None.
                # The supported equivalent is routing: wire the SDR source to a
                # solo bus with the radio's *_tx sink, which does PTT + TX audio
                # properly through SoloBus. See docs/mixer-v2-design.md.

                # WebSocket PCM push — now done directly from bus tick thread
                # Main loop drain kept for level metering only, no WS push
                if _bm_pcm is not None:
                    if self._stream_trace and self._stream_trace.active:
                        self._stream_trace.record('pcm_ws', 'drain_only', _bm_pcm,
                                                  self._last_pcm_drain_n)

                # MP3 stream push
                if _bm_mp3 is not None:
                    if self.web_config_server and self.web_config_server._stream_subscribers:
                        self.web_config_server.push_audio(_bm_mp3)

                consecutive_errors = 0
                _tr_outcome = 'bus_ok'

            except Exception as e:
                consecutive_errors += 1
                self.audio_capture_active = False
                _tr_outcome = 'exception'

                error_type = type(e).__name__
                error_msg = str(e)

                # Always log first occurrence of each error burst
                if consecutive_errors <= 2:
                    print(f"  [MainLoop] Exception #{consecutive_errors}: {error_type}: {error_msg}")
                    if consecutive_errors == 1:
                        import traceback; traceback.print_exc()

                self.last_stream_error = f"{error_type}: {error_msg}"

                if consecutive_errors >= max_consecutive_errors:
                    # Stream lifecycle is managed by TH9800Plugin reader thread.
                    consecutive_errors = 0
                # else: self-clock at top of loop handles pacing
            finally:
                # ── Trace record (toggled by 'i' key) ──
                if self._trace_recording:
                    # Snapshot enhanced instrumentation from sources
                    _sdr1_disc = 0.0
                    _sdr1_sb_after = -1
                    _sdr1_cb_ovf = 0
                    _sdr1_cb_drop = 0
                    _aioc_disc = 0.0
                    _aioc_sb_after = -1
                    _aioc_cb_ovf = 0
                    _aioc_cb_drop = 0
                    # KV4P trace counters used to be filled by the in-core
                    # plugin's per-tick instrumentation. The endpoint plugin
                    # no longer reports these to the gateway, so the columns
                    # stay zero — keep the slot to preserve the CSV layout.
                    _kv4p_snap = {}

                    _trace.append(TraceRow(
                        t=_tick_start - self._audio_trace_t0,
                        dt=_tick_dt,
                        sdr_q=_tr_sdr_q,
                        sdr_sb=_tr_sdr_sb,
                        aioc_q=_tr_aioc_q,
                        aioc_sb=_tr_aioc_sb,
                        mixer_got=_tr_mixer_got,
                        mixer_sources=','.join(active_sources) if active_sources else '',
                        mixer_ms=_tr_mixer_ms,
                        sdr_blocked_ms=0.0,
                        aioc_blocked_ms=0.0,
                        outcome=_tr_outcome,
                        mumble_ms=_tr_mumble_ms,
                        spk_ok=_tr_spk_ok,
                        spk_qd=_tr_spk_qd,
                        data_rms=_tr_data_rms,
                        data_len=len(data) if data else 0,
                        mixer_state=_tr_mixer_state,
                        sdr2_q=_tr_sdr2_q,
                        sdr2_sb=_tr_sdr2_sb,
                        sdr_prebuf=_tr_sdr_prebuf,
                        sdr2_prebuf=_tr_sdr2_prebuf,
                        rebro=_tr_rebro,
                        sv_ms=_tr_sv_ms,
                        sv_sent=_tr_sv_sent,
                        sdr1_disc=_sdr1_disc,
                        sdr1_sb_after=_sdr1_sb_after,
                        sdr1_cb_ovf=_sdr1_cb_ovf,
                        sdr1_cb_drop=_sdr1_cb_drop,
                        aioc_disc=_aioc_disc,
                        aioc_sb_after=_aioc_sb_after,
                        aioc_cb_ovf=_aioc_cb_ovf,
                        aioc_cb_drop=_aioc_cb_drop,
                        out_disc=_out_disc,
                        kv4p_rx_frames=_kv4p_snap.get('rx_frames', 0),
                        kv4p_rx_bytes=_kv4p_snap.get('rx_bytes', 0),
                        kv4p_queue_drops=_kv4p_snap.get('queue_drops', 0),
                        kv4p_sub_buf_before=_kv4p_snap.get('sub_buf_before', 0),
                        kv4p_sub_buf_after=_kv4p_snap.get('sub_buf_after', 0),
                        kv4p_returned_data=_kv4p_snap.get('returned_data', False),
                        kv4p_pcm_rms=_kv4p_snap.get('pcm_rms', 0.0),
                        kv4p_queue_len=_kv4p_snap.get('queue_len', 0),
                        kv4p_decode_errors=_kv4p_snap.get('decode_errors', 0),
                        kv4p_tx_frames=_kv4p_snap.get('tx_frames', 0),
                        kv4p_tx_dropped=_kv4p_snap.get('tx_dropped', 0),
                        kv4p_tx_input_rms=_kv4p_snap.get('tx_input_rms', 0.0),
                        kv4p_tx_errors=_kv4p_snap.get('tx_errors', 0),
                        kv4p_tx_ann_silenced=self.announcement_delay_active and not ( (str(self.config.TX_RADIO).lower() == 'kv4p' or str(self.config.TX_RADIO).lower().startswith('kv4p-')) and bool(__import__('kv4p_endpoints').first_endpoint(self))),
                        sdr2_disc=0.0,
                        sdr2_sb_after=-1,
                        spk_drops=self._spk_drop_count,
                        pcm_drain_n=self._last_pcm_drain_n,
                        clock_drift_ms=self._get_cross_clock_drift_ms(),
                        gc_events=len(self._gc_events_main),
                    ))
                # Reset per-tick counters
                self._spk_drop_count = 0
                self._last_pcm_drain_n = 0
                # No collect here. This loop used to run its own gen-0 sweep
                # every ~5 s, duplicating BusManager's — and since CPython
                # collects with the GIL held, that was a second stop-the-world
                # pause hitting the bus tick for no extra benefit. BusManager
                # owns the gen-0/1/2 cadence; the callback above still records
                # those pauses for the trace.

