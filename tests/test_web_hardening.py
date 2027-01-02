#!/usr/bin/env python3
"""Web UI hardening from the 2026-12 review (security items 2 and 6).

Before:
  * the Origin check compared Origin with the request's own Host, which a DNS
    rebinding page controls, so any website opened on the home Wi-Fi could
    POST /key or /reboothost when WEB_LAN_NO_LOGIN was on;
  * Docker bridges (172.17.0.0/16 ...) counted as the home network;
  * no response carried CSP, X-Frame-Options or nosniff, so /desk could be
    framed for clickjacking;
  * ~38 handlers read Content-Length bytes with no cap, and a client that
    stopped talking held its thread forever;
  * /manager/edit echoed the raw ?doc= into HTML and two JS strings.

Real HTTP on localhost; nothing outside the repo is touched.
"""

import http.client
import os
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import _hwstubs  # noqa: E402,F401
from web import handler as web_handler  # noqa: E402
from web import host_check  # noqa: E402
from web.handler import GatewayRequestHandler, ThreadedServer  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class FakeTunnel:
    def __init__(self, url):
        self.url = url

    def get_url(self):
        return self.url


def start_web(**attrs):
    tunnel_url = attrs.pop('tunnel_url', None)
    gw = types.SimpleNamespace(cloudflare_tunnel=FakeTunnel(tunnel_url) if tunnel_url else None,
                               _plugin_web_routes={}, link_server=None,
                               config=types.SimpleNamespace(LINK_PORT=9700))
    parent = types.SimpleNamespace(gateway=gw)
    Handler = type('H', (GatewayRequestHandler,), {'parent': parent, 'password': '', **attrs})
    srv = ThreadedServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def req(srv, method, path, headers=None, body=None, host=None):
    port = srv.server_address[1]
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    c.putrequest(method, path, skip_host=host is not None, skip_accept_encoding=True)
    if host is not None:
        c.putheader('Host', host)
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if body is not None:
        c.putheader('Content-Length', str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data, r


def host_rules():
    print("\n1. which Host values name this gateway")
    names = frozenset({'optiplex'})
    ok = lambda h, **kw: host_check.is_allowed(h, names=names, **kw)  # noqa: E731
    check("IP address with port", ok('192.168.2.10:8080'))
    check("IPv6 literal", ok('[fe80::1]:8080'))
    check("localhost", ok('localhost:8080'))
    check("own hostname", ok('optiplex:8080'))
    check("hostname.local", ok('OPTIPLEX.local'))
    check("hostname under a tailnet", ok('optiplex.tail1234.ts.net'))
    check("a Tailscale name that isn't the hostname", ok('gateway.tail1234.ts.net:8080'))
    check("...and its short form", ok('gateway:8080'))
    check("but not a lookalike", not ok('gateway.ts.net.evil.example') and not ok('evilts.net'))
    check("no Host header (not a browser)", ok(''))
    check("a rebinding name is refused", not ok('evil.example'))
    check("own hostname under a public domain is refused", not ok('optiplex.evil.example'))
    check("another .local name is refused", not ok('printer.local'))
    check("tunnel host", ok('abc-def.trycloudflare.com', tunnel_hosts=('abc-def.trycloudflare.com',)))
    allowed = host_check.parse_allowed('radio.example.org:8080, .home.example ')
    check("WEB_ALLOWED_HOSTS exact name (port ignored)", ok('radio.example.org', allowed=allowed))
    check("WEB_ALLOWED_HOSTS .domain covers subdomains", ok('a.b.home.example', allowed=allowed))
    check("...and the domain itself", ok('home.example', allowed=allowed))
    check("...but not a name that only ends the same", not ok('evilhome.example', allowed=allowed))
    check("* switches the check off", ok('evil.example', allowed=host_check.parse_allowed('*')))


def host_http():
    print("\n2. unknown Host gets 421 before anything else runs")
    srv = start_web(lan_no_login=True, tunnel_allow_open=True,
                    tunnel_url='https://abc-def.trycloudflare.com')
    st, body, _ = req(srv, 'POST', '/key', {'Origin': 'http://evil.example'}, b'{}', host='evil.example')
    check("rebinding POST /key refused with 421", st == 421, st)
    check("421 names the setting", b'WEB_ALLOWED_HOSTS' in body, body)
    st, _, _ = req(srv, 'GET', '/dashboard', host='evil.example:8080')
    check("rebinding GET of a page refused", st == 421, st)
    st, _, _ = req(srv, 'GET', '/dashboard')
    check("127.0.0.1 Host still works", st == 200, st)
    st, _, _ = req(srv, 'GET', '/dashboard', {'Cf-Ray': 'x', 'Cf-Connecting-Ip': '203.0.113.9'},
                   host='abc-def.trycloudflare.com')
    check("tunnel hostname still works", st == 200, st)
    st, _, _ = req(srv, 'GET', '/api/endpoint/version', host='some-other-name')
    check("endpoint update route is open to any Host", st == 200, st)
    st, _, _ = req(srv, 'GET', '/ws/link', host='some-other-name')
    check("/ws/link is open to any Host", st != 421, st)
    srv.shutdown()
    srv = start_web(allowed_hosts=host_check.parse_allowed('radio.example.org'))
    st, _, _ = req(srv, 'GET', '/dashboard', host='radio.example.org')
    check("a name in WEB_ALLOWED_HOSTS works", st == 200, st)
    srv.shutdown()


def container_nets():
    print("\n3. container bridges are not the home network")
    saved = web_handler._CONTAINER_NETS
    import ipaddress
    web_handler._CONTAINER_NETS = (ipaddress.ip_network('172.17.0.0/16'),)
    try:
        peer = lambda a: GatewayRequestHandler._from_home_network(  # noqa: E731
            types.SimpleNamespace(client_address=(a, 1)))
        check("docker0 peer (172.17.0.5) must log in", not peer('172.17.0.5'))
        check("other 172.16/12 address still counts", peer('172.20.1.5'))
        check("192.168.x still counts", peer('192.168.2.84'))
    finally:
        web_handler._CONTAINER_NETS = saved
    out = ("1: lo    inet 127.0.0.1/8 scope host lo\n"
           "5: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\n"
           "7: br-3f2a    inet 172.18.0.1/16 brd 172.18.255.255 scope global br-3f2a\n"
           "2: eno1    inet 192.168.2.10/24 brd 192.168.2.255 scope global eno1\n")
    import subprocess
    real = subprocess.run
    subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout=out)
    web_handler._CONTAINER_NETS = None
    try:
        nets = {str(n) for n in web_handler._container_nets()}
    finally:
        subprocess.run = real
        web_handler._CONTAINER_NETS = saved
    check("docker0 and br-* subnets are read from `ip addr`",
          nets == {'172.17.0.0/16', '172.18.0.0/16'}, nets)


