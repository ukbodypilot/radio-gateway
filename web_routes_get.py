"""GET route handlers extracted from web_server.py."""

from log_util import log_exc
import json as json_mod
import os
import time


def handle_status(handler, parent):
    """GET /status"""
    # JSON status endpoint for live dashboard
    data = parent.gateway.get_status_dict() if parent.gateway else {}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_metrics(handler, parent):
    """GET /metrics — Prometheus exposition.

    LAN/Tailnet only — never expose via Cloudflare. Auth-style gating
    relies on the same client_address allowlist used by other diag
    routes; if that's missing, fall back to RFC1918 + Tailnet check.
    """
    addr = handler.client_address[0] if handler.client_address else ''
    allowed = (
        addr.startswith('127.') or
        addr.startswith('192.168.') or
        addr.startswith('10.') or
        addr.startswith('100.')  # Tailscale CGNAT range
    )
    if not allowed:
        handler.send_response(403)
        handler.end_headers()
        return
    try:
        import metrics as _metrics
        body, ct = _metrics.render()
        handler.send_response(200)
        handler.send_header('Content-Type', ct)
        handler.send_header('Cache-Control', 'no-cache')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass
    except Exception as e:
        try:
            handler.send_response(500)
            handler.end_headers()
            handler.wfile.write(f'metrics error: {e}'.encode())
        except Exception:
            log_exc()


def handle_sourcestats(handler, parent):
    """GET /sourcestats — per-source get_audio() timing (v3.5-E.1)."""
    bm = getattr(parent.gateway, 'bus_manager', None) if parent.gateway else None
    data = bm.get_source_stats() if bm else {}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_sinkstats(handler, parent):
    """GET /sinkstats — per-sink off-tick drain queue stats.

    Surface for v3.5-A's per-sink drain threads. Useful when audio
    drops or stalls on a converted sink (broadcastify, mumble,
    automation_recorder, echolink_legacy) — the bus tick won't show
    it because the call now runs on a peer thread.
    """
    bm = getattr(parent.gateway, 'bus_manager', None) if parent.gateway else None
    data = bm.get_sink_stats() if bm else {}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_theme(handler, parent):
    """GET /theme"""
    # Theme config JSON — used by static HTML pages
    t = parent._get_theme()
    gw_name = str(getattr(parent.config, 'GATEWAY_NAME', '') or '').strip()
    theme = str(parent.config.WEB_THEME).lower().strip()
    data = {**t, 'gateway_name': gw_name, 'theme': theme if theme in parent.THEMES else 'grey'}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'max-age=60')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_pages(handler, parent):
    """GET /pages/*"""
    # Serve static HTML files from web_pages/ directory (and subdirs like fonts/)
    import os as _os
    _page_name = handler.path[7:]  # strip '/pages/'
    if '..' in _page_name:
        handler.send_response(403)
        handler.end_headers()
        return
    _page_dir = _os.path.realpath(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'web_pages'))
    _page_path = _os.path.realpath(_os.path.join(_page_dir, _page_name))
    if not _page_path.startswith(_page_dir + _os.sep):
        handler.send_response(403)
        handler.end_headers()
        return
    if _os.path.isfile(_page_path):
        _ct = 'text/html; charset=utf-8'
        if _page_name.endswith('.css'):
            _ct = 'text/css'
        elif _page_name.endswith('.js'):
            _ct = 'application/javascript'
        elif _page_name.endswith('.woff2'):
            _ct = 'font/woff2'
        elif _page_name.endswith('.png'):
            _ct = 'image/png'
        elif _page_name.endswith('.webmanifest'):
            _ct = 'application/manifest+json'
        try:
            with open(_page_path, 'rb') as _f:
                _body = _f.read()
            handler.send_response(200)
            handler.send_header('Content-Type', _ct)
            handler.send_header('Content-Length', str(len(_body)))
            handler.end_headers()
            handler.wfile.write(_body)
        except BrokenPipeError:
            pass
    else:
        handler.send_response(404)
        handler.end_headers()


def handle_sysinfo(handler, parent):
    """GET /sysinfo"""
    # System status JSON endpoint
    data = parent._get_sysinfo()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_catstatus(handler, parent):
    """GET /catstatus"""
    # JSON radio CAT state endpoint
    data = {'connected': False, 'cat_enabled': False}
    if parent.gateway:
        data['cat_enabled'] = getattr(parent.gateway.config, 'ENABLE_CAT_CONTROL', False)
        if parent.gateway.cat_client:
            data = parent.gateway.cat_client.get_radio_state()
            data['cat_enabled'] = True
        if getattr(parent.gateway, 'th9800_plugin', None):
            data['ptt'] = parent.gateway.th9800_plugin.ptt_view()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_monitor_apk(handler, parent):
    """GET /monitor-apk"""
    import os
    apk_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools', 'room-monitor.apk')
    if os.path.exists(apk_path):
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/vnd.android.package-archive')
        handler.send_header('Content-Disposition', 'attachment; filename="room-monitor.apk"')
        handler.send_header('Content-Length', str(os.path.getsize(apk_path)))
        handler.end_headers()
        with open(apk_path, 'rb') as f:
            handler.wfile.write(f.read())
    else:
        handler.send_response(404)
        handler.end_headers()
        handler.wfile.write(b'APK not built yet')


def _tx_channels(handler):
    """The ?ch=bus|freq,bus|freq filter shared by the TX Log endpoints (None = all)."""
    import urllib.parse as _up
    from transcription_log import TranscriptionLog
    params = _up.parse_qs(_up.urlparse(handler.path).query, keep_blank_values=True)
    return TranscriptionLog.parse_channels(params.get('ch', [''])[0])


def handle_transcription_channels(handler, parent):
    """GET /transcription/channels?days=30 — channels (bus + freq) in the log, busiest first."""
    import urllib.parse as _up
    days = 30
    try:
        days = max(1, min(366, int(_up.parse_qs(_up.urlparse(handler.path).query).get('days', ['30'])[0])))
    except ValueError:
        pass
    tl = getattr(parent.gateway, 'transcription_log', None) if parent.gateway else None
    chans = tl.get_channels(days) if tl else []
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps({'channels': chans}).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_transcription_log(handler, parent):
    """GET /transcription/log?limit=100&offset=0[&ch=bus|freq,...]"""
    limit, offset = 100, 0
    try:
        qs = handler.path.split('?', 1)[1] if '?' in handler.path else ''
        for part in qs.split('&'):
            if part.startswith('limit='):
                limit = max(1, min(500, int(part[6:])))
            elif part.startswith('offset='):
                offset = max(0, int(part[7:]))
    except Exception:
        log_exc()
    rows = []
    tl = getattr(parent.gateway, 'transcription_log', None) if parent.gateway else None
    if tl:
        rows = tl.get_recent(limit=limit, offset=offset, channels=_tx_channels(handler))
        from web_routes_speakers import annotate_tx_rows
        rows = annotate_tx_rows(parent.gateway, rows)
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps({'rows': rows}).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_transcription_stats(handler, parent):
    """GET /transcription/stats?days=30 — hourly counts for the TX Log charts."""
    days = 30
    try:
        qs = handler.path.split('?', 1)[1] if '?' in handler.path else ''
        for part in qs.split('&'):
            if part.startswith('days='):
                days = max(1, min(366, int(part[5:])))
    except Exception:
        log_exc()
    tl = getattr(parent.gateway, 'transcription_log', None) if parent.gateway else None
    data = tl.get_hourly_stats(days, channels=_tx_channels(handler)) if tl else {'newest': 0, 'total': 0, 'bucket': 3600, 'buckets': []}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_loopaudio(handler, parent):
    """GET /loopaudio?bus=<id>&ts=<epoch>

    Resolves (bus, ts) to a segment file via LoopRecorder.find_segment and
    streams the MP3 with HTTP Range support so <audio> can seek. The seek
    offset is also returned in the X-Loop-Offset header (seconds, float).
    Responds 404 (JSON) when no segment exists — typical when the recording
    rotated out of retention or the bus has loop disabled.
    """
    import urllib.parse as _up
    qs = _up.urlparse(handler.path).query
    params = _up.parse_qs(qs)
    bus = params.get('bus', [''])[0]
    try:
        ts = float(params.get('ts', ['0'])[0])
    except ValueError:
        ts = 0.0

    lr = getattr(parent.gateway, 'loop_recorder', None) if parent.gateway else None
    seg = lr.find_segment(bus, ts) if (lr and bus and ts > 0) else None
    if not seg:
        try:
            handler.send_response(404)
            handler.send_header('Content-Type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json_mod.dumps(
                {'error': 'no recording', 'bus': bus, 'ts': ts}).encode('utf-8'))
        except BrokenPipeError:
            pass
        return

    path = seg['path']
    try:
        size = os.path.getsize(path)
    except OSError:
        try:
            handler.send_response(404); handler.end_headers()
        except BrokenPipeError:
            pass
        return

    # Parse Range header. Only the simple `bytes=N-M`, `bytes=N-`, `bytes=-M`
    # forms — multi-range isn't worth supporting for plain audio playback.
    rng = handler.headers.get('Range', '')
    start, end = 0, size - 1
    is_range = False
    if rng.startswith('bytes='):
        try:
            spec = rng[6:].split(',', 1)[0].strip()
            a, b = spec.split('-', 1)
            if a == '' and b:
                # suffix range: last N bytes
                n = int(b)
                start = max(0, size - n)
                end = size - 1
            else:
                start = int(a) if a else 0
                end = int(b) if b else size - 1
            if start < 0 or end >= size or start > end:
                raise ValueError('out of range')
            is_range = True
        except (ValueError, IndexError):
            try:
                handler.send_response(416)
                handler.send_header('Content-Range', f'bytes */{size}')
                handler.end_headers()
            except BrokenPipeError:
                pass
            return

    length = end - start + 1
    try:
        handler.send_response(206 if is_range else 200)
        handler.send_header('Content-Type', 'audio/mpeg')
        handler.send_header('Accept-Ranges', 'bytes')
        handler.send_header('Content-Length', str(length))
        if is_range:
            handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        handler.send_header('X-Loop-Offset', f'{seg["offset_s"]:.3f}')
        handler.send_header('X-Loop-Start-Epoch', f'{seg["start_epoch"]:.3f}')
        handler.send_header('X-Loop-Duration', f'{seg["duration"]:.1f}')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass


