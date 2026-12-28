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

# Endpoint plugins must load beside an older gateway_link.py (before the
# EndpointPlugin name): a stray copy in tools/ stopped the KV4P endpoint.
old = types.ModuleType('gateway_link')
old.RadioPlugin = type('RadioPlugin', (), {})
real = sys.modules.pop('gateway_link', None)
sys.modules['gateway_link'] = old
sys.path.insert(0, os.path.join(os.path.dirname(_here), 'tools'))
try:
    kv4p = importlib.import_module('kv4p_link_plugin')
    check("kv4p loads with an older gateway_link", issubclass(kv4p.KV4PPlugin, old.RadioPlugin))
except ImportError as e:
    check("kv4p loads with an older gateway_link", False, e)
finally:
    sys.modules.pop('gateway_link')
    if real:
        sys.modules['gateway_link'] = real

# The second AllStar node is its own config section. (Its setup() once used
# a name that only existed on a fallback path, and the node never started.)
sys.path.insert(0, _here)
from _cfg import stub_config  # noqa: E402
usrp_mod = importlib.import_module('plugins.usrp')


class _NoSocket:
    def __init__(self, *a, **k):
        raise OSError('test: no sockets')


_real_socket = usrp_mod.socket.socket
usrp_mod.socket.socket = _NoSocket
try:
    cfg = stub_config(USRP_NODE='11111', USRP_LISTEN_PORT=34001, USRP_AMI_USER='one',
                      USRP2_NODE='683971', USRP2_LISTEN_PORT=34002, USRP2_AMI_USER='two',
                      USRP2_REMOTE_HOST='10.0.0.2', USRP2_AMI_HOST='')
    p2 = usrp2.Usrp2Plugin()
    p2.setup(cfg, gateway=None)
    check("usrp2 reads USRP2_* keys", (p2.node, p2.listen_port, p2.ami_user) == ('683971', 34002, 'two'),
          (p2.node, p2.listen_port, p2.ami_user))
    check("usrp2's AMI host defaults to its own remote host", p2.ami_host == '10.0.0.2')
    check("usrp2 keeps its own state files in the repo folder",
          p2._recent_path == os.path.join(os.path.dirname(_here), 'usrp2_recent.json')
          and p2._desired_path == os.path.join(os.path.dirname(_here), 'usrp2_desired.json'))
    p1 = usrp_mod.UsrpPlugin()
    p1.setup(cfg, gateway=None)
    check("usrp still reads USRP_* keys", (p1.node, p1.ami_user) == ('11111', 'one'))
    check("routes: /usrp with the node list, /usrp2 without",
          [r[0] for r in p1.web_routes()] == ['/usrp', '/usrp/status', '/usrp/control', '/usrp/nodes']
          and [r[0] for r in p2.web_routes()] == ['/usrp2', '/usrp2/status', '/usrp2/control'])
    html = p2._render_panel()
    check("usrp2's panel fetches /usrp2", "'/usrp2/status'" in html and "'/usrp/status'" not in html)
finally:
    usrp_mod.socket.socket = _real_socket

print("\nALL PASS" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