def security_headers():
    print("\n4. security headers on the gateway's own responses")
    srv = start_web()
    st, _, r = req(srv, 'GET', '/dashboard')
    csp = r.getheader('Content-Security-Policy') or ''
    check("page served", st == 200, st)
    check("nosniff", r.getheader('X-Content-Type-Options') == 'nosniff')
    check("X-Frame-Options SAMEORIGIN", r.getheader('X-Frame-Options') == 'SAMEORIGIN')
    check("CSP frame-ancestors 'self'", "frame-ancestors 'self'" in csp, csp)
    check("CSP allows this host's WebSocket", f"ws://127.0.0.1:{srv.server_address[1]}" in csp, csp)
    check("CSP blocks plugins", "object-src 'none'" in csp, csp)
    # The PCM player's AudioWorklet comes from a blob: URL, which browsers check
    # against script-src. Without it Chromium and Firefox refuse to load it.
    script_src = next(d for d in csp.split(';') if d.strip().startswith('script-src '))
    check("CSP lets the PCM player's worklet load", 'blob:' in script_src.split(), script_src)
    st, _, r = req(srv, 'GET', '/nope')
    check("404s carry them too", r.getheader('X-Content-Type-Options') == 'nosniff')
    srv.shutdown()
    srv = start_web(csp='off')
    _, _, r = req(srv, 'GET', '/dashboard')
    check("WEB_CSP = off drops CSP and framing header",
          r.getheader('Content-Security-Policy') is None and r.getheader('X-Frame-Options') is None)
    srv.shutdown()
    srv = start_web(csp="default-src *; frame-ancestors https://ha.example")
    _, _, r = req(srv, 'GET', '/dashboard')
    check("own policy with frame-ancestors replaces X-Frame-Options",
          r.getheader('X-Frame-Options') is None
          and 'ha.example' in (r.getheader('Content-Security-Policy') or ''))
    srv.shutdown()
    # Proxied apps keep their own headers.
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class App(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'ok')
    app = ThreadingHTTPServer(('127.0.0.1', 0), App)
    threading.Thread(target=app.serve_forever, daemon=True).start()
    from web import proxy
    srv = start_web()
    srv.RequestHandlerClass._GET_EXACT = dict(GatewayRequestHandler._GET_EXACT)
    import web_routes_get
    web_routes_get._test_app = lambda h, p: proxy.reverse_proxy(h, app.server_address[1], '/', prefix='/t')
    srv.RequestHandlerClass._GET_EXACT['/t/'] = 'g:_test_app'
    st, data, r = req(srv, 'GET', '/t/')
    check("proxied app answers", st == 200 and data == b'ok', (st, data))
    check("...without the gateway's CSP", r.getheader('Content-Security-Policy') is None)
    srv.shutdown()
    app.shutdown()


