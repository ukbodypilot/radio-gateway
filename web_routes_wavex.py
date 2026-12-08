"""WaveX UV-32 flasher page and its firmware versions.

GET /flasher                     the flasher page of the WaveX fork (~/Projects/wavex-uv32/index.html), served
                                 as it is with web_pages/wavex_flasher_addon.js added: a version picker, and a
                                 pointer to the HTTPS address when the page was opened over plain http (the
                                 browser's serial port only works in a secure context).
GET /api/wavex/firmware          the versions to pick from: local builds (builds/, newest first, made by
                                 tools/build-local.sh with a .json note each) then releases (firmware/).
GET /api/wavex/firmware/<file>   one image, by a file name from that list only.
GET /uv32-link                   UV-32 Link (the fork's link.html: Bluetooth remote, messages, channels, firmware
                                 update over Bluetooth), with the same plain-http -> HTTPS bar. Web Bluetooth
                                 needs a secure context too.
GET /wavex/channels              -> /wavex/channels.html: the channel editor (local copy of wavexradio.com/channels,
                                 patched for cross-band splits) and its assets, from WAVEX_LOADER. Not in this
                                 repo: the site's code has no licence. Send to radio needs HTTPS, like the flasher.
GET /wavex-sim[?fw=<file>]       the simulator: a firmware from the list above running on the WaveX emulator, with
                                 the radio's pins and radio-chip registers as lamps and a TX log
                                 (web_pages/wavex_sim.html).
GET /wavex-sim/<file>            the emulator itself (wavex-emu.js, radio-ui.js, radio.webp), from WAVEX_EMU: a local
                                 copy of wavexradio.com/try, not in this repo (no licence either).

Nothing here writes anything; the radio is flashed by the browser over its own serial port.
"""

import hashlib
import json
import os
import re

WAVEX_REPO = os.path.expanduser('~/Projects/wavex-uv32')
WAVEX_LOADER = os.path.expanduser('~/Projects/wavex-loader-local')
WAVEX_EMU = os.path.expanduser('~/Projects/wavex-emu-local')
_SIM_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web_pages', 'wavex_sim.html')
_SIM_FILES = {'wavex-emu.js': ('emu/wavex-emu.js', 'application/javascript'),
              'radio-ui.js': ('emu/radio-ui.js', 'application/javascript'),
              'radio.webp': ('assets/radio.webp', 'image/webp')}
_LOADER_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'application/javascript', '.css': 'text/css',
                 '.png': 'image/png', '.webp': 'image/webp', '.svg': 'image/svg+xml'}
_LOADER_RE = re.compile(r'^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)?$')
_DIRS = (('build', 'builds'), ('release', 'firmware'))
_NAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,160}\.bin$')
_REL_RE = re.compile(r'^wavex-uv32-(\d+)\.(\d+)([a-z]?)\.bin$')
_MAX_IMAGE = 122880                      # what the radio's loader takes (120 blocks of 1 KB)
_ADDON = '<script src="/pages/wavex_flasher_addon.js"></script>'
_HINT = '<script src="/pages/wavex_https_hint.js"></script>'
_sha_cache = {}                          # path -> (mtime, size, sha256)


def _send(handler, status, ctype, body, extra=()):
    handler.send_response(status)
    handler.send_header('Content-Type', ctype)
    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('Cache-Control', 'no-cache')
    for k, v in extra:
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


def _sha256(path, st):
    hit = _sha_cache.get(path)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    with open(path, 'rb') as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    _sha_cache[path] = (st.st_mtime, st.st_size, digest)
    return digest


def firmware_list():
    """[{file, source, version, label, size, mtime, sha256, note, branch, commit, channels}], builds first."""
    out = []
    for source, sub in _DIRS:
        d = os.path.join(WAVEX_REPO, sub)
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            path = os.path.join(d, name)
            if not _NAME_RE.match(name) or not os.path.isfile(path):
                continue
            st = os.stat(path)
            if not 0 < st.st_size <= _MAX_IMAGE:
                continue
            item = {'file': name, 'source': source, 'size': st.st_size, 'mtime': int(st.st_mtime),
                    'sha256': _sha256(path, st), 'version': '', 'note': '', 'branch': '', 'commit': '',
                    'channels': '', 'dirty': False}
            if source == 'release':
                m = _REL_RE.match(name)
                item['version'] = f'{m.group(1)}.{m.group(2)}{m.group(3)}' if m else name[:-4]
                item['_sort'] = (int(m.group(1)), int(m.group(2)), m.group(3)) if m else (0, 0, name)
                item['label'] = f'Release {item["version"]}'
            else:
                try:
                    with open(path[:-4] + '.json') as f:
                        meta = json.load(f)
                except (OSError, ValueError):
                    meta = {}
                for k in ('version', 'note', 'branch', 'commit', 'channels', 'dirty', 'built'):
                    if k in meta:
                        item[k] = meta[k]
                bits = [item['version'] or '?', item['branch'], item['commit'] + ('-dirty' if item['dirty'] else '')]
                item['label'] = ' '.join(b for b in bits if b)
                if item['channels'] and item['channels'] != 'built-in':
                    item['label'] += f' [{item["channels"]}]'
                item['_sort'] = (st.st_mtime,)
            out.append(item)
    builds = sorted((i for i in out if i['source'] == 'build'), key=lambda i: i['_sort'], reverse=True)
    rels = sorted((i for i in out if i['source'] == 'release'), key=lambda i: i['_sort'], reverse=True)
    for i in builds + rels:
        i.pop('_sort', None)
    return builds + rels


