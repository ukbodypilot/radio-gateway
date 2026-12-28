"""Remote entry point: a guarded slice of the gateway MCP tools for claude.ai.

claude.ai custom connectors are called from Anthropic's cloud, so this
server is reachable from the public internet (via Tailscale Funnel). It is
built to be safe to expose:

  * Allowlist, fail closed. Only the tools in REMOTE_TOOLS (read) and
    WRITE_TOOLS (routing, mute, gain, SDR tuning, speaker labels, Fleet
    Manager acknowledge) are served; a new gateway tool is NOT exposed until someone adds
    it here. No PTT/TTS/CW, restart, config edit, delete, or shell tool is
    listed. Routing changes are allowed on every bus, including ones that
    feed a radio (Robin's call, 2026-11-29): each write logs the state before
    it so it can be put back. manager_run is not served (2026-12-28): it
    starts a `claude -p` with permissions skipped on the gateway, and a
    remote caller shouldn't be one prompt away from that.
  * HTTP guard. In this process every urllib request is checked against the
    exact gateway paths those tools use (GET_PATHS / POST_ACTIONS) plus
    Prometheus' read API. Even a tool tricked into building an odd path
    (usrp_status takes a node_id that becomes part of the URL) cannot reach
    a write endpoint.
  * OAuth 2.1 (PKCE, dynamic client registration) with a single-user
    passphrase login page. Redirects only to claude.ai's callback. Failed
    logins are throttled per client IP (5 per 15 minutes), so a stranger
    can't lock Robin out; a much higher ceiling across all IPs still stops
    a spread-out guessing run. Registration can be closed once claude.ai is
    connected (close-registration); while open, a full client table refuses
    new clients instead of evicting the oldest (which was Robin's).
  * Source-IP check: the machine-to-machine paths (/mcp, /token, /register,
    discovery) only answer Anthropic's published outbound ranges. The
    browser-facing /authorize and /login are exempt (that is Robin's phone).
    A loopback caller with no forwarded-IP header passes only when it also
    names 127.0.0.1/localhost as Host (testing on the box): a request that
    reached us through Funnel names the public host, so it must carry the
    forwarded IP and be in Anthropic's ranges.
  * Every tool call, denied HTTP request and login attempt is logged to
    logs/remote_mcp.log.

Config (environment, normally from the systemd unit):
  RG_REMOTE_MCP_URL     public base URL, e.g. https://gateway.tailnet.ts.net
  RG_REMOTE_MCP_PORT    local listen port (default 8795, 127.0.0.1 only)
  RG_REMOTE_MCP_DIR     state dir (default ~/.config/rg-remote-mcp)
  RG_REMOTE_MCP_NOTES   notes dir served by get_context
  RG_REMOTE_MCP_IP_HEADER  header carrying the client IP from the proxy
                           (default X-Forwarded-For, rightmost entry)
  RG_REMOTE_MCP_ENFORCE_IPS  1 (default) to enforce, 0 to log only
  RG_REMOTE_MCP_EXTRAS  optional dir of personal tool files (*.py), kept
                        outside this repo. Each defines register(api); see
                        ExtrasAPI. Unset = no extras.

Run:   python3 -m mcp_server.remote serve
       python3 -m mcp_server.remote set-passphrase   (prints a new one once)
       python3 -m mcp_server.remote revoke-all       (signs every client out)
       python3 -m mcp_server.remote close-registration  (after connecting claude.ai)
       python3 -m mcp_server.remote open-registration   (to connect again)
"""

import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GW_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if GW_ROOT not in sys.path:
    sys.path.insert(0, GW_ROOT)

STATE_DIR = Path(os.environ.get('RG_REMOTE_MCP_DIR', '~/.config/rg-remote-mcp')).expanduser()
NOTES_DIR = Path(os.environ.get('RG_REMOTE_MCP_NOTES',
                                '~/.claude/projects/-home-user/memory')).expanduser()
PORT = int(os.environ.get('RG_REMOTE_MCP_PORT', '8795'))
IP_HEADER = os.environ.get('RG_REMOTE_MCP_IP_HEADER', 'X-Forwarded-For').lower()
ENFORCE_IPS = os.environ.get('RG_REMOTE_MCP_ENFORCE_IPS', '1') == '1'
LOG_PATH = Path(GW_ROOT) / 'logs' / 'remote_mcp.log'
EXTRAS_DIR = os.environ.get('RG_REMOTE_MCP_EXTRAS', '').strip()

