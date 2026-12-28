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


def main():
    host_rules()
    host_http()
    container_nets()
    print("\nALL PASS" if not failed else f"\n{failed} FAILED")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
