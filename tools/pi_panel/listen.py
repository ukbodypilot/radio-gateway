"""Play gateway audio on this device: the MP3 stream, the PCM websocket, and
the gateway's monitor taps (AS1/AS2/SDR1/SDR2).

A tap works as it does in the web UI: it replaces what the PCM stream carries
with that one source. It is a gateway-wide setting, so browser PCM listeners
hear the same thing while it is on.
"""
import base64
import collections
import json
import os
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request

GATEWAY = os.environ.get('GATEWAY', 'http://127.0.0.1:8080')

# button id -> (status path, status key, control path, body builder)
TAPS = {
    'as1': ('/usrp/status', 'pcm_tap', '/usrp/control',
            lambda on: {'action': 'pcm_tap', 'on': on}),
    'as2': ('/usrp2/status', 'pcm_tap', '/usrp2/control',
            lambda on: {'action': 'pcm_tap', 'on': on}),
    'sdr1': ('/sdrstatus', 'tuner1_pcm_tap', '/sdrcmd',
             lambda on: {'cmd': 'pcm_tap', 'tuner': 1, 'on': on}),
    'sdr2': ('/sdrstatus', 'tuner2_pcm_tap', '/sdrcmd',
             lambda on: {'cmd': 'pcm_tap', 'tuner': 2, 'on': on}),
}


def fetch(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(GATEWAY + path, data=data,
                                 headers={'Content-Type': 'application/json'} if data else {})
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.load(r)


def tap_states():
    cache, out = {}, {}
    for name, (path, key, _, _) in TAPS.items():
        if path not in cache:
            cache[path] = fetch(path)
        out[name] = bool(cache[path].get(key))
    return out


def set_tap(name, on):
    _, _, path, body = TAPS[name]
    reply = fetch(path, body('1' if on else '0'))
    if reply.get('ok') is False:
        raise RuntimeError(reply.get('error', 'gateway refused the tap'))


class Player:
    """One of nothing, 'mp3' or 'pcm', kept running until told otherwise."""

    def __init__(self):
        self.mode = None
        self.flowing_at = 0.0
        self.connected = False
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def play(self, mode):
        with self._lock:
            if mode == self.mode:
                return
            self._stop.set()
            if self._thread:
                self._thread.join(timeout=6)
            self.mode, self.flowing_at, self.connected = mode, 0.0, False
            self._stop = threading.Event()
            self._thread = None
            if mode:
                run = self._mp3 if mode == 'mp3' else self._pcm
                self._thread = threading.Thread(target=self._keep, args=(run, self._stop),
                                                daemon=True)
                self._thread.start()

    def live(self):
        return bool(self.mode) and time.monotonic() - self.flowing_at < 3

    def _keep(self, run, stop):
        while not stop.is_set():
            try:
                run(stop)
            except Exception as e:  # the button shows "connecting" until it recovers
                print('audio', e, flush=True)
            self.connected = False
            stop.wait(2)

    def _mp3(self, stop):
        proc = subprocess.Popen(
            ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'error', '-fflags', 'nobuffer',
             '-rw_timeout', '10000000', GATEWAY + '/stream'],
            stdin=subprocess.DEVNULL)
        started = time.monotonic()
        try:
            while proc.poll() is None and not stop.wait(0.5):
                if time.monotonic() - started > 2:
                    self.connected, self.flowing_at = True, time.monotonic()
        finally:
            end(proc)

    def _pcm(self, stop):
        url = urllib.parse.urlparse(GATEWAY)
        sock = socket.create_connection((url.hostname, url.port or 80), timeout=5)
        proc = None
        chunks = collections.deque(maxlen=20)   # about 1 s; the oldest is dropped
        ready, done = threading.Event(), threading.Event()
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall(('GET /ws_audio HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n'
                          'Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n'
                          'Sec-WebSocket-Version: 13\r\n\r\n' % (url.netloc, key)).encode())
            head = b''
            while not head.endswith(b'\r\n\r\n'):
                head += exactly(sock, 1, stop)
                if len(head) > 4096:
                    raise OSError('bad websocket reply')
            if b' 101 ' not in head.split(b'\r\n', 1)[0]:
                raise OSError(head.split(b'\r\n', 1)[0].decode('latin1'))
            proc = subprocess.Popen(
                ['pw-cat', '--playback', '--raw', '--format', 's16', '--rate', '48000',
                 '--channels', '1', '--latency', '200ms', '-'],
                stdin=subprocess.PIPE, bufsize=0)
            fcntl_pipe(proc.stdin.fileno(), 16384)  # keep delay from piling up in the pipe

            def feed():
                while not done.is_set():
                    ready.wait(0.5)
                    ready.clear()
                    while chunks:
                        try:
                            view = memoryview(chunks.popleft())
                            while view:
                                view = view[proc.stdin.write(view):]
                        except (OSError, ValueError, IndexError):
                            return
            threading.Thread(target=feed, daemon=True).start()
            sock.settimeout(1)
            keepalive(sock)             # the stream may be silent for hours
            self.connected = True
            while not stop.is_set():
                first, second = exactly(sock, 2, stop, float('inf'))
                if proc.poll() is not None:
                    raise OSError('pw-cat exited')
                length = second & 0x7f
                if length == 126:
                    length = struct.unpack('>H', exactly(sock, 2, stop))[0]
                elif length == 127:
                    length = struct.unpack('>Q', exactly(sock, 8, stop))[0]
                if length > 1 << 20:
                    raise OSError('oversized frame')
                payload = exactly(sock, length, stop)
                opcode = first & 0x0f
                if opcode == 2:
                    chunks.append(payload)
                    ready.set()
                    self.flowing_at = time.monotonic()
                elif opcode == 9:                      # ping -> masked pong
                    mask = os.urandom(4)
                    sock.sendall(bytes([0x8a, 0x80 | len(payload)]) + mask +
                                 bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
                elif opcode == 8:
                    raise OSError('gateway closed the stream')
        except Stopped:
            pass
        finally:
            done.set()
            sock.close()
            if proc:
                end(proc)


class Stopped(Exception):
    pass


def exactly(sock, n, stop, deadline=None):
    data = b''
    deadline = deadline or time.monotonic() + 15
    while len(data) < n:
        if stop.is_set():
            raise Stopped()
        try:
            part = sock.recv(n - len(data))
        except socket.timeout:
            if time.monotonic() > deadline:
                raise OSError('no audio from the gateway')
            continue
        if not part:
            raise OSError('connection closed')
        data += part
    return data


def keepalive(sock):
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 10)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)


def fcntl_pipe(fd, size):
    import fcntl
    fcntl.fcntl(fd, 1031, size)   # F_SETPIPE_SZ


def end(proc):
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
