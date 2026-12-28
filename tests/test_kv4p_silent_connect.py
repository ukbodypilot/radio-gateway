"""A KV4P that doesn't answer when its port is opened (2026-12-28).

After a replug the board sent no HELLO. The library then assumes 1.x firmware,
and the plugin reported "connected" on a radio that never sent audio again.
"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'tests'), ROOT, os.path.join(ROOT, 'tools')]
import _hwstubs  # noqa: E402,F401
import kv4p_link_plugin as mod  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail and not ok else ''))


answers, opened, closed = [], [], []


class FakeRadio:
    def __init__(self, port):
        self.protocol, self._running, self.stats = None, True, {}

    def open(self, handshake_timeout=20):
        kind = answers.pop(0)
        opened.append(kind)
        self.protocol = 2 if kind == 'v2' else 1
        return types.SimpleNamespace(is_valid=kind != 'silent', firmware_version=18,
                                     rf_module_type=types.SimpleNamespace(name='SA818_VHF'))

    def close(self):
        self._running = False
        closed.append(1)

    def __getattr__(self, name):
        return lambda *a, **k: None


pkg, radio, proto = (types.ModuleType(n) for n in ('kv4p', 'kv4p.radio', 'kv4p.protocol'))
radio.KV4PRadio = FakeRadio
proto.FiltersConfig = lambda **k: None
sys.modules.update({'kv4p': pkg, 'kv4p.radio': radio, 'kv4p.protocol': proto})
mod.time = types.SimpleNamespace(**{**vars(mod.time), 'sleep': lambda s: None})


def plugin():
    p = mod.KV4PPlugin()
    p._cfg_dict = {}
    p._apply_group = lambda: None
    p._validate_freq = lambda f: None
    closed.clear()
    return p


p = plugin()
answers[:] = ['v2', 'silent', 'silent', 'silent', 'silent', 'v2']
check('a 2.x board connects', p._connect_radio() and p._connected)
got = [p._connect_radio() for _ in range(4)]
check('silent after that: never "connected", port released each time',
      got == [False] * 4 and not p._connected and len(closed) == 4, (got, len(closed)))
check('connected again once it answers', p._connect_radio() and p._connected and p._silent_opens == 0)

p = plugin()
answers[:] = ['silent', 'v2']
check('silent at start-up, then answers: connected as 2.x',
      [p._connect_radio(), p._connect_radio()] == [False, True] and p._radio.protocol == 2)

p = plugin()
answers[:] = ['silent'] * 3
check('a board never heard as 2.x is accepted as a silent 1.x one on the third try',
      [p._connect_radio() for _ in range(3)] == [False, False, True])

p = plugin()
answers[:] = ['v1']
check('a 1.x board that answers connects at once', p._connect_radio())
print('FAIL' if failed else 'PASS')
sys.exit(1 if failed else 0)
