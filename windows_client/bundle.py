"""The client's files as one set. Used by the gateway (which serves it to the
clients) and by build.ps1 (which packs it into the exe), so both produce the
same version. The stylesheet and fonts come from the gateway's own web pages.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), 'web_pages')


def files():
    """{path under the client folder: bytes}, plus the version."""
    sys.path.insert(0, HERE)
    try:
        from rgclient import update
    finally:
        sys.path.remove(HERE)
    out = {'rgclient/' + name: data for name, data in update.tree(os.path.join(HERE, 'rgclient')).items()}
    out.update({'rgclient/ui/fonts/' + name: data
                for name, data in update.tree(os.path.join(WEB, 'fonts')).items()})
    with open(os.path.join(WEB, 'rig.css'), 'rb') as f:
        out['rgclient/ui/rig.css'] = f.read()
    # Text with one kind of line end, or a Windows checkout is another version.
    for name in out:
        if name.endswith(('.py', '.css', '.js', '.html', '.txt')):
            out[name] = out[name].replace(b'\r\n', b'\n')
    return out, update.digest(out)


if __name__ == '__main__':          # bundle.py <folder>: write them out for PyInstaller
    found, version = files()
    for name, data in found.items():
        path = os.path.join(sys.argv[1], name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
    print(f'{len(found)} files, version {version}')
