"""Voice effects: real-time DSP applied to the microphone.

Each effect is a small stateful processor: process(x) takes a float32 mono
chunk (int16 amplitude scale) and returns one of the same length, keeping its
state (oscillator phase, delay lines, filters) between chunks so there are no
clicks at the joins. All numpy, no per-sample loops.
"""
import numpy as np
from scipy.signal import butter, lfilter, sosfilt


def _fb_comb(buf, idx0, x, fb):
    """Feedback comb/delay, robust to any chunk length: returns the delayed
    signal and writes (x + fb*delayed) back. Processes in slices no larger than
    the buffer so a chunk longer than the delay still works. Returns new idx."""
    bl = len(buf)
    n = len(x)
    out = np.empty(n, dtype=np.float32)
    off = 0
    i = idx0
    while off < n:
        m = min(bl, n - off)
        idx = (i + np.arange(m)) % bl
        d = buf[idx]
        out[off:off + m] = d
        buf[idx] = x[off:off + m] + fb * d
        i = (i + m) % bl
        off += m
    return out, i


class _FX:
    """Base effect = passthrough (the 'Raw' slot)."""
    name = "Raw"
    def __init__(self, rate):
        """*rate* is the sample rate in Hz."""
        self.rate = rate
    def process(self, x):
        """Process one float32 mono chunk (int16 amplitude scale).

        Returns a float32 chunk of the same length. Subclasses keep their state
        (phase, delay lines, filter state) across calls so chunk boundaries
        don't click.
        """
        return x


class _Pitch(_FX):
    """Real-time pitch shift via a vectorised dual-delay-line (two taps offset
    half a window, crossfaded with complementary triangular windows). Keeps
    duration constant, so it works on a live voice. semitones >0 = up."""
    def __init__(self, rate, semitones, name):
        super().__init__(rate)
        self.name = name
        self.ratio = 2.0 ** (semitones / 12.0)
        self.win = max(384, int(0.032 * rate))
        self.hist = np.zeros(self.win, dtype=np.float32)
        self.dphase = 0.0
    def process(self, x):
        n = len(x); win = self.win
        sig = np.concatenate([self.hist, x])
        base = win + np.arange(n)
        inc = 1.0 - self.ratio
        d = self.dphase + inc * np.arange(n)
        d1 = np.mod(d, win)
        d2 = np.mod(d + win * 0.5, win)
        def gather(dd):
            p = base - dd
            i0 = np.floor(p).astype(np.int64)
            fr = (p - i0).astype(np.float32)
            i0 = np.clip(i0, 0, len(sig) - 2); i1 = i0 + 1
            return sig[i0] * (1.0 - fr) + sig[i1] * fr
        a = gather(d1); b = gather(d2)
        w1 = 1.0 - np.abs(2.0 * d1 / win - 1.0)
        w2 = 1.0 - np.abs(2.0 * d2 / win - 1.0)
        s = w1 + w2; s = np.where(s < 1e-6, 1.0, s)
        out = ((a * w1 + b * w2) / s).astype(np.float32)
        self.dphase = float(np.mod(self.dphase + inc * n, win))
        self.hist = sig[-win:].copy()
        return out


class _Ring(_FX):
    """Ring modulation — multiply by a sine carrier. Low freq = robot, higher =
    metallic/alien. Carrier phase is continuous across chunks."""
    def __init__(self, rate, freq, name):
        super().__init__(rate)
        self.name = name; self.freq = freq; self.ph = 0.0
    def process(self, x):
        n = len(x)
        t = (2.0 * np.pi * self.freq / self.rate) * (self.ph + np.arange(n))
        self.ph += n
        return (x * np.sin(t)).astype(np.float32)


class _Tremolo(_FX):
    """Amplitude modulation (volume wobble)."""
    def __init__(self, rate, freq=7.0, depth=0.85, name="Tremolo"):
        super().__init__(rate)
        self.name = name; self.freq = freq; self.depth = depth; self.ph = 0.0
    def process(self, x):
        n = len(x)
        t = (2.0 * np.pi * self.freq / self.rate) * (self.ph + np.arange(n))
        self.ph += n
        lfo = (1.0 - self.depth) + self.depth * 0.5 * (1.0 + np.sin(t))
        return (x * lfo).astype(np.float32)


