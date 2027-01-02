#!/usr/bin/env python3
"""
link_endpoint.py -- Standalone Gateway Link endpoint.

Connects to a Radio Gateway master and streams duplex audio with
command support. Hardware is abstracted via plugins.

Usage:
    python3 link_endpoint.py --server HOST:PORT --name NAME [--plugin audio] [--device DEVICE]

Examples:
    python3 tools/link_endpoint.py --server 192.168.2.140:9700 --name garage-radio
    python3 tools/link_endpoint.py --server 192.168.2.140:9700 --name garage-radio --plugin audio --device hw:1,0
    python3 tools/link_endpoint.py --server 192.168.2.140:9700 --name garage-aioc --plugin aioc
    python3 tools/link_endpoint.py --server 192.168.2.140:9700 --name mobile-kv4p --plugin kv4p --device /dev/ttyUSB0
"""

import argparse
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time

# Make BOTH this script's directory and its parent importable. CRITICAL: insert
# the script directory AFTER the parent so it ends up at sys.path[0] and any
# duplicate module name (e.g. d75_link_plugin.py existing in both locations)
# resolves to the run/ copy that the deploy mechanism keeps current.
#
# Previously only the parent was added, and Python's default sys.path[0] (the
# script's directory) got pre-empted by the explicit insert. Result: when a
# stale copy existed in the parent directory, it shadowed the deployed copy in
# run/ for weeks — fixes pushed to the plugin were silently ignored. See git
# blame for the incident write-up.
_RUN_DIR = os.path.dirname(os.path.abspath(__file__))
_PARENT_DIR = os.path.dirname(_RUN_DIR)
sys.path.insert(0, _PARENT_DIR)      # parent — fallback for legacy imports
sys.path.insert(0, _RUN_DIR)         # run dir — wins (deploys go here)

try:
    from gateway_link import GatewayLinkClient, AudioPlugin, AIOCPlugin, discover_gateway
    from gateway_link import (BUNDLE_SIG_HEADER, ENDPOINT_NAME_HEADER,
                              link_secret_filename, load_link_secret, verify_bundle)
except ImportError as e:
    print(f"[Endpoint] Failed to import gateway_link: {e}")
    print("[Endpoint] Make sure gateway_link.py is in the parent directory.")
    sys.exit(1)


# log_exc comes from gateway_link (which falls back to its own copy when the
# gateway's log_util is not on this machine). An endpoint still running an
# older gateway_link has neither; stay quiet there rather than fail to start.
try:
    from gateway_link import log_exc
except Exception:
    def log_exc(*_a, **_k):
        pass

def _link_secret():
    """This endpoint's link key: $RADIO_GATEWAY_LINK_SECRET (how the gateway
    hands it to the kv4p endpoints it starts), or the link_secret file the
    gateway's key delivery wrote, in the run dir or its parent (the parent
    survives a reboot on read-only-root Pis that run from tmpfs)."""
    return (load_link_secret(_RUN_DIR, _ENDPOINT_NAME)
            or load_link_secret(_PARENT_DIR, _ENDPOINT_NAME))


def _tmpfs_layout():
    """True when this runs from <base>/run on a read-only-root Pi, where
    only <base> survives a reboot (same test the updater uses)."""
    return os.path.isdir(os.path.join(_PARENT_DIR, 'run'))


def _write_private(path, text):
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    os.replace(path + '.tmp', path)


def _store_link_key(key):
    """Save the key the gateway delivered. Returns (durable, error).

    durable is False when it couldn't be written where it survives a
    reboot; the gateway then keeps this endpoint unenrolled (it may
    register without a key), so losing the key can't lock it out."""
    try:
        _write_private(os.path.join(_RUN_DIR, link_secret_filename(_ENDPOINT_NAME)), key + '\n')
    except OSError as e:
        return False, f'write failed: {e}'
    if not _tmpfs_layout():
        return True, ''
    try:
        subprocess.run(['sudo', '-n', 'mount', '-o', 'remount,rw', '/'],
                       capture_output=True, timeout=5)
        try:
            _write_private(os.path.join(_PARENT_DIR, link_secret_filename(_ENDPOINT_NAME)), key + '\n')
        finally:
            subprocess.run(['sudo', '-n', 'mount', '-o', 'remount,ro', '/'],
                           capture_output=True, timeout=5)
        return True, ''
    except Exception as e:
        return False, f'persist to {_PARENT_DIR} failed: {e}'


# Set in main(): the update request names the endpoint so the gateway signs
# with its key, and an unsigned bundle is accepted only from a gateway that
# didn't challenge us (one from before link auth, e.g. after a revert).
_ENDPOINT_NAME = None
_LINK_CLIENT = None


