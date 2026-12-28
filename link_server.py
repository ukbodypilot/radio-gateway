#!/usr/bin/env python3
"""Gateway side of the gateway link: the server endpoints connect to, the
per-endpoint key enrollment, and the PTT time-out timer and hold counter.

Split out of gateway_link.py, which ships to every endpoint. This module
stays on the gateway: endpoints never import it, and the self-update bundle
list stays as it was (a deployed endpoint ignores bundle entries it doesn't
know, so adding a file there would strand it on an old version).
"""

import json
import os
import socket
import threading
import time
from queue import Full as _queue_full

from gateway_link import (
    GatewayLinkProtocol, _LOUD_OK_CMDS, _set_keepalive, link_register_mac,
)
from log_util import log_exc


def endpoint_key(master, name):
    """The per-endpoint key for *name* under the gateway's *master* secret."""
    import hmac
    import hashlib
    return hmac.new(master.encode('utf-8'),
                    f"radio-gateway-endpoint-key-v1|{name}".encode('utf-8'),
                    hashlib.sha256).hexdigest()


def load_or_create_master_secret(path):
    """Read the gateway's generated master secret from *path*, creating it
    (0600) on first use. Used when LINK_SECRET is blank."""
    try:
        with open(path) as f:
            secret = f.read().strip()
        if secret:
            return secret
    except OSError:
        pass
    import secrets as _secrets
    secret = _secrets.token_hex(32)
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(secret + '\n')
    os.replace(path + '.tmp', path)
    return secret


class LinkEnrollment:
    """Endpoint names that have stored their key, persisted as JSON.

    The file records a fingerprint of the master secret; if the master
    changes, every endpoint's key is invalid, so the list starts empty and
    each endpoint re-enrolls instead of being refused forever."""

    def __init__(self, path, master):
        import hashlib
        self._path = path
        self._fp = hashlib.sha256(('fp|' + master).encode('utf-8')).hexdigest()[:16]
        self._lock = threading.Lock()
        self._names = set()
        if not path:
            return   # in memory only
        try:
            with open(path) as f:
                d = json.load(f)
            if d.get('fingerprint') == self._fp:
                self._names = set(d.get('names') or [])
        except (OSError, ValueError, AttributeError):
            pass

    def __contains__(self, name):
        with self._lock:
            return name in self._names

    def add(self, name):
        with self._lock:
            if name in self._names:
                return
            self._names.add(name)
            data = {'fingerprint': self._fp, 'names': sorted(self._names)}
        if not self._path:
            return
        try:
            os.makedirs(os.path.dirname(self._path) or '.', exist_ok=True)
            with open(self._path + '.tmp', 'w') as f:
                json.dump(data, f)
            os.replace(self._path + '.tmp', self._path)
        except OSError as e:
            print(f"  [Link] Could not save enrolled endpoints: {e}")

    def names(self):
        with self._lock:
            return sorted(self._names)


class _EndpointConn:
    """State for one connected endpoint."""
    __slots__ = ('name', 'sock', 'send_lock', 'reader_thread', 'info',
                 'capabilities', 'last_heartbeat', 'audio_sink', 'addr',
                 'via_tunnel', 'ping_ms', '_ping_sent',
                 '_send_queue', '_sender_thread', '_sender_running',
                 'authenticated', 'key_pending')

    def __init__(self, name, sock, addr=None):
        self.name = name
        self.sock = sock
        self.addr = addr  # (ip, port) tuple
        self.via_tunnel = (addr[0] == '127.0.0.1') if addr else False
        self.send_lock = threading.Lock()
        self.reader_thread = None
        self.info = {}
        self.capabilities = {}
        self.last_heartbeat = time.monotonic()
        self.audio_sink = None  # set by on_register callback return value
        self.ping_ms = -1       # last measured round-trip time (-1 = no data)
        self._ping_sent = 0.0   # monotonic time when last ping was sent
        self.authenticated = False  # REGISTER carried a valid HMAC
        self.key_pending = False    # link_key_set sent, waiting for its ACK
        # Async send queue — audio frames queued here, sender thread drains
        import queue as _q
        self._send_queue = _q.Queue(maxsize=20)  # ~1s buffer at 50ms chunks
        self._sender_running = True
        self._sender_thread = threading.Thread(
            target=self._sender_loop, daemon=True, name=f"LinkSend-{name}")
        self._sender_thread.start()

    def _sender_loop(self):
        """Drain send queue to socket (dedicated thread, never blocks tick)."""
        import queue as _q
        while self._sender_running:
            try:
                frame_data = self._send_queue.get(timeout=1.0)
            except _q.Empty:
                continue
            if frame_data is None:
                break
            with self.send_lock:
                try:
                    self.sock.sendall(frame_data)
                except (OSError, ConnectionError):
                    break

    def queue_frame(self, frame_data, evict=False):
        """Queue a frame for the sender thread. Never blocks the caller.

        evict=False (audio): a full queue drops the NEW frame — losing
        50ms of audio is fine. evict=True (control): displace the oldest
        queued frame instead — the queue only fills when the socket is
        already stalled, and dropping a PTT-off there means a stuck
        transmitter.
        """
        import queue as _q
        if not evict:
            try:
                self._send_queue.put_nowait(frame_data)
            except _queue_full:
                pass  # queue full — drop rather than block the caller
            except Exception:
                log_exc()
            return
        for _ in range(self._send_queue.maxsize + 1):
            try:
                self._send_queue.put_nowait(frame_data)
                return
            except _q.Full:
                try:
                    self._send_queue.get_nowait()  # evict oldest frame
                except _q.Empty:
                    pass

    def stop_sender(self):
        """Stop the sender thread."""
        self._sender_running = False
        try:
            self._send_queue.put_nowait(None)
        except Exception:
            pass