class _Vibrato(_FX):
    """Pitch warble via an LFO-modulated fractional delay."""
    def __init__(self, rate, freq=5.5, depth_ms=3.0, name="Wobble"):
        super().__init__(rate)
        self.name = name; self.freq = freq
        self.depth = depth_ms * rate / 1000.0
        self.md = int(self.depth) + 4
        self.hist = np.zeros(self.md, dtype=np.float32); self.ph = 0.0
    def process(self, x):
        n = len(x); md = self.md
        sig = np.concatenate([self.hist, x]); base = md + np.arange(n)
        t = (2.0 * np.pi * self.freq / self.rate) * (self.ph + np.arange(n))
        self.ph += n
        dd = self.depth * 0.5 * (1.0 + np.sin(t))
        p = base - dd
        i0 = np.floor(p).astype(np.int64); fr = (p - i0).astype(np.float32)
        i0 = np.clip(i0, 0, len(sig) - 2); i1 = i0 + 1
        out = (sig[i0] * (1.0 - fr) + sig[i1] * fr).astype(np.float32)
        self.hist = sig[-md:].copy()
        return out


class _Echo(_FX):
    """Single feedback delay mixed with the dry voice."""
    def __init__(self, rate, delay=0.28, fb=0.45, mix=0.5, name="Echo"):
        super().__init__(rate)
        self.name = name
        self.buf = np.zeros(max(1, int(rate * delay)), dtype=np.float32)
        self.i = 0; self.fb = fb; self.mix = mix
    def process(self, x):
        d, self.i = _fb_comb(self.buf, self.i, x, self.fb)
        return (x + self.mix * d).astype(np.float32)


class _Reverb(_FX):
    """Schroeder-ish reverb from parallel feedback combs (delays chosen > a
    typical chunk so they stay click-free)."""
    def __init__(self, rate, name="Cathedral", mix=0.6):
        super().__init__(rate)
        self.name = name; self.mix = mix
        self.combs = [{"buf": np.zeros(max(1, int(rate * d)), dtype=np.float32),
                       "i": 0, "fb": fb}
                      for d, fb in ((0.0297, 0.80), (0.0371, 0.79),
                                    (0.0411, 0.78), (0.0437, 0.77))]
    def process(self, x):
        acc = np.zeros(len(x), dtype=np.float32)
        for c in self.combs:
            d, c["i"] = _fb_comb(c["buf"], c["i"], x, c["fb"])
            acc += d
        acc /= len(self.combs)
        return (x * (1.0 - self.mix) + acc * self.mix).astype(np.float32)


class _Bandpass(_FX):
    """Telephone-style band-limited voice."""
    def __init__(self, rate, lo=400.0, hi=3000.0, gain=1.3, name="Telephone"):
        super().__init__(rate)
        self.name = name; self.gain = gain
        self.sos = butter(4, [lo, hi], btype="band", fs=rate, output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))
    def process(self, x):
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return (y * self.gain).astype(np.float32)


class _Distort(_FX):
    """Overdrive + band-limit = megaphone / bullhorn."""
    def __init__(self, rate, drive=9.0, name="Megaphone"):
        super().__init__(rate)
        self.name = name; self.drive = drive
        self.sos = butter(2, [350.0, 3200.0], btype="band", fs=rate, output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))
    def process(self, x):
        y = np.tanh(self.drive * (x / 32768.0)) * (32768.0 * 0.7)
        y, self.zi = sosfilt(self.sos, y, zi=self.zi)
        return y.astype(np.float32)


class _Bitcrush(_FX):
    """Lo-fi: bit-depth reduction + sample-and-hold downsampling."""
    def __init__(self, rate, bits=5, downsample=6, name="Bitcrush"):
        super().__init__(rate)
        self.name = name; self.bits = bits; self.ds = max(1, downsample)
        self.cnt = 0; self.last = 0.0
    def process(self, x):
        n = len(x); ds = self.ds
        step = float(2 ** (16 - self.bits))
        pos = np.arange(n) + self.cnt
        grp = (pos // ds) * ds - self.cnt
        out = np.empty(n, dtype=np.float32)
        valid = grp >= 0
        gi = np.clip(grp, 0, n - 1)
        out[:] = np.where(valid, x[gi], self.last)
        self.last = float(out[-1])
        self.cnt = (self.cnt + n) % ds
        return (np.round(out / step) * step).astype(np.float32)


class _Underwater(_FX):
    """Muffled low-pass + slow wobble."""
    def __init__(self, rate, name="Underwater"):
        super().__init__(rate)
        self.name = name
        self.sos = butter(4, 700.0, btype="low", fs=rate, output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))
        self.vib = _Vibrato(rate, freq=3.0, depth_ms=4.0, name="uw")
    def process(self, x):
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return self.vib.process(y.astype(np.float32))


