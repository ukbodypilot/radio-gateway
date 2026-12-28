#!/usr/bin/env python3
"""LogWriter writes the log file from its own thread (2026-12 review).

Before: every print() did a locked write + flush of the log file on the
calling thread, including the seven prints in BusManager's realtime tick, so a
slow disk could stall audio. Now print() only appends to the ring buffer and a
queue; LogFileWriter drains the queue.
"""

import io
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from gateway_core import LogWriter  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


class SlowFile(io.StringIO):
    """A log file on a disk that takes 0.3 s per flush."""
    def __init__(self):
        super().__init__()
        self.gate = threading.Event()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        time.sleep(0.3)


out = io.StringIO()
f = SlowFile()
w = LogWriter(out, buffer_lines=100, log_file=f)
t0 = time.monotonic()
for i in range(20):
    w.write(f"line {i}\n")
took = time.monotonic() - t0
check("20 prints don't wait for the slow disk", took < 0.2, f"{took:.2f}s")
check("ring buffer has them at once", len(w.get_recent_lines(100)) == 20)
check("stdout got them at once", out.getvalue().count('line ') == 20)
w.close(timeout=5)
text = f.getvalue()
check("close() writes every queued line", all(f"line {i}\n" in text for i in range(20)), text[-80:])
check("lines stay in order", text.index('line 3\n') < text.index('line 17\n'))
check("queued lines are flushed in batches", f.flushes < 20, f.flushes)

# Full queue: drop and count instead of blocking the caller.
f2 = SlowFile()
w2 = LogWriter(io.StringIO(), buffer_lines=10, log_file=f2)
import queue  # noqa: E402
w2._file_q = queue.Queue(maxsize=3)
t0 = time.monotonic()
for i in range(50):
    w2.write(f"x{i}\n")
check("a backed-up writer never blocks print()", time.monotonic() - t0 < 0.3)
w2.close(timeout=10)
check("dropped lines are counted in the file", 'lines not written' in f2.getvalue(), f2.getvalue()[:200])

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
