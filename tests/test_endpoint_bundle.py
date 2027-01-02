#!/usr/bin/env python3
"""The endpoint self-update bundle stands on its own.

Endpoints get only the files in web_routes_updates._ENDPOINT_FILES. A
deployed endpoint drops bundle entries it doesn't know, so that list can't
grow, and gateway_link.py must import with nothing from the gateway beside
it (the server half lives in link_server.py, which never ships).
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import web_routes_updates as wru  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + str(detail) if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


print("1. the bundle lists have not grown")
check("endpoint list is the five files deployed endpoints know",
      wru._ENDPOINT_FILES == ['gateway_link.py', 'link_endpoint.py', 'log_shipper.py',
                              'd75_link_plugin.py', 'remote_bt_proxy.py'], wru._ENDPOINT_FILES)
check("display list is the three files deployed displays know",
      wru._DISPLAY_FILES == ['display_link_plugin.py', 'rgpanel.py', 'listen.py'], wru._DISPLAY_FILES)

print("\n2. gateway_link.py and log_shipper.py import with only the bundle beside them")
with tempfile.TemporaryDirectory() as d:
    for f in wru._ENDPOINT_FILES:
        src = os.path.join(ROOT, f) if os.path.exists(os.path.join(ROOT, f)) else os.path.join(ROOT, 'tools', f)
        shutil.copy(src, d)
    code = (f"import sys; sys.path.insert(0, {d!r}); import gateway_link, log_shipper; "
            "print('LEAK' if {'link_server', 'log_util'} & set(sys.modules) else 'OK', "
            "hasattr(gateway_link, 'GatewayLinkClient'), hasattr(gateway_link, 'GatewayLinkServer'))")
    r = subprocess.run([sys.executable, '-I', '-c', code], cwd=d, capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    check("imports", r.returncode == 0, (r.stderr or out)[-400:])
    check("pulls in nothing from the gateway", out.startswith('OK'), out)
    check("has the client, not the server", out.endswith('True False'), out)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
