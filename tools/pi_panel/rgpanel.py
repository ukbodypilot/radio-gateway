#!/usr/bin/env python3
"""Radio gateway status panel for a 480x320 touchscreen.

Shows the gateway's channel levels and plays its audio on this device. The only
thing it changes on the gateway is the monitor tap (AS1/AS2/SDR1/SDR2); it has
no PTT, TX or mute control.
"""
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

from listen import TAPS, Player, fetch, set_tap, tap_states

BG, PANEL, BORDER, GLASS, WELL = '#1a1d20', '#23272b', '#343a40', '#14110b', '#131517'
TEXT, DIM, MUTE = '#ece7dd', '#a8a196', '#847e74'
AMBER, OK, WARN, ERR = '#ffb23e', '#63d46f', '#ecd651', '#ff5446'
LIT = '#22352a'

# label, level id, TX sink id, link endpoint source id
CHANNELS = [
    ('TH-9800', 'aioc', 'aioc_tx', None), ('D75', 'd75', 'd75_tx', 'd75'),
    ('Pi4b', 'pi4b', 'pi4b_tx', 'pi4b'), ('IC-7100', 'ic7100', 'ic7100_tx', 'ic7100'),
    ('SDR1', 'sdr1', None, None),        ('SDR2', 'sdr2', None, None),
    ('AllStar 1', 'usrp', 'usrp_tx', None), ('AllStar 2', 'usrp2', 'usrp2_tx', None),
]
BUTTONS = [('MP3', 'mp3'), ('PCM', 'pcm'), ('AS1', 'as1'), ('AS2', 'as2'),
           ('SDR1', 'sdr1'), ('SDR2', 'sdr2')]
TAP_ROWS = {'usrp': 'as1', 'usrp2': 'as2', 'sdr1': 'sdr1', 'sdr2': 'sdr2'}
SINK = '@DEFAULT_AUDIO_SINK@'
DIM_FILE = os.path.expanduser('~/.config/rgpanel-brightness')
DIM_LEVELS = (25, 35, 50, 65, 80, 100)   # the lowest is still readable
HOLD_MS = 600
LEVELS_MS = 50     # the gateway's levels change once per 50 ms audio tick; faster shows nothing new
METER_MS = 33      # the bars are drawn more often than that, so that they fall smoothly
# The meters look and move like the web page's level strip (web_pages/shell.html); keep the two alike.
RISE_S, FALL_S = 0.021, 0.23       # time constants, from its 0.55 and 0.07 per 60 Hz frame
PEAK_HOLD_S, PEAK_FALL = 1.5, 48   # the peak mark waits, then drops this many percent a second
METER_W = 123
ZONES = ((0, 70, OK), (70, 95, WARN), (95, 100, ERR))   # receive colours along the bar
HERE = os.path.dirname(os.path.abspath(__file__))
CODE_FILES = [os.path.join(HERE, name) for name in ('rgpanel.py', 'listen.py')]
STATUS_FILE = '/tmp/rgpanel.status.json'      # read by display_link_plugin.py
RESUME_FILE = '/tmp/rgpanel.resume.json'

lock = threading.Lock()
state = {'levels': {}, 'status': {}, 'muted': {}, 'taps': {}, 'volume': None, 'system': {},
         'seen': {}}


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=4, check=True).stdout


def get_volume():
    words = run('wpctl', 'get-volume', SINK).split()
    name = 'Audio output'
    for line in run('wpctl', 'inspect', SINK).splitlines():
        if 'node.description' in line:
            name = line.split('=', 1)[1].strip().strip('"')
    return {'level': float(words[1]), 'muted': '[MUTED]' in words, 'name': name}


def get_muted():
    return {s['id']: bool(s.get('muted')) for s in fetch('/routing/status')['sources']}


def poller(interval, key, fn):
    while True:
        started = time.monotonic()
        try:
            value = fn()
            with lock:
                state[key] = value
                state['seen'][key] = time.monotonic()
        except Exception as e:  # the age check below shows the outage on screen
            print(key, e, flush=True)
            time.sleep(2)
        # the request's own time counts towards the interval, but always leave a pause
        time.sleep(max(interval / 4, interval - (time.monotonic() - started)))


