#!/usr/bin/env python3
"""Web configuration and dashboard server for radio-gateway."""

import os
import time
import threading as _thr

import config_schema
from gateway_link import ws_encode, WS_OP_BINARY
from log_util import log_exc
from queue import Full as _queue_full

# ============================================================================
# WEB CONFIGURATION UI
# ============================================================================

from web.sysinfo import _SysinfoMixin
from web.desk_cmds import _DeskCmdsMixin
from web.routing_cmds import _RoutingCmdsMixin
from web.certs import _CertsMixin
from web.config_form import _ConfigFormMixin
from web.routing_status import _RoutingStatusMixin
from web.handler import GatewayRequestHandler, ThreadedServer


class WebConfigServer(_SysinfoMixin, _RoutingCmdsMixin, _RoutingStatusMixin, _DeskCmdsMixin,
                      _CertsMixin, _ConfigFormMixin):
    """The gateway's web server: dashboard, config editor, API, WebSockets.

    Runs Python's built-in http.server on a daemon thread. Request routing
    lives in web/handler.py; this class holds the shared state the route
    functions use (gateway, MP3 stream encoder, config load/save) plus
    behaviour mixed in from web/sysinfo.py, web/routing_cmds.py,
    web/routing_status.py, web/desk_cmds.py, web/certs.py and
    web/config_form.py (the /config form and the config file writer).
    """

    # Keys whose values are never sent to the browser (see
    # config_schema.secret_keys: matched by name, so new secrets are covered).
    _SENSITIVE_KEYS = frozenset(config_schema.secret_keys())


    def __init__(self, config, gateway=None):
        self.config = config
        self.gateway = gateway
        self._server = None
        self._thread = None
        self._defaults = getattr(config, '_defaults', {})
        self._stream_subscribers = []  # list of events for audio stream listeners
        self._stream_events = []      # events to notify listeners of new data
        self._stream_lock = _thr.Lock()
        self._mp3_buffer = []         # shared ring buffer of MP3 chunks
        self._mp3_seq = 0             # sequence number of next append
        self._encoder_proc = None     # shared FFmpeg process
        self._encoder_stdin = None    # stdin pipe for encoder (O_NONBLOCK)
        self._enc_backlog = b''       # unsent remainder of a partial stdin write
        self._enc_lock = _thr.Lock()  # guards _enc_backlog (audio + silence threads)
        self._last_audio_push = 0     # monotonic time of last real audio
        self.sdr_manager = None       # RTLAirbandManager instance
        self.usbip_manager = None     # USBIPManager instance
        # WebSocket PCM streaming (low-latency)
        self._ws_clients = []         # list of (socket, queue) tuples for WebSocket PCM clients
        self._ws_lock = _thr.Lock()

    # Color themes. The static pages take their palette from common.css
    # ("rig front panel"); /theme sends the theme name, and common.js applies
    # only the ACCENT of a non-default theme, because green/red mean RX/TX
    # everywhere and must not be retinted. The full dicts below still drive
    # the server-rendered pages (_wrap_html, e.g. /config).
    # 'grey' (the default) and 'blue' are the common.css palette.
    _RIG = {'bg': '#1a1d20', 'panel': '#23272b', 'border': '#343a40', 'accent': '#ffb23e',
            'btn': '#2b3035', 'btn_border': '#3e464d', 'btn_hover': '#343a40',
            'btn_active_bg': '#3a3226', 'checkbox': '#ffb23e',
            'panel_hi': '#2c3136', 'border_hi': '#4b545c',
            'text': '#ece7dd', 'text_dim': '#a8a196', 'text_mute': '#847e74',
            'ok': '#63d46f', 'warn': '#ecd651', 'err': '#ff5446'}
    THEMES = {
        'grey':   _RIG,
        'blue':   _RIG,
        'red':    {'bg': '#1a1212', 'panel': '#2e1616', 'border': '#601010', 'accent': '#ff4444',
                   'btn': '#1e0d0d', 'btn_border': '#5c1b1b', 'btn_hover': '#3a1a1a',
                   'btn_active_bg': '#601010', 'checkbox': '#ff4444',
                   'panel_hi': '#3a1a1a', 'border_hi': '#7a1818'},
        'green':  {'bg': '#121a14', 'panel': '#162e1a', 'border': '#0f6020', 'accent': '#2ecc71',
                   'btn': '#0d1e10', 'btn_border': '#1b5c2a', 'btn_hover': '#1a3a20',
                   'btn_active_bg': '#0f6020', 'checkbox': '#2ecc71',
                   'panel_hi': '#1a3a20', 'border_hi': '#18781f'},
        'purple': {'bg': '#1a1226', 'panel': '#261638', 'border': '#3d0f60', 'accent': '#b56eff',
                   'btn': '#160d24', 'btn_border': '#3d1b5c', 'btn_hover': '#2a1a44',
                   'btn_active_bg': '#3d0f60', 'checkbox': '#b56eff',
                   'panel_hi': '#2a1a44', 'border_hi': '#4e1878'},
        'amber':  {'bg': '#1a1710', 'panel': '#2e2616', 'border': '#60480f', 'accent': '#ffb830',
                   'btn': '#1e1a0d', 'btn_border': '#5c481b', 'btn_hover': '#3a301a',
                   'btn_active_bg': '#60480f', 'checkbox': '#ffb830',
                   'panel_hi': '#3a301a', 'border_hi': '#78591c'},
        'teal':   {'bg': '#101a1a', 'panel': '#162e2e', 'border': '#0f6060', 'accent': '#2ed8d8',
                   'btn': '#0d1e1e', 'btn_border': '#1b5c5c', 'btn_hover': '#1a3a3a',
                   'btn_active_bg': '#0f6060', 'checkbox': '#2ed8d8',
                   'panel_hi': '#1a3a3a', 'border_hi': '#187878'},
        'pink':   {'bg': '#1a1018', 'panel': '#2e1628', 'border': '#600f50', 'accent': '#ff69b4',
                   'btn': '#1e0d1a', 'btn_border': '#5c1b4a', 'btn_hover': '#3a1a32',
                   'btn_active_bg': '#600f50', 'checkbox': '#ff69b4',
                   'panel_hi': '#3a1a32', 'border_hi': '#78186a'},
    }

    def _get_theme(self):
        """Return the current theme color dict."""
        name = str(self.config.WEB_THEME).lower().strip()
        return self.THEMES.get(name, self.THEMES['grey'])

    def start(self):
        """Start the HTTP server on a daemon thread."""
        port = int(self.config.WEB_CONFIG_PORT)
        password = str(self.config.WEB_CONFIG_PASSWORD or '')

        # SDR manager: use gateway's sdr_plugin (set after gateway init)
        self.sdr_manager = None  # will be set to gateway.sdr_plugin

        # Initialize USB/IP manager
        if self.config.ENABLE_USBIP:
            try:
                from usbip_manager import USBIPManager
                self.usbip_manager = USBIPManager(self.config)
                self.usbip_manager.start()
            except Exception as e:
                print(f"  [USBIP] Manager init failed: {e}")
                self.usbip_manager = None

        # Bind this server and its auth settings onto a per-server subclass.
        Handler = type('Handler', (GatewayRequestHandler,), {
            'parent': self,
            'username': str(self.config.WEB_CONFIG_USERNAME or 'user'),
            'password': password,
            'extra_users': __import__('web_users').parse(self.config.WEB_EXTRA_USERS),
            'lan_no_login': str(self.config.WEB_LAN_NO_LOGIN).strip().lower() in ('true', '1', 'yes', 'on'),
            'tunnel_allow_open': bool(self.config.WEB_TUNNEL_ALLOW_NO_PASSWORD),
            'allowed_hosts': __import__('web.host_check', fromlist=['x']).parse_allowed(
                f"{self.config.WEB_ALLOWED_HOSTS},{self.config.DDNS_HOSTNAME}"),
            'csp': str(self.config.WEB_CSP or ''),
        })

        try:
            self._server = ThreadedServer(('0.0.0.0', port), Handler)

            # HTTPS: false, self-signed, or letsencrypt
            https_mode = str(self.config.WEB_CONFIG_HTTPS).lower().strip()
            if https_mode in ('true', '1', 'yes', 'self-signed'):
                https_mode = 'self-signed'
            elif https_mode in ('letsencrypt', 'lets-encrypt', 'le'):
                https_mode = 'letsencrypt'
            else:
                https_mode = 'false'

            scheme = 'http'
            if https_mode != 'false':
                import ssl
                cert_file, key_file = self._get_cert(https_mode)
                if cert_file and key_file:
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    ctx.load_cert_chain(cert_file, key_file)
                    # Handshake on the request thread (handler.setup), not in accept().
                    self._server.socket = ctx.wrap_socket(self._server.socket, server_side=True,
                                                          do_handshake_on_connect=False)
                    scheme = 'https'
                else:
                    print(f"  [WebConfig] HTTPS failed, falling back to HTTP")

            self._thread = _thr.Thread(target=self._server.serve_forever,
                                            name='WebConfig', daemon=True)
            self._thread.start()
            print(f"  [WebConfig] Listening on {scheme}://0.0.0.0:{port}/")
            # Optional extras start AFTER the server is serving, each in its
            # own try: a NameError in the cert-renewal starter once took the
            # whole web UI down via the except below.
            if scheme == 'https' and https_mode == 'letsencrypt':
                try:
                    self._start_renewal_thread(cert_file)
                except Exception as e:
                    print(f"  [WebConfig] Cert renewal thread failed to start: {e}")
        except Exception as e:
            print(f"  [WebConfig] Failed to start: {e}")

    def stop(self):
        """Shut down the HTTP server and encoder."""
        self._stop_encoder()
        if self._server:
            try:
                self._server.shutdown()
            except Exception:
                pass

    def push_audio(self, pcm_data):
        """Push PCM audio to the shared MP3 encoder (called after VAD gate)."""
        if self._encoder_stdin:
            self._enc_write(pcm_data)
            self._last_audio_push = time.monotonic()

    def _enc_write(self, data):
        """Non-blocking write to the encoder stdin via the raw fd.

        A wedged ffmpeg must never block the calling audio thread (this
        runs on the audio transmit loop). Partial writes park the remainder
        in a bounded backlog that is flushed FIRST on the next call — the
        remainder must be resumed, never dropped: s16le samples are 2
        bytes, so an odd-length drop would byte-shift every subsequent
        sample into static. While a large backlog stands (encoder stalled),
        new data is dropped whole to keep memory bounded.
        """
        stdin = self._encoder_stdin
        if stdin is None:
            return
        try:
            fd = stdin.fileno()
        except (ValueError, OSError):
            return  # encoder shutting down
        with self._enc_lock:
            buf = self._enc_backlog
            if buf:
                if len(buf) < 65536:
                    buf += data
                # else: stalled — flush backlog only, drop new data whole
            else:
                buf = data
            try:
                while buf:
                    n = os.write(fd, buf)
                    if n <= 0:
                        break
                    buf = buf[n:]
            except BlockingIOError:
                pass  # pipe full — keep remainder for next call
            except (BrokenPipeError, OSError, ValueError):
                buf = b''  # encoder died — reader/watchdog handles restart
            self._enc_backlog = buf

    def push_ws_audio(self, pcm_data):
        """Push raw PCM to WebSocket clients via per-client send queues (non-blocking)."""
        # Pre-build the WebSocket binary frame once for all clients
        frame = ws_encode(WS_OP_BINARY, pcm_data)
        with self._ws_lock:
            for sock, send_q in self._ws_clients:
                try:
                    send_q.put_nowait(frame)
                except _queue_full:
                    pass  # queue full — drop frame rather than block audio loop
                except Exception:
                    log_exc()

    def _start_encoder(self):
        """Start the shared FFmpeg MP3 encoder and reader thread."""
        import subprocess as sp
        if self._encoder_proc:
            return
        try:
            proc = sp.Popen([
                'ffmpeg', '-hide_banner', '-loglevel', 'error',
                '-f', 's16le', '-ar', '48000', '-ac', '1', '-i', 'pipe:0',
                '-c:a', 'libmp3lame', '-b:a', '96k',
                '-flush_packets', '1',
                '-fflags', '+nobuffer',
                '-f', 'mp3', 'pipe:1'
            ], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
            self._encoder_proc = proc
            # Non-blocking stdin: a wedged encoder must never block the
            # audio thread. All writes go through _enc_write (raw fd +
            # bounded backlog).
            import fcntl
            _fd = proc.stdin.fileno()
            _fl = fcntl.fcntl(_fd, fcntl.F_GETFL)
            fcntl.fcntl(_fd, fcntl.F_SETFL, _fl | os.O_NONBLOCK)
            self._enc_backlog = b''
            self._encoder_stdin = proc.stdin
            # Reader thread: reads MP3 from FFmpeg, pushes to ring buffer
            def _reader():
                while proc.poll() is None:
                    data = proc.stdout.read(4096)
                    if not data:
                        break
                    with self._stream_lock:
                        self._mp3_buffer.append(data)
                        self._mp3_seq += 1
                        # Keep ~30 seconds of buffered MP3 (~360KB at 96kbps)
                        while len(self._mp3_buffer) > 90:
                            self._mp3_buffer.pop(0)
                        # Notify all waiting listeners
                        for ev in self._stream_events:
                            ev.set()
            t = _thr.Thread(target=_reader, daemon=True, name='mp3-reader')
            t.start()
            # Feed silence when no real audio is arriving — keeps encoder
            # producing output. Goes through _enc_write like push_audio:
            # stdin is O_NONBLOCK now, and a raw .write() would die on the
            # first BlockingIOError.
            def _silence_feed():
                _silence = b'\x00' * (self.config.AUDIO_CHUNK_SIZE * 2)  # 50 ms
                while proc.poll() is None:
                    time.sleep(0.05)
                    if time.monotonic() - self._last_audio_push > 0.2:
                        self._enc_write(_silence)
            t2 = _thr.Thread(target=_silence_feed, daemon=True, name='mp3-silence')
            t2.start()
            print(f"  [Stream] MP3 encoder started (PID {proc.pid})")
        except FileNotFoundError:
            print(f"  [Stream] FFmpeg not found")
        except Exception as e:
            print(f"  [Stream] Encoder start error: {e}")

    def _stop_encoder(self):
        """Stop the shared FFmpeg encoder."""
        self._encoder_stdin = None
        if self._encoder_proc:
            try:
                self._encoder_proc.stdin.close()
            except Exception:
                pass
            try:
                self._encoder_proc.terminate()
                self._encoder_proc.wait(timeout=3)
            except Exception:
                try:
                    self._encoder_proc.kill()
                except Exception:
                    pass
            self._encoder_proc = None

    def _subscribe_stream(self):
        """Register a new stream listener. Returns (event, seq).

        Starts the shared MP3 encoder on the first subscriber.
        """
        ev = _thr.Event()
        with self._stream_lock:
            first = len(self._stream_subscribers) == 0
            if first:
                self._start_encoder()
            seq = self._mp3_seq  # Start from current sequence number
            self._stream_events.append(ev)
            self._stream_subscribers.append(ev)
        return ev, seq

    def _unsubscribe_stream(self, ev):
        """Remove a stream listener. Stops the encoder when none remain."""
        with self._stream_lock:
            try:
                self._stream_events.remove(ev)
            except ValueError:
                pass
            try:
                self._stream_subscribers.remove(ev)
            except ValueError:
                pass
            last = len(self._stream_subscribers) == 0
        if last:
            self._stop_encoder()


    # ── Routing API ──────────────────────────────────────────────────────


    # ── Routing command dispatch ──────────────────────────────────
    # Each command from the routing UI maps to a _routing_cmd_<name>
    # method below. The dispatcher just loads config, looks up the
    # handler, and calls it. Add a command by writing the method and
    # adding an entry to _ROUTING_CMD_DISPATCH at class level.


