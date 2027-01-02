#!/usr/bin/env python3
"""Each dashboard page's script lives in its own file, web_pages/<page>.js.

Before (28 Dec 2026): 26 pages carried their script inline, 39-731 lines
each, so it couldn't be linted, cached or read as code, and the CSP had to
allow inline scripts for them. usrp.html is the one exception: it is not a
static page but a template the USRP plugin fills in per AllStar node
(__NODE__, and '/usrp' rewritten to '/usrp2' for the second node), script
included.

Inline on* handler attributes are still in the pages, so the CSP keeps
'unsafe-inline' until those go too.
"""
import glob
import os
import re
import subprocess
import shutil
import sys

PAGES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web_pages')
TEMPLATES = {'usrp.html'}
failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


for path in sorted(glob.glob(os.path.join(PAGES, '*.html'))):
    name = os.path.basename(path)
    html = open(path, encoding='utf-8').read()
    inline = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>', html)
    if name in TEMPLATES:
        continue
    check(f"{name}: no inline script", not inline, f"{len(inline)} inline")
    own = os.path.splitext(name)[0] + '.js'
    if os.path.exists(os.path.join(PAGES, own)):
        check(f"{name}: loads {own} once", html.count(f'<script src="/pages/{own}"></script>') == 1)

node = shutil.which('node')
if node:
    for js in sorted(glob.glob(os.path.join(PAGES, '*.js'))):
        if js.endswith('.min.js'):
            continue
        r = subprocess.run([node, '--check', js], capture_output=True, text=True)
        check(f"{os.path.basename(js)} parses", r.returncode == 0, r.stderr[-300:])
else:
    print("  (node not installed: syntax check skipped)")

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