# ---------------------------------------------------------------------------
# Plugin registry
# ---------------------------------------------------------------------------

_PLUGINS = {
    'audio': AudioPlugin,
    'aioc': AIOCPlugin,
}

# Commands whose "OK" result we DO want to log even on success — typically
# one-shots a human triggered (mode change, reconnect, write-to-memory) or
# state transitions worth a breadcrumb. Everything else (knob chase, status
# polls, etc.) only logs when it FAILS, so the log stays readable.
_LOUD_OK_CMDS = {
    'mode', 'reconnect', 'memory_write', 'memory_clear', 'memory_to_vfo',
    'call_channel', 'vfo', 'vfo_swap', 'vfo_equalize',
    'tx_interlock', 'ptt', 'cat',
}


# Lazy-load optional plugins that have extra dependencies
def _load_d75():
    from d75_link_plugin import D75Plugin
    return D75Plugin

def _load_ic7100():
    from ic7100_link_plugin import IC7100Plugin
    return IC7100Plugin

def _load_kv4p():
    from kv4p_link_plugin import KV4PPlugin
    return KV4PPlugin

def _load_display():
    from display_link_plugin import DisplayPlugin
    return DisplayPlugin

_LAZY_PLUGINS = {
    'display': _load_display,
    'd75':    _load_d75,
    'ic7100': _load_ic7100,
    'kv4p':   _load_kv4p,
}


def load_plugin(name):
    """Load a plugin by name. Built-in: 'audio', 'aioc', 'd75'."""
    cls = _PLUGINS.get(name)
    if not cls:
        loader = _LAZY_PLUGINS.get(name)
        if loader:
            try:
                cls = loader()
            except ImportError as e:
                print(f"[Endpoint] Plugin '{name}' import failed: {e}")
                sys.exit(1)
    if not cls:
        available = ', '.join(sorted(list(_PLUGINS.keys()) + list(_LAZY_PLUGINS.keys())))
        print(f"[Endpoint] Unknown plugin: {name}. Available: {available}")
        sys.exit(1)
    return cls()


def list_audio_devices():
    """List available audio devices (requires pyaudio)."""
    try:
        import pyaudio
    except ImportError:
        print("[Endpoint] pyaudio not installed -- cannot list devices.")
        print("[Endpoint] Install with: pip install pyaudio")
        return
    pa = pyaudio.PyAudio()
    print(f"[Endpoint] Audio devices ({pa.get_device_count()}):")
    for i in range(pa.get_device_count()):
        try:
            info = pa.get_device_info_by_index(i)
            direction = []
            if info.get('maxInputChannels', 0) > 0:
                direction.append('IN')
            if info.get('maxOutputChannels', 0) > 0:
                direction.append('OUT')
            tag = '/'.join(direction) if direction else '---'
            print(f"  [{i}] {info['name']}  ({tag})")
        except Exception:
            continue
    pa.terminate()


def parse_server(server_str):
    """Parse 'host:port' string. Returns (host, port) or exits on error."""
    if ':' not in server_str:
        print(f"[Endpoint] Invalid server address: {server_str}")
        print("[Endpoint] Expected format: HOST:PORT (e.g. 192.168.2.140:9700)")
        sys.exit(1)
    parts = server_str.rsplit(':', 1)
    host = parts[0]
    try:
        port = int(parts[1])
        if not (1 <= port <= 65535):
            raise ValueError("port out of range")
    except ValueError:
        print(f"[Endpoint] Invalid port in '{server_str}' -- must be 1-65535")
        sys.exit(1)
    return host, port


# ---------------------------------------------------------------------------
# Status reporter -- periodic status to master
# ---------------------------------------------------------------------------

class StatusReporter:
    """Sends periodic status frames to the master gateway."""

    def __init__(self, client, plugin, interval=10.0):
        self._client = client
        self._plugin = plugin
        self._interval = interval
        self._stop = threading.Event()
        self._thread = None
        self._start_time = time.monotonic()

    def start(self):
        self._thread = threading.Thread(target=self._run,
                                        name="EndpointStatus", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self):
        # Poll at 100ms intervals, send status when dirty or interval elapsed.
        # 100ms (vs 250) lets fast-changing state — e.g. the IC-7100 TX power
        # meters — reach the gateway promptly; idle endpoints still only send
        # on dirty/interval, so the extra wakeups cost nothing meaningful.
        _last_send = 0
        while not self._stop.is_set():
            self._stop.wait(0.1)
            if self._stop.is_set():
                break
            _dirty = getattr(self._plugin, '_status_dirty', False)
            _elapsed = time.monotonic() - _last_send
            if _dirty or _elapsed >= self._interval:
                if _dirty:
                    self._plugin._status_dirty = False
                if self._client.connected:
                    try:
                        status = self._plugin.get_status()
                        status['uptime'] = round(time.monotonic() - self._start_time, 1)
                        status['code_version'] = _compute_local_version()
                        self._client.send_status(status)
                        _last_send = time.monotonic()
                    except Exception as e:
                        print(f"[Endpoint] Status send error: {e}")


