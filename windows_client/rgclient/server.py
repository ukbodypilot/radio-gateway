"""The window's page and its line to the client, on 127.0.0.1 only.

Every request needs the random token from the page's address, so no other
program's web page can press talk. The Host check stops a web site from
reaching us through a name that resolves to 127.0.0.1.
"""
import hmac
import http.server
import json
import mimetypes
import os
import secrets
import threading
import time

UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ui')
# In a git checkout the stylesheet and fonts are still the gateway's (see bundle.py).
WEB = os.path.normpath(os.path.join(UI, '..', '..', '..', 'web_pages'))
mimetypes.add_type('font/woff2', '.woff2')
mimetypes.add_type('text/javascript', '.js')


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, client, on_page=lambda: None, port=0):
        self.client, self.on_page = client, on_page
        self.token = secrets.token_urlsafe(24)
        self.pages = 0                      # windows watching right now
        super().__init__(('127.0.0.1', port), Handler)
        self.url = f'http://127.0.0.1:{self.server_port}/?t={self.token}'
        threading.Thread(target=self.serve_forever, daemon=True, name='Page').start()

    def handle_error(self, request, address):
        pass                                # a closed window is not an error


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):
        pass

    def _allowed(self, token):
        host_ok = self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'
        if host_ok and token and hmac.compare_digest(token.encode(), self.server.token.encode()):
            return True
        self._reply(403, b'', 'text/plain')
        return False

    def _reply(self, code, body, kind):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path, _, query = self.path.partition('?')
        if path == '/':
            if self._allowed(query.removeprefix('t=')):
                self._file('index.html')
        elif path == '/events':
            if self._allowed(query.removeprefix('t=')):
                self._events()
        else:                               # styles, fonts and script hold no secrets
            self._file(path.lstrip('/'))

    def _file(self, name):
        for root in (UI, WEB):
            path = os.path.normpath(os.path.join(root, name))
            if path.startswith(root + os.sep) and os.path.isfile(path):
                break
        else:
            return self._reply(404, b'', 'text/plain')
        with open(path, 'rb') as f:
            self._reply(200, f.read(), mimetypes.guess_type(path)[0] or 'application/octet-stream')

    def do_POST(self):
        size = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(min(size, 65536))
        if not self._allowed(self.headers.get('X-Token')):
            return
        try:
            msg = json.loads(body)
            answer = self.server.client.command(msg) if isinstance(msg, dict) else {'ok': False}
        except ValueError:
            answer = {'ok': False, 'error': 'Bad request'}
        self._reply(200, json.dumps(answer).encode(), 'application/json')

    def _events(self):
        """Meters 20 times a second; the rest when it changes."""
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.close_connection = True
        self.server.pages += 1
        self.server.on_page()
        client, last, n = self.server.client, None, 0
        try:
            while True:
                out = f'event: m\ndata: {json.dumps([client.meters(), client.radio_levels()])}\n\n'
                if n % 3 == 0:
                    state = json.dumps(client.state())
                    if state != last:
                        last = state
                        out += f'event: s\ndata: {state}\n\n'
                self.wfile.write(out.encode())
                n += 1
                time.sleep(0.05)
        except OSError:
            pass
        finally:
            self.server.pages -= 1