def body_limits():
    print("\n5. request body size and idle clients")
    srv = start_web()
    st, _, _ = req(srv, 'POST', '/nope', body=b'{}')
    check("small body passes", st == 404, st)
    port = srv.server_address[1]
    import socket
    s = socket.create_connection(('127.0.0.1', port), timeout=5)
    s.sendall(b'POST /key HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4000000000\r\n\r\n')
    resp = s.recv(200)
    s.close()
    check("4 GB Content-Length gets 413 without reading", resp.startswith(b'HTTP/1.1 413'), resp[:40])
    s = socket.create_connection(('127.0.0.1', port), timeout=5)
    s.sendall(b'POST /key HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n')
    resp = s.recv(200)
    s.close()
    check("negative Content-Length gets 400", resp.startswith(b'HTTP/1.1 400'), resp[:40])
    check("upload route has a bigger limit",
          next(lim for p, lim in GatewayRequestHandler._BODY_LIMITS if p == '/netplayer/upload')
          > 60 * 1024 * 1024)
    srv.shutdown()
    H = type('Hq', (GatewayRequestHandler,), {'timeout': 0.5})
    gw = types.SimpleNamespace(cloudflare_tunnel=None, _plugin_web_routes={}, link_server=None)
    H.parent = types.SimpleNamespace(gateway=gw)
    srv = ThreadedServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import time
    s = socket.create_connection(('127.0.0.1', srv.server_address[1]), timeout=5)
    s.sendall(b'GET /dashboard HTTP/1.1\r\n')     # then goes quiet
    t0 = time.monotonic()
    try:
        gone = s.recv(100) == b''
    except OSError:
        gone = True
    check("a client that goes quiet is dropped after the timeout",
          gone and time.monotonic() - t0 < 4, time.monotonic() - t0)
    s.close()
    srv.shutdown()


