#!/usr/bin/env python3
"""Broadcastify recovery end to end: real _connect, real ffmpeg, fake Icecast.

The single-owner rebuild (2026-12-28) has to keep what the old recovery did
on the wire: reconnect after the server drops us, wait STREAM_MOUNT_WAIT
after a "403 Mountpoint in use", confirm bytes move, and leave one live
connection. This runs the real StreamOutputSource against a local server
that drops the first connection and refuses the next one with 403.
"""

import os
import shutil
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from _cfg import stub_config  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


if not shutil.which('ffmpeg'):
    print("SKIP: no ffmpeg")
    sys.exit(0)


class FakeIcecast:
    """Conn 1: accept, take ~8 KB of MP3, drop. Conn 2: 403 mount in use.
    Conn 3+: accept and keep reading."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.conns = []          # [(kind, bytes_received, accepted_at)]
        self.live = 0
        self.max_live = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        n = 0
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            n += 1
            threading.Thread(target=self._serve, args=(c, n), daemon=True).start()

    def _serve(self, c, n):
        req = b''
        while b'\r\n\r\n' not in req:
            d = c.recv(1024)
            if not d:
                return
            req += d
        if n == 2:
            c.sendall(b'HTTP/1.0 403 Mountpoint in use\r\n\r\n')
            c.close()
            with self.lock:
                self.conns.append(('403', 0, time.monotonic()))
            return
        c.sendall(b'HTTP/1.0 200 OK\r\n\r\n')
        with self.lock:
            self.live += 1
            self.max_live = max(self.max_live, self.live)
            idx = len(self.conns)
            self.conns.append(('ok', 0, time.monotonic()))
        got = 0
        try:
            while True:
                d = c.recv(4096)
                if not d:
                    break
                got += len(d)
                with self.lock:
                    self.conns[idx] = ('ok', got, self.conns[idx][2])
                if n == 1 and got > 8000:
                    break        # drop the first connection
        except OSError:
            pass
        finally:
            with self.lock:
                self.live -= 1
            c.close()


srv = FakeIcecast()
cfg = stub_config(ENABLE_STREAM_OUTPUT=True, STREAM_SERVER='127.0.0.1', STREAM_PORT=srv.port,
                  STREAM_MOUNT='/test', STREAM_PASSWORD='pw', STREAM_BITRATE=16,
                  STREAM_SAMPLE_RATE=22050, STREAM_DUAL_CHANNEL=False, STREAM_MOUNT_WAIT=1.0,
                  STREAM_CONNECT_CONFIRM=5.0)
from sources.stream_output import StreamOutputSource  # noqa: E402

StreamOutputSource.SUPERVISOR_INTERVAL = 1.0
so = StreamOutputSource(cfg, gateway=None)
so._reconnect_backoff = 0.3
check("first connect is up", so.connected and so.state == 'streaming', so.state)

# Silence keeps flowing from the keepalive; wait for drop -> 403 -> recover.
deadline = time.monotonic() + 25
while time.monotonic() < deadline:
    with srv.lock:
        kinds = [k for k, _, _ in srv.conns]
        third = len(srv.conns) >= 3 and srv.conns[2][1] > 4000
    if third and so.connected and so.state == 'streaming':
        break
    time.sleep(0.2)
with srv.lock:
    conns = list(srv.conns)
check("dropped, refused with 403, then back", [k for k, _, _ in conns][:3] == ['ok', '403', 'ok'], conns)
check("MP3 flows on the new connection", len(conns) >= 3 and conns[2][1] > 4000, conns)
if len(conns) >= 3:
    gap = conns[2][2] - conns[1][2]
    check("waited STREAM_MOUNT_WAIT after the 403 (not the short backoff)", gap >= 0.9, f"{gap:.2f}s")
check("never two live source connections at once", srv.max_live == 1, srv.max_live)
check("two reconnect attempts counted (the 403 and the good one)", so._reconnect_count == 2,
      so._reconnect_count)
check("stream is up and flowing", so.connected and so.data_flowing and so.state == 'streaming', so.state)
check("one owner thread",
      sum(1 for t in threading.enumerate() if t.name == 'Broadcastify-owner' and t.is_alive()) == 1)

t0 = time.monotonic()
so.reconnect(timeout=15)
check("reconnect() returns with the stream up", so.connected, so._last_error)
check("reconnect() took a few seconds, not the timeout", time.monotonic() - t0 < 12,
      f"{time.monotonic() - t0:.1f}s")

so.cleanup()
time.sleep(1.5)
check("cleanup() stops the owner", not so._supervisor_thread.is_alive())
check("no reconnect after cleanup", not so.connected and so.state == 'shutdown', so.state)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
