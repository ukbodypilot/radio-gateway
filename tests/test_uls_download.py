"""ULS download: curl first (the FCC's Akamai front end 403s Python's urllib), urllib fallback."""
import os, sys, http.server, threading, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from speaker_id import uls

BODY = b'PK-fake-zip-' * 1000


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/ok.zip':
            self.send_response(403); self.end_headers(); return
        self.send_response(200)
        self.send_header('Content-Length', str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *a):
        pass


def _server():
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f'http://127.0.0.1:{s.server_address[1]}'


def _run(which):
    s, base = _server()
    real = uls.shutil.which
    uls.shutil.which = which
    try:
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, 'x.zip')
            uls.download(base + '/ok.zip', dest)
            assert open(dest, 'rb').read() == BODY
            try:
                uls.download(base + '/denied.zip', dest)
            except Exception as e:
                return type(e).__name__, str(e)
            raise AssertionError('a 403 must raise')
    finally:
        uls.shutil.which = real
        s.shutdown()


def test_curl_path_downloads_and_raises_on_403():
    assert uls.shutil.which('curl'), 'curl not installed'
    kind, msg = _run(uls.shutil.which)
    assert kind == 'RuntimeError' and 'curl exit 22' in msg


def test_urllib_fallback_without_curl():
    kind, _msg = _run(lambda _n: None)
    assert kind == 'HTTPError'


if __name__ == '__main__':
    test_curl_path_downloads_and_raises_on_403()
    test_urllib_fallback_without_curl()
    print('OK')