def handle_transcript_search(handler, parent):
    """GET /transcript_search?q=<fts-expr>&limit=200"""
    import urllib.parse as _up
    qs = _up.urlparse(handler.path).query
    params = _up.parse_qs(qs)
    query = params.get('q', [''])[0]
    try:
        limit = max(1, min(500, int(params.get('limit', ['200'])[0])))
    except ValueError:
        limit = 200
    tl = getattr(parent.gateway, 'transcription_log', None) if parent.gateway else None
    out = tl.search_keyword(query, limit=limit, channels=_tx_channels(handler)) if tl else {
        'results': [], 'error': 'log unavailable'}
    if out.get('results'):
        from web_routes_speakers import annotate_tx_rows
        out['results'] = annotate_tx_rows(parent.gateway, out['results'])
    # Enrich each hit with loop-recorder availability so the front-end can
    # grey/enable the play button without a separate HEAD probe per row.
    lr = getattr(parent.gateway, 'loop_recorder', None) if parent.gateway else None
    if lr:
        for row in out.get('results') or []:
            seg = lr.find_segment(row.get('bus', ''), row.get('ts', 0))
            if seg:
                row['loop_available'] = True
                row['loop_offset'] = seg['offset_s']
                row['loop_start_epoch'] = seg['start_epoch']
            else:
                row['loop_available'] = False
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(out).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_transcriptions(handler, parent):
    """GET /transcriptions"""
    # Return recent transcriptions as JSON
    since = 0
    try:
        qs = handler.path.split('?', 1)[1] if '?' in handler.path else ''
        for part in qs.split('&'):
            if part.startswith('since='):
                since = float(part[6:])
    except Exception:
        log_exc()
    data = {'results': [], 'status': {}}
    if parent.gateway and parent.gateway.transcriber:
        data['results'] = parent.gateway.transcriber.get_results(since=since)
        data['status'] = parent.gateway.transcriber.get_status()
        _sid = getattr(parent.gateway, 'speaker_id', None)
        if _sid is not None:
            # Copies: the chip is recomputed per request (labels change), so it
            # must never be written into the transcriber's stored results.
            data['results'] = _sid.chips_for([dict(r) for r in data['results']])
            data['speaker_id'] = _sid.get_status()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_d75status(handler, parent):
    """GET /d75status"""
    # D75 CAT state endpoint — reads from link endpoint or legacy plugin
    data = {'connected': False, 'd75_enabled': False, 'tcp_connected': False,
            'serial_connected': False, 'btstart_in_progress': False,
            'service_running': False, 'status_detail': ''}
    if parent.gateway:
        gw = parent.gateway
        data['d75_enabled'] = getattr(gw.config, 'ENABLE_D75', False)
        data['d75_mode'] = 'disabled'

        # Check for D75 link endpoint first
        _link = getattr(gw, 'link_server', None)
        _d75_ep = None
        if _link:
            for ep_name, ep_src in gw.link_endpoints.items():
                if getattr(ep_src, 'plugin_type', None) == 'd75':
                    _d75_ep = ep_name
                    break

        if _d75_ep:
            # D75 is a link endpoint
            data['d75_enabled'] = True
            data['connected'] = True
            data['tcp_connected'] = True
            # The link being up says nothing about the radio. The endpoint
            # only reports serial_connected/transmitting while it has a serial
            # session with the D75, so default both to False: a powered-off
            # radio used to show "Serial connected" and, with `transmitting`
            # missing, the page's classList.toggle(cls, undefined) flipped the
            # band windows red on every poll.
            data['serial_connected'] = False
            data['transmitting'] = False
            data['d75_mode'] = 'link_endpoint'
            data['service_running'] = True
            data['status_detail'] = ''
            data['link_endpoint'] = _d75_ep
            # Forward all endpoint status fields into data
            _ep_status = getattr(gw, '_link_last_status', {}).get(_d75_ep, {})
            for _k, _v in _ep_status.items():
                if _k not in ('band', 'plugin', 'mac', 'uptime'):
                    data[_k] = _v
            # Band info: convert from array to band_0/band_1 with fixups
            _mm_names = {0: 'VFO', 1: 'Memory', 2: 'Call', 3: 'DV'}
            _bands = _ep_status.get('band', [{}, {}])
            for _bi, _bkey in enumerate(('band_0', 'band_1')):
                if _bi < len(_bands) and isinstance(_bands[_bi], dict):
                    _bd = dict(_bands[_bi])
                    if 'memory_mode' in _bd and isinstance(_bd['memory_mode'], int):
                        _bd['memory_mode'] = _mm_names.get(_bd['memory_mode'], '?')
                    # Map s_meter → signal (D75 page expects 'signal')
                    if 's_meter' in _bd and 'signal' not in _bd:
                        _bd['signal'] = _bd['s_meter']
                    data[_bkey] = _bd
            # Audio level from the link audio source
            for _src_name, _src in getattr(gw, 'link_endpoints', {}).items():
                if getattr(_src, 'plugin_type', None) == 'd75':
                    data['audio_connected'] = True
                    data['audio_level'] = getattr(_src, 'audio_level', 0)
                    data['audio_boost'] = int(getattr(_src, 'audio_boost', 1.0) * 100)
                    break

        # Build status detail
        if not _d75_ep:
            if not data['d75_enabled']:
                data['status_detail'] = 'D75 disabled in config'
            else:
                data['status_detail'] = 'D75 not connected (no link endpoint or plugin)'
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_ic7100status(handler, parent):
    """GET /ic7100status — IC-7100 link endpoint state for the /ic7100 page."""
    data = {
        'connected': False,
        'endpoint_name': None,
        'plugin': 'ic7100',
    }
    if parent.gateway:
        gw = parent.gateway
        # Find the IC-7100 link endpoint (by plugin_type set during REGISTER)
        ep_name = None
        for _name, _src in getattr(gw, 'link_endpoints', {}).items():
            if getattr(_src, 'plugin_type', None) == 'ic7100':
                ep_name = _name
                break
        if ep_name:
            data['connected'] = True
            data['endpoint_name'] = ep_name
            # Forward cached endpoint status (set by on_ack)
            _ep_status = getattr(gw, '_link_last_status', {}).get(ep_name, {})
            for _k, _v in _ep_status.items():
                if _k not in ('plugin',):
                    data[_k] = _v
            # Audio level + boost from the link audio source
            _src = gw.link_endpoints.get(ep_name)
            if _src is not None:
                data['audio_level']   = getattr(_src, 'audio_level', 0)
                data['rx_boost_pct']  = int(getattr(_src, 'audio_boost', 1.0) * 100)
                data['tx_boost_pct']  = int(getattr(_src, 'tx_audio_boost', 1.0) * 100)
                data['rx_muted']      = bool(getattr(_src, 'muted', False))
                data['ptt_active']    = getattr(gw, '_link_ptt_active', {}).get(ep_name, False)
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_api_processes(handler, parent):
    """GET /api/processes — every ProcessSupervisor entry's state."""
    data = {'supervisor': False, 'processes': {}}
    gw = parent.gateway
    if gw and getattr(gw, 'process_supervisor', None):
        data['supervisor'] = True
        try:
            data['processes'] = gw.process_supervisor.status_all()
        except Exception as e:
            data['error'] = str(e)
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data, indent=2).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_kv4pstatus(handler, parent):
    """GET /kv4pstatus[?instance=vhf]"""
    # Cached status from a specific kv4p endpoint (or the first connected).
    import urllib.parse as _up
    data = {'connected': False, 'kv4p_enabled': False}
    gw = parent.gateway
    if gw:
        from kv4p_endpoints import find_endpoint, first_endpoint_name, list_endpoints
        qs = _up.urlparse(handler.path).query
        instance = _up.parse_qs(qs).get('instance', [''])[0]
        ep = find_endpoint(gw, instance) if instance else find_endpoint(gw, None)
        data['kv4p_enabled'] = bool(list_endpoints(gw))
        if ep is not None:
            # Resolve the actual registered name by matching the source object,
            # since find_endpoint strips trailing 'hf' (vhf→v) but the caller
            # passes the full instance string ('vhf'), so f'kv4p-{instance}'
            # would be 'kv4p-vhf' while the key is 'kv4p-v'.
            eps = getattr(gw, 'link_endpoints', {}) or {}
            ep_name = next((n for n, s in eps.items() if s is ep), None)
            if ep_name is None:
                ep_name = first_endpoint_name(gw)
            cached = (getattr(gw, '_link_last_status', {}) or {}).get(ep_name, {})
            data.update(cached)
            data['connected'] = bool(getattr(ep, 'server_connected', False))
            data['instance'] = (instance or
                                (ep_name[len('kv4p-'):] if ep_name and ep_name.startswith('kv4p-') else ''))
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_d75memlist(handler, parent):
    """GET /d75memlist"""
    # D75 memory channel list — scans channels via endpoint or legacy plugin
    import json as json_mod
    import threading as _thr
    channels = []
    gw = parent.gateway
    # Check for D75 link endpoint
    _link = getattr(gw, 'link_server', None) if gw else None
    _d75_ep = None
    if _link:
        for ep_name, ep_src in gw.link_endpoints.items():
            if getattr(ep_src, 'plugin_type', None) == 'd75':
                _d75_ep = ep_name
                break
    if _d75_ep and _link:
        # Send memscan command and wait for ACK with results
        _scan_result = [None]
        _scan_evt = _thr.Event()
        _orig_ack = getattr(gw, '_link_scan_ack', None)
        def _scan_ack(name, ack):
            if name == _d75_ep and ack.get('cmd') == 'memscan':
                _scan_result[0] = ack.get('result', {})
                _scan_evt.set()
        # Temporarily hook the ACK callback
        gw._link_scan_ack = _scan_ack
        # Store original on_ack and wrap it
        _orig_on_ack = _link._on_ack
        def _wrapped_ack(name, ack):
            if _orig_on_ack:
                _orig_on_ack(name, ack)
            if gw._link_scan_ack:
                gw._link_scan_ack(name, ack)
        _link._on_ack = _wrapped_ack
        try:
            print(f"  [D75 Scan] Sending memscan to {_d75_ep}...")
            _link.send_command_to(_d75_ep, {'cmd': 'memscan'})
            _scan_evt.wait(timeout=60)  # scan can take a while
            print(f"  [D75 Scan] Got result: {len(_scan_result[0].get('channels', [])) if _scan_result[0] else 'timeout'}")
            if _scan_result[0] and _scan_result[0].get('ok'):
                channels = _scan_result[0].get('channels', [])
        finally:
            _link._on_ack = _orig_on_ack
            gw._link_scan_ack = None
        data = channels
        try:
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/json')
            handler.send_header('Cache-Control', 'no-cache')
            handler.end_headers()
            handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
        except BrokenPipeError:
            pass
        return
    # No link endpoint — return empty channel list
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(channels).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_sdrstatus(handler, parent):
    """GET /sdrstatus"""
    # SDR status JSON endpoint — served by SDRPlugin
    data = {}
    _sdr_p = getattr(parent.gateway, 'sdr_plugin', None) if parent.gateway else None
    if _sdr_p:
        data = _sdr_p.get_status()
    else:
        data = {'error': 'SDR plugin not available', 'process_alive': False}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_automationstatus(handler, parent):
    """GET /automationstatus"""
    # Automation engine status JSON
    data = {}
    if parent.gateway and parent.gateway.automation_engine:
        data = parent.gateway.automation_engine.get_status()
    else:
        data = {'enabled': False}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_adsbstatus(handler, parent):
    """GET /adsbstatus"""
    # ADS-B component status and live aircraft data
    import json as json_mod
    import subprocess
    data = {'enabled': False, 'dump1090': False, 'web': False, 'fr24feed': False,
            'aircraft': 0, 'messages': 0, 'messages_rate': 0.0}
    data['enabled'] = bool(getattr(parent.config, 'ENABLE_ADSB', False)) if parent.config else False
    if data['enabled']:
        # Service liveness checks
        for _svc, _key in [('dump1090-fa', 'dump1090'), ('dump1090-fa-web', 'web'), ('fr24feed', 'fr24feed')]:
            try:
                _r = subprocess.run(['systemctl', 'is-active', _svc],
                                    capture_output=True, text=True, timeout=2)
                data[_key] = (_r.stdout.strip() == 'active')
            except Exception:
                data[_key] = False
        # Live aircraft data from dump1090 JSON output
        try:
            import json as _jm
            with open('/run/dump1090-fa/aircraft.json') as _af:
                _ac = _jm.load(_af)
            _now = _ac.get('now', 0)
            data['aircraft'] = sum(1 for a in _ac.get('aircraft', []) if a.get('seen', 999) < 60)
            _msgs = _ac.get('messages', 0)
            # Compute message rate using previous sample
            _prev = getattr(parent, '_adsb_prev_msgs', None)
            _prev_t = getattr(parent, '_adsb_prev_t', 0)
            import time as _time_mod
            _now_t = _time_mod.monotonic()
            if _prev is not None and _now_t > _prev_t:
                _dt = _now_t - _prev_t
                data['messages_rate'] = round((_msgs - _prev) / _dt, 1)
            data['messages'] = _msgs
            parent._adsb_prev_msgs = _msgs
            parent._adsb_prev_t = _now_t
        except Exception:
            log_exc()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_usbipstatus(handler, parent):
    """GET /usbipstatus"""
    import json as json_mod
    if parent.usbip_manager:
        data = parent.usbip_manager.get_status()
    else:
        data = {'enabled': bool(getattr(parent.config, 'ENABLE_USBIP', False)),
                'server': str(getattr(parent.config, 'USBIP_SERVER', '')),
                'server_reachable': False, 'devices': [],
                'last_error': '', 'last_check': None}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_gpsstatus(handler, parent):
    """GET /gpsstatus"""
    import json as json_mod
    gw = parent.gateway
    if gw and gw.gps_manager:
        data = gw.gps_manager.get_status()
    else:
        data = {'enabled': bool(getattr(parent.config, 'ENABLE_GPS', False)),
                'connected': False, 'fix': 0, 'satellites': []}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_repeaterstatus(handler, parent):
    """GET /repeaterstatus"""
    import json as json_mod
    from urllib.parse import urlparse, parse_qs
    gw = parent.gateway
    if gw and gw.repeater_manager:
        qs = parse_qs(urlparse(handler.path).query)
        band = qs.get('band', [''])[0]
        radius = float(qs.get('radius', [0])[0] or 0) or None
        operational = qs.get('operational', ['true'])[0].lower() != 'false'
        reps = gw.repeater_manager.get_nearby(
            band=band or None, radius_km=radius, operational_only=operational)
        status = gw.repeater_manager.get_status()
        data = {'ok': True, 'status': status, 'repeaters': reps}
    else:
        data = {'ok': True, 'status': {'enabled': False}, 'repeaters': []}
    try:
        resp = json_mod.dumps(data).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(resp)
    except BrokenPipeError:
        pass


