"""LinkState: what the gateway knows about its link endpoints, in one object.

First service pulled out of RadioGateway (2026-12 review, "god object"). The
state used to be nine loose attributes on the gateway (link_endpoints,
_link_ptt_active, _link_last_status ...) written from gateway_setup's link
callbacks, core/audio_proc and web routes. It now lives here, with the
callbacks' bookkeeping as methods.

RadioGateway keeps the old attribute names as aliases (see LinkAttr), so the
~100 existing `gw.link_endpoints` / `gw._link_last_status` readers work
unchanged; new code should use `gw.link.<name>`.
"""

import os


class LinkState:
    """Link endpoints and displays: who is connected and what they last said.

    Written by the link server's reader threads (register, ack, status,
    disconnect) and read by the tick, the web routes and status. The dicts
    are replaced/updated whole-key at a time, which is safe to read from
    other threads; iterate over list(...) copies, as the tick does.
    """

    def __init__(self, settings_path=None):
        self.server = None          # GatewayLinkServer (multi-endpoint)
        self.endpoints = {}         # {name: LinkAudioSource}
        self.displays = {}          # {name: register info}; screens, no audio
        self.settings = {}          # {name: {rx_muted, tx_muted, rx_boost ...}}, persisted
        self.ptt_active = {}        # {name: bool}
        self.last_status = {}       # {name: dict}, merged from acks and status pushes
        self.tx_levels = {}         # {name: int}
        self.settings_path = settings_path or os.path.expanduser(
            '~/.config/radio-gateway/link_endpoints.json')
        self.scan_ack = None        # temporary ack hook while a web scan runs

    # ── persisted per-endpoint settings ──────────────────────────
    def load_settings(self):
        """Load saved per-endpoint settings (rx_muted, tx_muted ...)."""
        try:
            import json
            with open(self.settings_path) as f:
                self.settings = json.load(f)
        except (FileNotFoundError, ValueError):
            self.settings = {}

    def save_settings(self):
        try:
            os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
            from atomic_json import save_json
            save_json(self.settings_path, self.settings)
        except Exception as e:
            print(f"  [Link] Failed to save settings: {e}")

    # ── link callbacks' bookkeeping ──────────────────────────────
    def display_registered(self, name, info):
        self.displays[name] = info
        self.last_status[name] = {}

    def endpoint_registered(self, name, src):
        self.endpoints[name] = src
        self.ptt_active[name] = False
        self.last_status[name] = {}
        self.tx_levels[name] = 0

    def forget(self, name):
        """An endpoint or display went away. Returns its audio source, if any."""
        self.displays.pop(name, None)
        src = self.endpoints.pop(name, None)
        self.ptt_active.pop(name, None)
        self.last_status.pop(name, None)
        self.tx_levels.pop(name, None)
        return src

    def note_ack(self, name, cmd, result):
        """Fold a command's result into the cached endpoint status. Returns
        True when the result was a status snapshot."""
        if cmd == 'ptt':
            self.ptt_active[name] = result.get('ptt', False)
            return False
        st = self.last_status.setdefault(name, {})
        if cmd == 'status':
            st.update(result.get('status', result))
            return True
        # Any other command: merge its result fields (squelch, rf_power,
        # rit_hz, agc, rx_gain_db ...) so a web knob doesn't snap back to the
        # stale value until the endpoint's next periodic status push.
        st.update({k: v for k, v in result.items() if k not in ('ok', 'error', 'response')})
        return False

    def note_status(self, name, status):
        self.last_status.setdefault(name, {}).update(status)
        if 'ptt_active' in status:
            self.ptt_active[name] = status['ptt_active']


class LinkAttr:
    """The gateway's old attribute name for a LinkState field, read and
    written through gw.link. Creates gw.link on first use, so objects built
    with __new__ (tests) work too."""

    def __init__(self, field):
        self.field = field

    def _state(self, obj):
        st = obj.__dict__.get('link')
        if st is None:
            st = obj.__dict__['link'] = LinkState()
        return st

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return getattr(self._state(obj), self.field)

    def __set__(self, obj, value):
        setattr(self._state(obj), self.field, value)


# old gateway attribute -> LinkState field
LINK_ALIASES = {
    'link_server': 'server',
    'link_endpoints': 'endpoints',
    'link_displays': 'displays',
    'link_endpoint_settings': 'settings',
    '_link_ptt_active': 'ptt_active',
    '_link_last_status': 'last_status',
    '_link_tx_levels': 'tx_levels',
    '_link_settings_path': 'settings_path',
    '_link_scan_ack': 'scan_ack',
}
