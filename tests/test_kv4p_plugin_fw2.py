"""KV4P link plugin against a simulated firmware-2.x radio (kv4p-ht-python's tests/fake_device.py).

Skips (exit 0) where ~/kv4p-ht-python is not installed, e.g. CI.
"""
import os, sys, time
LIB = os.path.expanduser('~/kv4p-ht-python')
if not os.path.isfile(os.path.join(LIB, 'tests', 'fake_device.py')):
    print('SKIP kv4p-ht-python not installed'); sys.exit(0)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tools'), LIB, os.path.join(LIB, 'tests')]
import numpy as np
from fake_device import FakeV2
from kv4p import protocol_v2 as p2
from kv4p_link_plugin import KV4PPlugin

failed = False
def check(name, ok, detail=''):
    global failed
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail else ''))
    failed |= not ok
def wait(cond, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond(): return True
        time.sleep(0.02)
    return cond()
def peak(x, rate):
    x = np.asarray(x, float); x -= x.mean()
    return np.fft.rfftfreq(len(x), 1 / rate)[np.argmax(np.abs(np.fft.rfft(x * np.hanning(len(x)))))]

dev = FakeV2(tone_hz=1000.0)
pl = KV4PPlugin()
ok = pl.setup({'port': dev.port, 'default_freq': 146.52, 'squelch': 3, 'proc_enable_hpf': False})
st = pl.get_status()
check('setup connects over the 2.x protocol', ok and st['protocol'] == 2 and st['firmware_version'] == 18, str(st.get('protocol')))
check('tuned from config', wait(lambda: abs(dev.desired.freq_rx - 146.52) < 1e-3 and dev.desired.squelch == 3))
check('freq limits come from the HELLO (134-174)', pl._validate_freq(180.0) is not None and pl._validate_freq(146.0) is None)

out = []
t0 = time.monotonic()
for n in range(40):                      # 2 s on the bus's 50 ms tick
    pcm, _ = pl.get_audio()
    if pcm: out.append(pcm)
    time.sleep(max(0, t0 + (n + 1) * 0.05 - time.monotonic()))
rx = np.frombuffer(b''.join(out), dtype=np.int16)
check('get_audio returns the radio audio as 48 kHz chunks', len(rx) > 72000, f'{len(rx)} samples')
# Start-up: the loop drains the connect backlog (a few % sharp for a few s,
# settling is proven in test_kv4p_resampler_loop.py). The old 1.132 start
# played 2.x audio 13% sharp.
check('RX tone within 7% of 1 kHz from the first 0.5 s (no 13% sharp start on 2.x)',
      len(rx) > 24000 and abs(peak(rx[:24000], 48000) - 1000) < 70 and abs(peak(rx[-24000:], 48000) - 1000) < 70,
      f'first 0.5 s {peak(rx[:24000], 48000):.0f} Hz, last {peak(rx[-24000:], 48000):.0f} Hz' if len(rx) > 24000 else '')
check('resampler ratio near 1.0 on 2.x', 0.95 < pl._resample_ratio < 1.07, f'{pl._resample_ratio:.3f}')

r = pl.execute({'cmd': 'ptt', 'state': True})
check('PTT keys the radio', r.get('ok') and wait(lambda: dev.mode == p2.DeviceMode.TX))
t = np.arange(48000) / 48000
tone = (12000 * np.sin(2 * np.pi * 700 * t)).astype(np.int16)
for i in range(0, len(tone), 2400):
    pl.put_audio(tone[i:i + 2400].tobytes()); time.sleep(0.05)
pl.execute({'cmd': 'ptt', 'state': False})
check('PTT release unkeys', wait(lambda: dev.mode != p2.DeviceMode.TX))
tx = np.concatenate(dev.tx_pcm16)
check('put_audio reaches the radio as 700 Hz', len(tx) > 12000 and abs(peak(tx[800:], 16000) - 700) < 15,
      f'{len(tx)} samples, {peak(tx[800:], 16000):.0f} Hz')

dev.tx_pcm16.clear()
pl.execute({'cmd': 'testtone', 'frequency': 1200, 'duration': 1.0})
check('test tone keys, sends 1.2 kHz and unkeys', wait(lambda: dev.tx_pcm16, 2) and wait(lambda: dev.mode != p2.DeviceMode.TX, 4)
      and abs(peak(np.concatenate(dev.tx_pcm16)[800:], 16000) - 1200) < 20)
st = pl.get_status()['link_stats']
check('link counters exported in status', st.get('tx_frames', 0) > 100 and st.get('rx_frames', 0) > 50 and st.get('tx_dropped') == 0, str(st))

pl.teardown()
dev.close()

# The radio is missing when the endpoint starts (unplugged, or its udev
# symlink not there yet). setup() must not give up: link_endpoint treats a
# False return as "ready" and never retries, so the endpoint sat dead.
import tempfile
link = os.path.join(tempfile.mkdtemp(), 'kv4p-late')
pl = KV4PPlugin()
ok = pl.setup({'port': link, 'default_freq': 146.52, 'reconnect_interval': 0.1,
               'proc_enable_hpf': False})
check('setup with the radio missing still starts the endpoint', ok and not pl._connected)
# The real radio boots (and sends its HELLO) after open() resets it; a pty
# can't be reset, so the fake holds its HELLO until the next retry has opened.
check('first attempt failed and is counted', wait(lambda: pl.get_status()['reconnect_attempts'] >= 1, 10))
dev = FakeV2(hello_delay=4.0)
os.symlink(dev.port, link)
check('connects once the port appears', wait(lambda: pl.get_status()['reconnects'] == 1, 30), str(pl.get_status().get('reconnect_attempts')))
st = pl.get_status()
check('reconnect counted in status', st['reconnects'] == 1 and st['reconnect_attempts'] == 0, f"{st['reconnects']}/{st['reconnect_attempts']}")
check('retuned after the late connect', wait(lambda: abs(dev.desired.freq_rx - 146.52) < 1e-3))
pl.teardown()
dev.close()
print('FAILED' if failed else 'OK'); sys.exit(1 if failed else 0)
