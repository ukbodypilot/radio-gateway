"""Extracted from gateway_core.py during Phase 1.A.

Methods kept class-bound; the original code freely reads/writes self.*
attributes that are initialised in RadioGateway.__init__, so composing
back via inheritance keeps the runtime semantics identical without
threading attribute references through arguments.
"""


from log_util import log_exc


class _PTTMixin:
    _ptt_radio = None       # TX_RADIO setting the manual key went out on

    def set_ptt_state(self, state_on):
        """Manual PTT on the configured TX radio.

        The release goes to the radio that was keyed, whatever TX_RADIO says
        by then.
        """
        tx_radio = str(getattr(self.config, 'TX_RADIO', 'th9800')).lower()
        if not state_on and self._ptt_radio:
            tx_radio = self._ptt_radio
        if not self._key_tx_radio(tx_radio, state_on) and state_on:
            # Nothing is keyed, so don't leave the manual toggle one press out
            # of step.
            state_on = False
            self.manual_ptt_mode = False
        self._ptt_radio = tx_radio if state_on else None
        self.ptt_active = state_on
        try:
            import metrics as _m
            _m.bus_ptt_active.labels(bus=tx_radio).set(1 if state_on else 0)
        except Exception:
            log_exc()

    def _key_tx_radio(self, tx_radio, state_on):
        """Key or release one radio by its TX_RADIO name. False = not keyed."""
        cmd = {'cmd': 'ptt', 'state': state_on}
        if tx_radio == 'th9800':
            if not self.th9800_plugin:
                return False
            self.th9800_plugin.execute(cmd)
            # Keying is owned by plugins/th9800.py. Not active = refused
            # (time-out lock, AIOC missing); a failed key still counts as
            # active, because it needs releasing.
            return self.th9800_plugin.ptt_active
        # kv4p: bare 'kv4p' (first connected kv4p endpoint) or a specific one
        # such as 'kv4p-vhf'.
        if tx_radio == 'kv4p' or tx_radio.startswith('kv4p-'):
            from kv4p_endpoints import execute as _kv4p_execute
            instance = None if tx_radio == 'kv4p' else tx_radio[len('kv4p-'):]
            return bool(_kv4p_execute(self, cmd, instance=instance).get('ok'))
        # Anything else is a link endpoint, by plugin type ('d75') or name.
        # Never fall back to some other radio.
        for name, src in list(self.link_endpoints.items()):
            if tx_radio in (name.lower(), str(getattr(src, 'plugin_type', '')).lower()):
                return self.link_server.send_command_to(name, cmd) is not False
        print(f"  [PTT] TX radio '{tx_radio}' is not connected")
        return False