# ---------------------------------------------------------------------------
# Gain utility
# ---------------------------------------------------------------------------

def apply_gain(pcm, gain):
    """Apply a gain multiplier to 16-bit signed LE PCM audio in-place."""
    if gain == 1.0:
        return pcm
    samples = struct.unpack(f'<{len(pcm) // 2}h', pcm)
    gained = []
    for s in samples:
        v = int(s * gain)
        # Clamp to int16 range
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        gained.append(v)
    return struct.pack(f'<{len(gained)}h', *gained)


# ---------------------------------------------------------------------------
# Self-update — check gateway for newer endpoint code
# ---------------------------------------------------------------------------

# The files the gateway's update bundle may contain. MUST stay identical to
# _ENDPOINT_FILES in web_routes_updates.py, in the same order (see below). The
# updater writes nothing else: a bundle entry outside this list, such as
# "../../.bashrc", is ignored.
_UPDATE_FILES = ['gateway_link.py', 'link_endpoint.py', 'log_shipper.py',
                 'd75_link_plugin.py', 'remote_bt_proxy.py']
# A display endpoint also takes these; must match _DISPLAY_FILES on the gateway.
_DISPLAY_FILES = ['display_link_plugin.py', 'rgpanel.py', 'listen.py']
_ENDPOINT_KIND = ''     # 'display' for a display endpoint; set by main()


def _update_files():
    if _ENDPOINT_KIND == 'display':
        return _UPDATE_FILES + _DISPLAY_FILES
    return _UPDATE_FILES


def _compute_local_version():
    """Compute hash of local endpoint files.

    This list MUST stay identical to _ENDPOINT_FILES in web_routes_updates.py,
    in the same order — the gateway hashes its copies the same way and the
    two are compared directly. They had drifted (log_shipper.py was missing
    here), so the hashes could never match: every check logged "New version
    available", downloaded the whole ~225 KB bundle, found the contents
    identical and logged "Files unchanged despite version mismatch". Updates
    still worked (the per-file content compare is what actually gates them)
    but the version signal was pure noise, which is exactly the signal you
    need when a deploy silently fails.
    """
    import hashlib
    h = hashlib.sha256()
    _dir = os.path.dirname(os.path.abspath(__file__))
    for fname in _update_files():
        path = os.path.join(_dir, fname)
        if os.path.isfile(path):
            with open(path, 'rb') as f:
                h.update(f.read())
    return h.hexdigest()[:16]


# Serializes concurrent update attempts so startup, on_connect and the
# hourly checker don't race on the file write. Non-blocking acquire: if
# an update is already in flight, the next caller is a no-op.
_update_lock = threading.Lock()


def _check_for_update(gateway_url):
    """Check gateway for newer endpoint code. Returns True if updated + restart needed."""
    if not _update_lock.acquire(blocking=False):
        return False
    try:
        return _check_for_update_locked(gateway_url)
    finally:
        _update_lock.release()