def glide(shown, level, dt):
    """Bar position dt seconds after 'shown': quickly up, gently down."""
    if abs(level - shown) < 0.05:
        return level
    return level + (shown - level) * math.exp(-dt / (RISE_S if level > shown else FALL_S))


def blend(colour, back, amount):
    """'colour' at this opacity over 'back' (a canvas has no transparency)."""
    return '#' + ''.join('%02x' % round(int(colour[i:i + 2], 16) * amount + int(back[i:i + 2], 16) * (1 - amount))
                         for i in (1, 3, 5))


def power(lid, ep, status, endpoint):
    """(on, word): is this radio on? None = cannot tell. The word says why it is not."""
    if ep:
        if not endpoint.get('connected'):
            return False, 'offline'
        report = endpoint.get('endpoint_status') or {}
        if lid == 'd75':
            on = bool(status.get('d75_radio_connected'))
        elif 'radio_on' in report:
            on = report['radio_on']
        else:                                             # an AIOC (Pi4b): the gateway's best guess
            on = status.get('radio_on', {}).get(lid)
        return on, 'radio off' if on is False else ''
    if 'radio_on' in status:
        on = status['radio_on'].get(lid)
    else:                                                 # a gateway older than this panel
        on = status.get(lid + '_enabled')
    return on, 'offline' if on is False else ''


class Lane:
    """One half of a level meter: a bar and its peak mark. zones = (from %, to %, colour)."""

    def __init__(self, canvas, x, top, bottom, zones):
        self.c, self.x, self.top, self.bottom = canvas, x, top, bottom
        self.parts = [(a, b, canvas.create_rectangle(0, 0, 0, 0, fill=colour, width=0, state='hidden'))
                      for a, b, colour in zones]
        self.level = self.peak = self.peaked = 0
        self.drawn = {}

    def add_mark(self):
        """Made after the zone lines, so that it is drawn over them."""
        self.mark = self.c.create_rectangle(0, 0, 0, 0, fill=blend(TEXT, WELL, 0.85), width=0, state='hidden')

    def place(self, item, left, right):
        """Draw item between these pixels (hidden if empty), only if that is a change."""
        want = (left, right) if right > left else None
        if self.drawn.get(item) != want:
            self.drawn[item] = want
            if want:
                self.c.coords(item, self.x + left, self.top, self.x + right, self.bottom)
            self.c.itemconfig(item, state='normal' if want else 'hidden')

    def move(self, level, dt, now):
        self.level = glide(self.level, level, dt)
        if self.level >= self.peak:
            self.peak, self.peaked = self.level, now
        elif now - self.peaked > PEAK_HOLD_S:
            self.peak = max(self.level, self.peak - PEAK_FALL * dt)
        end = round(METER_W * self.level / 100)
        for a, b, item in self.parts:
            self.place(item, round(METER_W * a / 100), min(end, round(METER_W * b / 100)))
        at = min(round(METER_W * self.peak / 100), METER_W - 1)
        clear = self.peak > 2 and self.peak - self.level > 1.5    # not on the bar's own edge
        self.place(self.mark, at - 1, at + 1 if clear else at - 1)

    def clear(self):
        self.level = self.peak = 0
        for item in [p[2] for p in self.parts] + [self.mark]:
            self.place(item, 0, 0)


def read_text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ''


