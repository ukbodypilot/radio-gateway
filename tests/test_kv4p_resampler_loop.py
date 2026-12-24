"""KV4P receive audio keeps its pitch and rate, however often it is polled.

Drives get_audio() on a fake clock while the radio delivers audio at its own
rate (exact, or 13% fast as 1.x firmware's start value assumes). link_endpoint
polls every ~10 ms; a bus tick would call every 50 ms. Both must work: polling
used to pin the ratio at 0.95 (5% flat, 21 chunks/s) and only the 50 ms case
was tested.
"""
import contextlib, io, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tools')]
import numpy as np
from kv4p_link_plugin import KV4PPlugin

failed = False
def check(name, ok, detail=''):
    global failed
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail else ''))
    failed |= not ok

BLOCK = 747                                    # one 2.x ADPCM frame at 48 kHz

class Rig:
    def __init__(self, clock=1.0, start=1.0, poll=0.0085):
        self.pl = pl = KV4PPlugin()
        pl._cfg_dict = {}
        pl._buf_max = pl._chunk_bytes * 6
        pl.server_connected = True
        pl._resample_ratio = start
        self.t = 100.0
        pl._clock = lambda: self.t
        self.rate, self.poll, self.due, self.n = 48000 * clock, poll, 0.0, 0
        self.out, self.ratios = [], []         # (time, pcm), ratio

    def run(self, secs, radio='on', loop=True):
        """radio: 'on', 'lost' (audio never comes) or 'late' (held back)."""
        end = self.t + secs
        while self.t < end - 1e-9:
            self.t += self.poll
            self.due += self.rate * self.poll
            if radio == 'lost':
                self.due = min(self.due, BLOCK - 1)
            while radio == 'on' and self.due >= BLOCK:
                x = np.arange(self.n, self.n + BLOCK)
                self.pl._on_rx_pcm((8000 * np.sin(2 * np.pi * 1000 * x / self.rate))
                                   .astype(np.int16).tobytes())
                self.n += BLOCK; self.due -= BLOCK
            if loop:
                pcm, _ = self.pl.get_audio()
                if pcm:
                    self.out.append((self.t, pcm))
                self.ratios.append(self.pl._resample_ratio)

    def since(self, t):
        return [p for when, p in self.out if when > t]

def pitch(chunks):
    x = np.frombuffer(b''.join(chunks), np.int16).astype(float)
    return np.abs(np.fft.rfft(x * np.hanning(len(x)))).argmax() * 48000 / len(x)

for poll in (0.0085, 0.05):
    for clock, start in ((1.0, 1.0), (1.0005, 1.0), (1.132, 1.132), (1.0, 1.132)):
        r = Rig(clock, start, poll)
        r.run(20)
        mark = r.t
        r.run(20)
        what = f'poll {poll * 1000:.4g} ms, radio x{clock}, start {start}'
        tail = np.array(r.ratios[len(r.ratios) // 2:])
        got = r.since(mark)
        check(f'{what}: 20 chunks a second', abs(len(got) / 20 - 20) < 0.11, f'{len(got) / 20:.2f}')
        check(f'{what}: 1 kHz stays 1 kHz', abs(pitch(got) - 1000) < 5, f'{pitch(got):.1f} Hz')
        check(f'{what}: ratio steady at the radio clock',
              abs(tail.mean() - clock) < 0.01 and np.ptp(tail) / 2 < 0.01,
              f'{tail.mean():.4f} +/-{np.ptp(tail) / 2:.4f}')

# Gaps: the gateway must get as many chunks as time passed, or its cushion
# stays short for good. Each gap is logged once, with late told from lost.
def gap(radio, secs, loop=True):
    r = Rig(); r.run(10)
    t0 = r.t
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        r.run(secs, radio, loop); r.run(5)
    return r, len(r.since(t0)), (secs + 5) * 20, log.getvalue().strip()

r, got, want, log = gap('lost', 0.8)
check('0.8 s lost: rate made up with silence', abs(got - want) <= 1, f'{got} of {want:.0f}')
check('0.8 s lost: logged once as lost', log.count('no radio audio') == 1
      and r.pl.get_status()['rx_health']['rx_pauses'] == 1
      and 700 <= int(log.split('about ')[1].split()[0]) <= 900, log)
r, got, want, log = gap('late', 0.8)
check('0.8 s late: rate kept', abs(got - want) <= 1, f'{got} of {want:.0f}')
check('0.8 s late: logged once as not lost', log.count('no radio audio') == 1
      and int(log.split('about ')[1].split()[0]) < 60, log)
r, got, want, log = gap('on', 0.8, loop=False)
check('loop stalled 0.8 s: owed chunks are sent', abs(got - want) <= 1, f'{got} of {want:.0f}')
check('loop stalled 0.8 s: logged as a stall, not a radio pause',
      log.count('loop stalled') == 1 and 'no radio audio' not in log, log)

r = Rig(); r.run(10); t0 = r.t
with contextlib.redirect_stdout(io.StringIO()):
    r.run(10, 'lost')
    filled = len(r.since(t0))
    r.run(5)
check('radio gone: silence stops after about 2 s', 36 <= filled <= 45, str(filled))
t0 = r.t; r.run(5)
check('radio back: 20 chunks a second again', abs(len(r.since(t0)) - 100) <= 1, str(len(r.since(t0))))

r = Rig(); r.run(5); log = io.StringIO()
with contextlib.redirect_stdout(log):
    r.pl._transmitting = True; r.run(0.1); r.run(3, 'lost')
    r.pl._transmitting = False; r.run(3)
check('transmitting is not logged as a pause', 'no radio audio' not in log.getvalue(), log.getvalue())

print('FAILED' if failed else 'OK'); sys.exit(1 if failed else 0)
