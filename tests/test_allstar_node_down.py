"""A dead AllStar node must LOOK dead: panel, dashboard and Fleet Manager.

2026-12-10 → 12-16 node 683970 (the asl-bridge container) was down and nothing
said so. The dashboard's AMI dot came from `ami_ready = bool(ami_user)`, which
is "a username is configured", so it stayed green; the link list read "No nodes
connected", the same as a healthy idle node; Fleet Manager had no AllStar check.

So this tests the real AMI path against a real socket: a closed port must turn
ami_state to 'down' (after the startup grace) with the error text, a fake
Asterisk that answers must turn it 'up', and Fleet Manager's snapshot must
carry the state for every node.
"""
import json
import os
import socket
import sys
import threading

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, 'plugins'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import usrp  # noqa: E402
import manager_engine as ME  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail else ''}")
    if not cond:
        FAIL.append(name)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def time(self):
        return self.t

    def sleep(self, s):
        pass

    def advance(self, dt):
        self.t += dt


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()          # nothing listens here now: connection refused
    return port


def fake_asterisk(port, stop):
    """Answers one AMI login + command per connection, like Asterisk does."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', port))
    srv.listen(5)
    srv.settimeout(0.2)
    while not stop.is_set():
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        try:
            conn.settimeout(2.0)
            conn.sendall(b'Asterisk Call Manager/8.0.0\r\n')
            data = b''
            while b'\r\n\r\n' not in data:
                data += conn.recv(1024)
            conn.sendall(b'Response: Success\r\n\r\n')
            data = b''
            while b'\r\n\r\n' not in data:
                data += conn.recv(1024)
            conn.sendall(b'Response: Follows\r\nOutput: ok\r\n--END COMMAND--\r\n\r\n')
        except OSError:
            pass
        finally:
            conn.close()
    srv.close()


print("\n=== AllStar node down: plugin state ===\n")

real_time = usrp.time
clock = FakeClock()


class _TimeShim:
    """usrp's socket timeouts need real time; only monotonic is faked."""
    def __getattr__(self, name):
        return getattr(real_time, name)

    def monotonic(self):
        return clock.monotonic()


usrp.time = _TimeShim()
try:
    p = usrp.UsrpPlugin()
    check("no AMI user → unconfigured", p.get_status()['ami_state'] == 'unconfigured')

    p.ami_user, p.ami_secret = 'gateway', 'x'
    p.ami_host, p.ami_port = '127.0.0.1', free_port()
    check("configured but polling not started → starting",
          p.get_status()['ami_state'] == 'starting')

    p._ami_watch_mono = clock.monotonic()          # what _ami_poll_loop does first
    ok, msg = p._ami_command('rpt stats 683970', timeout=1.0)
    check("closed port: AMI command fails", not ok, msg)
    s = p.get_status()
    check("inside the startup grace → still starting", s['ami_state'] == 'starting')
    check("ami_ready still means only 'configured'", s['ami_ready'] is True)

    clock.advance(p.AMI_STALE_SEC + 5)
    s = p.get_status()
    check("never answered, past the grace → down", s['ami_state'] == 'down')
    check("down_sec counts from the start of polling",
          s['ami_down_sec'] == int(p.AMI_STALE_SEC + 5), str(s['ami_down_sec']))
    check("error text reaches the status", 'AMI error' in s['ami_error'], s['ami_error'])

    stop = threading.Event()
    th = threading.Thread(target=fake_asterisk, args=(p.ami_port, stop), daemon=True)
    th.start()
    try:
        ok = False
        for _ in range(20):                       # give the listener a moment
            ok, msg = p._ami_command('rpt stats 683970', timeout=1.0)
            if ok:
                break
            real_time.sleep(0.05)
        check("fake Asterisk answers", ok, msg)
        s = p.get_status()
        check("an answer → up", s['ami_state'] == 'up')
        check("up clears the error and down_sec",
              s['ami_error'] == '' and s['ami_down_sec'] is None)
    finally:
        stop.set()
        th.join(2)

    clock.advance(p.AMI_STALE_SEC + 1)
    s = p.get_status()
    check("no answer for longer than AMI_STALE_SEC → down again", s['ami_state'] == 'down')
    check("down_sec counts from the LAST answer",
          s['ami_down_sec'] == int(p.AMI_STALE_SEC + 1), str(s['ami_down_sec']))
finally:
    usrp.time = real_time


print("\n=== Fleet Manager snapshot ===\n")

pages = {
    'http://localhost:8080/usrp/nodes': json.dumps([
        {'id': 'usrp', 'node': '683970', 'enabled': True, 'status_url': '/usrp/status'},
        {'id': 'usrp2', 'node': '683971', 'enabled': True, 'status_url': '/usrp2/status'},
    ]),
    'http://localhost:8080/usrp/status': json.dumps({
        'ami': '127.0.0.1:5038', 'ami_state': 'down', 'ami_down_sec': 518400,
        'ami_error': 'AMI error: [Errno 111] Connection refused', 'links': []}),
    'http://localhost:8080/usrp2/status': json.dumps({
        'ami': '192.168.2.141:5038', 'ami_state': 'up', 'ami_down_sec': None,
        'ami_error': '', 'links': ['41413']}),
}
lines = ME.ManagerEngine._allstar_lines(lambda url: pages.get(url, ''))
check("one line per node", len(lines) == 2, repr(lines))
d1 = json.loads(lines[0].split(': ', 1)[1]) if lines else {}
d2 = json.loads(lines[1].split(': ', 1)[1]) if len(lines) > 1 else {}
check("down node: state, duration and error", d1.get('ami_state') == 'down'
      and d1.get('ami_down_sec') == 518400 and 'refused' in (d1.get('ami_error') or ''), lines[0] if lines else '')
check("up node: state and links", d2.get('ami_state') == 'up' and d2.get('links') == ['41413'])
check("node number and enabled flag included",
      d1.get('node') == '683970' and d1.get('enabled') is True)

old = ME.ManagerEngine._allstar_lines(lambda url: {
    'http://localhost:8080/usrp/nodes': pages['http://localhost:8080/usrp/nodes'],
}.get(url, '{"ami_ready": true}'))
check("gateway without ami_state → 'unknown', not 'up'",
      all('"ami_state": "unknown"' in ln for ln in old), repr(old))

bad = ME.ManagerEngine._allstar_lines(lambda url: 'error: curl failed')
check("unreachable /usrp/nodes → raw line, no crash",
      len(bad) == 1 and bad[0].startswith('allstar_nodes_raw'), repr(bad))
check("no USRP nodes → says so",
      ME.ManagerEngine._allstar_lines(lambda url: '[]') == ['allstar: no USRP nodes loaded'])

print(f"\n{'ALL PASS' if not FAIL else str(len(FAIL)) + ' FAILURES: ' + ', '.join(FAIL)}\n")
sys.exit(1 if FAIL else 0)
