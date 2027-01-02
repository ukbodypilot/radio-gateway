"""Extracted from gateway_core.py during Phase 1.A.

Methods kept class-bound; the original code freely reads/writes self.*
attributes that are initialised in RadioGateway.__init__, so composing
back via inheritance keeps the runtime semantics identical without
threading attribute references through arguments.
"""

from log_util import log_exc
import os

from audio_util import pcm_rms, rms_to_level


class _AudioProcMixin:
    def calculate_audio_level(self, pcm_data):
        """Calculate RMS audio level from PCM data (0-100 scale)"""
        try:
            if not pcm_data:
                return 0
            return rms_to_level(pcm_rms(pcm_data))
        except Exception:
            log_exc()
            return 0

    def _sync_radio_processor(self):
        """Sync global config flags into the radio AudioProcessor instance."""
        p = self.radio_processor
        p.enable_hpf = self.config.ENABLE_HIGHPASS_FILTER
        p.hpf_cutoff = self.config.HIGHPASS_CUTOFF_FREQ
        p.enable_lpf = self.config.ENABLE_LOWPASS_FILTER
        p.lpf_cutoff = self.config.LOWPASS_CUTOFF_FREQ
        p.enable_noise_gate = self.config.ENABLE_NOISE_GATE
        p.gate_threshold = self.config.NOISE_GATE_THRESHOLD
        p.gate_attack = self.config.NOISE_GATE_ATTACK
        p.gate_release = self.config.NOISE_GATE_RELEASE

    def _sync_sdr_plugin_processors(self):
        """Sync SDR processing config into the SDRPlugin's processor instances."""
        if self.sdr_plugin:
            from plugins.sdr import SDRPlugin
            SDRPlugin._sync_processor(self.sdr_plugin._processor1, self.config)
            SDRPlugin._sync_processor(self.sdr_plugin._processor2, self.config)

    # D75 processing is handled by the link endpoint — no local sync needed

    # KV4P processor sync: gone. The endpoint plugin reads its own
    # processing flags from the [kv4p.<instance>] section at startup.

    def _load_link_settings(self):
        """Load saved per-endpoint settings (rx_muted, tx_muted) from JSON."""
        self.link.load_settings()

    def _save_link_settings(self):
        """Persist per-endpoint settings to JSON."""
        self.link.save_settings()

    def _load_source_gains(self):
        """Load saved source/sink gain overrides from JSON."""
        try:
            with open(self._source_gains_path) as f:
                import json as _json
                data = _json.load(f)
                self._source_gains = data.get('sources', {})
                # Restore sink gains too
                for sid, val in data.get('sinks', {}).items():
                    self._sink_gains[sid] = val / 100.0
        except (FileNotFoundError, ValueError):
            self._source_gains = {}

    def _save_source_gains(self):
        """Persist source/sink gain overrides to JSON."""
        # Atomic: a crash mid-write used to truncate the file and every gain
        # went back to 100% on the next boot.
        from atomic_json import save_json
        try:
            os.makedirs(os.path.dirname(self._source_gains_path), exist_ok=True)
            data = {'sources': self._source_gains,
                    'sinks': {k: int(v * 100) for k, v in self._sink_gains.items()}}
            save_json(self._source_gains_path, data)
        except Exception as e:
            print(f"  [Gains] Failed to save: {e}")

    def _apply_source_gains(self):
        """Apply saved gain overrides to source objects. Called after all sources init."""
        _bm = self.bus_manager
        for source_id, gain_pct in self._source_gains.items():
            plugin = _bm._get_source(source_id) if _bm else None
            if plugin:
                _is_tx = source_id.endswith('_tx')
                if _is_tx and hasattr(plugin, 'tx_audio_boost'):
                    plugin.tx_audio_boost = gain_pct / 100.0
                else:
                    plugin.audio_boost = gain_pct / 100.0
                if self.config.VERBOSE_LOGGING:
                    print(f"  [Gains] Restored {source_id} = {gain_pct}%")

    # process_audio_for_sdr removed — SDRPlugin handles processing internally

    def check_vad(self, pcm_data):
        """Voice Activity Detection for the listen bus's Mumble feed.

        Also publishes vad_active / vad_envelope: automation, smart announce
        and playback read vad_active as "the listen bus is busy"."""
        gate = self._listen_vad_gate
        try:
            ok = gate.update(pcm_data, self.config)
        except Exception as e:
            if self.config.VERBOSE_LOGGING:
                print(f"\n[VAD] Error: {e}")
            return True  # On error, allow transmission
        self.vad_active = gate.active
        self.vad_envelope = gate.envelope
        return ok
    
