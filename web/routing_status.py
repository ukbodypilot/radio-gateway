"""The routing page's source and sink list, mixed into WebConfigServer."""



class _RoutingStatusMixin:
    def _get_routing_status(self):
        """Return current routing state for the web UI."""
        gw = self.gateway

        # Build source list from available plugins/sources
        sources = []
        def _src_info(obj):
            """Get muted and gain from a source/plugin object."""
            return {
                'muted': getattr(obj, 'muted', False),
                'gain': int(getattr(obj, 'audio_boost', 1.0) * 100),
            }

        def _tx_sink_info(obj):
            """TX sinks share the plugin object with their RX source but have
            independent mute/gain (tx_muted, tx_audio_boost)."""
            return {
                'muted': getattr(obj, 'tx_muted', False),
                'gain': int(getattr(obj, 'tx_audio_boost', 1.0) * 100),
            }

        if gw:
            if gw.sdr_plugin:
                _sdr = gw.sdr_plugin
                if getattr(_sdr, '_tuner1', None):
                    sources.append({**{'id': 'sdr1', 'name': 'SDR1 [RX]', 'enabled': True,
                                    'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(_sdr._tuner1)})
                if getattr(_sdr, '_tuner2', None):
                    sources.append({**{'id': 'sdr2', 'name': 'SDR2 [RX]', 'enabled': True,
                                    'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(_sdr._tuner2)})
                if not getattr(_sdr, '_tuner1', None) and not getattr(_sdr, '_tuner2', None):
                    # Fallback: plugin has no captures yet
                    sources.append({**{'id': 'sdr', 'name': 'SDR [RX]', 'enabled': True,
                                    'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(_sdr)})
            # kv4p endpoints register themselves via the link-endpoints loop
            # below as 'kv4p_vhf' / 'kv4p_uhf' — no legacy bare-'kv4p' source
            # any more (would re-inject a phantom node into the routing UI).
            if gw.th9800_plugin:
                sources.append({**{'id': 'aioc', 'name': 'TH-9800 [RX]', 'enabled': True,
                                'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(gw.th9800_plugin)})
            if gw.playback_source:
                sources.append({**{'id': 'playback', 'name': 'System Sounds', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True}, **_src_info(gw.playback_source)})
            if gw.bgm_source:
                sources.append({**{'id': 'bgm', 'name': 'BGM', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True}, **_src_info(gw.bgm_source)})
            if gw.announcer_source:
                sources.append({**{'id': 'announcer', 'name': 'Announcer', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True}, **_src_info(gw.announcer_source)})
            if gw.netplayer_source:
                sources.append({**{'id': 'netplayer', 'name': 'Net Player', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True}, **_src_info(gw.netplayer_source)})
            if gw.loop_playback_source:
                sources.append({**{'id': 'loop_playback', 'name': 'Loop Playback', 'enabled': True,
                                'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(gw.loop_playback_source)})
            if gw.web_mic_source:
                sources.append({**{'id': 'webmic', 'name': 'Web Mic', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True}, **_src_info(gw.web_mic_source)})
            if gw.announce_input_source:
                sources.append({**{'id': 'announce', 'name': 'Remote Audio [PTT]', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True,
                                'port': getattr(gw.announce_input_source, '_port', None) or int(gw.config.ANNOUNCE_INPUT_PORT)},
                                **_src_info(gw.announce_input_source)})
            if gw.web_monitor_source:
                sources.append({**{'id': 'monitor', 'name': 'Room Monitor', 'enabled': True,
                                'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(gw.web_monitor_source)})
            if gw.mumble:
                sources.append({'id': 'mumble_rx', 'name': 'Mumble [RX]', 'enabled': True,
                                'can_rx': False, 'can_tx': True, 'can_ptt': True,
                                'muted': False, 'gain': 100})
            if gw.remote_audio_source:
                sources.append({**{'id': 'remote_audio', 'name': 'Remote Audio [RX]', 'enabled': True,
                                'can_rx': True, 'can_tx': False, 'can_ptt': False,
                                'port': getattr(gw.remote_audio_source, 'port', None) or int(gw.config.REMOTE_AUDIO_PORT)},
                                **_src_info(gw.remote_audio_source)})
            # Link endpoints — all dynamic, using pre-computed source_id
            for _ep_name, _ep_src in list(gw.link_endpoints.items()):
                _ep_id = getattr(_ep_src, 'source_id', None)
                if not _ep_id:
                    continue
                _ep_label = _ep_name.replace('-', ' ').replace('_', ' ').title()
                sources.append({**{'id': _ep_id, 'name': f'{_ep_label} [RX]', 'enabled': True,
                                'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(_ep_src)})
            # External plugins (auto-discovered from plugins/) — RX source node
            # for anything declaring the audio_rx capability.
            for _pid, _plg in gw._external_plugins.items():
                _caps = getattr(_plg, 'CAPABILITIES', None) or set()
                if 'audio_rx' in _caps:
                    _label = getattr(_plg, 'PLUGIN_NAME', _pid)
                    sources.append({**{'id': _pid, 'name': f'{_label} [RX]', 'enabled': True,
                                    'can_rx': True, 'can_tx': False, 'can_ptt': False}, **_src_info(_plg)})

        # Build sink list (passive consumers + TX-capable radios)
        sinks = []
        sinks.append({'id': 'mumble', 'name': 'Mumble [TX]', 'type': 'VoIP',
                      'enabled': bool(gw and gw.mumble)})
        # Broadcastify exposes EITHER one mono node or an L/R pair, never both.
        # Making the channel mode an explicit config choice rather than
        # inferring it from which nodes happen to be wired means the invalid
        # combinations (mono AND left, or a "both" node fighting L/R) simply
        # cannot be represented in the graph, so there is nothing to validate
        # and nothing for the user to get wrong.
        _bcfy_on = bool(gw and gw.stream_output)
        if bool(gw.config.STREAM_DUAL_CHANNEL) if gw else False:
            sinks.append({'id': 'broadcastify_l', 'name': 'Broadcastify [L]',
                          'type': 'Stream', 'enabled': _bcfy_on})
            sinks.append({'id': 'broadcastify_r', 'name': 'Broadcastify [R]',
                          'type': 'Stream', 'enabled': _bcfy_on})
        else:
            sinks.append({'id': 'broadcastify', 'name': 'Broadcastify',
                          'type': 'Stream', 'enabled': _bcfy_on})
        _spk_mode = str(gw.config.SPEAKER_MODE).lower() if gw else 'virtual'
        sinks.append({'id': 'speaker', 'name': 'Speaker', 'type': 'Local',
                      'enabled': True, 'speaker_mode': _spk_mode})
        # 'recording' sink removed — it was a v1 stub that never got a
        # v2.0 implementation. The Loop Recorder's per-bus "R" button is
        # the real recording mechanism now. Stale nodes in existing
        # routing_config.json are stripped by bus_manager on load.
        if gw and gw.transcriber:
            sinks.append({'id': 'transcription', 'name': 'Transcription', 'type': 'AI',
                          'enabled': True})
        # (The 'nul' sink was retired 2026-11-14: a bus with no sink already
        # runs, and the routing page shows it as monitor/record only.)
        if gw and gw.remote_audio_server:
            sinks.append({'id': 'remote_audio_tx', 'name': 'Remote Audio [TX]', 'type': 'Network',
                          'enabled': bool(gw.remote_audio_server.connected)})
        # TX-capable radios as destinations
        if gw:
            # kv4p TX sinks come from the link-endpoints loop below as
            # 'kv4p_vhf_tx' / 'kv4p_uhf_tx'. Bare 'kv4p_tx' is gone.
            if gw.th9800_plugin:
                sinks.append({**{'id': 'aioc_tx', 'name': 'TH-9800 [TX]', 'type': 'Radio TX', 'enabled': True}, **_tx_sink_info(gw.th9800_plugin)})
            # Link endpoint TX sinks — all dynamic, using pre-computed sink_id
            for _ep_name, _ep_src in list(gw.link_endpoints.items()):
                _sink_id = getattr(_ep_src, 'sink_id', None)
                if not _sink_id:
                    continue
                _ep_label = _ep_name.replace('-', ' ').replace('_', ' ').title()
                _caps = getattr(_ep_src, '_endpoint_caps', {})
                if _caps.get('ptt') or _caps.get('audio_tx', True):
                    sinks.append({**{'id': _sink_id, 'name': f'{_ep_label} [TX]', 'type': 'Radio TX',
                                  'enabled': True}, **_tx_sink_info(_ep_src)})
            # External plugins (auto-discovered) — TX sink node for anything
            # declaring the audio_tx capability ('<pid>_tx', resolved by
            # bus_manager._get_radio_plugin).
            for _pid, _plg in gw._external_plugins.items():
                _caps = getattr(_plg, 'CAPABILITIES', None) or set()
                if 'audio_tx' in _caps:
                    _label = getattr(_plg, 'PLUGIN_NAME', _pid)
                    sinks.append({**{'id': f'{_pid}_tx', 'name': f'{_label} [TX]',
                                  'type': 'Radio TX', 'enabled': True}, **_tx_sink_info(_plg)})

        # Load bus config
        busses, connections, saved_layout = self._load_routing_config()

        return {
            'sources': sources,
            'layout': saved_layout,
            'busses': busses,
            'sinks': sinks,
            'connections': connections,
        }