def handle_flasher(handler, parent):
    """GET /flasher — the fork's flasher page plus the version-picker add-on."""
    path = os.path.join(WAVEX_REPO, 'index.html')
    try:
        with open(path, 'rb') as f:
            page = f.read().decode('utf-8')
    except OSError:
        _send(handler, 404, 'text/plain; charset=utf-8',
              f'WaveX flasher not found: {path} (clone ukbodypilot/wavex-uv32 there)'.encode())
        return
    i = page.rfind('</body>')
    page = page[:i] + _ADDON + '\n' + page[i:] if i >= 0 else page + _ADDON
    _send(handler, 200, 'text/html; charset=utf-8', page.encode('utf-8'))


def _inject(page, tag):
    i = page.rfind('</body>')
    return page[:i] + tag + '\n' + page[i:] if i >= 0 else page + tag


def handle_link(handler, parent):
    """GET /uv32-link — the fork's UV-32 Link page (Web Bluetooth) plus the http -> HTTPS bar."""
    path = os.path.join(WAVEX_REPO, 'link.html')
    try:
        with open(path, 'rb') as f:
            page = f.read().decode('utf-8')
    except OSError:
        _send(handler, 404, 'text/plain; charset=utf-8',
              f'UV-32 Link not found: {path} (clone ukbodypilot/wavex-uv32 there)'.encode())
        return
    _send(handler, 200, 'text/html; charset=utf-8', _inject(page, _HINT).encode('utf-8'))


def handle_firmware_list(handler, parent):
    """GET /api/wavex/firmware"""
    body = json.dumps({'repo': WAVEX_REPO, 'items': firmware_list()}).encode()
    _send(handler, 200, 'application/json', body)


def handle_firmware_bin(handler, parent):
    """GET /api/wavex/firmware/<file> — only a file the list offers."""
    name = handler.path[len('/api/wavex/firmware/'):].split('?', 1)[0]
    if not _NAME_RE.match(name):
        _send(handler, 400, 'text/plain', b'bad name')
        return
    for item in firmware_list():
        if item['file'] == name:
            sub = dict(_DIRS)[item['source']]
            with open(os.path.join(WAVEX_REPO, sub, name), 'rb') as f:
                data = f.read()
            _send(handler, 200, 'application/octet-stream', data,
                  (('Content-Disposition', f'attachment; filename="{name}"'),))
            return
    _send(handler, 404, 'text/plain', b'no such firmware')


def handle_loader_redirect(handler, parent):
    """GET /wavex/channels -> /wavex/channels.html (its asset URLs are relative)."""
    handler.send_response(302)
    handler.send_header('Location', '/wavex/channels.html')
    handler.send_header('Content-Length', '0')
    handler.end_headers()


def handle_loader_file(handler, parent):
    """GET /wavex/<file> or /wavex/assets/<file> — the channel editor, from WAVEX_LOADER only."""
    rel = handler.path[len('/wavex/'):].split('?', 1)[0]
    ext = os.path.splitext(rel)[1].lower()
    if not _LOADER_RE.match(rel) or '..' in rel or ext not in _LOADER_TYPES or (rel.count('/') and not rel.startswith('assets/')):
        _send(handler, 404, 'text/plain', b'not found')
        return
    root = os.path.realpath(WAVEX_LOADER)
    path = os.path.realpath(os.path.join(root, rel))
    if not path.startswith(root + os.sep) or not os.path.isfile(path):
        _send(handler, 404, 'text/plain', b'not found')
        return
    with open(path, 'rb') as f:
        body = f.read()
    if rel == 'channels.html':                     # the http -> HTTPS pointer, as on the flasher
        body = _inject(body.decode('utf-8'), _HINT).encode('utf-8')
    _send(handler, 200, _LOADER_TYPES[ext], body)


def handle_sim(handler, parent):
    """GET /wavex-sim — the simulator page (it picks the firmware itself from /api/wavex/firmware)."""
    try:
        with open(_SIM_PAGE, 'rb') as f:
            body = f.read()
    except OSError:
        _send(handler, 404, 'text/plain', b'simulator page missing')
        return
    _send(handler, 200, 'text/html; charset=utf-8', body)


def handle_sim_file(handler, parent):
    """GET /wavex-sim/<file> — one of the emulator's own files, from WAVEX_EMU only."""
    name = handler.path[len('/wavex-sim/'):].split('?', 1)[0]
    hit = _SIM_FILES.get(name)
    if not hit:
        _send(handler, 404, 'text/plain', b'not found')
        return
    try:
        with open(os.path.join(WAVEX_EMU, hit[0]), 'rb') as f:
            body = f.read()
    except OSError:
        _send(handler, 404, 'text/plain; charset=utf-8',
              f'WaveX emulator not found in {WAVEX_EMU} (a local copy of wavexradio.com/try)'.encode())
        return
    _send(handler, 200, hit[1], body)
