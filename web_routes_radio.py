"""POST handlers for radio plugins: D75 / KV4P / CAT / SDR / Packet / Link."""

"""POST route handlers extracted from web_server.py."""

from log_util import log_exc
import json as json_mod
import subprocess
import threading

from cat_client import RadioCATClient


# IC-7100 HF / DSP / FM-squelch panel commands (Phase C). The /ic7100 page
# sends a well-formed JSON payload for each, so handle_ic7100cmd forwards
# them verbatim to the endpoint, which validates in IC7100Plugin.execute().
_IC7100_HF_CMDS = frozenset({
    'split', 'rit', 'xit', 'agc', 'nb', 'nr', 'preamp', 'atten',
    'if_shift', 'filter', 'squelch', 'squelch_type', 'dtcs', 'power',
    'mic_gain', 'af_level', 'data_mode',
})


def handle_d75cmd(handler, parent):
    """POST /d75cmd"""
    length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(length).decode('utf-8')
    result = {'ok': False}
    try:
        data = json_mod.loads(body)
        cmd = data.get('cmd', '')
        args = data.get('args', '')
        gw = parent.gateway

        # Check for D75 link endpoint first (new path)
        _link = getattr(gw, 'link_server', None) if gw else None
        _d75_ep = None
        if _link:
            for ep_name, ep_src in list(gw.link_endpoints.items()):
                if getattr(ep_src, 'plugin_type', None) == 'd75':
                    _d75_ep = ep_name
                    break

        if _d75_ep and _link:
            # Route through Gateway Link endpoint
            if cmd == 'cat':
                _link.send_command_to(_d75_ep, {'cmd': 'cat', 'raw': args})
                result = {'ok': True, 'response': f'sent via link endpoint'}
            elif cmd == 'ptt_hold':
                result = _link_ptt_hold(gw, _link, _d75_ep, data)
            elif cmd == 'ptt':
                # Toggle: check current state from cached endpoint status
                _ptt_now = getattr(gw, '_link_ptt_active', {}).get(_d75_ep, False)
                _link.send_command_to(_d75_ep, {'cmd': 'ptt', 'state': not _ptt_now})
                result = {'ok': True, 'response': f'PTT {"off" if _ptt_now else "on"} via link'}
            elif cmd == 'freq':
                _link.send_command_to(_d75_ep, {'cmd': 'frequency', 'freq': args})
                result = {'ok': True, 'response': f'freq set via link'}
            elif cmd == 'status':
                _link.send_command_to(_d75_ep, {'cmd': 'status'})
                result = {'ok': True, 'response': 'status requested'}
            elif cmd in ('btstart', 'btstop', 'reconnect', 'start_service'):
                # BT lifecycle managed by the remote endpoint — not applicable
                result = {'ok': True, 'response': f'{cmd}: managed by link endpoint'}
            elif cmd == 'mute':
                # Mute the link audio source on the gateway side
                _link_src = None
                for _src_name, _src in getattr(gw, 'link_endpoints', {}).items():
                    if getattr(_src, 'plugin_type', None) == 'd75':
                        _link_src = _src
                        break
                if _link_src:
                    _link_src.muted = not _link_src.muted
                    result = {'ok': True, 'muted': _link_src.muted}
                else:
                    result = {'ok': True, 'response': 'mute toggled'}
            elif cmd == 'vol':
                try:
                    pct = int(args)
                    pct = max(0, min(500, pct))
                    _link.send_command_to(_d75_ep, {'cmd': 'rx_gain', 'gain': pct / 100.0})
                    result = {'ok': True, 'response': f'boost={pct}%'}
                except (ValueError, TypeError):
                    result = {'ok': False, 'error': 'usage: vol 0-500'}
            elif cmd in ('tone', 'shift', 'offset'):
                # High-level FO-modify commands
                _link.send_command_to(_d75_ep, {'cmd': cmd, 'raw': args})
                result = {'ok': True, 'response': f'{cmd} sent via link'}
            else:
                # Pass through as raw CAT
                _link.send_command_to(_d75_ep, {'cmd': 'cat', 'raw': f'{cmd} {args}'.strip()})
                result = {'ok': True, 'response': f'sent via link'}

        else:
            result = {'ok': False, 'error': 'D75 not connected (no link endpoint or plugin)'}
    except Exception as e:
        result = {'ok': False, 'error': str(e)}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(result).encode('utf-8'))
    except BrokenPipeError:
        pass
    return