# Anthropic's published outbound ranges for MCP tool calls and OAuth
# discovery (platform.claude.com/docs/en/api/ip-addresses, read 2026-11-28).
ANTHROPIC_NETS = [ipaddress.ip_network(n) for n in ('160.79.104.0/21', '153.61.208.0/20')]
REDIRECT_URIS = {'https://claude.ai/api/mcp/auth_callback',
                 'https://claude.com/api/mcp/auth_callback'}
BROWSER_PATHS = ('/authorize', '/login')

ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
MAX_CLIENTS = 20
# Failed passphrase logins: per client IP, and a ceiling across all of them.
LOGIN_WINDOW = 900
LOGIN_FAILS_PER_IP = 5
LOGIN_FAILS_TOTAL = 50

# ---------------------------------------------------------------------------
# What is exposed
# ---------------------------------------------------------------------------

REMOTE_TOOLS = (
    # overview / host
    'gateway_status', 'system_info', 'processes_status', 'offload_workers_status',
    # audio + SDR
    'sdr_status', 'denoise_status', 'routing_status', 'routing_levels',
    'bus_sink_stats', 'bus_source_stats', 'trace_status', 'broadcastify_status',
    # radios + hardware (status only)
    'cat_status', 'd75_status', 'ic7100_status', 'relay_status', 'gps_status',
    'adsb_status', 'link_endpoint_status', 'endpoint_version', 'endpoint_battery',
    # AllStar
    'usrp_status', 'usrp_links', 'usrp_node_stats', 'usrp_nodes',
    # transcription + speaker ID (transcription_log_query is left out: it
    # shells out to the claude CLI)
    'transcription_status', 'transcription_workers', 'transcription_log_recent',
    'transcription_search', 'speakers_list', 'speaker_whois', 'speaker_audit',
    'speaker_review',
    # recordings
    'loop_recorder_status', 'loop_recorder_activity', 'loop_recorder_summary',
    'recordings_list',
    # fleet manager + metrics
    'manager_status', 'manager_reports', 'metrics_list', 'metrics_query',
    # packet / repeaters / automation
    'packet_status', 'packet_aprs_stations', 'packet_decoded', 'nearby_repeaters',
    'repeater_info', 'announcer_status', 'automation_status', 'automation_history',
    'smart_announce_status', 'tts_engine_status',
)

# Gateway paths the tools above GET (query string ignored).
GET_PATHS = frozenset((
    '/status', '/sysinfo', '/api/processes', '/workers', '/sdrstatus', '/denoise/status',
    '/routing/status', '/routing/levels', '/sinkstats', '/sourcestats', '/tracestatus',
    '/catstatus', '/d75status', '/ic7100status', '/gpsstatus', '/adsbstatus',
    '/api/endpoint/version', '/usrp/status', '/usrp2/status', '/usrp/nodes',
    '/transcriptions', '/transcription/log', '/transcript_search',
    '/speakers/api/profiles', '/speakers/api/profile', '/speakers/api/audit',
    '/speakers/api/review', '/loop/buses', '/loop/waveform', '/recordingslist',
    '/manager/status', '/manager/reports', '/packet/status', '/packet/aprs_stations',
    '/packet/packets', '/repeaterstatus', '/announcer', '/automationstatus',
    '/automationhistory', '/tts/engine',
))
# Undoable writes (Robin's "group 1", 2026-11-29).
# Each one's gateway call is checked by WRITE_CHECKS below.
WRITE_TOOLS = (
    'routing_connect', 'routing_disconnect', 'bus_mute', 'sink_mute', 'set_gain',
    'bus_set_denoise_mix', 'loop_recorder_toggle', 'sdr_tune',
    'speaker_label', 'speaker_merge', 'speaker_undo', 'manager_ack',
)

# The two read-only USRP queries go through a POST control endpoint.
POST_ACTIONS = {'/usrp/control': {'links', 'node_stats'},
                '/usrp2/control': {'links', 'node_stats'}}
