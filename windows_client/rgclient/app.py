"""The program: window, tray icon, starting and stopping."""
import os
import subprocess
import sys
import threading
import time

from . import config, core, server, update, win

TITLE = 'Radio Gateway'
COLOURS = {'off': '#6b7075', 'on': '#63d46f', 'air': '#ff5446'}


class App:
    def __init__(self, argv):
        self.argv = argv
        self.settings = config.Settings()
        import sounddevice
        self.client = core.Client(sounddevice, self.settings)
        self.client.on_restart, self.client.on_quit = self.restart, self.quit
        self.server = server.Server(self.client, on_page=lambda: update.confirm(update.installed_folder()))
        self.window = None
        self.tray = None
        self.quitting = False
        self.hidden = '--tray' in argv

    # ── window ─────────────────────────────────────────────────────────────
    def run(self):
        self.client.start()
        win.on_show(self.show)
        if '--browser' in self.argv:            # development
            print(self.server.url, flush=True)
            while not self.quitting:
                time.sleep(0.2)
            return
        self._start_tray()
        if self.hidden and self.tray:
            update.confirm(update.installed_folder())
        else:
            self.hidden = False
        try:
            import webview
        except ImportError as e:
            return self._run_edge(e)
        box = self.settings['window'] or {}
        self.window = webview.create_window(
            TITLE, self.server.url, width=box.get('w', 980), height=box.get('h', 720),
            x=box.get('x'), y=box.get('y'), min_size=(420, 480), background_color='#1a1d20',
            hidden=self.hidden, text_select=False)
        self.window.events.closing += self._closing
        webview.start(storage_path=os.path.join(config.data_dir(), 'web'))

    def _closing(self):
        """False keeps the window alive, hidden."""
        self._remember()
        self.client.talk.release()
        if self.quitting or not (self.settings['to_tray'] and self.tray):
            if not self.quitting:
                threading.Thread(target=self.quit, daemon=True).start()
            return True
        self.window.hide()
        self.hidden = self.client.gateway.slow = True
        return False

    def _remember(self):
        w = self.window
        try:
            # Minimised windows report positions far off the screen.
            if not self.hidden and w.x > -2000 and w.y > -2000 and w.width >= 400 and w.height >= 400:
                self.settings.set(window={'x': w.x, 'y': w.y, 'w': w.width, 'h': w.height})
        except Exception as e:
            print(f'[window] {e}', flush=True)

    def _run_edge(self, why):
        """Without WebView support the same page opens as an Edge app window."""
        print(f'[window] {why}; using Edge', flush=True)
        self.show()
        while not self.quitting:
            time.sleep(0.2)

    def show(self):
        self.hidden = self.client.gateway.slow = False
        if self.window:
            self.window.show()
            self.window.restore()
        elif '--browser' not in self.argv and not self.server.pages:
            roots = (os.environ.get(k, '') for k in ('ProgramFiles(x86)', 'ProgramFiles'))
            edge = next((p for p in (os.path.join(r, r'Microsoft\Edge\Application\msedge.exe') for r in roots)
                         if os.path.isfile(p)), None)
            if edge:
                subprocess.Popen([edge, f'--app={self.server.url}', '--window-size=980,720',
                                  '--user-data-dir=' + os.path.join(config.data_dir(), 'edge')])
            else:
                win.open_path(self.server.url)

    # ── tray ───────────────────────────────────────────────────────────────
    def _icon(self, kind):
        from PIL import Image, ImageDraw
        img = Image.new('RGBA', (64, 64))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((4, 4, 60, 60), 12, fill='#23272b', outline='#4b545c', width=3)
        d.ellipse((18, 18, 46, 46), fill=COLOURS[kind])
        return img

    def _start_tray(self):
        try:
            import pystray
            menu = pystray.Menu(
                pystray.MenuItem('Open', lambda: self.show(), default=True),
                pystray.MenuItem('Online', lambda: self.client.do_set({'values': {'online': not self.settings['online']}}),
                                 checked=lambda _i: self.settings['online']),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem('Quit', lambda: threading.Thread(target=self.quit, daemon=True).start()))
            self.tray = pystray.Icon(config.APP, self._icon('off'), TITLE, menu)
            self.tray.run_detached()
        except Exception as e:
            print(f'[tray] {type(e).__name__}: {e}', flush=True)
            self.tray = None
            return
        threading.Thread(target=self._tray_colour, daemon=True, name='Tray').start()

    def _tray_colour(self):
        shown = 'off'
        while not self.quitting:
            time.sleep(0.25)
            now = 'air' if self.client.mixer.on_air else 'on' if self.client.sender.connected else 'off'
            if now != shown:
                shown = now
                self.tray.icon = self._icon(now)
                self.tray.title = f"{TITLE}: {dict(off='not connected', on='connected', air='talking')[now]}"

    # ── leaving ────────────────────────────────────────────────────────────
    def restart(self):
        env = dict(os.environ, RGC_RESTART='1', PYINSTALLER_RESET_ENVIRONMENT='1')
        cmd = [sys.executable] if update.can_update() else [sys.executable] + sys.argv[:1]
        self.quit(then=lambda: subprocess.Popen(cmd, env=env, close_fds=True))

    def quit(self, then=None):
        if self.quitting:
            return
        self.quitting = True
        if self.window:
            self._remember()
        self.client.stop()
        if then:
            win.release()
            then()
        if self.tray:
            self.tray.stop()
        if self.window:
            self.window.destroy()
        # Whatever the window toolkit leaves running must not keep us alive.
        threading.Timer(3, lambda: os._exit(0)).start()


def main(argv):
    App(argv).run()