class _HoldTimer:
    """The gateway's side of hold-to-talk: a dead-man for a key held from a page.

    The page re-sends the key about once a second while the button is held.
    When no keepalive has come for TIMEOUT seconds (tab closed, phone locked,
    network gone, the button release lost) the gateway releases the key
    itself, so a lost "release" costs at most TIMEOUT seconds on air, not
    PTT_TIMEOUT_SECONDS. The IC-7100 endpoint also unkeys by itself at 2.0 s;
    other radios rely on this timer.
    """

    TIMEOUT = 2.5   # pages send a keepalive every 1 s

    def __init__(self, label='IC7100'):
        self.label = label
        self._lock = threading.Lock()
        self._timers = {}     # key (endpoint name) -> threading.Timer
        self._ops = {}        # key -> RLock: one press/release/expiry at a time
        self._released = {}   # key -> ids of the last presses that were let go

    def arm(self, link, ep, release=None):
        """(Re)start the dead-man for `ep`. `release` is called on expiry;
        the default sends a link PTT-off to `ep`."""
        if release is None:
            release = lambda: self.release(link, ep)  # noqa: E731
        with self._lock:
            old = self._timers.get(ep)
            if old:
                old.cancel()
            t = threading.Timer(self.TIMEOUT, self._expired, args=(ep, release))
            t.daemon = True
            t.name = f'{self.label.lower()}-hold'
            self._timers[ep] = t
            t.start()

    def cancel(self, ep):
        with self._lock:
            t = self._timers.pop(ep, None)
        if t:
            t.cancel()
        return t is not None

    def held(self, ep):
        with self._lock:
            return ep in self._timers

    def op(self, ep):
        """Lock for one radio, held from the decision until the command is sent.
        Each request has its own thread: without it a release could go out
        between a press's decision and its key-on, with no dead-man left."""
        with self._lock:
            return self._ops.setdefault(ep, threading.RLock())

    def let_go(self, ep, hold_id):
        """Remember a released press, so its late messages can't key again."""
        if hold_id:
            with self._lock:
                self._released[ep] = (self._released.get(ep, []) + [hold_id])[-16:]

    def was_let_go(self, ep, hold_id):
        with self._lock:
            return bool(hold_id) and hold_id in self._released.get(ep, ())

    def _expired(self, ep, release):
        with self.op(ep):
            with self._lock:
                if self._timers.get(ep) is not threading.current_thread():
                    return            # re-armed or cancelled meanwhile
                self._timers.pop(ep, None)
            print(f"[{self.label}] Hold-to-talk: no keepalive from the page for "
                  f"{self.TIMEOUT:g}s, releasing {ep}", flush=True)
            try:
                release()
            except Exception:
                log_exc()

    @staticmethod
    def release(link, ep):
        try:
            link.send_command_to(ep, {'cmd': 'ptt', 'state': False})
        except Exception:
            log_exc()


_ic7100_hold = _HoldTimer()
_link_hold = _HoldTimer('Link')       # D75, KV4P and other link endpoints
_th9800_hold = _HoldTimer('TH-9800')


def _hold_ptt(timer, key, data, key_on, key_off):
    """One hold-to-talk message from a page: {state, keepalive, hold}.

    Only a press keys the radio. Messages can arrive late or out of order
    (each has its own connection and thread), so:
      * a keepalive only re-arms the dead-man of a key that is still held. After
        a release, a time-out or a network stall it is refused, never keyed;
      * `hold` is the page's id for one press. Once that press was let go,
        nothing else with its id does anything, not even the press itself.
    key_on/key_off return {'ok': bool, 'error': ...}."""
    on, hold_id = bool(data.get('state')), str(data.get('hold') or '')[:64]
    with timer.op(key):
        if not on:
            timer.cancel(key)
            timer.let_go(key, hold_id)
            return {'ptt': False, **key_off()}
        if timer.was_let_go(key, hold_id):
            return {'ok': False, 'ptt': False, 'error': 'already released'}
        held = timer.held(key)
        if data.get('keepalive') and not held:
            return {'ok': False, 'ptt': False,
                    'error': 'transmit stopped: the gateway lost touch with this page. Press again'}
        timer.arm(None, key, release=key_off)   # before the send: a lost reply still expires
        if held:
            return {'ok': True, 'ptt': True}
        result = key_on()
        if not result.get('ok'):
            timer.cancel(key)
        return {'ptt': bool(result.get('ok')), **result}


def _link_ptt_hold(gw, link, ep, data):
    """Hold-to-talk for any link endpoint (D75, KV4P, ...). See _hold_ptt."""
    def key_on():
        if link.send_command_to(ep, {'cmd': 'ptt', 'state': True}):
            return {'ok': True}
        return {'ok': False, 'error': 'the transmit time-out is holding this radio off; let go and press again'}

    def key_off():
        link.send_command_to(ep, {'cmd': 'ptt', 'state': False})
        return {'ok': True}

    return _hold_ptt(_link_hold, ep, data, key_on, key_off)


def _ic7100_ptt_hold(gw, link, ep, data):
    """POST /ic7100cmd {cmd:'ptt_hold', state, keepalive}: hold-to-talk.

    A separate command name on purpose: an older gateway answers "unknown
    cmd" instead of latching the key, and an older endpoint (no ptt_hold in
    its status) is refused here for the same reason.
    """
    status = (getattr(gw, '_link_last_status', {}) or {}).get(ep, {})
    on = bool(data.get('state'))
    if on and not status.get('ptt_hold'):
        return {'ok': False, 'error': 'the IC-7100 endpoint does not support '
                                      'hold-to-talk yet (update it)'}
    if not on:
        _ic7100_hold.cancel(ep)
        result = link.send_command_to_and_wait(
            ep, {'cmd': 'ptt', 'state': False}, timeout=2.0)
        result.setdefault('ptt', False)
        return result
    keepalive = bool(data.get('keepalive'))
    cmd = {'cmd': 'ptt', 'state': True, 'hold': True}
    if keepalive:
        cmd['keepalive'] = True
    _ic7100_hold.arm(link, ep)       # before the send: a lost reply still expires
    result = link.send_command_to_and_wait(ep, cmd, timeout=2.0)
    if not result.get('ok') or result.get('ptt') is False:
        # Not keyed (refused, timed out, or the endpoint already unkeyed):
        # drop the gateway's hold now rather than in TIMEOUT seconds.
        _ic7100_hold.cancel(ep)
        _ic7100_hold.release(link, ep)
        result.setdefault('ptt', False)
    return result


