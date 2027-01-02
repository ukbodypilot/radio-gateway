#!/usr/bin/env python3
"""Text from outside the gateway is escaped before it reaches innerHTML.

APRS and Winlink fields are written by anyone in RF range, and an endpoint
chooses its own name. packet.html put them into the page raw (2026-12-27),
so a beacon with <img onerror=...> in its comment ran script in the logged-in
dashboard. Data is also never placed inside an inline on*="" handler, where
the browser decodes entities before the script runs.
"""
import os
import re
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pages import page_text  # noqa: E402

PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web_pages')
FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def read(name):
    return page_text(name) if name.endswith('.html') else open(os.path.join(PAGES, name)).read()


common = read('common.js')
check('common.js has esc()', re.search(r'^function esc\(', common, re.M) is not None)

pkt = read('packet.html')
for raw in ("+ p.src +", "+ p.dst +", "+ p.info +", "(st.comment || '') +", "(st.comment || st.raw || '')",
            "(m.subject || '(no subject)')", "+ gw.callsign +"):
    check(f'packet.html: no raw {raw!r}', raw not in pkt or f'esc{raw}' in pkt)
check('packet.html: Winlink rows carry ids in data-*, not onclick', 'onclick="wlRead(' not in pkt)

ep = read('dash_endpoints.html')
check('dash_endpoints.html: no endpoint name inside an inline handler',
      not re.search(r"on(click|input)=\"[^\"]*(&quot;|\\\\')'\s*\+\s*esc\(ename\)", ep))
check('shell.html: meter label escaped', "'<span class=\"sb-label\">'+esc(label)" in read('shell.html'))


# Ids and names built into a handler: they go in data-* and the handler reads
# this.dataset, so a quote in a bus or file name can't break (or become) code.
_IN_HANDLER = re.compile(r"""on[a-z]+="[^"]*\\'' *\+""")
for page in ('routing.html', 'recorder.html', 'recordings.html', 'denoise.html'):
    hits = _IN_HANDLER.findall(read(page))
    check(f'{page}: no id or name spliced into an inline handler', not hits, str(hits[:2]))

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
