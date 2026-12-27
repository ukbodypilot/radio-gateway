#!/usr/bin/env python3
"""Hold-to-talk for the D75, KV4P, link endpoints and the TH-9800.

Pages key only while the button is held and re-send the key once a second.
Gateway side (web_routes_radio): the press keys once, a keepalive only
re-arms the dead-man (so a time-out mid-hold is never undone by the next
keepalive), a release unkeys, and silence for _HoldTimer.TIMEOUT unkeys.
Before this, D75, KV4P and the endpoint buttons were toggles, so a stray tap
on a phone latched a transmitter until the time-out.
"""

import os
import sys
import time
import types
import unittest

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_here))
sys.path.insert(0, _here)
import _hwstubs  # noqa: E402,F401
import web_routes_radio as wr  # noqa: E402


class FakeLink:
    def __init__(self):
        self.sent = []

    def send_command_to(self, ep, cmd):
        self.sent.append((ep, dict(cmd)))
        return True

    def keys(self):
        return [c['state'] for _, c in self.sent if c.get('cmd') == 'ptt']


def _wait_for(pred, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class LinkHold(unittest.TestCase):

    def setUp(self):
        wr._link_hold = wr._HoldTimer('Link')
        wr._link_hold.TIMEOUT = 0.3
        self.gw = types.SimpleNamespace(_link_ptt_active={})
        self.link = FakeLink()

    def tearDown(self):
        wr._link_hold.cancel('D75')

    def hold(self, **data):
        return wr._link_ptt_hold(self.gw, self.link, 'D75', data)

    def test_press_keys_once_and_keepalives_do_not_rekey(self):
        self.assertTrue(self.hold(state=True)['ptt'])
        for _ in range(3):
            time.sleep(0.1)
            self.hold(state=True, keepalive=True)
        self.assertEqual(self.link.keys(), [True])

    def test_release_unkeys_and_stops_the_dead_man(self):
        self.hold(state=True)
        r = self.hold(state=False)
        self.assertFalse(r['ptt'])
        self.assertEqual(self.link.keys(), [True, False])
        time.sleep(0.5)
        self.assertEqual(self.link.keys(), [True, False])   # no second release

    def test_silence_unkeys(self):
        self.hold(state=True)
        self.assertTrue(_wait_for(lambda: self.link.keys() == [True, False]))

    def test_keepalives_hold_past_the_timeout(self):
        self.hold(state=True)
        for _ in range(6):                 # 0.6 s, twice the dead-man
            time.sleep(0.1)
            self.hold(state=True, keepalive=True)
        self.assertEqual(self.link.keys(), [True])

    def test_a_timed_out_key_is_not_rekeyed_by_a_keepalive(self):
        self.hold(state=True)
        self.gw._link_ptt_active['D75'] = False    # the time-out unkeyed it
        self.hold(state=True, keepalive=True)
        self.assertEqual(self.link.keys(), [True])


class GenericRelease(unittest.TestCase):

    def test_custom_release_runs_on_expiry(self):
        t = wr._HoldTimer('TH-9800')
        t.TIMEOUT = 0.2
        done = []
        t.arm(None, 'th9800', release=lambda: done.append(1))
        self.assertTrue(t.held('th9800'))
        self.assertTrue(_wait_for(lambda: done == [1]))
        self.assertFalse(t.held('th9800'))

    def test_cancel_prevents_release(self):
        t = wr._HoldTimer('TH-9800')
        t.TIMEOUT = 0.2
        done = []
        t.arm(None, 'th9800', release=lambda: done.append(1))
        self.assertTrue(t.cancel('th9800'))
        time.sleep(0.4)
        self.assertEqual(done, [])


class Pages(unittest.TestCase):
    """Every transmit button on these pages is hold-to-talk."""

    def read(self, name):
        with open(os.path.join(os.path.dirname(_here), 'web_pages', name)) as f:
            return f.read()

    def test_no_toggle_ptt_left(self):
        self.assertNotIn("d75cmd('ptt')", self.read('d75.html'))
        self.assertNotIn('data-cmd="ptt"', self.read('kv4p.html'))
        self.assertNotIn('linkPttToggle', self.read('dash_endpoints.html'))
        self.assertNotIn('togglePTT', self.read('radio.html'))
        for page in ('d75.html', 'kv4p.html', 'dash_endpoints.html', 'radio.html'):
            self.assertIn('holdToTalk(', self.read(page), page)
        self.assertIn('function holdToTalk(', self.read('common.js'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