def handle_ic7100cmd(handler, parent):
    """POST /ic7100cmd — dispatch IC-7100 panel commands to the link endpoint."""
    length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(length).decode('utf-8')
    result = {'ok': False}
    try:
        data = json_mod.loads(body)
        cmd = data.get('cmd', '')
        args = data.get('args', '')
        gw = parent.gateway
        _link = getattr(gw, 'link_server', None) if gw else None

        # Locate the IC-7100 endpoint
        _ep = None
        if _link:
            for ep_name, ep_src in list(gw.link_endpoints.items()):
                if getattr(ep_src, 'plugin_type', None) == 'ic7100':
                    _ep = ep_name
                    break

        if not (_ep and _link):
            result = {'ok': False, 'error': 'IC-7100 not connected'}
        elif cmd == 'ptt_hold':
            result = _ic7100_ptt_hold(gw, _link, _ep, data)
        elif cmd == 'ptt':
            # Caller may send explicit state, else toggle from cached
            if 'state' in data:
                _new = bool(data.get('state'))
            else:
                _ptt_now = getattr(gw, '_link_ptt_active', {}).get(_ep, False)
                _new = not _ptt_now
            # Wait for the endpoint ACK so the HTTP response reflects the
            # real plugin result — including TX-interlock refusals, which
            # used to come back as optimistic ok:true while the radio
            # silently refused to key. 2 s is generous (the cmd is ~25 ms
            # with the recent CI-V speedup).
            result = _link.send_command_to_and_wait(
                _ep, {'cmd': 'ptt', 'state': _new}, timeout=2.0)
            if 'ptt' not in result:
                result['ptt'] = _new
        elif cmd == 'freq':
            # Accept MHz as string or float
            try:
                _mhz = float(args)
            except (TypeError, ValueError):
                result = {'ok': False, 'error': 'freq must be a number (MHz)'}
            else:
                # Wait for the endpoint ACK rather than fire-and-forget. The
                # GUI's "single-in-flight" tuner pattern relies on the HTTP
                # POST not resolving until the radio has actually accepted
                # the freq — otherwise rapid knob spins pile up multi-second
                # backlogs because the GUI thinks each send finished
                # instantly. 3 s timeout is generous; a real CI-V freq write
                # is ~150 ms but the poll loop can hold the lock longer.
                result = _link.send_command_to_and_wait(
                    _ep, {'cmd': 'frequency', 'freq': _mhz}, timeout=3.0)
                if 'freq' not in result:
                    result['freq'] = _mhz
        elif cmd == 'mode':
            _mode = data.get('mode', args)
            _filter = data.get('filter')
            _payload = {'cmd': 'mode', 'mode': _mode}
            if _filter is not None:
                _payload['filter'] = int(_filter)
            _link.send_command_to(_ep, _payload)
            result = {'ok': True, 'mode': _mode}
        elif cmd == 'ctcss':
            _payload = {'cmd': 'ctcss'}
            for _k in ('tx_hz', 'rx_hz', 'tx_on', 'rx_on'):
                if _k in data:
                    _payload[_k] = data[_k]
            _link.send_command_to(_ep, _payload)
            result = {'ok': True}
        elif cmd == 'tx_interlock':
            # TX antenna-port safety interlock — enable/disable per port.
            _payload = {'cmd': 'tx_interlock'}
            for _k in ('hf', 'vu'):
                if _k in data:
                    _payload[_k] = bool(data[_k])
            _link.send_command_to(_ep, _payload)
            result = {'ok': True}
        elif cmd in ('rx_gain', 'tx_gain'):
            try:
                _db = float(data.get('db', args))
            except (TypeError, ValueError):
                result = {'ok': False, 'error': f'{cmd} db must be a number'}
            else:
                _link.send_command_to(_ep, {'cmd': cmd, 'db': _db})
                result = {'ok': True, 'db': _db}
        elif cmd == 'mute':
            _src = gw.link_endpoints.get(_ep)
            if _src is not None:
                _src.muted = not _src.muted
                result = {'ok': True, 'muted': _src.muted}
            else:
                result = {'ok': False, 'error': 'audio source missing'}
        elif cmd == 'vol':
            # RX listening volume — gateway-side audio boost on the link
            # source (0-500%, 100 = unity). Applied in LinkAudioSource
            # (sources/network.py).
            _src = gw.link_endpoints.get(_ep)
            if _src is None:
                result = {'ok': False, 'error': 'audio source missing'}
            else:
                try:
                    pct = max(0, min(500, int(data.get('value', 100))))
                except (ValueError, TypeError):
                    result = {'ok': False, 'error': 'vol must be 0-500'}
                else:
                    _src.audio_boost = pct / 100.0
                    result = {'ok': True, 'audio_boost': pct}
        elif cmd == 'cat':
            # Raw CI-V passthrough — args expected as hex string
            _link.send_command_to(_ep, {'cmd': 'cat', 'raw': args})
            result = {'ok': True, 'response': 'cat sent'}
        elif cmd == 'status':
            _link.send_command_to(_ep, {'cmd': 'status'})
            result = {'ok': True, 'response': 'status requested'}
        elif cmd in ('vfo', 'vfo_swap', 'vfo_equalize',
                     'memory_mode', 'memory_select', 'call_channel',
                     'memory_write', 'memory_clear', 'memory_to_vfo',
                     'memory_read'):
            # Forward verbatim — the plugin's execute() reads the right keys
            # (vfo, band, channel, on, ...). Wait for the endpoint's actual
            # result so callers see real ok/NG instead of optimistic ok:true.
            result = _link.send_command_to_and_wait(_ep, data)
        elif cmd in _IC7100_HF_CMDS:
            # HF / DSP / FM-squelch panel — the GUI payload already carries
            # the right keys (on/hz/mode/level/stage/idx/pct/type/code/...);
            # forward it verbatim. Wait for the endpoint's actual result.
            result = _link.send_command_to_and_wait(_ep, data)
        else:
            result = {'ok': False, 'error': f'unknown cmd: {cmd}'}
    except Exception as e:
        result = {'ok': False, 'error': str(e)}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(result).encode('utf-8'))
    except BrokenPipeError:
        pass
    return


