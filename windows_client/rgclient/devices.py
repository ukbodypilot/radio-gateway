"""Sound devices: names, and one thread that owns every PortAudio call.

Windows offers each device through four APIs, so a PC with 27 devices lists
129. Only WASAPI's entries are used: full names, shared mode, and it converts
to 48 kHz by itself. PortAudio also reads the device list just once, when it
starts; to see a newly plugged device every stream has to stop for a moment.
That is done only when a device we want is missing and Windows' own list has
changed (signature()), or when the user asks.
"""
import queue
import sys
import threading
import time

import numpy as np

RATE = 48000
BLOCK = 960                 # 20 ms
QUIET_S = 2.0               # an open stream that stops calling back is dead
RETRY_S = (2, 4, 8, 15)
KINDS = {'speaker': 'out', 'mic': 'in', 'program': 'in'}
GENERIC = ('Microsoft Sound Mapper', 'Primary Sound')


def signature():
    """Windows' current list of sound devices, cheap enough to poll; None elsewhere."""
    if sys.platform != 'win32':
        return None
    import ctypes
    from ctypes import wintypes
    mm = ctypes.WinDLL('winmm')

    class Caps(ctypes.Structure):          # the fields WAVEINCAPSW and WAVEOUTCAPSW share
        _fields_ = [('mid', wintypes.WORD), ('pid', wintypes.WORD), ('ver', wintypes.UINT),
                    ('name', wintypes.WCHAR * 32), ('rest', ctypes.c_byte * 32)]
    names = []
    for count, get, size in ((mm.waveInGetNumDevs, mm.waveInGetDevCapsW, 80),
                             (mm.waveOutGetNumDevs, mm.waveOutGetDevCapsW, 84)):
        get.argtypes = [ctypes.c_size_t, ctypes.c_void_p, wintypes.UINT]
        for i in range(count()):
            caps = Caps()
            if get(i, ctypes.byref(caps), size) == 0:
                names.append(caps.name)
        names.append('|')
    return tuple(names)


def listing(sd):
    """{'in': [(index, name)], 'out': [...], 'default_in': index or None, ...}"""
    apis = sd.query_hostapis()
    pick = next((i for i, a in enumerate(apis) if 'WASAPI' in a['name']), None)
    if pick is None:
        pick = sd.default.hostapi if sd.default.hostapi >= 0 else 0
    out = {'in': [], 'out': []}
    for i, d in enumerate(sd.query_devices()):
        if d['hostapi'] == pick:
            if d['max_input_channels'] > 0:
                out['in'].append((i, d['name']))
            if d['max_output_channels'] > 0:
                out['out'].append((i, d['name']))
    for way, key in (('in', 'default_input_device'), ('out', 'default_output_device')):
        idx = apis[pick][key] if apis else -1
        out['default_' + way] = idx if idx >= 0 else None
    return out


def match(name, names):
    """Find a saved name in the current list, or None.

    Older settings hold names as other APIs spell them: cut at 31 characters
    (MME), or with another description in the brackets (WDM-KS). Anything
    that could mean two devices is not guessed at.
    """
    if name in names:
        return name
    if len(name) >= 31:
        hits = [n for n in names if n.startswith(name)]
        if len(hits) == 1:
            return hits[0]
    label = name.split(' (')[0]
    hits = [n for n in names if n.split(' (')[0] == label]
    return hits[0] if len(hits) == 1 else None


def resampler(rate_in, rate_out):
    """Streaming converter, or None when the rates agree."""
    if rate_in == rate_out:
        return None
    import soxr
    return soxr.ResampleStream(rate_in, rate_out, 1, dtype='float32')


class Slot:
    """One of the three devices: what is wanted, and what is open."""

    def __init__(self, kind):
        self.kind = kind
        self.way = KINDS[kind]
        self.wanted = None          # None = off, '' = Windows default, else a name
        self.state = 'off'          # off | ok | missing | error
        self.detail = ''
        self.opened = ''            # name of the device that is open
        self.stream = None
        self.last_cb = 0.0
        self.tries = 0
        self.retry_at = 0.0
        self.xruns = 0
        self.rate = 0

    def view(self):
        return {'wanted': self.wanted, 'state': self.state, 'detail': self.detail,
                'opened': self.opened, 'xruns': self.xruns, 'rate': self.rate}


