#!/usr/bin/env python3
"""Windows client: a device that takes only its own rate needs soxr.

test_windows_client_audio's "a device with only its own rate" failed on
every machine but CI from before the December dead-code sweep. Not a code
fault: the fallback to the device's own rate resamples with soxr, which CI
installs but the off-box package list in CLAUDE.md left out. The client
then showed the device's refusal of the FIRST format ("Invalid sample
rate") and hid the real reason, the ImportError. Now a missing package is
what the device line says.
"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'windows_client'))
from rgclient import devices  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class Stream:
    active = True

    def __init__(self, **k):
        if k['samplerate'] != 16000:
            raise OSError('Invalid sample rate [fake]')

    def start(self):
        pass

    def abort(self):
        pass

    close = abort


class SD:
    def query_hostapis(self):
        return [{'name': 'Windows WASAPI', 'default_input_device': -1, 'default_output_device': 0}]

    def query_devices(self, i=None):
        rows = [dict(hostapi=0, name='Headset (BT)', max_input_channels=0,
                     max_output_channels=1, default_samplerate=16000)]
        return rows if i is None else rows[i]

    def OutputStream(self, **k):
        return Stream(**k)


def open_headset():
    dev = devices.DeviceThread(SD(), feeds={}, pull=lambda n: None)
    dev._refresh(restart=False)
    slot = dev.slots['speaker']
    slot.wanted = 'Headset (BT)'
    dev._open(slot)
    return slot


real = devices.resampler
devices.resampler = lambda a, b: (_ for _ in ()).throw(ImportError("No module named 'soxr'"))
slot = open_headset()
check("missing soxr is what the device line says", slot.state == 'error' and 'soxr' in slot.detail, slot.view())
devices.resampler = lambda a, b: types.SimpleNamespace(resample_chunk=lambda x: x)
slot = open_headset()
check("with a resampler it opens at its own rate", slot.state == 'ok' and slot.rate == 16000, slot.view())
devices.resampler = real
claude_md = open(os.path.join(ROOT, 'CLAUDE.md'), encoding='utf-8').read()
check("CLAUDE.md lists soxr with the off-box test packages", 'soxr' in claude_md)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
