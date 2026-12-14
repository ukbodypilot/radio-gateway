#!/usr/bin/env python3
"""Windows client, audio half: devices, mixer, talk key and network links,
with fake sound devices and real sockets."""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'windows_client'))
import numpy as np  # noqa: E402
from rgclient import audio, config, devices, fx, link, talk  # noqa: E402

FAILS = []


def check(name, ok, detail=''):
    print(("PASS " if ok else "FAIL ") + name + ('' if ok else f'   {detail}'))
    if not ok:
        FAILS.append(name)


def until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ── fake PortAudio ─────────────────────────────────────────────────────────
class FakeStream:
    def __init__(self, sd, way, **k):
        if k['device'] in sd.broken or k['samplerate'] in sd.bad_rates:
            raise OSError('Invalid sample rate [fake]\nmore')
        self.sd, self.way, self.k, self.active = sd, way, k, False
        sd.streams.append(self)

    def start(self):
        self.active = True
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        n, ch = self.k['blocksize'], self.k['channels']
        rate = self.k['samplerate'] * self.sd.speed.get(self.k['device'], 1.0)
        t, at = time.monotonic(), 0
        while self.active:
            t += n / rate
            time.sleep(max(0, t - time.monotonic()))
            if self.k['device'] in self.sd.frozen:
                continue
            if self.way == 'in':
                f, a = self.sd.sound.get(self.k['device'], (440, 0.2))
                x = a * np.sin(2 * np.pi * f * (at + np.arange(n)) / self.k['samplerate'])
                at += n
                self.k['callback'](np.repeat(x[:, None], ch, 1).astype(np.float32), n, None, None)
            else:
                out = np.zeros((n, ch), np.float32)
                self.k['callback'](out, n, None, None)
                self.sd.played.append(out[:, 0])

    def abort(self):
        self.active = False

    close = abort


class FakeSD:
    """Two APIs, the way Windows does it; index = position in self.table."""

    def __init__(self):
        self.table = [(0, 'CABLE Output (VB-Audio Virtual ', 2, 0, 44100), (1, 'CABLE Output (VB-Audio Virtual Cable)', 2, 0, 48000),
                      (1, 'Mic (USB)', 1, 0, 48000), (1, 'Speakers (USB)', 0, 2, 48000), (1, 'Headset (BT)', 0, 1, 16000)]
        self.streams, self.played = [], []
        self.broken, self.frozen, self.bad_rates, self.speed, self.sound = set(), set(), set(), {}, {}
        self.restarts = 0
        self.default = types.SimpleNamespace(hostapi=0)

    def query_hostapis(self):
        return [{'name': 'MME', 'default_input_device': 0, 'default_output_device': -1},
                {'name': 'Windows WASAPI', 'default_input_device': 2, 'default_output_device': 3}]

    def query_devices(self, i=None):
        rows = [dict(hostapi=a, name=n, max_input_channels=ci, max_output_channels=co, default_samplerate=r)
                for a, n, ci, co, r in self.table]
        return rows if i is None else rows[i]

    def InputStream(self, **k):
        return FakeStream(self, 'in', **k)

    def OutputStream(self, **k):
        return FakeStream(self, 'out', **k)

    def _terminate(self):
        assert not any(s.active for s in self.streams), 'terminate with open streams'
        self.restarts += 1

    def _initialize(self):
        pass


def settings(**v):
    s = config.Settings(tempfile.mkdtemp())
    s.set(**v)
    return s


# ── names and settings ─────────────────────────────────────────────────────
names = ['CABLE Output (VB-Audio Virtual Cable)', 'Voicemeeter Out A1 (VB-Audio Voicemeeter VAIO)',
         'Voicemeeter Out A2 (VB-Audio Voicemeeter VAIO)', 'Speakers (Realtek(R) Audio)', 'Speakers (Jabra SPEAK 510 USB)']
