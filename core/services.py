"""Service objects pulled out of RadioGateway, and the aliases that keep the
gateway's old attribute names working (2026-12 review, "god object").

RadioGateway used to hold ~190 loose attributes. Clusters of them now live in
small objects (gw.link: core/link_state.py; gw.tts and gw.mutes: below). The
old names stay as ServiceAttr aliases on the class, read and written through
the service, so existing callers don't change; new code should use the
service directly.
"""

import threading


class ServiceAttr:
    """An old gateway attribute name that reads/writes `obj.<service>.<field>`.
    Creates the service on first use, so objects built with __new__ (tests)
    work too."""

    def __init__(self, service, field, factory):
        self.service, self.field, self.factory = service, field, factory

    def _svc(self, obj):
        svc = obj.__dict__.get(self.service)
        if svc is None:
            svc = obj.__dict__[self.service] = self.factory()
        return svc

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return getattr(self._svc(obj), self.field)

    def __set__(self, obj, value):
        setattr(self._svc(obj), self.field, value)


class TtsState:
    """The live TTS backend. apply_tts_engine() builds a new engine first and
    publishes (engine, backend) together under the lock, so readers never see
    'kokoro' paired with the edge module."""

    def __init__(self):
        self.engine = None
        self.backend = ''
        self.lock = threading.Lock()
        self.kokoro_instance = None     # built once, reused on switching back

    def snapshot(self):
        lock = self.lock
        if lock is None:
            return self.backend, self.engine
        with lock:
            return self.backend, self.engine

    def publish(self, engine, backend):
        with self.lock:
            self.engine = engine
            self.backend = backend


class MuteState:
    """The gateway's own mute switches (sources and sinks that aren't link
    endpoints or plugins, which carry their own)."""

    FIELDS = ('tx', 'rx', 'speaker', 'sdr', 'sdr2', 'remote_audio', 'announce_input')

    def __init__(self):
        self.tx = False               # Mumble -> radio
        self.rx = False               # radio -> Mumble
        self.speaker = False          # local speaker output
        self.sdr = False              # SDR tuner 1
        self.sdr2 = False             # SDR tuner 2
        self.remote_audio = False     # remote audio client input
        self.announce_input = False   # network announcement input

    def as_dict(self):
        return {f: getattr(self, f) for f in self.FIELDS}


TTS_ALIASES = {'tts_engine': 'engine', '_tts_backend': 'backend', '_tts_lock': 'lock',
               '_kokoro_instance': 'kokoro_instance'}
MUTE_ALIASES = {'tx_muted': 'tx', 'rx_muted': 'rx', 'speaker_muted': 'speaker',
                'sdr_muted': 'sdr', 'sdr2_muted': 'sdr2', 'remote_audio_muted': 'remote_audio',
                'announce_input_muted': 'announce_input'}


def install_aliases(cls):
    """Put every old name on the gateway class as a ServiceAttr."""
    from core.link_state import LINK_ALIASES, LinkState
    for service, factory, table in (('link', LinkState, LINK_ALIASES),
                                    ('tts', TtsState, TTS_ALIASES),
                                    ('mutes', MuteState, MUTE_ALIASES)):
        for old, field in table.items():
            setattr(cls, old, ServiceAttr(service, field, factory))
    return cls
