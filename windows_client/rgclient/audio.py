"""Mixing and playback. Audio inside the client is float32 mono at 48 kHz, +-1."""
import threading
import time
import wave
from collections import deque

import numpy as np

from . import fx
from .devices import BLOCK, RATE

PREROLL = RATE * 40 // 1000         # mic audio kept from before the key was pressed
TAIL_BLOCKS = 3                     # and sent after it is released
KNEE = 0.7


def soft_clip(x):
    """Straight up to KNEE, then rounded off: a boosted mic stays intelligible."""
    over = np.abs(x) > KNEE
    if over.any():
        a = np.abs(x[over])
        x = x.copy()
        x[over] = np.sign(x[over]) * (KNEE + (1 - KNEE) * np.tanh((a - KNEE) / (1 - KNEE)))
    return x


def level(x):
    """RMS in dBFS, -90 for silence."""
    if not len(x):
        return -90.0
    rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return max(-90.0, 20 * np.log10(rms)) if rms > 0 else -90.0


def to_pcm(x):
    return (np.clip(x, -1, 1) * 32767).astype('<i2').tobytes()


class Fifo:
    """Samples between two threads. No limit of its own: both users trim it."""

    def __init__(self):
        self._parts = deque()
        self._n = 0
        self._cv = threading.Condition()

    def __len__(self):
        return self._n

    def push(self, x):
        if len(x):
            with self._cv:
                self._parts.append(x)
                self._n += len(x)
                self._cv.notify()

    def wait(self, n, timeout):
        with self._cv:
            return self._cv.wait_for(lambda: self._n >= n, timeout)

    def pull(self, n):
        """Up to n samples."""
        out = []
        with self._cv:
            while n and self._parts:
                part = self._parts.popleft()
                if len(part) > n:
                    self._parts.appendleft(part[n:])
                    part = part[:n]
                out.append(part)
                n -= len(part)
                self._n -= len(part)
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def keep(self, n):
        """Drop the oldest samples, leaving at most n."""
        extra = self._n - n
        if extra > 0:
            self.pull(extra)


