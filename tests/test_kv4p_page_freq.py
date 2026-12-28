#!/usr/bin/env python3
"""Setting a KV4P frequency from its page: RX leaves a separate TX alone."""

import io
import json
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _hwstubs  # noqa: E402,F401
from _gw import stub_gateway  # noqa: E402
import web_routes_radio as routes  # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


def send(cmd, args, rx, tx):
    sent = []
    gw = stub_gateway(
        link_endpoints={'kv4p-v': types.SimpleNamespace(server_connected=True)},
        link_server=types.SimpleNamespace(send_command_to=lambda n, c: sent.append(c) or True),
        _link_last_status={'kv4p-v': {'frequency': rx, 'tx_frequency': tx}})
    body = json.dumps({'cmd': cmd, 'args': args, 'instance': 'vhf'}).encode()
    h = types.SimpleNamespace(headers={'Content-Length': str(len(body))}, rfile=io.BytesIO(body),
                              wfile=io.BytesIO(), send_response=lambda *a: None,
                              send_header=lambda *a: None, end_headers=lambda: None)
    routes.handle_kv4pcmd(h, types.SimpleNamespace(gateway=gw))
    return sent


r = send('freq', '147.435', '146.400000', '146.400000')
check("RX alone: TX follows", r == [{'cmd': 'freq', 'frequency': 147.435}], r)
r = send('freq', '147.435', '146.520000', '146.400000')
check("RX with a separate TX: TX stays", r == [{'cmd': 'freq', 'frequency': 147.435, 'tx_frequency': 146.4}], r)
r = send('txfreq', '146.400', '147.435000', '147.435000')
check("TX alone: the radio keeps its RX", r == [{'cmd': 'freq', 'tx_frequency': 146.4}], r)
r = send('freq', '', '146.4', '146.4')
check("an empty box sends nothing", r == [], r)

page = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'web_pages', 'kv4p.html'), encoding='utf-8').read()
check("the poll leaves a typed value alone", 'el === af || el.dataset.typed' in page)

print(f"\n{'FAIL' if failed else 'PASS'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