class _Drive(_FX):
    """Tanh overdrive (no band-limit) — distortion/growl for use in chains."""
    def __init__(self, rate, drive=5.0, mix=1.0, name="Drive"):
        super().__init__(rate); self.name = name; self.drive = drive; self.mix = mix
    def process(self, x):
        y = np.tanh(self.drive * (x / 32768.0)) * (32768.0 * 0.8)
        return (x * (1.0 - self.mix) + y * self.mix).astype(np.float32)


class _NoiseAdd(_FX):
    """Add hiss (radio static)."""
    def __init__(self, rate, level=350.0, name="Noise"):
        super().__init__(rate); self.name = name; self.level = level
    def process(self, x):
        return (x + self.level * np.random.randn(len(x)).astype(np.float32)).astype(np.float32)


class _RingSweep(_FX):
    """Ring modulation with an LFO-swept carrier — sci-fi laser warble."""
    def __init__(self, rate, lo=60.0, hi=900.0, lfo=0.4, name="Sci-Fi"):
        super().__init__(rate); self.name = name
        self.lo = lo; self.hi = hi; self.lfo = lfo; self.cph = 0.0; self.lph = 0.0
    def process(self, x):
        n = len(x)
        lt = (2.0 * np.pi * self.lfo / self.rate) * (self.lph + np.arange(n)); self.lph += n
        f = self.lo + (self.hi - self.lo) * 0.5 * (1.0 + np.sin(lt))
        ph = self.cph + np.cumsum(2.0 * np.pi * f / self.rate)
        self.cph = float(ph[-1] % (2.0 * np.pi))
        return (x * np.sin(ph)).astype(np.float32)


class _AutoWah(_FX):
    """LFO-swept band-pass — funky wah / talkbox."""
    def __init__(self, rate, lo=350.0, hi=2400.0, lfo=1.6, name="Auto-Wah"):
        super().__init__(rate); self.name = name
        self.lo = lo; self.hi = hi; self.lfo = lfo; self.lph = 0.0; self.zi = None
    def process(self, x):
        n = len(x)
        t = (2.0 * np.pi * self.lfo / self.rate) * (self.lph + n * 0.5); self.lph += n
        c = self.lo + (self.hi - self.lo) * 0.5 * (1.0 + np.sin(t))
        bw = c * 0.5
        low = max(40.0, c - bw * 0.5); high = min(self.rate * 0.49, c + bw * 0.5)
        sos = butter(2, [low, high], btype="band", fs=self.rate, output="sos")
        if self.zi is None or self.zi.shape[0] != sos.shape[0]:
            self.zi = np.zeros((sos.shape[0], 2))
        y, self.zi = sosfilt(sos, x, zi=self.zi)
        return (y * 2.2).astype(np.float32)


class _Flanger(_FX):
    """Dry + short swept delay — jet-plane whoosh."""
    def __init__(self, rate, base_ms=1.0, depth_ms=3.5, lfo=0.25, mix=0.5, name="Flanger"):
        super().__init__(rate); self.name = name
        self.base = base_ms * rate / 1000.0; self.depth = depth_ms * rate / 1000.0
        self.lfo = lfo; self.mix = mix
        self.md = int(self.base + self.depth) + 4
        self.hist = np.zeros(self.md, dtype=np.float32); self.ph = 0.0
    def process(self, x):
        n = len(x); md = self.md
        sig = np.concatenate([self.hist, x]); base = md + np.arange(n)
        t = (2.0 * np.pi * self.lfo / self.rate) * (self.ph + np.arange(n)); self.ph += n
        d = self.base + self.depth * 0.5 * (1.0 + np.sin(t))
        p = base - d
        i0 = np.floor(p).astype(np.int64); fr = (p - i0).astype(np.float32)
        i0 = np.clip(i0, 0, len(sig) - 2); i1 = i0 + 1
        delayed = sig[i0] * (1.0 - fr) + sig[i1] * fr
        self.hist = sig[-md:].copy()
        return (x * (1.0 - self.mix) + delayed * self.mix).astype(np.float32)


class _Gate(_FX):
    """Rhythmic on/off chopping (trance/stutter gate); edges smoothed to tame clicks."""
    def __init__(self, rate, freq=11.0, duty=0.5, name="Stutter"):
        super().__init__(rate); self.name = name; self.freq = freq; self.duty = duty
        self.ph = 0.0; self.zf = np.zeros(1, dtype=np.float64)
    def process(self, x):
        n = len(x)
        t = ((self.ph + np.arange(n)) * self.freq / self.rate) % 1.0; self.ph += n
        hard = (t < self.duty).astype(np.float64)
        a = 0.01
        env, self.zf = lfilter([a], [1.0, -(1.0 - a)], hard, zi=self.zf)
        return (x * env.astype(np.float32)).astype(np.float32)


