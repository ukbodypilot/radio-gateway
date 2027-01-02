#!/usr/bin/env python3
"""Every Leaflet map sends a Referer with its tile requests.

The gateway's pages carry `Referrer-Policy: same-origin`, so the browser sends
no Referer to other sites, and OpenStreetMap answers such requests with an
"access denied" picture (HTTP 200). Each tile layer must override the policy.
"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
layers, bad = 0, []
for path in sorted(glob.glob(os.path.join(ROOT, 'web_pages', '*.js'))
                   + glob.glob(os.path.join(ROOT, 'web_pages', '*.html'))):
    with open(path, encoding='utf-8') as f:
        text = f.read()
    for m in re.finditer(r'L\.tileLayer\(.*?\)\.addTo', text, re.S):
        layers += 1
        if "referrerPolicy: 'strict-origin-when-cross-origin'" not in m.group(0):
            bad.append(os.path.basename(path))

print(f'{layers} tile layers, without a Referer: {bad or "none"}')
sys.exit(1 if bad or layers < 3 else 0)