class SystemStats:
    """This device's temperature, CPU load, free memory and network, for the title bar. Load and
    traffic are averages since the previous call."""

    def __init__(self):
        self.cpu = self.net = None

    def __call__(self):
        stats = {}
        temp = read_text('/sys/class/thermal/thermal_zone0/temp').strip()
        if temp:
            stats['temp'] = int(temp) / 1000
        for line in read_text('/proc/meminfo').split('\n'):
            if line.startswith('MemAvailable:'):
                stats['ram'] = int(line.split()[1]) / 1024          # MB
        ticks = [int(v) for v in read_text('/proc/stat').split('\n')[0].split()[1:9]]
        if ticks:
            total, idle = sum(ticks), ticks[3] + ticks[4]
            if self.cpu and total > self.cpu[0]:
                stats['cpu'] = 100 * (1 - (idle - self.cpu[1]) / (total - self.cpu[0]))
            self.cpu = (total, idle)
        # the interface that carries the default route
        routes = [line.split() for line in read_text('/proc/net/route').split('\n')[1:] if line]
        iface = next((r[0] for r in routes if r[1] == '00000000'), None)
        stats['iface'] = iface
        for line in read_text('/proc/net/wireless').split('\n')[2:]:
            words = line.split()
            if words and words[0] == '%s:' % iface:
                stats['dbm'] = int(float(words[3]))
        for line in read_text('/proc/net/dev').split('\n')[2:]:
            name, _, counters = line.partition(':')
            if name.strip() == iface:
                words = counters.split()
                now, rx, tx = time.monotonic(), int(words[0]), int(words[8])
                if self.net and self.net[0] == iface and now > self.net[1]:
                    span = now - self.net[1]
                    stats['down'] = max(rx - self.net[2], 0) / span
                    stats['up'] = max(tx - self.net[3], 0) / span
                self.net = (iface, now, rx, tx)
        return stats


def rate(value):
    """Bytes per second, in at most four characters."""
    kb = value / 1000
    return '%dk' % round(kb) if kb < 999.5 else '%.1fM' % (kb / 1000)


def megabytes(value):
    return '%dM' % round(value) if value < 999.5 else '%.1fG' % (value / 1024)


def signal_bars(dbm):
    """Wi-Fi signal as one to four bars."""
    return 4 if dbm >= -55 else 3 if dbm >= -65 else 2 if dbm >= -75 else 1


def network_text(stats):
    """Traffic, marked LAN when there are no signal bars to show."""
    if not stats.get('iface'):
        return 'no net'
    parts = [] if 'dbm' in stats else ['LAN']
    if 'down' in stats:
        parts += ['\u2193%s' % rate(stats['down']), '\u2191%s' % rate(stats['up'])]
    return ' '.join(parts)


