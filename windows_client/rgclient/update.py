"""Self-update. Standard library only: the gateway and the build script use
tree() and digest() from here too, so both ends agree on what a version is.

The client's files live in one folder that is replaced as a whole. A version
that fails to show its window twice is put back (see begin()).
"""
import base64
import hashlib
import json
import os
import shutil
import sys
import urllib.request

TRYING, BAD = '.trying', '.bad'


def tree(folder):
    """{relative path with /: bytes} of the client's files under folder."""
    out = {}
    for base, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in names:
            if not name.startswith('.') and not name.endswith('.pyc'):
                path = os.path.join(base, name)
                with open(path, 'rb') as f:
                    out[os.path.relpath(path, folder).replace(os.sep, '/')] = f.read()
    return out


def digest(files):
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode() + b'\0' + hashlib.sha256(files[name]).digest())
    return h.hexdigest()[:16]


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ''


def _write(path, text):
    with open(path, 'w') as f:
        f.write(text)


def fetch(base, name, timeout):
    with urllib.request.urlopen(f'{base}/api/winclient/{name}', timeout=timeout) as r:
        return json.load(r)


def check(folder, base, timeout=3):
    """(status, version): 'current', 'new', 'bad' (known not to work here) or 'none'."""
    info = fetch(base, 'version', timeout)
    version = info.get('version', '')
    if info.get('format') != 2 or not version:
        return 'none', ''
    if version == digest(tree(folder)):
        return 'current', version
    return ('bad' if _read(folder + BAD) == version else 'new'), version


def install(folder, base, version):
    """Download `version` and put it in place. Raises, changing nothing, if
    anything about it is wrong."""
    files = {name: base64.b64decode(data)
             for name, data in fetch(base, 'files', 60).items()}
    if digest(files) != version:
        raise ValueError('the download is damaged')
    new, old = folder + '.new', folder + '.old'
    shutil.rmtree(new, ignore_errors=True)
    for name, data in files.items():
        path = os.path.normpath(os.path.join(new, name))
        if not path.startswith(os.path.normpath(new) + os.sep):
            raise ValueError(f'bad file name {name!r}')
        if name.endswith('.py'):
            compile(data, name, 'exec')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
    shutil.rmtree(old, ignore_errors=True)
    os.rename(folder, old)
    try:
        os.rename(new, folder)
    except OSError:
        os.rename(old, folder)
        raise


def at_start(folder, base):
    """Update before anything else is loaded. True if the files changed."""
    try:
        status, version = check(folder, base)
        if status == 'new':
            install(folder, base, version)
            print(f'[update] installed {version}', flush=True)
            return True
    except Exception as e:
        print(f'[update] {type(e).__name__}: {e}', flush=True)
    return False


def begin(folder, seed):
    """Call before loading the client. If the last two starts never got as far
    as confirm(), go back to the files that came with the program."""
    failed = int(_read(folder + TRYING) or 0)
    if failed >= 2:
        _write(folder + BAD, digest(tree(folder)))
        print('[update] this version did not start twice: going back', flush=True)
        reseed(folder, seed)
        failed = 0
    _write(folder + TRYING, str(failed + 1))


def confirm(folder):
    """The window is up: this version works."""
    try:
        os.remove(folder + TRYING)
    except OSError:
        pass


def reseed(folder, seed):
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(seed, folder, ignore=shutil.ignore_patterns('__pycache__'))


def installed_folder():
    """The folder these files were loaded from (it holds rgclient/)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def can_update():
    """Only the packaged program replaces its own files, never a git checkout."""
    return bool(getattr(sys, 'frozen', False))
