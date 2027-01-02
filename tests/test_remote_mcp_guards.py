#!/usr/bin/env python3
"""Remote MCP connector guards (2026-12 review, security item 5).

Before:
  * the passphrase lockout was global: five wrong guesses from anyone locked
    Robin out for 15 minutes;
  * the 21st registered client evicted the oldest, which was Robin's own, and
    any claude.ai user can register a client;
  * a loopback caller with no X-Forwarded-For skipped the Anthropic IP check,
    so the allowlist rested on the proxy always adding the header;
  * the login page said "Read-only access" while write tools were served;
  * manager_run (claude -p with permissions skipped) was a remote tool.

No network: the provider and guards are called directly.
"""

import asyncio
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ['RG_REMOTE_MCP_DIR'] = tempfile.mkdtemp(prefix='rg_remote_mcp_')

import _hwstubs  # noqa: E402,F401
from mcp_server import remote  # noqa: E402
from pathlib import Path  # noqa: E402

# Keep test events out of a real logs/remote_mcp.log.
remote.LOG_PATH = Path(os.environ['RG_REMOTE_MCP_DIR']) / 'remote_mcp.log'

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


def client(i, issued=None):
    from mcp.shared.auth import OAuthClientInformationFull
    return OAuthClientInformationFull(
        client_id=f'c{i}', client_name=f'client {i}',
        redirect_uris=['https://claude.ai/api/mcp/auth_callback'],
        client_id_issued_at=int(issued if issued is not None else time.time()))


def lockout():
    print("\n1. wrong passphrases are throttled per IP")
    p = remote.build_provider()
    for _ in range(remote.LOGIN_FAILS_PER_IP):
        p.login_failed('198.51.100.7')
    check("the guessing IP is locked out", p.locked_out('198.51.100.7'))
    check("Robin's phone is not", not p.locked_out('203.0.113.20'))
    for i in range(remote.LOGIN_FAILS_TOTAL):
        p.login_failed(f'192.0.2.{i % 250}')
    check("a spread-out run hits the overall ceiling", p.locked_out('203.0.113.20'))
    p.fails = {ip: [time.time() - remote.LOGIN_WINDOW - 1] for ip in p.fails}
    check("fails expire after the window", not p.locked_out('198.51.100.7'))


def registration():
    print("\n2. client registration can't evict Robin's client")
    from mcp.server.auth.provider import RegistrationError
    p = remote.build_provider()
    p.revoke_all()
    run = asyncio.run
    run(p.register_client(client(0, issued=time.time() - 10 * 86400)))
    p.access['h'] = {'client_id': 'c0', 'scopes': [], 'expires_at': time.time() + 3600}
    for i in range(1, remote.MAX_CLIENTS):
        run(p.register_client(client(i)))
    try:
        run(p.register_client(client(99)))
        refused = False
    except RegistrationError:
        refused = True
    check("a full table refuses the next client", refused)
    check("the oldest client (with a live token) is still there", 'c0' in p.clients)
    # Idle clients older than a day make room.
    for i in range(1, 6):
        p.clients[f'c{i}']['client_id_issued_at'] = int(time.time() - 2 * 86400)
    run(p.register_client(client(100)))
    check("idle day-old clients are dropped to make room",
          'c100' in p.clients and 'c1' not in p.clients and 'c0' in p.clients)
    p.set_registration(False)
    try:
        run(p.register_client(client(101)))
        refused = False
    except RegistrationError:
        refused = True
    check("closed registration refuses new clients", refused)
    check("closed registration survives a restart", remote.build_provider().registration_open is False)
    p.set_registration(True)


def source_ip():
    print("\n3. loopback without a forwarded header counts as local only for a local Host")
    check("127.0.0.1 with Host 127.0.0.1:8795", remote._ip_ok('127.0.0.1', False, '127.0.0.1:8795'))
    check("localhost Host", remote._ip_ok('127.0.0.1', False, 'localhost:8795'))
    check("public Host via loopback with no header is refused",
          not remote._ip_ok('127.0.0.1', False, 'gateway.tail1234.ts.net'))
    check("Anthropic range via the header passes", remote._ip_ok('160.79.104.10', True, 'gateway.tail1234.ts.net'))
    check("other forwarded IP refused", not remote._ip_ok('203.0.113.5', True, 'gateway.tail1234.ts.net'))
    check("forwarded loopback refused", not remote._ip_ok('127.0.0.1', True, '127.0.0.1:8795'))


def wording_and_tools():
    print("\n4. what the connector serves and says")
    check("manager_run is not a remote tool", 'manager_run' not in remote.WRITE_TOOLS)
    check("nothing lets a remote call POST /manager/run", '/manager/run' not in remote.WRITE_CHECKS)
    check("login page no longer says read-only", 'Read-only' not in remote._LOGIN_HTML)
    check("login page says routing can key a radio", 'key a radio' in remote._LOGIN_HTML)


def manager_permissions():
    print("\n5. Fleet Manager permission flags")
    import types
    import manager_engine
    m = manager_engine.ManagerEngine.__new__(manager_engine.ManagerEngine)
    m.config = types.SimpleNamespace(MANAGER_ALLOWED_TOOLS='')
    check("blank keeps today's skip-permissions run",
          m._permission_args() == ['--dangerously-skip-permissions'])
    m.config.MANAGER_ALLOWED_TOOLS = 'Read, Bash(curl:*) ,Grep'
    check("a list becomes --allowedTools",
          m._permission_args() == ['--allowedTools', 'Read,Bash(curl:*),Grep'], m._permission_args())


def main():
    lockout()
    registration()
    source_ip()
    wording_and_tools()
    manager_permissions()
    print("\nALL PASS" if not failed else f"\n{failed} FAILED")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
