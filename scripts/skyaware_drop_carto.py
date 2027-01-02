#!/usr/bin/env python3
"""Remove the CARTO base maps from a SkyAware (dump1090-fa) web folder.

CARTO now wants an API key and stamps "API KEY REQUIRED" over every tile.
SkyAware falls back to its first base map, OpenStreetMap, when a browser
remembers one that is gone. Safe to run twice.

    skyaware_drop_carto.py /usr/share/dump1090-fa/html
"""
import os
import re
import sys

LAYER = re.compile(r"        world\.push\(new ol\.layer\.Tile\(\{\n(?:(?!        \}\)\);\n).*\n)*        \}\)\);\n\n?")
# A locally added "default to a CARTO map" block at the end of config.js.
DEFAULT = re.compile(r"(?://[^\n]*\n)?if \(!localStorage\.getItem\(\"MapType\"\)\) \{\n"
                     r"\s*localStorage\.setItem\(\"MapType\", \"carto_\w+\"\);\n\}\n?")


def edit(name, text):
    if name == 'layers.js':
        return LAYER.sub(lambda m: '' if 'cartocdn' in m.group(0) else m.group(0), text)
    if name == 'config.js':
        return DEFAULT.sub('', text)
    if name == 'script.js':
        return re.sub(r"'carto_\w+', ", '', text)
    # index.html: new ?v= so browsers don't keep the old scripts.
    return re.sub(r'((?:config|layers|script)\.js\?v=[\d.]+)(?=")', r'\1-nocarto', text)


def main(folder):
    names = ('layers.js', 'config.js', 'script.js', 'index.html')
    new = {}
    for n in names:
        with open(os.path.join(folder, n), encoding='utf-8', newline='') as f:
            old = f.read()
        new[n] = (old, edit(n, old))
    left = [n for n, (_, t) in new.items() if re.search('carto(?!graph)', t.replace('-nocarto', ''), re.I)]
    if left:
        print(f"CARTO still in {', '.join(left)}: layout not recognised, nothing changed")
        return 1
    for n, (old, t) in new.items():
        if t != old:
            with open(os.path.join(folder, n), 'w', encoding='utf-8', newline='') as f:
                f.write(t)
            print(f"{n}: updated")
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
