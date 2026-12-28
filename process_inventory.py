"""Everything the gateway runs or leans on, for the Processes page.

The page used to list only ProcessSupervisor's entries. This adds, view-only:
  * the gateway's other child processes (rtl_airband, parec, ffmpeg ...),
    found by walking /proc from the gateway's own pid;
  * related systemd units (system and user), read with `systemctl show`;
  * offload workers that registered with the gateway (TTS/denoise pool and
    transcription workers).
Each row says who looks after it. Nothing here starts, stops or moves
anything; systemd services stay under systemd.
"""

import os
import subprocess

from log_util import log_exc
import threading
import time

# (unit, scope, why it matters). Units that aren't installed are left out.
SYSTEMD_UNITS = (
    ('radio-gateway.service', 'system', 'the gateway itself'),
    ('sdrplay.service', 'system', 'SDRplay API for the RSPduo (SDR plugin restarts it)'),
    ('th9800-cat.service', 'system', 'TH-9800 CAT bridge (gateway starts/restarts it at boot)'),
    ('mumble-server-gw1.service', 'system', 'local Mumble server'),
    ('dump1090-fa.service', 'system', 'ADS-B decoder'),
    ('fr24feed.service', 'system', 'FlightRadar24 feeder'),
    ('tailscaled.service', 'system', 'Tailscale (remote MCP Funnel)'),
    ('radio-gateway-backup.timer', 'system', 'nightly backup'),
    ('rg-remote-mcp.service', 'user', 'claude.ai remote connector'),
    ('family-locator.service', 'user', 'Family Locator app (/family/)'),
    ('tesla-poller.service', 'user', 'Tesla app (/tesla/)'),
    ('ring-timeline.service', 'user', 'Ring timeline (/ring/)'),
    ('pipewire.service', 'user', 'audio server'),
    ('wireplumber.service', 'user', 'audio session manager'),
)

# Who restarts a gateway child that dies, by process name.
CHILD_KEEPERS = {
    'rtl_airband': 'SDR plugin watchdog (restarts it)',
    'parec': 'SDR plugin watchdog (restarts that tuner\'s parec)',
    'arecord': 'TH-9800 plugin (reopens it)',
    'ffmpeg': 'stream/encoder code that started it',
    'lame': 'stream/encoder code that started it',
    'direwolf': 'packet TNC (packet_tnc.py)',
    'cloudflared': 'Cloudflare tunnel health check',
    'sudo': 'short-lived helper',
    'systemd-run': 'Cloudflare tunnel launcher',
}

_CLK_TCK = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100


def _boot_time():
    try:
        with open('/proc/stat') as f:
            for line in f:
                if line.startswith('btime '):
                    return float(line.split()[1])
    except OSError:
        pass
    return None


def _read_stat(pid, proc='/proc'):
    """(comm, state, ppid, start_ticks, session) or None."""
    try:
        with open(f'{proc}/{pid}/stat') as f:
            raw = f.read()
        comm = raw.split('(', 1)[1].rsplit(')', 1)[0]
        rest = raw.rsplit(')', 1)[1].split()
        return comm, rest[0], int(rest[1]), int(rest[19]), int(rest[3])
    except (OSError, IndexError, ValueError):
        return None


def _cmdline(pid, proc='/proc'):
    try:
        with open(f'{proc}/{pid}/cmdline', 'rb') as f:
            parts = f.read().split(b'\0')
    except OSError:
        return ''
    text = ' '.join(p.decode(errors='replace') for p in parts if p)
    return text[:160]


def child_processes(root_pid=None, proc='/proc', skip_pids=()):
    """Every descendant of root_pid (default: this process), as rows.

    rtl_airband puts itself in the background, which hands it to pid 1. It
    keeps the gateway's session id (under systemd the gateway leads one), so
    orphans with that session are the gateway's too."""
    root_pid = root_pid or os.getpid()
    stats = {}
    for name in os.listdir(proc):
        if name.isdigit():
            st = _read_stat(name, proc)
            if st:
                stats[int(name)] = st
    children = {}
    for pid, st in stats.items():
        children.setdefault(st[2], []).append(pid)
    orphans = [p for p in children.get(1, ()) if p != root_pid and stats[p][4] == root_pid]
    out, todo, seen = [], list(children.get(root_pid, ())) + orphans, set()
    btime = _boot_time()
    now = time.time()
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        todo.extend(children.get(pid, ()))
        if pid in skip_pids:
            continue
        comm, state, ppid, start, _ = stats[pid]
        uptime = round(now - (btime + start / _CLK_TCK), 1) if btime else None
        parent = stats.get(ppid, ('?',))[0]
        out.append({
            'name': comm, 'kind': 'child', 'pid': pid,
            'state': 'zombie' if state == 'Z' else 'running',
            'uptime': uptime,
            'managed_by': CHILD_KEEPERS.get(comm, f'nothing restarts it (started by {parent})'),
            'detail': _cmdline(pid, proc),
            'control': False,
        })
    return sorted(out, key=lambda r: (r['name'], r['pid']))