def handle_automationhistory(handler, parent):
    """GET /automationhistory"""
    # Automation task history JSON
    data = []
    if parent.gateway and parent.gateway.automation_engine:
        data = parent.gateway.automation_engine.get_history()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_tracestatus(handler, parent):
    """GET /tracestatus"""
    _gw = parent.gateway
    _ts = {'audio_trace': False, 'watchdog_trace': False}
    if _gw:
        _ts['audio_trace'] = getattr(_gw, '_trace_recording', False)
        _ts['watchdog_trace'] = getattr(_gw, '_watchdog_active', False)
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(_ts).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_logdata(handler, parent):
    """GET /logdata"""
    # Log data API — returns JSON lines after given sequence number
    import urllib.parse as _up
    qs = _up.parse_qs(_up.urlparse(handler.path).query)
    after = int(qs.get('after', ['0'])[0])
    writer = parent.gateway._status_writer if parent.gateway else None
    lines = []
    last_seq = after
    if writer:
        for seq, text in writer.get_log_lines(after_seq=after, limit=500):
            lines.append(text)
            last_seq = seq
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps({'seq': last_seq, 'lines': lines}).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_recordingslist(handler, parent):
    """GET /recordingslist"""
    # JSON list of recording files
    import json as json_mod
    rec_dir = ''
    if parent.gateway and parent.gateway.automation_engine:
        rec_dir = parent.gateway.automation_engine.recorder._dir
    files = []
    if rec_dir and os.path.isdir(rec_dir):
        for fname in sorted(os.listdir(rec_dir), reverse=True):
            fpath = os.path.join(rec_dir, fname)
            if not os.path.isfile(fpath):
                continue
            stat = os.stat(fpath)
            # Parse metadata from filename: RADIO_FREQ_DATE_TIME_LABEL.ext
            parts = fname.rsplit('.', 1)
            ext = parts[1] if len(parts) > 1 else ''
            name_parts = parts[0].split('_')
            radio = name_parts[0] if name_parts else ''
            freq = name_parts[1].replace('MHz', '') if len(name_parts) > 1 else ''
            # Date is YYYY-MM-DD format
            date_str = name_parts[2] if len(name_parts) > 2 else ''
            time_str = name_parts[3] if len(name_parts) > 3 else ''
            label = '_'.join(name_parts[4:]) if len(name_parts) > 4 else ''
            files.append({
                'name': fname,
                'size': stat.st_size,
                'radio': radio,
                'freq': freq,
                'date': date_str,
                'time': time_str,
                'label': label,
                'ext': ext,
            })
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(files).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_recordingsdownload(handler, parent):
    """GET /recordingsdownload"""
    # Download a recording file
    import urllib.parse
    qs = urllib.parse.urlparse(handler.path).query
    params = urllib.parse.parse_qs(qs)
    fname = params.get('file', [''])[0]
    rec_dir = ''
    if parent.gateway and parent.gateway.automation_engine:
        rec_dir = parent.gateway.automation_engine.recorder._dir
    if not fname or not rec_dir:
        handler.send_response(400)
        handler.end_headers()
        return
    # Sanitize filename — no path traversal
    fname = os.path.basename(fname)
    fpath = os.path.join(rec_dir, fname)
    if not os.path.isfile(fpath):
        handler.send_response(404)
        handler.end_headers()
        return
    try:
        ext = fname.rsplit('.', 1)[-1].lower()
        ctype = {'mp3': 'audio/mpeg', 'wav': 'audio/wav'}.get(ext, 'application/octet-stream')
        handler.send_response(200)
        handler.send_header('Content-Type', ctype)
        handler.send_header('Content-Disposition', f'attachment; filename="{fname}"')
        handler.send_header('Content-Length', str(os.path.getsize(fpath)))
        handler.end_headers()
        with open(fpath, 'rb') as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                handler.wfile.write(chunk)
    except BrokenPipeError:
        pass


