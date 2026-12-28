#!/usr/bin/env python3
"""Transmit buttons on the Operate page take two taps on a touch screen.

A scroll that ends on a soundboard, TTS, CW or Sample button used to put
it on the air. armedTap() (operate.js) arms on the first tap and sends on
the second; a mouse still sends on one click. This runs operate.js in node
with a small stand-in DOM.
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = os.path.join(ROOT, 'web_pages')
FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + str(detail) if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


html = open(os.path.join(PAGES, 'dash_operate.html')).read()
js = open(os.path.join(PAGES, 'operate.js')).read()

print("1. the transmit buttons go through armedTap")
for btn in ('btn-tts-send', 'btn-cw-send', 'fart-rip'):
    tag = html[html.rfind('<button', 0, html.index(f'id="{btn}"')):html.index('>', html.index(f'id="{btn}"'))]
    check(f'{btn} uses armedTap', 'armedTap(this' in tag, tag)
check('soundboard slots use armedTap', "onclick=\"armedTap(this, sendKey.bind(null," in js)

print("\n2. armedTap behaves (node, stand-in DOM)")
NODE = shutil.which('node')
if not NODE:
    print("  SKIP  node not installed")
else:
    harness = r'''
var listeners = {}, timers = [], all = [];
function Btn() { var b = {dataset: {}, cls: {}, classList: {
    add: function(c){ b.cls[c] = 1; }, remove: function(c){ delete b.cls[c]; } },
    contains: function(t){ return t === b; }}; all.push(b); return b; }
var coarse = true;
global.window = {matchMedia: function(){ return {matches: coarse}; }};
global.document = {addEventListener: function(ev, fn){ (listeners[ev] = listeners[ev] || []).push(fn); },
    querySelectorAll: function(){ return all.filter(function(b){ return b.dataset.armed === '1'; }); },
    getElementById: function(){ return null; }};
global.setTimeout = function(fn){ timers.push(fn); return timers.length; };
global.clearTimeout = function(){};
global.fetch = function(){ return {then: function(){ return {catch: function(){}}; }}; };
eval(require('fs').readFileSync(process.argv[2], 'utf8'));
function click(b, fn){ (listeners.click || []).forEach(function(l){ l({target: b}); }); armedTap(b, fn); }
var sent = 0, inc = function(){ sent++; }, out = {};
var a = Btn(), b = Btn();
click(a, inc); out.first_tap_sends = sent; out.armed = a.dataset.armed === '1' && !!a.cls.armed;
click(a, inc); out.second_tap_sends = sent; out.disarmed_after = !a.dataset.armed && !a.cls.armed;
click(a, inc); click(b, inc); out.other_button_disarms = !a.dataset.armed && b.dataset.armed === '1' && sent === 1;
(listeners.click || []).forEach(function(l){ l({target: {}}); }); out.tap_elsewhere_disarms = !b.dataset.armed;
click(a, inc); timers[timers.length - 1](); out.timeout_disarms = !a.dataset.armed;
coarse = false; var before = sent; click(a, inc); out.mouse_sends_at_once = sent === before + 1 && !a.dataset.armed;
console.log(JSON.stringify(out));
'''
    import json
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        hp = os.path.join(d, 'h.js')
        open(hp, 'w').write(harness)
        r = subprocess.run([NODE, hp, os.path.join(PAGES, 'operate.js')], capture_output=True, text=True, timeout=60)
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        out = {}
    check('harness ran', bool(out), (r.stderr or r.stdout)[-400:])
    check('first tap only arms', out.get('first_tap_sends') == 0 and out.get('armed'), out)
    check('second tap sends and disarms', out.get('second_tap_sends') == 1 and out.get('disarmed_after'), out)
    check('arming another button disarms the first', out.get('other_button_disarms'), out)
    check('a tap elsewhere disarms', out.get('tap_elsewhere_disarms'), out)
    check('waiting disarms', out.get('timeout_disarms'), out)
    check('a mouse click sends at once', out.get('mouse_sends_at_once'), out)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
