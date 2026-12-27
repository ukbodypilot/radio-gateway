#!/usr/bin/env python3
"""Hold-to-talk for the D75, KV4P, link endpoints and the TH-9800.

Pages key only while the button is held and re-send the key once a second.
Gateway side (web_routes_radio): the press keys once, a keepalive only
re-arms the dead-man (so a time-out mid-hold is never undone by the next
keepalive), a release unkeys, and silence for _HoldTimer.TIMEOUT unkeys.
Before this, D75, KV4P and the endpoint buttons were toggles, so a stray tap
on a phone latched a transmitter until the time-out.
"""

import io
import json
import os
import sys
import threading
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


    # Messages that arrive late or out of order must never key the radio.

    def test_keepalive_after_the_release_does_not_key(self):
        self.hold(state=True)
        self.hold(state=False)
        r = self.hold(state=True, keepalive=True)
        self.assertFalse(r['ok'])
        self.assertFalse(r['ptt'])
        self.assertEqual(self.link.keys(), [True, False])

    def test_keepalive_after_a_network_stall_does_not_key(self):
        self.hold(state=True)
        self.assertTrue(_wait_for(lambda: self.link.keys() == [True, False]))
        self.assertFalse(self.hold(state=True, keepalive=True)['ok'])
        self.assertEqual(self.link.keys(), [True, False])

    def test_press_that_arrives_after_its_own_release_does_not_key(self):
        self.hold(state=False, hold='tap1')
        self.assertFalse(self.hold(state=True, hold='tap1')['ok'])
        self.assertNotIn(True, self.link.keys())
        self.assertTrue(self.hold(state=True, hold='tap2')['ok'])     # the next press works
        self.assertIn(True, self.link.keys())

    def test_refused_key_is_reported_and_not_held(self):
        self.link.send_command_to = lambda ep, cmd: False      # the time-out withholds it
        r = self.hold(state=True)
        self.assertFalse(r['ok'])
        self.assertFalse(r['ptt'])
        self.assertIn('time-out', r['error'])
        self.assertFalse(wr._link_hold.held('D75'))

    def test_release_during_a_slow_key_up_is_sent_after_it(self):
        send = self.link.send_command_to

        def slow(ep, cmd):
            if cmd['state']:
                time.sleep(0.15)
            return send(ep, cmd)
        self.link.send_command_to = slow
        t = threading.Thread(target=self.hold, kwargs={'state': True, 'hold': 'a'})
        t.start()
        time.sleep(0.05)
        self.hold(state=False, hold='a')
        t.join()
        self.assertEqual(self.link.keys(), [True, False])


class TH9800Hold(unittest.TestCase):
    """MIC_PTT_HOLD through the real /catcmd handler."""

    def setUp(self):
        wr._th9800_hold = wr._HoldTimer('TH-9800')
        wr._th9800_hold.TIMEOUT = 0.3
        self.keys = []
        test = self

        class Radio:
            _ptt_active = False

            def execute(self, cmd):
                test.keys.append(cmd['state'])
                self._ptt_active = cmd['state']
                return {'ok': True}

            def ptt_view(self):
                return {'on': self._ptt_active}
        self.gw = types.SimpleNamespace(th9800_plugin=Radio(), cat_client=None)

    def tearDown(self):
        wr._th9800_hold.cancel('th9800')

    def post(self, **data):
        body = json.dumps({'cmd': 'MIC_PTT_HOLD', **data}).encode()
        out = io.BytesIO()
        h = types.SimpleNamespace(
            headers={'Content-Length': str(len(body))}, rfile=io.BytesIO(body), wfile=out,
            send_response=lambda *a: None, send_header=lambda *a: None, end_headers=lambda: None)
        wr.handle_catcmd(h, types.SimpleNamespace(gateway=self.gw))
        return json.loads(out.getvalue())

    def test_press_keepalive_release_then_a_late_keepalive(self):
        self.assertEqual(self.post(state=True, hold='a')['ptt'], {'on': True})
        self.assertTrue(self.post(state=True, keepalive=True, hold='a')['ok'])
        self.assertEqual(self.post(state=False, hold='a')['ptt'], {'on': False})
        self.assertFalse(self.post(state=True, keepalive=True, hold='a')['ok'])
        self.assertEqual(self.keys, [True, False])

    def test_silence_unkeys(self):
        self.post(state=True, hold='a')
        self.assertTrue(_wait_for(lambda: self.keys == [True, False]))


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
