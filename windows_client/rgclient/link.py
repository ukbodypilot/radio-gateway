"""The two audio connections. Frames are [4-byte big-endian length][payload].

Sender    we dial the gateway (9602). Payloads under 256 bytes are not audio:
          two zero bytes mean 'still here', b'RGC1'+JSON carries the talk key.
Receiver  the gateway dials us (9600).
"""
import json
import select
import socket
import struct
import threading
import time
from collections import deque

import numpy as np

RETRY_S = (1, 2, 4, 8)


def keepalive(sock):
    """Notice a peer that vanished without closing, within about 15 s."""
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    if hasattr(socket, 'SIO_KEEPALIVE_VALS'):
        sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 5000, 1000))
    else:
        for opt, val in (('TCP_KEEPIDLE', 5), ('TCP_KEEPINTVL', 1), ('TCP_KEEPCNT', 10)):
            if hasattr(socket, opt):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt), val)


class Sender(threading.Thread):
    MAX_WAITING = 25        # half a second of audio; older is dropped

    def __init__(self, address):
        """address: callable returning (host, port), or None to stay offline."""
        super().__init__(daemon=True, name='Sender')
        self._address = address
        self._q = deque()
        self._cv = threading.Condition()
        self._running = True
        self.connected = False
        self.error = ''
        self.sent = self.dropped = self.connects = 0

    def audio(self, pcm):
        self._put(('audio', pcm))

    def talk(self, on):
        self._put(('talk', on))

    def _put(self, item):
        with self._cv:
            if not self.connected:
                return
            self._q.append(item)
            while sum(1 for k, _ in self._q if k == 'audio') > self.MAX_WAITING:
                i = next(i for i, (k, _) in enumerate(self._q) if k == 'audio')
                del self._q[i]          # never a talk frame: a lost release would be bad
                self.dropped += 1
            self._cv.notify()

    def stop(self):
        self._running = False

    def run(self):
        tries = 0
        while self._running:
            where = self._address()
            if not where:
                self.error, tries = '', 0
                time.sleep(0.1)
                continue
            try:
                sock = socket.create_connection(where, timeout=3)
            except OSError as e:
                self.error = str(e) or type(e).__name__
                end = time.monotonic() + RETRY_S[min(tries, len(RETRY_S) - 1)]
                tries += 1
                while self._running and time.monotonic() < end and self._address() == where:
                    time.sleep(0.1)
                continue
            tries = 0
            try:
                keepalive(sock)
                with self._cv:
                    self._q.clear()
                    self.connected = True
                    self.connects += 1
                    self.error = ''
                self._serve(sock, where)
            except OSError as e:
                self.error = str(e) or type(e).__name__
            finally:
                self.connected = False
                sock.close()

    def _serve(self, sock, where):
        last = 0.0
        while self._running and self._address() == where:
            with self._cv:
                self._cv.wait_for(lambda: self._q, 0.25)
                items = list(self._q)
                self._q.clear()
            for kind, value in items:
                self._frame(sock, value if kind == 'audio' else
                            b'RGC1' + json.dumps({'talk': value}).encode())
                last = time.monotonic()
            if time.monotonic() - last > 1.0:
                self._frame(sock, b'\0\0')
                last = time.monotonic()
            # It never sends us anything, so readable means it hung up.
            if select.select([sock], [], [], 0)[0] and not sock.recv(256):
                raise ConnectionError('The gateway closed the connection')

    def _frame(self, sock, payload):
        sock.sendall(struct.pack('>I', len(payload)) + payload)
        self.sent += len(payload) + 4


class Receiver(threading.Thread):
    MAX_FRAME = 960000

    def __init__(self, port, on_audio):
        """port: callable returning the port to listen on, or None for offline.
        on_audio(samples, pcm) gets each frame."""
        super().__init__(daemon=True, name='Receiver')
        self._port, self._on_audio = port, on_audio
        self._running = True
        self.connected = False
        self.peer = ''
        self.error = ''
        self.received = self.connects = 0

    def stop(self):
        self._running = False

    def run(self):
        while self._running:
            port = self._port()
            if port is None:
                self.error = ''
                time.sleep(0.1)
                continue
            server = socket.socket()
            try:
                if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind(('0.0.0.0', port))
                server.listen(2)
                self.error = ''
                self._serve(server, port)
            except OSError as e:
                self.error = f'Port {port} is in use. Is another copy running?' \
                    if not self.connects and not self.connected else str(e)
                time.sleep(1.0)
            finally:
                server.close()

    def _serve(self, server, port):
        conn, buf, heard = None, bytearray(), 0.0
        try:
            while self._running and self._port() == port:
                ready = select.select([s for s in (server, conn) if s], [], [], 0.25)[0]
                if server in ready:
                    new, addr = server.accept()
                    # The gateway after a power cut: its old connection still
                    # looks alive here. A stranger can't push a working one out.
                    if conn is None or addr[0] == self.peer or time.monotonic() - heard > 5:
                        if conn:
                            conn.close()
                        conn, buf, heard = new, bytearray(), time.monotonic()
                        conn.setblocking(False)
                        keepalive(conn)
                        self.peer, self.connected = addr[0], True
                        self.connects += 1
                    else:
                        new.close()
                    continue
                if conn in ready:
                    try:
                        data = conn.recv(65536)
                    except BlockingIOError:
                        continue
                    except OSError:
                        data = b''
                    if data:
                        heard = time.monotonic()
                        buf += data
                        self.received += len(data)
                        ok = self._frames(buf)
                    if not data or not ok:
                        conn.close()
                        conn, self.connected, self.peer = None, False, ''
        finally:
            if conn:
                conn.close()
            self.connected, self.peer = False, ''

    def _frames(self, buf):
        while len(buf) >= 4:
            n = struct.unpack_from('>I', buf)[0]
            if not 0 < n <= self.MAX_FRAME:
                return False
            if len(buf) < 4 + n:
                break
            pcm = bytes(buf[4:4 + (n & ~1)])
            del buf[:4 + n]
            if n >= 256:
                self._on_audio(np.frombuffer(pcm, '<i2').astype(np.float32) / 32768, pcm)
        return True
