#!/usr/bin/env python3
"""plugin_loader imports plugins once, as plugins.<name>, and picks the
module's own class.

Pins: a plugin gateway_setup already made is not imported again (th9800 and
sdr used to load twice, as `th9800` and `plugins.th9800`); plugins/ is no
longer put first on sys.path (plugins/packet.py shadowed the packet/
package); usrp2 gets Usrp2Plugin by PLUGIN_CLASS, not by alphabetical luck
over the UsrpPlugin it imports.
"""
import importlib
import os
import sys
import types

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_here))
sys.path.insert(0, _here)
import _hwstubs  # noqa: E402,F401
from _cfg import stub_config  # noqa: E402
import plugin_loader as pl  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


cfg = stub_config(ENABLE_USRP=False, ENABLE_USRP2=False, ENABLE_PACKET=False)
gw = types.SimpleNamespace(th9800_plugin=object(), sdr_plugin=object(), packet_plugin=None, config=cfg)
path_before = list(sys.path)
loaded = pl.discover_plugins(cfg, gw)
check("nothing enabled, nothing loaded", loaded == {}, loaded)
check("plugins already made are not imported again",
      'th9800' not in sys.modules and 'plugins.th9800' not in sys.modules
      and 'sdr' not in sys.modules and 'plugins.sdr' not in sys.modules)
check("sys.path is left alone", sys.path == path_before)
check("the packet/ package is the real one",
      importlib.import_module('packet.kiss').__file__.endswith(os.path.join('packet', 'kiss.py')))
usrp2 = importlib.import_module('plugins.usrp2')
check("usrp2 picks its own class", pl._plugin_class(usrp2).__name__ == 'Usrp2Plugin')
check("usrp picks UsrpPlugin",
      pl._plugin_class(importlib.import_module('plugins.usrp')).__name__ == 'UsrpPlugin')
check("one copy of usrp", 'usrp' not in sys.modules, [m for m in sys.modules if 'usrp' in m])

print("\nALL PASS" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
