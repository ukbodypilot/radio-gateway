#!/usr/bin/env python3
"""Pages use common.js's helpers instead of their own copies.

Found in the December 2026 UI review: esc() was written six times, toast()
three times, and two pages had their own _esc() (one missed quotes, the
other wrapped esc()). A page script's own function silently replaces the
common.js one, so a fix there never reached those pages. common.js's
fmtBytes() also formatted a RATE ("1.2 MB/s") while gdrive.html needed a
size and wrote its own: they are fmtRate() and fmtBytes() now. The
GPS and Repeaters maps share MAP_START and read theme colours with
themeColor().
"""
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pages import page_text  # noqa: E402

PAGES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web_pages')
# desk.html's toast takes an Undo button and lives in its own bar.
ALLOWED = {('desk.html', 'toast')}
failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


def functions(js):
    """Top-level function names (nested helpers are private to their parent)."""
    return set(re.findall(r'^function\s+([A-Za-z_$][\w$]*)', js, re.M))


common = open(os.path.join(PAGES, 'common.js'), encoding='utf-8').read()
shared = functions(common)
for path in sorted(glob.glob(os.path.join(PAGES, '*.html'))):
    name = os.path.basename(path)
    html = page_text(name)
    if '/pages/common.js' not in html:
        continue
    own = '\n'.join(re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S))
    dup = sorted(f for f in functions(own) & shared if (name, f) not in ALLOWED)
    check(f"{name}: no copies of common.js helpers", not dup, ', '.join(dup))
    check(f"{name}: no private escaper", not re.search(r'function\s+_esc\w*\s*\(', own))

check("fmtRate formats a rate, fmtBytes a size",
      re.search(r"function fmtRate[\s\S]*?MB/s", common) and re.search(r"function fmtBytes[\s\S]*?' GB'", common))
for page in ('gps.js', 'repeaters.js'):
    js = open(os.path.join(PAGES, page), encoding='utf-8').read()
    check(f"{page} uses MAP_START and themeColor", 'MAP_START' in js and 'themeColor(' in js
          and 'getPropertyValue' not in js and not re.search(r'\[\s*\d+\.\d+,\s*-?\d+\.\d+\s*\]', js))

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