PROM_READ_PREFIX = '/prometheus/api/v1/'

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_log_lock = threading.Lock()
_counters = {'tool_calls': 0, 'tool_errors': 0, 'http_denied': 0,
             'ip_denied': 0, 'login_ok': 0, 'login_fail': 0}


def log(event: str, **fields):
    line = json.dumps({'t': time.strftime('%Y-%m-%d %H:%M:%S'), 'event': event, **fields},
                      default=str)
    with _log_lock:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, 'a') as f:
            f.write(line + '\n')
    print(line, flush=True)


# ---------------------------------------------------------------------------
# HTTP guard: every urllib request in this process goes through here
# ---------------------------------------------------------------------------

_real_urlopen = urllib.request.urlopen


def _http_allowed(req) -> tuple[bool, str]:
    from mcp_server.server import GW_BASE_URL
    if isinstance(req, urllib.request.Request):
        url, method, body = req.full_url, req.get_method(), req.data
    else:
        url, method, body = str(req), 'GET', None
    p = urllib.parse.urlsplit(url)
    gw = urllib.parse.urlsplit(GW_BASE_URL)
    if p.hostname != '127.0.0.1':
        return False, f'host {p.hostname}'
    if p.port == 9090:
        ok = method == 'GET' and p.path.startswith(PROM_READ_PREFIX)
        return ok, f'prometheus {method} {p.path}'
    extra = [r for r in _EXTRA_HTTP if r[0] == p.port]
    if extra:
        for _, rmethod, rx, check in extra:
            if rmethod == method and rx.fullmatch(p.path):
                if check is None:
                    return True, f'{method} :{p.port}{p.path}'
                try:
                    data = json.loads(body or b'{}')
                except ValueError:
                    data = None
                refusal = check(data, p.path)
                if refusal:
                    return False, f'{method} :{p.port}{p.path}: {refusal}'
                return True, f'{method} :{p.port}{p.path}'
        return False, f'{method} :{p.port}{p.path}'
    if p.port != gw.port:
        return False, f'port {p.port}'
    if method == 'GET':
        return p.path in GET_PATHS, f'GET {p.path}'
    if method == 'POST':
        try:
            data = json.loads(body or b'{}')
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return False, f'POST {p.path} unreadable body'
        if p.path in POST_ACTIONS:
            action = data.get('action')
            return action in POST_ACTIONS[p.path], f'POST {p.path} action={action}'
        check = WRITE_CHECKS.get(p.path)
        if check:
            refusal = check(data)
            if refusal:
                return False, f'POST {p.path}: {refusal}'
            return True, f'POST {p.path}'
    return False, f'{method} {p.path}'


# -- write checks: return None to allow, or the reason it is refused --------

ROUTING_CMDS = {'connect', 'disconnect', 'bus_mute', 'mute', 'gain', 'set_dfn_mix',
                'toggle_proc'}


def _check_routing(data):
    from mcp_server.server import _get
    cmd = data.get('cmd')
    if cmd not in ROUTING_CMDS:
        return f'routing command {cmd!r} is not allowed remotely'
    if cmd == 'toggle_proc' and data.get('filter') != 'loop':
        return 'only the loop recorder can be toggled remotely'
    st = _get('/routing/status')
    if not isinstance(st, dict) or 'sinks' not in st:
        st = {'sources': [], 'busses': [], 'sinks': []}
    ids = {data.get(k) for k in ('source', 'bus', 'sink', 'id')} - {None}
    before = {
        'sources': [s for s in st['sources'] if s.get('id') in ids],
        'busses': [b for b in st['busses'] if b.get('id') in ids],
        'sinks': [s for s in st['sinks'] if s.get('id') in ids],
    }
    log('write', path='/routing/cmd', body=data, before=before)
    return None


def _check_sdr(data):
    from mcp_server.server import _get
    if data.get('cmd') not in ('tune', 'single_update_channel'):
        return f'SDR command {data.get("cmd")!r} is not allowed remotely'
    st = _get('/sdrstatus')
    keep = {k: v for k, v in (st or {}).items()
            if 'freq' in k or 'squelch' in k or k in ('mode', 'channels')}
    log('write', path='/sdrcmd', body=data, before=keep)
    return None