class PttTimeOutTimer:
    """Transmit time-out timer (TOT) for one or more keyed radios.

    allow_key(key) is called on every key-on request. The first one arms a
    timer; when it expires, on_expire(key) must unkey the radio. After that
    the key stays locked out while key-on requests keep arriving (a bus that
    is still pushing audio re-requests every tick) and unlocks once they
    have paused for `relock_gap` seconds -- a fresh press, not a held one.
    released(key) is called on every key-off and clears both timer and lock.
    A limit of 0 disables the timer entirely.
    """

    def __init__(self, limit, on_expire, relock_gap=5.0):
        try:
            self.limit = float(limit or 0)
        except (TypeError, ValueError):
            self.limit = 0.0
        self._on_expire = on_expire
        self._relock_gap = relock_gap
        self._timers = {}       # key -> threading.Timer
        self._locked = {}       # key -> monotonic time of the last refused key-on
        self._lock = threading.Lock()

    def allow_key(self, key):
        if self.limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            last = self._locked.get(key)
            if last is not None:
                if now - last < self._relock_gap:
                    self._locked[key] = now
                    return False
                del self._locked[key]
            timer = self._timers.get(key)
            if timer is None or not timer.is_alive():
                timer = threading.Timer(self.limit, self._expired, args=(key,))
                timer.daemon = True
                timer.name = f'PttTOT-{key}'
                self._timers[key] = timer
                timer.start()
        return True

    def released(self, key):
        with self._lock:
            timer = self._timers.pop(key, None)
            self._locked.pop(key, None)
        if timer:
            timer.cancel()

    def _expired(self, key):
        with self._lock:
            if self._timers.get(key) is not threading.current_thread():
                return  # released or re-armed meanwhile
            self._timers.pop(key, None)
            self._locked[key] = time.monotonic()
        self._on_expire(key)


class PttHolds:
    """Who is holding each radio keyed.

    A bus and an operator can want the same radio at once. Each bus names
    itself as owner, and its release only unkeys once nobody else is holding.
    A release with no owner is a person or a safety timer: it always wins, so
    pressing PTT off can never leave the radio transmitting.
    """

    OPERATOR = 'operator'

    def __init__(self):
        self._holds = {}
        self._lock = threading.Lock()

    def key(self, name, owner=None):
        with self._lock:
            self._holds.setdefault(name, set()).add(owner or self.OPERATOR)

    def release(self, name, owner=None):
        """Drop a hold. True if the radio should now be unkeyed."""
        with self._lock:
            held = self._holds.get(name, set())
            held.discard(owner)
            if owner and held:
                return False
            self._holds.pop(name, None)
            return True

    def holders(self, name):
        with self._lock:
            return sorted(self._holds.get(name, ()))


