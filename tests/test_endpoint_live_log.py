"""An endpoint restarted without `python -u` (as os.execv does after a self-update) still logs line by line."""
import os
import select
import subprocess
import sys

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools')

CHILD = """
import sys, time
sys.path.insert(0, sys.argv.pop(1))
import link_endpoint
link_endpoint.list_audio_devices = lambda: (print('first line'), time.sleep(60))
sys.argv = ['link_endpoint.py', '--list-devices']
link_endpoint.main()
"""


def test_lines_reach_a_pipe_at_once_without_dash_u():
    env = {k: v for k, v in os.environ.items() if k != 'PYTHONUNBUFFERED'}
    child = subprocess.Popen([sys.executable, '-c', CHILD, TOOLS], stdout=subprocess.PIPE, env=env)
    try:
        ready, _, _ = select.select([child.stdout], [], [], 10)
        assert ready, 'the line stayed in the buffer'
        assert child.stdout.readline() == b'first line\n'
    finally:
        child.kill()
        child.wait()


if __name__ == '__main__':
    test_lines_reach_a_pipe_at_once_without_dash_u()
    print('PASS')
