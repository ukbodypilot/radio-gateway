"""HTTP request handler and threaded server for the web UI.

Moved out of WebConfigServer.start(), where both classes used to be
defined inline. See GatewayRequestHandler for how routing works.
"""

import http.server
import os
import socketserver
import sys

import time

from log_util import log_exc
from web import auth_guard

# web_pages/ lives at the repo root, one level up from this package.
_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


_CONTAINER_NETS = None
_CONTAINER_IFACE_PREFIXES = ('docker', 'br-', 'veth', 'cni', 'podman', 'virbr', 'lxc', 'lxd')


def _container_nets():
    """Subnets of this machine's container bridge interfaces, read once from
    `ip -o addr`. Empty if `ip` isn't there."""
    global _CONTAINER_NETS
    if _CONTAINER_NETS is None:
        import ipaddress
        import subprocess
        nets = []
        try:
            out = subprocess.run(['ip', '-o', 'addr', 'show'], capture_output=True,
                                 text=True, timeout=3).stdout
            for line in out.splitlines():
                f = line.split()
                # "5: docker0    inet 172.17.0.1/16 brd ... scope global docker0"
                if len(f) >= 4 and f[2] in ('inet', 'inet6') and \
                        f[1].rstrip(':').startswith(_CONTAINER_IFACE_PREFIXES):
                    try:
                        nets.append(ipaddress.ip_interface(f[3]).network)
                    except ValueError:
                        pass
        except (OSError, subprocess.SubprocessError):
            pass
        _CONTAINER_NETS = tuple(nets)
    return _CONTAINER_NETS


