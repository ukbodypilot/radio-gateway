"""Settings: one JSON file in the per-user data folder, written atomically."""
import json
import os
import threading

APP = 'RadioGatewayClient'
OLD_NAME = 'windows_audio_client.json'      # the pre-2.0 client's settings

DEFAULTS = {
    'gateway_host': '', 'tx_port': 9602, 'rx_port': 9600, 'web_port': 8080,
    'online': True,
    # device names; '' = the Windows default, None = not used
    'speaker': '', 'mic': '', 'program': None,
    'speaker_vol': 100, 'speaker_on': True,
    'program_vol': 100, 'program_on': False, 'duck': 25,
    'mic_gain_db': 0.0, 'effect': 'Raw', 'effect_on': False,
    'latch': False, 'hotkey_on': False, 'hotkey_vk': 120, 'hotkey_name': 'F9',
    'talk_limit_s': 180,                     # 0 = no limit here; the gateway has its own
    'record_dir': '', 'updates': True, 'to_tray': True, 'window': None,
}


def data_dir():
    path = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~/.local/share'), APP)
    os.makedirs(path, exist_ok=True)
    return path


def write_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def from_old(old):
    """Translate the old client's settings. Its device names are kept as they
    are: devices.match() knows how each Windows audio API spells them."""
    import math
    new = {k: old[k] for k in ('gateway_host', 'tx_port', 'rx_port', 'web_port') if old.get(k)}
    for key, was in (('speaker', 'rx_device_name'), ('mic', 'mic_device_name'),
                     ('program', 'tx_device_name')):
        if old.get(was):
            name = old[was]
            generic = name.startswith(('Microsoft Sound Mapper', 'Primary Sound'))
            new[key] = '' if generic else name
    if old.get('mic_vol'):
        new['mic_gain_db'] = round(max(-20.0, min(20.0, 20 * math.log10(old['mic_vol'] / 100))), 1)
    for key, was in (('duck', 'duck_pct'), ('program_on', 'tx_live'), ('latch', 'ptt_latch'),
                     ('record_dir', 'wav_dir'), ('updates', 'update_enabled'), ('online', 'auto_connect')):
        if was in old:
            new[key] = old[was]
    return new


class Settings:
    """Dict-like, thread-safe, saved shortly after a change."""

    def __init__(self, folder=None, legacy_dirs=()):
        self.path = os.path.join(folder or data_dir(), 'settings.json')
        self._lock = threading.RLock()
        self._timer = None
        self.warning = ''
        self._data = dict(DEFAULTS)
        self._load([os.path.dirname(self.path), *legacy_dirs])

    def _load(self, old_dirs):
        try:
            with open(self.path, encoding='utf-8') as f:
                saved = json.load(f)
            self._data.update({k: v for k, v in saved.items() if k in DEFAULTS})
            return
        except FileNotFoundError:
            pass
        except (ValueError, OSError, AttributeError) as e:
            # Keep the damaged file: overwriting it would destroy the evidence.
            self.warning = f'Settings could not be read ({e}); starting with defaults.'
            try:
                os.replace(self.path, self.path + '.damaged')
            except OSError:
                pass
            return
        for folder in old_dirs:
            try:
                with open(os.path.join(folder, OLD_NAME), encoding='utf-8') as f:
                    self._data.update(from_old(json.load(f)))
                self.save()
                return
            except (OSError, ValueError):
                continue

    def __getitem__(self, key):
        with self._lock:
            return self._data[key]

    def all(self):
        with self._lock:
            return dict(self._data)

    def set(self, **values):
        with self._lock:
            unknown = set(values) - set(DEFAULTS)
            if unknown:
                raise KeyError(', '.join(sorted(unknown)))
            if all(self._data[k] == v for k, v in values.items()):
                return
            self._data.update(values)
            if self._timer is None:          # dragging a slider is one write, not fifty
                self._timer = threading.Timer(0.5, self.save)
                self._timer.daemon = True
                self._timer.start()

    def save(self):
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            try:
                write_json(self.path, self._data)
            except OSError as e:
                self.warning = f'Settings could not be saved: {e}'