def handle_prometheus_proxy(handler, parent):
    """GET/POST /prometheus/* — reverse proxy to local Prometheus on :9090.

    Prometheus runs with --web.route-prefix=/prometheus, so it natively
    expects the prefix and generates correct links. Same rationale as
    handle_grafana_proxy: same-origin access works over CF tunnel, LAN,
    and Tailscale without extra port mappings.
    """
    import urllib.request as _ureq
    import urllib.error as _uerr
    _target = f'http://127.0.0.1:9090{handler.path}'

    class _NoRedirect(_ureq.HTTPRedirectHandler):
        def http_error_302(self, req, fp, code, msg, hdrs):
            return fp
        http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302
    _opener = _ureq.build_opener(_NoRedirect)

    try:
        _content_len = int(handler.headers.get('Content-Length', 0))
        _body_in = handler.rfile.read(_content_len) if _content_len > 0 else None
        _method = handler.command or 'GET'
        _req = _ureq.Request(_target, data=_body_in, method=_method)
        for _h in ('Accept', 'Accept-Language', 'Accept-Encoding',
                   'Content-Type', 'Cookie'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        _req.add_header('Accept-Encoding', 'identity')
        with _opener.open(_req, timeout=15) as _resp:
            _body = _resp.read()
            _status = getattr(_resp, 'status', None) or _resp.getcode()
            handler.send_response(_status)
            for _hk, _hv in _resp.headers.items():
                if _hk.lower() in ('transfer-encoding', 'content-encoding',
                                   'content-length', 'connection'):
                    continue
                # Prometheus 3.x redirects /prometheus/ → /query (drops the
                # prefix). Re-prepend so browsers stay in the subpath.
                if _hk.lower() == 'location' and _hv.startswith('/') and not _hv.startswith('/prometheus'):
                    _hv = '/prometheus' + _hv
                handler.send_header(_hk, _hv)
            handler.send_header('Content-Length', str(len(_body)))
            handler.end_headers()
            handler.wfile.write(_body)
    except _uerr.HTTPError as _e:
        try:
            _body = _e.read() if hasattr(_e, 'read') else b''
            handler.send_response(_e.code)
            handler.send_header('Content-Length', str(len(_body)))
            handler.end_headers()
            if _body:
                handler.wfile.write(_body)
        except BrokenPipeError:
            pass
    except Exception:
        _err = b'<html><body style="background:#1a1a1a;color:#888;text-align:center;padding-top:80px"><h3>Prometheus not running</h3><p>systemctl status prometheus</p></body></html>'
        try:
            handler.send_response(503)
            handler.send_header('Content-Type', 'text/html')
            handler.send_header('Content-Length', str(len(_err)))
            handler.end_headers()
            handler.wfile.write(_err)
        except BrokenPipeError:
            pass


def handle_grafana_proxy(handler, parent):
    """GET /grafana/* — reverse proxy to local Grafana on :3000.

    Grafana is configured with `serve_from_sub_path = true` and
    `root_url = .../grafana/`, so it natively expects the /grafana
    prefix and generates correct asset URLs. We just forward bytes.

    This lets the embedded dashboard work over Cloudflare-tunnel and
    any other reverse proxy that only exposes the gateway port — no
    extra port to publish, no mixed-content problems.
    """
    import urllib.request as _ureq
    import urllib.error as _uerr
    _target = f'http://127.0.0.1:3000{handler.path}'
    try:
        _content_len = int(handler.headers.get('Content-Length', 0))
        _body_in = handler.rfile.read(_content_len) if _content_len > 0 else None
        _method = handler.command or 'GET'
        _req = _ureq.Request(_target, data=_body_in, method=_method)
        # Deliberately drop Accept-Encoding so the upstream returns plain
        # bytes — we strip Content-Encoding on the response side and would
        # otherwise forward gzipped bodies with no encoding header, which
        # the browser renders as binary garbage.
        for _h in ('Accept', 'Accept-Language',
                   'Content-Type', 'Cookie', 'Authorization'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        _req.add_header('Accept-Encoding', 'identity')
        with _ureq.urlopen(_req, timeout=15) as _resp:
            _body = _resp.read()
            handler.send_response(_resp.status)
            for _hk, _hv in _resp.headers.items():
                if _hk.lower() in ('transfer-encoding', 'content-encoding',
                                   'content-length', 'connection'):
                    continue
                handler.send_header(_hk, _hv)
            handler.send_header('Content-Length', str(len(_body)))
            handler.end_headers()
            handler.wfile.write(_body)
    except _uerr.HTTPError as _e:
        try:
            _body = _e.read() if hasattr(_e, 'read') else b''
            handler.send_response(_e.code)
            for _hk, _hv in (_e.headers.items() if _e.headers else []):
                if _hk.lower() in ('transfer-encoding', 'content-encoding',
                                   'content-length', 'connection'):
                    continue
                handler.send_header(_hk, _hv)
            handler.send_header('Content-Length', str(len(_body)))
            handler.end_headers()
            if _body:
                handler.wfile.write(_body)
        except BrokenPipeError:
            pass
    except Exception:
        _err = b'<html><body style="background:#1a1a1a;color:#888;text-align:center;padding-top:80px"><h3>Grafana not running</h3><p>systemctl status grafana</p></body></html>'
        try:
            handler.send_response(503)
            handler.send_header('Content-Type', 'text/html')
            handler.send_header('Content-Length', str(len(_err)))
            handler.end_headers()
            handler.wfile.write(_err)
        except BrokenPipeError:
            pass


FAMILY_LOCATOR_PORT = 8790


def handle_family_redirect(handler, parent):
    """GET /family -> /family/ so the app's relative asset and API URLs resolve under the prefix."""
    handler.send_response(301)
    handler.send_header('Location', '/family/')
    handler.send_header('Content-Length', '0')
    handler.end_headers()


def handle_family_proxy(handler, parent):
    """GET/POST /family/* — reverse proxy to the Family Locator app (~/Downloads/family-locator, :8790).

    Lets the app work from a phone over the Cloudflare tunnel. The gateway's own login applies first
    (_check_access runs before dispatch); the app then asks for its own password. The prefix is
    stripped, the real client address is passed in X-Forwarded-For (the app throttles failed logins
    per client), and Set-Cookie headers are passed back. The app tunnels PUT/PATCH/DELETE as POST with
    X-HTTP-Method-Override because this server only implements GET and POST.
    """
    import urllib.request as _ureq
    import urllib.error as _uerr
    _target = f'http://127.0.0.1:{FAMILY_LOCATOR_PORT}{handler.path[len("/family"):]}'
    _client = (handler.headers.get('Cf-Connecting-Ip')
               or (handler.client_address[0] if handler.client_address else ''))

    def _relay(status, headers, body):
        handler.send_response(status)
        for _hk, _hv in headers:
            if _hk.lower() in ('transfer-encoding', 'content-encoding', 'content-length', 'connection'):
                continue
            handler.send_header(_hk, _hv)
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        if body:
            handler.wfile.write(body)

    try:
        _content_len = int(handler.headers.get('Content-Length', 0))
        _body_in = handler.rfile.read(_content_len) if _content_len > 0 else None
        _req = _ureq.Request(_target, data=_body_in, method=handler.command or 'GET')
        for _h in ('Accept', 'Accept-Language', 'Content-Type', 'Cookie', 'User-Agent',
                   'X-HTTP-Method-Override'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        if _client:
            _req.add_header('X-Forwarded-For', _client)
        _req.add_header('Accept-Encoding', 'identity')
        # "Locate now" waits up to ~40 s for a device to answer.
        with _ureq.urlopen(_req, timeout=90) as _resp:
            _relay(_resp.status, _resp.headers.items(), _resp.read())
    except _uerr.HTTPError as _e:
        try:
            _relay(_e.code, _e.headers.items() if _e.headers else [], _e.read() if hasattr(_e, 'read') else b'')
        except BrokenPipeError:
            pass
    except BrokenPipeError:
        pass
    except Exception:
        _err = (b'<html><body style="font-family:sans-serif;text-align:center;padding-top:80px">'
                b'<h3>Family Locator is not running</h3><p>systemctl --user status family-locator</p></body></html>')
        try:
            _relay(503, [('Content-Type', 'text/html')], _err)
        except BrokenPipeError:
            pass


TESLA_PORT = 9877


def handle_tesla_redirect(handler, parent):
    """GET /tesla -> /tesla/ so the app's relative asset and API URLs resolve under the prefix."""
    handler.send_response(301)
    handler.send_header('Location', '/tesla/')
    handler.send_header('Content-Length', '0')
    handler.end_headers()


def tesla_client_address(handler):
    """The address the Tesla app judges LAN-vs-outside by (outside needs the app's own password).

    Over the Cloudflare tunnel the TCP peer is the local cloudflared, so the visitor is
    Cf-Connecting-Ip; a tunnel request without it is reported as 'unknown' (never local).
    """
    if handler.headers.get('Cf-Connecting-Ip') or handler.headers.get('Cf-Ray'):
        return handler.headers.get('Cf-Connecting-Ip') or 'unknown'
    return handler.client_address[0] if handler.client_address else 'unknown'


def handle_tesla_proxy(handler, parent):
    """GET/POST /tesla/* — reverse proxy to the Tesla page (~/tesla-tools, tesla-poller user service, :9877).

    The gateway login applies first. The Tesla app then lets LAN/Tailscale clients straight in and
    asks everyone else for its own password, judged from X-Forwarded-For (tesla_client_address).
    """
    import urllib.request as _ureq
    import urllib.error as _uerr
    _target = f'http://127.0.0.1:{TESLA_PORT}{handler.path[len("/tesla"):]}'

    def _relay(status, headers, body):
        handler.send_response(status)
        for _hk, _hv in headers:
            if _hk.lower() in ('transfer-encoding', 'content-encoding', 'content-length', 'connection'):
                continue
            handler.send_header(_hk, _hv)
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        if body:
            handler.wfile.write(body)

    try:
        _content_len = int(handler.headers.get('Content-Length', 0))
        _body_in = handler.rfile.read(_content_len) if _content_len > 0 else None
        _req = _ureq.Request(_target, data=_body_in, method=handler.command or 'GET')
        for _h in ('Accept', 'Accept-Language', 'Content-Type', 'Cookie', 'User-Agent', 'X-Requested-With'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        _req.add_header('X-Forwarded-For', tesla_client_address(handler))
        _req.add_header('Accept-Encoding', 'identity')
        with _ureq.urlopen(_req, timeout=40) as _resp:
            _relay(_resp.status, _resp.headers.items(), _resp.read())
    except _uerr.HTTPError as _e:
        try:
            _relay(_e.code, _e.headers.items() if _e.headers else [], _e.read() if hasattr(_e, 'read') else b'')
        except BrokenPipeError:
            pass
    except BrokenPipeError:
        pass
    except Exception:
        _err = (b'<html><body style="font-family:sans-serif;text-align:center;padding-top:80px">'
                b'<h3>The Tesla page is not running</h3><p>systemctl --user status tesla-poller</p></body></html>')
        try:
            _relay(503, [('Content-Type', 'text/html')], _err)
        except BrokenPipeError:
            pass


RING_PORT = 9878


def handle_ring_redirect(handler, parent):
    """GET /ring -> /ring/ so the app's relative asset and API URLs resolve under the prefix."""
    handler.send_response(301)
    handler.send_header('Location', '/ring/')
    handler.send_header('Content-Length', '0')
    handler.end_headers()


def handle_ring_proxy(handler, parent):
    """GET /ring/* — reverse proxy to the Ring timeline (~/ring-timeline, ring-timeline user service, :9878).

    Read-only page; the gateway login is its only login. Only page/JSON traffic passes through here:
    the clips themselves are signed URLs on Ring's CDN that the browser fetches directly.
    """
    import urllib.request as _ureq
    import urllib.error as _uerr
    _target = f'http://127.0.0.1:{RING_PORT}{handler.path[len("/ring"):]}'

    def _relay(status, headers, body):
        handler.send_response(status)
        for _hk, _hv in headers:
            if _hk.lower() in ('transfer-encoding', 'content-encoding', 'content-length', 'connection'):
                continue
            handler.send_header(_hk, _hv)
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        if body:
            handler.wfile.write(body)

    try:
        _req = _ureq.Request(_target, method='GET')
        for _h in ('Accept', 'Accept-Language', 'User-Agent'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        _req.add_header('Accept-Encoding', 'identity')
        # A 24 h window pages through Ring's history (up to ~2 min worst case in the app).
        with _ureq.urlopen(_req, timeout=130) as _resp:
            _relay(_resp.status, _resp.headers.items(), _resp.read())
    except _uerr.HTTPError as _e:
        try:
            _relay(_e.code, _e.headers.items() if _e.headers else [], _e.read() if hasattr(_e, 'read') else b'')
        except BrokenPipeError:
            pass
    except BrokenPipeError:
        pass
    except Exception:
        _err = (b'<html><body style="font-family:sans-serif;text-align:center;padding-top:80px">'
                b'<h3>The Ring timeline is not running</h3><p>systemctl --user status ring-timeline</p></body></html>')
        try:
            _relay(503, [('Content-Type', 'text/html')], _err)
        except BrokenPipeError:
            pass


def handle_pat_proxy(handler, parent):
    """GET /pat or /pat/* — reverse proxy to Pat Winlink web UI."""
    import urllib.request as _ureq
    import urllib.error as _uerr
    _pat_port = 8082
    if parent.gateway and parent.gateway.packet_plugin:
        _pat_port = getattr(parent.gateway.packet_plugin, '_pat_port', 8082)
    # Strip /pat prefix — /pat → /ui, /pat/ui → /ui, /pat/dist/x → /dist/x
    _proxy_path = handler.path[4:] or '/ui'
    if _proxy_path == '/' or _proxy_path == '':
        _proxy_path = '/ui'
    # Pass query string through
    if '?' in handler.path:
        _qs = handler.path.split('?', 1)[1]
        _proxy_path = _proxy_path.split('?')[0] + '?' + _qs
    _target = f'http://127.0.0.1:{_pat_port}{_proxy_path}'
    try:
        # Read POST body if present
        _content_len = int(handler.headers.get('Content-Length', 0))
        _body = handler.rfile.read(_content_len) if _content_len > 0 else None
        _method = handler.command or 'GET'
        _req = _ureq.Request(_target, data=_body, method=_method)
        for _h in ('Accept', 'Accept-Language', 'Accept-Encoding', 'Content-Type'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        with _ureq.urlopen(_req, timeout=10) as _resp:
            _body = _resp.read()
            _ctype = _resp.headers.get('Content-Type', 'application/octet-stream')
            # Inject <base href="/pat/"> into HTML so relative asset paths resolve
            # through the proxy (dist/js/app.js → /pat/dist/js/app.js)
            if 'text/html' in _ctype and b'<head>' in _body:
                _body = _body.replace(b'<head>', b'<head><base href="/pat/">', 1)
            handler.send_response(200)
            handler.send_header('Content-Type', _ctype)
            handler.send_header('Content-Length', str(len(_body)))
            handler.end_headers()
            handler.wfile.write(_body)
    except _uerr.HTTPError as _e:
        try:
            handler.send_response(_e.code)
            handler.end_headers()
        except BrokenPipeError:
            pass
    except Exception:
        _err = b'<html><body style="background:#1a1a1a;color:#888;text-align:center;padding-top:80px"><h3>Pat not running</h3><p>Switch to Winlink mode to start Pat.</p></body></html>'
        try:
            handler.send_response(503)
            handler.send_header('Content-Type', 'text/html')
            handler.send_header('Content-Length', str(len(_err)))
            handler.end_headers()
            handler.wfile.write(_err)
        except BrokenPipeError:
            pass


def handle_adsb_proxy(handler, parent):
    """GET /adsb or /adsb/*"""
    # Reverse proxy to dump1090-fa web interface
    import urllib.request as _ureq
    import urllib.error as _uerr
    _adsb_port = int(getattr(parent.config, 'ADSB_PORT', 30080)) if parent.config else 30080
    # Strip /adsb prefix — /adsb → /, /adsb/foo → /foo
    _proxy_path = handler.path[5:] or '/'
    _target = f'http://127.0.0.1:{_adsb_port}{_proxy_path}'
    try:
        _req = _ureq.Request(_target)
        # Forward useful request headers
        for _h in ('Accept', 'Accept-Language', 'If-Modified-Since', 'If-None-Match', 'Accept-Encoding'):
            _v = handler.headers.get(_h)
            if _v:
                _req.add_header(_h, _v)
        with _ureq.urlopen(_req, timeout=10) as _resp:
            _body = _resp.read()
            _ctype = _resp.headers.get('Content-Type', 'application/octet-stream')
            _etag = _resp.headers.get('ETag', '')
            _lmod = _resp.headers.get('Last-Modified', '')
            handler.send_response(200)
            handler.send_header('Content-Type', _ctype)
            handler.send_header('Content-Length', str(len(_body)))
            if _etag:
                handler.send_header('ETag', _etag)
            if _lmod:
                handler.send_header('Last-Modified', _lmod)
            handler.end_headers()
            handler.wfile.write(_body)
    except _uerr.HTTPError as _e:
        try:
            handler.send_response(_e.code)
            handler.end_headers()
        except BrokenPipeError:
            pass
    except Exception:
        _adsb_err = (
            f'<html><head><meta charset="utf-8"></head><body style="background:#1a1a1a;color:#e0e0e0;'
            f'font-family:-apple-system,sans-serif;text-align:center;padding-top:80px">'
            f'<h2 style="color:#e74c3c">ADS-B Unavailable</h2>'
            f'<p style="margin-top:12px">dump1090-fa is not running on port {_adsb_port}</p>'
            f'<p style="margin-top:8px;color:#888">Start it with:</p>'
            f'<code style="display:block;margin-top:8px;color:#2ecc71">sudo systemctl start dump1090-fa</code>'
            f'</body></html>'
        ).encode('utf-8')
        try:
            handler.send_response(503)
            handler.send_header('Content-Type', 'text/html; charset=utf-8')
            handler.send_header('Content-Length', str(len(_adsb_err)))
            handler.end_headers()
            handler.wfile.write(_adsb_err)
        except BrokenPipeError:
            pass


def handle_config(handler, parent):
    """GET /config"""
    # Config editor
    html = parent._generate_html()
    handler.send_response(200)
    handler.send_header('Content-Type', 'text/html; charset=utf-8')
    handler.end_headers()
    handler.wfile.write(html.encode('utf-8'))


def handle_routing_status(handler, parent):
    """GET /routing/status"""
    # Return current routing state for the UI
    data = parent._get_routing_status()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


def handle_routing_client(handler, parent):
    """GET /routing/client — radios, and what the Windows client hears and talks to."""
    import pc_client
    _busses, connections, _layout = parent._load_routing_config()
    data = pc_client.client_state(parent.gateway, connections) if parent.gateway else {}
    body = json_mod.dumps(data).encode('utf-8')
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass


def handle_routing_levels(handler, parent):
    """GET /routing/levels"""
    # Return RX and TX audio levels separately
    data = {}
    gw = parent.gateway
    if gw:
        # RX levels (sources)
        if gw.sdr_plugin:
            _sdr = gw.sdr_plugin
            data['sdr'] = _sdr.audio_level
            if getattr(_sdr, '_tuner1', None):
                data['sdr1'] = _sdr._tuner1.audio_level
            if getattr(_sdr, '_tuner2', None):
                data['sdr2'] = _sdr._tuner2.audio_level
        if gw.kv4p_plugin:
            data['kv4p'] = gw.kv4p_plugin.audio_level
        if getattr(gw, 'th9800_plugin', None):
            data['aioc'] = gw.th9800_plugin.audio_level
        if getattr(gw, 'playback_source', None):
            data['playback'] = getattr(gw.playback_source, 'audio_level', 0)
        if getattr(gw, 'loop_playback_source', None):
            data['loop_playback'] = getattr(gw.loop_playback_source, 'audio_level', 0)
        # BGM + Announcer are routable source nodes, so the routing page needs
        # their meters too — without these entries their nodes render with a
        # permanently dead activity bar even while they are producing audio.
        if getattr(gw, 'bgm_source', None):
            data['bgm'] = getattr(gw.bgm_source, 'audio_level', 0)
        if getattr(gw, 'announcer_source', None):
            data['announcer'] = getattr(gw.announcer_source, 'audio_level', 0)
        if getattr(gw, 'netplayer_source', None):
            data['netplayer'] = getattr(gw.netplayer_source, 'audio_level', 0)
        if getattr(gw, 'announce_input_source', None):
            data['announce'] = getattr(gw.announce_input_source, 'audio_level', 0)
        if getattr(gw, 'web_mic_source', None):
            data['webmic'] = gw.web_mic_source.audio_level if gw.web_mic_source.client_connected else 0
        if getattr(gw, 'web_monitor_source', None):
            data['monitor'] = gw.web_monitor_source.audio_level
        if getattr(gw, 'mumble_source', None):
            data['mumble_rx'] = gw.mumble_source.audio_level
        else:
            data['mumble_rx'] = getattr(gw, 'rx_audio_level', 0)
        if getattr(gw, 'remote_audio_source', None):
            data['remote_audio'] = gw.remote_audio_source.audio_level
        # Link endpoint RX + TX levels — all dynamic via source_id/sink_id
        for _ln, _ls in gw.link_endpoints.items():
            _ep_id = getattr(_ls, 'source_id', None)
            _sink_id = getattr(_ls, 'sink_id', None)
            if _ep_id:
                _ls.audio_level = max(0, int(getattr(_ls, 'audio_level', 0) * 0.8))
                data[_ep_id] = _ls.audio_level
            if _sink_id:
                data[_sink_id] = gw._link_tx_levels.get(_ln, 0)
        # TX levels (built-in radios)
        if gw.kv4p_plugin:
            data['kv4p_tx'] = getattr(gw.kv4p_plugin, 'tx_audio_level', 0)
        if getattr(gw, 'th9800_plugin', None):
            data['aioc_tx'] = getattr(gw.th9800_plugin, 'tx_audio_level', 0)
        # External plugins (auto-discovered) — RX ('<pid>') + TX ('<pid>_tx') meters
        for _pid, _plg in getattr(gw, '_external_plugins', {}).items():
            _caps = getattr(_plg, 'CAPABILITIES', None) or set()
            if 'audio_rx' in _caps:
                data[_pid] = getattr(_plg, 'audio_level', 0)
            if 'audio_tx' in _caps:
                data[f'{_pid}_tx'] = getattr(_plg, 'tx_audio_level', 0)
        # Passive sinks — only show level if connected to a bus
        _all_sinks = getattr(gw, '_bus_sinks', {})
        _all_connected = set()
        for _sinks in _all_sinks.values():
            _all_connected.update(_sinks)
        # Decay all sink/source levels on each poll (200ms interval)
        gw.speaker_audio_level = max(0, int(getattr(gw, 'speaker_audio_level', 0) * 0.8))
        gw.stream_audio_level = max(0, int(getattr(gw, 'stream_audio_level', 0) * 0.8))
        gw.stream_audio_l_level = max(0, int(getattr(gw, 'stream_audio_l_level', 0) * 0.8))
        gw.stream_audio_r_level = max(0, int(getattr(gw, 'stream_audio_r_level', 0) * 0.8))
        gw.mumble_tx_level = max(0, int(getattr(gw, 'mumble_tx_level', 0) * 0.8))
        if getattr(gw, 'mumble_source', None):
            gw.mumble_source.audio_level = max(0, int(gw.mumble_source.audio_level * 0.8))
        if gw.kv4p_plugin:
            gw.kv4p_plugin.tx_audio_level = max(0, int(getattr(gw.kv4p_plugin, 'tx_audio_level', 0) * 0.8))
        # Decay link endpoint TX levels
        for _ln, _ls in gw.link_endpoints.items():
            _ls.tx_audio_level = max(0, int(getattr(_ls, 'tx_audio_level', 0) * 0.8))
            if _ln in gw._link_tx_levels:
                gw._link_tx_levels[_ln] = max(0, int(gw._link_tx_levels[_ln] * 0.8))
        if getattr(gw, 'th9800_plugin', None):
            gw.th9800_plugin.tx_audio_level = max(0, int(getattr(gw.th9800_plugin, 'tx_audio_level', 0) * 0.8))
        # Report sink levels — 0 when disconnected so bars clear
        data['speaker'] = gw.speaker_audio_level if 'speaker' in _all_connected else 0
        data['broadcastify'] = gw.stream_audio_level if 'broadcastify' in _all_connected else 0
        # Dual-channel feed exposes broadcastify_l / broadcastify_r instead of
        # the mono node, so they need their own entries — keying only on
        # 'broadcastify' left both new nodes' meters permanently dead.
        data['broadcastify_l'] = getattr(gw, 'stream_audio_l_level', 0) if 'broadcastify_l' in _all_connected else 0
        data['broadcastify_r'] = getattr(gw, 'stream_audio_r_level', 0) if 'broadcastify_r' in _all_connected else 0
        data['mumble'] = gw.mumble_tx_level if 'mumble' in _all_connected else 0
        data['transcription'] = getattr(gw, 'transcription_audio_level', 0) if 'transcription' in _all_connected else 0
        gw.transcription_audio_level = max(0, int(getattr(gw, 'transcription_audio_level', 0) * 0.8))
        gw.remote_audio_tx_level = max(0, int(getattr(gw, 'remote_audio_tx_level', 0) * 0.8))
        data['remote_audio_tx'] = getattr(gw, 'remote_audio_tx_level', 0) if 'remote_audio_tx' in _all_connected else 0
        # Bus output levels
        _bm = getattr(gw, 'bus_manager', None)
        if _bm:
            for _bid, _blv in _bm._bus_levels.items():
                data['bus_' + _bid] = _blv
        # Primary listen bus level (managed by BusManager)
        if _bm and _bm.listen_bus:
            _listen_id = getattr(_bm, '_listen_bus_id', 'listen')
            data['bus_' + _listen_id] = _bm._bus_levels.get(_listen_id, 0)
        # PTT state for TX sinks — use pre-computed sink_id
        _ptt = {}
        for _pn, _pa in gw._link_ptt_active.items():
            _ep_src = gw.link_endpoints.get(_pn)
            _sink_id = getattr(_ep_src, 'sink_id', None) if _ep_src else None
            if _sink_id:
                _ptt[_sink_id] = _pa
        if gw.kv4p_plugin and hasattr(gw.kv4p_plugin, 'ptt_active'):
            _ptt['kv4p_tx'] = gw.kv4p_plugin.ptt_active
        if getattr(gw, 'th9800_plugin', None) and hasattr(gw.th9800_plugin, 'ptt_active'):
            _ptt['aioc_tx'] = gw.th9800_plugin.ptt_active
        data['_ptt'] = _ptt
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


# ── Packet Radio GET handlers ──

# Packet/Winlink handlers moved to web_routes_packet.py
# Loop recorder handlers moved to web_routes_loop.py
from web_routes_packet import _pkt_json, handle_winlink_api, handle_packet_status
from web_routes_packet import handle_packet_packets, handle_packet_aprs_stations
from web_routes_packet import handle_packet_bbs_buffer, handle_packet_log
from web_routes_loop import handle_loop_api, handle_loop_post


# ── Endpoint self-update API ──

_ENDPOINT_FILES = [
    'gateway_link.py',
    'link_endpoint.py',
    'log_shipper.py',
    'd75_link_plugin.py',
    'remote_bt_proxy.py',
]

# Extra files for display endpoints only, asked for with X-Endpoint-Kind.
# NEVER grow the list above lightly: endpoints already deployed check the
# bundle signature after dropping names they don't know, so one new name
# there makes every one of them refuse all further updates.
_DISPLAY_FILES = [
    'display_link_plugin.py',
    'rgpanel.py',
    'listen.py',
]


def _endpoint_manifest(handler):
    if handler.headers.get('X-Endpoint-Kind', '') == 'display':
        return _ENDPOINT_FILES + _DISPLAY_FILES
    return _ENDPOINT_FILES


def handle_endpoint_version(handler, parent):
    """GET /api/endpoint/version — hash of endpoint files for update check."""
    import hashlib
    _dir = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256()
    files = {}
    for fname in _endpoint_manifest(handler):
        for path in [os.path.join(_dir, fname),
                     os.path.join(_dir, 'tools', fname),
                     os.path.join(_dir, 'tools', 'pi_panel', fname),
                     os.path.join(_dir, 'scripts', fname)]:
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    content = f.read()
                h.update(content)
                files[fname] = len(content)
                break
    data = {'version': h.hexdigest()[:16], 'files': files}
    body = json_mod.dumps(data).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def handle_endpoint_files(handler, parent):
    """GET /api/endpoint/files — download all endpoint files as JSON bundle."""
    import base64
    _dir = os.path.dirname(os.path.abspath(__file__))
    files = {}
    for fname in _endpoint_manifest(handler):
        for path in [os.path.join(_dir, fname),
                     os.path.join(_dir, 'tools', fname),
                     os.path.join(_dir, 'tools', 'pi_panel', fname),
                     os.path.join(_dir, 'scripts', fname)]:
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    files[fname] = f.read()
                break
    bundle = {k: base64.b64encode(v).decode() for k, v in files.items()}

    # Signed with the requesting endpoint's own key, which only the gateway
    # and that endpoint hold. The signature rides in a header, not the JSON,
    # because older endpoints write every JSON key out as a file.
    from gateway_link import BUNDLE_SIG_HEADER, ENDPOINT_NAME_HEADER, bundle_signature
    name = handler.headers.get(ENDPOINT_NAME_HEADER, '')
    ls = getattr(getattr(parent, 'gateway', None), 'link_server', None)
    key = ls.key_for(name) if (ls and name) else ''
    body = json_mod.dumps(bundle).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    if key:
        handler.send_header(BUNDLE_SIG_HEADER, bundle_signature(key, files))
    handler.end_headers()
    handler.wfile.write(body)


# ── Windows audio client self-update API ──

# Deliberately SEPARATE from _ENDPOINT_FILES rather than an addition to it.
# That list is hashed as a unit and its copy in tools/link_endpoint.py must
# stay byte-identical; adding the Windows client there would change the shared
# version hash and make every Linux endpoint download a bundle containing a
# file it has no use for.
_WINCLIENT_FILES = [
    'windows_audio_client.py',
    'windows_audio_gui.py',
]


def _winclient_bundle():
    """Read the Windows client files. Returns {name: bytes} for what exists."""
    _dir = os.path.dirname(os.path.abspath(__file__))
    out = {}
    for fname in _WINCLIENT_FILES:
        path = os.path.join(_dir, fname)
        if os.path.isfile(path):
            with open(path, 'rb') as f:
                out[fname] = f.read()
    return out


def handle_winclient_version(handler, parent):
    """GET /api/winclient/version — hash of the Windows client for update check."""
    import hashlib
    h = hashlib.sha256()
    files = {}
    for fname, content in _winclient_bundle().items():
        h.update(content)
        files[fname] = len(content)
    data = {'version': h.hexdigest()[:16], 'files': files}
    body = json_mod.dumps(data).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def handle_winclient_files(handler, parent):
    """GET /api/winclient/files — Windows client files as a base64 JSON bundle."""
    import base64
    bundle = {fname: base64.b64encode(content).decode()
              for fname, content in _winclient_bundle().items()}
    body = json_mod.dumps(bundle).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


# ── Google Drive + Tunnel URL API ──

def handle_tunnel_link_url(handler, parent):
    """GET /api/tunnel/link-url — return current WS link URL via tunnel."""
    gw = parent.gateway if parent else None
    tunnel = getattr(gw, 'cloudflare_tunnel', None) if gw else None
    url = tunnel.get_url() if tunnel else None
    data = {}
    if url:
        data['url'] = url
        data['ws_link'] = url.replace('https://', 'wss://').replace('http://', 'ws://').rstrip('/') + '/ws/link'
    else:
        data['url'] = None
        data['ws_link'] = None
    body = json_mod.dumps(data).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def handle_gdrive_status(handler, parent):
    """GET /api/gdrive/status — Google Drive integration status."""
    gw = parent.gateway if parent else None
    gdrive = getattr(gw, 'gdrive', None) if gw else None
    if gdrive:
        data = gdrive.get_status()
    else:
        data = {'configured': False}
    body = json_mod.dumps(data).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def handle_gdrive_files(handler, parent):
    """GET /api/gdrive/files — list files in the gateway Drive folder."""
    gw = parent.gateway if parent else None
    gdrive = getattr(gw, 'gdrive', None) if gw else None
    if not gdrive:
        body = json_mod.dumps({'files': [], 'error': 'not configured'}).encode()
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    try:
        files = gdrive.list_files()
    except Exception as e:
        files = []
    body = json_mod.dumps({'files': files}).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)



def handle_manager_status(handler, parent):
    """GET /manager/status"""
    import json as json_mod
    gw = parent.gateway if parent else None
    eng = getattr(gw, 'manager_engine', None) if gw else None
    if eng:
        data = eng.get_status()
    else:
        data = {'enabled': False, 'daily_time': '06:00', 'check_interval_hours': 1,
                'unread_alerts': False, 'running': False, 'last_run_type': None,
                'last_run_ts': None, 'last_check': None, 'last_daily': None}
    body = json_mod.dumps(data).encode()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass


def handle_manager_reports(handler, parent):
    """GET /manager/reports"""
    import json as json_mod
    gw = parent.gateway if parent else None
    eng = getattr(gw, 'manager_engine', None) if gw else None
    reports = eng.get_reports(100) if eng else []
    body = json_mod.dumps(reports).encode()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass


def handle_manager_doc(handler, parent):
    """GET /manager/doc?name=constitution|hourly|daily  — raw text"""
    import json as json_mod
    from urllib.parse import urlparse, parse_qs
    qs = parse_qs(urlparse(handler.path).query)
    name = (qs.get('name') or [''])[0]
    gw = parent.gateway if parent else None
    eng = getattr(gw, 'manager_engine', None) if gw else None
    content = eng.read_doc(name) if eng else None
    if content is None:
        handler.send_response(404)
        handler.end_headers()
        return
    body = content.encode()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/plain; charset=utf-8')
        handler.send_header('Cache-Control', 'no-cache')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass


def handle_manager_view(handler, parent):
    """GET /manager/view?doc=constitution|hourly|daily  — read-only rendered page"""
    import json as json_mod
    from urllib.parse import urlparse, parse_qs
    qs = parse_qs(urlparse(handler.path).query)
    doc = (qs.get('doc') or [''])[0]
    titles = {'constitution': 'System Manifest', 'hourly': 'Hourly Tasks', 'daily': 'Daily Tasks'}
    title = titles.get(doc, doc)
    gw = parent.gateway if parent else None
    eng = getattr(gw, 'manager_engine', None) if gw else None
    content = eng.read_doc(doc) if eng else None
    if content is None:
        handler.send_response(404)
        handler.end_headers()
        return
    import html as html_mod
    # Very light markdown → HTML: headings, bold, code, lists, horizontal rules
    def md_to_html(text):
        import re
        lines = text.split('\n')
        out = []
        in_code = False
        for line in lines:
            if line.startswith('```'):
                if in_code:
                    out.append('</code></pre>')
                    in_code = False
                else:
                    out.append('<pre><code>')
                    in_code = True
                continue
            if in_code:
                out.append(html_mod.escape(line))
                continue
            esc = html_mod.escape(line)
            if re.match(r'^### ', line):
                out.append(f'<h3>{html_mod.escape(line[4:])}</h3>')
            elif re.match(r'^## ', line):
                out.append(f'<h2>{html_mod.escape(line[3:])}</h2>')
            elif re.match(r'^# ', line):
                out.append(f'<h1>{html_mod.escape(line[2:])}</h1>')
            elif re.match(r'^---+$', line):
                out.append('<hr>')
            elif re.match(r'^\d+\.', line) or line.startswith('- ') or line.startswith('* '):
                inner = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', esc)
                inner = re.sub(r'`(.+?)`', r'<code>\1</code>', inner)
                out.append(f'<li>{inner}</li>')
            elif line.strip() == '':
                out.append('<br>')
            else:
                inner = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', esc)
                inner = re.sub(r'`(.+?)`', r'<code>\1</code>', inner)
                out.append(f'<p>{inner}</p>')
        if in_code:
            out.append('</code></pre>')
        return '\n'.join(out)
    body_html = md_to_html(content)
    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{title}</title>
<link rel="stylesheet" href="/pages/common.css">
<style>
  body {{ padding: var(--s-4); max-width: 860px; margin: 0 auto; line-height: 1.6; }}
  h1,h2,h3 {{ color: var(--t-accent); margin: var(--s-4) 0 var(--s-2); }}
  h1 {{ font-size: 1.4em; }} h2 {{ font-size: 1.15em; }} h3 {{ font-size: 1em; }}
  p {{ color: var(--t-text); margin: var(--s-1) 0; font-size: var(--f-sm); }}
  li {{ color: var(--t-text); font-size: var(--f-sm); margin: 2px 0; }}
  ul,ol {{ padding-left: 1.4em; margin: var(--s-1) 0; }}
  pre {{ background: var(--t-bg); border: 1px solid var(--t-border); border-radius: var(--r-sm);
        padding: var(--s-2); overflow-x: auto; margin: var(--s-2) 0; }}
  code {{ font-family: monospace; font-size: 0.9em; color: var(--t-accent); }}
  pre code {{ color: var(--t-text); }}
  hr {{ border: none; border-top: 1px solid var(--t-border); margin: var(--s-3) 0; }}
  .toolbar {{ display: flex; gap: var(--s-2); margin-bottom: var(--s-3); }}
</style>
</head>
<body>
<div class="toolbar">
  <a href="/manager/edit?doc={doc}" target="_blank" class="rb rb-sm">Edit</a>
</div>
{body_html}
</body>
</html>"""
    body = html.encode()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/html; charset=utf-8')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass


def handle_manager_edit(handler, parent):
    """GET /manager/edit?doc=constitution|hourly|daily  — editor page"""
    import json as json_mod
    from urllib.parse import urlparse, parse_qs
    qs = parse_qs(urlparse(handler.path).query)
    doc = (qs.get('doc') or [''])[0]
    titles = {'constitution': 'System Manifest', 'hourly': 'Hourly Tasks', 'daily': 'Daily Tasks'}
    title = titles.get(doc, doc)
    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Manager — {title}</title>
<link rel="stylesheet" href="/pages/common.css">
<style>
  body {{ padding: var(--s-4); max-width: 900px; margin: 0 auto; }}
  h2 {{ color: var(--t-accent); margin-bottom: var(--s-3); }}
  textarea {{ width: 100%; height: calc(100vh - 160px); box-sizing: border-box;
              font-family: monospace; font-size: 13px; resize: vertical;
              background: var(--t-panel); color: var(--t-text);
              border: 1px solid var(--t-border); border-radius: var(--r-sm);
              padding: var(--s-2); }}
  .toolbar {{ display: flex; gap: var(--s-2); align-items: center; margin-bottom: var(--s-2); }}
  .st-line {{ font-size: var(--f-xs); color: var(--t-text-dim); }}
  .st-line.ok {{ color: var(--t-ok); }}
  .st-line.err {{ color: var(--t-err); }}
</style>
</head>
<body>
<h2>{title}</h2>
<div class="toolbar">
  <button class="rb" onclick="save()">Save</button>
  <span id="status" class="st-line"></span>
</div>
<textarea id="editor" spellcheck="false"></textarea>
<script>
fetch('/manager/doc?name={doc}').then(r=>r.text()).then(t=>{{
  document.getElementById('editor').value = t;
}});
function save() {{
  var st = document.getElementById('status');
  st.textContent = 'Saving...'; st.className = 'st-line';
  fetch('/manager/save', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{doc: '{doc}', content: document.getElementById('editor').value}})
  }}).then(r=>r.json()).then(d=>{{
    if (d.ok) {{ st.textContent = 'Saved'; st.className = 'st-line ok'; }}
    else       {{ st.textContent = 'Error: ' + (d.error||'unknown'); st.className = 'st-line err'; }}
    setTimeout(()=>{{ st.textContent=''; st.className='st-line'; }}, 3000);
  }}).catch(e=>{{ st.textContent='Error: '+e; st.className='st-line err'; }});
}}
document.addEventListener('keydown', function(e) {{
  if ((e.ctrlKey || e.metaKey) && e.key === 's') {{ e.preventDefault(); save(); }}
}});
</script>
</body>
</html>"""
    body = html.encode()
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/html; charset=utf-8')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except BrokenPipeError:
        pass


def handle_endpoint_logs(handler, parent):
    """GET /api/endpoint_logs[?name=X&lines=N]

    No params → JSON list of endpoint names that have logs on disk.
    With ?name=X → JSON {name, lines, content} where content is the tail.
    See docs/endpoint_logs_design.md.
    """
    import urllib.parse as _up
    store = parent.gateway.endpoint_log_store if parent.gateway else None
    if store is None:
        try:
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/json')
            handler.end_headers()
            handler.wfile.write(b'{"error":"endpoint log store not enabled"}')
        except BrokenPipeError:
            pass
        return
    qs = _up.urlparse(handler.path).query
    params = _up.parse_qs(qs)
    name = (params.get('name') or [''])[0]
    try:
        n_lines = max(1, min(2000, int((params.get('lines') or ['200'])[0])))
    except ValueError:
        n_lines = 200
    if not name:
        data = {'endpoints': store.endpoint_names()}
    else:
        data = {
            'name': name,
            'lines': n_lines,
            'content': store.tail(name, lines=n_lines),
        }
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(data).encode('utf-8'))
    except BrokenPipeError:
        pass


