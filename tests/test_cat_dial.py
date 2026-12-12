#!/usr/bin/env python3
"""A dial press counts as answered when the radio redraws its display, not
only when the channel number changes. Run: python3 tests/test_cat_dial.py"""
import os
import socket
import sys
import tempfile
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from cat_client import RadioCATClient                                # noqa: E402

os.chdir(tempfile.mkdtemp())        # cat_client writes cat_debug.log in the cwd
failed = 0


def check(name, ok, detail=''):
    global failed
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))
    failed += not ok


def packet(body):
    cs = len(body)
    for b in body:
        cs ^= b
    return b'\xAA\xFD' + bytes([len(body)]) + body + bytes([cs]) + b'\n'


MENU = packet(b'\x01\xC0\x00ENCDEC')        # as captured 2026-12-12 14:02:41
CHANNEL = packet(b'\x02\xC0\x00 31')
BUSY = packet(b'\x1C\x80\x01')              # unsolicited: a signal opened the squelch


def press(*radio):
    """One R_DIAL_PRESS against a server that forwards *radio* after the reply."""
    ours, theirs = socket.socketpair()
    cat = RadioCATClient('x', 0)
    cat._sock, cat._channel_text = ours, {'LEFT': '1', 'RIGHT': '31'}

    def server():
        for i, line in enumerate(theirs.makefile('rb')):
            cmd = line.decode().strip()[1:].replace(' ', '[', 1)
            theirs.sendall(f'CMD{{{cmd}]}} data sent\n'.encode() + (b''.join(radio) if i == 0 else b''))
    threading.Thread(target=server, daemon=True).start()
    return cat.send_web_command('R_DIAL_PRESS'), cat._cmd_no_response


for name, radio, want in (("menu text", (MENU,), (True, 0)),
                          ("same channel number redrawn", (CHANNEL,), (True, 0)),
                          ("silence", (), (False, 1)),
                          ("only a BUSY icon", (BUSY,), (False, 1))):
    got = press(*radio)
    check(f"{name}: {'answered' if want[0] else 'no response'}", got == want, str(got))
print("\nALL PASS" if not failed else f"\n{failed} FAILED")
sys.stdout.flush()
os._exit(1 if failed else 0)
