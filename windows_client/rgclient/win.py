"""Windows-only pieces. Each does nothing, harmlessly, anywhere else."""
import os
import subprocess
import sys
import threading
import time

WIN = sys.platform == 'win32'
NAME = 'Local\\RadioGatewayClient2'
OLD_QUIT = 'Local\\RadioGatewayClientGUI.Quit'      # what a pre-2.0 client listens to
_keep = {}


def _k32():
    import ctypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateMutexW.restype = k.CreateEventW.restype = k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    for f in (k.CloseHandle, k.SetEvent, k.ResetEvent):
        f.argtypes = [ctypes.c_void_p]
    k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    return k


def claim(pid_file):
    """True if this is the only copy. Otherwise the running copy is asked to
    show its window, and False means: just exit. A copy that doesn't react is
    ended, so a frozen client can always be replaced by starting it again."""
    if not WIN:
        return True
    import ctypes
    k = _k32()
    old = k.CreateEventW(None, True, False, OLD_QUIT)
    k.SetEvent(old)                     # two clients would fight over the port and devices
    _keep['old'] = old
    show = _keep['show'] = k.CreateEventW(None, True, False, NAME + '.Show')
    restarted = bool(os.environ.pop('RGC_RESTART', ''))

    def mine():
        handle = k.CreateMutexW(None, False, NAME)
        if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            k.CloseHandle(handle)
            return False
        _keep['mutex'] = handle
        return True

    got = mine()
    if not got and not restarted:
        k.SetEvent(show)
        end = time.monotonic() + 4
        while time.monotonic() < end:
            if k.WaitForSingleObject(show, 0) != 0:     # it answered by resetting the event
                return False
            time.sleep(0.1)
    end = time.monotonic() + 8
    while not got and restarted and time.monotonic() < end:
        time.sleep(0.2)
        got = mine()
    if not got:
        try:
            with open(pid_file) as f:
                pid, exe = f.read().split('\n')[:2]
            _end_process(k, int(pid), exe)
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
        mine()
    k.ResetEvent(show)
    time.sleep(0.3)
    k.ResetEvent(old)
    with open(pid_file, 'w') as f:
        f.write(f'{os.getpid()}\n{os.path.basename(sys.executable)}')
    return True


def _end_process(k, pid, exe):
    """End `pid`, but only if it still is the program that wrote the file."""
    import ctypes
    handle = k.OpenProcess(0x1001, False, pid)      # TERMINATE | QUERY_LIMITED_INFORMATION
    if not handle:
        return
    buf, size = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
    k.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_void_p]
    if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) \
            and os.path.basename(buf.value).lower() == exe.strip().lower():
        k.TerminateProcess(handle, 1)
    k.CloseHandle(handle)


def on_show(callback):
    """Run callback when the program is started a second time."""
    if not WIN or 'show' not in _keep:
        return
    k = _k32()

    def watch():
        while True:
            k.WaitForSingleObject(_keep['show'], 0xFFFFFFFF)
            k.ResetEvent(_keep['show'])
            callback()
    threading.Thread(target=watch, daemon=True, name='Show').start()


def release():
    """Let a restarted copy take over."""
    if WIN and 'mutex' in _keep:
        _k32().CloseHandle(_keep.pop('mutex'))


class Hotkey(threading.Thread):
    """Talk from any window. Reads the key's real state, so unlike a keyboard
    hook it can't miss the release, and it sees no other key."""

    def __init__(self, settings, talk):
        super().__init__(daemon=True, name='Hotkey')
        self.s, self.talk = settings, talk
        self.down = False

    def run(self):
        if not WIN:
            return
        import ctypes
        state = ctypes.WinDLL('user32').GetAsyncKeyState
        state.restype = ctypes.c_short
        while True:
            time.sleep(0.02)
            self.step(bool(self.s['hotkey_on'] and state(int(self.s['hotkey_vk'])) & 0x8000))

    def step(self, down):
        if down == self.down:
            return
        self.down = down
        if self.s['latch']:
            if down:
                self.talk.toggle('latch')
        elif down:
            self.talk.press('hotkey', repeats=False)
        if not down:
            self.talk.release('hotkey')


RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'


def autostart(on=None):
    """Read or set 'start with Windows'. None when it can't be offered."""
    if not WIN or not getattr(sys, 'frozen', False):
        return None
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on is True:
            winreg.SetValueEx(key, 'RadioGatewayClient', 0, winreg.REG_SZ, f'"{sys.executable}" --tray')
        elif on is False:
            try:
                winreg.DeleteValue(key, 'RadioGatewayClient')
            except FileNotFoundError:
                pass
        try:
            winreg.QueryValueEx(key, 'RadioGatewayClient')
            return True
        except FileNotFoundError:
            return False


def open_path(target):
    """Open a folder or a web page the way the user's desktop does."""
    if WIN:
        os.startfile(target)
    else:
        subprocess.Popen(['xdg-open', target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def message(text):
    """Last resort, when there is no window to say it in."""
    print(text, flush=True)
    if WIN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, 'Radio Gateway Client', 0x10)
