#!/usr/bin/env python3
"""WaveX flasher routes (web_routes_wavex): /flasher, /api/wavex/firmware and one image by name.

Against a temporary WaveX checkout: the page gets the add-on script, the list puts local builds (newest
first, with their .json notes) before releases (highest version first), and an image is served only by
a file name from that list: no path tricks, nothing outside builds/ and firmware/, nothing too big for
the radio.
"""

import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_routes_wavex as w  # noqa: E402

failures = 0


def check(name, cond, extra=''):
    global failures
    print(('PASS ' if cond else 'FAIL ') + name + (f'  {extra}' if extra else ''))
    if not cond:
        failures += 1


class FakeHandler:
    def __init__(self, path):
        self.path, self.status, self.headers, self.wfile = path, None, {}, io.BytesIO()

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        self.headers[k] = v

    def end_headers(self):
        pass


def get(fn, path):
    h = FakeHandler(path)
    fn(h, None)
    return h.status, h.wfile.getvalue(), h


with tempfile.TemporaryDirectory() as repo:
    w.WAVEX_REPO = repo
    w._sha_cache.clear()
    os.makedirs(os.path.join(repo, 'builds'))
    os.makedirs(os.path.join(repo, 'firmware'))
    with open(os.path.join(repo, 'index.html'), 'w') as f:
        f.write('<!DOCTYPE html><html><body><h1>WaveX firmware 8.5f</h1></body></html>')
    for name, data in (('wavex-uv32-8.4.bin', b'A' * 100), ('wavex-uv32-8.5f.bin', b'B' * 100),
                       ('wavex-uv32-8.5.bin', b'C' * 100), ('huge.bin', b'D' * 200000)):
        with open(os.path.join(repo, 'firmware', name), 'wb') as f:
            f.write(data)
    for i, name in enumerate(('old-build.bin', 'new-build.bin')):
        p = os.path.join(repo, 'builds', name)
        with open(p, 'wb') as f:
            f.write(b'E' * (50 + i))
        with open(p[:-4] + '.json', 'w') as f:
            json.dump({'version': '8.5f', 'branch': 'br', 'commit': 'abc123', 'note': f'n{i}'}, f)
        os.utime(p, (1000 + i, 1000 + i))
    with open(os.path.join(repo, 'secret.bin'), 'wb') as f:      # outside builds/ and firmware/
        f.write(b'S' * 10)

    st, body, _ = get(w.handle_flasher, '/flasher')
    check('page served with the add-on before </body>', st == 200 and b'wavex_flasher_addon.js"></script>\n</body>' in body)

    st, body, _ = get(w.handle_firmware_list, '/api/wavex/firmware')
    items = json.loads(body)['items']
    order = [i['file'] for i in items]
    check('builds newest first, then releases by version; too big left out',
          order == ['new-build.bin', 'old-build.bin', 'wavex-uv32-8.5f.bin', 'wavex-uv32-8.5.bin', 'wavex-uv32-8.4.bin'], str(order))
    check('build note and label from its .json', items[0]['note'] == 'n1' and items[0]['label'] == '8.5f br abc123', items[0]['label'])
    check('release label', items[2]['label'] == 'Release 8.5f', items[2]['label'])

    st, body, h = get(w.handle_firmware_bin, '/api/wavex/firmware/wavex-uv32-8.5f.bin')
    check('a listed image is served', st == 200 and body == b'B' * 100 and h.headers.get('Content-Type') == 'application/octet-stream')
    st, body, _ = get(w.handle_firmware_bin, '/api/wavex/firmware/new-build.bin?x=1')
    check('a build is served (query ignored)', st == 200 and body == b'E' * 51)
    for bad in ('../secret.bin', '..%2Fsecret.bin', '%2e%2e/secret.bin', 'builds/../../secret.bin', '/etc/passwd', 'x.txt', ''):
        st, body, _ = get(w.handle_firmware_bin, '/api/wavex/firmware/' + bad)
        check(f'refused: {bad!r}', st in (400, 404) and b'S' * 10 not in body, str(st))
    st, _, _ = get(w.handle_firmware_bin, '/api/wavex/firmware/secret.bin')
    check('a .bin outside builds/ and firmware/ is not served', st == 404)
    st, _, _ = get(w.handle_firmware_bin, '/api/wavex/firmware/huge.bin')
    check('an image too big for the radio is not served', st == 404)

    # the channel editor, from its own folder
    loader = os.path.join(repo, 'loader')
    os.makedirs(os.path.join(loader, 'assets'))
    w.WAVEX_LOADER = loader
    with open(os.path.join(loader, 'channels.html'), 'w') as f:
        f.write('<html><body><script src="assets/channels.js"></script></body></html>')
    with open(os.path.join(loader, 'assets', 'channels.js'), 'w') as f:
        f.write('/* js */')
    with open(os.path.join(loader, 'notes.txt'), 'w') as f:
        f.write('private')
    st, body, h = get(w.handle_loader_file, '/wavex/channels.html')
    check('editor page served with the https hint', st == 200 and b'wavex_https_hint.js"></script>\n</body>' in body)
    st, body, h = get(w.handle_loader_file, '/wavex/assets/channels.js?v=1')
    check('editor asset served as JS', st == 200 and body == b'/* js */' and h.headers['Content-Type'] == 'application/javascript')
    st, _, h = get(w.handle_loader_redirect, '/wavex/channels')
    check('/wavex/channels redirects to the page', st == 302 and h.headers.get('Location') == '/wavex/channels.html')
    for bad in ('notes.txt', '../index.html', 'assets/../../secret.bin', '..%2Fsecret.bin', 'other/x.js', 'assets/x/y.js', ''):
        st, body, _ = get(w.handle_loader_file, '/wavex/' + bad)
        check(f'editor refused: {bad!r}', st == 404 and b'private' not in body, str(st))

    with open(os.path.join(repo, 'link.html'), 'w') as f:
        f.write('<!DOCTYPE html><html><body><h1>UV-32 Link</h1></body></html>')
    st, body, h = get(w.handle_link, '/uv32-link')
    check('UV-32 Link served with the https hint', st == 200 and b'wavex_https_hint.js"></script>\n</body>' in body
          and h.headers['Content-Type'].startswith('text/html'))
    os.remove(os.path.join(repo, 'link.html'))
    st, _, _ = get(w.handle_link, '/uv32-link')
    check('no link.html: 404, not a crash', st == 404)

    # the simulator: its page from web_pages/, the emulator's three files from WAVEX_EMU only
    emu = os.path.join(repo, 'emu-local')
    os.makedirs(os.path.join(emu, 'emu'))
    os.makedirs(os.path.join(emu, 'assets'))
    w.WAVEX_EMU = emu
    with open(os.path.join(emu, 'emu', 'wavex-emu.js'), 'w') as f:
        f.write('/* emu */')
    with open(os.path.join(emu, 'emu', 'fw.js'), 'w') as f:
        f.write('private fw')
    st, body, h = get(w.handle_sim, '/wavex-sim?fw=x.bin')
    check('simulator page served', st == 200 and b'/wavex-sim/radio-ui.js' in body and h.headers['Content-Type'].startswith('text/html'))
    st, body, h = get(w.handle_sim_file, '/wavex-sim/wavex-emu.js?v=1')
    check('emulator core served as JS', st == 200 and body == b'/* emu */' and h.headers['Content-Type'] == 'application/javascript')
    st, _, _ = get(w.handle_sim_file, '/wavex-sim/radio-ui.js')
    check('a missing emulator file: 404, not a crash', st == 404)
    for bad in ('fw.js', 'emu/fw.js', '../emu/fw.js', 'emu%2Ffw.js', ''):
        st, body, _ = get(w.handle_sim_file, '/wavex-sim/' + bad)
        check(f'simulator refused: {bad!r}', st == 404 and b'private' not in body, str(st))

    os.remove(os.path.join(repo, 'index.html'))
    st, _, _ = get(w.handle_flasher, '/flasher')
    check('no checkout: 404, not a crash', st == 404)

print(f'\n{"ALL PASS" if not failures else f"{failures} FAILED"}')
sys.exit(1 if failures else 0)
