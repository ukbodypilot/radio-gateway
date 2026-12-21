#!/usr/bin/env python3
"""The D75 link uses the Bluetooth adapter it is told to, and behaves as before when told nothing."""
import os
import struct
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools'))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import remote_bt_proxy as bt

fails = 0


def check(name, ok):
    global fails
    print(('PASS' if ok else 'FAIL'), name)
    fails += not ok


HCI = """hci1:\tType: Primary  Bus: USB
\tBD Address: 00:E0:4C:23:99:87  ACL MTU: 1021:6  SCO MTU: 255:12
\tUP RUNNING
hci0:\tType: Primary  Bus: UART
\tBD Address: 98:FE:54:92:56:4F  ACL MTU: 1021:8  SCO MTU: 64:1
"""
calls, binds = [], []


def fake_run(cmd, **_k):
    calls.append(cmd)
    out = HCI if cmd == ['hciconfig'] else 'b true\n' if cmd[0] == 'busctl' else 'Paired: yes'
    return types.SimpleNamespace(stdout=out, returncode=0)


class Sock:
    def __init__(self, *_a): pass
    def bind(self, a): binds.append(a)
    def connect(self, a): binds.append(('connect', a))
    def fileno(self): return 7
    def close(self): pass
    def __getattr__(self, _n): return lambda *a, **k: None


class Libc:
    def bind(self, _fd, sa, _n): binds.append(('sco-bind', sa)); return 0


bt.subprocess = types.SimpleNamespace(run=fake_run)
bt.socket = types.SimpleNamespace(socket=Sock, AF_BLUETOOTH=31, SOCK_STREAM=1, SOCK_SEQPACKET=5)
bt.ctypes = types.SimpleNamespace(CDLL=lambda *a, **k: Libc(), c_uint32=lambda n: n, get_errno=lambda: 0)
bt.time = types.SimpleNamespace(sleep=lambda _s: None, time=lambda: 0)
bt._sco_connect = lambda s, m: binds.append(('sco-connect', m))
D75 = '90:CE:B8:D6:55:0A'


def audio():
    calls.clear(); binds.clear()
    a = bt.AudioManager(D75)
    a._read_loop = a._start_tx_thread = lambda: None
    return a.connect(send_ckpd=False)


check('no adapter: connects', audio())
check('no adapter: nothing bound', binds == [('connect', (D75, 1)), ('sco-connect', D75)])
check('no adapter: hcitool as before', calls == [['sudo', '-n', 'hcitool', 'cmd', '0x3f', '0x1c', '0x01',
                                                 '0x02', '0x00', '0x00', '0x00']])
check('no adapter: pairing asks bluetoothctl', bt.ensure_paired(D75) and calls[-1][0] == 'bluetoothctl')

bt.set_adapter('00:e0:4c:23:99:87')
check('adapter found by address, not order', bt._adapter_hci() == 'hci1')
check('adapter: connects', audio())
check('adapter: rfcomm bound before connect', binds[:2] == [('00:E0:4C:23:99:87', 0), ('connect', (D75, 1))])
check('adapter: sco bound before connect', binds[2:] == [
    ('sco-bind', struct.pack('=H6s', 31, bytes.fromhex('879923 4ce000'))), ('sco-connect', D75)])
check('adapter: hcitool only touches that one', ['sudo', '-n', 'hcitool', '-i', 'hci1', 'cmd'] == calls[-1][:6])
check('adapter: pairing checked on that one', bt.ensure_paired(D75) and '/org/bluez/hci1/dev_90_CE_B8_D6_55_0A' in calls[-1])

bt.set_adapter('AA:BB:CC:DD:EE:FF')
check('missing adapter: not paired, no crash', bt.ensure_paired(D75) is False)
sys.exit(1 if fails else 0)
