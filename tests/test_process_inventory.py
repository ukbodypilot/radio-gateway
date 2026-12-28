#!/usr/bin/env python3
"""Processes page shows more than ProcessSupervisor's entries (2026-12-28).

Before: /api/processes and /processes listed only the supervisor's own
processes. Now they also list, view-only, the gateway's other child
processes (found from /proc), the related systemd units and the offload
workers, each with state, uptime and who looks after it. Nothing on the page
controls them and systemd units stay under systemd.
"""

import os
import subprocess
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import _hwstubs  # noqa: E402,F401
import process_inventory as pi  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


print("\n1. the gateway's own children, from /proc")
kid = subprocess.Popen(['sleep', '30'])
grandkid = subprocess.Popen(['sh', '-c', 'sleep 31 & wait'], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(0.3)
try:
    rows = pi.child_processes()
    names = {(r['name'], r['pid']) for r in rows}
    check("a direct child is listed", ('sleep', kid.pid) in names, rows)
    check("a grandchild is listed too", any(r['name'] == 'sleep' and r['pid'] != kid.pid for r in rows))
    r = next(r for r in rows if r['pid'] == kid.pid)
    check("with state, uptime and command", r['state'] == 'running' and r['uptime'] is not None
          and 0 <= r['uptime'] < 60 and 'sleep 30' in r['detail'], r)
    check("unknown children say nothing restarts them", 'nothing restarts it' in r['managed_by'])
    check("view-only", r['control'] is False)
    rows = pi.child_processes(skip_pids={kid.pid})
    check("supervisor-owned pids are not listed twice", kid.pid not in {r['pid'] for r in rows})
finally:
    import signal
    kid.kill()
    os.killpg(grandkid.pid, signal.SIGKILL)
# rtl_airband backgrounds itself: its parent becomes pid 1, its session stays.
import tempfile  # noqa: E402
with tempfile.TemporaryDirectory() as proc:
    for pid, comm, ppid, session in ((1, 'systemd', 0, 1), (500, 'python3', 1, 500),
                                     (501, 'parec', 500, 500), (600, 'rtl_airband', 1, 500),
                                     (700, 'rtl_airband', 1, 700)):
        os.mkdir(f'{proc}/{pid}')
        with open(f'{proc}/{pid}/stat', 'w') as f:
            f.write(f'{pid} ({comm}) S {ppid} {pid} {session} ' + '0 ' * 15 + '100 0')
        open(f'{proc}/{pid}/cmdline', 'w').close()
    pids = [r['pid'] for r in pi.child_processes(500, proc)]
check("a program that put itself in the background is listed", 600 in pids, pids)
check("another session's program is not", sorted(pids) == [501, 600], pids)
check("the TH-9800's arecord names who reopens it", 'TH-9800' in pi.CHILD_KEEPERS.get('arecord', ''))
check("rtl_airband and parec name the SDR watchdog",
      'watchdog' in pi.CHILD_KEEPERS['rtl_airband'] and 'watchdog' in pi.CHILD_KEEPERS['parec'])

print("\n2. systemd units, read with systemctl show")
calls = []


def fake_show(units, user):
    calls.append((tuple(units), user))
    if user:
        return [{'Id': 'rg-remote-mcp.service', 'LoadState': 'loaded', 'ActiveState': 'active',
                 'SubState': 'running', 'MainPID': '4242',
                 'ActiveEnterTimestampMonotonic': str(int((time.monotonic() - 120) * 1e6))},
                {'Id': 'ring-timeline.service', 'LoadState': 'not-found', 'ActiveState': 'inactive'}]
    return [{'Id': 'sdrplay.service', 'LoadState': 'loaded', 'ActiveState': 'failed',
             'SubState': 'failed', 'MainPID': '0', 'ActiveEnterTimestampMonotonic': '0'}]


rows = pi.systemd_units(show=fake_show)
by = {r['name']: r for r in rows}
check("system and user units asked separately", {u for _, u in calls} == {True, False})
check("an installed user unit is listed with pid and uptime",
      by.get('rg-remote-mcp.service', {}).get('pid') == 4242
      and 100 < (by['rg-remote-mcp.service']['uptime'] or 0) < 200, by.get('rg-remote-mcp.service'))
check("a failed unit shows as failed", by.get('sdrplay.service', {}).get('state') == 'failed (failed)')
check("a unit that isn't installed is left out", 'ring-timeline.service' not in by)
check("looked after by systemd, view-only",
      all(r['managed_by'].startswith('systemd') and r['control'] is False for r in rows))
src = open(pi.__file__, encoding='utf-8').read()
check("only `systemctl show` is run (nothing starts, stops or moves a unit)",
      not any(w in src for w in ("'start'", "'stop'", "'restart'", "'enable'", "'disable'")))

print("\n3. offload workers")
import remote_workers  # noqa: E402
reg = remote_workers.WorkerRegistry()
saved = remote_workers.REGISTRY
remote_workers.REGISTRY = reg
try:
    reg.register(remote_workers.KINDS[0], 'http://192.168.2.50:8001', name='macmini')
    tr = types.SimpleNamespace(_get_registration_health=lambda: {'workers': [
        {'name': 'parakeet', 'url': 'http://192.168.2.109:9000', 'last_seen_secs': 3.0, 'age_secs': 500.0}]})
    rows = pi.offload_workers(types.SimpleNamespace(transcriber=tr))
finally:
    remote_workers.REGISTRY = saved
names = {r['name'] for r in rows}
check("TTS/denoise pool worker listed", 'macmini' in names, rows)
check("transcription worker listed with uptime",
      any(r['name'] == 'parakeet' and r['uptime'] == 500.0 for r in rows))
check("looked after by the remote machine", all('remote machine' in r['managed_by'] for r in rows))

print("\n4. /api/processes carries all four groups; the page shows them escaped")
pi._cache['at'] = time.monotonic()          # skip real systemctl here
pi._cache['units'] = []
sup = types.SimpleNamespace(status_all=lambda: {'darkice': {'pid': 1, 'state': 'running'}})
inv = pi.inventory(types.SimpleNamespace(process_supervisor=sup, transcriber=None))
check("groups present", set(inv) == {'children', 'services', 'workers'}, inv.keys())
page = open(os.path.join(REPO, 'web_pages', 'processes.html'), encoding='utf-8').read()
for tid in ('rows-children', 'rows-services', 'rows-workers'):
    check(f"page has {tid}", f'id="{tid}"' in page)
check("page escapes names and details", '${esc(r.name)}' in page and '${esc(r.detail)}' in page)
check("page has no buttons for the new groups", '<button' not in page)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