check('old WDM-KS name finds the device', devices.match('CABLE Output (VB-Audio Point)', names) == names[0])
check('old cut-off MME name finds the device', devices.match('Voicemeeter Out A1 (VB-Audio Vo', names) == names[1])
check('an ambiguous name is not guessed', devices.match('Speakers (Startech Audio)', names) is None)
lst = devices.listing(FakeSD())
check('only the WASAPI entries are listed', [n for _, n in lst['in']] == ['CABLE Output (VB-Audio Virtual Cable)', 'Mic (USB)'])

folder = tempfile.mkdtemp()
os.mkdir(os.path.join(folder, 'app'))
with open(os.path.join(folder, 'app', config.OLD_NAME), 'w') as f:
    json.dump({'gateway_host': '10.0.0.9', 'tx_device_name': 'CABLE Output (VB-Audio Point)',
               'rx_device_name': 'Microsoft Sound Mapper - Output', 'mic_vol': 200, 'duck_pct': 40, 'ptt_latch': True}, f)
s = config.Settings(folder)
check('old settings are imported', (s['gateway_host'], s['program'], s['speaker'], s['mic_gain_db'], s['duck'], s['latch'])
      == ('10.0.0.9', 'CABLE Output (VB-Audio Point)', '', 6.0, 40, True), s.all())
s.set(speaker_vol=35); s.save()
check('volumes survive a restart', config.Settings(folder)['speaker_vol'] == 35)
with open(s.path, 'w') as f:
    f.write('{"gateway')
s = config.Settings(folder)
check('damaged settings are reported and kept aside', s.warning and os.path.exists(s.path + '.damaged'))

# ── talk key ───────────────────────────────────────────────────────────────
now = [0.0]
k = talk.TalkKey(limit=lambda: 10, clock=lambda: now[0])
k.press('window'); now[0] = 1.0
check('held', k.active())
k.refresh('window'); now[0] = 2.0
check('repeats keep it', k.active())
now[0] = 2.3
check('a frozen window lets go', not k.active() and 'released' in k.reason)
check('a late repeat does not key again', not k.refresh('window') and not k.active())
k.press('hotkey', repeats=False); now[0] = 12.0
check('under the limit', k.active())
now[0] = 12.4
check('the limit stops it', not k.active() and k.limited)
k.press('hotkey', repeats=False)
check('still stopped until released', not k.active())
k.release('hotkey'); k.press('hotkey', repeats=False)
check('released and pressed again', k.active())
k.press('window'); k.release('window')
check('one holder letting go leaves the other', k.active())
k.release()
check('release everyone', not k.active())
k.toggle('latch'); now[0] += 5
check('latch needs no repeats', k.active())
k.toggle('latch')
check('latch off', not k.active())

# ── sound helpers ──────────────────────────────────────────────────────────
x = np.linspace(-3, 3, 1001, dtype=np.float32)
y = audio.soft_clip(x)
check('soft clip: never over 1, untouched below the knee, no jumps',
      np.abs(y).max() <= 1 and np.array_equal(y[np.abs(x) < 0.7], x[np.abs(x) < 0.7]) and np.diff(y).min() >= 0)
for name in fx.NAMES:
    e = fx.make(name, 48000)
    out = [e.process(np.ones(n, np.float32) * 5000) for n in (960, 1, 960, 337)]
    if [len(o) for o in out] != [960, 1, 960, 337] or not all(np.isfinite(o).all() for o in out):
        check(f'effect {name}', False)
check('every effect copes with any block size', True)

