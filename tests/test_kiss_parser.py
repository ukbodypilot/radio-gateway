#!/usr/bin/env python3
"""KISS framing, AX.25 addresses and the APRS parsers (packet/kiss.py).

Packets come from anyone in RF range, so the parsers see odd input every
day. Expected values here are worked out from the KISS and APRS specs,
not taken from the code's own output.
"""
import collections
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _hwstubs  # noqa: E402,F401
from packet.kiss import KissDecoder, _KISSMixin, FEND, FESC, TFEND, TFESC  # noqa: E402

FAIL = []


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + str(detail) if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def near(a, b, tol=1e-4):
    return a is not None and abs(a - b) < tol


def kiss(payload, port_cmd=0x00):
    body = bytearray([port_cmd])
    for b in payload:
        body += bytes([FESC, TFEND]) if b == FEND else bytes([FESC, TFESC]) if b == FESC else bytes([b])
    return bytes([FEND]) + bytes(body) + bytes([FEND])


print("1. KISS framing")
d = KissDecoder()
check('one frame', d.feed(kiss(b'hello')) == [(0, b'hello')])
raw = bytes([0x01, FEND, 0x02, FESC, 0x03])
check('FEND and FESC inside the payload come back as themselves',
      KissDecoder().feed(kiss(raw)) == [(0, raw)], KissDecoder().feed(kiss(raw)))
stream = kiss(b'abc') + kiss(raw, port_cmd=0x10) + kiss(b'x', port_cmd=0x06)
d, got = KissDecoder(), []
for i in range(len(stream)):            # one byte at a time, escapes split too
    got += d.feed(stream[i:i + 1])
check('same frames however the stream is split', got == [(0, b'abc'), (0x10, raw), (0x06, b'x')], got)
check('back-to-back FENDs make no empty frames', KissDecoder().feed(bytes([FEND] * 5)) == [])
check('bytes before the first FEND are ignored', KissDecoder().feed(b'junk' + kiss(b'ok')) == [(0, b'ok')])


def addr(call, ssid=0, last=False, h=False):
    c = call.ljust(6)[:6]
    return bytes(ord(ch) << 1 for ch in c) + bytes([0x60 | (ssid << 1) | (0x80 if h else 0) | (1 if last else 0)])


def plugin(mode='aprs'):
    p = _KISSMixin.__new__(_KISSMixin)
    p._mode = mode
    p._packet_count = 0
    p._aprs_stations = {}
    p._decoded_packets = collections.deque(maxlen=50)
    p._gateway = None
    p._handle_bbs_packet = lambda src, info: None
    return p


print("\n2. AX.25 addresses and path")
p = plugin()
frame = (addr('APRS') + addr('N0CALL', 7) + addr('WIDE1', 1, h=True) + addr('WIDE2', 1, last=True)
         + b'\x03\xf0' + b'>status text')
p._handle_ax25_frame(frame)
pkt = p._decoded_packets[-1] if p._decoded_packets else {}
check('source with SSID', pkt.get('src') == 'N0CALL-7', pkt)
check('destination', pkt.get('dst') == 'APRS', pkt)
check('path, used hop starred', pkt.get('path') == 'WIDE1-1*,WIDE2-1', pkt)
check('station recorded as status', p._aprs_stations.get('N0CALL-7', {}).get('type') == 'status')
check('the digi that relayed it is listed', 'WIDE1-1' in p._aprs_stations)
p._handle_ax25_frame(b'\x00' * 5)
check('a runt frame is dropped', len(p._decoded_packets) == 1)

print("\n3. APRS positions")
lat, lon, sym, com, kind = _KISSMixin._parse_position('!4903.50N/07201.75W-Test 001')
check('uncompressed', near(lat, 49 + 3.5 / 60) and near(lon, -(72 + 1.75 / 60)) and sym == '/-'
      and com == 'Test 001' and kind == 'position', (lat, lon, sym, com, kind))
lat, lon, *_ = _KISSMixin._parse_position('@092345z4903.50S/07201.75E>')
check('with timestamp, south and east', near(lat, -(49 + 3.5 / 60)) and near(lon, 72 + 1.75 / 60), (lat, lon))
lat, lon, sym, _, kind = _KISSMixin._parse_position('=/5L!!<*e7>7P[')
check('compressed (APRS101 example: 49.5, -72.75)', near(lat, 49.5) and near(lon, -72.75) and sym == '/>'
      and kind == 'position', (lat, lon, sym, kind))
lat, lon, sym, _, kind = _KISSMixin._parse_position('!\\5L!!<*e7>7P[')
check('compressed with the alternate table', near(lat, 49.5) and sym == '\\>', (lat, sym))
check('letters that are not base 91 are not a compressed position',
      _KISSMixin._parse_position('!Hello there, world')[4] == 'unknown')
check('garbage is unknown, not an exception', _KISSMixin._parse_position('!zzzz')[4] == 'unknown')
lat, lon, sym, com, kind = _KISSMixin._parse_object(';LEADER   *092345z4903.50N/07201.75W>088/036')
check('object', near(lat, 49 + 3.5 / 60) and near(lon, -(72 + 1.75 / 60)) and sym == '/>'
      and com == '088/036' and kind == 'object', (lat, lon, sym, com))

print("\n4. Mic-E")
# 33 25.64 N, 112 07.74 W, +100 offset: digits 3 3 2 5 6 4 with N, offset and
# W flags on the last three (P-Y = custom 0-9). Info from APRS101's example.
lat, lon, sym, com = _KISSMixin._parse_mice('332UVT', b'`(_fn"Oj/')
check('position', near(lat, 33 + 25.64 / 60) and near(lon, -(112 + 7.74 / 60)), (lat, lon))
check('symbol', sym == '/j', sym)
lat, *_ = _KISSMixin._parse_mice('33', b'`(_fn"Oj/')
check('short destination is no position', lat is None)
check('Kenwood code and telemetry stripped from the comment',
      _KISSMixin._clean_mice_comment('`"4T}Hello |!!#!|') == 'Hello')

print("\n5. weather")
wx = _KISSMixin._parse_weather('220/004g005t077r000p000P000h50b09900')
check('decoded', wx == 'wind 220/004mph gust 005mph temp 077F rain/1h 000 rain/24h 000 rain/mid 000 hum 50% '
      'baro 990.0mb', wx)
check('a course/speed comment is not weather', _KISSMixin._parse_weather('088/036/A=001234') is None)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