def _check_for_update_locked(gateway_url):
    import urllib.request, base64
    try:
        # Check version
        local_ver = _compute_local_version()
        kind = {'X-Endpoint-Kind': _ENDPOINT_KIND} if _ENDPOINT_KIND else {}
        req = urllib.request.Request(f'{gateway_url}/api/endpoint/version', headers=kind)
        resp = urllib.request.urlopen(req, timeout=10)
        remote = json.loads(resp.read())
        remote_ver = remote.get('version', '')

        if remote_ver == local_ver:
            print(f"[Update] Code is up to date (v={local_ver})")
            return False

        print(f"[Update] New version available: local={local_ver} remote={remote_ver}")

        # Download files
        req = urllib.request.Request(f'{gateway_url}/api/endpoint/files', headers=kind)
        if _ENDPOINT_NAME:
            req.add_header(ENDPOINT_NAME_HEADER, _ENDPOINT_NAME)
        resp = urllib.request.urlopen(req, timeout=30)
        bundle = json.loads(resp.read())
        _sig = resp.headers.get(BUNDLE_SIG_HEADER, '')

        _dir = os.path.dirname(os.path.abspath(__file__))
        received = {fname: base64.b64decode(b64data) for fname, b64data in bundle.items()}
        files = {}
        for fname, content in received.items():
            if fname not in _update_files():
                print(f"[Update] Ignoring unexpected bundle entry {fname!r}")
                continue
            files[fname] = content

        # With a key, only run code the gateway signed with it: an unsigned
        # or wrongly signed bundle came from something else answering on
        # the gateway's address. One exception so a rollback can't strand
        # us: a gateway that didn't challenge our last connection predates
        # link auth and can't sign, so its unsigned bundle is accepted.
        _secret = _link_secret()
        _old_gw = _LINK_CLIENT is not None and _LINK_CLIENT.gateway_challenged is False
        if _secret and verify_bundle(_secret, received, _sig):
            pass
        elif _secret and not (_old_gw and not _sig):
            print(f"[Update] REFUSED: bundle signature "
                  f"{'invalid' if _sig else 'missing'} for this endpoint's key")
            return False
        elif _secret:
            print("[Update] Gateway has no link auth (older version) — "
                  "installing its unsigned bundle")
        else:
            print("[Update] No link key yet — installing an unsigned bundle")

        updated = 0
        for fname, content in files.items():
            path = os.path.join(_dir, fname)
            # Check if content actually changed
            try:
                with open(path, 'rb') as f:
                    if f.read() == content:
                        continue
            except FileNotFoundError:
                pass
            with open(path, 'wb') as f:
                f.write(content)
            updated += 1
            print(f"[Update] Updated: {fname} ({len(content)} bytes)")

        if updated > 0:
            print(f"[Update] {updated} file(s) updated — restarting...")
            # Try to persist updates to base dir (survives reboot on ro root)
            _base = os.path.join(_dir, '..')
            if os.path.isdir(os.path.join(_base, 'run')):
                # We're in a tmpfs /run subdir — persist to parent
                try:
                    subprocess.run(['sudo', '-n', 'mount', '-o', 'remount,rw', '/'],
                                   capture_output=True, timeout=5)
                    for fname, content in files.items():
                        _ppath = os.path.join(_base, fname)
                        with open(_ppath, 'wb') as pf:
                            pf.write(content)
                    subprocess.run(['sudo', '-n', 'mount', '-o', 'remount,ro', '/'],
                                   capture_output=True, timeout=5)
                    print(f"[Update] Persisted to base dir")
                except Exception as pe:
                    print(f"[Update] Persist failed (ok, tmpfs has new code): {pe}")
            return True
        else:
            print(f"[Update] Files unchanged despite version mismatch")
            return False

    except Exception as e:
        print(f"[Update] Check failed: {e} (continuing with current code)")
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

class PttLease:
    """The gateway's key on this radio. It ends when the gateway does.

    Only the gateway's own time-out timer limited a transmission, and that
    timer dies with the link: an endpoint cut off while keyed stayed keyed.
    So the key is dropped here when the link closes, when nothing has been
    heard from the gateway for SILENCE seconds (it sends a heartbeat every 5),
    and before this process restarts or exits. A release the radio does not
    accept is retried until it does, or until the gateway gives a new order.

    Keying by the endpoint itself (packet, the radio's own mic) is not touched.
    """

    SILENCE = 15.0

    def __init__(self, plugin):
        self._plugin = plugin
        self._lock = threading.RLock()
        self._heard_at = time.monotonic()
        self._orders = 0
        self.held = False

    def heard(self):
        self._heard_at = time.monotonic()

    def ptt(self, cmd):
        """Carry out a PTT command from the gateway."""
        with self._lock:
            self._orders += 1
            release = 'state' in cmd and not cmd['state']
            if not release:
                # Before the attempt: a key-on that reports failure may still
                # have keyed the radio.
                self.held = True
                self._watch()
            result = self._plugin.execute(cmd)
            ok = isinstance(result, dict) and result.get('ok')
            if ok and (release or result.get('ptt') is False):
                self.held = False
            return result

    def release(self, why, tries=3):
        """Unkey if the gateway had keyed. Keeps trying in the background."""
        with self._lock:
            if not self.held:
                return
            order = self._orders
        print(f"[Endpoint] Keyed by the gateway, and {why} -- unkeying")
        for _ in range(tries):
            if self._try_release(order):
                return
            time.sleep(0.2)
        print("[Endpoint] WARNING: the radio did not accept the unkey, still trying")
        threading.Thread(target=self._keep_releasing, args=(order,),
                         daemon=True, name='ptt-release').start()

    def _try_release(self, order):
        """True when there is nothing left to do."""
        with self._lock:
            if not self.held or self._orders != order:
                return True
            try:
                result = self._plugin.execute({'cmd': 'ptt', 'state': False})
            except Exception as e:
                result = {'ok': False, 'error': str(e)}
            if isinstance(result, dict) and result.get('ok'):
                self.held = False
                print("[Endpoint] Unkeyed")
            return not self.held

    def _keep_releasing(self, order):
        while not self._try_release(order):
            time.sleep(1.0)

    def _watch(self):
        if not getattr(self, '_watching', False):
            self._watching = True
            threading.Thread(target=self._watch_loop, daemon=True,
                             name='ptt-watch').start()

    def _watch_loop(self):
        while True:
            time.sleep(min(1.0, self.SILENCE / 4))
            if self.held and time.monotonic() - self._heard_at > self.SILENCE:
                self.release(f'nothing heard from it for {self.SILENCE:g}s')
                self.heard()        # one attempt per silence; it retries by itself


