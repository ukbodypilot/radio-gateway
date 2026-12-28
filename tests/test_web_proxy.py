"""web/proxy.py: the shared reverse proxy behind /family/, /tesla/, /ring/,
/grafana/, /prometheus/, /pat/ and /adsb/.

Before 2026-12-18 each route had its own copy; most followed redirects on the
server (the browser stayed on the wrong URL and lost Set-Cookie), and /pat and
/adsb dropped Content-Encoding (compressed replies arrived as garbage)."""
import email.message
import gzip
import http.server
import io
import os
import socket
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import web_routes_get  # noqa: E402
import web_routes_proxy  # noqa: E402
from web.proxy import reverse_proxy  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail else ''}")
    if not cond:
        FAIL.append(name)


SEEN = {}


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, status, headers=(), body=b''):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        SEEN['path'] = self.path
        SEEN['headers'] = dict(self.headers)
        if self.path.startswith('/v/abc'):
            if self.path == '/v/abc':
                return self._reply(307, [('Location', 'abc/')])
            return self._reply(200, [('Content-Type', 'text/html')], b'viewer page')
        if self.path == '/login':
            return self._reply(302, [('Location', '/home'), ('Set-Cookie', 'sid=1; Path=/')])
        if self.path == '/gz':
            return self._reply(200, [('Content-Type', 'text/plain'), ('Content-Encoding', 'gzip')],
                               gzip.compress(b'hello'))
        if self.path.startswith('/ui'):
            return self._reply(200, [('Content-Type', 'text/html')], b'<html><head></head></html>')
        return self._reply(404, [('Content-Type', 'text/plain')], b'nope')

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        SEEN['body'] = self.rfile.read(n)
        SEEN['headers'] = dict(self.headers)
        self._reply(201, [('Content-Type', 'application/json')], b'{"ok":true}')


up = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
threading.Thread(target=up.serve_forever, daemon=True).start()
PORT = up.server_address[1]


class FakeHandler:
    """Just enough of BaseHTTPRequestHandler for the proxy."""

    def __init__(self, path, command='GET', headers=None, body=b''):
        self.path, self.command = path, command
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        if body:
            self.headers['Content-Length'] = str(len(body))
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.client_address = ('192.168.2.50', 1234)
        self.status, self.out = None, []

    def send_response(self, s):
        self.status = s

    def send_header(self, k, v):
        self.out.append((k, v))

    def end_headers(self):
        pass

    def hdr(self, name):
        return [v for k, v in self.out if k.lower() == name.lower()]


h = FakeHandler('/family/v/abc')
reverse_proxy(h, PORT, '/v/abc', prefix='/family')
check('a redirect goes to the browser, not followed', h.status == 307, str(h.status))
check('a relative Location is left alone', h.hdr('Location') == ['abc/'], str(h.hdr('Location')))

h = FakeHandler('/family/login')
reverse_proxy(h, PORT, '/login', prefix='/family')
check('an absolute-path Location moves under the prefix', h.hdr('Location') == ['/family/home'],
      str(h.hdr('Location')))
check('Set-Cookie on a redirect reaches the browser', h.hdr('Set-Cookie') == ['sid=1; Path=/'])

h = FakeHandler('/adsb/gz', headers={'Accept-Encoding': 'gzip'})
reverse_proxy(h, PORT, '/gz', prefix='/adsb')
check('the proxy asks the app for identity encoding', SEEN['headers'].get('Accept-Encoding') == 'identity',
      str(SEEN['headers'].get('Accept-Encoding')))
check('a compressed reply keeps its Content-Encoding', h.hdr('Content-Encoding') == ['gzip'])
check('...and its bytes', gzip.decompress(h.wfile.getvalue()) == b'hello')
check('Content-Length matches the body', h.hdr('Content-Length') == [str(len(h.wfile.getvalue()))])

h = FakeHandler('/tesla/missing')
reverse_proxy(h, PORT, '/missing', prefix='/tesla')
check('a 404 is relayed with its body', h.status == 404 and h.wfile.getvalue() == b'nope')

h = FakeHandler('/family/api', command='POST', headers={'Content-Type': 'application/json'}, body=b'{"a":1}')
reverse_proxy(h, PORT, '/api', prefix='/family', forward=('Content-Type',),
              extra_headers={'X-Forwarded-For': '203.0.113.9'})
check('a POST body is forwarded', SEEN.get('body') == b'{"a":1}' and h.status == 201)
check('extra headers are added', SEEN['headers'].get('X-Forwarded-For') == '203.0.113.9')

h = FakeHandler('/ring/x', command='POST', body=b'ignored')
reverse_proxy(h, PORT, '/x', prefix='/ring', allow_body=False)
check('allow_body=False sends a GET', SEEN['path'] == '/x' and h.status == 404)

s = socket.socket()
s.bind(('127.0.0.1', 0))
dead = s.getsockname()[1]
s.close()
h = FakeHandler('/ring/')
reverse_proxy(h, dead, '/', prefix='/ring', down_page=b'down')
check('an app that is not running gets the 503 page', h.status == 503 and h.wfile.getvalue() == b'down')

# The real route handlers
parent = types.SimpleNamespace(gateway=types.SimpleNamespace(packet_plugin=types.SimpleNamespace(_pat_port=PORT)),
                               config=types.SimpleNamespace(ADSB_PORT=PORT))
h = FakeHandler('/pat?x=1')
web_routes_get.handle_pat_proxy(h, parent)
check('/pat maps to /ui and keeps the query', SEEN['path'] == '/ui?x=1', SEEN['path'])
check('/pat HTML gets its <base href>', b'<base href="/pat/">' in h.wfile.getvalue())
h = FakeHandler('/adsb/v/abc/')
web_routes_get.handle_adsb_proxy(h, parent)
check('/adsb strips its prefix', SEEN['path'] == '/v/abc/' and h.wfile.getvalue() == b'viewer page')
old = web_routes_proxy.FAMILY_LOCATOR_PORT
web_routes_proxy.FAMILY_LOCATOR_PORT = PORT
h = FakeHandler('/family/v/abc', headers={'Cf-Connecting-Ip': '198.51.100.7', 'Cf-Ray': 'x'})
web_routes_get.handle_family_proxy(h, parent)
web_routes_proxy.FAMILY_LOCATOR_PORT = old
check('/family passes the tunnel client in X-Forwarded-For',
      SEEN['headers'].get('X-Forwarded-For') == '198.51.100.7')
check('/family/v/<token> redirect reaches the browser', h.status == 307 and h.hdr('Location') == ['abc/'])

up.shutdown()
print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