s = settings(effect='Ring Mod' if 'Ring Mod' in fx.NAMES else fx.NAMES[1], effect_on=True, effect_mix=100)
m = audio.Mixer(s, None, None)
v = (0.3 * np.sin(np.arange(960) / 20)).astype(np.float32)
ref = fx.make(s['effect'], 48000)
wet = [ref.process(v * 32768) / 32768 for _ in range(4)]
got = [m._effect(v)]
s.set(effect_mix=0); m._effect(v); got.append(m._effect(v))
s.set(effect_mix=50); got.append(None); ramp = m._effect(v)
half = m._effect(v)
wet.append(ref.process(v * 32768) / 32768)
check('effect mix: 100% is the effect alone', np.allclose(got[0], wet[0], atol=1e-4))
check('0% is the plain voice', np.allclose(got[1], v, atol=1e-6))
check('50% is half of each', np.allclose(half, (wet[4] + v) / 2, atol=1e-4) and not np.allclose(half, v, atol=1e-2))
check('moving it makes no jump', abs(ramp[0] - v[0]) < 1e-3)

clock = [0.0]
p = audio.Player(clock=lambda: clock[0])


def run_player(seconds, sends=lambda i: 1):
    out = []
    for i in range(int(seconds / 0.02)):
        clock[0] += 0.02
        for _ in range(sends(i)):
            p.push(np.full(960, 0.5, np.float32))
        out.append(p.pull(960))
    return np.concatenate(out)


out = run_player(3)
check('player: a cushion, then steady sound', (out[-48000:] == 0.5).all() and len(p.fifo) <= p.CUSHION)
run_player(0.4, lambda i: 0); run_player(0.02, lambda i: 60)
late = len(p.fifo) / 48
out = run_player(5)
check('player: the backlog from a stall is trimmed away', late > 900 and len(p.fifo) / 48 <= 110, (late, len(p.fifo) / 48))
check('player: trimming makes no click', np.abs(np.diff(out)).max() < 0.02)
check('player: the stall was counted', p.gaps == 1, p.gaps)

# ── whole chain: fake devices, real sockets, a gateway stand-in ────────────


