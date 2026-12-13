"""What the gateway says about its radios, and the two choices we can make."""
import json
import threading
import time
import urllib.error
import urllib.request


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

    def stop(self):
        self._running = False
        self._wake.set()

    def _get(self, url, body=None, timeout=3):
        req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
                                     {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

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
                self.data = self._get(base + '/routing/client')
                ms = (time.monotonic() - t0) * 1000
                self.rtt_ms = ms if self.rtt_ms is None else self.rtt_ms * 0.8 + ms * 0.2
                self.api, self.error, self._fails = 'ok', '', 0
            except urllib.error.HTTPError as e:
                self.data = {}
                self.api = {401: 'login', 403: 'login', 404: 'old'}.get(e.code, 'down')
                self.error = f'HTTP {e.code}'
            except (OSError, ValueError) as e:
                self._fails += 1
                if self._fails > 2 or self.api != 'ok':     # one lost poll is not an outage
                    self.data, self.api, self.rtt_ms = {}, 'down', None
                    self.error = str(getattr(e, 'reason', e))
            pause = 0.15 if self.api == 'ok' and not self.slow else 1.0 if self.api == 'ok' else 3.0
            self._wake.wait(pause)
            self._wake.clear()

    def route(self, **choice):
        """hear=<radio id or None>, talk=<sink id or None>. Returns '' or what went wrong."""
        base = self._base()
        if not base:
            return 'Not connected to the gateway.'
        self.busy = True
        try:
            # Rebuilding the gateway's buses takes a few seconds.
            r = self._get(base + '/routing/cmd', {'cmd': 'client_route', **choice}, timeout=30)
            return '' if r.get('ok') and not r.get('warning') else \
                str(r.get('error') or r.get('warning') or 'The gateway refused.')
        except (OSError, ValueError) as e:
            return f"The gateway didn't answer: {getattr(e, 'reason', e)}"
        finally:
            self.busy = False
            self._wake.set()