def _check_speakers(data):
    if data.get('op') not in ('label', 'merge', 'undo'):
        return f'speaker op {data.get("op")!r} is not allowed remotely'
    log('write', path='/speakers/api/action', body=data,
        undo='speaker_undo with the id from speaker_audit')
    return None


def _check_manager_ack(data):
    log('write', path='/manager/ack', body=data)
    return None


WRITE_CHECKS = {
    '/routing/cmd': _check_routing,
    '/sdrcmd': _check_sdr,
    '/speakers/api/action': _check_speakers,
    '/manager/ack': _check_manager_ack,
}


def _guarded_urlopen(req, *args, **kwargs):
    ok, what = _http_allowed(req)
    if not ok:
        _counters['http_denied'] += 1
        log('http_denied', request=what)
        raise PermissionError(f'blocked by the remote connector guard: {what}')
    return _real_urlopen(req, *args, **kwargs)


urllib.request.urlopen = _guarded_urlopen

# ---------------------------------------------------------------------------
# Extras: personal tools loaded from RG_REMOTE_MCP_EXTRAS, outside this repo
# ---------------------------------------------------------------------------

_EXTRA_HTTP = []   # (port, METHOD, compiled path regex, check(data, path) -> refusal|None)


class ExtrasAPI:
    """What an extras file's register(api) gets.

    api.tool(fn)    expose fn (sync or async, typed args, docstring = description)
    api.allow(port, method, path_regex, check=None)
                    let urllib reach 127.0.0.1:port with that method + path;
                    check(data, path) may return a refusal string
    api.log(event, **fields)    write to logs/remote_mcp.log
    api.state_dir   private 0700 dir for the extras' own state
    """

    def __init__(self):
        self.tools = []
        self.log = log
        self.state_dir = STATE_DIR / 'extras'

    def tool(self, fn):
        self.tools.append(fn)
        return fn

    def allow(self, port, method, path_regex, check=None):
        _EXTRA_HTTP.append((int(port), method.upper(), re.compile(path_regex), check))


