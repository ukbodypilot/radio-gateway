#!/usr/bin/env python3
"""IC-7100 hold-to-talk: the radio is never left keyed by a closed page, a
dead gateway or a lost CI-V reply.

Endpoint side: IC7100Plugin._cmd_ptt with hold/keepalive and the hold
watchdog. Gateway side: web_routes_radio's 'ptt_hold' command and _HoldTimer.
Ported from ic7100-remote's tests/test_ptt_safety.py (v0.4.0).
"""

import os
import sys
import threading
import time
import unittest
from unittest import mock

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.dirname(_here)
sys.path.insert(0, _root)
sys.path.insert(0, os.path.join(_root, 'tools'))
sys.path.insert(0, _here)

from ic7100_link_plugin import IC7100Plugin                    # noqa: E402
from test_ic7100_civ import CIVSimulator, _make_patched_controller  # noqa: E402


def _wait_for(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class _PluginBase(unittest.TestCase):

    def setUp(self):
        self.sim = CIVSimulator()
        self.plugin = IC7100Plugin()
        self.civ = _make_patched_controller(self.sim)
        self.plugin._civ = self.civ
        self.plugin._tx_allow = {'hf': True, 'vu': True}
        self.plugin._settings_file = os.devnull
        self.plugin._PTT_HOLD_TIMEOUT = 0.3
        self.watchdog = None

    def start_watchdog(self):
        self.plugin._running = True
        self.watchdog = threading.Thread(target=self.plugin._ptt_hold_watchdog,
                                         daemon=True)
        self.watchdog.start()

    def tearDown(self):
        self.plugin._running = False
        if self.watchdog:
            self.watchdog.join(2)
        self.civ.disconnect()
        self.sim.stop()

    def ptt(self, **kw):
        return self.plugin.execute(dict({'cmd': 'ptt'}, **kw))

    def hold(self, keepalive=False):
        kw = {'state': True, 'hold': True}
        if keepalive:
            kw['keepalive'] = True
        return self.ptt(**kw)


class HoldTests(_PluginBase):

    def test_status_says_hold_is_supported(self):
        self.assertTrue(self.plugin.get_status().get('ptt_hold'))

    def test_hold_keepalives_then_release(self):
        self.start_watchdog()
        self.assertEqual(self.hold(), {'ok': True, 'ptt': True})
        self.assertTrue(self.sim.ptt)
        # Keepalives for longer than the timeout keep it keyed.
        for _ in range(8):
            time.sleep(0.1)
            self.assertEqual(self.hold(keepalive=True), {'ok': True, 'ptt': True})
        self.assertTrue(self.sim.ptt)
        r = self.ptt(state=False)
        self.assertTrue(r['ok'])
        self.assertFalse(self.sim.ptt)
        self.assertIsNone(self.plugin._ptt_deadline)

    def test_keepalives_stop_watchdog_unkeys(self):
        self.start_watchdog()
        self.hold()
        self.assertTrue(self.sim.ptt)
        self.assertTrue(_wait_for(lambda: self.plugin._ptt_deadline is None, 2.0),
                        "watchdog did not unkey after the keepalives stopped")
        self.assertFalse(self.sim.ptt)

    def test_late_keepalive_never_rekeys(self):
        self.start_watchdog()
        self.hold()
        self.assertTrue(_wait_for(lambda: not self.sim.ptt, 2.0))
        self.assertEqual(self.hold(keepalive=True), {'ok': True, 'ptt': False})
        time.sleep(0.1)
        self.assertFalse(self.sim.ptt)

    def test_keepalive_does_not_take_over_a_latched_key(self):
        self.ptt(state=True)                       # latched, e.g. the old toggle
        self.assertTrue(self.sim.ptt)
        self.assertEqual(self.hold(keepalive=True), {'ok': True, 'ptt': False})
        self.assertIsNone(self.plugin._ptt_deadline)
        self.assertTrue(self.sim.ptt)              # left alone

    def test_interlock_refuses_a_hold(self):
        self.plugin.execute({'cmd': 'frequency', 'freq': 14.2})
        self.plugin._tx_allow = {'hf': False, 'vu': True}
        r = self.hold()
        self.assertFalse(r['ok'])
        self.assertFalse(self.sim.ptt)
        self.assertIsNone(self.plugin._ptt_deadline)

    def test_lost_key_reply_still_unkeyed(self):
        """The radio keyed but its reply was lost: set_ptt says False and
        `transmitting` stays False. The watchdog must unkey anyway."""
        real = self.civ.set_ptt

        def lossy(on):
            ok = real(on)
            if on:
                self.civ.transmitting = False      # reply "lost"
                return False
            return ok
        self.civ.set_ptt = lossy
        self.start_watchdog()
        self.assertFalse(self.hold()['ok'])
        self.assertTrue(self.sim.ptt)              # keyed regardless
        self.assertTrue(_wait_for(lambda: not self.sim.ptt, 2.0))

    def test_unconfirmed_unkey_is_retried(self):
        real = self.civ.set_ptt
        drops = {'n': 2}

        def lossy(on):
            if not on and drops['n'] > 0:
                drops['n'] -= 1
                return False                       # unkey lost: still keyed
            return real(on)
        self.civ.set_ptt = lossy
        self.start_watchdog()
        self.hold()
        r = self.ptt(state=False)
        self.assertFalse(r['ok'])
        self.assertTrue(self.sim.ptt)
        self.assertIsNotNone(self.plugin._ptt_deadline)
        self.assertTrue(_wait_for(lambda: self.plugin._ptt_deadline is None, 4.0),
                        "watchdog did not retry the unconfirmed unkey")
        self.assertFalse(self.sim.ptt)

    def test_latched_key_has_no_deadline(self):
        self.start_watchdog()
        self.ptt(state=True)
        time.sleep(0.6)
        self.assertTrue(self.sim.ptt)              # unchanged behaviour
        self.ptt(state=False)
        self.assertFalse(self.sim.ptt)


class DataModeTests(_PluginBase):

    def test_data_mode_restored_only_after_confirmed_unkey(self):
        civ = self.civ

        def fake_data(on, filt=1):
            civ.data_mode = bool(on)
            return True
        civ.set_data_mode = fake_data
        civ.data_mode = False
        self.assertTrue(civ.set_ptt(True))
        self.assertTrue(civ.data_mode)
        real_transact = civ._transact

        def drop_unkey(frame, *a, **kw):
            if frame[4] == 0x1c and frame[-2] == 0x00 and len(frame) == 8:
                return None
            return real_transact(frame, *a, **kw)
        civ._transact = drop_unkey
        self.assertFalse(civ.set_ptt(False))
        self.assertTrue(civ.data_mode, "DATA switched off while still keyed: "
                                       "the hand mic would go on air")
        civ._transact = real_transact
        self.assertTrue(civ.set_ptt(False))
        self.assertFalse(civ.data_mode)


class PttLockTests(_PluginBase):

    def test_watchdog_waits_for_a_key_in_progress(self):
        """A key-up that holds the PTT lock (DATA on, split swaps) must finish
        before the watchdog runs: no interleaved CI-V sequence."""
        self.plugin._ptt_deadline = time.monotonic() - 1
        order = []
        with self.civ.ptt_lock:
            self.start_watchdog()
            time.sleep(0.4)
            order.append('key done')
            self.civ.transmitting = True
        self.assertTrue(_wait_for(lambda: self.plugin._ptt_deadline is None, 2.0))
        order.append('unkey')
        self.assertEqual(order, ['key done', 'unkey'])


# ---------------------------------------------------------------------------
# Gateway side
# ---------------------------------------------------------------------------

import web_routes_radio as wr                                  # noqa: E402


class FakeLink:
    """Records what the gateway sends; answers like an endpoint would."""

    def __init__(self, answer=None):
        self.sent = []          # (kind, cmd)
        self.answer = answer or (lambda cmd: {'ok': True,
                                              'ptt': bool(cmd.get('state'))})

    def send_command_to_and_wait(self, ep, cmd, timeout=5.0):
        self.sent.append(('wait', dict(cmd)))
        return dict(self.answer(cmd))

    def send_command_to(self, ep, cmd):
        self.sent.append(('send', dict(cmd)))
        return True


class GatewayHoldTests(unittest.TestCase):

    def setUp(self):
        wr._ic7100_hold = wr._HoldTimer()
        wr._ic7100_hold.TIMEOUT = 0.3
        self.gw = mock.Mock()
        self.gw._link_last_status = {'IC7100': {'ptt_hold': True}}

    def tearDown(self):
        wr._ic7100_hold.cancel('IC7100')

    def call(self, link, **data):
        return wr._ic7100_ptt_hold(self.gw, link, 'IC7100', data)

    def releases(self, link):
        return [c for k, c in link.sent if c == {'cmd': 'ptt', 'state': False}]

    def test_refused_when_endpoint_lacks_hold(self):
        self.gw._link_last_status = {'IC7100': {}}
        link = FakeLink()
        r = self.call(link, state=True)
        self.assertFalse(r['ok'])
        self.assertEqual(link.sent, [])

    def test_key_and_keepalive_carry_hold(self):
        link = FakeLink()
        self.call(link, state=True)
        self.call(link, state=True, keepalive=True)
        self.assertEqual(link.sent[0], ('wait', {'cmd': 'ptt', 'state': True, 'hold': True}))
        self.assertEqual(link.sent[1], ('wait', {'cmd': 'ptt', 'state': True,
                                                 'hold': True, 'keepalive': True}))

    def test_release_cancels_the_timer(self):
        link = FakeLink()
        self.call(link, state=True)
        r = self.call(link, state=False)
        self.assertTrue(r['ok'])
        time.sleep(0.5)
        self.assertEqual(len(self.releases(link)), 1)   # just the page's own

    def test_no_keepalive_gateway_releases(self):
        link = FakeLink()
        self.call(link, state=True)
        self.assertTrue(_wait_for(lambda: self.releases(link), 1.5),
                        "gateway kept its PTT hold after the keepalives stopped")

    def test_keepalives_keep_the_timer_off(self):
        link = FakeLink()
        self.call(link, state=True)
        for _ in range(6):
            time.sleep(0.1)
            self.call(link, state=True, keepalive=True)
        self.assertEqual(self.releases(link), [])

    def test_endpoint_not_keyed_releases_now(self):
        link = FakeLink(answer=lambda cmd: {'ok': True, 'ptt': False})
        r = self.call(link, state=True, keepalive=True)
        self.assertFalse(r['ptt'])
        self.assertEqual(len(self.releases(link)), 1)

    def test_failed_key_releases_now(self):
        link = FakeLink(answer=lambda cmd: {'ok': False, 'error': 'no ACK'})
        r = self.call(link, state=True)
        self.assertFalse(r['ok'])
        self.assertEqual(len(self.releases(link)), 1)


if __name__ == '__main__':
    unittest.main()
