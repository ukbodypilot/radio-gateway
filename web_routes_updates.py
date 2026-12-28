"""Self-update downloads: the link endpoint bundle and the Windows audio client."""

import json as json_mod
import os
from web.reply import send_json


# ── Endpoint self-update API ──

_ENDPOINT_FILES = [
    'gateway_link.py',
    'link_endpoint.py',
    'log_shipper.py',
    'd75_link_plugin.py',
    'remote_bt_proxy.py',
]

# Extra files for display endpoints only, asked for with X-Endpoint-Kind.
# NEVER grow the list above lightly: endpoints already deployed check the
# bundle signature after dropping names they don't know, so one new name
# there makes every one of them refuse all further updates.
_DISPLAY_FILES = [
    'display_link_plugin.py',
    'rgpanel.py',
    'listen.py',
]


def _endpoint_manifest(handler):
    if handler.headers.get('X-Endpoint-Kind', '') == 'display':
        return _ENDPOINT_FILES + _DISPLAY_FILES
    return _ENDPOINT_FILES


def handle_endpoint_version(handler, parent):
    """GET /api/endpoint/version — hash of endpoint files for update check."""
    import hashlib
    _dir = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256()
    files = {}
    for fname in _endpoint_manifest(handler):
        for path in [os.path.join(_dir, fname),
                     os.path.join(_dir, 'tools', fname),
                     os.path.join(_dir, 'tools', 'pi_panel', fname),
                     os.path.join(_dir, 'scripts', fname)]:
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    content = f.read()
                h.update(content)
                files[fname] = len(content)
                break
    data = {'version': h.hexdigest()[:16], 'files': files}
    send_json(handler, data)


def handle_endpoint_files(handler, parent):
    """GET /api/endpoint/files — download all endpoint files as JSON bundle."""
    import base64
    _dir = os.path.dirname(os.path.abspath(__file__))
    files = {}
    for fname in _endpoint_manifest(handler):
        for path in [os.path.join(_dir, fname),
                     os.path.join(_dir, 'tools', fname),
                     os.path.join(_dir, 'tools', 'pi_panel', fname),
                     os.path.join(_dir, 'scripts', fname)]:
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    files[fname] = f.read()
                break
    bundle = {k: base64.b64encode(v).decode() for k, v in files.items()}

    # Signed with the requesting endpoint's own key, which only the gateway
    # and that endpoint hold. The signature rides in a header, not the JSON,
    # because older endpoints write every JSON key out as a file.
    from gateway_link import BUNDLE_SIG_HEADER, ENDPOINT_NAME_HEADER, bundle_signature
    name = handler.headers.get(ENDPOINT_NAME_HEADER, '')
    ls = getattr(getattr(parent, 'gateway', None), 'link_server', None)
    key = ls.key_for(name) if (ls and name) else ''
    body = json_mod.dumps(bundle).encode()
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    if key:
        handler.send_header(BUNDLE_SIG_HEADER, bundle_signature(key, files))
    handler.end_headers()
    handler.wfile.write(body)


# ── Windows audio client self-update API ──

# Not part of _ENDPOINT_FILES: that list is hashed as a unit, so adding these
# would make every Linux endpoint download a client it has no use for.

def _winclient_bundle():
    """({path: bytes}, version) of the Windows client."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'windows_client', 'bundle.py')
    spec = importlib.util.spec_from_file_location('windows_client_bundle', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.files()


def _winclient_reply(handler, data):
    send_json(handler, data)


def handle_winclient_version(handler, parent):
    """GET /api/winclient/version: what the Windows client should be running."""
    files, version = _winclient_bundle()
    _winclient_reply(handler, {'format': 2, 'version': version, 'files': len(files)})


def handle_winclient_files(handler, parent):
    """GET /api/winclient/files: {path: base64}. Clients from before format 2
    look for their own two file names, find neither, and start as they are."""
    import base64
    files, _version = _winclient_bundle()
    _winclient_reply(handler, {name: base64.b64encode(data).decode() for name, data in files.items()})