def _build_arg_parser():
    parser = argparse.ArgumentParser(
        description='Gateway Link Endpoint -- connect to a Radio Gateway master '
                    'and stream duplex audio.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Examples:\n'
               '  %(prog)s --server 192.168.2.140:9700 --name garage-radio\n'
               '  %(prog)s --server 192.168.2.140:9700 --name garage --device hw:1,0\n'
               '  %(prog)s --list-devices\n')

    parser.add_argument('--server', help='Gateway address HOST:PORT')
    parser.add_argument('--name', help='Endpoint name (shown on master dashboard)')
    parser.add_argument('--plugin', default='audio',
                        help='Hardware plugin (default: audio)')
    parser.add_argument('--device', default='',
                        help='Audio/serial device name, index, or path')
    parser.add_argument('--rate', type=int, default=48000,
                        help='Sample rate in Hz (default: 48000)')
    parser.add_argument('--gain', type=float, default=1.0,
                        help='Input gain multiplier (default: 1.0)')
    parser.add_argument('--plugin-config-json', default='',
                        help='Extra plugin config as JSON (merged into plugin_config dict). '
                             'Used by kv4p/ic7100/etc. for per-instance knobs '
                             '(e.g. \'{"default_freq":147.435,"squelch":2}\')')
    parser.add_argument('--status-interval', type=float, default=10.0,
                        help='Status report interval in seconds (default: 10)')
    parser.add_argument('--tunnel-url',
                        help='WebSocket tunnel URL (wss://xxx.trycloudflare.com/ws/link)')
    parser.add_argument('--gdrive-remote', default='gdrive',
                        help='rclone remote name for Google Drive (default: gdrive)')
    parser.add_argument('--gdrive-folder', default='radio-gateway',
                        help='Google Drive folder path (default: radio-gateway)')
    parser.add_argument('--rclone-config', default='',
                        help='Path to rclone.conf (default: system default)')
    parser.add_argument('--no-update', action='store_true',
                        help='Skip self-update check on startup')
    parser.add_argument('--list-devices', action='store_true',
                        help='List available audio devices and exit')

    return parser


def _startup_update_check(args):
    """Self-update before anything starts: the LAN gateway first, then the
    tunnel. Restarts this process (with --no-update) if new code came."""
    _update_url = None
    if args.server:
        _host = args.server.rsplit(':', 1)[0]
        _update_url = f'http://{_host}:8080'
    if _update_url and _check_for_update(_update_url):
        os.execv(sys.executable, [sys.executable] + sys.argv + ['--no-update'])
    elif args.tunnel_url:
        # Try via tunnel (convert wss:// ws link to https:// base)
        _tun = args.tunnel_url.replace('wss://', 'https://').replace('ws://', 'http://')
        _tun = _tun.replace('/ws/link', '')
        if _check_for_update(_tun):
            os.execv(sys.executable, [sys.executable] + sys.argv + ['--no-update'])


def _load_cached_settings(path):
    """settings.json next to this file (the tunnel URL cache), or {}."""
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _resolve_server(args):
    """(host, port) from --server, or found by mDNS; (None, None) if
    neither, leaving the tunnel as the way in."""
    if args.server:
        return parse_server(args.server)
    print("[Endpoint] No --server specified — discovering gateway via mDNS...")
    result = discover_gateway(timeout=10)
    if result:
        return result
    print("[Endpoint] mDNS discovery failed — will use tunnel fallback")
    return None, None


