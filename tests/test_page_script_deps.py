"""Every web page runs in its own iframe, so a helper from common.js or
dash.js only exists on a page that loads that file itself. A page that
calls one without loading it throws a ReferenceError (repeaters/gps called
postJson, manager called showToast, until 2026-12-18)."""
import glob
import os
import re
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pages import page_text  # noqa: E402

PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web_pages')
FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail else ''}")
    if not cond:
        FAIL.append(name)


def defined_in(js):
    return set(re.findall(r'^function\s+([A-Za-z_$][\w$]*)', js, re.M))


PROVIDERS = {}
for lib in ('common.js', 'dash.js', 'operate.js'):
    with open(os.path.join(PAGES, lib)) as f:
        PROVIDERS[lib] = defined_in(f.read())

for path in sorted(glob.glob(os.path.join(PAGES, '*.html'))):
    html = page_text(os.path.basename(path))
    loaded = set(re.findall(r'<script[^>]+src=["\'][^"\']*/([\w.-]+\.js)', html))
    inline = '\n'.join(re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S))
    own = defined_in(inline)
    for lib, names in PROVIDERS.items():
        if lib in loaded:
            continue
        missing = sorted(n for n in names - own
                         if re.search(r'(?<![\w$.])' + re.escape(n) + r'\s*\(', inline)
                         and not re.search(r'typeof\s+' + re.escape(n), inline))
        check(f'{os.path.basename(path)}: no {lib} helper used without loading it',
              not missing, ', '.join(missing))

# A page's <script src="/pages/..."> must name a file that exists (a moved
# script with a typo in its name is a blank page, not an error).
for path in sorted(glob.glob(os.path.join(PAGES, '*.html'))):
    with open(path) as f:
        srcs = re.findall(r'<script[^>]+src=["\']/pages/([^"\'?]+)', f.read())
    gone = [s for s in srcs if not os.path.isfile(os.path.join(PAGES, s))]
    check(f'{os.path.basename(path)}: every /pages/ script exists', not gone, ', '.join(gone))

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
