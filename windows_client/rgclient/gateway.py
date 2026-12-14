"""What the gateway says about its radios, and the two choices we can make."""
import http.client
import json
import threading
import time
import urllib.parse
import urllib.request


POLL_S = 0.05        # the gateway's levels change once per 50 ms audio tick; faster shows nothing new


class GatewayPoll(threading.Thread):
    def __init__(self, base):
        """base: callable returning 'http://host:port', or None for offline."""
        super().__init__(daemon=True, name='Gateway')
        self._base = base
        self._running = True
        self._wake = threading.Event()
        self.data = {}
        self.api = 'off'            # off | ok | old | login | down
        self.error = ''
        self.rtt_ms = None
        self.busy = False           # a Hear/Talk change is being made
        self.slow = False           # nobody is looking
        self._fails = 0
        self._conn = None

    def stop(self):
        self._running = False
        self._wake.set()

    def _read(self, base):
        """(HTTP status, answer), over one connection that stays open."""
        if self._conn is None or self._conn[0] != base:
            self._close()
            where = urllib.parse.urlsplit(base)
            self._conn = base, http.client.HTTPConnection(where.hostname, where.port, timeout=3)
        self._conn[1].request('GET', '/routing/client')
        r = self._conn[1].getresponse()
        body = r.read()
        return r.status, json.loads(body) if r.status == 200 else {}

    def _close(self):
        if self._conn:
            self._conn[1].close()
            self._conn = None

    def run(self):
        while self._running:
            base = self._base()
            if not base:
                self.data, self.api, self.error, self.rtt_ms, self._fails = {}, 'off', '', None, 0
                self._wake.wait(0.2)
                self._wake.clear()
                continue
            t0 = time.monotonic()
            try:
                status, data = self._read(base)
                self.data = data
                if status != 200:
                    self._close()
                    self.api = {401: 'login', 403: 'login', 404: 'old'}.get(status, 'down')
                    self.error = f'HTTP {status}'
                    self._pause(3.0)
                    continue
                ms = (time.monotonic() - t0) * 1000
                self.rtt_ms = ms if self.rtt_ms is None else self.rtt_ms * 0.8 + ms * 0.2
                self.api, self.error, self._fails = 'ok', '', 0
            except (OSError, ValueError, http.client.HTTPException) as e:
                self._close()
                self._fails += 1
                if self._fails > 2 or self.api != 'ok':     # one lost poll is not an outage
                    self.data, self.api, self.rtt_ms = {}, 'down', None
                    self.error = str(getattr(e, 'reason', e))
            took = time.monotonic() - t0
            self._pause(3.0 if self.api != 'ok' else 1.0 if self.slow else max(0.01, POLL_S - took))
        self._close()

    def _pause(self, seconds):
        self._wake.wait(seconds)
        self._wake.clear()

    def route(self, **choice):
        """hear=<radio id or None>, talk=<sink id or None>. Returns '' or what went wrong."""
        base = self._base()
        if not base:
            return 'Not connected to the gateway.'
        self.busy = True
        try:
            # Rebuilding the gateway's buses takes a few seconds.
            req = urllib.request.Request(base + '/routing/cmd', json.dumps({'cmd': 'client_route', **choice}).encode(),
                                         {'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=30) as answer:
                r = json.load(answer)
            return '' if r.get('ok') and not r.get('warning') else \
                str(r.get('error') or r.get('warning') or 'The gateway refused.')
        except (OSError, ValueError) as e:
            return f"The gateway didn't answer: {getattr(e, 'reason', e)}"
        finally:
            self.busy = False
            self._wake.set()