def _make_tunnel_resolver(args, settings, settings_path):
    """A function that fetches the tunnel URL from Google Drive via rclone
    and caches it in settings.json; None if it can't."""
    def _resolve_tunnel_url():
        try:
            cmd = ['rclone']
            if args.rclone_config:
                cmd += ['--config', args.rclone_config]
            cmd += ['cat', f'{args.gdrive_remote}:{args.gdrive_folder}/tunnel_url.json']
            r = __import__('subprocess').run(cmd, capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                data = json.loads(r.stdout)
                url = data.get('ws_link')
                if url:
                    print(f"  [Link] Tunnel URL from Drive: {url}")
                    # Cache it
                    settings['tunnel_url'] = url
                    try:
                        with open(settings_path, 'w') as f:
                            json.dump(settings, f, indent=2)
                    except Exception:
                        log_exc()
                    return url
        except Exception as e:
            print(f"  [Link] Drive URL fetch failed: {e}")
        return None
    return _resolve_tunnel_url


def _plugin_config(args):
    """The plugin's config: device, rate, gain, plus --plugin-config-json.
    Exits on a bad JSON value."""
    plugin_config = {
        'device': args.device,
        'rate': args.rate,
        'gain': args.gain,
    }
    if args.plugin_config_json:
        try:
            extra = json.loads(args.plugin_config_json)
            if not isinstance(extra, dict):
                raise ValueError('--plugin-config-json must decode to a JSON object')
            plugin_config.update(extra)
        except Exception as _e:
            print(f"[Endpoint] --plugin-config-json parse error: {_e}")
            sys.exit(1)
    return plugin_config


def _start_plugin(plugin, plugin_config, args, shutdown_requested):
    """Set the plugin up; if that fails, keep retrying every 10 s in the
    background. Returns an Event that is set once it is ready."""
    _plugin_ready = threading.Event()
    try:
        plugin.setup(plugin_config)
        _plugin_ready.set()
        print(f"[Endpoint] Plugin '{plugin.name}' ready "
              f"(device={args.device or 'default'}, rate={args.rate}, gain={args.gain})")
    except Exception as e:
        print(f"[Endpoint] Plugin setup failed: {e} — will retry in background")

        def _plugin_retry():
            while not shutdown_requested.is_set():
                shutdown_requested.wait(10)
                if shutdown_requested.is_set():
                    break
                try:
                    plugin.setup(plugin_config)
                    _plugin_ready.set()
                    print(f"[Endpoint] Plugin '{plugin.name}' ready (delayed)")
                    return
                except Exception as _e:
                    print(f"[Endpoint] Plugin retry failed: {_e}")

        threading.Thread(target=_plugin_retry, daemon=True, name="plugin-retry").start()
    return _plugin_ready


def _make_command_handler(plugin, lease, get_client, restart_self):
    """on_command for the link client: restart / reboot_host here, PTT
    through the lease, everything else to the plugin; each ACKed with the
    gateway's _cmd_id."""
    def on_command_from_master(cmd):
        """Called from reader thread when master sends a command."""
        cmd_str = cmd.get('cmd', str(cmd)) if isinstance(cmd, dict) else str(cmd)
        # Server-side waiter correlation: if the gateway tagged this cmd with
        # an _cmd_id, echo it back in the ACK so it can match up.
        cmd_id = cmd.get('_cmd_id') if isinstance(cmd, dict) else None
        lease.heard()

        # Restart command — ACK then os.execv
        if cmd_str == 'restart':
            print(f"[Endpoint] Restart requested by gateway")
            try:
                get_client().send_ack('restart', {"ok": True}, cmd_id=cmd_id)
            except Exception:
                pass
            time.sleep(0.5)
            restart_self(sys.argv)

        # Reboot host command — ACK then sudo reboot
        if cmd_str == 'reboot_host':
            print(f"[Endpoint] Host reboot requested by gateway")
            try:
                get_client().send_ack('reboot_host', {"ok": True}, cmd_id=cmd_id)
            except Exception:
                pass
            lease.release('rebooting')
            time.sleep(0.5)
            import subprocess as _sp
            _sp.Popen(['sudo', 'reboot'])
            return

        result = plugin.execute(cmd) if cmd_str != 'ptt' else lease.ptt(cmd)
        ok = result.get('ok', False) if isinstance(result, dict) else False
        # High-volume routine commands (knob chase, periodic status)
        # flood the log if every OK is printed. Print only failures and
        # a small whitelist of "interesting" one-shots so the log stays
        # readable during normal GUI interaction.
        # Hold-to-talk keepalives arrive every 500 ms: only log their failures.
        quiet_ok = isinstance(cmd, dict) and bool(cmd.get('keepalive'))
        if not ok or (cmd_str in _LOUD_OK_CMDS and not quiet_ok):
            print(f"[Endpoint] Command: {cmd_str} -> {'OK' if ok else result}")
        # Send ACK back to master with the result
        try:
            get_client().send_ack(cmd_str,
                            result if isinstance(result, dict) else {"ok": False},
                            cmd_id=cmd_id)
        except Exception as e:
            print(f"[Endpoint] ACK send error: {e}")
    return on_command_from_master


def _on_status_from_master(status):
    """Status / heartbeat from the gateway: heartbeats are silent."""
    stype = status.get('type', '') if isinstance(status, dict) else ''
    if stype != 'heartbeat':
        print(f"[Endpoint] Status from master: {status}")


_UPDATE_CHECK_INTERVAL = 300  # reconnect update check at most every 5 minutes


def _make_reconnect_update_check(host, restart_self):
    """on_connect for the link client: look for new code on (re)connect,
    at most every _UPDATE_CHECK_INTERVAL."""
    _last_update_check = [0.0]

    def on_connect_from_master():
        """Called on each (re)connect. Check for code updates."""
        now = time.time()
        if now - _last_update_check[0] < _UPDATE_CHECK_INTERVAL:
            return
        _last_update_check[0] = now
        _url = f'http://{host}:8080' if host else None
        if _url:
            try:
                if _check_for_update(_url):
                    print("[Update] New code installed, restarting...")
                    # Remove --no-update from argv if present for clean restart
                    restart_self([a for a in sys.argv if a != '--no-update'])
            except Exception as e:
                print(f"[Update] Reconnect update check failed: {e}")
    return on_connect_from_master


def _periodic_update_checker(host, lease, restart_self):
    """Every hour, connected or not: restart on new code, between overs."""
    time.sleep(3600)  # first check after 1 hour
    while True:
        _url = f'http://{host}:8080' if host else None
        if _url:
            try:
                if _check_for_update(_url):
                    print("[Update] Periodic check: new code installed, restarting...")
                    while lease.held:       # not in the middle of an over
                        time.sleep(1)
                    restart_self([a for a in sys.argv if a != '--no-update'])
            except Exception as e:
                print(f"[Update] Periodic check failed: {e}")
        time.sleep(3600)


class _AudioLoopDiag:
    """Counters for the capture loop, printed every INTERVAL seconds only
    when something is worth noticing: a slow read/send, or every
    HEARTBEAT_EVERY-th interval as a liveness heartbeat. The nominal state
    ("all reads were null, no sends") used to print every 10 s with no
    actionable info."""

    INTERVAL = 10.0
    HEARTBEAT_EVERY = 30          # print every Nth interval = ~5 min

    def __init__(self, now):
        self._since = now
        self._silent_intervals = 0    # consecutive nominal intervals
        self._reset()

    def _reset(self):
        self.reads = self.nulls = self.sends = 0
        self.slow_reads = self.slow_sends = 0
        self.max_read = self.max_send = 0.0

    def sent(self, ms):
        self.sends += 1
        if ms > 10:
            self.slow_sends += 1
        self.max_send = max(self.max_send, ms)

    def read(self, ms):
        self.reads += 1
        if ms > 80:
            self.slow_reads += 1
        self.max_read = max(self.max_read, ms)

    def tick(self, now):
        """Print this interval's line if due and worth it, then start the next."""
        if now - self._since < self.INTERVAL:
            return
        anomaly = (self.slow_reads or self.slow_sends or
                   self.max_read > 50 or self.max_send > 50)
        self._silent_intervals += 1
        heartbeat = self._silent_intervals >= self.HEARTBEAT_EVERY
        if anomaly or heartbeat:
            tag = ' (heartbeat)' if (heartbeat and not anomaly) else ''
            print(f"[Endpoint-DIAG] {self.INTERVAL:.0f}s: "
                  f"reads={self.reads} nulls={self.nulls} sends={self.sends} "
                  f"slow_read={self.slow_reads} (max={self.max_read:.0f}ms) "
                  f"slow_send={self.slow_sends} (max={self.max_send:.0f}ms)"
                  f"{tag}")
            self._silent_intervals = 0
        self._since = now
        self._reset()


def _run_audio_loop(plugin, client, gain, plugin_ready, shutdown_requested):
    """Capture from the plugin and send to the gateway until shut down."""
    use_gain = gain != 1.0
    diag = _AudioLoopDiag(time.monotonic())
    while not shutdown_requested.is_set():
        if not plugin_ready.is_set():
            time.sleep(0.5)
            continue
        _t0 = time.monotonic()
        pcm, _ptt = plugin.get_audio()
        _read_ms = (time.monotonic() - _t0) * 1000

        if pcm and client.connected:
            if use_gain:
                pcm = apply_gain(pcm, gain)
            _t1 = time.monotonic()
            client.send_audio(pcm)
            diag.sent((time.monotonic() - _t1) * 1000)
        elif not pcm:
            diag.nulls += 1
            time.sleep(0.01)

        diag.read(_read_ms)
        diag.tick(time.monotonic())


def main():
    # The units start us with `python3 -u`, but every self-restart (os.execv with sys.argv) loses it, and the journal
    # then got its lines in ~15 min blocks with the wrong times. Ask for live lines here, however we were started.
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(line_buffering=True)

    parser = _build_arg_parser()
    args = parser.parse_args()
    global _ENDPOINT_NAME, _ENDPOINT_KIND
    _ENDPOINT_NAME = args.name
    _ENDPOINT_KIND = 'display' if args.plugin == 'display' else ''

    # --list-devices mode
    if args.list_devices:
        list_audio_devices()
        sys.exit(0)

    # Install the log shipper RIGHT NOW so plugin setup logs and update
    # messages get captured in the ring buffer. It's attached to the
    # link client further down (after the client is constructed) — until
    # then lines accumulate in the deque, capped at buf_max so a long
    # update can't run RAM away. Import is best-effort: if log_shipper.py
    # didn't make it through a partial deploy (e.g. an older gateway that
    # doesn't ship it in the endpoint files bundle), continue without
    # log shipping — never crash the endpoint over a logging-only feature.
    try:
        from log_shipper import LogShipper
        _log_shipper = LogShipper()
    except ImportError as _e:
        print(f"[LogShipper] not available, continuing without log shipping: {_e}")
        _log_shipper = None

    if not args.no_update:
        _startup_update_check(args)

    _settings_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'settings.json')
    _settings = _load_cached_settings(_settings_path)
    host, port = _resolve_server(args)

    # Resolve tunnel URL: CLI → settings cache → Google Drive
    ws_url = args.tunnel_url or _settings.get('tunnel_url')
    _resolve_tunnel_url = _make_tunnel_resolver(args, _settings, _settings_path)
    # If no URL at all, try Drive now
    if not ws_url and not host:
        ws_url = _resolve_tunnel_url()

    if not host and not ws_url:
        parser.error('No server, no tunnel URL, and Drive lookup failed. '
                     'Use --server HOST:PORT or --tunnel-url URL')

    if not args.name:
        parser.error('--name is required (e.g. --name garage-radio)')

    # Graceful shutdown — defined early so plugin retry loop can use it
    shutdown_requested = threading.Event()

    def handle_signal(signum, frame):
        if not shutdown_requested.is_set():
            print(f"\n[Endpoint] Signal {signum} received, shutting down...")
            shutdown_requested.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    # Load and set up plugin
    print(f"[Endpoint] Loading plugin: {args.plugin}")
    plugin = load_plugin(args.plugin)
    _plugin_ready = _start_plugin(plugin, _plugin_config(args), args, shutdown_requested)

    lease = PttLease(plugin)

    def _restart_self(argv):
        """Replace this process. Nothing would unkey the radio afterwards."""
        lease.release('restarting')
        os.execv(sys.executable, [sys.executable] + argv)

    def on_audio_from_master(pcm):
        """Called from reader thread when master sends audio."""
        lease.heard()
        plugin.put_audio(pcm)

    def on_status_from_master(status):
        lease.heard()
        _on_status_from_master(status)

    # Create client
    client = GatewayLinkClient(
        host, port, args.name,
        capabilities=plugin.capabilities,
        plugin_name=plugin.name,
        on_audio=on_audio_from_master,
        on_command=_make_command_handler(plugin, lease, lambda: client, _restart_self),
        on_status=on_status_from_master,
        on_connect=_make_reconnect_update_check(host, _restart_self),
        on_disconnect=lambda: lease.release('link to the gateway lost'),
        ws_url=ws_url,
        url_resolver=_resolve_tunnel_url,
        secret=_link_secret(),
        on_link_key=_store_link_key,
    )
    global _LINK_CLIENT
    _LINK_CLIENT = client

    # Periodic update checker — runs every hour regardless of connection state
    threading.Thread(target=_periodic_update_checker, args=(host, lease, _restart_self),
                     daemon=True, name="update-check").start()

    # Attach the log shipper now that we have a client. The flush thread
    # starts here; lines collected during plugin setup + update checks
    # ship on the next link reconnect. Skipped if the shipper module
    # wasn't available at import time.
    if _log_shipper is not None:
        _log_shipper.attach(client)

    # Start client (connects in background, auto-reconnect)
    client.start()

    # Start status reporter
    # Use plugin's preferred interval if it declares one, otherwise CLI arg
    _interval = getattr(plugin, 'status_interval', None) or args.status_interval
    reporter = StatusReporter(client, plugin, interval=_interval)
    reporter.start()

    # Audio capture loop (main thread)
    _target = f"{host}:{port}" if host else "(tunnel)"
    if ws_url:
        _target += f" fallback: WS tunnel"
    print(f"[Endpoint] Streaming to {_target} as '{args.name}' -- Ctrl+C to stop")

    try:
        _run_audio_loop(plugin, client, args.gain, _plugin_ready, shutdown_requested)
    except Exception as e:
        print(f"[Endpoint] Audio loop error: {e}")
    finally:
        print("[Endpoint] Stopping...")
        lease.release('stopping')
        reporter.stop()
        client.stop()
        plugin.teardown()
        print("[Endpoint] Stopped")


if __name__ == '__main__':
    main()
