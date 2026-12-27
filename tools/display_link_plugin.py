#!/usr/bin/env python3
"""Display endpoint: a screen showing the gateway, with no radio attached.

It registers over the Gateway Link so the screen appears on the dashboard with
its health, can be restarted from there, and updates its code from the gateway
like any other endpoint. It has no audio, PTT or routing: the panel itself
(tools/pi_panel) reads the web API and plays audio on its own device.

The panel is a separate desktop program. It reports what it is doing through a
small JSON file, and reloads itself when an update replaces its files.
"""
import json
import time

try:
    from gateway_link import EndpointPlugin
except ImportError:          # a partial update left an older gateway_link
    from gateway_link import RadioPlugin as EndpointPlugin

PANEL_STATUS_FILE = '/tmp/rgpanel.status.json'
PANEL_STALE_S = 20


class DisplayPlugin(EndpointPlugin):
    name = 'display'
    capabilities = {
        'display': True,
        'audio_rx': False,
        'audio_tx': False,
        'ptt': False,
        'status': True,
    }
    status_interval = 5.0

    def setup(self, config):
        self._started = time.monotonic()

    def get_audio(self, chunk_size=4800):
        time.sleep(0.04)        # nothing to capture; keep the endpoint's loop idle
        return None, False

    def get_status(self):
        status = {'plugin': self.name,
                  'uptime': round(time.monotonic() - getattr(self, '_started', time.monotonic()), 1),
                  'panel': read_panel_status()}
        status.update(self._get_system_stats())
        return status


def read_panel_status(path=PANEL_STATUS_FILE, now=None):
    """What the panel last reported, or {'running': False} if it has gone quiet."""
    try:
        with open(path) as f:
            data = json.load(f)
        age = (now if now is not None else time.time()) - float(data['time'])
    except (OSError, ValueError, KeyError, TypeError):
        return {'running': False}
    if age > PANEL_STALE_S:
        return {'running': False}
    return dict(data, running=True)