def tls_handshake_off_accept_loop():
    print("\n6. HTTPS: a stalled TLS handshake doesn't block other clients")
    import shutil
    import ssl
    import socket
    import subprocess
    import tempfile
    if not shutil.which('openssl'):
        print("  SKIP  no openssl")
        return
    d = tempfile.mkdtemp(prefix='rg_tls_')
    crt, key = os.path.join(d, 'c.pem'), os.path.join(d, 'k.pem')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-subj', '/CN=localhost', '-keyout', key, '-out', crt],
                   capture_output=True, check=True)
    H = type('Ht', (GatewayRequestHandler,), {'timeout': 3})
    gw = types.SimpleNamespace(cloudflare_tunnel=None, _plugin_web_routes={}, link_server=None)
    H.parent = types.SimpleNamespace(gateway=gw)
    H.password = ''
    srv = ThreadedServer(('127.0.0.1', 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    staller = socket.create_connection(('127.0.0.1', port))   # connects, never says hello
    cctx = ssl._create_unverified_context()
    c = http.client.HTTPSConnection('127.0.0.1', port, timeout=3, context=cctx)
    try:
        c.request('GET', '/dashboard')
        st = c.getresponse().status
    except Exception as e:
        st = repr(e)
    check("second client is served while the first stalls its handshake", st == 200, st)
    staller.close()
    c.close()
    srv.shutdown()
    shutil.rmtree(d, ignore_errors=True)


def manager_edit_xss():
    print("\n7. /manager/edit and /manager/view take only the three doc names")
    import web_routes_manager as wm

    class H:
        def __init__(self, path):
            self.path, self.out, self.code = path, [], None
            self.wfile = types.SimpleNamespace(write=self.out.append)

        def send_response(self, c):
            self.code = c

        def send_header(self, *a):
            pass

        def end_headers(self):
            pass
    eng = types.SimpleNamespace(read_doc=lambda n: '# hi' if n in ('hourly', 'daily', 'constitution') else None)
    parent = types.SimpleNamespace(gateway=types.SimpleNamespace(manager_engine=eng))
    h = H("/manager/edit?doc=%27%29%3Balert(1)%2F%2F<script>")
    wm.handle_manager_edit(h, parent)
    check("unknown doc on /manager/edit is 404", h.code == 404 and not b''.join(h.out), h.code)
    h = H("/manager/view?doc=<script>alert(1)</script>")
    wm.handle_manager_view(h, parent)
    check("unknown doc on /manager/view is 404", h.code == 404, h.code)
    h = H("/manager/edit?doc=hourly")
    wm.handle_manager_edit(h, parent)
    page = b''.join(h.out).decode()
    check("known doc still renders", h.code == 200 and 'Hourly Tasks' in page, h.code)
    check("doc name reaches the script as a JSON string", 'doc: "hourly"' in page)


def installer_sudoers():
    print("\n8. install.sh grants tee only on the SDR config files")
    text = open(os.path.join(REPO, 'scripts', 'install.sh'), encoding='utf-8').read()
    import re
    tee_lines = [ln for ln in text.splitlines() if 'NOPASSWD:' in ln and 'TEE_BIN' in ln]
    check("no wildcard in a tee rule", tee_lines and not any('*' in ln for ln in tee_lines), tee_lines)
    import plugins.sdr as sdr
    cls = next(c for c in vars(sdr).values() if isinstance(c, type) and hasattr(c, 'CONFIG_PATH_SDR2'))
    granted = {re.sub(r'.*\$TEE_BIN ', '', ln).strip() for ln in tee_lines}
    paths = {cls.CONFIG_PATH, cls.CONFIG_PATH_SDR2, cls.CONFIG_PATH_SINGLE}
    check("every file the SDR plugin writes is granted, nothing else", granted == paths, (granted, paths))


def fleet_tools():
    print("\n9. fleet MCP tools: SSH keys, no loopback targets, config redaction")
    from mcp_server.tools import fleet
    src = open(fleet.__file__, encoding='utf-8').read()
    check("no sshpass -p (password in ps)", "'-p', password" not in src and "sshpass', '-p'" not in src)
    check("no StrictHostKeyChecking=no", 'StrictHostKeyChecking=no' not in src)
    status = {'link_endpoints': [{'name': 'd75-pi', 'addr': '192.168.2.40:51234'},
                                 {'name': 'kv4p-remote', 'addr': '127.0.0.1:40122'}]}
    real = fleet._get
    fleet._get = lambda path, *a, **k: status
    try:
        check("LAN endpoint resolves to its address",
              fleet._resolve_endpoint_host('d75-pi') == ('192.168.2.40', fleet.ENDPOINT_SSH_USER))
        try:
            fleet._resolve_endpoint_host('kv4p-remote')
            refused = False
        except ValueError as e:
            refused = 'tunnel' in str(e)
        check("tunnel endpoint (127.0.0.1) is refused", refused)
    finally:
        fleet._get = real
    calls = []
    import subprocess
    real_run = subprocess.run
    subprocess.run = lambda argv, **k: calls.append((argv, k)) or types.SimpleNamespace(
        returncode=0, stdout='up', stderr='')
    try:
        os.environ.pop('RG_ENDPOINT_SSH_PASSWORD', None)
        fleet._ssh_cmd('192.168.2.40', 'user', 'uptime')
        argv = calls[-1][0]
        check("key login: BatchMode, accept-new", argv[0] == 'ssh' and 'BatchMode=yes' in argv
              and 'StrictHostKeyChecking=accept-new' in argv, argv)
        os.environ['RG_ENDPOINT_SSH_PASSWORD'] = 'pw123'
        fleet._ssh_cmd('192.168.2.40', 'user', 'uptime')
        argv, kw = calls[-1]
        check("password fallback goes through the environment, not argv",
              'pw123' not in ' '.join(argv) and kw['env'].get('SSHPASS') == 'pw123', argv)
    finally:
        subprocess.run = real_run
        os.environ.pop('RG_ENDPOINT_SSH_PASSWORD', None)
    from mcp_server.tools import radios
    import tempfile
    d = tempfile.mkdtemp(prefix='rg_cfgread_')
    with open(os.path.join(d, 'gateway_config.txt'), 'w') as f:
        f.write("WEB_EXTRA_USERS = bob:pbkdf2_sha256$1$abc$def\nCAT_PASSWORD = x\n"
                "PACKET_APRS_IS_PASSCODE = 12345\nGATEWAY_NAME = Shack\n")
    saved = radios.GW_ROOT
    radios.GW_ROOT = d
    try:
        out = radios.config_read.fn() if hasattr(radios.config_read, 'fn') else radios.config_read()
    finally:
        radios.GW_ROOT = saved
    check("WEB_EXTRA_USERS hashes redacted", 'pbkdf2' not in out, out)
    check("passcode redacted", '12345' not in out, out)
    check("ordinary values still shown", 'Shack' in out, out)


def main():
    host_rules()
    host_http()
    container_nets()
    security_headers()
    body_limits()
    tls_handshake_off_accept_loop()
    manager_edit_xss()
    installer_sudoers()
    fleet_tools()
    print("\nALL PASS" if not failed else f"\n{failed} FAILED")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