class GatewayLinkServer:
    """Listens for multiple simultaneous endpoint connections and exchanges
    framed messages.

    Each endpoint is identified by a unique name from its REGISTER message.
    Duplicate names are rejected.

    Callbacks (all optional, called from reader thread):
        on_register(info_dict) -> object with .push_audio(pcm) method (or None)
        on_command(name, cmd_dict)
        on_disconnect(name)
        on_ack(name, ack_dict)
    """

    def __init__(self, port=9700, on_command=None,
                 on_register=None, on_disconnect=None, on_ack=None,
                 on_endpoint_status=None, on_log_lines=None,
                 supervisor=None, ptt_timeout=0, on_ptt_timeout=None,
                 bind='', secret='', enroll_new=True, enroll_path=None):
        self._port = port
        self._bind = bind or ''
        # Master secret (see "Link authentication"). Blank turns challenge
        # and enrollment off: any client may REGISTER (pre-5.1 behaviour).
        self._secret = secret or ''
        self._enroll_new = bool(enroll_new)
        self._enrolled = LinkEnrollment(enroll_path, self._secret) if self._secret else None
        self._on_command = on_command
        self._on_register = on_register
        self._on_disconnect = on_disconnect
        self._on_ack = on_ack
        self._on_endpoint_status = on_endpoint_status
        # on_log_lines(endpoint_name: str, lines: list[dict]) — invoked from
        # the reader thread when an endpoint ships a P.LOG batch. See
        # docs/endpoint_logs_design.md.
        self._on_log_lines = on_log_lines
        self._supervisor = supervisor

        self._server_sock = None
        self._stop = threading.Event()
        self._start_time = time.monotonic()
        self._DEAD_PEER_TIMEOUT = 90.0     # seconds without any frame before declaring dead
        self._REGISTER_TIMEOUT = 10.0      # seconds to wait for REGISTER after connect

        # dict keyed by endpoint name -> _EndpointConn
        self._endpoints = {}
        self._endpoints_lock = threading.RLock()

        self._accept_thread = None
        self._heartbeat_thread = None

        # Pending-ACK correlation for send_command_to_and_wait().
        # cmd_id is monotonically increasing per server instance; the endpoint
        # echoes it back inside the ACK frame and we fulfill the matching Event.
        # Older endpoints that don't echo cmd_id simply time out the waiter,
        # which then falls through to the fire-and-forget behaviour.
        import itertools as _it
        self._cmd_id_counter = _it.count(1)
        self._pending_acks = {}      # cmd_id -> (threading.Event, result_holder)
        self._pending_acks_lock = threading.Lock()

        # Transmit time-out timer for every endpoint-hosted radio. Every PTT
        # command to an endpoint (web toggles, MCP tools, bus auto-PTT) goes
        # through send_command_to, so one timer per endpoint here covers all
        # of them. on_ptt_timeout(name) lets the gateway clear its own PTT
        # bookkeeping after a forced unkey. ptt_timeout=0 disables.
        self._on_ptt_timeout = on_ptt_timeout
        self._ptt_tot = PttTimeOutTimer(ptt_timeout, self._ptt_timeout_fired)
        self._ptt_holds = PttHolds()

    # -- public API ---------------------------------------------------------

    def key_for(self, name):
        """*name*'s endpoint key, or '' when link auth is off."""
        return endpoint_key(self._secret, name) if self._secret else ''

    def is_enrolled(self, name):
        return bool(self._enrolled is not None and name in self._enrolled)

    def start(self):
        """Bind, listen, and start accept + heartbeat threads."""
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.settimeout(1.0)
        self._server_sock.bind((self._bind, self._port))
        self._server_sock.listen(8)
        print(f"  [Link] Server listening on {self._bind or '*'}:{self._port}")
        if not self._secret:
            print("  [Link] WARNING: link auth is off — any host that can "
                  "reach this port can register as any endpoint")
        elif self._enroll_new:
            print(f"  [Link] Endpoint auth on; new endpoint names enroll on first "
                  f"connect (enrolled: {', '.join(self._enrolled.names()) or 'none yet'})")
        else:
            print("  [Link] Endpoint auth on; enrolling new names is off "
                  "(LINK_ENROLL_NEW = false)")

        self._stop.clear()
        self._accept_thread = threading.Thread(target=self._accept_loop,
                                               name="LinkAccept", daemon=True)
        self._accept_thread.start()

        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop,
                                                  name="LinkHeartbeat", daemon=True)
        self._heartbeat_thread.start()

        # Publish mDNS service for auto-discovery via the gateway's
        # ProcessSupervisor (attached after init by setup_gateway_link).
        if self._supervisor is not None:
            try:
                self._supervisor.add(
                    'mdns-radiogateway',
                    ['avahi-publish-service', 'RadioGateway',
                     '_radiogateway._tcp', str(self._port)],
                    restart=True, backoff=(5, 60),
                )
                print(f"  [Link] mDNS: published _radiogateway._tcp on port {self._port}")
            except ValueError:
                pass  # already registered (server restarted)
            except Exception as e:
                print(f"  [Link] mDNS: publish failed ({e}) — endpoints must use --server")

    def stop(self):
        """Shut down server, close all connections."""
        self.release_all_ptt()
        self._stop.set()
        # Close all endpoint connections
        with self._endpoints_lock:
            names = list(self._endpoints.keys())
        for name in names:
            self._remove_endpoint(name, reason="stop")
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
        # mDNS publisher is owned by ProcessSupervisor; gateway shutdown
        # reaps it via supervisor.shutdown_all().
        if self._accept_thread:
            self._accept_thread.join(timeout=3)
        if self._heartbeat_thread:
            self._heartbeat_thread.join(timeout=3)
        print("  [Link] Server stopped")

    def send_audio_to_all(self, pcm, exclude=None):
        """Send PCM audio to all connected endpoints (async, never blocks).

        *exclude* is an optional set of endpoint names to skip.
        """
        header = GatewayLinkProtocol._HEADER.pack(GatewayLinkProtocol.AUDIO, len(pcm))
        frame_data = header + pcm
        with self._endpoints_lock:
            snapshot = list(self._endpoints.values())
        for ep in snapshot:
            if exclude and ep.name in exclude:
                continue
            try:
                ep._send_queue.put_nowait(frame_data)
            except _queue_full:
                pass  # queue full — drop
            except Exception:
                log_exc()

    def send_audio_to(self, name, pcm):
        """Send PCM audio to a specific endpoint by name."""
        self._send_to(name, GatewayLinkProtocol.AUDIO, pcm)

    def send_command_to(self, name, cmd):
        """Send a command dict to a specific endpoint by name (fire-and-forget).

        False if a PTT command was withheld: a key-on after the time-out, or a
        bus ('owner' in the command) letting go of a radio someone else holds.
        """
        if isinstance(cmd, dict) and cmd.get('cmd') == 'ptt' and 'state' in cmd:
            cmd = dict(cmd)
            owner = cmd.pop('owner', None)      # ours, not for the wire
            if cmd.get('state'):
                if not self._ptt_tot.allow_key(name):
                    return False  # timed out and still being held: stay unkeyed
                self._ptt_holds.key(name, owner)
            else:
                if not self._ptt_holds.release(name, owner):
                    return False
                self._ptt_tot.released(name)
        self._send_to(name, GatewayLinkProtocol.COMMAND,
                      json.dumps(cmd).encode('utf-8'))
        return True

    def ptt_holders(self, name):
        """Who is keying this endpoint: bus names and/or 'operator'."""
        return self._ptt_holds.holders(name)

    def release_all_ptt(self, wait=1.0):
        """Unkey every endpoint we keyed, and let the frames get out."""
        with self._endpoints_lock:
            eps = [ep for n, ep in self._endpoints.items() if self._ptt_holds.holders(n)]
        for ep in eps:
            print(f"  [Link] {ep.name}: releasing PTT")
            self.send_command_to(ep.name, {'cmd': 'ptt', 'state': False})
        deadline = time.monotonic() + wait
        while eps and time.monotonic() < deadline:
            time.sleep(0.05)
            eps = [ep for ep in eps if not ep._send_queue.empty()]

    def _forget_ptt(self, name):
        self._ptt_tot.released(name)
        self._ptt_holds.release(name)

    def _ptt_timeout_fired(self, name):
        print(f"  [Link] {name}: PTT time-out ({self._ptt_tot.limit:g}s) -- forcing unkey")
        self._ptt_holds.release(name)
        try:
            self._send_to(name, GatewayLinkProtocol.COMMAND,
                          json.dumps({'cmd': 'ptt', 'state': False}).encode('utf-8'))
        except Exception as e:
            print(f"  [Link] {name}: time-out unkey failed: {e}")
        if self._on_ptt_timeout:
            try:
                self._on_ptt_timeout(name)
            except Exception as e:
                print(f"  [Link] {name}: on_ptt_timeout callback error: {e}")

    def send_command_to_and_wait(self, name, cmd, timeout=5.0):
        """Send a command and wait up to *timeout* seconds for the endpoint's
        ACK. Returns the endpoint's result dict, or a {'ok': False, 'error':
        ...} dict on timeout / unknown endpoint. The cmd is decorated with a
        unique _cmd_id; the endpoint must echo it in the ACK for correlation.
        Endpoints that don't echo cmd_id will simply time out — the caller
        gets {'ok': False, 'error': 'timeout'} and the command still went.

        Default timeout is 5 s because the CIVController can hold its serial
        lock for several seconds at a stretch (settings poll across ~16 CI-V
        reads, each up to 1 s on a no-response opcode). Commands queue behind
        the poll and need that headroom; 2 s defaulted falsely-timed-out under
        normal load. Callers can override for known-fast commands."""
        cmd_id = next(self._cmd_id_counter)
        cmd = dict(cmd)
        cmd['_cmd_id'] = cmd_id
        ev = threading.Event()
        holder = [None]
        with self._pending_acks_lock:
            self._pending_acks[cmd_id] = (ev, holder)
        try:
            if self.send_command_to(name, cmd) is False:
                return {'ok': False, 'error': 'locked after the time-out: '
                                              'release, then key again'}
            if ev.wait(timeout):
                return holder[0] if holder[0] is not None else {'ok': False, 'error': 'empty ACK'}
            return {'ok': False, 'error': f'no ACK from {name} within {timeout}s'}
        finally:
            with self._pending_acks_lock:
                self._pending_acks.pop(cmd_id, None)

    def send_status_to(self, name, status):
        """Send a status dict to a specific endpoint by name."""
        self._send_to(name, GatewayLinkProtocol.STATUS,
                      json.dumps(status).encode('utf-8'))

    @property
    def connected_count(self):
        """Number of currently connected endpoints."""
        with self._endpoints_lock:
            return len(self._endpoints)

    def get_endpoint_names(self):
        """Return list of connected endpoint names."""
        with self._endpoints_lock:
            return list(self._endpoints.keys())

    def get_endpoint_info(self, name):
        """Return info dict for a specific endpoint, or None."""
        with self._endpoints_lock:
            ep = self._endpoints.get(name)
            if not ep:
                return None
            info = dict(ep.info)
            info['via_tunnel'] = ep.via_tunnel
            info['addr'] = f"{ep.addr[0]}:{ep.addr[1]}" if ep.addr else None
            info['ping_ms'] = ep.ping_ms
            info['enrolled'] = self.is_enrolled(name)
            return info

    # -- internal -----------------------------------------------------------

    def _send_to(self, name, frame_type, payload):
        """Thread-safe send to a specific endpoint by name.

        ALL frames go through the per-endpoint send queue so the caller
        never blocks. Control frames used to be sent inline with a blocking
        sendall — called from the BusManager tick thread for auto-PTT, a
        wedged endpoint TCP connection could stall every bus for up to the
        30s TCP_USER_TIMEOUT. When the queue is full (which means the
        socket is already stalled), control frames evict the oldest queued
        frame instead of being dropped: losing 50ms of audio is fine,
        losing a PTT-off is a stuck transmitter.
        """
        with self._endpoints_lock:
            ep = self._endpoints.get(name)
        if ep is None:
            return
        if len(payload) > GatewayLinkProtocol.MAX_PAYLOAD:
            print(f"  [Link] {name}: dropped {len(payload)}-byte frame (type {frame_type}); "
                  f"link frames are limited to {GatewayLinkProtocol.MAX_PAYLOAD} bytes")
            return
        header = GatewayLinkProtocol._HEADER.pack(frame_type, len(payload))
        frame_data = header + payload
        ep.queue_frame(frame_data,
                       evict=(frame_type != GatewayLinkProtocol.AUDIO))

    def _remove_endpoint(self, name, reason=""):
        """Remove an endpoint from the dict, close socket, notify callback."""
        with self._endpoints_lock:
            ep = self._endpoints.pop(name, None)
        self._forget_ptt(name)
        if ep:
            ep.stop_sender()
            try:
                ep.sock.close()
            except OSError:
                pass
            if self._on_disconnect:
                try:
                    self._on_disconnect(name)
                except Exception:
                    log_exc()

    def _accept_loop(self):
        """Accept thread: wait for incoming connections."""
        while not self._stop.is_set():
            try:
                conn, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                continue

            print(f"  [Link] Endpoint connected from {addr[0]}:{addr[1]}")
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

            # Start a reader thread for this new socket — it will wait for
            # REGISTER as its first frame.
            t = threading.Thread(
                target=self._reader_loop, args=(conn, addr),
                name=f"LinkReader-{addr[0]}:{addr[1]}", daemon=True)
            t.start()

    def _reader_loop(self, sock, addr):
        """Read frames from a connected endpoint until disconnect.

        The first frame must be REGISTER (within _REGISTER_TIMEOUT seconds).
        After registration, frames are dispatched by type.
        """
        P = GatewayLinkProtocol
        ep_name = None
        try:
            # --- Challenge, then wait for REGISTER as first frame ---
            sock.settimeout(self._REGISTER_TIMEOUT)
            nonce = None
            if self._secret:
                nonce = os.urandom(16).hex()
                P.send_frame(sock, P.CHALLENGE,
                             json.dumps({'nonce': nonce, 'v': 1}).encode('utf-8'))
            result = P.recv_frame(sock)
            if result is None:
                print(f"  [Link] {addr[0]}:{addr[1]} disconnected before REGISTER")
                return
            ftype, payload = result
            if ftype != P.REGISTER:
                print(f"  [Link] {addr[0]}:{addr[1]} first frame was not REGISTER (type={ftype}), closing")
                try:
                    P.send_frame(sock, P.COMMAND,
                                 json.dumps({"error": "first frame must be REGISTER"}).encode('utf-8'))
                except (OSError, ConnectionError):
                    pass
                return

            sock.settimeout(120.0)  # must exceed DEAD_PEER_TIMEOUT (90s) so dead-peer check fires first
            _set_keepalive(sock)

            import datetime as _dt
            _conn_ts = _dt.datetime.now().strftime('%H:%M:%S')

            info = json.loads(payload)
            ep_name = info.get('name', '')
            if not ep_name:
                print(f"  [Link] {addr[0]}:{addr[1]} REGISTER missing name, closing")
                try:
                    P.send_frame(sock, P.COMMAND,
                                 json.dumps({"error": "REGISTER must include 'name'"}).encode('utf-8'))
                except (OSError, ConnectionError):
                    pass
                return

            # Authenticate before anything else, so a client without its
            # key can't evict the real endpoint below.
            _authed = False
            _enrolling = False
            if nonce is not None:
                import hmac as _hmac
                _mac = str(info.get('auth') or '')
                _want = link_register_mac(self.key_for(ep_name), nonce, ep_name)
                if _mac and _hmac.compare_digest(_mac, _want):
                    _authed = True
                elif ep_name not in self._enrolled and self._enroll_new:
                    # Trust on first use. A wrong key for a name we never
                    # enrolled (e.g. the master secret changed) re-enrolls too.
                    _enrolling = True
                else:
                    _why = ('enrolled name, ' + ('bad' if _mac else 'no') + ' key'
                            if ep_name in self._enrolled
                            else 'not enrolled and LINK_ENROLL_NEW is off')
                    print(f"  [Link] {addr[0]}:{addr[1]} REGISTER as '{ep_name}' "
                          f"refused: {_why}")
                    try:
                        P.send_frame(sock, P.COMMAND, json.dumps(
                            {"error": f"link auth failed ({_why})"}).encode('utf-8'))
                    except (OSError, ConnectionError):
                        pass
                    ep_name = None  # nothing registered; finally has nothing to remove
                    return

            # Check for duplicate name — evict the stale entry and accept the new one
            with self._endpoints_lock:
                if ep_name in self._endpoints:
                    old = self._endpoints[ep_name]
                    print(f"  [Link] Endpoint '{ep_name}' reconnected from "
                          f"{addr[0]}:{addr[1]}, replacing stale connection")
                    # Stop the old sender thread too — closing only the socket
                    # left it alive polling an orphaned queue at 1 Hz forever
                    # (one leaked LinkSend thread per reconnect-with-same-name).
                    old.stop_sender()
                    try:
                        old.sock.close()
                    except OSError:
                        pass

                # Build endpoint and store
                ep = _EndpointConn(ep_name, sock, addr)
                info.pop('auth', None)
                ep.info = info
                ep.authenticated = _authed
                ep.key_pending = _enrolling
                ep.reader_thread = threading.current_thread()
                caps = info.get('capabilities', {})
                ep.capabilities = caps if isinstance(caps, dict) else {}
                self._endpoints[ep_name] = ep

            enabled = [k for k, v in ep.capabilities.items() if v]
            print(f"  [{_conn_ts}] [Link] Endpoint registered: {ep_name} "
                  f"from={addr[0]}:{addr[1]} "
                  f"plugin={info.get('plugin', '?')} "
                  f"caps={enabled}")

            if _authed:
                self._enrolled.add(ep_name)
            elif _enrolling:
                print(f"  [Link] {ep_name}: not enrolled yet — sending its key "
                      f"(trust on first use)")
                self.send_command_to(ep_name, {'cmd': 'link_key_set',
                                               'key': self.key_for(ep_name)})

            # A radio we keyed before the link dropped may still be keyed, and
            # nobody is holding it any more. Current endpoints release it
            # themselves; this covers the ones that don't.
            self._forget_ptt(ep_name)
            if ep.capabilities.get('ptt'):
                self.send_command_to(ep_name, {'cmd': 'ptt', 'state': False})

            # Call on_register — return value is the audio sink for this endpoint
            if self._on_register:
                audio_sink = self._on_register(info)
                ep.audio_sink = audio_sink

            # --- Main frame dispatch loop ---
            _frame_count = 0
            _last_frame_time = time.monotonic()
            while not self._stop.is_set():
                try:
                    result = P.recv_frame(sock)
                except socket.timeout:
                    _silence = time.monotonic() - _last_frame_time
                    _now = _dt.datetime.now().strftime('%H:%M:%S')
                    print(f"  [{_now}] [Link] {ep_name}: DISCONNECT reason=socket_timeout "
                          f"frames={_frame_count} silence={_silence:.1f}s peer={addr[0]}")
                    result = None
                if result is None:
                    _silence = time.monotonic() - _last_frame_time
                    _now = _dt.datetime.now().strftime('%H:%M:%S')
                    print(f"  [{_now}] [Link] {ep_name}: DISCONNECT reason=recv_none "
                          f"frames={_frame_count} silence={_silence:.1f}s peer={addr[0]}")
                    break
                _frame_count += 1
                _last_frame_time = time.monotonic()
                ftype, payload = result
                # Any frame is proof of life
                ep.last_heartbeat = _last_frame_time
                try:
                    if ftype == P.AUDIO:
                        if ep.audio_sink:
                            ep.audio_sink.push_audio(payload)
                    elif ftype == P.COMMAND:
                        if self._on_command:
                            self._on_command(ep_name, json.loads(payload))
                    elif ftype == P.ACK:
                        ack = json.loads(payload)
                        cmd_name = ack.get('cmd', ack.get('cmd_id', '?'))
                        ok = ack.get('ok', False)
                        if cmd_name == 'link_key_set' and getattr(ep, 'key_pending', False):
                            ep.key_pending = False
                            if ok:
                                self._enrolled.add(ep_name)
                                print(f"  [Link] {ep_name}: stored its key — enrolled; "
                                      f"it must authenticate from now on")
                            else:
                                print(f"  [Link] {ep_name}: could not store its key "
                                      f"durably ({(ack.get('result') or {}).get('error', '?')}); "
                                      f"left unenrolled so a reboot can't lock it out")
                        # Fulfill any pending send_command_to_and_wait() waiter
                        # before invoking on_ack — the HTTP caller is blocked.
                        _cid = ack.get('_cmd_id')
                        if _cid is not None:
                            with self._pending_acks_lock:
                                _waiter = self._pending_acks.get(_cid)
                            if _waiter is not None:
                                _ev, _holder = _waiter
                                _holder[0] = ack.get('result', {})
                                _ev.set()
                        if cmd_name == 'ping' and ep._ping_sent > 0:
                            ep.ping_ms = round((time.monotonic() - ep._ping_sent) * 1000, 1)
                            # Same guard as link_endpoint_up below: this
                            # module also runs on endpoints, which have no
                            # metrics module, so a failed import is expected.
                            try:
                                import metrics as _m
                                _m.link_endpoint_ping_ms.labels(endpoint=ep.name).set(ep.ping_ms)
                            except Exception:
                                log_exc()
                        elif cmd_name not in ('status', 'ping'):
                            # Suppress per-cmd ACK lines for high-volume
                            # routine commands (knob chase, periodic state)
                            # unless they failed. _LOUD_OK_CMDS get logged
                            # even on success so one-shot user actions
                            # leave a breadcrumb.
                            if (not ok) or cmd_name in _LOUD_OK_CMDS:
                                print(f"  [Link] ACK received from {ep_name}: cmd={cmd_name} ok={ok}")
                        if self._on_ack:
                            try:
                                self._on_ack(ep_name, ack)
                            except Exception as e:
                                print(f"  [Link] ACK callback error: {e}")
                    elif ftype == P.STATUS:
                        ep.last_heartbeat = time.monotonic()
                        if self._on_endpoint_status:
                            try:
                                status = json.loads(payload)
                                self._on_endpoint_status(ep_name, status)
                            except (json.JSONDecodeError, Exception):
                                pass
                    elif ftype == P.REGISTER:
                        # Re-registration not allowed; ignore
                        print(f"  [Link] Ignoring duplicate REGISTER from {ep_name}")
                    elif ftype == P.LOG:
                        # Endpoint stdout/stderr line batch — append to the
                        # per-endpoint rotating log file. Failure here must
                        # not kill the link reader.
                        if self._on_log_lines:
                            try:
                                msg = json.loads(payload)
                                _lines = msg.get('lines') or []
                                if _lines:
                                    self._on_log_lines(ep_name, _lines)
                            except json.JSONDecodeError as e:
                                print(f"  [Link] Bad JSON in LOG from {ep_name}: {e}")
                            except Exception as e:
                                print(f"  [Link] LOG handler error for {ep_name}: {e}")
                except json.JSONDecodeError as e:
                    print(f"  [Link] Bad JSON from {ep_name}: {e}")
                except Exception as e:
                    print(f"  [Link] Callback error for {ep_name}: {e}")

        except socket.timeout:
            import datetime as _dt
            print(f"  [{_dt.datetime.now().strftime('%H:%M:%S')}] [Link] {addr[0]}:{addr[1]} REGISTER timeout, closing")
        except Exception as e:
            if not self._stop.is_set():
                import traceback
                import datetime as _dt
                print(f"  [{_dt.datetime.now().strftime('%H:%M:%S')}] [Link] Reader error for {ep_name or addr}: {e}")
                traceback.print_exc()
        finally:
            # Remove from endpoints dict (only if this reader owns the entry)
            _reader_removed = False
            if ep_name:
                with self._endpoints_lock:
                    existing = self._endpoints.get(ep_name)
                    if existing is not None and existing.sock is sock:
                        del self._endpoints[ep_name]
                        _reader_removed = True
                        self._forget_ptt(ep_name)
            try:
                sock.close()
            except OSError:
                pass
            if ep_name and _reader_removed:
                import datetime as _dt
                print(f"  [{_dt.datetime.now().strftime('%H:%M:%S')}] [Link] Endpoint disconnected: {ep_name} peer={addr[0]}")
                if self._on_disconnect:
                    try:
                        self._on_disconnect(ep_name)
                    except Exception:
                        log_exc()

    def _heartbeat_loop(self):
        """Send heartbeat every 5s to all endpoints; detect dead peers."""
        while not self._stop.is_set():
            self._stop.wait(5.0)
            if self._stop.is_set():
                break
            uptime = time.monotonic() - self._start_time
            hb_payload = json.dumps({"type": "heartbeat", "uptime": round(uptime, 1)}).encode('utf-8')
            now = time.monotonic()

            with self._endpoints_lock:
                snapshot = list(self._endpoints.values())

            dead = []
            _ping_payload = json.dumps({"cmd": "ping"}).encode('utf-8')
            for ep in snapshot:
                # Send heartbeat + ping via the send queue — an inline
                # sendall to one wedged endpoint used to block this loop
                # (and dead-peer detection for every other endpoint) while
                # holding the send_lock the audio sender also needs.
                _hdr = GatewayLinkProtocol._HEADER
                ep.queue_frame(
                    _hdr.pack(GatewayLinkProtocol.STATUS, len(hb_payload)) + hb_payload,
                    evict=True)
                ep._ping_sent = time.monotonic()
                ep.queue_frame(
                    _hdr.pack(GatewayLinkProtocol.COMMAND, len(_ping_payload)) + _ping_payload,
                    evict=True)
                # Dead peer detection
                if ep.last_heartbeat > 0:
                    silence = now - ep.last_heartbeat
                    if silence > self._DEAD_PEER_TIMEOUT:
                        dead.append((ep.name, silence))

            for name, silence in dead:
                print(f"  [Link] Dead peer detected: {name} — {silence:.1f}s silent, closing")
                self._remove_endpoint(name, reason="dead_peer")

            try:
                import metrics as _m
                _dead_names = {n for n, _ in dead}
                for ep in snapshot:
                    _m.link_endpoint_up.labels(endpoint=ep.name).set(
                        0 if ep.name in _dead_names else 1)
            except Exception:
                log_exc()