class _Chain(_FX):
    """Run several effects in series (output of one feeds the next)."""
    def __init__(self, rate, name, stages):
        super().__init__(rate); self.name = name; self.stages = stages
    def process(self, x):
        for s in self.stages:
            x = s.process(x)
        return x


class _Parallel(_FX):
    """Sum several effects fed the same input — harmonies / chorus / layering."""
    def __init__(self, rate, name, branches, gains=None):
        super().__init__(rate); self.name = name; self.branches = branches
        self.gains = gains or [1.0] * len(branches)
        self.norm = 1.0 / max(1e-6, sum(self.gains))
    def process(self, x):
        acc = np.zeros(len(x), dtype=np.float32)
        for b, g in zip(self.branches, self.gains):
            acc = acc + g * b.process(x)
        return (acc * self.norm).astype(np.float32)


# (name, factory); the first is the plain voice.
EFFECTS = [
    ("Raw",        lambda r: _FX(r)),
    ("Chipmunk",   lambda r: _Pitch(r, +9, "Chipmunk")),
    ("Helium",     lambda r: _Pitch(r, +5, "Helium")),
    ("Squeaky",    lambda r: _Pitch(r, +15, "Squeaky")),
    ("Deep",       lambda r: _Pitch(r, -5, "Deep")),
    ("Monster",    lambda r: _Pitch(r, -10, "Monster")),
    ("Titan",      lambda r: _Pitch(r, -15, "Titan")),
    ("Demon",      lambda r: _Chain(r, "Demon", [_Pitch(r, -13, "d"), _Drive(r, 5.0)])),
    ("Robot",      lambda r: _Ring(r, 60.0, "Robot")),
    ("Dalek",      lambda r: _Chain(r, "Dalek", [_Ring(r, 30.0, "d"), _Drive(r, 3.5)])),
    ("Alien",      lambda r: _Ring(r, 220.0, "Alien")),
    ("Cylon",      lambda r: _Chain(r, "Cylon", [_Ring(r, 50.0, "c"), _Tremolo(r, 5.0, 0.8, "t")])),
    ("Sci-Fi",     lambda r: _RingSweep(r)),
    ("Chord",      lambda r: _Parallel(r, "Chord", [_FX(r), _Pitch(r, +7, "5"), _Pitch(r, +12, "8")], [1.0, 0.9, 0.8])),
    ("Chorus",     lambda r: _Parallel(r, "Chorus", [_FX(r), _Vibrato(r, 0.6, 6.0, "a"), _Vibrato(r, 0.9, 8.0, "b")], [1.0, 0.9, 0.9])),
    ("Ghost",      lambda r: _Chain(r, "Ghost", [_Pitch(r, +4, "g"), _Reverb(r, "gr", 0.7), _Tremolo(r, 4.0, 0.6, "t")])),
    ("Wobble",     lambda r: _Vibrato(r, 5.5, 3.0, "Wobble")),
    ("Drunk",      lambda r: _Vibrato(r, 1.1, 9.0, "Drunk")),
    ("Tremolo",    lambda r: _Tremolo(r, 7.0, 0.85, "Tremolo")),
    ("Flanger",    lambda r: _Flanger(r)),
    ("Auto-Wah",   lambda r: _AutoWah(r)),
    ("Echo",       lambda r: _Echo(r, 0.28, 0.45, 0.5, "Echo")),
    ("Cathedral",  lambda r: _Reverb(r, "Cathedral", 0.6)),
    ("Telephone",  lambda r: _Bandpass(r, 400.0, 3000.0, 1.3, "Telephone")),
    ("CB-Radio",   lambda r: _Chain(r, "CB-Radio", [_Bandpass(r, 500.0, 2600.0, 1.2, "b"), _Drive(r, 4.0), _NoiseAdd(r, 300.0)])),
    ("Megaphone",  lambda r: _Distort(r, 9.0, "Megaphone")),
    ("8-Bit",      lambda r: _Chain(r, "8-Bit", [_Bitcrush(r, 4, 8, "b"), _Ring(r, 40.0, "r")])),
    ("Bitcrush",   lambda r: _Bitcrush(r, 5, 6, "Bitcrush")),
    ("Stutter",    lambda r: _Gate(r, 11.0, 0.5, "Stutter")),
    ("Underwater", lambda r: _Underwater(r)),
]

NAMES = [name for name, _ in EFFECTS]


def make(name, rate):
    """A fresh instance of the named effect; an unknown name is the plain voice."""
    return dict(EFFECTS).get(name, _FX)(rate)
