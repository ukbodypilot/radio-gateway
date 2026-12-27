"""rate_match in the rtl_airband patch: a backlog must not end in an underflow.

Compiles the real rm_step() out of tools/rtl_airband/0001-radio-gateway-fixes.patch
and runs it against a simple buffer model. Live case 2026-12-25: a 370 ms backlog
at the start was worked off, then the buffer ran dry four times 10-16 min later,
because 1000 ppm (2 samples per batch) was asked for and only 1 can be applied.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PATCH = Path(__file__).resolve().parent.parent / 'tools/rtl_airband/0001-radio-gateway-fixes.patch'

MAIN = r'''
int main(int, char** v) {
    double clock_ppm = atof(v[1]), jump_ms = atof(v[2]), level = 94, lowest = 1e9, debt = 0;
    pulse_data p;
    std::mt19937 g(1);
    std::normal_distribution<> noise(0, 15);
    for (long k = 0; k < 2 * 3600 * 8; k++) {  // 2 h, 8 batches/s
        if (k == 20 * 8) level += jump_ms;
        p.latency_ms = fmax(0, level + noise(g));
        int d = rm_step(&p, WAVE_BATCH);
        level = fmax(0, level + clock_ppm * 1e-3 / 8 + d * 1000.0 / WAVE_RATE);
        if (k > 20 * 8) { lowest = fmin(lowest, level); debt = fmax(debt, fabs(p.rm_acc)); }
    }
    printf("%f %f %f\n", lowest, level - p.rm_target_ms, debt);
}
'''


def build(d):
    """Compile the simulator in directory d and return a function that runs it."""
    pulse = re.search(r'^diff --git a/src/pulse\.cpp.*?(?=^diff --git )', PATCH.read_text(), re.S | re.M).group(0)
    added = '\n'.join(line[1:] for line in pulse.splitlines() if line.startswith('+') and not line.startswith('+++'))
    consts = '\n'.join(re.findall(r'^#define RM_.*$', added, re.M))
    step = re.search(r'^static int rm_step\(.*?^}$', added, re.S | re.M).group(0)
    (d / 'sim.cpp').write_text(
        '#include <cmath>\n#include <cstdio>\n#include <cstdlib>\n#include <random>\n'
        '#define WAVE_RATE 16000\n#define WAVE_BATCH (WAVE_RATE / 8)\n'
        'struct pulse_data { float latency_ms = -1; long rm_batches = 0, rm_inserted = 0, rm_dropped = 0;\n'
        '  double rm_ema_ms = 0, rm_target_ms = 0, rm_acc = 0, rm_ppm = 0, rm_i_ppm = 0; };\n'
        + consts + '\n' + step + MAIN)
    subprocess.run(['g++', '-O2', '-o', str(d / 'sim'), str(d / 'sim.cpp')], check=True)
    return lambda *a: map(float, subprocess.check_output([str(d / 'sim'), *map(str, a)], text=True).split())


def main():
    if not shutil.which('g++'):
        print('SKIP: g++ not installed')
        return 0
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        sim = build(Path(tmp))
        for jump_ms in (0, 280, 930):
            for clock_ppm in (-160, -118, 0, 160):
                lowest, final_error, debt = sim(clock_ppm, jump_ms)
                problems = []
                if not lowest > 60:
                    problems.append('buffer ran (nearly) dry after the backlog')
                if not abs(final_error) < 5:
                    problems.append('did not settle on the target')
                if not debt <= 1:
                    problems.append('correction was asked for that cannot be applied')
                failed += bool(problems)
                print(f"{'FAIL' if problems else 'PASS'}  clock {clock_ppm} ppm, backlog {jump_ms} ms: "
                      f"lowest {lowest:.0f} ms, final error {final_error:.1f} ms, debt {debt:.2f}"
                      + ''.join(f'\n      {p}' for p in problems))
    print(f"\n{12 - failed}/12 passed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