class Gateway(threading.Thread):
    """Takes the client's audio; keeps (kind, value, time)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.socket(); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.frames, self.conn = [], None
        self.start()

    def run(self):
        while True:
            self.conn, _ = self.srv.accept()
            f = self.conn.makefile('rb')
            try:
                while len(h := f.read(4)) == 4:
                    d = f.read(struct.unpack('>I', h)[0])
                    kind = 'talk' if d.startswith(b'RGC1') else 'audio' if len(d) > 255 else 'idle'
                    self.frames.append((kind, json.loads(d[4:])['talk'] if kind == 'talk' else d, time.monotonic()))
            except OSError:
                pass

    def sound(self):
        pcm = b''.join(v for k, v, _ in self.frames if k == 'audio')
        return np.frombuffer(pcm, '<i2') / 32768


def tone(x, f):
    """Amplitude of frequency f in x."""
    if len(x) < 4800:
        return 0.0
    t = np.arange(len(x)) / 48000
    return 2 * abs(np.mean(x * np.exp(-2j * np.pi * f * t)))


devices.QUIET_S, devices.RETRY_S = 0.6, (0.3, 0.3)
sd = FakeSD()
sd.sound = {1: (1000, 0.4), 2: (440, 0.2)}
gw = Gateway()
s = settings(program='CABLE Output (VB-Audio Virtual Cable)', program_on=True, duck=25)
key = talk.TalkKey()
online = [True]
snd = link.Sender(lambda: ('127.0.0.1', gw.port) if online[0] else None)
mix = audio.Mixer(s, key, snd, may_talk=lambda: snd.connected)
player = audio.Player()
dev = devices.DeviceThread(sd, {'mic': mix.feed_mic, 'program': mix.feed_program}, player.pull)
for kind in ('speaker', 'mic', 'program'):
    dev.want(kind, s[kind])
for t in (snd, mix, dev):
    t.start()
check('everything opens', until(lambda: all(sl.state == 'ok' for sl in dev.slots.values()) and snd.connected),
      dev.view())
check("'' opens the Windows default", dev.slots['mic'].opened == 'Mic (USB)' and dev.slots['speaker'].opened == 'Speakers (USB)')


def capture(seconds, talking=False):
    gw.frames.clear()
    if talking:
        key.press('hotkey', repeats=False)
    time.sleep(seconds)
    key.release()
    if talking:
        time.sleep(0.2)
    return list(gw.frames), gw.sound()


_, x = capture(1.0)
check('program only: program at full, no mic', abs(tone(x, 1000) - 0.4) < 0.03 and tone(x, 440) < 0.01, (tone(x, 1000), tone(x, 440)))
frames, x = capture(1.5, talking=True)
mid = x[24000:48000]
check('talking: program ducked, mic on top', abs(tone(mid, 1000) - 0.1) < 0.02 and abs(tone(mid, 440) - 0.2) < 0.02,
      (tone(mid, 1000), tone(mid, 440)))
says = [v for k_, v, _ in frames if k_ == 'talk']
check('talk is announced, repeated and ended', says[0] is True and says[-1] is False and says.count(True) >= 3, says)
first = next(i for i, fr in enumerate(frames) if fr[0] == 'talk')
check('no voice before the talk frame', tone(np.frombuffer(b''.join(v for k_, v, _ in frames[:first] if k_ == 'audio'), '<i2') / 32768, 440) < 0.01)
check('no gaps in the mic', mix.mic_gaps == 0, mix.mic_gaps)

s.set(mic_on=False)
frames, x = capture(1.0, talking=True)              # straight to the key, as the any-window key does
check('mic off: the talk key sends no voice', tone(x, 440) < 0.01 and True not in [v for k_, v, _ in frames if k_ == 'talk'], tone(x, 440))
check('mic off: the program feed goes on, not ducked', abs(tone(x, 1000) - 0.4) < 0.03, tone(x, 1000))
check('mic off: its level is flat', mix.db['mic'] == -90.0, mix.db['mic'])
s.set(mic_on=True)
_, x = capture(1.5, talking=True)
check('mic on again: voice is back', abs(tone(x[24000:48000], 440) - 0.2) < 0.02, tone(x[24000:48000], 440))

s.set(program_on=False); time.sleep(0.3)
frames, x = capture(1.3)
check('nothing live: keepalives only', {k_ for k_, _, _ in frames} == {'idle'}, {k_ for k_, _, _ in frames})

# Faults of the old client, each reproduced there before this was written.
sd.frozen.add(1)                                    # the cable disappears
check('program feed dies: noticed', until(lambda: dev.slots['program'].state != 'ok' or dev.slots['program'].tries, 3))
_, x = capture(1.0, talking=True)
check('program feed dead: talking still works', abs(tone(x[9600:38400], 440) - 0.2) < 0.03, tone(x[9600:38400], 440))
sd.frozen.clear()
check('program feed returns by itself', until(lambda: dev.slots['program'].state == 'ok' and mix.alive('program')))

sd.broken.add(3); dev.want('speaker', None); dev.want('speaker', '')
check("speaker won't open: says so, in one line",
      until(lambda: dev.slots['speaker'].state == 'error') and dev.slots['speaker'].detail == "Won't open: Invalid sample rate [fake]",
      dev.slots['speaker'].detail)
sd.broken.clear()
check('and opens once it can', until(lambda: dev.slots['speaker'].state == 'ok'))

sig = ['before']
devices.signature = lambda: sig[0]
dev.rescan(); until(lambda: dev._signature == 'before')
dev.want('mic', 'New Mic (USB)')
check('a device that is not plugged in', until(lambda: dev.slots['mic'].state == 'missing'))
n = sd.restarts
time.sleep(0.8)
check('waiting for it does not interrupt the others', sd.restarts == n)
sd.table.append((1, 'New Mic (USB)', 1, 0, 48000)); sig[0] = 'after'
check('plugging it in is enough', until(lambda: dev.slots['mic'].state == 'ok') and sd.restarts == n + 1)
devices.signature = lambda: sig[0]

sd.bad_rates.add(48000); dev.want('speaker', None); dev.want('speaker', 'Headset (BT)')
check('a device with only its own rate', until(lambda: dev.slots['speaker'].state == 'ok') and dev.slots['speaker'].rate == 16000,
      dev.slots['speaker'].view())
for _ in range(20):
    player.push((0.3 * np.sin(2 * np.pi * 500 * np.arange(4800) / 48000)).astype(np.float32))
sd.played.clear(); time.sleep(1.2)
got = np.concatenate(sd.played)[8000:16000]
amp = 2 * abs(np.mean(got * np.exp(-2j * np.pi * 500 * np.arange(len(got)) / 16000)))
check('and it plays at the right pitch', abs(amp - 0.3) < 0.04, amp)
sd.bad_rates.clear()

sd.speed[5] = 1.02                                  # mic clock 2% fast
dev.want('mic', None); dev.want('mic', 'New Mic (USB)'); until(lambda: dev.slots['mic'].state == 'ok')
sd.sound[5] = (440, 0.2); capture(3, talking=True)
check('mic and program clocks may differ', mix.mic_gaps <= 1 and len(mix.mic) < 12000, (mix.mic_gaps, len(mix.mic)))

gw.conn.shutdown(socket.SHUT_RDWR)
check('gateway restart: reconnects', until(lambda: snd.connects == 2 and snd.connected, 4))
online[0] = False
check('offline: disconnects', until(lambda: not snd.connected))
key.press('hotkey', repeats=False); time.sleep(0.3)
check('offline: talking is not "on air"', not mix.on_air)
key.release()
mix.stop(); dev.stop(); snd.stop()
dev.join(3)
check('stop closes every stream', not any(st.active for st in sd.streams))

# ── receiver ───────────────────────────────────────────────────────────────
heard = []
so = socket.socket(); so.bind(('127.0.0.1', 0)); PORT = so.getsockname()[1]
port = [PORT]
so.listen(1)
rx = link.Receiver(lambda: port[0], lambda x, pcm: heard.append(len(x)))
rx.start()
check('port in use: says so', until(lambda: 'in use' in rx.error))
so.close()
check('and recovers', until(lambda: not rx.error, 3))
FR = struct.pack('>I', 4800) + b'\1\1' * 2400


def dial():
    c = socket.create_connection(('127.0.0.1', PORT)); time.sleep(0.2)
    return c


a = dial(); a.sendall(FR); a.sendall(FR[:2]); time.sleep(0.6); a.sendall(FR[2:]); time.sleep(0.2)
check('a stall inside a frame header is harmless', heard == [2400, 2400] and rx.connected, heard)
a.sendall(FR[:100]); b = dial(); heard.clear()
for _ in range(5):
    b.sendall(FR)
check('gateway back after vanishing: the new connection is heard at once', until(lambda: len(heard) == 5, 1), heard)
b.sendall(FR[:100]); t0 = time.monotonic(); port[0] = None
check('going offline mid-frame is immediate', until(lambda: not rx.connected, 2))
port[0] = PORT; time.sleep(0.4)
c = dial(); c.sendall(b'\xff' * 8)
check('garbage ends the connection', until(lambda: not rx.connected, 2))
rx.stop()

# ── recorder ───────────────────────────────────────────────────────────────
import wave  # noqa: E402
r = audio.Recorder(tempfile.mkdtemp()); r.heard(b'\1\0' * 480); r.sent(np.zeros(960, np.float32)); r.close(); r.sent(np.zeros(9))
check('recording writes two valid files', [wave.open(p_).getnframes() for p_ in r.paths] == [480, 960])

print("FAILED: %s" % FAILS if FAILS else "ALL PASS")
sys.stdout.flush()
os._exit(1 if FAILS else 0)          # daemon threads are still around
