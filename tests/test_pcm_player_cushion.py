"""The browser PCM player fills its 200 ms cushion again after every pause.

Runs the worklet that shell.js builds, in node, with audio arriving unevenly.
"""
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if not shutil.which('node'):
    print('SKIP: node is not installed')
    sys.exit(0)
js = open(os.path.join(ROOT, 'web_pages', 'shell.js')).read()
consts = '\n'.join(re.findall(r'^  var PCM_[A-Z_]+ = \d+;', js, re.M))
code = re.search(r"^    (var workletCode = '.*';)$", js, re.M)[1]
prog = consts + '\n' + code + r"""
let P, gaps = 0; class AudioWorkletProcessor { constructor() { this.port = {postMessage: g => { gaps = g; }}; } }
new Function('AudioWorkletProcessor', 'registerProcessor', workletCode)(AudioWorkletProcessor, (n, c) => { P = c; });
function run(overs) {                 // overs: [start s, chunks]; every 5th chunk is 90 ms late
  const p = new P(), arr = [], res = [];
  for (const [t, n] of overs) for (let i = 0; i < n; i++) arr.push(t + i * 0.05 + (i % 5 == 4 ? 0.09 : 0));
  let a = 0;
  const heard = [];
  for (let k = 0; k * 128 / 48000 < 12; k++) {
    const T = k * 128 / 48000; globalThis.currentTime = T;
    while (a < arr.length && arr[a] <= T) { p.port.onmessage({data: new Float32Array(2400).fill(1)}); a++; }
    const o = new Float32Array(128); p.process([], [[o]]); heard.push(o);
  }
  for (const [t, n] of overs) {
    const s = [].concat(...heard.slice(Math.floor(t * 375), Math.floor((t + n * 0.05 + 0.6) * 375)).map(x => Array.from(x)));
    const b = s.indexOf(1), e = s.lastIndexOf(1);
    let holes = 0; for (let i = b; i <= e && b >= 0; i++) if (s[i] == 0 && s[i - 1] == 1) holes++;
    res.push([holes, s.filter(x => x).length / 2400, b / 48]);
  }
  return res;
}
const r = run([[0.5, 40], [4, 40], [8, 2]]), quiet = gaps;
run([[0.5, 20], [1.75, 20]]);      // 250 ms missing in the middle
console.log(JSON.stringify([...r, quiet, gaps]));
"""
r = subprocess.run(['node', '-e', prog], capture_output=True, text=True, timeout=60)
if r.returncode:
    print(r.stderr)
    sys.exit(1)
import json  # noqa: E402
first, second, short, quiet, gaps = json.loads(r.stdout)
bad = 0
for name, ok in (('first over: no holes, all 40 chunks', first[0] == 0 and first[1] == 40),
                 ('an over after a pause: no holes, all 40 chunks', second[0] == 0 and second[1] == 40),
                 ('a 0.1 s over is still played', short[1] == 2 and short[2] < 400),
                 ('pauses are not counted as gaps', quiet == 0), ('a real gap is counted', gaps == 1)):
    print(('PASS ' if ok else 'FAIL ') + name)
    bad += not ok
print(first, second, short, quiet, gaps)
sys.exit(1 if bad else 0)
