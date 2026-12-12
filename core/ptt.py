"""Extracted from gateway_core.py during Phase 1.A.

Methods kept class-bound; the original code freely reads/writes self.*
attributes that are initialised in RadioGateway.__init__, so composing
back via inheritance keeps the runtime semantics identical without
threading attribute references through arguments.
"""


from log_util import log_exc


class _PTTMixin:
    def set_ptt_state(self, state_on):
        """Control PTT — routes to the configured TX radio plugin."""
        tx_radio = str(getattr(self.config, 'TX_RADIO', 'th9800')).lower()
        # kv4p TX_RADIO values accepted: bare 'kv4p' (first connected kv4p
        # endpoint) or specific 'kv4p-vhf' / 'kv4p-uhf'. Dispatch via the
        # kv4p_endpoints helper so the call goes to the right loopback.
        if tx_radio == 'kv4p' or tx_radio.startswith('kv4p-'):
            from kv4p_endpoints import execute as _kv4p_execute
            instance = None if tx_radio == 'kv4p' else tx_radio[len('kv4p-'):]
            _kv4p_execute(self, {'cmd': 'ptt', 'state': state_on},
                          instance=instance)
        elif self.th9800_plugin:
            self.th9800_plugin.execute({'cmd': 'ptt', 'state': state_on})
            if state_on and not self.th9800_plugin.ptt_active:
                # Refused (time-out lock, AIOC missing): nothing is keyed, so
                # don't leave the manual toggle one press out of step.
                state_on = False
                self.manual_ptt_mode = False
        self.ptt_active = state_on
        try:
            import metrics as _m
            _m.bus_ptt_active.labels(bus=tx_radio).set(1 if state_on else 0)
        except Exception:
            log_exc()

    # TH-9800 keying lives in plugins/th9800.py only (_set_ptt).
    # D75 PTT is handled by the link endpoint — no local PTT code needed
    # KV4P PTT is also endpoint-hosted now: set_ptt_state() dispatches via
    # kv4p_endpoints.execute() when TX_RADIO is 'kv4p' / 'kv4p-vhf' / 'kv4p-uhf'.