def handle_kv4pcmd(handler, parent):
    """POST /kv4pcmd"""
    length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(length).decode('utf-8')
    result = {'ok': False, 'error': 'KV4P plugin not available'}
    try:
        data = json_mod.loads(body)
        gw = parent.gateway
        from kv4p_endpoints import execute as _kv4p_execute, find_endpoint, first_endpoint_name
        instance = data.get('instance') or ''
        ep_name = (f'kv4p-{instance}' if instance else first_endpoint_name(gw))
        _ep_src = find_endpoint(gw, instance) if instance else find_endpoint(gw, None)
        cached_status = (getattr(gw, '_link_last_status', {}) or {}).get(ep_name, {}) if ep_name else {}

        def _send(payload):
            return _kv4p_execute(gw, payload, instance=instance or None)

        if _ep_src:
            cmd = data.get('cmd', '')
            args = data.get('args', '')

            def _as_float(s, field):
                if s is None or str(s).strip() == '':
                    raise ValueError(f"{field} required (got empty value)")
                try:
                    return float(str(s).strip())
                except ValueError:
                    raise ValueError(f"{field} must be a number (use dot decimal, e.g. 147.500)")

            def _as_int(s, field):
                if s is None or str(s).strip() == '':
                    raise ValueError(f"{field} required (got empty value)")
                try:
                    return int(float(str(s).strip()))
                except ValueError:
                    raise ValueError(f"{field} must be an integer")

            # Map web UI command format to plugin execute format
            if cmd == 'freq':
                try:
                    freq_val = _as_float(args, 'frequency')
                    result = _send({'cmd': 'freq', 'frequency': freq_val})
                except ValueError as ve:
                    result = {'ok': False, 'error': str(ve)}
            elif cmd == 'txfreq':
                try:
                    tx_freq_val = _as_float(args, 'tx_frequency')
                    # Only include RX frequency if we have a valid cached value.
                    # Otherwise let the plugin use its current RX freq.
                    cmd_dict = {'cmd': 'freq', 'tx_frequency': tx_freq_val}
                    try:
                        current_rx = float(cached_status.get('frequency', 0))
                        if current_rx > 0:
                            cmd_dict['frequency'] = current_rx
                    except (TypeError, ValueError):
                        pass
                    result = _send(cmd_dict)
                except ValueError as ve:
                    result = {'ok': False, 'error': str(ve)}
            elif cmd == 'squelch':
                result = _send({'cmd': 'squelch',
                                'level': _as_int(args, 'squelch level')})
            elif cmd == 'ctcss':
                _ctcss_hz = ["67.0","71.9","74.4","77.0","79.7","82.5","85.4","88.5",
                    "91.5","94.8","97.4","100.0","103.5","107.2","110.9","114.8","118.8","123.0",
                    "127.3","131.8","136.5","141.3","146.2","151.4","156.7","162.2","167.9",
                    "173.8","179.9","186.2","192.8","203.5","210.7","218.1","225.7","233.6","241.8","250.3"]
                def _hz_to_code(s):
                    s = str(s).strip()
                    if s == '0' or s.lower() in ('none', ''):
                        return 0
                    try:
                        return _ctcss_hz.index(s) + 1
                    except ValueError:
                        return int(float(s))
                parts = str(args).split()
                tx = _hz_to_code(parts[0]) if len(parts) > 0 else 0
                rx = _hz_to_code(parts[1]) if len(parts) > 1 else tx
                result = _send({'cmd': 'ctcss', 'tx': tx, 'rx': rx})
            elif cmd == 'bandwidth':
                result = _send({'cmd': 'bandwidth',
                                'wide': str(args).lower() in ('1', 'wide', 'true')})
            elif cmd == 'power':
                result = _send({'cmd': 'power',
                                'high': str(args).lower() in ('1', 'high', 'true', 'h')})
            elif cmd == 'ptt_hold' and getattr(gw, 'link_server', None):
                # The registered name (endpoints may strip 'hf': 'kv4p-v').
                _name = next((n for n, s in list(gw.link_endpoints.items()) if s is _ep_src), ep_name)
                result = _link_ptt_hold(gw, gw.link_server, _name, data)
            elif cmd == 'ptt':
                current_tx = bool(cached_status.get('transmitting', False))
                result = _send({'cmd': 'ptt',
                                'state': bool(data.get('state', not current_tx))})
            elif cmd == 'smeter':
                # smeter toggle now lives in plugin.execute()
                result = _send({'cmd': 'status'})  # forces a status refresh
            elif cmd == 'vol':
                result = _send({'cmd': 'boost',
                                'value': _as_int(args, 'volume') / 100.0})
            elif cmd == 'testtone':
                result = _send({'cmd': 'testtone',
                                'frequency': float(args) if args else 440})
            elif cmd == 'record':
                result = _send({'cmd': 'capture'})
            elif cmd == 'reconnect':
                result = _send({'cmd': 'reconnect'})
            else:
                result = _send(data)
        elif data.get('cmd') == 'reconnect' and parent.gateway:
            # KV4P is endpoint-hosted now — to force a reconnect, restart the
            # supervised loopback endpoint. The supervisor will respawn it
            # and the plugin will re-open the USB serial port.
            try:
                gw = parent.gateway
                from kv4p_endpoints import first_endpoint_name as _firstname
                name = _firstname(gw)
                if not name:
                    name = 'kv4p-v'  # default supervisor name (post-rename)
                if gw.process_supervisor:
                    gw.process_supervisor.restart(name)
                    result = {'ok': True, 'response': f'Restarted endpoint {name}'}
                else:
                    result = {'ok': False, 'error': 'process supervisor not available'}
            except Exception as e:
                result = {'ok': False, 'error': str(e)}
    except Exception as e:
        result = {'ok': False, 'error': str(e)}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(result).encode('utf-8'))
    except BrokenPipeError:
        pass
    return

