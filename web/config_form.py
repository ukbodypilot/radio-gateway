"""The /config form and the config file writer, mixed into WebConfigServer.

The form is built from config_schema (LAYOUT, DEFAULTS); the hints and
choices for its fields are here.
"""
import os

from config_format import format_config_value
import config_schema


class _ConfigFormMixin:
    # Keys that store hex integers
    _HEX_KEYS = {'AIOC_VID', 'AIOC_PID'}

    # Keys that get a visual separator line above them in the config UI
    _GROUP_SEPARATOR_KEYS = {
        'SMART_ANNOUNCE_1_PROMPT',
        'SMART_ANNOUNCE_2_PROMPT',
        'SMART_ANNOUNCE_3_PROMPT',
    }

    # Hint text for parameters — shows units, ranges, and format info
    _FIELD_HINTS = {
        # Mumble
        'MUMBLE_SERVER': 'IP address or hostname',
        'MUMBLE_PORT': 'port (1–65535)',
        'MUMBLE_CHANNEL': 'blank = root channel',
        'MUMBLE_BITRATE': 'bps (typical: 32000–128000)',
        'MUMBLE_LOOP_RATE': 'seconds',
        # Radio
        'AIOC_VID': 'hex USB vendor ID',
        'AIOC_PID': 'hex USB product ID',
        # Audio
        'AUDIO_RATE': 'Hz (samples/sec)',
        'AUDIO_CHUNK_SIZE': 'samples (rate ÷ 20 = 50ms)',
        # Levels
        'INPUT_VOLUME': 'multiplier (0.1–3.0, 1.0 = normal)',
        'OUTPUT_VOLUME': 'multiplier (1.0 = normal)',
        # PTT
        'PTT_RELAY_DEVICE': 'device path',
        'PTT_RELAY_BAUD': 'bps',
        'PTT_RELEASE_DELAY': 'seconds',
        'LINK_AUTO_PTT_THRESHOLD': 'level 0-100 (higher = needs louder audio to key)',
        'LINK_AUTO_PTT_HOLD': 'seconds (hold after last audio above threshold)',
        'PTT_TIMEOUT_SECONDS': 'seconds keyed before a forced unkey; re-key after a 5 s pause (0 = off)',
        'PTT_PREKEY_BUFFER_MS': 'ms of TX audio buffered during key-up (0 = off)',
        'LINK_JITTER_PREFILL': '50ms chunks (4 = 200ms cushion; 2 ok on wired LAN)',
        'REMOTE_AUDIO_JITTER_PREFILL': '50ms chunks (8 = 400ms cushion)',
        # VAD
        'VAD_THRESHOLD': 'dBFS (−60 to 0, lower = more sensitive)',
        'VAD_ATTACK': 'seconds',
        'VAD_RELEASE': 'seconds',
        'VAD_MIN_DURATION': 'seconds',
        # VOX
        # Processing
        'NOISE_GATE_THRESHOLD': 'dBFS (−60 to 0)',
        'NOISE_GATE_ATTACK': 'seconds',
        'NOISE_GATE_RELEASE': 'seconds',
        'HIGHPASS_CUTOFF_FREQ': 'Hz',
        'LOWPASS_CUTOFF_FREQ': 'Hz',
        # SDR Processing
        'SDR_PROC_NOISE_GATE_THRESHOLD': 'dBFS (−60 to 0)',
        'SDR_PROC_NOISE_GATE_ATTACK': 'seconds',
        'SDR_PROC_NOISE_GATE_RELEASE': 'seconds',
        'SDR_PROC_HPF_CUTOFF': 'Hz',
        'SDR_PROC_LPF_CUTOFF': 'Hz',
        # D75 Processing
        # KV4P HT
        'KV4P_PORT': 'serial port (e.g. /dev/ttyUSB0)',
        'KV4P_FREQ': 'MHz',
        'KV4P_TX_FREQ': 'MHz (0 = same as RX)',
        'KV4P_SQUELCH': '0-8',
        'KV4P_CTCSS_TX': 'TX CTCSS tone',
        'KV4P_CTCSS_RX': 'RX CTCSS tone',
        'KV4P_BANDWIDTH': 'FM bandwidth mode',
        'KV4P_RECONNECT_INTERVAL': 'seconds',
        'KV4P_PROC_NOISE_GATE_THRESHOLD': 'dBFS (-60 to 0)',
        'KV4P_PROC_NOISE_GATE_ATTACK': 'seconds',
        'KV4P_PROC_NOISE_GATE_RELEASE': 'seconds',
        'KV4P_PROC_HPF_CUTOFF': 'Hz',
        'KV4P_PROC_LPF_CUTOFF': 'Hz',
        # ADS-B
        'ADSB_PORT': 'port dump1090-fa web server listens on (default 30080, avoids conflict with gateway on 8080)',
        'USBIP_SERVER': 'IP address or hostname of the USB/IP server (usbipd)',
        'USBIP_DEVICES': 'comma-separated bus IDs to attach, e.g. 1-1.4,1-1.3 — leave empty to attach all exported devices',
        # SDR — RSPduo Dual Tuner (Tuner 1 = Master, Tuner 2 = Slave)
        'SDR_DEVICE_NAME': 'PipeWire monitor for Tuner 1 (default: pw:sdr_capture)',
        'SDR_DISPLAY_GAIN': 'multiplier (display sensitivity)',
        'SDR_AUDIO_BOOST': 'multiplier (1.0 = normal, 2.0 = 2× louder)',
        'SDR2_DEVICE_NAME': 'PipeWire monitor for Tuner 2 (default: pw:sdr_capture2)',
        'SDR2_DISPLAY_GAIN': 'multiplier (display sensitivity)',
        'SDR2_AUDIO_BOOST': 'multiplier (1.0 = normal, 2.0 = 2× louder)',
        'SDR_PRIORITY_ORDER': 'which SDR ducks the other when both have signal',
        # Switching
        'SIGNAL_ATTACK_TIME': 'seconds (signal needed before switch)',
        'SIGNAL_RELEASE_TIME': 'seconds (silence needed before revert)',
        'SWITCH_PADDING_TIME': 'seconds (silence at transitions)',
        'SDR_DUCK_COOLDOWN': 'seconds (hold after unduck)',
        'SDR_SIGNAL_THRESHOLD': 'dBFS (lower = more sensitive)',
        # Remote
        'REMOTE_AUDIO_HOST': 'IP address or hostname',
        'REMOTE_AUDIO_PORT': 'port (1–65535)',
        'REMOTE_AUDIO_PRIORITY': 'audio mix priority',
        'REMOTE_AUDIO_DISPLAY_GAIN': 'multiplier',
        'REMOTE_AUDIO_AUDIO_BOOST': 'multiplier',
        'REMOTE_AUDIO_RECONNECT_INTERVAL': 'seconds',
        # Announce
        'ANNOUNCE_INPUT_PORT': 'port (1–65535)',
        'ANNOUNCE_INPUT_HOST': 'IP address (blank = all interfaces)',
        'ANNOUNCE_INPUT_THRESHOLD': 'dBFS (below = silence)',
        'ANNOUNCE_INPUT_VOLUME': 'multiplier',
        # Playback
        'PLAYBACK_DIRECTORY': 'directory path',
        'PLAYBACK_ANNOUNCEMENT_INTERVAL': 'seconds (0 = disabled)',
        'PLAYBACK_VOLUME': 'multiplier (1.0 = normal)',
        'CW_WPM': 'words per minute',
        'CW_FREQUENCY': 'Hz (tone frequency)',
        'CW_VOLUME': 'multiplier',
        # TTS
        'TTS_VOLUME': 'multiplier (1.0 = normal)',
        'TTS_SPEED': 'ratio (1.0 = normal, 1.3 = 30% faster)',
        'KOKORO_DEFAULT_VOICE': 'voice ID for Kokoro engine (e.g. af_heart, bf_emma, am_puck)',
        'TTS_REMOTE_WORKER': 'Kokoro on the remote TTS worker when one is registered (local fallback)',
        # Speaker
        'SPEAKER_OUTPUT_DEVICE': 'device name (blank = system default)',
        'SPEAKER_VOLUME': 'multiplier',
        # Streaming
        'STREAM_SERVER': 'hostname or IP',
        'STREAM_PORT': 'port (1–65535)',
        'STREAM_BITRATE': 'kbps',
        'STREAM_MOUNT': 'mount point path',
        # Echolink
        'ECHOLINK_RX_PIPE': 'named pipe path',
        'ECHOLINK_TX_PIPE': 'named pipe path',
        # Relay
        'RELAY_RADIO_DEVICE': 'device path',
        'RELAY_RADIO_BAUD': 'bps',
        'CHARGER_RELAY_GPIO': 'BCM pin number (0–27)',
        'RELAY_CHARGER_DEVICE': 'device path',
        'RELAY_CHARGER_BAUD': 'bps',
        'RELAY_CHARGER_ON_TIME': 'HH:MM (24-hour)',
        'RELAY_CHARGER_OFF_TIME': 'HH:MM (24-hour)',
        # Smart
        'SMART_ANNOUNCE_START_TIME': 'HH:MM (blank = no restriction)',
        'SMART_ANNOUNCE_END_TIME': 'HH:MM (blank = no restriction)',
        'SMART_ANNOUNCE_1_PROMPT': 'search/prompt text (blank = disabled)',
        'SMART_ANNOUNCE_1_INTERVAL': 'seconds between announcements',
        'SMART_ANNOUNCE_1_TARGET_SECS': 'max speech length (seconds, max 60)',
        'SMART_ANNOUNCE_1_MODE': 'auto = on schedule, manual = web UI trigger only',
        'SMART_ANNOUNCE_1_TOP_TEXT': 'spoken before (blank = use global)',
        'SMART_ANNOUNCE_1_TAIL_TEXT': 'spoken after (blank = use global)',
        'SMART_ANNOUNCE_2_PROMPT': 'search/prompt text (blank = disabled)',
        'SMART_ANNOUNCE_2_INTERVAL': 'seconds between announcements',
        'SMART_ANNOUNCE_2_TARGET_SECS': 'max speech length (seconds, max 60)',
        'SMART_ANNOUNCE_2_MODE': 'auto = on schedule, manual = web UI trigger only',
        'SMART_ANNOUNCE_2_TOP_TEXT': 'spoken before (blank = use global)',
        'SMART_ANNOUNCE_2_TAIL_TEXT': 'spoken after (blank = use global)',
        'SMART_ANNOUNCE_3_PROMPT': 'search/prompt text (blank = disabled)',
        'SMART_ANNOUNCE_3_INTERVAL': 'seconds between announcements',
        'SMART_ANNOUNCE_3_TARGET_SECS': 'max speech length (seconds, max 60)',
        'SMART_ANNOUNCE_3_MODE': 'auto = on schedule, manual = web UI trigger only',
        'SMART_ANNOUNCE_3_TOP_TEXT': 'spoken before (blank = use global)',
        'SMART_ANNOUNCE_3_TAIL_TEXT': 'spoken after (blank = use global)',
        # AllStar USRP (node 1)
        'USRP_REMOTE_HOST': 'ASL bridge node IP',
        'USRP_REMOTE_PORT': 'port ASL node listens on (default 32001)',
        'USRP_LISTEN_PORT': 'port gateway listens on (default 34001)',
        'USRP_NODE': 'local ASL node number (e.g. 683971)',
        'USRP_AMI_HOST': 'AMI host — blank = same as USRP_REMOTE_HOST',
        'USRP_AMI_PORT': 'Asterisk Manager Interface port (default 5038)',
        'USRP_AMI_USER': 'AMI username (manager.conf on the node)',
        'USRP_AMI_SECRET': 'AMI password',
        # AllStar USRP2 (node 2)
        'USRP2_REMOTE_HOST': 'ASL bridge node IP',
        'USRP2_REMOTE_PORT': 'port ASL node listens on (default 32002)',
        'USRP2_LISTEN_PORT': 'port gateway listens on (default 34002)',
        'USRP2_NODE': 'local ASL node number (e.g. 683971)',
        'USRP2_AMI_HOST': 'AMI host — blank = same as USRP2_REMOTE_HOST',
        'USRP2_AMI_PORT': 'Asterisk Manager Interface port (default 5038)',
        'USRP2_AMI_USER': 'AMI username (manager.conf on the node)',
        'USRP2_AMI_SECRET': 'AMI password',
        # CAT
        'CAT_HOST': 'IP address',
        'CAT_PORT': 'port (1–65535)',
        'CAT_LEFT_CHANNEL': 'channel number (−1 = don\'t change)',
        'CAT_RIGHT_CHANNEL': 'channel number (−1 = don\'t change)',
        'CAT_LEFT_VOLUME': '0–100 (−1 = don\'t change)',
        'CAT_RIGHT_VOLUME': '0–100 (−1 = don\'t change)',
        # Web
        'WEB_CONFIG_PORT': 'port (1–65535)',
        'WEB_CONFIG_USERNAME': 'web UI login name (default user)',
        'WEB_CONFIG_PASSWORD': 'default "user"; blank keeps the current one',
        'WEB_LAN_NO_LOGIN': 'home network / Tailscale need no login; the tunnel always does',
        'WEB_ALLOWED_HOSTS': 'other names you open the dashboard by (IPs, hostname, tunnel already work)',
        'WEB_EXTRA_USERS': 'more logins, hashed: python3 tools/web_user.py add <name>',
        'WEB_TUNNEL_ALLOW_NO_PASSWORD': 'serve the whole UI through the tunnel with no password (not recommended)',
        'TUNNEL_SHORT_LINKS': 'spoo.me short link to the tunnel in emails; needs a non-default web password',
        'TUNNEL_SHORT_LINKS_PROXY': 'HTTP proxy for the shortener only, e.g. http://127.0.0.1:40080; blank = direct',
        'LINK_BIND': 'interface IP for the link port, blank = all',
        'LINK_SECRET': 'master for endpoint keys; blank = generated (~/.config/radio-gateway/link_secret)',
        'LINK_ENROLL_NEW': 'new endpoint names get their key on first connect; turn off once all are enrolled',
        'WEB_CONFIG_HTTPS': 'letsencrypt uses DDNS_HOSTNAME; restart to apply',
        'GATEWAY_NAME': 'shown at top of dashboard (blank = none)',
        'WEB_AUDIO_ACTIVITY': 'overall audio level in the title bar; applies as soon as you save',
        'WEB_MIC_VOLUME': 'multiplier',
        'WEB_MIC_KEY_TIMEOUT': 'seconds — hold-to-talk dead-man',
        'WEB_MIC_MAX_TX': 'seconds — max single transmission (TOT)',
        # Email
        'EMAIL_ADDRESS': 'Gmail address (sender)',
        'EMAIL_APP_PASSWORD': 'Gmail app password',
        'EMAIL_RECIPIENT': 'blank = same as sender',
        'ENABLE_ALERT_ENGINE': 'raw Prometheus-threshold alerts by email (noisy)',
        # DDNS
        'DDNS_HOSTNAME': 'dynamic hostname',
        'DDNS_UPDATE_INTERVAL': 'seconds',
        'DDNS_UPDATE_URL': 'update endpoint URL',
        # Mumble servers
        'MUMBLE_SERVER_1_PORT': 'port (1–65535)',
        'MUMBLE_SERVER_1_MAX_USERS': 'users',
        'MUMBLE_SERVER_1_MAX_BANDWIDTH': 'bps',
        'MUMBLE_SERVER_2_PORT': 'port (1–65535)',
        'MUMBLE_SERVER_2_MAX_USERS': 'users',
        'MUMBLE_SERVER_2_MAX_BANDWIDTH': 'bps',
        # Advanced
        'LOG_BUFFER_LINES': 'lines (web log viewer)',
        'LOG_FILE_DAYS': 'days (log retention)',
        'LOOP_RECORD_KBPS': 'kbps MP3 per loop-recorded bus (48 ≈ 0.5 GB/day)',
        'STATUS_UPDATE_INTERVAL': 'seconds',
    }

    # Keys with a fixed set of valid values — rendered as dropdowns
    _SELECT_OPTIONS = {
        'TX_RADIO': ['th9800', 'd75', 'kv4p'],
        'PTT_METHOD': ['aioc', 'relay', 'software'],
        'SDR_PRIORITY_ORDER': [
            ('sdr1', 'SDR1 first — SDR1 ducks SDR2 when active'),
            ('sdr2', 'SDR2 first — SDR2 ducks SDR1 when active'),
            ('equal', 'Equal — both play simultaneously'),
        ],
        'KV4P_AUDIO_PRIORITY': [('0', '0 — ducks all'), ('1', '1 — high'), ('2', '2 — low')],
        'REMOTE_AUDIO_PRIORITY': [('0', '0 — ducks all'), ('1', '1 — high'), ('2', '2 — low')],
        'KV4P_BANDWIDTH': [('0', '0 — Narrow'), ('1', '1 — Wide')],
        'AUDIO_CHANNELS': [('1', '1 — Mono'), ('2', '2 — Stereo')],
        'AIOC_PTT_CHANNEL': [('1', '1'), ('2', '2'), ('3', '3')],
        'REMOTE_AUDIO_ROLE': [('disabled', 'disabled'), ('server', 'enabled — connect to remote client')],
        'SPEAKER_MODE': [('virtual', 'virtual — metering only'), ('auto', 'auto — try device, fallback virtual'), ('real', 'real — require audio device')],
        'RELAY_CHARGER_CONTROL': ['gpio', 'serial'],
        'TTS_ENGINE': [('kokoro', 'kokoro — Kokoro ONNX (offline, high quality)'), ('edge', 'edge — Microsoft Neural (natural)'), ('gtts', 'gtts — Google Translate (robotic)')],
        'WEB_CONFIG_HTTPS': ['false', 'self-signed', 'letsencrypt'],
        'WEB_THEME': ['grey', 'blue', 'red', 'green', 'purple', 'amber', 'teal', 'pink'],
        'WEB_AUDIO_ACTIVITY': [('off', 'off'), ('glow', 'glow (amber/red)'), ('glow-amber', 'glow (amber only)'), ('bar', 'bar')],
        'CAT_LEFT_POWER': ['', 'L', 'M', 'H'],
        'CAT_RIGHT_POWER': ['', 'L', 'M', 'H'],
        'KV4P_CTCSS_TX': [('0', 'None')] + [(str(i+1), f'{t} Hz') for i, t in enumerate([
            '67.0','71.9','74.4','77.0','79.7','82.5','85.4','88.5',
            '91.5','94.8','97.4','100.0','103.5','107.2','110.9','114.8','118.8','123.0',
            '127.3','131.8','136.5','141.3','146.2','151.4','156.7','162.2','167.9',
            '173.8','179.9','186.2','192.8','203.5','210.7','218.1','225.7','233.6','241.8','250.3',
        ])],
        'KV4P_CTCSS_RX': [('0', 'None')] + [(str(i+1), f'{t} Hz') for i, t in enumerate([
            '67.0','71.9','74.4','77.0','79.7','82.5','85.4','88.5',
            '91.5','94.8','97.4','100.0','103.5','107.2','110.9','114.8','118.8','123.0',
            '127.3','131.8','136.5','141.3','146.2','151.4','156.7','162.2','167.9',
            '173.8','179.9','186.2','192.8','203.5','210.7','218.1','225.7','233.6','241.8','250.3',
        ])],
        'TTS_DEFAULT_VOICE': [
            ('1', '1 — US'), ('2', '2 — British'), ('3', '3 — Australian'),
            ('4', '4 — Indian'), ('5', '5 — South African'), ('6', '6 — Canadian'),
            ('7', '7 — Irish'), ('8', '8 — French'), ('9', '9 — German'),
        ],
        'SMART_ANNOUNCE_1_MODE': [('auto', 'auto — scheduled'), ('manual', 'manual — web UI only')],
        'SMART_ANNOUNCE_1_VOICE': [
            ('1', '1 — US'), ('2', '2 — British'), ('3', '3 — Australian'),
            ('4', '4 — Indian'), ('5', '5 — South African'), ('6', '6 — Canadian'),
            ('7', '7 — Irish'), ('8', '8 — French'), ('9', '9 — German'),
        ],
        'SMART_ANNOUNCE_2_MODE': [('auto', 'auto — scheduled'), ('manual', 'manual — web UI only')],
        'SMART_ANNOUNCE_2_VOICE': [
            ('1', '1 — US'), ('2', '2 — British'), ('3', '3 — Australian'),
            ('4', '4 — Indian'), ('5', '5 — South African'), ('6', '6 — Canadian'),
            ('7', '7 — Irish'), ('8', '8 — French'), ('9', '9 — German'),
        ],
        'SMART_ANNOUNCE_3_MODE': [('auto', 'auto — scheduled'), ('manual', 'manual — web UI only')],
        'SMART_ANNOUNCE_3_VOICE': [
            ('1', '1 — US'), ('2', '2 — British'), ('3', '3 — Australian'),
            ('4', '4 — Indian'), ('5', '5 — South African'), ('6', '6 — Canadian'),
            ('7', '7 — Irish'), ('8', '8 — French'), ('9', '9 — German'),
        ],
    }

    # Which settings the form shows, by section, in file order. Lives in
    # config_schema with the defaults so the two can't drift; both the web
    # config UI and the config file writer use it.
    _CONFIG_LAYOUT = config_schema.LAYOUT

    def _save_config(self, new_values):
        """Write every _CONFIG_LAYOUT parameter to the config file, in place.

        The file is edited, not regenerated. Lines for layout keys get their
        value replaced (keeping any inline comment); every other line --
        comments, keys the layout does not know, and [plugin.instance]
        sections such as [kv4p.vhf] -- is kept exactly as written. Layout keys
        missing from the file are appended under their section header.

        Regenerating the file from the layout alone used to delete all of
        those: any save (config form, TTS engine switch, soundboard
        categories) dropped the [kv4p.*] sections that spawn the kv4p
        endpoints, plus a dozen keys that have defaults but no layout entry.
        """
        from config_format import parse_config_value, split_inline_comment
        print(f"  [Config] Saving {len(new_values)} keys")
        config_path = self.config.config_file

        # Resolve the value to write for every layout key, as before:
        # submitted value, else current config value, else default.
        wanted = {}          # key -> formatted value text
        key_section = {}     # key -> layout section name
        section_order = []
        for section, display_name, keys in self._CONFIG_LAYOUT:
            section_order.append(section)
            for key in keys:
                if key in new_values:
                    val = new_values[key]
                elif hasattr(self.config, key):
                    val = getattr(self.config, key)
                else:
                    val = self._defaults.get(key, '')
                if key in self._HEX_KEYS:
                    try:
                        val = hex(int(val))
                    except (ValueError, TypeError):
                        pass
                if isinstance(val, bool):
                    val = str(val).lower()
                # Quote anything the reader would not give back unchanged --
                # a value containing ' #' would otherwise be truncated at the
                # next load. See config_format.format_config_value.
                wanted[key] = format_config_value(val)
                key_section[key] = section

        try:
            with open(config_path, 'r') as f:
                lines = f.readlines()
        except FileNotFoundError:
            lines = []

        seen = set()
        section_end = {}     # section -> index just past its last line
        cur = None
        out = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith('[') and stripped.endswith(']'):
                cur = stripped[1:-1].strip()
                out.append(line)
                section_end[cur] = len(out)
                continue
            # Keys inside [plugin.instance] sections belong to that plugin,
            # never to the flat layout -- leave them alone.
            in_plugin_section = cur is not None and '.' in cur
            if (not in_plugin_section and '=' in stripped
                    and not stripped.startswith('#')):
                key, _, rest = line.partition('=')
                key = key.strip()
                if key in wanted:
                    seen.add(key)
                    old_val = parse_config_value(rest)
                    if not self._same_config_value(key, old_val, parse_config_value(wanted[key])):
                        _val_text, comment = split_inline_comment(rest)
                        if comment and not comment[0].isspace():
                            comment = '  ' + comment
                        line = f'{key} = {wanted[key]}{comment}\n'
            out.append(line)
            if cur is not None:
                section_end[cur] = len(out)

        # Append layout keys the file does not have yet, grouped under their
        # section (created at the end of the file if it is missing).
        missing = {}
        for key, section in key_section.items():
            if key not in seen:
                missing.setdefault(section, []).append(key)
        if out and not out[-1].endswith('\n'):
            out[-1] += '\n'
        # Insert into existing sections from the bottom up so earlier
        # insertion points stay valid.
        existing = [s for s in section_order if s in missing and s in section_end]
        for section in sorted(existing, key=lambda s: section_end[s], reverse=True):
            at = section_end[section]
            out[at:at] = [f'{k} = {wanted[k]}\n' for k in missing[section]]
        for section in section_order:
            if section in missing and section not in section_end:
                out.append(f'\n[{section}]\n\n')
                out.extend(f'{k} = {wanted[k]}\n' for k in missing[section])

        # Write atomically via temp file
        tmp_path = config_path + '.tmp'
        with open(tmp_path, 'w') as f:
            f.writelines(out)
        os.replace(tmp_path, config_path)

    def _same_config_value(self, key, old, new):
        """True when rewriting *old* as *new* would not change what loads.

        Keeps a save from churning lines that only differ in spelling
        ('1' vs '1.0', 'False' vs 'false'), and leaves a blank line alone
        when the value being written is just the key's default.
        """
        if old == new:
            return True
        if old == '' and key in self._defaults:
            default = self._defaults[key]
            if isinstance(default, bool):
                default = str(default).lower()
            if str(default) == new:
                return True
        if old.lower() in ('true', 'false') and new.lower() in ('true', 'false'):
            return old.lower() == new.lower()
        try:
            return float(old) == float(new)
        except ValueError:
            return False

    def _wrap_html(self, title, body):
        """Wrap body content in the standard HTML shell."""
        t = self._get_theme()
        gw_name = str(self.config.GATEWAY_NAME or '').strip()
        _title_prefix = f'{gw_name} - ' if gw_name else ''
        return f'''<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_title_prefix}Radio Gateway - {title}</title>
<link rel="stylesheet" href="/pages/rig.css">
<link rel="stylesheet" href="/pages/common.css">
<style>
  :root {{
    --t-bg: {t['bg']}; --t-panel: {t['panel']}; --t-border: {t['border']};
    --t-accent: {t['accent']}; --t-btn: {t['btn']}; --t-btn-border: {t['btn_border']};
    --t-btn-hover: {t['btn_hover']}; --t-btn-active: {t['btn_active_bg']};
    --t-checkbox: {t['checkbox']};
    --t-panel-hi: {t.get('panel_hi', t['btn_hover'])};
    --t-border-hi: {t.get('border_hi', t['btn_active_bg'])};
    --t-text: {t.get('text', '#d6dee6')};
    --t-text-dim: {t.get('text_dim', '#7a8a99')};
    --t-text-mute: {t.get('text_mute', '#6b7a8a')};
    --t-ok: {t.get('ok', '#5dc47a')};
    --t-warn: {t.get('warn', '#e89d3c')};
    --t-err: {t.get('err', '#e04848')};
  }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: var(--font-base, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif);
         background: var(--t-bg); color: var(--t-text); margin: 0; padding: 20px; }}
  h1 {{ color: var(--t-accent); margin: 0 0 20px; font-size: 1.4em; }}
  h2 {{ color: var(--t-accent); margin: 10px 0; font-size: 1.2em; }}
  a {{ color: var(--t-accent); }}
  details {{ background: var(--t-panel); border: 1px solid var(--t-border); border-radius: 6px;
            margin: 8px 0; }}
  summary {{ cursor: pointer; padding: 10px 14px; font-weight: bold; color: var(--t-accent);
            font-size: 0.95em; user-select: none; }}
  summary:hover {{ background: var(--t-btn-hover); }}
  .fields {{ padding: 8px 14px 14px; }}
  .field {{ display: flex; align-items: center; margin: 4px 0; gap: 8px; }}
  .field label {{ min-width: 320px; font-size: 0.85em; color: #b0b0b0; }}
  .field input[type="text"], .field input[type="number"], .field input[type="password"], .field select {{
    flex: 1; background: var(--t-btn); border: 1px solid var(--t-btn-border); color: #e0e0e0;
    padding: 5px 8px; border-radius: 3px; font-family: monospace; font-size: 0.85em;
    max-width: 500px; }}
  .field input[type="checkbox"] {{ width: 18px; height: 18px; accent-color: var(--t-checkbox); }}
  .field .default {{ font-size: 0.75em; color: #ffffff; margin-left: 8px; }}
  .buttons {{ position: sticky; top: 0; background: var(--t-bg); padding: 10px 0;
             z-index: 10; border-bottom: 1px solid var(--t-border); margin-bottom: 10px;
             display: flex; gap: 10px; }}
  button {{ padding: 8px 20px; border: none; border-radius: 4px; cursor: pointer;
           font-size: 0.9em; font-weight: bold; }}
  .btn-save {{ background: var(--t-border); color: #e0e0e0; }}
  .btn-save:hover {{ background: var(--t-btn-hover); }}
  .btn-restart {{ background: #c0392b; color: #fff; }}
  .btn-restart:hover {{ background: #e74c3c; }}
  .btn-exit {{ background: #7d3c98; color: #fff; margin-left: auto; }}
  .btn-exit:hover {{ background: #9b59b6; }}
</style>
<script>var _T={{bg:'{t['bg']}',panel:'{t['panel']}',border:'{t['border']}',accent:'{t['accent']}',btn:'{t['btn']}',btnBorder:'{t['btn_border']}',btnHover:'{t['btn_hover']}',btnActive:'{t['btn_active_bg']}'}}</script>
</head><body>{body}</body></html>'''

    def _generate_html(self):
        """Build the full HTML page with form inputs grouped by section.

        Uses _CONFIG_LAYOUT as the single source of truth for sections and key order."""
        # Reload config from file to pick up any external edits
        self.config.load_config()

        # Build form HTML from canonical layout
        form_parts = []
        for idx, (section, display_name, keys) in enumerate(self._CONFIG_LAYOUT):
            fields_html = []
            for key in keys:
                cur_val = getattr(self.config, key, '')
                default_val = self._defaults.get(key, None)
                field = self._render_field(key, cur_val, default_val)
                fields_html.append(field)

            open_attr = ''
            form_parts.append(
                f'<details{open_attr}><summary>{display_name}</summary>'
                f'<div class="fields">{"".join(fields_html)}</div></details>')

        body = (
            ''
            '<form method="POST" action="/config">'
            '<div class="buttons">'
            '<button type="submit" name="_action" value="save" class="btn-save">Save</button>'
            '</div>'
            + ''.join(form_parts) +
            '</form>'
            '<script>'
            'var _dirty=false;'
            'document.querySelector("form").addEventListener("input",function(){_dirty=true;});'
            'document.querySelector("form").addEventListener("submit",function(){_dirty=false;});'
            'window.addEventListener("beforeunload",function(e){if(_dirty){e.preventDefault();e.returnValue="";}});'
            '</script>'
        )
        return self._wrap_html('Config', body)

    def _render_field(self, key, cur_val, default_val):
        """Render a single config field as HTML."""
        import html as html_mod

        is_bool = isinstance(default_val, bool) if default_val is not None else isinstance(cur_val, bool)
        is_sensitive = key in self._SENSITIVE_KEYS
        select_opts = self._SELECT_OPTIONS.get(key)

        if is_bool:
            checked = ' checked' if cur_val else ''
            # Hidden field ensures unchecked boxes submit 'false'
            inp = (f'<input type="hidden" name="{key}" value="false">'
                   f'<input type="checkbox" name="{key}" value="true"{checked}>')
            default_str = str(default_val).lower() if default_val is not None else ''
        elif select_opts is not None:
            # Dropdown for fixed-value parameters
            cur_str = str(cur_val).lower().strip() if cur_val is not None else ''
            # Handle int values (e.g. TTS_DEFAULT_VOICE)
            if isinstance(cur_val, int):
                cur_str = str(cur_val)
            options = []
            for opt in select_opts:
                if isinstance(opt, tuple):
                    val, label = opt
                else:
                    val = label = str(opt)
                selected = ' selected' if str(val) == cur_str else ''
                options.append(f'<option value="{html_mod.escape(val)}"{selected}>{html_mod.escape(label)}</option>')
            inp = f'<select name="{key}">{"".join(options)}</select>'
            default_str = str(default_val) if default_val is not None else ''
        elif is_sensitive:
            # Never ship secrets to the browser. type="password" masked these
            # visually while the real value still sat in value="..." — readable
            # via View Source by anyone who could load /config.
            # Not type="password" either: that made Chrome treat /config as a
            # login page and fire password-reuse warnings on the rotating
            # trycloudflare hostname. There is no login here, so no password field.
            # Blank on submit means "keep the stored value" (handle_config_form).
            placeholder = 'set — leave blank to keep' if cur_val else 'not set'
            inp = (f'<input type="text" name="{key}" value="" autocomplete="off" '
                   f'placeholder="{html_mod.escape(placeholder)}">')
            default_str = '(hidden)'
        elif isinstance(cur_val, (int, float)) and not isinstance(cur_val, bool):
            val = str(cur_val)
            # Use text input for numbers to support hex
            if key in self._HEX_KEYS:
                val = hex(int(cur_val)) if isinstance(cur_val, int) else val
            inp = f'<input type="text" name="{key}" value="{html_mod.escape(val)}">'
            default_str = str(default_val) if default_val is not None else ''
            if key in self._HEX_KEYS and isinstance(default_val, int):
                default_str = hex(default_val)
        else:
            val = html_mod.escape(str(cur_val)) if cur_val else ''
            inp = f'<input type="text" name="{key}" value="{val}">'
            default_str = html_mod.escape(str(default_val)) if default_val is not None else ''

        # Build hint: field-specific hint + default value
        hint_parts = []
        field_hint = self._FIELD_HINTS.get(key)
        if field_hint:
            hint_parts.append(field_hint)
        if default_str:
            hint_parts.append(f'default: {default_str}')
        hint_text = ' | '.join(hint_parts)
        hint_html = f'<span class="default">{hint_text}</span>' if hint_text else ''

        # Add visual separator before the first key of each smart announce slot
        sep = ' style="margin-top:18px; border-top:1px solid var(--t-border); padding-top:12px"' if key in self._GROUP_SEPARATOR_KEYS else ''
        return (f'<div class="field"{sep}>'
                f'<label for="{key}">{key}</label>{inp}{hint_html}'
                f'</div>')
