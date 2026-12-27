"""The /status dict, built from one part per subsystem.

get_status_dict() merges STATUS_PARTS in order. Each part is a method that
returns a dict of its own keys, so a subsystem's status lives in one place
and a part that raises costs only its own keys: the rest of /status still
answers, and the failed part is named in 'status_errors'.
"""

import time

from log_util import log_exc


class _StatusMixin:
    def get_status_dict(self):
        """Return current gateway status as a dict for the web UI."""
        out, errors = {}, []
        for name, part in self.STATUS_PARTS:
            try:
                out.update(part(self))
            except Exception:
                log_exc(key=f'status:{name}')
                errors.append(name)
        if errors:
            out['status_errors'] = errors
        return out

    # ── parts ──────────────────────────────────────────────────────────────

    def _status_general(self):
        uptime_s = time.time() - self.start_time
        d, rem = divmod(int(uptime_s), 86400)
        h, rem2 = divmod(rem, 3600)
        mi, s = divmod(rem2, 60)
        _ptt_m = str(self.config.PTT_METHOD).lower()
        charger_state = ''
        if self.relay_charger:
            charger_state = 'CHARGING' if self.relay_charger_on else 'DRAINING'
            if self._charger_manual:
                charger_state += '*'
        return {
            'uptime': f"{d}d {h:02d}:{mi:02d}:{s:02d}",
            'mumble': self.mumble and getattr(self.mumble, 'is_alive', lambda: False)(),
            'ptt_active': self.ptt_active,
            'ptt_method': {'aioc': 'AIOC', 'relay': 'Relay', 'software': 'Software'}.get(_ptt_m, _ptt_m),
            'manual_ptt': self.manual_ptt_mode,
            'vad_enabled': self.config.ENABLE_VAD,
            'vad_db': round(self.vad_envelope, 1),
            'tx_muted': self.tx_muted,
            'rx_muted': self.rx_muted,
            'sdr1_muted': self.sdr_muted,
            'sdr2_muted': self.sdr2_muted,
            'sdr1_duck': self.sdr_plugin.duck if self.sdr_plugin else False,
            'tx_talkback': self.tx_talkback,
            'remote_muted': self.remote_audio_muted,
            'announce_muted': self.announce_input_muted,
            'speaker_muted': self.speaker_muted,
            'volume': round(self.config.INPUT_VOLUME, 1),
            'charger': charger_state,
            'relay_pressing': self._relay_radio_pressing,
            'speaker_enabled': bool(self.speaker_stream),
            'relay_radio_enabled': bool(self.relay_radio),
            'relay_charger_enabled': bool(self.relay_charger),
            'ms1_state': self.mumble_server_1.state if self.mumble_server_1 else None,
            'ms2_state': self.mumble_server_2.state if self.mumble_server_2 else None,
            'notifications': list(self._notifications),
        }

    def _status_levels(self):
        an_src, cl_src = self.announce_input_source, self.remote_audio_source
        cl_level = getattr(cl_src, 'audio_level', 0) if cl_src else 0
        return {
            'radio_rx': self.th9800_plugin.audio_level if self.th9800_plugin else 0,
            'radio_tx': getattr(self.th9800_plugin, 'tx_audio_level', 0) if self.th9800_plugin else 0,
            'radio_on': self._radio_on(),
            'sdr1_level': self.sdr_plugin.tuner1_level if self.sdr_plugin else 0,
            'sdr2_level': self.sdr_plugin.tuner2_level if self.sdr_plugin else 0,
            'sdr1_ducked': self.sdr_ducked,
            'sdr2_ducked': self.sdr2_ducked,
            'sdr1_enabled': bool(self.sdr_plugin and self.sdr_plugin.tuner1_enabled),
            'sdr2_enabled': bool(self.sdr_plugin and self.sdr_plugin.tuner2_enabled),
            'cl_ducked': self.remote_audio_ducked,
            'remote_level': self.sv_audio_level if self.remote_audio_server else cl_level,
            'remote_mode': 'SV' if self.remote_audio_server else 'CL',
            'remote_enabled': bool(self.remote_audio_source or self.remote_audio_server),
            'speaker_level': self.speaker_audio_level,
            'an_level': getattr(an_src, 'audio_level', 0) if an_src else 0,
            'announce_enabled': bool(self.announce_input_source),
            'monitor_enabled': bool(self.web_monitor_source),
            'monitor_level': self.web_monitor_source.audio_level if self.web_monitor_source else 0,
        }

    def _status_allstar(self):
        """The AllStar (USRP) nodes are plugins: they live in _external_plugins."""
        out = {}
        for pid in ('usrp', 'usrp2'):
            node = self._external_plugins.get(pid)
            out[f'{pid}_enabled'] = bool(node and getattr(node, 'enabled', False))
            out[f'{pid}_level'] = getattr(node, 'audio_level', 0) if node else 0
            out[f'{pid}_tx_level'] = getattr(node, 'tx_audio_level', 0) if node else 0
            out[f'{pid}_node'] = getattr(node, 'node', '') if node else ''
        return out

    def _status_processing(self):
        proc = self.radio_processor.get_active_list()
        return {
            'processing': proc,
            'radio_proc': proc,
            'sdr_proc': self.sdr_processor.get_active_list(),
            'd75_proc': self.d75_processor.get_active_list(),
            # Empty: the KV4P endpoint plugins apply their own filters.
            'kv4p_proc': [],
        }

    def _status_cat(self):
        """TH-9800 CAT link, and the TH-9800 TX path's counters.

        The plugin's own get_status() is reachable only through
        execute({'cmd': 'status'}), which no web route or MCP tool calls, so
        the TX counters are read here, where /status carries them."""
        cat_state, cat_reliability, cat_vol = '', {}, {}
        cat = self.cat_client
        if cat:
            cat_state = 'active' if time.monotonic() - cat._last_activity < 1.0 else 'idle'
            cat_reliability = {'sent': cat._cmd_sent, 'missed': cat._cmd_no_response,
                               'last_miss': cat._last_no_response}
            cat_vol = {'left': cat._volume.get(cat.LEFT, 25), 'right': cat._volume.get(cat.RIGHT, 25)}
        elif self.config.ENABLE_CAT_CONTROL:
            cat_state = 'disconnected'

        th9800_tx = {}
        th = self.th9800_plugin
        if th is not None:
            for k in ('tx_enqueued', 'tx_drops', 'tx_written', 'tx_depth_max',
                      'tx_write_errors', 'ptt_confirmed', 'ptt_failures', 'ptt_last_error'):
                v = getattr(th, '_' + k, None)
                if v is not None:
                    th9800_tx[k] = v
            q = getattr(th, '_tx_queue', None)
            th9800_tx['tx_depth_now'] = len(q) if q is not None else 0
            th9800_tx['tx_write_ms_max'] = round(getattr(th, '_tx_write_ms_max', 0.0), 2)
            written = th9800_tx.get('tx_written') or 0
            total = getattr(th, '_tx_write_ms_total', 0.0)
            th9800_tx['tx_write_ms_avg'] = round(total / written, 3) if written else 0.0
        return {
            'cat': cat_state,
            'cat_reliability': cat_reliability,
            'cat_vol': cat_vol,
            'cat_enabled': bool(cat) or self.config.ENABLE_CAT_CONTROL,
            'th9800_tx': th9800_tx,
        }

    def _status_handhelds(self):
        """The D75 and KV4P link endpoints, in the old single-radio fields."""
        d75_name = next((n for n, src in list(self.link_endpoints.items())
                         if getattr(src, 'plugin_type', None) == 'd75'), None)
        d75 = self.link_endpoints.get(d75_name) if d75_name else None
        # d75_connected = the endpoint link is up; d75_radio_connected = it
        # also has a serial session with the radio (False when the radio is off).
        d75_radio = bool(d75_name) and bool(
            self._link_last_status.get(d75_name, {}).get('serial_connected', False))
        from kv4p_endpoints import aggregate_status
        return {
            'd75_enabled': self.config.ENABLE_D75 or bool(d75),
            'd75_connected': bool(d75),
            'd75_radio_connected': d75_radio,
            'd75_audio_connected': bool(d75),
            'd75_mode': 'link_endpoint' if d75 else 'disabled',
            'd75_level': d75.audio_level if d75 else 0,
            'd75_muted': getattr(d75, 'muted', False) if d75 else False,
            # kv4p_* reflect the first connected KV4P endpoint; every one is
            # in status['kv4p_endpoints'].
            **aggregate_status(self),
        }

    def _status_links(self):
        def info(name):
            return (self.link_server.get_endpoint_info(name) or {}) if self.link_server else {}
        endpoints = []
        for name, src in list(self.link_endpoints.items()):
            i = info(name)
            endpoints.append({
                'name': name,
                'connected': True,
                'plugin': i.get('plugin', ''),
                'via_tunnel': i.get('via_tunnel', False),
                'addr': i.get('addr', ''),
                'ping_ms': i.get('ping_ms', -1),
                'source_id': getattr(src, 'source_id', ''),
                'sink_id': getattr(src, 'sink_id', ''),
                'capabilities': i.get('capabilities', {}),
                'level': src.meter_level() if hasattr(src, 'meter_level') else src.audio_level,
                'rx_muted': src.muted,
                'tx_muted': self.link_endpoint_settings.get(name, {}).get('tx_muted', False),
                'ptt_active': self._link_ptt_active.get(name, False),
                'tx_level': self._link_tx_levels.get(name, 0),
                'endpoint_status': self._link_last_status.get(name, {}),
            })
        # Displays are listed apart: everything that walks link_endpoints
        # expects a radio with audio.
        displays = []
        for name in list(self.link_displays):
            i = info(name)
            displays.append({
                'name': name,
                'plugin': i.get('plugin', ''),
                'via_tunnel': i.get('via_tunnel', False),
                'addr': i.get('addr', ''),
                'ping_ms': i.get('ping_ms', -1),
                'endpoint_status': self._link_last_status.get(name, {}),
            })
        return {'link_enabled': bool(self.link_server), 'link_endpoints': endpoints,
                'link_displays': displays}

    def _status_playback(self):
        ps = self.playback_source
        files = {}
        if ps:
            for k, v in ps.file_status.items():
                files[k] = {'name': v.get('filename', ''), 'loaded': bool(v.get('path')),
                            'playing': v.get('playing', False)}
        return {
            'files': files,
            'playback_enabled': bool(ps),
            # The Loop button re-syncs from this after something else stops
            # the loop (Stop, a queued announcement, a restart).
            'loop_active': bool(getattr(ps, 'loop_active', False)),
            'bgm': self.bgm_source.bgm_state() if self.bgm_source else [],
            'netplayer': self.netplayer_source.state() if self.netplayer_source else None,
            'playback_slots': int(getattr(ps, 'slot_count', 9)) if ps else 0,
            'tts_enabled': bool(self.tts_engine),
            'tts_voices': self._get_tts_voices(),
            'tts_backend': self._tts_backend,
        }

    def _status_streaming(self):
        """Broadcastify. A rising 'superseded' count is late reconnect workers
        retiring; a rising 'wedged' count is connects hanging (historically DNS)."""
        so = self.stream_output
        connected = bool(so and getattr(so, 'connected', False))
        return {
            'streaming_enabled': bool(self.config.ENABLE_STREAM_OUTPUT),
            'stream_connected': connected,
            'stream_pipe_ok': connected,
            'stream_health': connected,
            'stream_restarts': getattr(so, '_reconnect_count', 0),
            'stream_reconnect_superseded': getattr(so, '_reconnect_superseded', 0),
            'stream_reconnect_wedged': getattr(so, '_reconnect_wedged', 0),
            'encoder_stats': self._get_stream_stats(),
        }

    def _status_services(self):
        sa = self.smart_announce
        countdowns = []
        if sa and hasattr(sa, 'get_countdowns'):
            for sa_id, secs, mode in sa.get_countdowns():
                if mode == 'manual':
                    countdowns.append({'id': sa_id, 'remaining': 'Manual', 'mode': 'manual'})
                else:
                    sd, sr = divmod(int(secs), 86400)
                    sh, sr2 = divmod(sr, 3600)
                    sm, ss = divmod(sr2, 60)
                    countdowns.append({'id': sa_id, 'remaining': f"{sd}d {sh:02d}:{sm:02d}:{ss:02d}",
                                       'mode': 'auto'})
        ddns_status, ddns_stats = '', {}
        if self.ddns_updater:
            ddns_status = self.ddns_updater.get_status() or '...'
            # Counters: a stalled DDNS shows which one stopped moving (a
            # suppressed update and a 'nochg' both print nothing).
            if hasattr(self.ddns_updater, 'get_stats'):
                try:
                    ddns_stats = self.ddns_updater.get_stats()
                except Exception:
                    log_exc()
        ae = self.automation_engine
        return {
            'smart_countdowns': countdowns,
            'smart_activity': sa.get_activity() if sa and hasattr(sa, 'get_activity') else {},
            'smart_announce_enabled': bool(sa),
            'ddns': ddns_status,
            'ddns_stats': ddns_stats,
            'tunnel_url': self.cloudflare_tunnel.get_url() if self.cloudflare_tunnel else '',
            'tunnel_short_links': self._tunnel_short_links(),
            'gps_enabled': bool(self.gps_manager),
            'repeater_db_enabled': bool(self.repeater_manager),
            'adsb_enabled': self.config.ENABLE_ADSB,
            'automation_enabled': bool(ae),
            'automation_task': ae._current_task if ae else None,
            'automation_recording': ae.recorder.is_recording() if ae else False,
        }

    def _status_startup(self):
        """Start-up steps that raised (see gateway_setup.run_steps)."""
        return {'startup_failed': [s['name'] for s in self._startup_steps if not s['ok']]}

    STATUS_PARTS = (
        ('general', _status_general),
        ('levels', _status_levels),
        ('allstar', _status_allstar),
        ('processing', _status_processing),
        ('cat', _status_cat),
        ('handhelds', _status_handhelds),
        ('links', _status_links),
        ('playback', _status_playback),
        ('streaming', _status_streaming),
        ('services', _status_services),
        ('startup', _status_startup),
    )