class DimCanvas(tk.Canvas):
    """A canvas whose colours can all be scaled down. Many small SPI displays have
    a backlight that cannot be controlled, so "brightness" darkens the picture."""

    def __init__(self, *args, **kw):
        self.level = 100
        self.colours = {}                 # item -> the colours it should have at 100%
        self.alarms = set()               # items whose red is never dimmed
        super().__init__(*args, **kw)

    def shade(self, colour):
        if len(colour) != 7 or not colour.startswith('#'):
            return colour
        return '#' + ''.join('%02x' % (int(colour[i:i + 2], 16) * self.level // 100)
                             for i in (1, 3, 5))

    def shaded(self, item, wanted):
        alarm = item in self.alarms
        return {k: v if alarm and v == ERR else self.shade(v) for k, v in wanted.items()}

    def _create(self, kind, args, kw):
        wanted = {k: kw[k] for k in ('fill', 'outline') if k in kw}
        item = super()._create(kind, args, dict(kw, **self.shaded(None, wanted)))
        self.colours[item] = wanted
        return item

    def itemconfig(self, tag, **kw):
        wanted = {k: kw[k] for k in ('fill', 'outline') if k in kw}
        if not wanted:
            return super().itemconfig(tag, **kw)
        for item in self.find_withtag(tag):
            self.colours.setdefault(item, {}).update(wanted)
            super().itemconfig(item, **dict(kw, **self.shaded(item, wanted)))

    def set_level(self, level):
        self.level = level
        self.configure(bg=self.shade(BG))
        for item, wanted in self.colours.items():
            if wanted:
                super().itemconfig(item, **self.shaded(item, wanted))


def code_stamp():
    try:
        return tuple(os.stat(path).st_mtime_ns for path in CODE_FILES)
    except OSError:
        return None


def write_json(path, data):
    try:
        with open(path + '.tmp', 'w') as f:
            json.dump(data, f)
        os.replace(path + '.tmp', path)
    except OSError as e:
        print('write', path, e, flush=True)


def load_level():
    try:
        with open(DIM_FILE) as f:
            value = int(f.read())
        return value if value in DIM_LEVELS else 100
    except (OSError, ValueError):
        return 100


class Panel:
    def __init__(self, root):
        self.root = root
        root.title('Radio gateway')
        root.configure(bg=BG)
        root.attributes('-fullscreen', True)
        for delay in (2000, 8000):   # the desktop may still be loading at login
            root.after(delay, lambda: root.attributes('-fullscreen', True))
        families = set(tkfont.families())
        self.face = next((f for f in ('Barlow Semi Condensed', 'Nunito Sans') if f in families), 'Sans')
        self.digits = next((f for f in families if f.startswith('DSEG7')), self.face)
        self.player = Player()
        self.busy = threading.Lock()
        self.my_tap = None
        self.error = ('', -99.0)
        self.notice = ('', -99.0)
        self.closing = False
        self.touched = -99.0
        root.bind_all('<ButtonPress>', lambda e: setattr(self, 'touched', time.monotonic()), add='+')
        self.c = DimCanvas(root, width=480, height=320, bg=BG, highlightthickness=0)
        self.c.pack(fill='both', expand=True)
        self.build()
        self.c.set_level(load_level())
        self.loaded = self.seen_stamp = code_stamp()
        self.resume()
        self.tick()
        self.meters()
        self.housekeeping()

    # ── reporting and self-update ────────────────────────────────

    def housekeeping(self):
        """Every few seconds: report what the panel is doing, and reload if an
        update from the gateway has replaced its code."""
        with lock:
            taps, volume = state['taps'], state['volume']
        tapped = next((name for name, on in taps.items() if on), None)
        mode = self.player.mode
        write_json(STATUS_FILE, {
            'time': time.time(),
            'listening': (tapped if mode == 'pcm' and tapped else mode) or '',
            'brightness': self.c.level,
            'output': volume['name'] if volume else '',
            'volume': round(volume['level'] * 100) if volume else None,
            'muted': bool(volume and volume['muted']),
        })
        stamp = code_stamp()
        # changed, and unchanged since the last look, so the update has finished writing
        if stamp and stamp != self.loaded and stamp == self.seen_stamp and not self.closing:
            self.reload()
        self.seen_stamp = stamp
        self.root.after(5000, self.housekeeping)

    def reload(self):
        try:
            for path in CODE_FILES:
                with open(path, 'rb') as f:
                    compile(f.read(), path, 'exec')
        except (OSError, SyntaxError, ValueError) as e:
            print('update not loaded:', e, flush=True)
            self.loaded = code_stamp()          # wait for the next change
            return
        print('code updated, reloading', flush=True)
        write_json(RESUME_FILE, {'time': time.time(), 'mode': self.player.mode, 'tap': self.my_tap})
        self.player.play(None)
        sys.stdout.flush()
        os.execv(sys.executable, ['python3'] + sys.argv)

    def resume(self):
        """Carry on playing what was playing before a reload."""
        try:
            with open(RESUME_FILE) as f:
                saved = json.load(f)
            os.remove(RESUME_FILE)
        except (OSError, ValueError):
            return
        if time.time() - saved.get('time', 0) > 30 or saved.get('mode') not in ('mp3', 'pcm'):
            return
        self.my_tap = saved.get('tap') if saved.get('tap') in TAPS else None
        self.player.play(saved['mode'])

    def font(self, px, bold=False):
        return (self.face, -px, 'bold' if bold else 'normal')

    def key(self, x, y, w, h, tag, action):
        box = self.c.create_rectangle(x, y, x + w, y + h, fill=PANEL, outline=BORDER,
                                      width=2, tags=tag)
        self.c.tag_bind(tag, '<ButtonRelease-1>', lambda e: action())
        return box

    def hold_key(self, x, y, w, h, tag, tap, hold):
        """A key that does one thing when tapped and another when held down. The
        held action happens as soon as the time is up, without waiting for release."""
        waiting = []

        def held():
            waiting.clear()
            hold()

        def down(_):
            waiting[:] = [self.root.after(HOLD_MS, held)]

        def up(_):
            if waiting:                        # released early: it was a tap
                self.root.after_cancel(waiting.pop())
                tap()
        self.c.create_rectangle(x, y, x + w, y + h, fill=PANEL, outline=BORDER, width=2, tags=tag)
        self.c.tag_bind(tag, '<ButtonPress-1>', down)
        self.c.tag_bind(tag, '<ButtonRelease-1>', up)

    def build(self):
        c = self.c
        c.create_rectangle(0, 0, 480, 34, fill=PANEL, width=0)
        # this device, on one line; show_system() places each after the one before
        self.temp = c.create_text(6, 17, anchor='w', fill=TEXT, font=self.font(15, True))
        self.load = c.create_text(0, 17, anchor='w', fill=DIM, font=self.font(15))
        self.ram = c.create_text(0, 17, anchor='w', fill=DIM, font=self.font(15))
        self.bars = [c.create_rectangle(0, 0, 0, 0, width=0, state='hidden') for _ in range(4)]
        self.network = c.create_text(0, 17, anchor='w', fill=DIM, font=self.font(13))
        self.lamps = {}
        for name, label, x in (('link', 'Link', 212), ('tx', 'TX', 259)):
            self.lamps[name] = c.create_oval(x, 12, x + 10, 22, fill=MUTE, width=0)
            c.create_text(x + 15, 17, text=label, anchor='w', fill=DIM, font=self.font(15))
        c.alarms.add(self.lamps['tx'])         # a transmit warning should not fade
        c.create_rectangle(292, 4, 384, 30, fill=GLASS, outline=BORDER)
        self.clock = c.create_text(338, 17, fill=AMBER, font=(self.digits, -15))
        c.create_rectangle(390, 3, 432, 31, fill=PANEL, outline=BORDER, tags='hide')
        c.create_rectangle(402, 20, 420, 23, fill=TEXT, width=0, tags='hide')
        c.tag_bind('hide', '<ButtonRelease-1>', lambda e: self.hide())
        c.create_rectangle(436, 0, 480, 34, fill=PANEL, outline='', tags='quit')
        c.create_text(458, 17, text='✕', fill=DIM, font=self.font(18), tags='quit')
        c.tag_bind('quit', '<ButtonRelease-1>', lambda e: self.close())

        self.rows = []
        self.covered = set()              # channels showing a word instead of a level
        self.metered = time.monotonic()
        for i, (label, *_) in enumerate(CHANNELS):
            x, y = 6 + (i % 2) * 237, 40 + (i // 2) * 42
            box = c.create_rectangle(x, y, x + 231, y + 38, fill=PANEL, outline=BORDER, width=2)
            led = c.create_oval(x + 9, y + 15, x + 18, y + 24, fill=MUTE, outline=MUTE, width=2)
            name = c.create_text(x + 26, y + 19, text=label, anchor='w', fill=TEXT,
                                 font=self.font(17, True))
            left, right = x + 100, x + 100 + METER_W
            c.create_rectangle(left - 1, y + 9, right, y + 29, fill=WELL, outline='#0b0c0d')
            lanes = (Lane(c, left, y + 10, y + 19, ZONES),               # receive on top
                     Lane(c, left, y + 20, y + 29, ((0, 100, ERR),)))    # transmit below
            for percent, colour, amount in ((70, WARN, 0.35), (95, ERR, 0.5)):
                at = left + round(METER_W * percent / 100)
                c.create_rectangle(at, y + 10, at + 1, y + 29, fill=blend(colour, WELL, amount), width=0)
            for lane in lanes:
                lane.add_mark()
            note = c.create_text(x + 143, y + 19, fill=MUTE, font=self.font(15))
            self.rows.append((box, led, name, lanes, note))

        # brightness on the outside, volume inside, the readout in the middle
        for x, step, sign in ((6, -1, '\u2212'), (424, 1, '+')):
            tag = 'dim%d' % step
            self.hold_key(x, 210, 50, 40, tag, lambda v=step: self.brightness(v),
                          lambda v=step: self.brightness(v * len(DIM_LEVELS)))
            cx, cy = x + 17, 230
            c.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, fill=TEXT, width=0, tags=tag)
            for k in range(8):
                dx, dy = math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)
                c.create_line(cx + 8 * dx, cy + 8 * dy, cx + 11 * dx, cy + 11 * dy,
                              fill=TEXT, width=2, tags=tag)
            c.create_text(x + 39, 229, text=sign, fill=TEXT, font=self.font(20, True), tags=tag)
        for text, x, step in (('\u2212', 60, '5%-'), ('+', 370, '5%+')):
            tag = 'vol' + step
            self.hold_key(x, 210, 50, 40, tag, lambda v=step: self.volume(v),
                          lambda v=step: self.volume_end(v.endswith('+')))
            c.create_text(x + 25, 229, text=text, fill=TEXT, font=self.font(26, True), tags=tag)
        c.create_rectangle(114, 210, 366, 250, fill=GLASS, outline=BORDER)
        self.output = c.create_text(240, 221, fill=DIM, font=self.font(13))
        c.create_rectangle(124, 234, 356, 243, fill=WELL, width=0)
        self.volbar = c.create_rectangle(124, 234, 124, 243, fill=AMBER, width=0)

        self.buttons = []
        for i, (label, name) in enumerate(BUTTONS):
            x, tag = 6 + i * 79, 'listen-' + name
            box = self.key(x, 256, 73, 60, tag, lambda n=name: self.press(n))
            top = c.create_text(x + 37, 276, text=label, fill=TEXT, font=self.font(18, True), tags=tag)
            sub = c.create_text(x + 37, 299, fill=DIM, font=self.font(13), tags=tag)
            self.buttons.append((name, box, top, sub))

    # ── actions ──────────────────────────────────────────────────

    def press(self, name):
        """Run one button action at a time; taps made meanwhile are ignored, so a
        bouncing resistive panel cannot undo itself."""
        if not self.busy.acquire(blocking=False):
            return

        def work():
            try:
                self.switch(name)
            except Exception as e:
                print(name, e, flush=True)
                self.error = (str(e)[:60], time.monotonic())
            finally:
                time.sleep(0.4)
                self.busy.release()
        threading.Thread(target=work, daemon=True).start()

    def switch(self, name):
        states = tap_states()
        if name not in TAPS:                          # MP3 or plain PCM
            tapped = self.player.mode == 'pcm' and any(states.values())
            stop = self.player.mode == name and not tapped
            self.drop_taps(states)
            self.player.play(None if stop else name)
        elif states[name] and self.player.mode == 'pcm':
            set_tap(name, False)
            self.my_tap = None
            self.player.play(None)
        else:
            set_tap(name, True)                       # the gateway clears any other tap
            self.my_tap = name
            self.player.play('pcm')
        states = tap_states()
        with lock:
            state['taps'] = states

    def drop_taps(self, states):
        """Turn off a tap this panel turned on, or one it is currently playing."""
        playing = self.player.mode == 'pcm'
        for name, on in states.items():
            if on and (playing or name == self.my_tap or self.player.mode is None):
                set_tap(name, False)
        self.my_tap = None

    def brightness(self, step):
        i = DIM_LEVELS.index(self.c.level) + step
        level = DIM_LEVELS[min(max(i, 0), len(DIM_LEVELS) - 1)]
        self.c.set_level(level)
        self.error = ('', -99.0)
        self.notice = ('Brightness %d%%' % level, time.monotonic())
        try:
            os.makedirs(os.path.dirname(DIM_FILE), exist_ok=True)
            with open(DIM_FILE, 'w') as f:
                f.write(str(level))
        except OSError as e:
            print('brightness', e, flush=True)

    def volume(self, step):
        self.mixer(('set-mute', SINK, '0'), ('set-volume', '-l', '1.0', SINK, step))

    def volume_end(self, loud):
        if loud:
            self.mixer(('set-mute', SINK, '0'), ('set-volume', SINK, '1.0'))
        else:
            self.mixer(('set-mute', SINK, '1'))      # the level is kept for unmuting

    def mixer(self, *commands):
        def work():
            try:
                for command in commands:
                    run('wpctl', *command)
                value = get_volume()
                with lock:
                    state['volume'] = value
            except Exception as e:
                print('volume', e, flush=True)
                self.error = (str(e)[:60], time.monotonic())
        threading.Thread(target=work, daemon=True).start()

    def restored(self, event):
        """After a taskbar tap the pointer is still on the (now covered) taskbar, so its
        tooltip pops up over the panel. Moving the pointer into the panel dismisses it.
        A restore shows up as FocusIn; Tk gets no Map event for it under labwc."""
        if event.widget is not self.root:
            return

        def nudge():
            try:
                run('wlrctl', 'pointer', 'move', '0', '150')
            except Exception as e:
                print('pointer', e, flush=True)

        def check():
            # not if the focus came from a touch on the panel itself: leave that pointer alone.
            # (Its position cannot be asked for: X reports a stale one while over the taskbar.)
            if time.monotonic() - self.touched > 1:
                threading.Thread(target=nudge, daemon=True).start()
        self.root.after(200, check)

    def close(self):
        if self.closing:
            return
        self.closing = True
        try:
            if self.my_tap or self.player.mode == 'pcm':
                self.drop_taps(tap_states())
        except Exception as e:
            print('close', e, flush=True)
        self.player.play(None)
        self.root.destroy()

    # ── drawing ──────────────────────────────────────────────────

    def show_system(self):
        c = self.c
        with lock:
            stats = state['system']
        if not stats:
            return
        temp = stats.get('temp')
        if temp is not None:
            colour = ERR if temp >= 80 else WARN if temp >= 70 else TEXT
            c.itemconfig(self.temp, text='%d\u00b0C' % round(temp), fill=colour)
        if 'cpu' in stats:
            c.itemconfig(self.load, text='%d%%' % round(stats['cpu']))
        if 'ram' in stats:
            c.itemconfig(self.ram, text=megabytes(stats['ram']),
                         fill=WARN if stats['ram'] < 100 else DIM)
        x = self.follow(self.temp, 6)
        x = self.follow(self.load, x)
        x = self.follow(self.ram, x)

        strength = signal_bars(stats['dbm']) if 'dbm' in stats else None
        for i, bar in enumerate(self.bars):
            if strength is None:                       # wired, or no network
                c.itemconfig(bar, state='hidden')
                continue
            c.coords(bar, x + i * 5, 21 - i * 3, x + i * 5 + 3, 24)
            lit = WARN if strength == 1 else TEXT
            c.itemconfig(bar, state='normal', fill=lit if i < strength else MUTE if i == 0 else BORDER)
        if strength is not None:
            x += 24
        full = network_text(stats)
        c.itemconfig(self.network, text=full, fill=DIM if stats.get('iface') else ERR)
        self.follow(self.network, x)
        if c.bbox(self.network) and c.bbox(self.network)[2] > 209:     # keep clear of the lamps
            c.itemconfig(self.network, text=full.split(' \u2191')[0])

    def follow(self, item, x):
        """Put a title bar item at x and return where the next one starts."""
        self.c.coords(item, x, 17)
        box = self.c.bbox(item)
        return box[2] + 7 if box else x

    @staticmethod
    def is_keyed(levels, lid, tx):
        return bool(tx and levels.get('_ptt', {}).get(tx)) or bool(
            lid.startswith('usrp') and levels.get(tx, 0) > 0)

    def meters(self):
        """Move the level bars. Apart from tick() so that they can move smoothly
        without redrawing everything else as often."""
        now = time.monotonic()
        dt, self.metered = now - self.metered, now
        with lock:
            levels = state['levels']
        for (_, lid, tx, _), (_, _, _, lanes, _) in zip(CHANNELS, self.rows):
            for lane, key in zip(lanes, (lid, tx)):
                if lid in self.covered:
                    lane.clear()
                else:
                    lane.move(min(max(levels.get(key, 0) or 0, 0), 100), dt, now)
        self.root.after(METER_MS, self.meters)

    def tick(self):
        c = self.c
        with lock:
            levels, status, muted, taps, volume = (
                state[k] for k in ('levels', 'status', 'muted', 'taps', 'volume'))
            seen = dict(state['seen'])
        now = time.monotonic()
        live = now - seen.get('levels', -99) < 5
        have_status = live and now - seen.get('status', -99) < 8
        if not live:
            levels, taps = {}, {}
        endpoints = {e.get('source_id'): e for e in status.get('link_endpoints', [])}
        any_tx = bool(status.get('ptt_active')) and have_status

        for (label, lid, tx, ep), (box, led, name, _, note) in zip(CHANNELS, self.rows):
            keyed = self.is_keyed(levels, lid, tx)
            any_tx = any_tx or keyed
            on, text = power(lid, ep, status, endpoints.get(ep, {})) if have_status else (False, '')
            if not live:
                text = 'no data'
            elif not text and muted.get(lid):
                text = 'muted'
            (self.covered.add if text else self.covered.discard)(lid)
            # The dot is the radio's power: green on, grey off, a green ring if it cannot be known.
            colour = ERR if keyed else MUTE if on is False else OK
            c.itemconfig(led, outline=colour, width=2, fill=PANEL if on is None and not keyed else colour)
            c.itemconfig(name, fill=MUTE if text in ('offline', 'radio off', 'no data') else TEXT)
            c.itemconfig(note, text=text, fill=WARN if text == 'muted' else MUTE)
            c.itemconfig(box, outline=AMBER if taps.get(TAP_ROWS.get(lid)) else BORDER)

        c.itemconfig(self.lamps['link'], fill=OK if live else ERR)
        c.itemconfig(self.lamps['tx'], fill=ERR if any_tx else MUTE)
        c.itemconfig(self.clock, text=time.strftime('%H:%M:%S'))
        self.show_system()

        message, when = self.error
        if now - when < 5:
            c.itemconfig(self.output, text=message, fill=ERR)
        elif not live:
            c.itemconfig(self.output, text='Cannot reach the gateway', fill=ERR)
        elif now - self.notice[1] < 2:
            c.itemconfig(self.output, text=self.notice[0], fill=AMBER)
        elif volume:
            c.itemconfig(self.output, fill=DIM, text='%s  %d%%%s' % (
                volume['name'][:28], round(volume['level'] * 100),
                '  muted' if volume['muted'] else ''))
        c.coords(self.volbar, 124, 234, 124 + 232 * min(volume['level'], 1) if volume and not volume['muted'] else 124, 243)

        mode, flowing = self.player.mode, self.player.live()
        up = self.player.connected
        idle = 'playing' if flowing else 'quiet' if up else 'wait'
        tapped = any(taps.values())
        for key, box, top, sub in self.buttons:
            if key in TAPS:
                on = bool(taps.get(key))
                playing = on and mode == 'pcm'
                text = idle if playing else 'tap on' if on else 'listen'
            else:
                on = playing = mode == key and not (key == 'pcm' and tapped)
                text = idle if on else 'listen'
            playing = playing and up
            colour = OK if playing else AMBER if on else None
            c.itemconfig(box, fill=LIT if playing else PANEL, outline=colour or BORDER)
            c.itemconfig(top, fill=colour or TEXT)
            c.itemconfig(sub, text=text, fill=colour or DIM)
        self.root.after(150, self.tick)


def main():
    for args in ((LEVELS_MS / 1000, 'levels', lambda: fetch('/routing/levels')),
                 (1.0, 'status', lambda: fetch('/status')),
                 (2.0, 'muted', get_muted),
                 (2.0, 'taps', tap_states),
                 (2.0, 'volume', get_volume),
                 (2.0, 'system', SystemStats())):
        threading.Thread(target=poller, args=args, daemon=True).start()
    root = tk.Tk()
    panel = Panel(root)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: root.after(0, panel.close))
    signal.signal(signal.SIGUSR1, lambda *_: root.after(0, panel.show))
    root.bind('<FocusIn>', panel.restored)
    root.mainloop()


if __name__ == '__main__':
    main()
