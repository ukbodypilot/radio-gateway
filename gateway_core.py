#!/usr/bin/env python3
"""Core gateway services and main RadioGateway class."""

from log_util import log_exc
import os

def _get_version():
    try:
        import subprocess
        v = subprocess.check_output(
            ['git', 'describe', '--tags', '--always'],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            stderr=subprocess.DEVNULL, text=True).strip()
        return v.lstrip('v')
    except Exception:
        return "unknown"

__version__ = _get_version()
import time
import threading
import collections

# Hardware/Mumble libraries are imported optionally; main() refuses to
# start without them (hw_deps.require). The SSL shims pymumble needs are
# applied here, before anything opens a Mumble connection.
import hw_deps
hw_deps.patch_ssl()

from audio_util import AudioProcessor
# ListenBus now created by BusManager (bus_manager.py)

class LogWriter:
    """Wraps sys.stdout to capture all output into a ring buffer for the web log viewer.

    Timestamps each line and stores in a deque. No terminal status bar —
    all status display is via the web UI.
    """

    def __init__(self, original, buffer_lines=2000, log_file=None,
                 log_dir=None, keep_days=7, **_kwargs):
        self._orig = original
        self._lock = threading.Lock()
        self._at_line_start = True
        # The line being assembled for the ring buffer / log file. A line
        # can arrive in several write() calls (print with several args,
        # print(..., end='')); it is logged whole once its newline arrives.
        self._pending_line = None
        self._log_buffer = collections.deque(maxlen=buffer_lines)
        self._log_seq = 0
        self._log_file = log_file
        # Mid-run daily rotation state. The old behaviour opened
        # gateway-<startday>.log once and wrote to it for the entire
        # (multi-week) run — rotation and retention only happened on
        # restart. When log_dir is set, _append_log rolls to a new
        # dated file at midnight and prunes files beyond keep_days.
        self._log_dir = log_dir
        self._log_keep_days = int(keep_days)
        import datetime as _dt
        self._log_date = _dt.date.today()
        # The log file is written by a thread of its own: print() runs on the
        # realtime bus tick too, and a locked write + flush there could stall
        # the tick behind a slow disk. Lines queue here (bounded; if the disk
        # falls that far behind, the oldest unwritten lines are dropped and
        # counted rather than the tick waiting).
        import queue as _queue
        self._file_q = _queue.Queue(maxsize=20000)
        self._file_dropped = 0
        self._file_thread = None
        for attr in ('encoding', 'errors', 'mode', 'name', 'newlines',
                     'fileno', 'isatty', 'readable', 'seekable', 'writable'):
            if hasattr(original, attr):
                try:
                    setattr(self, attr, getattr(original, attr))
                except (AttributeError, TypeError):
                    pass

    def _append_log(self, timestamped_line):
        """Add a line to the ring buffer and log file."""
        # Filter out status bar lines that leak into the log buffer.
        # Status bar contains dense ANSI color sequences with PTT/VAD/TX/RX markers.
        _t = timestamped_line
        if '\033[' in _t and ('PTT:' in _t or 'VAD:' in _t or 'UP:' in _t or '\033[A' in _t):
            return
        self._log_seq += 1
        self._log_buffer.append((self._log_seq, timestamped_line))
        if self._log_file:
            self._queue_file_line(timestamped_line)

    def _queue_file_line(self, line):
        import queue as _queue
        if self._file_thread is None:
            self._file_thread = threading.Thread(target=self._file_writer, name='LogFileWriter',
                                                 daemon=True)
            self._file_thread.start()
        try:
            self._file_q.put_nowait(line)
        except _queue.Full:
            self._file_dropped += 1

    def _file_writer(self):
        """Drain queued lines to the log file; flush once the queue is empty."""
        import queue as _queue
        while True:
            line = self._file_q.get()
            if line is None:
                break
            batch = [line]
            try:
                while len(batch) < 500:
                    nxt = self._file_q.get_nowait()
                    if nxt is None:
                        self._file_q.put(None)   # finish this batch, then stop
                        break
                    batch.append(nxt)
            except _queue.Empty:
                pass
            self._maybe_roll_log()
            try:
                if self._file_dropped:
                    n, self._file_dropped = self._file_dropped, 0
                    self._log_file.write(f"[log] {n} lines not written: log file writer fell behind\n")
                self._log_file.write('\n'.join(batch) + '\n')
                self._log_file.flush()
            except Exception:
                log_exc()

    def close(self, timeout=2.0):
        """Write out queued lines and stop the file writer (gateway shutdown)."""
        t = self._file_thread
        if t is None:
            return
        try:
            self._file_q.put(None, timeout=timeout)
        except Exception:
            return
        t.join(timeout)
        self._file_thread = None

    def _maybe_roll_log(self):
        """Roll to a new dated log file when the calendar day changes."""
        if not self._log_dir:
            return
        import datetime as _dt
        today = _dt.date.today()
        if today == self._log_date:
            return
        self._log_date = today
        try:
            new_path = os.path.join(self._log_dir,
                                    f"gateway-{today.strftime('%Y-%m-%d')}.log")
            new_file = open(new_path, 'a', encoding='utf-8')
        except Exception:
            return  # keep writing to the old file rather than lose logs
        old_file = self._log_file
        self._log_file = new_file
        try:
            old_file.close()
        except Exception:
            pass
        # Retention: prune dated logs beyond keep_days
        try:
            import glob as _glob
            for old_log in sorted(_glob.glob(os.path.join(self._log_dir, 'gateway-*.log'))):
                try:
                    date_str = os.path.basename(old_log)[len('gateway-'):-len('.log')]
                    log_date = _dt.datetime.strptime(date_str, '%Y-%m-%d').date()
                    if (today - log_date).days > self._log_keep_days:
                        os.remove(old_log)
                except (ValueError, OSError):
                    pass
        except Exception:
            log_exc()

    def get_log_lines(self, after_seq=0, limit=200):
        """Return log lines with seq > after_seq. For web polling."""
        # Copy under the writer lock: iterating the deque while another
        # thread's print() appends raises "deque mutated during iteration".
        with self._lock:
            items = list(self._log_buffer)
        result = []
        for seq, line in items:
            if seq > after_seq:
                result.append((seq, line))
                if len(result) >= limit:
                    break
        return result

    def get_recent_lines(self, count=200):
        """Return the most recent N log lines."""
        with self._lock:
            items = list(self._log_buffer)
        return items[-count:] if len(items) > count else items

    def write(self, text):
        with self._lock:
            if text:
                import datetime as _dt
                lines = text.split('\n')
                out_parts = []
                for i, line in enumerate(lines):
                    if i > 0:
                        out_parts.append('\n')
                        self._at_line_start = True
                        if self._pending_line is not None:
                            self._append_log(self._pending_line)
                            self._pending_line = None
                    if line:
                        if self._at_line_start:
                            _ts = _dt.datetime.now().strftime("%H:%M:%S")
                            stamped = f"[{_ts}] {line}"
                            out_parts.append(stamped)
                            self._pending_line = stamped
                        else:
                            out_parts.append(line)
                            self._pending_line = (self._pending_line or '') + line
                        self._at_line_start = False
                if text.endswith('\n'):
                    self._at_line_start = True
                self._orig.write(''.join(out_parts))
            else:
                self._orig.write(text)
        return len(text)

    def flush(self):
        self._orig.flush()

    def __getattr__(self, name):
        return getattr(self._orig, name)