def handle_linkcmd(handler, parent):
    """POST /linkcmd"""
    length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(length).decode('utf-8')
    result = {'ok': False}
    try:
        data = json_mod.loads(body)
        gw = parent.gateway
        endpoint_name = data.get('endpoint', '')
        if not endpoint_name:
            result = {'ok': False, 'error': 'missing endpoint name'}
        elif not gw or not gw.link_server:
            result = {'ok': False, 'error': 'link server not running'}
        elif (endpoint_name not in gw.link_endpoints
              and endpoint_name not in getattr(gw, 'link_displays', {})):
            result = {'ok': False, 'error': f'endpoint not connected: {endpoint_name}'}
        else:
            cmd_name = data.get('cmd', '')
            # Mark that we're waiting for a fresh status (don't clear existing)
            _prev_status = gw._link_last_status.get(endpoint_name, {})
            _prev_uptime = _prev_status.get('uptime', -1)
            if cmd_name == 'ptt' and 'state' not in data:
                # The time-out timer only runs for commands that say which way.
                data['state'] = not gw._link_ptt_active.get(endpoint_name, False)
            data.pop('owner', None)
            if cmd_name == 'ptt_hold':
                result = _link_ptt_hold(gw, gw.link_server, endpoint_name, data)
            else:
                gw.link_server.send_command_to(endpoint_name, data)
            if cmd_name == 'ptt_hold':
                pass
            elif cmd_name == 'status':
                import time as _time
                for _ in range(10):  # 1 second max
                    _time.sleep(0.1)
                    _cur = gw._link_last_status.get(endpoint_name, {})
                    if _cur and _cur.get('uptime', -1) != _prev_uptime:
                        break  # new status arrived
                result = {'ok': True, 'status': gw._link_last_status.get(endpoint_name, {})}
            else:
                result = {'ok': True, 'sent': data}
    except Exception as e:
        result = {'ok': False, 'error': str(e)}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(result).encode('utf-8'))
    except BrokenPipeError:
        pass
    return

def _release_th9800(gw):
    """Unkey before taking the CAT link away; afterwards the unkey can't arrive."""
    th = getattr(gw, 'th9800_plugin', None)
    if th is not None and th.ptt_active:
        th._set_ptt(False)