class Player:
    """Network audio to the speaker, with a cushion against jitter.

    The cushion refills after a stall, and what a stall or a fast sender
    leaves on top of it is trimmed off, so the delay never stays high.
    """
    CUSHION = RATE // 10
    WINDOW_S = 2.0

    def __init__(self, clock=time.monotonic):
        self.fifo = Fifo()
        self.volume = 1.0
        self.db = -90.0
        self.gaps = 0                   # times audio ran out and came back within a second
        self.trimmed_ms = 0
        self._gain = 1.0
        self._primed = False
        self._ran_out = None
        self._clock = clock
        self._low, self._window_end = None, 0.0
        self._tone = np.zeros(0, np.float32)

    def push(self, x):
        self.fifo.push(x)

    def play_tone(self):
        t = np.arange(RATE // 2) / RATE
        self._tone = (0.2 * np.sin(2 * np.pi * 660 * t) * np.minimum(1, np.minimum(t, t[::-1]) * 100)).astype(np.float32)

    def pull(self, n):
        """Called by the speaker."""
        now = self._clock()
        if not self._primed and (len(self.fifo) >= self.CUSHION or
                                 (len(self.fifo) and self._ran_out and now - self._ran_out > 0.3)):
            self._primed = True
            if self._ran_out and now - self._ran_out < 1.0:
                self.gaps += 1
            self._ran_out = None
            self._low, self._window_end = None, now + self.WINDOW_S
        x = np.zeros(n, np.float32)
        if self._primed:
            self._trim(now)
            got = self.fifo.pull(n)
            x[:len(got)] = got
            if len(got) < n:
                self._primed = False
                self._ran_out = now
                if len(got):
                    x[:len(got)] *= np.linspace(1, 0, len(got), dtype=np.float32)
        gain, self._gain = self._gain, self.volume
        x *= np.linspace(gain, self._gain, n, dtype=np.float32)
        self.db = level(x)
        if len(self._tone):
            tone, self._tone = self._tone[:n], self._tone[n:]
            x[:len(tone)] += tone
        return np.clip(x, -1, 1)

    def _trim(self, now):
        have = len(self.fifo)
        self._low = have if self._low is None else min(self._low, have)
        if now < self._window_end:
            return
        # Never less than this was waiting for a whole window, so it is only delay.
        extra = self._low - self.CUSHION // 2
        if extra > self.CUSHION // 2:
            old = self.fifo.pull(extra)
            fade = min(RATE // 100, len(self.fifo))
            head = self.fifo.pull(fade)
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            joined = head * ramp + old[:fade] * (1 - ramp)
            with self.fifo._cv:
                self.fifo._parts.appendleft(joined)
                self.fifo._n += len(joined)
            self.trimmed_ms += extra * 1000 // RATE
        self._low, self._window_end = None, now + self.WINDOW_S


class Mixer(threading.Thread):
    """Program feed and microphone to the gateway.

    Runs at the pace of whichever device is delivering: the program feed, else
    the mic. Either can be absent or die without silencing the other.
    """

    def __init__(self, settings, talk, sender, may_talk=lambda: True):
        super().__init__(daemon=True, name='Mixer')
        self.s, self.talk, self.sender, self.may_talk = settings, talk, sender, may_talk
        self.program, self.mic = Fifo(), Fifo()
        self._fed = {'program': -9.0, 'mic': -9.0}
        self.db = {'program': -90.0, 'mic': -90.0, 'sent': -90.0}
        self.on_air = False             # voice is going into the mix right now
        self.mic_gaps = 0
        self.record = None              # Recorder while recording
        self._fx_name, self._fx = None, None
        self._mix = settings['effect_mix'] / 100
        self._gain = {'program': 0.0, 'mic': 0.0}
        self._tail = 0
        self._mic_ready = False
        self._told = None
        self._running = True

    def feed_program(self, x):
        self._fed['program'] = time.monotonic()
        self.program.push(x)

    def feed_mic(self, x):
        self._fed['mic'] = time.monotonic()
        self.mic.push(x)

    def stop(self):
        self._running = False

    def alive(self, which):
        return time.monotonic() - self._fed[which] < 0.3

    def run(self):
        while self._running:
            try:
                master = next((w for w in ('program', 'mic') if self.alive(w)), None)
                if master is None:
                    time.sleep(0.02)
                    self.program.keep(0)
                    self.mic.keep(0)
                    self.db.update(program=-90.0, mic=-90.0, sent=-90.0)
                    self._say(False)
                    self.on_air = False
                elif getattr(self, master).wait(BLOCK, 0.1):
                    self._block(master)
            except Exception as e:
                print(f'[mixer] {type(e).__name__}: {e}', flush=True)
                time.sleep(0.1)

    def _block(self, master):
        mic_on = self.s['mic_on']       # checked here too: the any-window key doesn't pass through core
        talking = self.talk.active() and mic_on and self.alive('mic') and self.may_talk()
        if talking:
            self._tail = TAIL_BLOCKS
        elif self._tail:
            self._tail -= 1
        gate = talking or self._tail > 0

        program = self._take(self.program, BLOCK, master == 'program')
        if master == 'mic':
            voice = self.mic.pull(BLOCK)
            self.mic.keep(RATE // 5)
        elif gate:
            voice = self._take_voice()
        else:
            # Nobody talks: keep a little for the start of the next over, so
            # that its first syllable is there but nothing older is.
            voice = self.mic.pull(len(self.mic) - PREROLL) if len(self.mic) > PREROLL else np.zeros(0, np.float32)
            self._mic_ready = True
        voice = self._effect(voice)
        mic_gain = 10 ** (self.s['mic_gain_db'] / 20)
        if not mic_on or not self.alive('mic'):
            self.db['mic'] = -90.0
        elif len(voice):
            self.db['mic'] = level(soft_clip(voice * mic_gain))
        if len(voice) < BLOCK:
            voice = np.concatenate([voice, np.zeros(BLOCK - len(voice), np.float32)])
        voice = voice[:BLOCK]

        live = self.s['program_on'] and self.alive('program')
        volume = self.s['program_vol'] / 100
        duck = self.s['duck'] / 100 if gate else 1.0
        mix = (program * self._ramp('program', volume * duck if live else 0.0)
               + voice * self._ramp('mic', mic_gain if gate and (talking or self._tail > 1) else 0.0))
        self.db['program'] = level(program * volume)
        mix = soft_clip(mix)
        self.on_air = gate
        self._say(gate)
        if live or gate:
            self.db['sent'] = level(mix)
            self.sender.audio(to_pcm(mix))
        else:
            self.db['sent'] = -90.0
        if self.record:
            self.record.sent(mix)

    def _take(self, fifo, n, master):
        if not master:
            fifo.keep(0)
            return np.zeros(n, np.float32)
        fifo.keep(RATE // 5)                  # we fell behind: skip, don't lag
        return fifo.pull(n)

    def _take_voice(self):
        """Mic audio while the program feed sets the pace. The two devices'
        clocks and block edges don't line up; the pre-roll is the cushion."""
        if not self._mic_ready and len(self.mic) < PREROLL:
            return np.zeros(0, np.float32)
        self._mic_ready = True
        self.mic.keep(RATE // 5)
        voice = self.mic.pull(BLOCK)
        if len(voice) < BLOCK:
            self._mic_ready = False
            self.mic_gaps += 1
        return voice

    def _effect(self, voice):
        name = self.s['effect'] if self.s['effect_on'] else 'Raw'
        if name != self._fx_name:
            self._fx_name, self._fx = name, fx.make(name, RATE)
        if name == 'Raw' or not len(voice):
            return voice
        wet = (self._fx.process(voice * 32768) / 32768).astype(np.float32)
        before, self._mix = self._mix, self.s['effect_mix'] / 100
        mix = np.linspace(before, self._mix, len(voice), dtype=np.float32)      # no click while dragging
        return wet * mix + voice * (1 - mix)

    def _ramp(self, which, gain):
        before, self._gain[which] = self._gain[which], gain
        return gain if before == gain else np.linspace(before, gain, BLOCK, dtype=np.float32)

    def _say(self, talking):
        """Tell the gateway the state of the key: at once when it changes, and
        twice a second while it is down. The repeats come from here, not from
        the network thread, so they stop if the audio does."""
        now = time.monotonic()
        if self._told is None or self._told[0] != talking or (talking and now - self._told[1] > 0.5):
            self._told = (talking, now)
            self.sender.talk(talking)


class Recorder:
    """Two WAV files: what was heard and what was sent."""

    def __init__(self, folder):
        import os
        os.makedirs(folder, exist_ok=True)
        stamp = time.strftime('%Y-%m-%d %H.%M.%S')
        self.paths = [os.path.join(folder, f'{stamp} {end}.wav') for end in ('heard', 'sent')]
        self._lock = threading.Lock()
        self._files = []
        for path in self.paths:
            f = wave.open(path, 'wb')
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(RATE)
            self._files.append(f)
        self.started = time.monotonic()
        self.error = ''

    def _write(self, n, data):
        with self._lock:
            if self._files and not self.error:
                try:
                    self._files[n].writeframesraw(data)
                except OSError as e:
                    self.error = str(e)

    def heard(self, pcm):
        self._write(0, pcm)

    def sent(self, x):
        self._write(1, to_pcm(x))

    def close(self):
        with self._lock:
            files, self._files = self._files, []
        for f in files:
            try:
                f.close()
            except OSError as e:
                self.error = str(e)