def load_extras():
    if not EXTRAS_DIR:
        return []
    import importlib.util
    api = ExtrasAPI()
    api.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    for f in sorted(Path(EXTRAS_DIR).expanduser().glob('*.py')):
        spec = importlib.util.spec_from_file_location(f'rg_extras_{f.stem}', f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.register(api)
    log('extras_loaded', dir=EXTRAS_DIR, tools=[t.__name__ for t in api.tools])
    return api.tools


# ---------------------------------------------------------------------------
# Notes tool
# ---------------------------------------------------------------------------

_NOTE_NAME = re.compile(r'^[A-Za-z0-9_.-]+\.md$')


def get_context(note: str = '') -> str:
    """Robin's working notes on their radio gateway, home lab and other projects.

    Call this FIRST, with no argument, at the start of any conversation about
    Robin's radios, the radio gateway, SDRs, AllStar, transcription, speaker ID,
    the machines on their network or their software projects. With no argument
    it returns the index (MEMORY.md): one line per note with a short summary.
    Call again with a filename from the index (e.g. note="project_sdr_audio_chain_overview_2026_11.md")
    for the detail. Notes marked START HERE are overviews of whole subsystems.

    The notes are written by Claude Code sessions on the gateway and record what
    was true when written; live status from the other tools wins over a note.
    """
    name = (note or 'MEMORY.md').strip()
    if not _NOTE_NAME.match(name):
        return 'Invalid note name. Use a filename from the index, e.g. "reference_fleet_machines.md".'
    path = (NOTES_DIR / name).resolve()
    if path.parent != NOTES_DIR.resolve() or not path.is_file():
        return f'No note named {name}. Call get_context() with no argument for the index.'
    text = path.read_text(errors='replace')
    return text[:140_000]


# ---------------------------------------------------------------------------
# OAuth: single user, passphrase login, state persisted to a 0600 JSON file
# ---------------------------------------------------------------------------

def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _pass_file() -> Path:
    return STATE_DIR / 'passphrase.hash'


def set_passphrase() -> str:
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    words = secrets.token_urlsafe(18)
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac('sha256', words.encode(), salt, 600_000)
    p = _pass_file()
    p.write_text(salt.hex() + '$' + dk.hex())
    p.chmod(0o600)
    return words


def check_passphrase(given: str) -> bool:
    try:
        salt_hex, dk_hex = _pass_file().read_text().strip().split('$')
    except (OSError, ValueError):
        return False
    dk = hashlib.pbkdf2_hmac('sha256', given.encode(), bytes.fromhex(salt_hex), 600_000)
    return hmac.compare_digest(dk.hex(), dk_hex)


def build_provider():
    from mcp.server.auth.provider import (
        AccessToken, AuthorizationCode, AuthorizationParams, RefreshToken,
        RegistrationError, TokenError, construct_redirect_uri,
    )
    from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

    class Provider:
        def __init__(self):
            self._lock = threading.Lock()
            self._path = STATE_DIR / 'state.json'
            self.pending = {}      # txn -> (expires, client_id, AuthorizationParams)
            self.fails = {}        # client IP -> timestamps of failed logins
            self._load()

        # -- persistence -----------------------------------------------------
        def _load(self):
            try:
                d = json.loads(self._path.read_text())
            except (OSError, ValueError):
                d = {}
            self.clients = d.get('clients', {})
            self.codes = d.get('codes', {})
            self.access = d.get('access', {})
            self.refresh = d.get('refresh', {})
            self.registration_open = d.get('registration_open', True)

        def _save(self):
            STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self._path.with_suffix('.tmp')
            tmp.write_text(json.dumps({'clients': self.clients, 'codes': self.codes,
                                       'access': self.access, 'refresh': self.refresh,
                                       'registration_open': self.registration_open}))
            tmp.chmod(0o600)
            tmp.replace(self._path)

        def _prune(self):
            now = time.time()
            for table in (self.codes, self.access, self.refresh):
                for k in [k for k, v in table.items() if v.get('expires_at') and v['expires_at'] < now]:
                    del table[k]
            for k in [k for k, v in self.pending.items() if v[0] < now]:
                del self.pending[k]

        # -- clients ---------------------------------------------------------
        async def get_client(self, client_id):
            c = self.clients.get(client_id)
            return OAuthClientInformationFull.model_validate(c) if c else None

        async def register_client(self, client_info):
            uris = {str(u) for u in (client_info.redirect_uris or [])}
            if not uris or not uris <= REDIRECT_URIS:
                log('register_rejected', redirect_uris=sorted(uris))
                raise RegistrationError(error='invalid_redirect_uri',
                                        error_description='only claude.ai callbacks are accepted')
            with self._lock:
                if not self.registration_open:
                    log('register_closed', name=client_info.client_name)
                    raise RegistrationError(
                        error='invalid_client_metadata',
                        error_description='registration is closed on this gateway')
                if len(self.clients) >= MAX_CLIENTS:
                    self._drop_idle_clients()
                if len(self.clients) >= MAX_CLIENTS:
                    # Evicting the oldest let anyone on claude.ai push Robin's
                    # own client out by registering 20 throwaway ones.
                    log('register_full', name=client_info.client_name)
                    raise RegistrationError(
                        error='invalid_client_metadata',
                        error_description='too many clients; revoke-all to start over')
                self.clients[client_info.client_id] = client_info.model_dump(mode='json')
                self._save()
            log('client_registered', client_id=client_info.client_id,
                name=client_info.client_name)

        def _drop_idle_clients(self):
            """Forget clients that hold no token and registered over a day ago
            (abandoned or never-finished connects). Caller holds the lock."""
            self._prune()
            busy = {v.get('client_id') for t in (self.codes, self.access, self.refresh)
                    for v in t.values()}
            cutoff = time.time() - 86400
            for k in [k for k, c in self.clients.items()
                      if k not in busy and (c.get('client_id_issued_at') or 0) < cutoff]:
                del self.clients[k]

        def set_registration(self, is_open: bool):
            with self._lock:
                self.registration_open = bool(is_open)
                self._save()

        # -- authorize: park the request, send the browser to /login -------
        async def authorize(self, client, params: AuthorizationParams):
            txn = secrets.token_urlsafe(24)
            with self._lock:
                self._prune()
                self.pending[txn] = (time.time() + 600, client.client_id, params)
            return f'{PUBLIC_URL}/login?txn={txn}'

        def _recent_fails(self, now):
            for ip in list(self.fails):
                kept = [t for t in self.fails[ip] if now - t < LOGIN_WINDOW]
                if kept:
                    self.fails[ip] = kept
                else:
                    del self.fails[ip]

        def locked_out(self, ip: str = '') -> bool:
            """This IP has failed too often, or everyone together has."""
            now = time.time()
            with self._lock:
                self._recent_fails(now)
                if len(self.fails.get(ip, ())) >= LOGIN_FAILS_PER_IP:
                    return True
                return sum(len(v) for v in self.fails.values()) >= LOGIN_FAILS_TOTAL

        def login_failed(self, ip: str = ''):
            with self._lock:
                self.fails.setdefault(ip, []).append(time.time())
                if len(self.fails) > 1000:          # bounded under a spread-out run
                    self._recent_fails(time.time())

        def complete_login(self, txn: str) -> str | None:
            with self._lock:
                item = self.pending.pop(txn, None)
                if not item or item[0] < time.time():
                    return None
                _, client_id, params = item
                code = secrets.token_urlsafe(32)
                self.codes[code] = AuthorizationCode(
                    code=code, scopes=params.scopes or [], expires_at=time.time() + 300,
                    client_id=client_id, code_challenge=params.code_challenge,
                    redirect_uri=params.redirect_uri,
                    redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                    resource=params.resource,
                ).model_dump(mode='json')
                self._save()
            return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

        # -- codes and tokens -------------------------------------------------
        async def load_authorization_code(self, client, authorization_code):
            c = self.codes.get(authorization_code)
            if not c or c['client_id'] != client.client_id or c['expires_at'] < time.time():
                return None
            return AuthorizationCode.model_validate(c)

        def _issue(self, client_id, scopes, resource) -> OAuthToken:
            at, rt = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            now = int(time.time())
            self.access[_h(at)] = {'client_id': client_id, 'scopes': scopes,
                                   'expires_at': now + ACCESS_TTL, 'resource': resource,
                                   'refresh': _h(rt)}
            self.refresh[_h(rt)] = {'client_id': client_id, 'scopes': scopes,
                                    'expires_at': now + REFRESH_TTL, 'resource': resource}
            self._save()
            return OAuthToken(access_token=at, expires_in=ACCESS_TTL, refresh_token=rt,
                              scope=' '.join(scopes) or None)

        async def exchange_authorization_code(self, client, authorization_code):
            with self._lock:
                if self.codes.pop(authorization_code.code, None) is None:
                    raise TokenError(error='invalid_grant', error_description='code already used')
                tok = self._issue(client.client_id, authorization_code.scopes,
                                  authorization_code.resource)
            log('token_issued', client_id=client.client_id, grant='authorization_code')
            return tok

        async def load_refresh_token(self, client, refresh_token):
            r = self.refresh.get(_h(refresh_token))
            if not r or r['client_id'] != client.client_id or r['expires_at'] < time.time():
                return None
            return RefreshToken(token=refresh_token, client_id=r['client_id'],
                                scopes=r['scopes'], expires_at=r['expires_at'])

        async def exchange_refresh_token(self, client, refresh_token, scopes):
            with self._lock:
                old = self.refresh.pop(_h(refresh_token.token), None)
                if old is None:
                    raise TokenError(error='invalid_grant', error_description='refresh token used')
                for k in [k for k, v in self.access.items() if v.get('refresh') == _h(refresh_token.token)]:
                    del self.access[k]
                tok = self._issue(client.client_id, scopes or old['scopes'], old.get('resource'))
            return tok

        async def load_access_token(self, token):
            a = self.access.get(_h(token))
            if not a or a['expires_at'] < time.time():
                return None
            return AccessToken(token=token, client_id=a['client_id'], scopes=a['scopes'],
                               expires_at=a['expires_at'], resource=a.get('resource'))

        async def revoke_token(self, token):
            with self._lock:
                h = _h(token.token)
                a = self.access.pop(h, None)
                self.refresh.pop(h, None)
                if a:
                    self.refresh.pop(a.get('refresh'), None)
                self._save()

        def revoke_all(self):
            with self._lock:
                self.clients, self.codes, self.access, self.refresh = {}, {}, {}, {}
                self._save()

    return Provider()


# ---------------------------------------------------------------------------
# Login page
# ---------------------------------------------------------------------------

_LOGIN_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Radio gateway: connect Claude</title>
<style>body{{font:16px system-ui;background:#111;color:#ddd;display:grid;place-items:center;min-height:90vh;margin:0}}
form{{background:#1b1b1b;border:1px solid #333;border-radius:10px;padding:24px;width:min(360px,90vw)}}
h1{{font-size:18px;margin:0 0 6px;color:#ffb000}}p{{color:#999;font-size:14px}}
input{{width:100%;box-sizing:border-box;padding:10px;font-size:16px;background:#000;color:#eee;border:1px solid #444;border-radius:6px}}
button{{margin-top:12px;width:100%;padding:10px;font-size:16px;background:#2a7a2a;color:#fff;border:0;border-radius:6px}}
.err{{color:#f66}}</style></head><body><form method="post" action="/login">
<h1>Connect Claude to the radio gateway</h1>
<p>Claude gets the status tools and a few changes it can undo: routing (which can key a radio),
mute, gain, SDR tuning, speaker labels and Fleet Manager acknowledge. Enter the connector passphrase.</p>{msg}
<input type="hidden" name="txn" value="{txn}">
<input type="password" name="passphrase" autocomplete="current-password" autofocus>
<button type="submit">Connect</button></form></body></html>"""


def add_login_route(server, provider):
    from starlette.responses import HTMLResponse, RedirectResponse

    @server.custom_route('/login', methods=['GET', 'POST'])
    async def login(request):
        if request.method == 'GET':
            txn = request.query_params.get('txn', '')
            return HTMLResponse(_LOGIN_HTML.format(msg='', txn=html.escape(txn)))
        form = await request.form()
        txn = str(form.get('txn', ''))
        ip = _client_ip(request.scope)
        if provider.locked_out(ip):
            log('login_locked', ip=ip)
            return HTMLResponse(_LOGIN_HTML.format(
                msg='<p class="err">Too many failed attempts. Try again in 15 minutes.</p>',
                txn=html.escape(txn)), status_code=429)
        if not check_passphrase(str(form.get('passphrase', ''))):
            provider.login_failed(ip)
            _counters['login_fail'] += 1
            log('login_fail', ip=ip)
            return HTMLResponse(_LOGIN_HTML.format(msg='<p class="err">Wrong passphrase.</p>',
                                                   txn=html.escape(txn)), status_code=401)
        target = provider.complete_login(txn)
        if not target:
            return HTMLResponse(_LOGIN_HTML.format(
                msg='<p class="err">This sign-in expired. Start again from Claude.</p>', txn=''),
                status_code=400)
        _counters['login_ok'] += 1
        log('login_ok', ip=ip)
        return RedirectResponse(target, status_code=302)


# ---------------------------------------------------------------------------
# Source-IP middleware
# ---------------------------------------------------------------------------

def _client_ip(scope) -> str:
    headers = {k.decode().lower(): v.decode() for k, v in scope.get('headers', [])}
    fwd = headers.get(IP_HEADER, '')
    if fwd:
        return fwd.split(',')[-1].strip()
    client = scope.get('client') or ('', 0)
    return client[0]


_LOCAL_HOSTS = ('127.0.0.1', 'localhost', '[::1]')


def _ip_ok(ip: str, forwarded: bool, host: str = '') -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.is_loopback and not forwarded:
        # Local testing on the box itself. A request relayed by Funnel names
        # the public host; if the proxy ever stopped adding the forwarded
        # header, it would otherwise look local and skip the range check.
        name = host.strip().lower()
        name = name.rsplit(':', 1)[0] if not name.startswith('[') else name.split(']')[0] + ']'
        return name in _LOCAL_HOSTS
    return any(addr in n for n in ANTHROPIC_NETS)


class SourceIPGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'].startswith(BROWSER_PATHS):
            return await self.app(scope, receive, send)
        hdrs = {k.decode().lower(): v.decode(errors='replace') for k, v in scope.get('headers', [])}
        forwarded = IP_HEADER in hdrs
        ip = _client_ip(scope)
        if not _ip_ok(ip, forwarded, hdrs.get('host', '')):
            _counters['ip_denied'] += 1
            log('ip_denied' if ENFORCE_IPS else 'ip_would_deny', ip=ip, path=scope['path'])
            if ENFORCE_IPS:
                await send({'type': 'http.response.start', 'status': 403,
                            'headers': [(b'content-type', b'text/plain')]})
                await send({'type': 'http.response.body', 'body': b'forbidden\n'})
                return
        return await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Server assembly
# ---------------------------------------------------------------------------

PUBLIC_URL = os.environ.get('RG_REMOTE_MCP_URL', f'http://127.0.0.1:{PORT}').rstrip('/')


def build_server():
    import mcp_server
    from mcp.server.auth.settings import (AuthSettings, ClientRegistrationOptions,
                                          RevocationOptions)
    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp.tools import Tool
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp_server.server import mcp as full

    mcp_server._register_all_tools()
    every = {t.name: t for t in full._tool_manager.list_tools()}
    missing = [n for n in REMOTE_TOOLS if n not in every]
    if missing:
        raise SystemExit(f'remote MCP: allowlisted tools not found: {missing}')
    missing = [n for n in WRITE_TOOLS if n not in every]
    if missing:
        raise SystemExit(f'remote MCP: write tools not found: {missing}')
    tools = ([every[n] for n in REMOTE_TOOLS + WRITE_TOOLS]
             + [Tool.from_function(get_context)]
             + [Tool.from_function(fn) for fn in load_extras()])

    provider = build_provider()
    host = urllib.parse.urlsplit(PUBLIC_URL).netloc
    server = FastMCP(
        name='radio-gateway',
        instructions=(
            "Robin's radio gateway and home lab. Call get_context() first for "
            'background notes, then use the status tools for live state. A few '
            'changes are allowed (routing, mute, gain, SDR tuning, speaker labels, '
            'Fleet Manager acknowledge). Routing a source to a radio sink keys that radio, '
            'so only do it when Robin asks. No PTT, TTS, restarts or config edits.'
        ),
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=PUBLIC_URL,
            resource_server_url=f'{PUBLIC_URL}/mcp',
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
        ),
        host='127.0.0.1', port=PORT,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, '127.0.0.1:*', 'localhost:*'],
            allowed_origins=['https://claude.ai', 'https://claude.com', PUBLIC_URL],
        ),
        tools=tools,
    )

    real_call = server._tool_manager.call_tool

    async def logged_call(name, arguments, *a, **kw):
        _counters['tool_calls'] += 1
        log('tool_call', tool=name, args=arguments)
        try:
            return await real_call(name, arguments, *a, **kw)
        except Exception as e:
            _counters['tool_errors'] += 1
            log('tool_error', tool=name, error=str(e)[:300])
            raise

    server._tool_manager.call_tool = logged_call
    add_login_route(server, provider)
    return server, provider


def serve():
    import uvicorn
    if not _pass_file().exists():
        raise SystemExit('No passphrase set. Run: python3 -m mcp_server.remote set-passphrase')
    server, _ = build_server()
    app = SourceIPGuard(server.streamable_http_app())
    log('start', url=PUBLIC_URL, port=PORT, tools=len(server._tool_manager.list_tools()),
        enforce_ips=ENFORCE_IPS, ip_header=IP_HEADER)
    uvicorn.run(app, host='127.0.0.1', port=PORT, log_level='warning',
                proxy_headers=False)


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'serve'
    if cmd == 'serve':
        serve()
    elif cmd == 'set-passphrase':
        print('Connector passphrase (shown once, store it in your password manager):')
        print(set_passphrase())
    elif cmd == 'revoke-all':
        build_provider().revoke_all()
        print('All clients and tokens revoked.')
    elif cmd in ('close-registration', 'open-registration'):
        build_provider().set_registration(cmd == 'open-registration')
        print('New clients can register.' if cmd == 'open-registration'
              else 'Registration closed; connected clients keep working.')
    else:
        raise SystemExit(__doc__)