def handle_catcmd(handler, parent):
    """POST /catcmd"""
    length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(length).decode('utf-8')
    result = {'ok': False}
    try:
        data = json_mod.loads(body)
        cmd = data.get('cmd', '')
        gw = parent.gateway
        if cmd == 'SET_TX_RADIO' and gw:
            radio = data.get('radio', '').lower()
            if radio in ('th9800', 'd75', 'kv4p'):
                if gw.ptt_active:
                    gw.manual_ptt_mode = False
                    gw.set_ptt_state(False)
                gw.config.TX_RADIO = radio
                result = {'ok': True, 'radio': radio}
            else:
                result = {'ok': False, 'error': 'unknown radio'}
        elif cmd == 'GET_TX_RADIO' and gw:
            result = {'ok': True, 'radio': str(gw.config.TX_RADIO).lower()}
        elif cmd == 'CAT_DISCONNECT' and gw and gw.cat_client:
            _release_th9800(gw)
            gw.cat_client._stop = True
            gw.cat_client.close()
            gw.cat_client = None
            print("\n  [CAT] Disconnected via web")
            result = {'ok': True}
        elif cmd == 'SERIAL_DISCONNECT' and gw and gw.cat_client:
            _release_th9800(gw)
            gw.cat_client._open_serial = False      # on purpose: leave it closed
            gw.cat_client._pause_drain()
            try:
                resp = gw.cat_client._send_cmd("!serial disconnect")
            finally:
                gw.cat_client._drain_paused = False
            if resp and 'disconnected' in resp:
                gw.cat_client._serial_connected = False
            print(f"\n  [CAT] Serial disconnect: {resp}")
            result = {'ok': resp and 'disconnected' in resp, 'status': resp or ''}
        elif cmd == 'SERIAL_CONNECT' and gw and gw.cat_client:
            resp = gw.cat_client.open_serial()      # ~4 s
            print(f"\n  [CAT] Serial connect: {resp}")
            result = {'ok': gw.cat_client._serial_connected,
                      'status': resp or 'no reply from the CAT server'}
        elif cmd == 'SETUP_RADIO' and gw and gw.cat_client:
            # Run setup_radio (channels, volume, power) from config
            cat = gw.cat_client
            try:
                cat.setup_radio(gw.config)
                result = {'ok': True, 'status': 'setup complete'}
            except Exception as e:
                print(f"\n  [CAT] Setup error: {e}")
                result = {'ok': False, 'status': str(e)}
        elif cmd == 'SERIAL_STATUS' and gw and gw.cat_client:
            resp = gw.cat_client._send_cmd("!serial status")
            result = {'ok': True, 'status': resp or 'unknown'}
        elif cmd == 'MIC_PTT_HOLD' and gw:
            # Hold-to-talk from the page: same key path as MIC_PTT, plus the
            # dead-man that unkeys when the page stops sending keepalives.
            _th = getattr(gw, 'th9800_plugin', None)
            if _th is None:
                result = {'ok': False, 'error': 'TH-9800 is not running'}
            else:
                def _key_on():
                    r = _th.execute({'cmd': 'ptt', 'state': True})
                    if r.get('error') and _th._ptt_active:
                        _th._set_ptt(False)
                    return {'ok': bool(r.get('ok')), **({'error': r['error']} if r.get('error') else {})}

                def _key_off():
                    r = _th.execute({'cmd': 'ptt', 'state': False})
                    return {'ok': bool(r.get('ok')), **({'error': r['error']} if r.get('error') else {})}

                result = _hold_ptt(_th9800_hold, 'th9800', data, _key_on, _key_off)
                result['ptt'] = _th.ptt_view()
        elif cmd == 'MIC_PTT' and gw:
            # Key/unkey TH-9800 via configured PTT_METHOD, regardless of TX_RADIO.
            # The page says which state it wants. Without one (an old page) flip
            # what the plugin really has, never a private flag: that drifted
            # whenever a bus, the time-out or a failure changed PTT.
            _th = getattr(gw, 'th9800_plugin', None)
            if _th is None:
                result = {'ok': False, 'error': 'TH-9800 is not running'}
            else:
                state = data.get('state')
                state = (not _th.ptt_active) if state is None else bool(state)
                r = _th.execute({'cmd': 'ptt', 'state': state})
                err = r.get('error')
                if state and err and _th._ptt_active:
                    _th._set_ptt(False)     # nobody is left holding a failed key
                result = {'ok': r['ok'], 'ptt': _th.ptt_view()}
                if err:
                    result['error'] = err
        elif (cmd == 'TOGGLE_RTS' and gw and getattr(gw, 'th9800_plugin', None)
                and gw.th9800_plugin.ptt_active):
            result = {'ok': False, 'error': 'Transmitting: release PTT before switching RTS'}
        elif cmd == 'CAT_RECONNECT' and gw:
            _release_th9800(gw)
            if gw.cat_client:
                ok = gw.cat_client.reconnect()
                print(f"\n  [CAT] Reconnected via web: {'ok' if ok else 'failed'}")
                result = {'ok': ok}
            else:
                # Create fresh client
                host = str(gw.config.CAT_HOST)
                port = int(gw.config.CAT_PORT)
                pw = str(gw.config.CAT_PASSWORD or '')
                cat = RadioCATClient(host, port, pw)
                if cat.connect():
                    cat.start_background_drain()
                    gw.cat_client = cat
                    # The plugin keys through its own reference; left on the
                    # closed client, PTT stayed dead after a reconnect.
                    if getattr(gw, 'th9800_plugin', None):
                        gw.th9800_plugin._cat_client = cat
                    print("\n  [CAT] Connected via web")
                    result = {'ok': True}
                else:
                    print("\n  [CAT] Connect failed via web")
                    result = {'ok': False, 'error': 'Connection failed'}
        elif cmd and gw and gw.cat_client:
            cat = gw.cat_client
            if cmd == 'VOL_LEFT':
                ret = cat.send_web_volume(cat.LEFT, data.get('value', 50))
                result = {'ok': False, 'error': ret} if ret == 'serial not connected' else {'ok': True}
            elif cmd == 'VOL_RIGHT':
                ret = cat.send_web_volume(cat.RIGHT, data.get('value', 50))
                result = {'ok': False, 'error': ret} if ret == 'serial not connected' else {'ok': True}
            elif cmd == 'SQ_LEFT':
                ret = cat.send_web_squelch(cat.LEFT, data.get('value', 25))
                result = {'ok': False, 'error': ret} if ret == 'serial not connected' else {'ok': True}
            elif cmd == 'SQ_RIGHT':
                ret = cat.send_web_squelch(cat.RIGHT, data.get('value', 25))
                result = {'ok': False, 'error': ret} if ret == 'serial not connected' else {'ok': True}
            else:
                ret = cat.send_web_command(cmd)
                if isinstance(ret, str):
                    if 'serial not connected' in ret:
                        cat._serial_connected = False
                    result = {'ok': False, 'error': ret}
                else:
                    result = {'ok': bool(ret)}
    except Exception as e:
        result = {'ok': False, 'error': str(e)}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(result).encode('utf-8'))
    except BrokenPipeError:
        pass
    return

def handle_sdrcmd(handler, parent):
    """POST /sdrcmd"""
    length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(length).decode('utf-8')
    result = {'ok': False, 'error': 'SDR plugin not available'}
    try:
        data = json_mod.loads(body)
        _sdr_p = getattr(parent.gateway, 'sdr_plugin', None) if parent.gateway else None
        if _sdr_p:
            result = _sdr_p.execute(data)
    except Exception as e:
        result = {'ok': False, 'error': str(e)}
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json_mod.dumps(result).encode('utf-8'))
    except BrokenPipeError:
        pass
    return

