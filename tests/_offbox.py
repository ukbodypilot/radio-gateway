"""Seal a test process off from the hardware and the live services.

The boot smoke test and the plugin setup test run the real start-up code.
On the gateway box itself the real hidapi, PyAudio, pyserial, Bluetooth and
KV4P driver are installed, and the live gateway holds its ports, so
without this a test could open the AIOC, key a radio, take the D75's
Bluetooth link or a KV4P's serial port, bind an AllStar port or rewrite a
settings file under ~/.config. seal() makes all of that impossible,
whatever host it runs on:

- hid, pyaudio, serial, kv4p, pymumble, opuslib, SoapySDR and RPi.GPIO are
  replaced by stubs that refuse to open anything, even if the real ones are
  installed;
- HOME points at a fresh temp folder, so ~/.config and friends are scratch;
- subprocess and os.system refuse to start programs;
- opening anything under /dev (but /dev/null) and Bluetooth sockets fail;
- with rebind_ports=True, binding a fixed port binds a free one instead.

Call it first, before importing gateway code.
"""
import builtins
import os
import socket
import subprocess
import sys
import tempfile
import types


class _Refuse:
    def __init__(self, *a, **k):
        raise OSError('test is sealed off the hardware')


def _stub(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    m.__path__ = []
    m.__offbox__ = True

    def __getattr__(n):
        if n.startswith('__'):
            raise AttributeError(n)
        return _Refuse
    m.__getattr__ = __getattr__
    return m


def _no_program(*a, **k):
    raise FileNotFoundError('test is sealed: no external programs')


def seal(rebind_ports=False):
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import _hwstubs
    # Stubs for hid / pyaudio / pymumble / opuslib, forced even where the
    # real library imports.
    for name, make in _hwstubs._LIBS:
        sys.modules.update(make())
    sys.modules['serial'] = _stub('serial', Serial=_Refuse, SerialException=OSError,
                                  SerialTimeoutException=OSError)
    sys.modules['serial.tools'] = _stub('serial.tools')
    sys.modules['serial.tools.list_ports'] = _stub('serial.tools.list_ports', comports=lambda *a, **k: [])
    for name in ('kv4p', 'kv4p.audio', 'kv4p.protocol', 'kv4p.radio', 'SoapySDR',
                 'RPi', 'RPi.GPIO', 'gpiod'):
        sys.modules[name] = _stub(name)

    os.environ['HOME'] = tempfile.mkdtemp(prefix='rg_home_')
    os.environ.pop('XDG_CONFIG_HOME', None)

    for n in ('Popen', 'run', 'call', 'check_call', 'check_output'):
        setattr(subprocess, n, _no_program)
    os.system = lambda *a, **k: 1

    real_open, real_os_open = builtins.open, os.open

    def _guard(path):
        p = os.fspath(path) if isinstance(path, (str, bytes, os.PathLike)) else ''
        p = p.decode() if isinstance(p, bytes) else p
        if p.startswith('/dev/') and p != '/dev/null':
            raise PermissionError(f'test is sealed: {p}')

    def sealed_open(file, *a, **k):
        _guard(file)
        return real_open(file, *a, **k)

    def sealed_os_open(path, *a, **k):
        _guard(path)
        return real_os_open(path, *a, **k)
    builtins.open, os.open = sealed_open, sealed_os_open

    real_socket = socket.socket

    class SealedSocket(real_socket):
        def __init__(self, family=-1, *a, **k):
            if family == getattr(socket, 'AF_BLUETOOTH', 31):
                raise OSError('test is sealed: no Bluetooth')
            super().__init__(family, *a, **k)

        def bind(self, address):
            if rebind_ports and isinstance(address, tuple) and len(address) >= 2 and address[1]:
                address = (address[0], 0) + tuple(address[2:])
            return super().bind(address)
    socket.socket = SealedSocket
