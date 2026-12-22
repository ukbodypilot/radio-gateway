"""A stand-in gateway for routing tests: the real BusManager, SoloBus and web
command code, with pretend radios that only count what reaches them."""
import copy
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _hwstubs  # noqa: E402,F401
import numpy as np  # noqa: E402
from atomic_json import save_json  # noqa: E402
from bus_manager import BusManager  # noqa: E402
from config_schema import DEFAULTS  # noqa: E402
from web.desk_cmds import _DeskCmdsMixin  # noqa: E402
from web.routing_cmds import _RoutingCmdsMixin  # noqa: E402
from web_server import WebConfigServer  # noqa: E402

TONE = np.tile(np.array([8000, -8000], dtype=np.int16), 1200).tobytes()


class Source:
    """Anything that makes audio while .on is set."""
    ptt_control = False

    def __init__(self, name, ptt=False):
        self.name, self.enabled, self.priority = name, True, 5
        self.ptt_control, self.on, self.pulls = ptt, False, 0
        self.audio_boost, self.audio_level, self.muted, self.duck = 1.0, 0, False, False
        self.client_connected = self.active = True

    def setup(self):
        self.active = True
        return True

    def cleanup(self):
        self.active = False

    def get_audio(self, chunk=2400):
        self.pulls += 1
        return (TONE, self.ptt_control) if self.on else (None, False)


class Radio(Source):
    """A radio or AllStar node with a transmitter."""
    CAPABILITIES = {'audio_rx', 'audio_tx', 'ptt'}

    def __init__(self, name):
        super().__init__(name)
        self.PLUGIN_NAME, self.node = name, ''
        self.tx_muted, self.tx_audio_boost, self.tx_audio_level = False, 1.0, 0
        self.ptt_active, self.sent, self.keyings = False, 0, []

    def execute(self, cmd):
        if cmd.get('cmd') == 'ptt':
            self.ptt_active = cmd['state']
            self.keyings.append(cmd['state'])
        return {'ok': True}

    def put_audio(self, pcm):
        self.sent += 1


class Recorder:
    def __init__(self):
        self.fed, self.stopped = {}, []

    def feed(self, bus_id, pcm):
        self.fed[bus_id] = self.fed.get(bus_id, 0) + 1

    def stop(self, bus_id=None):
        self.stopped.append(bus_id)

    def set_retention(self, bus_id, hours):
        pass


class Gateway(types.SimpleNamespace):
    def __getattr__(self, name):        # whatever a test has no use for
        if name.startswith('__'):
            raise AttributeError(name)
        return None

    def _save_link_settings(self):
        self.link_saves += 1

    def _save_source_gains(self):
        pass


def bus(bus_id, sources, sinks=(), kind='solo', name=None, **processing):
    return {'id': bus_id, 'name': name or bus_id, 'type': kind, 'sources': list(sources),
            'sinks': list(sinks), 'processing': processing}


def wires(busses):
    return ([{'type': 'source-bus', 'from': s, 'to': b['id']} for b in busses for s in b['sources']]
            + [{'type': 'bus-sink', 'from': b['id'], 'to': s} for b in busses for s in b['sinks']])


class Web(_RoutingCmdsMixin, _DeskCmdsMixin):
    _get_routing_status = WebConfigServer._get_routing_status


def standin(busses):
    """(gateway, web) wired as `busses`, tick thread running. Stop it with
    gateway.bus_manager.stop()."""
    path = os.path.join(tempfile.mkdtemp(), 'routing_config.json')
    save_json(path, {'busses': copy.deepcopy(busses), 'connections': wires(busses)})
    cfg = types.SimpleNamespace(**DEFAULTS)
    cfg.STREAM_DUAL_CHANNEL = False
    gw = Gateway(
        config=cfg, link_endpoints={}, link_endpoint_settings={}, link_saves=0,
        _link_last_status={}, _link_ptt_active={}, _link_tx_levels={}, _bus_sinks={},
        calculate_audio_level=lambda pcm: 50, _speaker_enqueue=lambda pcm: None,
        _muted_sinks=set(), _sink_gains={}, _source_gains={},
        _external_plugins={'usrp': Radio('AllStar 1 (USRP)'), 'usrp2': Radio('AllStar 2 (USRP)')},
        th9800_plugin=Radio('TH-9800'),
        sdr_plugin=types.SimpleNamespace(_tuner1=Source('SDR1'), _tuner2=Source('SDR2'),
                                         frequency=446.76, frequency2=446.64, modulation='nfm',
                                         modulation2='nfm', audio_level=0),
        web_mic_source=Source('WebMic', True), announcer_source=Source('Announcer', True),
        bgm_source=Source('BGM', True), playback_source=Source('Playback', True),
        netplayer_source=Source('NetPlayer', True), remote_audio_source=Source('RemoteAudio', True),
        loop_recorder=Recorder(), transcriber=types.SimpleNamespace(feed=lambda *a, **k: None),
        stream_output=types.SimpleNamespace(connected=True, send_audio=lambda *a, **k: None))
    gw.bus_manager = BusManager(gw)
    gw.bus_manager._config_path = path
    web = Web()
    web.gateway, web._ROUTING_CONFIG_PATH = gw, path
    gw.bus_manager.start()
    return gw, web