def handle_packet_cmd(handler, parent):
    """POST /packet/* — dispatch packet radio commands."""
    import json as _json
    path = handler.path.split('?')[0]
    action = path.replace('/packet/', '')

    try:
        length = int(handler.headers.get('Content-Length', 0))
        body = handler.rfile.read(length) if length > 0 else b'{}'
        data = _json.loads(body) if body else {}
    except Exception:
        data = {}

    gw = parent.gateway if parent else None
    result = {"ok": False, "error": "packet plugin not available"}

    if gw and gw.packet_plugin:
        pp = gw.packet_plugin
        if action == 'mode':
            result = pp.execute({'cmd': 'set_mode', 'mode': data.get('mode', 'idle')})
        elif action == 'aprs_beacon':
            result = pp.execute({'cmd': 'aprs_beacon'})
        elif action == 'aprs_send':
            result = pp.execute({'cmd': 'aprs_send', 'to': data.get('to', ''), 'message': data.get('message', '')})
        elif action == 'bbs_connect':
            result = pp.execute({'cmd': 'bbs_connect', 'callsign': data.get('callsign', '')})
        elif action == 'bbs_disconnect':
            result = pp.execute({'cmd': 'bbs_disconnect'})
        elif action == 'bbs_send':
            result = pp.execute({'cmd': 'bbs_send', 'text': data.get('text', '')})
        elif action == 'force_audio':
            result = pp.execute({'cmd': 'force_audio'})
        elif action == 'setendpoint':
            new_name = data.get('name', '')
            resolved = pp.set_endpoint_pref(new_name)
            result = {"ok": True, "endpoint_pref": pp._endpoint_pref, "endpoint_active": resolved}
        elif action == 'winlink/compose':
            result = _winlink_compose(data)
        elif action == 'winlink/connect':
            result = _winlink_connect(data, gw=parent.gateway)
        else:
            result = {"ok": False, "error": f"unknown action: {action}"}

    resp = _json.dumps(result).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(resp)))
    handler.end_headers()
    handler.wfile.write(resp)


# ── Helpers for handle_packet_cmd ─────────────────────────

