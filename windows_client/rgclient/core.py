"""The client without a window: everything the page shows and can ask for."""
import os
import sys
import threading
import time

from . import audio, config, devices, fx, gateway, link, talk, update, win


class Client:
    def __init__(self, sd, settings):
        self.s = s = settings
        self.notice = s.warning
        self.talk = talk.TalkKey(limit=lambda: s['talk_limit_s'])
        self.sender = link.Sender(lambda: (s['gateway_host'], s['tx_port']) if self._online() else None)
        self.player = audio.Player()
        self.receiver = link.Receiver(lambda: s['rx_port'] if self._online() else None, self._heard)
        self.mixer = audio.Mixer(s, self.talk, self.sender, may_talk=lambda: self.sender.connected)
        self.devices = devices.DeviceThread(sd, {'mic': self.mixer.feed_mic, 'program': self.mixer.feed_program},
                                            self.player.pull)
        self.gateway = gateway.GatewayPoll(self._base)
        self.hotkey = win.Hotkey(s, self.talk)
        self.recorder = None
        self.update = {'status': 'off', 'version': update.digest(update.tree(update.installed_folder()))}
        self.on_restart = lambda: None
        self.on_quit = lambda: None
        self._route_lock = threading.Lock()
        self._update_wake = threading.Event()
        self._autostart = win.autostart()

    def _online(self):
        return self.s['online'] and self.s['gateway_host']

    def _base(self):
        return f"http://{self.s['gateway_host']}:{self.s['web_port']}" if self._online() else None

    def start(self):
        for kind in devices.KINDS:
            self.devices.want(kind, self.s[kind])
        self._volumes()
        for t in (self.devices, self.sender, self.receiver, self.mixer, self.gateway, self.hotkey):
            t.start()
        threading.Thread(target=self._watch_updates, daemon=True, name='Updates').start()

    def stop(self):
        self.talk.release()
        time.sleep(0.12)                # the tail of an over, and the release itself
        for t in (self.mixer, self.sender, self.receiver, self.gateway, self.devices):
            t.stop()
        self.devices.join(3)
        self._stop_recording()
        self.s.save()

    def _heard(self, samples, pcm):
        self.player.push(samples)
        if self.recorder:
            self.recorder.heard(pcm)

    def _volumes(self):
        self.player.volume = self.s['speaker_vol'] / 100 if self.s['speaker_on'] else 0.0

    # ── what the page shows ────────────────────────────────────────────────
    def meters(self):
        return [round(v) for v in (self.player.db, self.mixer.db['mic'], self.mixer.db['program'], self.mixer.db['sent'])]

    def radio_levels(self):
        """{radio: [level 0-100, keyed]}: what it sends while keyed, else what it receives."""
        return {r['id']: [r.get('tx_level', 0) if r['keyed'] else r['level'] if r['online'] else 0, r['keyed']]
                for r in self.gateway.data.get('radios', [])}

    def state(self):
        s, g, d = self.s, self.gateway, self.gateway.data
        dev = self.devices.view()
        talking_to = d.get('talk') or []
        rec = self.recorder
        return {
            'set': s.all(),
            'gw': {'online': bool(self._online()), 'tx': self.sender.connected, 'rx': self.receiver.connected,
                   'api': g.api, 'error': self.sender.error or g.error, 'rx_error': self.receiver.error,
                   'ms': round(g.rtt_ms) if g.rtt_ms is not None else None, 'busy': g.busy},
            # Levels travel by themselves, or this would be new 20 times a second.
            'radios': [{k: v for k, v in r.items() if k not in ('level', 'tx_level')} for r in d.get('radios', [])], 'hear': d.get('hear'), 'hear_bus': d.get('hear_bus'), 'talk_to': talking_to,
            'talk': {'on_air': self.mixer.on_air, 'latched': self.talk.held('latch'), 'limited': self.talk.limited,
                     'reason': self.talk.reason, 'seconds': int(self.talk.seconds()), 'blocked': self._blocked(dev),
                     'keyed': any(r.get('keyed') for r in d.get('radios', []) if r.get('sink') in talking_to),
                     'stopped': (d.get('remote') or {}).get('stopped', '')},
            'dev': dev,
            'rec': {'on': bool(rec), 'seconds': int(time.monotonic() - rec.started) if rec else 0,
                    'error': rec.error if rec else ''},
            'update': self.update, 'autostart': self._autostart, 'windows': win.WIN,
            'effects': fx.NAMES, 'notice': self.notice,
            'stats': {'sent': self.sender.sent, 'received': self.receiver.received,
                      'reconnects': max(0, self.sender.connects - 1) + max(0, self.receiver.connects - 1),
                      'dropped': self.sender.dropped, 'gaps': self.player.gaps, 'mic_gaps': self.mixer.mic_gaps,
                      'delay_ms': len(self.player.fifo) * 1000 // devices.RATE, 'trimmed_ms': self.player.trimmed_ms},
        }

    def _blocked(self, dev):
        """Why pressing talk would do nothing, or ''."""
        if not self.s['gateway_host']:
            return 'Enter the gateway address in Settings.'
        if not self._online():
            return 'You are offline.'
        if not self.sender.connected:
            return 'Not connected to the gateway.'
        if not self.s['mic_on']:
            return 'The microphone is off.'
        mic = dev['slots']['mic']
        if mic['state'] != 'ok':
            return 'No microphone chosen.' if mic['state'] == 'off' else f"Microphone: {mic['detail'] or 'starting'}"
        return ''

    # ── what the page can ask for ──────────────────────────────────────────
    def command(self, msg):
        """Returns {'ok': bool, 'error': text}."""
        fn = getattr(self, 'do_' + str(msg.get('cmd', '')), None)
        if fn is None:
            return {'ok': False, 'error': 'Unknown command'}
        try:
            error = fn(msg)
        except (KeyError, TypeError, ValueError, OSError) as e:
            error = f'{type(e).__name__}: {e}'
        return {'ok': not error, 'error': error or ''}

    LIMITS = {'speaker_vol': (0, 100), 'program_vol': (0, 100), 'duck': (0, 100), 'effect_mix': (0, 100), 'mic_gain_db': (-20, 20),
              'talk_limit_s': (0, 3600), 'hotkey_vk': (1, 254), 'tx_port': (1, 65535), 'rx_port': (1, 65535),
              'web_port': (1, 65535)}

    def do_set(self, msg):
        new = dict(msg['values'])
        for key, value in new.items():
            if key not in config.DEFAULTS or key in devices.KINDS or key == 'window':
                return f'{key} is not a setting'
            want = config.DEFAULTS[key]
            if key in self.LIMITS:
                lo, hi = self.LIMITS[key]
                new[key] = type(want)(max(lo, min(hi, float(value))))
            elif type(value) is not type(want):
                return f'{key}: wrong kind of value'
        if 'gateway_host' in new:
            host = new['gateway_host'].strip().removeprefix('http://').split('/')[0]
            new['gateway_host'] = host.split(':')[0] if host.count(':') == 1 else host
        if 'latch' in new or 'mic_on' in new or new.get('online') is False or 'gateway_host' in new:
            self.talk.release()
        self.s.set(**new)
        self._volumes()
        if new.get('updates') or 'gateway_host' in new:
            self._update_wake.set()

    def do_device(self, msg):
        kind, name = msg['kind'], msg['name']
        if kind not in devices.KINDS or not (name is None or isinstance(name, str)):
            return 'Unknown device'
        if kind == 'mic':
            self.talk.release()
        self.s.set(**{kind: name})
        self.devices.want(kind, name)

    def do_rescan(self, _msg):
        self.talk.release()
        self.devices.rescan()

    def do_tone(self, _msg):
        self.player.play_tone()

    def do_talk(self, msg):
        what = msg['key']
        if what == 'refresh':
            return None if self.talk.refresh('window') else 'released'
        if what == 'up':
            return self.talk.release('window')
        if what == 'stop':
            return self.talk.release()
        if self.talk.held('latch'):
            return self.talk.release()
        blocked = self._blocked(self.devices.view())
        if blocked:
            return blocked
        if self.s['latch']:
            self.talk.toggle('latch')
        else:
            self.talk.press('window')

    def _route(self, **choice):
        if not self._route_lock.acquire(blocking=False):
            return 'Still changing the last one.'
        try:
            self.talk.release()         # never carry an over across to another radio
            return self.gateway.route(**choice)
        finally:
            self._route_lock.release()

    def do_hear(self, msg):
        return self._route(hear=msg['id'])

    def do_talk_to(self, msg):
        return self._route(talk=msg['sink'])

    def recordings(self):
        return self.s['record_dir'] or os.path.join(os.path.expanduser('~'), 'Music', 'Radio Gateway')

    def do_record(self, msg):
        if not msg['on']:
            return self._stop_recording()
        if not self.recorder:
            self.recorder = self.mixer.record = audio.Recorder(self.recordings())

    def _stop_recording(self):
        rec, self.recorder, self.mixer.record = self.recorder, None, None
        if rec:
            rec.close()
            self.notice = f'Recording problem: {rec.error}' if rec.error else f'Saved in {os.path.dirname(rec.paths[0])}'

    def do_open(self, msg):
        if msg['what'] == 'recordings':
            os.makedirs(self.recordings(), exist_ok=True)
            win.open_path(self.recordings())
        elif msg['what'] == 'gateway' and self.s['gateway_host']:
            win.open_path(f"http://{self.s['gateway_host']}:{self.s['web_port']}/")

    def do_autostart(self, msg):
        self._autostart = win.autostart(bool(msg['on']))

    def do_dismiss(self, _msg):
        self.notice = ''
        self.talk.reason = ''

    def do_restart(self, _msg):
        threading.Thread(target=self.on_restart, daemon=True).start()

    def do_quit(self, _msg):
        threading.Thread(target=self.on_quit, daemon=True).start()

    # ── updates ────────────────────────────────────────────────────────────
    def _watch_updates(self):
        """Installed at the next start, not now: nobody wants a restart mid-over."""
        while True:
            if not self.s['updates']:
                self.update['status'] = 'off'
            elif self.s['gateway_host']:
                try:
                    self.update['status'] = update.check(
                        update.installed_folder(), f"http://{self.s['gateway_host']}:{self.s['web_port']}", 5)[0]
                except (OSError, ValueError):
                    self.update['status'] = 'failed'
            self._update_wake.wait(300 if self.update['status'] == 'failed' else 3600)
            self._update_wake.clear()


def log_to_file():
    """A windowed program has no console. Keep the last two logs."""
    if sys.stdout is not None and not getattr(sys, 'frozen', False):
        return
    path = os.path.join(config.data_dir(), 'client.log')
    try:
        if os.path.exists(path) and os.path.getsize(path) > 500_000:
            os.replace(path, path + '.1')
    except OSError:
        pass
    sys.stdout = sys.stderr = open(path, 'a', buffering=1, encoding='utf-8')
    print(time.strftime('--- started %Y-%m-%d %H:%M:%S'), flush=True)
