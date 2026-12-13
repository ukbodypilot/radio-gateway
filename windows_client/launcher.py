#!/usr/bin/env python3
"""Entry point of RadioGatewayClient.exe.

The exe holds Python, the libraries and a first copy of the client. The client
itself runs from %LOCALAPPDATA%\\RadioGatewayClient\\client, where updates from
the gateway replace it. This file can't be updated that way, so keep it small:
a change here needs a new exe (build.ps1).
"""
import os
import sys

sys.dont_write_bytecode = True
HERE = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))

if os.environ.get('_RGC_NEVER_SET_'):       # shows PyInstaller what the client imports
    import ctypes.wintypes, http.server, json, queue, select, wave, winreg  # noqa: E401,F401
    import numpy, PIL.Image, PIL.ImageDraw, pystray, scipy.signal, sounddevice, soxr, webview  # noqa: E401,F401


def forget():
    for name in [n for n in sys.modules if n == 'rgclient' or n.startswith('rgclient.')]:
        del sys.modules[name]


def main():
    argv = sys.argv[1:]
    if not getattr(sys, 'frozen', False):           # from a checkout: no copies, no updates
        sys.path.insert(0, HERE)
        from rgclient import app
        return app.main(argv)

    seed = os.path.join(HERE, 'client')
    sys.path.insert(0, seed)
    from rgclient import config, core, update, win
    core.log_to_file()
    data = config.data_dir()
    if not win.claim(os.path.join(data, 'client.pid')):
        return None
    folder = os.path.join(data, 'client')
    marker = folder + '.from'                       # which exe filled the folder
    version = update.digest(update.tree(seed))
    if update._read(marker) != version or not os.path.isdir(folder):
        update.reseed(folder, seed)
        update._write(marker, version)
        update.confirm(folder)
    update.begin(folder, seed)
    s = config.Settings()
    if s['updates'] and s['gateway_host']:
        update.at_start(folder, f"http://{s['gateway_host']}:{s['web_port']}")
    forget()
    sys.path[0] = folder
    try:
        from rgclient import app
        return app.main(argv)
    except Exception:
        import traceback
        traceback.print_exc()
        win.message('The client could not start. Details are in\n' + os.path.join(data, 'client.log')
                    + '\n\nStart it again: after two failures it goes back to the version it came with.')
        os._exit(1)


if __name__ == '__main__':
    main()
