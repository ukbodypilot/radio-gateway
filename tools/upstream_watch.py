#!/usr/bin/env python3
"""Upstream watch for the Fleet Manager's daily run.

Robin's forks that we rebuild or carry a patch for wait on someone else's
release or merge. This prints one line per watched item and marks a change
with NEW, then remembers what it saw, so each change is reported exactly once.

    python3 tools/upstream_watch.py            check and report
    python3 tools/upstream_watch.py --dry-run  check, report, save nothing

Watched (edit WATCH to change):
  - WaveX UV-32 releases (9.0 carries our #40/#43; rebuild cross-band-split)
  - WaveX PRs #40/#43 (closed = the 9.0 source landed with our changes)
  - DipStick releases (first one after our #21 merged 2026-12-10 21:54Z:
    rebuild the SAA-2N port from it)
  - rtl_airband PR #586 (rate_match; if merged, switch to upstream and drop
    our patched build) and rtl_airband releases

State: ~/.config/radio-gateway/upstream_watch.json. Every gh call has a
timeout; a failed call prints ERROR for that item and leaves its state alone.
"""
import json
import os
import subprocess
import sys

STATE = os.path.expanduser('~/.config/radio-gateway/upstream_watch.json')
TIMEOUT = 30

# (key, label, kind, target, hint printed with a NEW line)
WATCH = [
    ('wavex-release', 'WaveX UV-32 latest release', 'release', 'uv32-wavex/wavex-uv32',
     'rebuild from it; rebase cross-band-split and drop what it covers'),
    ('wavex-pr40', 'WaveX PR #40 (cross-band splits)', 'pr', 'uv32-wavex/wavex-uv32#40',
     'closed = merged into 9.0 by the maintainer, with credit'),
    ('wavex-pr43', 'WaveX PR #43 (flasher fixes)', 'pr', 'uv32-wavex/wavex-uv32#43',
     'closed = merged into 9.0 by the maintainer, with credit'),
    ('dipstick-release', 'DipStick latest release', 'release', 'HamRadioDude/NanoVNA-DipStick',
     'if published after 2026-12-10 21:54Z it carries our #21: rebuild the SAA-2N port'),
    ('airband-pr586', 'rtl_airband PR #586 (rate_match)', 'pr', 'rtl-airband/RTLSDR-Airband#586',
     'merged = switch to upstream rtl_airband, drop our patch, re-check the 43 ms drops'),
    ('airband-release', 'rtl_airband latest release', 'release', 'rtl-airband/RTLSDR-Airband',
     'check whether it includes rate_match'),
]


def gh(path):
    r = subprocess.run(['gh', 'api', path], capture_output=True, text=True, timeout=TIMEOUT)
    if r.returncode != 0:
        raise RuntimeError((r.stderr.strip() or f'gh exit {r.returncode}')[-200:])
    return json.loads(r.stdout)


def probe(kind, target):
    if kind == 'release':
        rels = gh(f'repos/{target}/releases?per_page=1')
        if not rels:
            return 'none'
        r = rels[0]
        return f"{r['tag_name']} ({r['published_at'][:16]}Z)"
    repo, num = target.split('#')
    p = gh(f'repos/{repo}/pulls/{num}')
    if p.get('merged_at'):
        return f"merged {p['merged_at'][:10]}"
    if p['state'] == 'closed':
        return f"closed {p['closed_at'][:10]}"
    return 'open'


def main(argv):
    dry = '--dry-run' in argv
    try:
        with open(STATE) as f:
            state = json.load(f)
    except (FileNotFoundError, ValueError):
        state = {}
    new = 0
    for key, label, kind, target, hint in WATCH:
        try:
            now = probe(kind, target)
        except Exception as e:
            print(f'upstream: ERROR {label}: {type(e).__name__}: {e}')
            continue
        was = state.get(key)
        if was is None:
            print(f'upstream: baseline {label}: {now}')
        elif now != was:
            new += 1
            print(f'upstream: NEW {label}: {was} -> {now}. {hint}')
        else:
            print(f'upstream: same {label}: {now}')
        state[key] = now
    print(f'upstream: {new} new')
    if not dry:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, STATE)


if __name__ == '__main__':
    main(sys.argv[1:])
