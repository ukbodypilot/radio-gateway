#!/usr/bin/env python3
"""Display endpoints: listed apart from radios, never given audio plumbing."""
import json
import os
import socket
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'tests'), ROOT, os.path.join(ROOT, 'tools'),
                os.path.join(ROOT, 'tools', 'pi_panel')]
import _hwstubs  # noqa: F401,E402

import gateway_setup  # noqa: E402
import link_endpoint  # noqa: E402
import web_routes_get  # noqa: E402
from display_link_plugin import DisplayPlugin, read_panel_status  # noqa: E402
from gateway_link import AIOCPlugin, AudioPlugin, GatewayLinkClient, GatewayLinkServer  # noqa: E402

failures = []


def check(name, ok, detail=''):
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + ('' if ok else f'  {detail}'))
    if not ok:
        failures.append(name)


def wait_for(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


check('display plugin counts as a display', gateway_setup._is_display(DisplayPlugin.capabilities))
for cls in (AudioPlugin, AIOCPlugin):
    check(f'{cls.__name__} is not a display', not gateway_setup._is_display(cls.capabilities))
for cap in ('audio_rx', 'audio_tx', 'ptt'):
    check(f'claiming display with {cap} is treated as a radio',
          not gateway_setup._is_display({'display': True, cap: True}))

check('endpoint and gateway agree on the update file list',
      link_endpoint._UPDATE_FILES == web_routes_get._ENDPOINT_FILES)
dirs = [ROOT, os.path.join(ROOT, 'tools'), os.path.join(ROOT, 'tools', 'pi_panel'),
        os.path.join(ROOT, 'scripts')]
missing = [f for f in web_routes_get._ENDPOINT_FILES
           if not any(os.path.isfile(os.path.join(d, f)) for d in dirs)]
check('every update file exists where the gateway looks', not missing, missing)

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, 'status.json')
    check('no panel status file means not running', read_panel_status(path) == {'running': False})
    with open(path, 'w') as f:
        json.dump({'time': 1000.0, 'listening': 'sdr2'}, f)
    check('fresh panel status is reported',
          read_panel_status(path, now=1005.0).get('listening') == 'sdr2')
    check('stale panel status means not running',
          read_panel_status(path, now=1100.0) == {'running': False})

# A real link round trip against the gateway's own register callbacks
gw = types.SimpleNamespace(link_endpoints={}, link_displays={}, _link_last_status={},
                           _link_ptt_active={}, _link_tx_levels={}, config=None,
                           bus_manager=None, packet_plugin=None)
on_register, on_disconnect, on_ack, on_status = gateway_setup._make_link_callbacks(gw)
with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
server = GatewayLinkServer(port=port, on_register=on_register, on_disconnect=on_disconnect,
                           on_ack=on_ack, on_endpoint_status=on_status, bind='127.0.0.1')
server.start()
plugin = DisplayPlugin()
plugin.setup({})
client = GatewayLinkClient('127.0.0.1', port, 'desk', capabilities=plugin.capabilities,
                           plugin_name=plugin.name)
client.start()
try:
    check('display registers', wait_for(lambda: 'desk' in gw.link_displays), gw.link_displays)
    check('display gets no radio entry', not gw.link_endpoints)
    client.send_status(plugin.get_status())
    check('its status reaches the gateway',
          wait_for(lambda: 'panel' in gw._link_last_status.get('desk', {})), gw._link_last_status)
    client.stop()
    check('display is removed on disconnect',
          wait_for(lambda: 'desk' not in gw.link_displays), gw.link_displays)
finally:
    client.stop()
    server.stop()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