def _systemctl_show(units, user):
    argv = ['systemctl'] + (['--user'] if user else []) + [
        'show', '--no-pager',
        '-p', 'Id', '-p', 'LoadState', '-p', 'ActiveState', '-p', 'SubState',
        '-p', 'MainPID', '-p', 'ActiveEnterTimestampMonotonic', *units]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return []
    blocks, cur = [], {}
    for line in r.stdout.splitlines():
        if not line.strip():
            if cur:
                blocks.append(cur)
                cur = {}
            continue
        k, _, v = line.partition('=')
        cur[k] = v
    if cur:
        blocks.append(cur)
    return blocks


def _uptime_from_monotonic(usec):
    try:
        usec = int(usec)
    except (TypeError, ValueError):
        return None
    if usec <= 0:
        return None
    return round(time.monotonic() - usec / 1e6, 1)


def systemd_units(units=SYSTEMD_UNITS, show=_systemctl_show):
    rows = []
    for scope in ('system', 'user'):
        wanted = [(u, why) for u, sc, why in units if sc == scope]
        if not wanted:
            continue
        why_of = dict(wanted)
        for b in show([u for u, _ in wanted], scope == 'user'):
            unit = b.get('Id', '')
            if b.get('LoadState') != 'loaded' or unit not in why_of:
                continue
            active = b.get('ActiveState', '')
            pid = int(b.get('MainPID') or 0) or None
            rows.append({
                'name': unit, 'kind': 'service', 'pid': pid,
                'state': f"{active} ({b.get('SubState', '')})" if b.get('SubState') else active,
                'uptime': _uptime_from_monotonic(b.get('ActiveEnterTimestampMonotonic'))
                if active == 'active' else None,
                'managed_by': f'systemd ({scope})',
                'detail': why_of[unit],
                'control': False,
            })
    return rows


def offload_workers(gw):
    rows = []
    try:
        import remote_workers
        snap = remote_workers.REGISTRY.snapshot()
    except Exception:
        snap = {}
    for kind, pool in sorted(snap.items()):
        for w in pool.get('workers', ()):
            rows.append({
                'name': w.get('name') or w.get('url', '?'), 'kind': 'worker', 'pid': None,
                'state': f"registered, heard {w.get('age_s')}s ago",
                'uptime': None,
                'managed_by': f'remote machine ({kind} pool; drops out if it stops checking in)',
                'detail': w.get('url', ''), 'control': False,
            })
    tr = getattr(gw, 'transcriber', None) if gw else None
    getter = getattr(tr, '_get_registration_health', None)
    if getter:
        try:
            for w in getter().get('workers', ()):
                rows.append({
                    'name': w.get('name') or w.get('url', '?'), 'kind': 'worker', 'pid': None,
                    'state': f"registered, heard {w.get('last_seen_secs')}s ago",
                    'uptime': w.get('age_secs'),
                    'managed_by': 'remote machine (transcription pool)',
                    'detail': w.get('url', ''), 'control': False,
                })
        except Exception:
            log_exc()
    return rows


_cache = {'at': 0.0, 'units': []}
_cache_lock = threading.Lock()
_UNITS_CACHE_S = 10.0


def inventory(gw):
    """Rows for every group. systemd is asked at most every 10 s (the page
    polls every 5 s and each `systemctl show` costs a fork)."""
    supervised = {}
    sup = getattr(gw, 'process_supervisor', None) if gw else None
    if sup:
        try:
            supervised = sup.status_all()
        except Exception:
            supervised = {}
    sup_pids = {p.get('pid') for p in supervised.values() if p.get('pid')}
    with _cache_lock:
        if time.monotonic() - _cache['at'] > _UNITS_CACHE_S:
            _cache['units'] = systemd_units()
            _cache['at'] = time.monotonic()
        units = list(_cache['units'])
    return {
        'children': child_processes(skip_pids=sup_pids),
        'services': units,
        'workers': offload_workers(gw),
    }