class DeviceThread(threading.Thread):
    """Opens, watches and reopens the streams.

    feeds: {'mic': callable(float32 mono at 48 kHz), 'program': ...}
    pull:  callable(n) -> float32 mono at 48 kHz, for the speaker
    """

    def __init__(self, sd, feeds, pull, on_change=lambda: None):
        super().__init__(daemon=True, name='Devices')
        self.sd, self.feeds, self.pull, self.on_change = sd, feeds, pull, on_change
        self.slots = {k: Slot(k) for k in KINDS}
        self.devices = {'in': [], 'out': [], 'default_in': None, 'default_out': None}
        self._jobs = queue.Queue()
        self._signature = None
        self._running = True
        self._tone = None

    # ── called from other threads ──────────────────────────────────────────
    def want(self, kind, name):
        self._jobs.put(('want', kind, name))

    def rescan(self):
        self._jobs.put(('rescan',))

    def stop(self):
        self._running = False
        self._jobs.put(('stop',))

    def view(self):
        return {'slots': {k: s.view() for k, s in self.slots.items()},
                'in': [n for _, n in self.devices['in']], 'out': [n for _, n in self.devices['out']]}

    # ── this thread ────────────────────────────────────────────────────────
    def run(self):
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)   # WASAPI needs COM on this thread
        self._refresh(restart=False)
        while self._running:
            try:
                job = self._jobs.get(timeout=0.25)
            except queue.Empty:
                job = None
            if job and job[0] == 'want':
                self._want(*job[1:])
            elif job and job[0] == 'rescan':
                self._refresh()
            if self._running:
                self._supervise()
        for slot in self.slots.values():
            self._close(slot)

    def _want(self, kind, name):
        slot = self.slots[kind]
        if name == slot.wanted and slot.state == 'ok':
            return
        self._close(slot)
        slot.wanted, slot.tries, slot.retry_at = name, 0, 0.0
        if name is None:
            slot.state, slot.detail = 'off', ''
            self.on_change()

    def _refresh(self, restart=True):
        """Read the device list again. Every stream has to close for it."""
        if restart:
            for slot in self.slots.values():
                self._close(slot)
                slot.tries, slot.retry_at = 0, 0.0
            self.sd._terminate()
            self.sd._initialize()
        self._signature = signature()
        try:
            self.devices = listing(self.sd)
        except Exception as e:
            print(f'[devices] listing failed: {e}', flush=True)
        self.on_change()

    def _supervise(self):
        now = time.monotonic()
        for slot in self.slots.values():
            if slot.state == 'ok' and (now - slot.last_cb > QUIET_S or not slot.stream.active):
                print(f'[devices] {slot.kind}: {slot.opened!r} stopped', flush=True)
                self._close(slot)
                slot.state, slot.detail = 'error', 'The device stopped. Reconnecting.'
                slot.tries, slot.retry_at = 0, now + 0.5
                self.on_change()
        waiting = [s for s in self.slots.values() if s.wanted is not None and s.state != 'ok']
        if waiting and self._signature is not None and signature() != self._signature:
            self._refresh()
        for slot in waiting:
            if now >= slot.retry_at:
                self._open(slot)

    def _find(self, slot):
        names = dict((n, i) for i, n in reversed(self.devices[slot.way]))
        if slot.wanted == '':
            idx = self.devices['default_' + slot.way]
            name = next((n for i, n in self.devices[slot.way] if i == idx), None)
        else:
            name = match(slot.wanted, list(names))
            idx = names.get(name)
        return idx, name

    def _open(self, slot):
        before = (slot.state, slot.detail)
        idx, name = self._find(slot)
        if name is None:
            slot.state = 'missing'
            slot.detail = 'Windows has no default device.' if slot.wanted == '' else 'Not plugged in.'
        else:
            error = None
            info = self.sd.query_devices(idx)
            native = int(info['default_samplerate']) or RATE
            most = info['max_input_channels' if slot.way == 'in' else 'max_output_channels']
            # Best first; the rest are for drivers that take only their own format.
            for rate, channels in dict.fromkeys(((RATE, 1), (RATE, min(2, most)), (native, 1), (native, min(2, most)))):
                try:
                    self._start(slot, idx, rate, channels)
                    error = None
                    break
                except ImportError as e:
                    # Our own missing package (soxr, for a device that only
                    # takes its own rate), not the device: say that, rather
                    # than repeat the device's refusal of the first format.
                    error = e
                    self._close(slot)
                except Exception as e:
                    error = error or e
                    self._close(slot)
            if error is None:
                slot.state, slot.detail, slot.opened, slot.rate = 'ok', '', name, rate
                slot.tries = 0
            else:
                slot.state, slot.detail = 'error', f"Won't open: {str(error).splitlines()[0][:160]}"
        if slot.state != 'ok':
            slot.retry_at = time.monotonic() + RETRY_S[min(slot.tries, len(RETRY_S) - 1)]
            slot.tries += 1
        if (slot.state, slot.detail) != before:
            print(f'[devices] {slot.kind}: {slot.state} {name or slot.wanted!r} {slot.detail}', flush=True)
            self.on_change()

    def _start(self, slot, idx, rate, channels):
        extra = None
        if sys.platform == 'win32':
            extra = self.sd.WasapiSettings(auto_convert=True)
        args = dict(device=idx, samplerate=rate, channels=channels, dtype='float32',
                    blocksize=rate * BLOCK // RATE, latency='low', extra_settings=extra)
        conv = resampler(rate, RATE) if slot.way == 'in' else resampler(RATE, rate)
        if slot.way == 'in':
            feed = self.feeds[slot.kind]

            def callback(data, frames, _t, status):
                slot.last_cb = time.monotonic()
                slot.xruns += bool(status)
                x = data.mean(axis=1) if channels > 1 else data[:, 0].copy()
                feed(conv.resample_chunk(x) if conv else x)
            slot.stream = self.sd.InputStream(callback=callback, **args)
        else:
            spare = [np.zeros(0, np.float32)]

            def callback(out, frames, _t, status):
                slot.last_cb = time.monotonic()
                slot.xruns += bool(status)
                if conv is None:
                    x = self.pull(frames)
                else:
                    while len(spare[0]) < frames:
                        spare[0] = np.concatenate([spare[0], conv.resample_chunk(self.pull(BLOCK))])
                    x, spare[0] = spare[0][:frames], spare[0][frames:]
                out[:] = x[:, None]
            slot.stream = self.sd.OutputStream(callback=callback, **args)
        slot.last_cb = time.monotonic()
        slot.stream.start()

    def _close(self, slot):
        stream, slot.stream = slot.stream, None
        slot.opened = ''
        if slot.state == 'ok':
            slot.state = 'error'
        if stream is not None:
            try:
                stream.abort()
                stream.close()
            except Exception as e:
                print(f'[devices] closing {slot.kind}: {e}', flush=True)