class GatewayRequestHandler(http.server.BaseHTTPRequestHandler):
    """Request handler for the web UI, API and WebSocket endpoints.

    Routing is table-driven: _STATIC_PAGES serves web_pages/ files, and the
    _GET_* / _POST_* tables map a path to 'module:function' in one of the
    web_routes_* modules. Every route function is called as
    fn(request_handler, parent), where parent is the WebConfigServer.

    WebConfigServer.start() subclasses this to bind ``parent`` and
    ``password``; the class attributes here are only placeholders.
    """

    parent = None     # the WebConfigServer this handler serves
    username = 'user'  # WEB_CONFIG_USERNAME
    password = ''     # WEB_CONFIG_PASSWORD; empty means no auth
    tunnel_allow_open = False  # WEB_TUNNEL_ALLOW_NO_PASSWORD
    lan_no_login = False       # WEB_LAN_NO_LOGIN
    allowed_hosts = ()         # WEB_ALLOWED_HOSTS, parsed by host_check.parse_allowed
    csp = ''                   # WEB_CSP: '' = DEFAULT_CSP, 'off', or a policy of your own

    protocol_version = "HTTP/1.1"  # Required for WebSocket upgrade

    # Socket timeout for reading the request line, headers and body, and for
    # writes to a client that stopped reading. A client that went quiet used
    # to hold its thread forever. WebSocket and stream handlers set their own.
    timeout = 60

    # Loose on purpose: the pages use inline scripts and handlers, Leaflet from
    # unpkg, OSM tiles, and the shell frames APP_LINKS on other hosts. blob: is
    # the PCM player's AudioWorklet (shell.js); only our own script can make one,
    # and browsers check a worklet against script-src, not worker-src. What it
    # still stops: scripts from anywhere else, plugins, <base> and form
    # hijacking, and other sites framing the UI (clickjacking /desk or /radio).
    # {ws} becomes this request's own ws:// and wss:// origins.
    DEFAULT_CSP = ("default-src 'self'; "
                   "script-src 'self' 'unsafe-inline' blob: https://unpkg.com; "
                   "style-src 'self' 'unsafe-inline' https://unpkg.com; "
                   "img-src 'self' data: blob: https:; font-src 'self' data:; "
                   "connect-src 'self' {ws}; media-src 'self' blob: data:; "
                   "worker-src 'self' blob:; frame-src 'self' http: https:; "
                   "object-src 'none'; base-uri 'self'; form-action 'self'; "
                   "frame-ancestors 'self'")

    def end_headers(self):
        # For non-WebSocket responses, close connection to avoid
        # HTTP/1.1 keep-alive issues (no Content-Length on dynamic responses)
        if not self._upgrading_ws:
            self.send_header('Connection', 'close')
            self.close_connection = True
            self._security_headers()
        super().end_headers()

    def _security_headers(self):
        """nosniff, framing and CSP on everything the gateway itself serves.
        Proxied apps (Grafana, Family Locator ...) keep their own headers: a
        policy written for these pages would break theirs."""
        if self._proxied or getattr(self, 'headers', None) is None:
            return
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        policy = (self.csp or '').strip()
        if policy.lower() == 'off':
            return
        if not policy:
            host = ''.join(ch for ch in self.headers.get('Host', '') if ch.isalnum() or ch in '.-:[]')
            ws = f'ws://{host} wss://{host}' if host else ''
            policy = self.DEFAULT_CSP.replace('{ws}', ws)
        if 'frame-ancestors' not in (self.csp or ''):
            # A frame-ancestors list of your own in WEB_CSP replaces this.
            self.send_header('X-Frame-Options', 'SAMEORIGIN')
        self.send_header('Content-Security-Policy', policy)

    def setup(self):
        super().setup()
        self._upgrading_ws = False
        self._proxied = False
        # HTTPS: the TLS handshake runs here, on this request's own thread and
        # under the timeout above. It used to run in accept(), on the one
        # thread that takes new connections, so one stalled client blocked
        # everyone (the socket is wrapped with do_handshake_on_connect=False).
        do_hs = getattr(self.connection, 'do_handshake', None)
        if do_hs is not None:
            do_hs()

    def log_message(self, format, *args):
        pass  # Suppress request logging

    # ── Access control ───────────────────────────────────────────
    # _check_access() runs first on every request. In order:
    #   0. Host check (DNS rebinding, web/host_check.py). A Host header that
    #      doesn't name this gateway gets 421, except on the routes below that
    #      are open to everyone anyway (endpoint updates, /ws/link, the Family
    #      Locator user pages), so endpoints that know the gateway by some
    #      other name keep working.
    #   1. Cross-site check (CSRF). A POST or WebSocket upgrade whose Origin
    #      is not this server is refused, and so is a cross-site GET that
    #      isn't a top-level visit to a page. Browsers attach Basic auth
    #      credentials to cross-site requests, so without this any web page
    #      could drive /manager/run, /reboothost or /ws_mic. Requests with no
    #      Origin are not from a browser page (curl, MCP, endpoints) and pass.
    #   2. Endpoint routes. Link endpoints and the Windows client send no
    #      Basic auth, so the update routes (public repo code, signed per
    #      endpoint) and /ws/link (the link server authenticates REGISTER)
    #      are always open.
    #      /metrics is open to this machine (Prometheus scrapes it).
    #   3. No password: open on the LAN, but 403 through the Cloudflare
    #      tunnel unless WEB_TUNNEL_ALLOW_NO_PASSWORD. /ws/link stays open
    #      so tunnel endpoints keep working.
    #   4. WEB_LAN_NO_LOGIN: a client whose own socket address is on the home
    #      network (or Tailscale) gets in without a login. Tunnel traffic arrives
    #      from 127.0.0.1 (cloudflared), so it can never qualify; this machine's
    #      own loopback callers (manager, MCP) still log in as before.
    #   5. Basic auth.

    _ENDPOINT_UPDATE_PATHS = frozenset({
        '/api/endpoint/version', '/api/endpoint/files',
        '/api/winclient/version', '/api/winclient/files',
    })
    _LINK_WS_PATH = '/ws/link'
    # Pages a link on another site may open (Sec-Fetch-Mode: navigate).
    # Anything else fetched cross-site is refused.
    # /family/: Family Locator (proxied); its alert/summary emails link here from Gmail.
    # /tesla/: the Tesla page (proxied); its alert emails may link here.
    # /ring/: the Ring multi-camera timeline (proxied).
    _NAVIGABLE_EXTRA = frozenset({'/config', '/family', '/family/', '/tesla', '/tesla/', '/ring', '/ring/'})
    # Family Locator user pages: /family/v/<secret>/ is a cut-down page for a relative, opened from
    # an email link with no password. The app itself checks the secret, throttles bad ones and only
    # answers that page's own routes; /family/static/ is its public JS/CSS. These skip the gateway
    # login (and may be opened from a link on another site); every other /family/ path keeps it.
    _LOGIN_FREE_PREFIXES = ('/family/v/', '/family/static/')

    def _login_free(self, path):
        low = path.lower()
        return path.startswith(self._LOGIN_FREE_PREFIXES) and '..' not in path and '%2e' not in low

    def _check_access(self):
        path = self.path.split('?', 1)[0]
        if path in self._ENDPOINT_UPDATE_PATHS or path == self._LINK_WS_PATH:
            return self._check_same_origin(path)
        if self._login_free(path):
            return self._check_same_origin(path)
        if not self._check_host():
            return False
        if not self._check_same_origin(path):
            return False
        # Prometheus on the box scrapes /metrics with no credentials.
        if path == '/metrics' and self._from_this_box():
            return True
        if self.lan_no_login and self._from_home_network():
            return True
        if not self.password:
            if (self._via_tunnel() and not self.tunnel_allow_open
                    and path != self._LINK_WS_PATH):
                self._send_forbidden(
                    'Set WEB_CONFIG_PASSWORD on the gateway to use the web UI '
                    'through the tunnel.')
                return False
            return True
        return self._check_auth()

    def _tunnel_hosts(self):
        gw = getattr(self.parent, 'gateway', None)
        tunnel = getattr(gw, 'cloudflare_tunnel', None)
        if not tunnel:
            return ()
        try:
            url = tunnel.get_url()
        except Exception:
            log_exc()
            return ()
        if not url:
            return ()
        from urllib.parse import urlsplit
        return (urlsplit(url).netloc,)

    def _check_host(self):
        from web import host_check
        host = self.headers.get('Host', '')
        if host_check.is_allowed(host, self.allowed_hosts, self._tunnel_hosts()):
            return True
        shown = ''.join(ch if ' ' < ch <= '~' else '?' for ch in host)[:80]
        msg = (f"Unknown host name {shown!r}. If this is your gateway, add it to "
               "WEB_ALLOWED_HOSTS in gateway_config.txt.")
        print(f"  [WebConfig] 421 {self.command} {self.path.split('?', 1)[0][:60]} "
              f"from {self.client_address[0]}: unknown Host {shown!r}")
        try:
            body = msg.encode('utf-8')
            self.send_response(421)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return False

    _HOME_NETS = None

    def _from_home_network(self):
        """The TCP peer itself is a LAN or Tailscale address (never loopback, so never
        the tunnel). Headers are not consulted: they can be forged, the socket can't.
        Docker and Podman bridges on this machine (172.17.0.0/16 and friends sit
        inside 172.16.0.0/12) are not the home network: a container must log in."""
        import ipaddress
        if GatewayRequestHandler._HOME_NETS is None:
            GatewayRequestHandler._HOME_NETS = [ipaddress.ip_network(n) for n in (
                '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10',
                'fc00::/7', 'fe80::/10')]
        try:
            a = ipaddress.ip_address(self.client_address[0])
        except (ValueError, IndexError, TypeError):
            return False
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        if any(a in n for n in _container_nets()):
            return False
        return any(a in n for n in GatewayRequestHandler._HOME_NETS)

    def _from_this_box(self):
        """A client on this machine, not cloudflared relaying the tunnel."""
        return (self.client_address[0] in ('127.0.0.1', '::1')
                and not self._via_tunnel())

    def _via_tunnel(self):
        """True when the request came in through the Cloudflare tunnel.

        cloudflared connects from localhost, so the client address can't
        tell; Cloudflare adds these headers to every proxied request and a
        tunnel client can't remove them. A LAN client that sends one only
        makes its own request stricter."""
        return bool(self.headers.get('Cf-Connecting-Ip')
                    or self.headers.get('Cf-Ray'))

    def _own_hosts(self):
        """host[:port] values that count as this server, lower case."""
        hosts = {self.headers.get('Host', ''),
                 self.headers.get('X-Forwarded-Host', '')}
        hosts.update(self._tunnel_hosts())
        return {h.strip().lower() for h in hosts if h and h.strip()}

    def _check_same_origin(self, path):
        is_ws = self.headers.get('Upgrade', '').lower() == 'websocket'
        if self.command == 'GET' and not is_ws:
            site = self.headers.get('Sec-Fetch-Site', '')
            if site not in ('cross-site', 'same-site'):
                return True   # same-origin, typed/bookmarked, or not a browser
            if path in self._ENDPOINT_UPDATE_PATHS:
                return True
            if (self.headers.get('Sec-Fetch-Mode') == 'navigate'
                    and (path in self._STATIC_PAGES
                         or path in self._NAVIGABLE_EXTRA
                         or path.startswith('/family/v/'))):
                return True
            self._send_forbidden('Cross-site request refused.')
            return False
        origin = self.headers.get('Origin')
        if origin is None:
            return True
        from urllib.parse import urlsplit
        try:
            netloc = urlsplit(origin.strip()).netloc.lower()
        except ValueError:
            netloc = ''
        if netloc and netloc in self._own_hosts():
            return True
        self._send_forbidden('Cross-site request refused.')
        return False

    def _send_forbidden(self, msg):
        print(f"  [WebConfig] 403 {self.command} {self.path.split('?', 1)[0]} "
              f"from {self.client_address[0]}: {msg}")
        try:
            body = msg.encode('utf-8')
            self.send_response(403)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _client_identity(self):
        """(address, how it reached us) for throttling and the access log.

        cloudflared connects from localhost and Cloudflare sets
        Cf-Connecting-Ip, so that header is believed only on a loopback
        connection. A LAN client sending it is still keyed by its socket
        address; otherwise it could dodge the throttle by changing a header.
        """
        addr = self.client_address[0]
        if addr in ('127.0.0.1', '::1'):
            if self._via_tunnel():
                return (self.headers.get('Cf-Connecting-Ip') or 'tunnel-unknown').strip(), 'tunnel'
            return addr, 'local'
        return addr, 'lan'

    def _access_note(self, msg):
        ua = ''.join(ch if ' ' <= ch <= '~' else '?' for ch in self.headers.get('User-Agent', ''))[:80]
        print(f"  [WebAccess] {msg} | {self.command} {self.path.split('?', 1)[0][:60]} | {ua or 'no user agent'}")

    def _count_auth(self, name):
        try:
            import metrics as _m
            getattr(_m, name).inc()
        except Exception:
            log_exc()

    def _check_auth(self):
        if not self.password:
            return True
        import base64
        guard = auth_guard.GUARD
        addr, via = self._client_identity()
        key = auth_guard.client_key(addr)
        now = time.monotonic()
        auth = self.headers.get('Authorization', '')
        # A blocked client is refused before its credentials are looked at;
        # checking them would let the guessing carry on through the block.
        wait = guard.blocked_for(key, now) if auth else 0.0
        if wait > 0:
            self._count_auth('web_auth_refused_blocked_total')
            self._send_too_many(wait)
            return False
        if not auth.startswith('Basic '):
            self._send_auth_required()
            return False
        try:
            decoded = base64.b64decode(auth[6:]).decode('utf-8')
            user, pw = decoded.split(':', 1)
            # compare_digest: constant-time, no timing side-channel
            import hmac
            ok = (hmac.compare_digest(user, self.username)
                  and hmac.compare_digest(pw, self.password))
            if not ok and getattr(self, 'extra_users', None):
                import web_users
                ok = web_users.verify(self.extra_users, user, pw) is not None
            if ok:
                if guard.success(key, now):
                    who = '' if user == self.username else f" as {user[:32]}"
                    self._access_note(f"login from {addr} ({via}){who}")
                return True
        except Exception:
            log_exc()
        fails, block, first = guard.failure(
            key, now, token=auth_guard.attempt_token(auth), exempt=(via == 'local'))
        self._count_auth('web_auth_failures_total')
        if block:
            self._count_auth('web_auth_blocks_total')
            self._access_note(f"BLOCKED {addr} ({via}) for {block:.0f}s after {fails} different wrong passwords")
            self._send_too_many(block)
            return False
        if first and fails == 1:
            self._access_note(f"wrong password from {addr} ({via})")
        self._send_auth_required()
        return False

    def _send_too_many(self, wait):
        try:
            body = b'Too many failed logins. Try again later.'
            self.send_response(429)
            self.send_header('Retry-After', str(int(wait) + 1))
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_auth_required(self):
        self.send_response(401)
        self.send_header('WWW-Authenticate', 'Basic realm="Gateway Config"')
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(b'<h1>401 Unauthorized</h1>')

    # Static page routes — path → filename in web_pages/
    _STATIC_PAGES = {
        '/': 'shell.html',
        '/dashboard': 'dashboard.html',
        '/dashboard/endpoints': 'dash_endpoints.html',
        '/dashboard/services': 'dash_services.html',
        '/dashboard/operate': 'dash_operate.html',
        '/sdr': 'sdr.html',
        '/d75': 'd75.html',
        '/ic7100': 'ic7100.html',
        '/kv4p': 'kv4p.html',
        '/radio': 'radio.html',
        '/monitor': 'monitor.html',
        '/recordings': 'recordings.html',
        '/recorder': 'recorder.html',
        '/transcribe': 'transcribe.html',
        '/denoise': 'denoise.html',
        '/txlog': 'txlog.html',
        '/speakers': 'speakers.html',
        '/logs': 'logs.html',
        '/gps': 'gps.html',
        '/repeaters': 'repeaters.html',
        '/aircraft': 'aircraft.html',
        '/routing': 'routing.html',
        '/desk': 'desk.html',
        '/packet': 'packet.html',
        '/processes': 'processes.html',
        '/gdrive': 'gdrive.html',
        '/manager': 'manager.html',
        '/grafana': 'grafana.html',
        '/endpoints/logs': 'endpoint_logs.html',
    }

    # ── Route tables ─────────────────────────────────────────────
    # Values are 'module:function' — g=web_routes_get,
    # s=web_routes_stream, p=web_routes_post, l=web_routes_loop,
    # k=web_routes_speakers.
    # Modules resolve at request time (imports are cached), same as
    # the old elif chain. Lookup order: EXACT (full path) →
    # QEXACT (query string stripped) → PREFIX (ordered startswith;
    # first hit wins, so keep more-specific prefixes first).

    _GET_EXACT = {
        '/status':                'g:handle_status',
        '/workers':               'p:handle_workers_status',
        '/denoise/status':        'p:handle_denoise_status',
        '/soundboard/categories': 'p:handle_soundboard_categories',
        '/announcer':             'p:handle_announcer',
        '/tts/engine':            'p:handle_tts_engine',
        '/metrics':               'g:handle_metrics',
        '/sinkstats':             'g:handle_sinkstats',
        '/sourcestats':           'g:handle_sourcestats',
        '/theme':                 'g:handle_theme',
        '/sysinfo':               'g:handle_sysinfo',
        '/catstatus':             'g:handle_catstatus',
        '/monitor-apk':           'g:handle_monitor_apk',
        '/d75status':             'g:handle_d75status',
        '/ic7100status':          'g:handle_ic7100status',
        '/api/processes':         'g:handle_api_processes',
        '/d75memlist':            'g:handle_d75memlist',
        '/sdrstatus':             'g:handle_sdrstatus',
        '/automationstatus':      'g:handle_automationstatus',
        '/adsbstatus':            'g:handle_adsbstatus',
        '/usbipstatus':           'g:handle_usbipstatus',
        '/gpsstatus':             'g:handle_gpsstatus',
        '/automationhistory':     'g:handle_automationhistory',
        '/ws_audio':              's:handle_ws_audio',
        '/ws_mic':                's:handle_ws_mic',
        '/ws_monitor':            's:handle_ws_monitor',
        '/ws/link':               's:handle_ws_link',
        '/stream':                's:handle_stream',
        '/tracestatus':           'g:handle_tracestatus',
        '/recordingslist':        'g:handle_recordingslist',
        '/adsb':                  'g:handle_adsb_proxy',
        '/pat':                   'g:handle_pat_proxy',
        '/routing/status':        'g:handle_routing_status',
        '/routing/levels':        'g:handle_routing_levels',
        '/routing/client':        'g:handle_routing_client',
        '/desk/state':            'g:handle_desk_state',
        '/packet/status':         'g:handle_packet_status',
        '/packet/packets':        'g:handle_packet_packets',
        '/packet/aprs_stations':  'g:handle_packet_aprs_stations',
        '/packet/bbs_buffer':     'g:handle_packet_bbs_buffer',
        '/packet/log':            'g:handle_packet_log',
        '/api/endpoint/version':  'g:handle_endpoint_version',
        '/api/endpoint/files':    'g:handle_endpoint_files',
        '/api/winclient/version': 'g:handle_winclient_version',
        '/api/winclient/files':   'g:handle_winclient_files',
        '/api/tunnel/link-url':   'g:handle_tunnel_link_url',
        '/api/gdrive/status':     'g:handle_gdrive_status',
        '/api/gdrive/files':      'g:handle_gdrive_files',
        '/manager/status':        'g:handle_manager_status',
        '/manager/reports':       'g:handle_manager_reports',
    }
    _GET_QEXACT = {
        '/config':                'g:handle_config',
        # Accepts ?instance=vhf|uhf for multi-radio routing.
        '/kv4pstatus':            'g:handle_kv4pstatus',
        '/family':                'g:handle_family_redirect',
        '/tesla':                 'g:handle_tesla_redirect',
        '/ring':                  'g:handle_ring_redirect',
    }
    _GET_PREFIX = (
        ('/pages/',               'g:handle_pages'),
        ('/speakers/',            'k:handle_speakers_get'),
        ('/transcription/channels', 'g:handle_transcription_channels'),
        ('/transcription/stats',  'g:handle_transcription_stats'),
        ('/transcription/log',    'g:handle_transcription_log'),
        ('/transcript_search',    'g:handle_transcript_search'),
        ('/loopaudio',            'g:handle_loopaudio'),
        ('/transcriptions',       'g:handle_transcriptions'),
        ('/repeaterstatus',       'g:handle_repeaterstatus'),
        ('/logdata',              'g:handle_logdata'),
        ('/recordingsdownload',   'g:handle_recordingsdownload'),
        ('/adsb/',                'g:handle_adsb_proxy'),
        ('/pat/',                 'g:handle_pat_proxy'),
        ('/grafana/',             'g:handle_grafana_proxy'),
        ('/family/',              'g:handle_family_proxy'),
        ('/tesla/',               'g:handle_tesla_proxy'),
        ('/ring/',                'g:handle_ring_proxy'),
        ('/prometheus/',          'g:handle_prometheus_proxy'),
        ('/loop/',                'g:handle_loop_api'),
        ('/api/endpoint_logs',    'g:handle_endpoint_logs'),
        ('/packet/winlink/',      'g:handle_winlink_api'),
        ('/manager/doc',          'g:handle_manager_doc'),
        ('/manager/view',         'g:handle_manager_view'),
        ('/manager/edit',         'g:handle_manager_edit'),
    )

    def _dispatch(self, exact, qexact, prefixes):
        """Look up self.path in the route tables and run the handler.
        Returns True when a route matched, False to let the caller
        try plugin routes / the method's fallback."""
        import web_routes_get as _rg
        import web_routes_stream as _rs
        import web_routes_post as _rp
        import web_routes_loop as _rl
        import web_routes_speakers as _rk
        _mods = {'g': _rg, 's': _rs, 'p': _rp, 'l': _rl, 'k': _rk}
        route = exact.get(self.path) or qexact.get(self.path.split('?', 1)[0])
        if route is None:
            for _pfx, _r in prefixes:
                if self.path.startswith(_pfx):
                    route = _r
                    break
        if route is None:
            return False
        _m, _fn = route.split(':', 1)
        getattr(_mods[_m], _fn)(self, self.parent)
        return True

    def _dispatch_plugin_route(self):
        """Plugin-contributed routes (web_routes() hook). Handler
        signature: handler(request_handler, parent). Same path map
        serves GET + POST; the handler inspects self.command."""
        _routes = getattr(self.parent.gateway, '_plugin_web_routes', None)
        _key = self.path.split('?', 1)[0]
        if _routes and _key in _routes:
            _routes[_key](self, self.parent)
            return True
        return False

    def do_GET(self):
        if not self._check_access():
            return
        import os

        # /controls was a second copy of the Operate and Endpoints pages that
        # nothing linked to; old bookmarks land on the dashboard's Operate.
        if self.path.split('?', 1)[0] == '/controls':
            self.send_response(302)
            self.send_header('Location', '/dashboard/operate')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return

        # Serve static HTML pages
        if self.path in self._STATIC_PAGES:
            _fname = self._STATIC_PAGES[self.path]
            _p = os.path.join(_REPO_DIR, 'web_pages', _fname)
            from web.static import send_file
            try:
                send_file(self, _p, 'text/html; charset=utf-8')
            except BrokenPipeError:
                pass
            except Exception:
                self.send_response(500)
                self.end_headers()
            return

        if self._dispatch(self._GET_EXACT, self._GET_QEXACT, self._GET_PREFIX):
            return
        if self._dispatch_plugin_route():
            return
        # Unmatched GET — send 404 so the browser doesn't hang
        # waiting for a response that never comes. Exact routes
        # don't match with a stray query string appended, and
        # that used to silently never respond.
        try:
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'Not Found')
        except Exception:
            log_exc()

    _POST_EXACT = {
        '/key':                        'p:handle_key',
        '/fart/preview':               'p:handle_fart_preview',
        '/fart/send':                  'p:handle_fart_send',
        '/transcription/query':        'p:handle_transcription_query',
        '/transcribe_config':          'p:handle_transcribe_config',
        '/transcribe_worker/register': 'p:handle_transcribe_worker_register',
        '/worker/register':            'p:handle_worker_register',
        '/testloop':                   'p:handle_testloop',
        '/bgm':                        'p:handle_bgm',
        '/netplayer':                  'p:handle_netplayer',
        '/announcer':                  'p:handle_announcer',
        '/mixer':                      'p:handle_mixer',
        '/aitext':                     'p:handle_aitext',
        '/cw':                         'p:handle_cw',
        '/tts':                        'p:handle_tts',
        '/automationcmd':              'p:handle_automationcmd',
        '/proc_toggle':                'p:handle_proc_toggle',
        '/d75cmd':                     'p:handle_d75cmd',
        '/ic7100cmd':                  'p:handle_ic7100cmd',
        '/gpscmd':                     'p:handle_gpscmd',
        '/kv4pcmd':                    'p:handle_kv4pcmd',
        '/linkcmd':                    'p:handle_linkcmd',
        '/testtone':                   'p:handle_testtone',
        '/catcmd':                     'p:handle_catcmd',
        '/sdrcmd':                     'p:handle_sdrcmd',
        '/tracecmd':                   'p:handle_tracecmd',
        '/reboothost':                 'p:handle_reboothost',
        '/restartgateway':             'p:handle_restartgateway',
        '/refreshsounds':              'p:handle_refreshsounds',
        '/soundboard/categories':      'p:handle_soundboard_categories',
        '/tts/engine':                 'p:handle_tts_engine',
        '/recordingsdelete':           'p:handle_recordingsdelete',
        '/routing/cmd':                'p:handle_routing_cmd',
        '/desk/cmd':                   'p:handle_desk_cmd',
        # Exact match wins before the '/loop/' prefix below.
        '/loop/export':                'p:handle_loop_export',
        '/api/gdrive/publish-tunnel':  'p:handle_gdrive_publish_tunnel',
        '/pat':                        'g:handle_pat_proxy',
        '/manager/toggle':             'p:handle_manager_toggle',
        '/manager/config':             'p:handle_manager_config',
        '/manager/save':               'p:handle_manager_save',
        '/manager/run':                'p:handle_manager_run',
        '/manager/ack':                'p:handle_manager_ack',
    }
    _POST_QEXACT = {
        '/netplayer/upload':           'p:handle_netplayer_upload',
    }
    _POST_PREFIX = (
        ('/loop/',       'l:handle_loop_post'),
        ('/pat/',        'g:handle_pat_proxy'),
        ('/grafana/',    'g:handle_grafana_proxy'),
        ('/family/',     'g:handle_family_proxy'),
        ('/tesla/',      'g:handle_tesla_proxy'),
        ('/prometheus/', 'g:handle_prometheus_proxy'),
        ('/packet/',     'p:handle_packet_cmd'),
        ('/speakers/',   'k:handle_speakers_post'),
    )

    # Request bodies: 1 MB unless the route takes more. Handlers read
    # Content-Length bytes as given, so this is where a 4 GB claim, a negative
    # one (rfile.read(-1) waits for EOF) or a non-number is turned away.
    BODY_LIMIT = 1024 * 1024
    _BODY_LIMITS = (
        ('/netplayer/upload', 61 * 1024 * 1024),   # sources.netplayer.MAX_UPLOAD_BYTES + form overhead
        ('/pat/', 64 * 1024 * 1024),               # Winlink attachments
        ('/family/', 64 * 1024 * 1024),
        ('/grafana/', 16 * 1024 * 1024),
        ('/tesla/', 16 * 1024 * 1024),
        ('/prometheus/', 16 * 1024 * 1024),
    )

    def _body_ok(self):
        raw = self.headers.get('Content-Length')
        if raw is None:
            return True
        try:
            n = int(raw)
        except ValueError:
            n = -1
        path = self.path.split('?', 1)[0]
        limit = next((lim for pfx, lim in self._BODY_LIMITS if path.startswith(pfx)), self.BODY_LIMIT)
        if 0 <= n <= limit:
            return True
        code, msg = (413, f'Request body over {limit // 1024} KB.') if n > limit else \
            (400, 'Bad Content-Length.')
        print(f"  [WebConfig] {code} {self.command} {path[:60]} from {self.client_address[0]}: "
              f"Content-Length {raw[:20]!r}")
        try:
            body = msg.encode()
            self.send_response(code)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return False

    def do_POST(self):
        if not self._check_access():
            return
        if not self._body_ok():
            return
        if self._dispatch(self._POST_EXACT, self._POST_QEXACT, self._POST_PREFIX):
            return
        if self._dispatch_plugin_route():
            return
        # Config form submission. Only /config: this used to be the
        # fallback for EVERY unmatched POST, so a typo'd fetch or a
        # page for a disabled plugin rewrote gateway_config.txt.
        if self.path.split('?', 1)[0] == '/config':
            import web_routes_post as _rp
            _rp.handle_config_form(self, self.parent)
            return
        try:
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'Not Found')
        except Exception:
            log_exc()


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """HTTP server with one daemon thread per request."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32  # default 5 is too low for concurrent dashboard clients

    def handle_error(self, request, client_address):
        # Default socketserver.handle_error dumps a 20-line stack
        # trace to stderr for any uncaught exception in a handler.
        # The single most common one is BrokenPipeError when a
        # browser closes the tab mid-response — benign, but
        # unreadable noise. Swallow that one; defer everything
        # else to the base implementation.
        _et, _ev, _ = sys.exc_info()
        import ssl
        # ssl.SSLError / timeouts: a client that failed or stalled the TLS
        # handshake (now done on the request thread, see setup()).
        if isinstance(_ev, (BrokenPipeError, ConnectionResetError, ssl.SSLError,
                            TimeoutError)):
            return
        super().handle_error(request, client_address)