def _winlink_compose(data):
    """Queue a Winlink message via Pat CLI."""
    import shutil
    pat = shutil.which('pat')
    if not pat:
        return {"ok": False, "error": "pat not installed"}
    to = data.get('to', '').strip()
    cc = data.get('cc', '').strip()
    subject = data.get('subject', '').strip()
    body = data.get('body', '')
    if not to or not subject:
        return {"ok": False, "error": "to and subject required"}
    cmd = [pat, 'compose', '-s', subject]
    if cc:
        cmd += ['-c', cc]
    cmd.append(to)
    try:
        proc = subprocess.run(cmd, input=body.encode(), capture_output=True, timeout=10)
        if proc.returncode == 0:
            return {"ok": True}
        return {"ok": False, "error": proc.stderr.decode().strip() or f"exit code {proc.returncode}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _winlink_tune_endpoint(freq_mhz: float, gw) -> dict:
    """Send a tune command to the currently-selected packet endpoint.

    ``gw`` is the live RadioGateway instance — must not be confused with
    the Winlink RMS-gateway callsign that lives next to this call in
    ``_winlink_connect``. The earlier name ``gateway`` was a foot-gun;
    keep them lexically distinct.

    Returns a dict with:
      * ``ok``: True if the endpoint ACKed or the tune was skipped without
        error; False only when a tune was attempted and rejected.
      * ``log``: a single multi-line string for the connect-log panel,
        regardless of outcome.

    Skip cases (logged but considered ok):
      * No gateway runtime (called outside a live process).
      * No packet plugin / no active packet endpoint.
      * Endpoint doesn't expose the 'frequency' capability — operator
        is expected to have tuned manually.

    Real failures:
      * Endpoint NAKs the tune (link send_command_to_and_wait returns
        ok=False) — the connect proceeds anyway because the operator
        might be on the right freq already, but the warning is in the log.
    """
    if gw is None:
        return {'ok': True, 'log': f'Auto-tune requested ({freq_mhz} MHz) — '
                                    'gateway reference unavailable; skipping'}
    plugin = getattr(gw, 'packet_plugin', None)
    if plugin is None or not hasattr(plugin, '_find_endpoint'):
        return {'ok': True, 'log': f'Auto-tune ({freq_mhz} MHz) — '
                                    'no packet plugin; skipping'}
    endpoint_name = plugin._find_endpoint()
    if not endpoint_name:
        return {'ok': True, 'log': f'Auto-tune ({freq_mhz} MHz) — '
                                    'no active packet endpoint; skipping'}
    link_endpoints = getattr(gw, 'link_endpoints', {}) or {}
    ep_source = link_endpoints.get(endpoint_name)
    caps = getattr(ep_source, '_endpoint_caps', {}) or {}
    if not caps.get('frequency'):
        return {'ok': True, 'log': f"Auto-tune ({freq_mhz} MHz) — endpoint "
                                    f"{endpoint_name!r} doesn't expose "
                                    "'frequency' capability; tune manually"}
    link_server = getattr(gw, 'link_server', None)
    if link_server is None or not hasattr(link_server, 'send_command_to_and_wait'):
        return {'ok': True, 'log': f'Auto-tune ({freq_mhz} MHz) — '
                                    'link server unavailable; skipping'}
    # Different endpoint plugins use different key names for the same
    # MHz float — IC-7100 reads ``freq``, the example template documents
    # ``freq_mhz``. Send both so a single command works against either
    # convention without the dispatcher needing to know about each plugin.
    cmd = {'cmd': 'frequency', 'freq': freq_mhz, 'freq_mhz': freq_mhz}
    result = link_server.send_command_to_and_wait(endpoint_name, cmd, timeout=5.0)
    if not result.get('ok'):
        return {'ok': False,
                'log': f'Auto-tune failed: {result.get("error", "no ACK")} '
                       f'— proceeding anyway, operator should verify dial'}
    log_lines = [f'Tuned {endpoint_name} to {freq_mhz} MHz']

    # Endpoints that own their TNC (IC-7100) need explicit FM-D switching:
    # 1200 baud AFSK only modulates correctly out of the FM stage with
    # DATA mode engaged. AIOC-style endpoints (TH-9800, FTM, KV4P, D75)
    # don't have a separate data mode — they're AFSK-on-FM by hardware
    # design — so we skip those three commands for them.
    if caps.get('packet_local_tnc'):
        m = link_server.send_command_to_and_wait(
            endpoint_name, {'cmd': 'mode', 'mode': 'FM', 'filter': 1},
            timeout=5.0)
        if m.get('ok'):
            log_lines.append(f'Set {endpoint_name} to FM mode')
        else:
            log_lines.append(f'FM mode set failed: {m.get("error", "no ACK")}')
        d = link_server.send_command_to_and_wait(
            endpoint_name, {'cmd': 'data_mode', 'on': True},
            timeout=5.0)
        if d.get('ok'):
            log_lines.append(f'Engaged FM-D (DATA mode) on {endpoint_name}')
        else:
            log_lines.append(f'FM-D engage failed: {d.get("error", "no ACK")}')
        # Force a known TX power level for packet. IC-7100's per-band
        # power can drift to near-0% across menu pages and the
        # front-panel knob doesn't always restore it — the PO meter
        # reads dead even though TX is engaged. 25% is a safe default
        # for a packet session (≈12W on VHF/UHF); tune via
        # PACKET_TX_POWER_PCT in gateway_config.txt.
        power_pct = 25
        try:
            import web_server as _ws
            cfg = getattr(getattr(_ws, '_gateway_instance', gw), 'config', None)
            if cfg is None:
                cfg = getattr(gw, 'config', None)
            if cfg is not None:
                power_pct = int(cfg.PACKET_TX_POWER_PCT)
        except Exception:
            log_exc()
        p = link_server.send_command_to_and_wait(
            endpoint_name, {'cmd': 'power', 'pct': power_pct},
            timeout=5.0)
        if p.get('ok'):
            log_lines.append(f'Set {endpoint_name} TX power to {power_pct}%')
        else:
            log_lines.append(f'TX power set failed: {p.get("error", "no ACK")}')
    return {'ok': True, 'log': '\n'.join(log_lines)}


# Winlink session log. Module-level init matters: /packet/winlink/log does
# `from web_routes_radio import _winlink_log`, which raised ImportError on
# every poll until the first connect of the process created the global.
_winlink_log = ''


def _winlink_connect(data, gw=None):
    """Connect to a Winlink gateway via Pat CLI + AGW.

    If the request includes a numeric ``freq`` (MHz), first ask the active
    packet endpoint to tune to it. Failure to tune doesn't abort the
    connect — the operator may have already manually tuned, and a stale
    endpoint capability list shouldn't block a working session. Tune
    attempts are logged.

    The arg is ``gw`` (RadioGateway instance) — the older name ``gateway``
    collided with the local that holds the Winlink RMS-gateway callsign
    from the POST body. Keeping them as distinct names prevents silent
    shadowing.
    """
    global _winlink_log
    import shutil, threading
    pat = shutil.which('pat')
    if not pat:
        return {"ok": False, "error": "pat not installed"}
    gateway = data.get('gateway', '').strip()
    if not gateway:
        return {"ok": False, "error": "gateway callsign required"}
    _winlink_log = f"Connecting to {gateway}...\n"
    # Optional auto-tune. Freq comes from the UI's selected dropdown
    # option (data-freq attribute, parsed to float). If the active packet
    # endpoint doesn't expose the 'frequency' capability we log and skip.
    try:
        freq_mhz = float(data.get('freq')) if data.get('freq') else None
    except (TypeError, ValueError):
        freq_mhz = None
    if freq_mhz:
        tune_result = _winlink_tune_endpoint(freq_mhz, gw=gw)
        _winlink_log += tune_result['log'] + '\n'
    try:
        proc = subprocess.Popen(
            [pat, 'connect', f'ax25+agwpe:///{gateway}'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)
        # Read output line-by-line into shared buffer
        def _reader():
            global _winlink_log
            for line in proc.stdout:
                text = line.decode('utf-8', errors='replace').rstrip()
                if text:
                    _winlink_log += text + '\n'
            proc.wait()
        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=180)
        if proc.poll() is None:
            proc.kill()
            _winlink_log += '\n[TIMEOUT — killed after 180s]\n'
            return {"ok": False, "error": "timeout (180s)"}
        if proc.returncode == 0:
            _winlink_log += '\nSync complete.\n'
            return {"ok": True, "result": "sync complete"}
        _winlink_log += f'\nExit code: {proc.returncode}\n'
        return {"ok": False, "error": f"exit code {proc.returncode}"}
    except Exception as e:
        _winlink_log += f'\nError: {e}\n'
        return {"ok": False, "error": str(e)}