from core.link_state import LinkAttr, LinkState
from core.audio_proc import _AudioProcMixin
from core.ptt import _PTTMixin
from core.usb_audio import _USBAudioMixin
from core.setup_audio_mumble import _SetupAudioMumbleMixin
from core.mumble_io import _MumbleIOMixin
from core.transmit import _TransmitMixin
from core.stream import _StreamMixin
from core.monitor import _MonitorMixin
from core.lifecycle import _LifecycleMixin
from core.status import _StatusMixin


class RadioGateway(_LifecycleMixin, _MonitorMixin,
                   _TransmitMixin, _StreamMixin,
                   _MumbleIOMixin, _SetupAudioMumbleMixin, _USBAudioMixin,
                   _PTTMixin, _AudioProcMixin, _StatusMixin):
    # Link endpoint state lives in self.link (core/link_state.py). These are
    # its old names, kept as read/write aliases for existing callers.
    link_server = LinkAttr('server')
    link_endpoints = LinkAttr('endpoints')
    link_displays = LinkAttr('displays')
    link_endpoint_settings = LinkAttr('settings')
    _link_ptt_active = LinkAttr('ptt_active')
    _link_last_status = LinkAttr('last_status')
    _link_tx_levels = LinkAttr('tx_levels')
    _link_settings_path = LinkAttr('settings_path')
    _link_scan_ack = LinkAttr('scan_ack')

    def __init__(self, config):
        self.config = config
        self.start_time = time.time()  # Track gateway start time for uptime
        self.aioc_device = None
        self.mumble = None
        self.secondary_mode = os.environ.get('GATEWAY_FEED_OCCUPIED') == '1'
        self.pyaudio_instance = None
        self.input_stream = None
        self.output_stream = None
        self.ptt_active = False
        self.running = True
        self.last_sound_time = 0
        self.rx_audio_level = 0  # Received audio level (Mumble → Radio)
        self.tx_audio_level = 0  # Transmitted audio level (Radio → Mumble)
        self.sv_audio_level = 0  # Audio level sent to remote client (SV bar)
        self.last_rx_audio_time = 0  # When we last received audio

        # VAD (Voice Activity Detection) state
        self.vad_active = False
        self.vad_envelope = 0.0
        self.vad_open_time = 0  # When VAD opened
        self.vad_close_time = 0  # When VAD closed

        # Mute controls (keyboard toggle)
        self.tx_muted = False  # Mute Mumble → Radio (press 't')
        self.rx_muted = False  # Mute Radio → Mumble (press 'r')
        self.tx_talkback = self.config.TX_TALKBACK  # TX audio to local outputs
        
        # Manual PTT control (keyboard toggle)
        self.manual_ptt_mode = False  # Manual PTT control (press 'p')
        self._pending_ptt_state = None  # Queued PTT change (applied between audio reads)
        self.announcement_delay_active = False   # True while waiting for PTT relay to settle before announcing
        self._announcement_ptt_delay_until = 0.0  # time.time() deadline for announcement delay

        # Speaker output (local monitoring)
        self.speaker_stream = None
        self.speaker_muted = self.config.SPEAKER_START_MUTED
        self.speaker_queue = None   # queue.Queue fed by main loop, drained by PortAudio callback
        self.speaker_audio_level = 0  # Tracks actual speaker output level for status bar

        # Restart flag (set by !restart command, checked in main() after run() exits)
        self.restart_requested = False

        # Web UI notification queue — recent warnings/errors shown as toasts
        import collections as _coll
        self._notifications = _coll.deque(maxlen=20)
        self._notif_seq = 0

        # Audio trace instrumentation — lightweight per-tick records written on shutdown.
        # Press 'i' to start/stop recording.  Data is dumped to tools/audio_trace.txt
        # on Ctrl+C shutdown.
        import collections as _collections_mod
        self._audio_trace = _collections_mod.deque(maxlen=12000)  # ~10 minutes at 20Hz
        self._audio_trace_t0 = 0.0  # set when recording starts
        self._trace_recording = False  # toggled by 'i' key
        self._spk_trace = _collections_mod.deque(maxlen=12000)  # speaker thread trace
        self._trace_events = _collections_mod.deque(maxlen=500)  # key presses / mode changes
        # Per-stream chunk-level trace (all 4 streams)
        from stream_trace import StreamTrace
        self._stream_trace = StreamTrace(maxlen=60000)
        
        # Audio processing state (legacy — kept for backwards compat)
        self.gate_envelope = 0.0  # For noise gate smoothing
        self.highpass_state = None  # For high-pass filter state

        # Per-source audio processors
        self.radio_processor = AudioProcessor("radio", config)
        self.sdr_processor = AudioProcessor("sdr", config)    # placeholder, replaced by SDRPlugin's processor
        self.d75_processor = AudioProcessor("d75", config)
        self._sync_radio_processor()
        
        # Initialize audio bus (v2.0 mixer replacement) and sources
        self.radio_source = None  # Will be initialized after AIOC setup
        # sdr_source removed — use sdr_plugin  # SDR1 receiver audio source
        self.sdr_muted = False  # SDR1-specific mute
        self.sdr_ducked = False  # Is SDR1 currently being ducked (status display)
        self.sdr_audio_level = 0  # SDR1 audio level for status bar
        # sdr2_source removed — use sdr_plugin  # SDR2 receiver audio source
        self.sdr2_muted = False  # SDR2-specific mute
        self.sdr2_ducked = False  # Is SDR2 currently being ducked (status display)
        self.sdr2_audio_level = 0  # SDR2 audio level for status bar
        self.stream_audio_level = 0  # Broadcastify stream level for status bar
        self.remote_audio_server = None   # RemoteAudioServer (role=server)
        self.remote_audio_source = None   # RemoteAudioSource (role=client)
        self.remote_audio_muted = False   # Client: mute toggle
        self.remote_audio_ducked = False  # Client: ducked state for status bar
        self.announce_input_source = None  # NetworkAnnouncementSource (port 9601)
        self.announce_input_muted = False # Announcement input: mute toggle
        self.web_mic_source = None        # WebMicSource (browser mic → radio TX)
        self.web_monitor_source = None    # WebMonitorSource (room monitor, no PTT)
        self.endpoint_log_store = None    # EndpointLogStore — per-endpoint log files
        # Link endpoints: one LinkState (core/link_state.py). The assignments
        # after it go through the LinkAttr aliases above into self.link; they
        # are here so tests/_gw.py's stand-in gateway knows the names.
        self.link = LinkState()
        self.link_server = None
        self.link_endpoints = {}
        self.link_displays = {}
        self.link_endpoint_settings = {}
        self._link_ptt_active = {}
        self._link_last_status = {}
        self._link_tx_levels = {}
        self._link_settings_path = self.link.settings_path
        self._source_gains = {}     # {source_id: gain_pct} — persisted
        self._source_gains_path = os.path.expanduser('~/.config/radio-gateway/source_gains.json')
        self._sink_gains = {}       # {sink_id: float} — runtime only for now
        self.aioc_available = False  # Track if AIOC is connected

        # Legacy SDR rebroadcast state removed 2026-07-27 — the feature is
        # retired in favour of routing (SDR source -> solo bus -> <radio>_tx).

        # Relay control — radio power button (momentary pulse with 'j' key)
        self.relay_radio = None              # RelayController instance
        self._relay_radio_pressing = False   # True during 0.5s button pulse

        # Relay control — PTT relay (when PTT_METHOD = relay)
        self.relay_ptt = None          # RelayController instance

        # Relay control — charger schedule
        self.relay_charger = None      # RelayController instance
        self.relay_charger_on = False  # Current charge state
        self._charger_manual = False   # True when user manually overrode schedule
        self._charger_on_time = None   # (hour, minute) tuple
        self._charger_off_time = None  # (hour, minute) tuple

        # Smart Announcements (AI-powered, Claude or Gemini)
        self.smart_announce = None  # SmartAnnouncementManager instance

        # Fleet Manager Engine
        self.manager_engine = None  # ManagerEngine instance

        # Alert engine (Prom polling → email)
        self.alert_engine = None

        # Automation Engine
        self.automation_engine = None  # AutomationEngine instance

        # Transcriber
        self.transcriber = None
        self.transcription_log = None
        self.speaker_id = None
        self.transcription_audio_level = 0

        # Web configuration UI
        self.web_config_server = None

        # Dynamic DNS updater
        self.ddns_updater = None  # DDNSUpdater instance
        self.cloudflare_tunnel = None  # CloudflareTunnel instance
        self.email_notifier = None  # EmailNotifier instance
        self.gps_manager = None  # GPSManager instance
        self.repeater_manager = None  # RepeaterManager instance

        # TH-9800 CAT control
        self.cat_client = None  # RadioCATClient instance

        # Shared supervisor for long-running child processes (kv4p loopback
        # endpoints, cloudflared, pat, mDNS, direwolf, etc.)
        from process_supervisor import ProcessSupervisor
        self.process_supervisor = ProcessSupervisor()

        # PacketTNC owns direwolf via the ProcessSupervisor. Constructed
        # here so packet_radio.py / web handlers can reach it via gw.packet_tnc.
        from packet_tnc import PacketTNC
        self.packet_tnc = PacketTNC(self.process_supervisor,
                                    direwolf_path=self.config.PACKET_DIREWOLF_PATH or '/usr/bin/direwolf')

        self.packet_plugin = None         # PacketRadioPlugin instance
        self.bus_manager = None           # BusManager (created in _setup_routing)
        self._bus_sinks = {}              # {bus_id: set(sink_ids)} — populated by _setup_routing
        self._listen_bus_id = 'listen'    # Primary listen bus ID — set by _setup_routing
        self._muted_sinks = set()         # Set of muted sink IDs

        # Mumble Server instances (local mumble-server/murmurd)
        self.mumble_server_1 = None  # MumbleServerManager instance
        self.mumble_server_2 = None  # MumbleServerManager instance


        # Broadcastify stream health monitoring
        self._stream_was_connected = False  # Set True once stream connects
        self._stream_drop_alerted = False   # Prevent repeated alerts
        self._last_stream_health_check = 0

        # Watchdog trace — low-fidelity long-running diagnostics (press 'u')
        # Samples every 5s into memory, flushes to disk every 60s.
        # Designed to run overnight/multi-day to catch freezes.
        self._watchdog_active = False
        self._watchdog_thread = None
        self._watchdog_t0 = 0.0           # start monotonic time
        self._tx_loop_tick = 0            # incremented every transmit loop tick

        # Thread references for watchdog health checks
        self._tx_thread = None
        self._status_thread = None
        self._keyboard_thread = None

        # Status bar writer — wraps stdout so print() clears the bar first
        self._status_writer = None

        self._declare_setup_attrs(config)
    
    def _declare_setup_attrs(self, config):
        """Declare what is built after __init__ (setup_audio, run, the loops).

        With __init__ above, this is every attribute the gateway carries, so
        code that holds the gateway reads gw.<name> directly: an attribute
        that isn't built yet, or failed to build, is None or empty, never
        missing. Add new attributes here or in __init__, not where they are
        first set. tests/_gw.py builds test gateways from these two."""
        # gateway_setup.py builds these during setup_audio():
        self.th9800_plugin = None         # TH-9800 + AIOC (owns PyAudio)
        self.sdr_plugin = None            # SDR1/SDR2 tuners
        self.playback_source = None       # file playback (announcements, soundboard)
        self.loop_playback_source = None
        self.bgm_source = None
        self.announcer_source = None
        self.netplayer_source = None
        self.echolink_source = None
        self.mumble_source = None
        self.stream_output = None         # Broadcastify
        self.gdrive = None
        self.tts_engine = None
        self._tts_lock = threading.Lock()
        self._tts_backend = str(config.TTS_ENGINE).lower().strip()
        self._kokoro_instance = None      # built on first use
        self._startup_steps = []          # [{phase, name, seconds, ok, error}]
        # lifecycle.run() builds these:
        self.loop_recorder = None
        self._external_plugins = {}       # {plugin_id: plugin} from plugins/
        self._plugin_web_routes = None    # {path: handler} from plugins, or None
        self._mumble_ok = False
        self._log_dir = None
        self._orig_stderr = None
        self._stderr_pipe_r = None
        self._stderr_pipe_w = None
        self._stderr_thread = None
        self._gc_events_main = collections.deque(maxlen=200)
        # Meters and counters written by BusManager / the loops:
        self.stream_audio_l_level = 0
        self.stream_audio_r_level = 0
        self.mumble_tx_level = 0
        self.remote_audio_tx_level = 0
        self._last_mixer_trace_state = {}
        self._last_pcm_drain_n = 0
        self._manual_ptt_keyed_at = 0
        self._ms_health_tick = 0
        self._mumble_client_was_connected = None   # None until the first check
        self._mumble_pending_state = None          # None = no change pending
        self._mumble_state_since = 0.0
        self._spk_drop_count = 0
        self._srh_count = 0
        self._srh_max_ms = 0.0
        self._srh_total_ms = 0.0
        self._last_published_tunnel_url = None
        self._link_scan_ack = None        # LinkAttr alias of link.scan_ack

    def _get_tts_voices(self):
        """Return voice list for the active TTS backend as [{value, label}]."""
        backend = self._tts_backend
        if backend == 'kokoro':
            return [{'value': k, 'label': v} for k, v in self.KOKORO_VOICES.items()]
        elif backend == 'edge':
            return [{'value': str(k), 'label': v[1]} for k, v in self.EDGE_TTS_VOICES.items()]
        else:
            return [{'value': str(k), 'label': v[2]} for k, v in self.TTS_VOICES.items()]

    RADIO_HEARD_SECS = 15 * 60

    def _radio_on(self):
        """Is each radio of the gateway itself on? By source id: True, False, or None = cannot tell.
        Other link radios report their own state in link_endpoints."""
        th, sdr = self.th9800_plugin, self.sdr_plugin
        # An AIOC says nothing about the radio's power, and the CAT cable stays up without the radio.
        # But audio or a CAT packet from the radio proves that it is on, so believe that for a while.
        # Silence proves nothing: a radio with nothing to receive sends neither.
        def heard(*when):
            last = max(when)
            return True if last and time.monotonic() - last < self.RADIO_HEARD_SECS else None
        on = {link.source_id: heard(link.heard.last)
              for link in list(self.link_endpoints.values()) if link.plugin_type == 'aioc'}
        on['aioc'] = False
        if th and th._aioc_available and not th._aioc_fault():
            on['aioc'] = heard(th.heard.last, self.cat_client._last_radio_rx if self.cat_client else 0)
        running = bool(sdr) and sdr.airband_running()
        for sid in ('sdr1', 'sdr2'):
            on[sid] = running and bool(getattr(sdr, f'tuner{sid[-1]}_enabled'))
        for sid in ('usrp', 'usrp2'):
            node = self._external_plugins.get(sid)
            state = node._ami_health()[0] if node and node.enabled else 'down'
            on[sid] = {'up': True, 'down': False}.get(state)
        return on

    def _tunnel_short_links(self):
        """Short links already made for the current tunnel (no network call), for /status."""
        if not self.cloudflare_tunnel:
            return {}
        try:
            import short_links
            return short_links.current(self.config, self.cloudflare_tunnel.get_url())
        except Exception:
            log_exc()
            return {}

    def _publish_tunnel_url(self):
        """Write current tunnel URL to Google Drive for endpoint discovery."""
        if not self.gdrive or not self.cloudflare_tunnel:
            return
        # Wait for tunnel URL if not yet available
        for _ in range(30):
            url = self.cloudflare_tunnel.get_url()
            if url:
                break
            time.sleep(1)
        if not url:
            print("  [GDrive] No tunnel URL to publish")
            return
        # Dedupe: two callers (one-shot in setup_gdrive + on_url_changed
        # callback) can race; skip if the URL on GDrive is already this one.
        if self._last_published_tunnel_url == url:
            return
        import datetime
        data = {
            'url': url,
            'ws_link': url.replace('https://', 'wss://').replace('http://', 'ws://').rstrip('/') + '/ws/link',
            'updated': datetime.datetime.utcnow().isoformat() + 'Z',
        }
        try:
            self.gdrive.write_json(data, 'tunnel_url.json')
            self._last_published_tunnel_url = url
            print(f"  [GDrive] Published tunnel URL: {url}")
        except Exception as e:
            print(f"  [GDrive] Failed to publish tunnel URL: {e}")


