# Changelog

All notable changes to Radio Gateway.

## [Unreleased]

### Fixed
- **Soundboard could hold a radio keyed through two clips.** A second press while the first clip was still loading
  queued both, and a Stop at that moment was ignored. Either one now cancels the clip that is loading.
- Short soundboard clips were never heard: the sound went out before the radio was really transmitting. Every clip now
  waits `PLAYBACK_PTT_SETTLE_MS` (450 ms) after keying, or not at all if the radio is still keyed from the last one.
- Silent endings are trimmed off soundboard clips and the station ID, so the radio no longer stays keyed on nothing.
- A test loop file that can't be played no longer leaves loop mode on, which would have repeated the next clip forever.
- **SDR: no more dropouts 10-30 minutes after a start or a stall.** The patched rtl_airband worked off a backlog, then
  kept removing audio until the buffer ran dry: it asked for twice the correction it can apply, and the rest piled up.
  Needs `tools/rtl_airband/build.sh` and an SDR restart.

### Changed
- The log names every clip pressed, started, finished, stopped or cancelled.
- rtl_airband counts why each squelch closed, and can save the raw input around a choppy burst (`tools/rtl_airband/build.sh`).

## [9.1.0] -- 2026-12-28

> **Upgrading:** `git pull`, then restart the gateway. Link endpoints update themselves; old config files still load.
> - **Transmit buttons are now press-and-hold** on every radio page, not toggles. The old toggle commands still work for scripts.
> - **Opening the dashboard by a name the gateway doesn't know gives error 421.** IP addresses, localhost, this machine's
>   name, `*.ts.net`, `DDNS_HOSTNAME` and the tunnel need nothing; add any other name to `WEB_ALLOWED_HOSTS`.
> - **SDRplay RSPduo on Arch:** run `tools/soapysdrplay3/build.sh` to get the USB bulk-mode driver, then restart
>   `sdrplay.service` and the gateway.
> - **claude.ai connector:** `pip install -U "mcp>=1.30,<2" "starlette>=1.3.1" "python-multipart>=0.0.31"`, then
>   `systemctl --user restart rg-remote-mcp`.
> - **Fleet tools log in to endpoints with SSH keys.** Without keys, set `RG_ENDPOINT_SSH_PASSWORD` for the MCP server.
> - **IC-7100 endpoint:** copy `tools/ic7100_link_plugin.py` to its computer by hand, as usual.
> - Start-up names any retired settings still in your config file; those lines can be deleted.

### Highlights

**Radio and audio**
- Transmit is hold-to-talk everywhere, and the gateway unkeys by itself 2.5 s after a page stops responding.
- Tone 400 and Tone 1k buttons on every radio that can transmit.
- SDR: a watchdog restarts the audio processes if one dies and recovers from an unplugged receiver. The new bulk-mode
  driver ran a 4-hour test on an RSPduo without losing a sample; the default mode lost some every few hours.
- KV4P: receive audio at the right pitch, settings that survive a reconnect, a high-pass filter that really filters,
  tones sent when picked, a typed frequency that stays put, and recovery after a USB replug.
- AllStar and browser audio: no more gaps at the start of an over, and the end of an over is no longer cut or late.
- Speech: when Microsoft's Edge voices fail or take longer than 3 s, Kokoro speaks instead, and the page shows what
  really happened. Temporary speech files no longer pile up in `/tmp`.
- Mumble: one voice gate per bus, and the end of an over is no longer clipped after a pause.
- Broadcastify reconnects are handled by one thread, so two recoveries can't collide.

**Dashboard**
- One card per device on the Endpoints page, a better phone layout, readable errors instead of silent failures, and no
  polling from a hidden tab.
- The Processes page also lists child processes, related services and the offload workers.
- The audio activity glow is a setting: off, amber/red, amber only, or a bar.
- Aircraft map: new installs leave out CARTO's base maps, which now need an API key.

**Security and privacy**
- Names and text received by radio are escaped on the web pages; a beacon could run script in the dashboard.
- Host check against DNS rebinding, security headers, size and time limits, a script hole in the manager pages closed,
  a stricter claude.ai connector, SSH keys for the fleet tools and an exact sudoers list.
- The text of speech, CW and chat messages is no longer written to the log.

**Reliability**
- The gateway stops in about 4 s instead of 10, with no reconnect attempts on the way down.
- Start-up is a list of steps and the status page is built in parts, so one broken part no longer takes down the rest.
- Faults that used to be swallowed silently are logged.
- New tests found and fixed three bugs: APRS stations sending compressed positions between about 40 and 60 degrees north
  were dropped, some packet bytes were decoded wrong, and daily jobs ran about 6 minutes early.

**Code**
- 49 settings that did nothing are retired, and about 500 lines of unused code are gone, including an `/exit` route that
  could stop the service for good.
- Large files and the four longest functions are split, copies merged into shared helpers, page scripts moved into their
  own files, and endpoints download less. The test files went from 94 to 142.

### Details

- **Aircraft map without CARTO**: CARTO's base maps now need an API key and stamp that over every tile. `install.sh` removes
  them from SkyAware (`scripts/skyaware_drop_carto.py`, which also fixes an existing install); OpenStreetMap is the default.
- **TTS falls back to Kokoro when Edge fails or is slow**: Microsoft drops Edge connections and edge-tts retries
  quietly, so a send took 4-13 s or failed. Edge now gets `TTS_EDGE_WAIT_SECS` (3 s) to produce its first audio,
  then Kokoro speaks with its default voice (`TTS_EDGE_FALLBACK`, on). `/tts` answers once the speech is made, with
  the engine that spoke, how long it took and why it fell back, and the Operate page and `radio_tts` show that
  instead of "Sent — playing". Every speak logs engine and time. `tts_*` temp files are deleted (every successful
  speak used to leave one in /tmp).
- **Faster, quieter shutdown**: radios are unkeyed first as before, then the supervisor's children, plugins
  (AllStar x2), speaker ID / transcription and the background services stop side by side, each with its own time
  limit. The TH-9800 audio reader and Broadcastify no longer reconnect while the gateway is stopping.
- **Mumble VAD gate per bus**, and the release tail is kept after a second pause in speech (it used to close at
  once, clipping the end of an over). The gateway's own gate no longer starts open.
- **Faults that were swallowed now log** (once per place per 5 minutes): HPF/LPF/gate errors, TH-9800 AIOC write
  errors, AllStar sends, the loop recorder's encoder, endpoint status frames, bad saved SDR settings and more.
- **APRS settings retired**: `PACKET_APRS_COMMENT`, `PACKET_APRS_SYMBOL`, `PACKET_APRS_BEACON_INTERVAL` and
  `PACKET_DIGIPEAT` did nothing (no beacon or digipeat is sent). Gone from the form; old configs still load.
- **Code**: the four longest functions are split (bus tick loop, `/mixer`, Broadcastify connect, endpoint `main`);
  page scripts live in `web_pages/<page>.js`; pages use the common.js helpers (`esc`, `toast`, `fmtBytes` /
  `fmtRate`, `themeColor`, `MAP_START`) instead of their own copies. Endpoints update themselves once
  (`link_endpoint.py` changed).
- **Windows client**: a device that needs resampling and finds soxr missing now says so.

- **Speech, CW and chat text stays out of the log**: detailed logging printed what was sent, and scheduled announcements
  printed theirs always. The log now has the engine, time and length only.
- **KV4P high-pass filter works**: it failed on every chunk and passed the audio through unfiltered, unnoticed until
  swallowed errors were logged.
- **Log page**: lines that mention CAT are no longer coloured like warnings.

- **Audio activity is a setting** (`WEB_AUDIO_ACTIVITY`, Settings > Web): off, glow (amber/red, the default), glow (amber
  only) or bar. It replaces the System menu item, applies as soon as you save, and is the same in every browser.
- **Unknown host names are refused (DNS rebinding)**: a website can point its own name at the gateway's LAN address
  and then drive the dashboard from a browser on your Wi-Fi, because Origin and Host both carry its name. Requests
  naming a host the gateway doesn't know now get 421. IP addresses, localhost, names without a dot, `*.ts.net`,
  this machine's hostname (also as .local / .lan / .home), `DDNS_HOSTNAME` and the tunnel need no setting; `WEB_ALLOWED_HOSTS` adds more,
  `*` turns it off. Docker/Podman bridges on this machine no longer count as the home network for `WEB_LAN_NO_LOGIN`.
- **Security headers, limits and timeouts**: the gateway's own pages carry nosniff, `X-Frame-Options: SAMEORIGIN` and
  a loose CSP (`WEB_CSP` to change or switch off; proxied apps keep their own). POST bodies are capped at 1 MB
  (uploads and proxies higher) and a bad `Content-Length` is refused. A client that goes quiet is dropped after 60 s,
  and with HTTPS on the TLS handshake runs on the request's own thread, so one stalled client no longer blocks new
  connections. `/manager/view` and `/manager/edit` answer only for the three manager documents (reflected XSS).
- **Remote MCP connector**: wrong passphrases are throttled per IP, so a stranger can't lock you out; a full client
  table refuses new clients instead of evicting yours; `close-registration` / `open-registration` commands; the
  login page lists the writes instead of saying "read-only"; a loopback caller counts as local only with a local
  Host. `manager_run` is no longer served remotely. `MANAGER_ALLOWED_TOOLS` (optional) runs the Fleet Manager's
  `claude -p` with an allowed-tools list instead of skipped permissions.
- **Fleet MCP tools use SSH keys**: `endpoint_ssh` / `endpoint_reboot` log in with keys (host keys remembered on first
  contact) instead of `sshpass -p user`, and refuse tunnel endpoints, whose address is the gateway itself.
  `config_read` hides `WEB_EXTRA_USERS` hashes. `install.sh` grants `sudo tee` only on the three SDR config files.
- **Tone 400 and Tone 1k on every radio that can transmit**: the TH-9800, KV4P, D75, IC-7100 and AllStar pages, and
  every transmitting endpoint on the Endpoints page. Five seconds, press again to stop. One player for all of them
  (`tone_player.py`): it refuses a radio that is already transmitting or TX-muted, says why a radio didn't key, and always
  releases it. The KV4P page's old Stop button started a 440 Hz tone; it is gone.
- **KV4P page**: a typed frequency stays until you press Set or Enter (the page put the old one back after 5 s, and Enter
  did nothing), and setting RX no longer moves a separate TX frequency.
- **SDR watchdog**: nothing restarted rtl_airband or a tuner's parec if one died while running. Now a dead parec is
  restarted on its own, missing rtl_airband processes get a full SDR restart, with waits of 10 s to 5 min and at most
  5 tries, each logged and shown in the SDR status. Deliberate restarts (daily, retune, the SDR page) hold
  `_restart_lock` and the watchdog stays out of their way, as it does while the gateway shuts down.
- **SDR receiver unplugged and replugged**: rtl_airband doesn't exit when that happens, it only goes silent, so the SDRs
  stayed dead until a restart. The watchdog now watches the receiver on USB, stops rtl_airband while it is
  unplugged and restarts it when it is back.
- **KV4P replugged but deaf**: a board that didn't answer after a replug was taken for one with old 1.x firmware and
  shown as connected, with no audio. That connect now counts as failed, and the board is reset and tried again.
- **Processes page shows more**: besides ProcessSupervisor's own processes, the gateway's other child processes, the
  related systemd services and the offload workers, each with state, uptime and who looks after it. View only.
- **Broadcastify recovery rebuilt around one owner thread**: every detector used to start its own reconnect worker,
  held apart by four locks, an epoch and a watchdog. Now detectors only report and one thread reconnects, so two
  recoveries can't overlap. Waiting for the mount after a drop or a 403, confirming bytes move, and the encoder
  write deadline are unchanged. The stream status now shows the recovery state.
- **Logging off the realtime tick**: the log file is written by its own thread.
- **One way to do common audio things**: one meter fall-off helper; source boosts above 100% now round off like sink
  gain instead of clipping hard; Kokoro/Edge/gTTS are driven from one place for both speech and the announcer.
- **Names**: `ptt.py` is `relays.py`; code reads only `ENABLE_TH9800` (`ENABLE_CAT_CONTROL` still works in the file);
  the TH-9800's routing ids are named once in `audio_registry`.
- **Gateway services**: link endpoint state, TTS and mute switches are objects of their own (`gw.link`, `gw.tts`,
  `gw.mutes`); the old attribute names still work.

- **Dead code removed** (about 500 lines): functions, methods and attributes nothing in the repo calls or reads,
  found by checking every name against code, pages, scripts, route tables and string dispatch. Among them
  `BusManager.update_radio_reference` (buses read the live endpoint list now), seven unused `GDriveClient`
  wrappers, repeater-database lookups, three link-server helpers, write-only state in the SDR plugin and on the
  gateway, two JS helpers and unused CSS rules. `POST /exit` is gone too: nothing called it, and it stopped the
  service for good (systemd does not restart a clean exit).
- **No stutter at the start of an over in the browser**: the PCM player filled its 200 ms cushion only once, after
  pressing play. After any pause it played with none, so each slightly late chunk was a gap. It now fills it again.
- **AllStar receive has a cushion** of one 50 ms chunk per over: 20 ms frames into 50 ms ticks could leave a hole.
  The last scrap of an over (up to 50 ms) is played with it; it used to come out as a blip in front of the next one.
- **The PCM button's tooltip counts gaps** heard in the browser, to tell a late network from bad audio.
- **KV4P settings survive a quick reconnect**: a KV4P reports its config defaults until the gateway has sent the saved
  settings back. If it dropped and reconnected within that time, as after an update, the defaults were saved and the
  tones and boost were lost. Its reports are now saved only once the restore is done.
- **Packet and automation tests, and three fixes they found**:
  - Compressed APRS positions between about 40.5 and 60.3 degrees north were dropped. The parser took a digit in
    the second byte to mean "not compressed", but base 91 latitude bytes include digits. Overlay symbol tables
    (A-Z, a-j) now work as well.
  - KISS un-escaping kept the TFEND/TFESC byte instead of turning it back into 0xC0/0xDB. Framing is now
    `packet.kiss.KissDecoder`, tested with the stream split at every byte.
  - Daily automation tasks with `jitter=` drew a new random offset on every 30-second check, so they ran about 6
    minutes early on average for a 10-minute jitter. The offset is now drawn once a day.
  - New tests: `tests/test_kiss_parser.py` (KISS, AX.25 path, uncompressed/compressed/object/Mic-E positions,
    weather) and `tests/test_automation_scheduler.py` (schedule and option parsing, interval, daily, max_runs,
    start_now, overnight window). Expected values come from the specs, not from the code's own output.
- **Config page off the menu**: System → Config is gone from the menu, since settings are changed in
  `gateway_config.txt`. The page still works at `/config`.
- **Ids in data-* attributes**: the routing, recorder, recordings and denoise pages no longer splice bus ids or file
  names into `onclick="fn('...')"` strings. Each control carries its id in an escaped `data-*` attribute and its
  handler reads `this.dataset`, so a name with a quote in it can't break the button. The events and handlers are the
  same as before. `tests/test_page_escaping.py` fails if one comes back.
- **AllStar panel in web_pages**: the `/usrp` and `/usrp2` control panel moved from a 380-line Python string in
  `plugins/usrp.py` to `web_pages/usrp.html`. It renders byte-for-byte the same, and editing it no longer means
  doubling every backslash (the cause of the 2026-08-03 dead-panel bug). The node number and label are now
  HTML-escaped when filled in.
- **Page scripts in files**: the shell, routing, SDR and IC-7100 pages' scripts (4,100 lines between them) moved out
  of the HTML into `web_pages/shell.js`, `routing.js`, `sdr.js` and `ic7100.js`, unchanged. Editors and linters now
  see them as JavaScript, and the browser revalidates them like the other page files. A page whose `/pages/` script is
  missing fails `tests/test_page_script_deps.py`; the boot test fetches each one.
- **Gateway link split**: the gateway's half of `gateway_link.py` (`GatewayLinkServer`, key enrollment,
  `PttTimeOutTimer`, `PttHolds`, about 900 lines) is now `link_server.py`. `gateway_link.py`, the file every endpoint
  downloads, keeps only what endpoints use, so endpoint updates are smaller. The update bundle's file list is
  unchanged, and `tests/test_endpoint_bundle.py` fails if it grows or if `gateway_link.py` stops importing on its own.
- **Web backend**: every JSON reply that was written out by hand (61 of them) goes through `web/reply.send_json()`; a
  client that hangs up mid-reply no longer raises. `tests/test_route_table.py` resolves every route in the dispatch
  tables, so a typo or a moved handler fails a test instead of a page. `web_routes_get.py` lost the proxies
  (`web_routes_proxy.py`), the self-update downloads (`web_routes_updates.py`) and the manager pages
  (`web_routes_manager.py`); `web_server.py` lost the config form (`web/config_form.py`) and the routing page's status
  (`web/routing_status.py`).
- **Audio trace**: each row is a `TraceRow` built by field name from one list (`audio_trace.TRACE_FIELDS`), which the
  dump's columns follow, so the writer and the reader can no longer drift apart. The 755-line dump is eleven section
  functions; its output is unchanged.
- **The second AllStar node is a config section.** The AllStar plugin reads its node from `USRP_*` or, for the second
  node, `USRP2_*`, and names its routes and state files after its id. `plugins/usrp2.py` is now three declarations
  instead of a subclass that copied every config value into a stand-in object to rename eight of them.
- **One resampler for chunked audio**: `gateway_link.StreamResampler` (numpy only, resample_poly's filter by default,
  state carried across chunks). The transcriber's 48 to 16 kHz and the AllStar link's 8 to 48 and 48 to 8 kHz use it;
  AllStar loses about 7 ms of latency (it used to hold back filter context instead). The D75's RX upsampling was linear
  interpolation, which left images of the radio's audio above 4 kHz; it now filters them out. The D75's TX filter is
  unchanged.
- **D75 and IC-7100 endpoints share their gain and settings-file code** (`gateway_link.clamp_gain_db`, `db_to_linear`,
  `save_settings_json`, `load_settings_json`). Each plugin keeps its own copy for an endpoint whose `gateway_link.py` is
  older (the MX gets the IC-7100 plugin by hand).
- **One lookup for every source and radio by routing id** (`audio_registry.py`), used by the bus manager, the routing
  page's gain and mute controls and the mixer. The routing page can now reach EchoLink's gain and mute, and the mixer
  resolves any routing id. The `gw.kv4p_plugin` stand-in for the old in-core KV4P is gone: the `y` key, the mixer's
  KV4P mute and the trace use the first KV4P endpoint directly, and the routing levels no longer send the unused
  `kv4p` / `kv4p_tx` entries.
- **BusManager**: `routing_config.json` is parsed once per change instead of on every read (six places opened it
  themselves); one `source_registry()` lists every audio source with its listen-bus priority, replacing two separate
  lists (an EchoLink source could be on the primary listen bus but not on any other bus); each passive sink is a
  method found by sink id, on the tick and on its drain thread, in place of two long if/elif chains.
- **`/status` is built from one part per subsystem** (`core/status.py`: general, levels, AllStar, processing, CAT,
  handhelds, links, playback, streaming, services, start-up). The output is the same, plus `startup_failed` (start-up
  steps that raised, which also show as a toast). A part that raises now costs only its own keys and is named in
  `status_errors`; before, one exception made the whole `/status` fail.
- **The boot and plugin tests are safe on the gateway box**: `tests/_offbox.py` stubs hidapi, PyAudio, pyserial, the
  KV4P driver and Bluetooth even where the real ones are installed, refuses external programs and `/dev`, uses a
  scratch HOME and rebinds fixed ports, so neither test can reach a radio, a settings file or a live port.
- **Start-up is a list of named steps.** `gateway_setup.SETUP_STEPS` lists the 25 setup phases in order with the reason
  for each constraint, and `run()` builds its subsystems from `SUBSYSTEM_STEPS`. Each step is timed and isolated: one
  that raises is reported and the rest still run (before, one exception in a phase stopped every later phase and the
  gateway exited). Slow steps (over 2 s) are printed. `tests/test_startup_steps.py` checks the order.
- **Every gateway attribute is declared in one place** (`RadioGateway.__init__` and `_declare_setup_attrs`), so code
  that holds the gateway reads `gw.name` directly: about 300 `getattr(gw, 'name', None)` and `hasattr` checks are gone.
  `getattr` stays only where the gateway itself may be absent (a transcriber or plugin built without one).
  `tests/test_gateway_attrs.py` fails if an attribute is set somewhere without being declared, and `tests/_gw.py`
  builds test gateways from the declarations. The text `!status` now lists the announcement input (it looked for an
  attribute that never existed).
- **Endpoint heartbeat after a reconnect**: the heartbeat thread now holds its own connection's stop flag. It looked the
  flag up by name, so one still busy in a slow send when the link reconnected picked up the new connection's flag and
  kept running beside the new heartbeat.
- **Tests**: a boot smoke test starts the whole gateway with every radio off and checks that it serves its pages and
  stops; every plugin, in the gateway and on the endpoints, is loaded and its `setup()` run, also beside an older
  `gateway_link.py`. The two start-up faults of 2026-12-27 fail it.
- **Lint**: Python 3.11 syntax for the whole repo (the endpoints are on Debian 12), unused variables and the bugbear
  checks are errors; except/pass and very long functions are held at today's count by `tests/test_lint_ratchet.py`.
- **SDRplay driver in USB bulk mode** (`tools/soapysdrplay3/`, Arch): the installer now builds SoapySDRPlay3 with its bulk
  option and three small patches. In the default mode an RSPduo lost samples and the audio got choppy every few hours; a
  4-hour bulk run lost none. An installed stock driver is replaced; the AUR package is the fallback.
- **Endpoints page: one card per device**, with a raised title bar and a gap between cards; an offline endpoint's card
  has a red edge. Displays and workers look the same.
- **KV4P tones are sent when you pick them**, like power and bandwidth. They needed a separate "Set CTCSS pair" press,
  and the menu went back to None if that came more than 5 seconds later.
- **Security: APRS, Winlink and endpoint names are escaped on the web pages.** The packet page put APRS calls,
  paths and comments, Winlink subjects and gateway directory fields into the page raw, so a beacon with HTML in its
  comment ran script in the logged-in dashboard. Endpoint names were raw in the shell's meter strip and inside the
  endpoint cards' button handlers. One `esc()` in `common.js` replaces the page copies.
- **Failures show up**: `postJson`/`getJson` turn a non-JSON reply (a login page, a proxy error) into a readable error,
  a JSON error reply keeps its message, and a failed request nobody handled shows a toast. One `toast()` for every
  page.
- **Polling pauses while the tab is hidden** (the shell polled about 6 times a second from a phone in a pocket) and
  catches up when it is shown again.
- **Phone layout**: the shell is one screen tall with only the page scrolling (it had two nested scroll areas and the
  iOS 100vh gap); wide tables scroll sideways inside their card.
- **SDR channel Remove, SDR Apply and Transcriber Restart ask first.** Remove names the channel and is refused if the
  gateway's list no longer matches the page.
- **Pages load faster**: ETag revalidation and gzip for `/pages/*` and the page routes; `rig.css` is linked directly
  instead of through an `@import`; the routing page no longer loads 284 KB of dagre it never used; Leaflet loads with
  an integrity check; the Operate page's helpers moved from `common.js` to `operate.js`.
- **`/controls` redirects to the dashboard's Operate page** (it was an unlinked second copy of Operate and Endpoints).
  Processes is in the System menu.
- **Accessibility**: muted text is AA contrast (`--t-text-mute` 5.0:1); packet tabs, Winlink rows, report headers and
  clear buttons work from the keyboard; inputs without a label get their placeholder as an accessible name.
- The aircraft page shows its "ADS-B unavailable" panel when dump1090 is down (an iframe never reported the error).

- **Fixed a rare tick error** when a link endpoint connected or dropped mid-tick ("dictionary changed size during
  iteration"); every loop over the endpoints now walks a copy.
- **Gains and endpoint settings survive a crash mid-save**: `source_gains.json` and the D75 and IC-7100 endpoint
  settings (gains, TX interlocks) are written to a temp file and renamed.
- **IC-7100 gain soft-clips** above 0 dB like the other endpoints (it hard-clipped, flat-topping HF transmit audio).
  Copy `tools/ic7100_link_plugin.py` to the MX by hand as usual.
- **D75 transmit audio is low-pass filtered** before it drops to 8 kHz for Bluetooth; anything above 4 kHz used to
  alias into the band.
- Transcription-feed and Broadcastify-combine errors are logged every 5 minutes instead of once per run.
- The station ID for periodic announcements is decoded in the background, never on the audio tick, and only once.
- The fart button downloads its samples in the background instead of inside the web request.
- Plugins load once, as `plugins.<name>`; the loader no longer puts `plugins/` first on `sys.path`. A plugin module
  can name its class with `PLUGIN_CLASS`. The endpoint plugin base is now `gateway_link.EndpointPlugin`
  (`RadioPlugin` still works), so it no longer shares a name with the in-gateway plugin Protocol.
- Removed: `gateway_utils.py`, `tools/fix_config.sh`, unused compatibility shims, and the plugin `on_bus_attach` /
  `on_ptt_change` hooks that the gateway never called.

- **Transmit is hold-to-talk on every radio page.** The D75, KV4P and endpoint PTT buttons were toggles (D75 and the
  endpoint cards guessed the current state), and the TH-9800 latched on one click, so a stray tap on a phone kept a
  radio keyed until the time-out. Now the radio is keyed only while the button is held (pointer, Space or Enter); the
  page re-sends the key every second and the gateway unkeys by itself 2.5 s after the keepalives stop (tab hidden,
  phone locked, network gone). One `holdToTalk()` in `common.js`; new `ptt_hold` on `/linkcmd`, `/d75cmd`, `/kv4pcmd`
  and `MIC_PTT_HOLD` on `/catcmd`. The old toggle commands still work for scripts and MCP tools. IC-7100 unchanged.
  Only a press keys: a keepalive or press that arrives after the release, or a keepalive after a network stall, is
  refused (it used to key the radio for another 2.5 s), and a key-on the time-out withholds is reported as not keyed.
- **Bus auto-PTT uses `PTT_TIMEOUT_SECONDS`** for its forced unkey (it was a separate hard-coded 180 s; with the
  time-out off it stays at 180 s).

- **45 settings that did nothing are retired**: VOX, APRS-IS, the old ALSA SDR knobs (mix ratio, buffer multiplier,
  watchdog), the PTT/TTS/announcement delays, the stream health and format keys, the D75 gate and filter values (the
  endpoint does its own processing), `HEADLESS_MODE`, `START_CLAUDE_CODE` and others. They are off the web form; a
  config file that still sets one loads as before, with one startup line naming the keys that can be deleted.
- **`SDR2_DUCK` now applies to tuner 2** (both tuners used `SDR_DUCK`), and **`PACKET_DIREWOLF_PATH` is used** to start
  direwolf (it was always `/usr/bin/direwolf`).
- **Code reads `cfg.KEY` everywhere** (381 `getattr(config, 'KEY', fallback)` reads converted). 63 of those fallbacks
  disagreed with the schema, so tests with stub configs ran on other defaults; `tests/_cfg.stub_config()` now builds
  stubs from the schema. `test_config_schema` fails on a new `getattr` fallback or a key nothing reads.

- **Security: update the claude.ai connector's packages** (`mcp` 1.30, `starlette`, `python-multipart`). Older ones let
  anyone who could reach the public login page use up memory or CPU. Existing installs: `pip install -U "mcp>=1.30,<2"
  "starlette>=1.3.1" "python-multipart>=0.0.31"`, then `systemctl --user restart rg-remote-mcp`.
- **Silero VAD 6.3**: catches the start of a transmission better, so fewer clipped callsigns. It also opens on more
  short noise bursts.
- **Parakeet v2 weights re-exported upstream (2026-12)**: returns blank text less often on radio clips. The Hugging
  Face cache never refreshes by itself: delete `models--istupakov--parakeet-tdt-0.6b-v2-onnx` to get the new ones.
- Pat 1.1.0 and edge-tts 7.4.2 for new installs.
- **Edge voices follow Microsoft's list**: Oliver replaces Ryan (2) and Hollie replaces Libby (25), and Hyunsu
  multilingual is new (48). Maisie, Sonia and Thomas are gone: Microsoft retired them and they had become copies of
  Hollie and Oliver. Other numbers are unchanged. Kokoro's `af_isabella` is removed, it never existed in the model.
- **Only voices that speak English are listed**: Kokoro 28 (was 54), gTTS 9 accents (was 22), Edge 45. Numbers are
  unchanged; a saved voice that is gone falls back to the default.
- **Pi panel: the dot beside each radio now shows its power**, not audio: green = on, grey = off, red = transmitting,
  green ring = connected but unknown. An AIOC radio (TH-9800, Pi4b) counts as on for 15 minutes after its last audio or
  CAT data. `/status` has a new `radio_on` for the gateway's own radios.
- **Fixed a rare startup race** between the numba warm-up and a plugin importing scipy, which could leave the AllStar
  plugin unloaded (seen in the tests, not on a live gateway).
- **KV4P receive audio plays at the right pitch.** It was 5% low, and the endpoint sent 21 chunks a second to a gateway
  that plays 20. The plugin now sends exactly 20, with silence in place of audio the radio never sent. Needs a gateway
  restart.
- **Receive audio gaps are logged with the time**: `[Link] <name>: receive audio gap` in the gateway log for every link
  radio, and in the KV4P endpoint log each pause in the radio's audio (late or lost) and each stall of the audio loop.
- **KV4P settings are saved only when they change, away from the audio.** Every status (about 3 a second) rewrote
  `endpoints_state.json` on the thread that takes in the radio's audio, so a busy disk could hold the audio up. Needs a
  gateway restart.

## [9.0.0] -- 2026-12-21

> **Upgrading:** `git pull`, then restart the gateway. Link endpoints update themselves.
> - The UV-32 pages are gone (the reason for the major version). Use wavexradio.com's flasher and channel editor.
> - `RELAY_CHARGER_CONTROL` is now honoured and defaults to `gpio`: set it to `serial` if your charger relay is serial.
> - A TX mute set on a link radio now takes effect. If a radio stops transmitting, check its TX mute.

- **Radio desk page** (Audio menu, `/desk`): pick what each radio does (listen, record, transcribe, Broadcastify, sound
  preset) and which radio each talker goes out on. The busses and wires are made behind it (`radio_desk.py`). Has undo
  and scenes (saved in the git-ignored `radio_scenes.json`). The Routing editor stays, and shows the same setup.
  Its meters look and move like the level strip at the top, with a transmit lane.
- **The level strip updates five times a second** (was once), and shares each reading with the Radio desk page, so the
  two sets of meters move together.
- **Pi panel: the level bars match the web page's level strip.** Receive and transmit each have their own half of the
  bar, with the same colour zones, peak mark and motion.
- **An out-of-date Routing page can't undo newer changes.** Saving in a tab left open used to put back every wire as that
  tab last saw it, losing changes made since on the Radio desk. The gateway now refuses, and the page offers to reload.
- **Menu: Routing is now "Routing editor (advanced)"**, under the Radio desk, which is the everyday page.
- **Overview: the Activity panel's audio bars are grey**, like the connection bars under them. In green they looked like
  level meters.
- **TX mute stops link radios transmitting.** On the Routing page the TX mute of a KV4P, IC-7100, Pi4B or D75 set a flag
  nothing read, so the radio still keyed and sent audio, and the key showed the RX mute instead. A muted radio is now
  never keyed on any bus, muting in mid-over unkeys it, and the setting is the one the Endpoints page uses.
- **A routing change restarts only the busses it touches** (`BusManager.apply_changes`). One new wire used to stop all of
  them, cutting the Broadcastify feed, recordings and anything on air. Changes to a Listen bus still restart everything.
- **`connect`, `disconnect` and `delete_bus` take effect at once.** They wrote the file, but the running busses kept the
  old wiring until the next Save. This includes the Claude connector's `routing_connect` and `routing_disconnect`.
- **Routing editor:** adding a bus keeps unsaved wires, deleting a bus asks first, and the Save key says when wires are
  waiting. Deleting a bus no longer cuts a source with the same id from its other busses.
- **Endpoints page: the 24 h link history no longer looks like an RX meter.** It was a green bar in the same box as the
  audio meters; it is now a thin gray line with red blocks where the link was down.
- **Link endpoints: the local journal stays live after a self-update.** The restart dropped `python -u`, so lines were
  written in blocks of up to 15 minutes, stamped with the wrong time. The gateway's own copy was always right.
- **D75 link: pick the Bluetooth adapter** on a host with two: `--plugin-config-json '{"adapter": "<address>"}'`.
- **Repeaters and GPS pages: the buttons work again.** Both called `postJson()` from `common.js` without loading it,
  so tuning a radio to a repeater, switching GPS mode and setting the position threw an error and did nothing.
- **Manager page: "Run Check Now" / "Run Daily Now" no longer throw** after starting the run (it called a toast helper
  that only the dashboard pages load). The result now shows next to the ON/OFF button.
- **Routing editor:** an invalid wire into a source no longer throws before showing its message.
- **TH-9800: `PTT_METHOD = relay` opens the PTT relay.** It used to need `ENABLE_PTT_RELAY`, a key in no schema or
  form, so picking "relay" on the form keyed nothing. **The charger relay honours `RELAY_CHARGER_CONTROL` and
  `CHARGER_RELAY_GPIO`** from the form; it read `RELAY_CHARGER_GPIO` instead and always used serial. The old names
  still work. Note `RELAY_CHARGER_CONTROL` defaults to `gpio`: set it to `serial` before enabling a serial charger relay.
- **One reverse proxy for `/family/`, `/tesla/`, `/ring/`, `/grafana/`, `/prometheus/`, `/pat/` and `/adsb/`**
  (`web/proxy.py`), replacing seven copies (-330 lines). Redirects now reach the browser instead of being followed on
  the server, so the page lands on the right URL and a `Set-Cookie` on a redirect is kept (Family Locator's
  `/v/<token>` -> `/v/<token>/` was affected). `/pat` and `/adsb` no longer drop `Content-Encoding`, and `/pat` passes
  the real status code instead of turning everything into 200.
- **UV-32 pages removed:** `/flasher`, `/wavex/channels.html`, `/uv32-link` and `/wavex-sim`, with their Radios menu
  entries and the WaveX items in `tools/upstream_watch.py`. They existed for our cross-band-split firmware builds; WaveX
  9.0 shipped those fixes and wavexradio.com's own flasher and channel editor now handle the splits. Use those.
- Loop recorder: a failed or timed-out export no longer leaves its temp file in `/tmp` (RAM).
- Eleven config keys the code read but no schema declared (`PACKET_TXDELAY`, `TTS_PTT_SETTLE_MS`, ...) are now in
  `config_schema.py` and documented in `examples/gateway_config.txt`. Defaults unchanged.
- **Docs:** new screenshots of the current pages (the old ones dated from April), and the web UI, plugin and config pages
  brought up to date.
- `tests/test_web_users.py` skips the home-network check on a machine whose address isn't private, as cloud
  sandboxes have. New tests: `test_web_proxy`, `test_page_script_deps`, `test_loop_export_cleanup`,
  `test_th9800_relay_config`.

## [8.5.0] -- 2026-12-17

> **IC-7100 endpoint: copy `tools/ic7100_link_plugin.py` to the MX by hand** (it is not in the self-update bundle),
> then restart `link-endpoint` there. Hold-to-talk also needs a gateway restart for the new `ptt_hold` command.

- **IC-7100 hold-to-talk.** On the `/ic7100` page, hold the PTT button (or the Space bar) to transmit and let go to stop,
  as in ic7100-remote v0.4.0. While held the page sends a keepalive every 500 ms. If they stop (page closed, laptop
  asleep, network or gateway gone) the endpoint unkeys by itself after 2 s and keeps retrying until the radio confirms
  it, and the gateway drops its own PTT hold 2.5 s after the last keepalive, so a stale operator hold can't stop a bus
  from releasing the radio later. A keepalive never keys the radio. The gateway's PTT time-out and the antenna interlock
  still apply. An older endpoint or gateway refuses the new command instead of latching the key, and the button stays a
  toggle until both are updated.
- **IC-7100: DATA mode is only switched back off after the radio confirms the unkey.** Before, a lost unkey reply still
  turned DATA off, which would put the hand mic on air while still keyed. The key/unkey sequence (DATA on, split swaps,
  the key) now runs under one lock, so the rigctld shim, the PTT command and the hold watchdog never interleave.
- Link endpoints no longer log every hold-to-talk keepalive.

## [8.4.0] -- 2026-12-16

> **Windows client users: replace the exe once.** The old client can't update itself to the new one;
> after this one-time swap it updates itself as before.

- **Short links can be made through a proxy.** New `TUNNEL_SHORT_LINKS_PROXY` (blank = direct) sends only the
  shortener requests through an HTTP proxy, such as a local Cloudflare WARP proxy (setup in `short_links.py`). A TP-Link
  Deco's HomeShield filter blocks spoo.me by name, which showed as `SSL: WRONG_VERSION_NUMBER` and left emails with no
  short link. `/status` shows the proxy in use, and a failure names it.
- **A dead AllStar node now shows as down.** Before, the dashboard's AMI dot was green whenever a login was configured,
  even with nothing answering, and a dead node's card read "No nodes connected" like an idle one: node 683970 was down for
  six days unnoticed. The dot now turns red when the node's Asterisk stops answering, the card says "Node DOWN" and for how
  long, and the node's page shows a red banner with the error. `/usrp/status` has new `ami_state`, `ami_down_sec` and
  `ami_error` fields; `ami_ready` still means only "configured".
- **Fleet Manager checks the AllStar nodes.** The hourly snapshot carries each node's state, so a node that stops answering
  sends the alert email (needs the matching check 10 in the local `hourly.md`).
- **The Windows client is new.** It shows the gateway's radios with their frequency and level, and you choose which one
  to hear and which to talk to. The window has the web pages' look; devices and options moved to a settings page.
  - Talking stops by itself when the window loses focus or hangs, at a time limit, and when the connection drops. Before,
    switching windows with space held left the radio keyed. "On air" shows only when the radio really is.
  - The microphone works without a program feed. A device that stops, is unplugged or won't open is reported and reopened;
    before, its half of the client went silent while still showing "connected".
  - After a gateway restart or a stall the audio comes back by itself, without staying a second late.
  - Every device is listed once with its full name. Saved settings are carried over.
  - The level bars move like the Pi panel's: 20 levels a second, up at once and gently down, red while transmitting.
  - The microphone has an on/off button like the speaker and the program feed. Off, no talk key sends your voice.
  - Voice effects have a mix from 0% (plain voice) to 100% (effect alone).
  - An update that won't start is undone.
  - The text-only version is gone. **The exe has to be replaced once**: the old one can't update itself to this.
- **The gateway dials a Windows client as soon as it connects**, instead of up to a minute later.
- **Overall audio activity shows as a soft glow across the title bar**, brighter with level and red near clipping. System >
  Audio activity switches back to the bar, which is now orange to stand apart from the per-channel bars.

- **The Pi panel's level bars are quicker and smoother.** They follow the levels 20 times a second, up from about 5, and
  jump up at once but fall gently.
- **A squelch closing no longer counts as link audio underruns.** Every time an endpoint's audio stopped, the gateway
  added about 40 to `rg_link_audio_underruns_total` before deciding the source was quiet, so normal use of the IC-7100
  looked like a fault in the daily report. A gap now counts only if audio resumes within 2 s.
- **Two browsers can no longer both get the web microphone.** It was marked as taken only after the first one had been
  told it was connected, so a second one arriving in between got in as well. Same for the room monitor.
- **TH-9800 dial presses no longer report "no response" when the radio answered.** Only a new channel number counted, so
  every press in the radio's menus failed on the web page and went into the dashboard's missed count.
- **An endpoint radio no longer stays keyed when its link drops.** The only limit on a transmission was the gateway's
  time-out timer, which ended with the connection: an IC-7100 cut off from the gateway while keyed stayed keyed, also
  after the gateway came back. The endpoint now unkeys when the link closes, when it has heard nothing from the gateway
  for 15 s, and before it restarts, reboots or updates itself, and repeats the unkey until the radio accepts it. The
  gateway unkeys every radio first when it shuts down, and sends an unkey to each endpoint that connects, which covers
  endpoints still on older code. Packet keying done by the endpoint itself is left alone. Endpoints update themselves,
  except `ic7100_link_plugin.py` (unkeys if stopped mid-packet), which has to be copied over.
- **A routing reload during a key-up no longer strands the transmitter.** The bus's unkey was skipped when the key-up
  was still on its way to the radio.
- **Manual PTT and buses no longer cut each other off.** An announcement ending unkeyed a radio the operator was also
  keying. Buses now only let go of their own hold; a person pressing PTT off, and every time-out, still always unkeys.
- **Manual PTT keys the chosen TX radio and releases the one it keyed.** With TX radio `d75` it keyed the TH-9800, and
  changing the TX radio while keyed sent the unkey to the new one.
- **A bus whose key-up fails retries every second** and holds its audio back, instead of playing into an unkeyed radio.
  Store-and-forward gives up after 10 s and drops the recording.
- **The TH-9800 starts without the CAT server or the AIOC** and picks each up when it appears. Either one missing at
  startup used to need a gateway restart. A CAT server restarted on its own also gets the radio's serial port opened
  again, unless it was disconnected from the web page.
- **A restart takes about 20 s instead of 46.** Stopping the gateway always hung until systemd killed it: it waited for
  `th9800-cat` to stop, which systemd only does after the gateway has exited. The TH-9800's CAT setup (16 s) runs in
  the background instead of holding up every bus and Mumble; keying that radio is refused until it is done. The service
  waits for PipeWire to answer instead of a fixed 5 s, except in the first two minutes after a boot. Shutdown steps over
  0.5 s are logged. The service template also allows 15 s to stop (was 10; a clean stop takes about 8) and no longer
  leaves child processes behind. Existing installs get it by running `scripts/install.sh` again.
- **TH-9800 filter settings apply at startup.** They were read under names that don't exist, so the defaults were used.
- Removed: the old AIOC stream recovery (`core/audio_restart.py`), which nothing called; `AIOC_INPUT_DEVICE` and
  `AIOC_OUTPUT_DEVICE`, which only it read; and three copies of the relay (RTS) switching in playback, TTS and smart
  announcements. Keying does it, now for `PTT_METHOD = relay` too.
- **TH-9800: PTT on the page is the radio's real state.** The page, the web route, the plugin and the CAT server each
  kept their own "keyed" flag, and none asked the radio; a time-out, a bus or a failed key put them out of step. The
  CAT server now waits for the radio's own TX icon (and resends if it does not come), the button asks for a definite
  on or off, and the page shows the gateway's state with a note when the radio disagrees. Needs the matching
  TH9800_CAT; with an older one it works as before and shows "not reported".
- **TH-9800: an unkey that fails is retried until it gets through.** It was sent once, after the time-out timer had
  been cancelled. Now the timer keeps running and the radio counts as keyed until the release is confirmed. The CAT
  link is reopened by itself, so restarting the CAT server no longer needs a gateway restart to get PTT back (press
  Connect for the serial side). Toggle RTS is refused while transmitting: it cuts the line the unkey travels on.
- **TH-9800: the AIOC crashing mid-transmission unkeys the radio.** If it leaves USB, re-enumerates, or stops taking
  audio while keyed, the radio is released at once, through CAT when the AIOC's own PTT line is stuck on. Keying is
  refused while it is missing. TX audio and the PTT handle are reopened when it returns; before, both stayed dead
  until a gateway restart. Removed the old second copy of the PTT code in `core/ptt.py`.
- **Installer: the relay's `/dev` name survives a reboot.** `install.sh` matched USB relays on a path that starts
  with the USB bus number, which the kernel can change at boot; `/dev/relay_radio` then vanished with the relay
  plugged in and working. One relay is now matched by its USB vendor/product ID, several by port without the bus
  number. Already affected: re-run the installer's relay step, or edit `/etc/udev/rules.d/99-relay-udev.rules` as
  shown in `scripts/99-relay-udev.rules`.
- **IC-7100: packet obeys the HF and VHF/UHF antenna checkboxes.** Direwolf's keying went straight to the radio;
  it now passes the same check as the PTT button, and refused key-ups are logged and counted as `blocked` on the
  packet page. Unkeying is never refused.
- **IC-7100: the page says when the radio is off.** The radio's USB chip is bus-powered, so the serial port opens
  with the radio switched off; it showed as connected with its last readings, and logged ~90 timeouts a minute.
  After 3 s of silence the status now has `radio_on: false` and blank readings, the page shows "off or not
  answering", and the plugin checks quietly every 3 s and re-reads everything when the radio returns. Keying
  after a silence re-reads the frequency first, so the antenna interlock never judges an old one. A radio that
  goes quiet while keyed is still reported as transmitting.
- **IC-7100: tones are read and set correctly.** TONE and T-SQL were swapped (CI-V `16 42` is TONE, `16 43` is
  T-SQL), and tone frequencies are three BCD bytes, not two, so 100.0 Hz showed as 1.0. Found by Brandon Barclay
  (AK6MJ) in ic7100-remote, which shares this code.
- **KV4P: firmware 2.x support.** The KV4P link plugin now uses kv4p-ht-python 0.2.0, which detects 1.x or
  2.x firmware (kv4p-ht v2.0.0.0+, tested against v2.1.0.0) from the radio's boot HELLO and hides the codec
  (Opus on 1.x, 16 kHz ADPCM on 2.x) behind 48 kHz PCM. On 2.x the frequency limits come from the radio's
  HELLO, the plugin follows a PTT release by the radio itself (TX watchdog, 200 s runaway limit), and the
  link counters (`link_stats`) and protocol are in the plugin status.
- **KV4P: the endpoint retries a failed first connect.** If the radio was unplugged or its port missing when
  the endpoint started, `setup()` returned False, which `link_endpoint` reads as "ready", and the poll loop only
  retried a radio that had once been running: the endpoint sat disconnected until it was restarted. Now it
  keeps retrying every `reconnect_interval`, releases the port after a failed try, serialises connects with
  the web connect/reconnect actions, and reports `reconnects` / `reconnect_attempts` in its status.
- **KV4P page: live meters.** The S-meter and audio bars reached the page up to ~11.5 s late: the endpoint
  sent KV4P status only every 10 s (the default; the plugin set no `status_interval`) and the page polled every
  1.5 s. Now 0.25 s each.
- **KV4P page: squelch 0 shows as 0.** The slider was filled with `squelch || 4`, so a fully open squelch
  displayed (and looked set) as 4.
- **KV4P: RX pitch no longer wobbles.** The RX resampler loop was integral-only and never settled: the pitch
  swung by about +/-4.5% over a ~10 s cycle. It now has a damping term and settles within ~10 s to +/-0.4%
  (`tests/test_kv4p_resampler_loop.py`, which the old loop fails). On 2.x it also starts at 1.0, not the
  1.132 tuned for 1.x firmware's audio clock.

- **Fleet Manager: upstream watch.** `tools/upstream_watch.py` (daily check 20) watches the upstream projects
  we rebuild or carry a patch for: WaveX UV-32 releases and PRs #40/#43, DipStick releases, rtl_airband
  PR #586 and releases. A change is reported once, with what to rebuild, and the daily run emails it.

- **Callsign table refresh works again.** Since late November the FCC's download server (Akamai) answered the
  weekly licence-database download with 403 Forbidden when Python fetched it, while curl with the same
  User-Agent got the file, so the table sat at its Nov 15 build. The download now uses curl (honest
  `radio-gateway` User-Agent, one-hour limit), with urllib kept as the fallback on a box without curl.

- **UV-32 simulator.** Radios → *UV-32 simulator* (`/wavex-sim?fw=<file>`) runs any version from the flasher's
  list (local builds and releases) on the WaveX emulator: the radio's screen and keys, the pins as lamps (VHF/UHF
  receive and transmit paths, speaker amplifier, RX/TX lamps, backlight, audio select, GPS and Bluetooth power, talk
  and side keys), the radio chip's frequency, signal, squelch, filter and PA readouts plus all 128 registers, a
  transmit log (RX frequency, TX frequency, shift, path, PA; a path that does not match the TX band is marked red),
  simulated signals you can add, a battery reading, and a PNG of the screen. The flasher links to the simulator with
  the picked version, and `/flasher?fw=<file>` picks that version on load. The emulator is a local copy of
  wavexradio.com/try in `~/Projects/wavex-emu-local`, not in this repo (no licence).
- **UV-32 Link page.** Radios → *UV-32 Link (Bluetooth)* (`/uv32-link`) serves the WaveX fork's `link.html`
  (Bluetooth remote, messages, channel list, firmware update over Bluetooth), read fresh on every request. Web
  Bluetooth needs HTTPS, so over plain http the same orange bar as the channel editor links to this page at the
  tunnel address; the bar now points back to whichever page it is on.
- **UV-32 flasher and channel editor pages.** Radios → *UV-32 flasher* (`/flasher`) serves the WaveX fork's
  flasher (`~/Projects/wavex-uv32`) with a version picker: local builds from `tools/build-local.sh`
  (`builds/`, newest first) and the releases (`firmware/`). The picked image replaces the built-in one and
  goes through the page's own checks. Radios → *UV-32 channels* (`/wavex/channels.html`) serves a local
  copy of the WaveX channel editor (not in this repo) that takes CHIRP cross-band splits. The browser's
  serial port needs HTTPS, so over plain http both pages link to the tunnel address. Routes in
  `web_routes_wavex.py`; `tests/test_wavex_flasher.py` covers the listing and refuses any file outside it.
- **Apps menu: new-tab entries.** A leading `^` on an `APP_LINKS` URL (`Globe=^http://host:4173/`)
  opens that app in a new tab, marked ↗, for apps that refuse to be framed. Other entries still open
  inside the gateway.
- **Display endpoints.** A screen can join the Gateway Link without being a radio: listed under
  Displays on the Endpoints page and in `/status` as `link_displays`, with restart and reboot, and
  code updates from the gateway. The Pi panel is the first (`install.sh <url> <name>`). Its extra
  files are sent only to displays; radio endpoints keep the same update list, take the new updater
  once, and now check a bundle's signature over everything in it, so a file they don't know no
  longer makes them refuse the whole update.
- **Touchscreen panel for a Raspberry Pi (`tools/pi_panel/`).** Native 480x320 app: channel level
  meters, MP3 / PCM / AllStar / SDR listening on the Pi, volume (hold to mute or 100%), software dimming.
  No PTT or gateway mute; no gateway changes. Its title bar shows the Pi's temperature, CPU load,
  free memory, network signal and traffic.
- **iPhone home screen icon.** The web UI has its own icon (`web_pages/app-icon.png`) and "Gateway" title for Add to
  Home Screen; `/pages/*.png` is served as `image/png`.
- **Levels button first** in the top bar's monitor row, ahead of MP3, so it is in view on a phone.
- **`/ring/` proxy** to the [Ring multi-camera timeline](https://github.com/ukbodypilot/ring-timeline) (a separate `ring-timeline` user service on
  :9878), same pattern as `/tesla/` and `/family/`. Page and JSON only: the clips are signed Ring CDN URLs the
  browser plays directly. Add `Ring=/ring/` to `APP_LINKS` for the Apps menu.

## [8.3.0] -- 2026-12-03

- **Remote MCP for claude.ai connectors (`mcp_server/remote.py`).** Status tools plus `get_context`
  over Streamable HTTP, behind a fail-closed tool allowlist, an in-process HTTP guard limited to the
  exact gateway paths each tool needs, OAuth 2.1 with PKCE (client registration limited to the claude.ai
  callback, passphrase login), a source-IP check against Anthropic's published ranges, and a log of
  every call and denial. The stdio server Claude Code uses is unchanged.
- **Remote connector: 13 undoable write tools.** Routing connect/disconnect (any bus), bus/sink mute,
  gain, denoise mix, loop recorder toggle, SDR tune, speaker label/merge/undo, Fleet Manager ack/run.
  The guard allows only those exact commands and logs the state before each write. Still no PTT, TTS,
  restart, config or shell.
- **Remote connector: optional personal extras (`RG_REMOTE_MCP_EXTRAS`).** A private folder of `*.py`
  files with `register(api)` serves your own tools with the same OAuth, IP check and call log;
  `api.allow()` declares the only local endpoints they may reach. Unset = unchanged.
- **Security: the claude CLI calls in transcript query and smart announce are locked down.** Both ran a
  bare `claude -p` that inherited the project's pre-approved shell permissions, while being fed outside
  text (the asker's question and transcribed overs; web-editable announcement prompts). Now
  `--restricted --strict-mcp-config`, with no tools for the query and WebSearch only for announcements;
  the prompt goes on stdin. Fleet Manager's full-tool run is unchanged.

- **Denoise timing alert fixed (it was a false alarm).** `rg_denoise_apply_ms` had bucket edges at
  25 and 50 ms; remote chunks take ~30 ms, so `histogram_quantile` put p99 at 25 + 0.99 x 25 = 49.75 ms
  whatever the truth, and the hourly manager flagged it as "close to the 50 ms limit". Buckets are now
  every 5 ms from 20 to 50 (also `rg_denoise_remote_rtt_ms`). The p99 alert trips at 80 ms, not 50:
  a chunk is emitted 2 ticks (100 ms) after it's handed over and a remote reply is abandoned at 80 ms.
  New `denoise_dry_chunks` alert: over 1% of a bus's chunks played dry for 5 min. The manager snapshot
  adds the mean apply time and dry chunks per bus over the last hour.
- **Short links to the tunnel in every email (`TUNNEL_SHORT_LINKS`, `short_links.py`).** A spoo.me
  link with a random 7-character lowercase code (easy to type on a car browser) for the gateway and
  for each `APP_LINKS` path (`/tesla/`, `/family/`), made again whenever the tunnel URL changes and
  shared with sibling apps through `/tmp/cloudflare_tunnel_short.json`. TinyURL, is.gd, v.gd, da.gd
  and clck.ru all blacklist `*.trycloudflare.com`. Refused while `WEB_CONFIG_PASSWORD` is blank or
  `user`: a short code can be scanned, the tunnel name can't. Default off.
- **Fix: a tunnel that the health check restarted never emailed its new URL.** The check blanked the
  URL before cloudflared respawned, so the new one looked like the first; the previous URL is now kept.
- **Extra web logins (`WEB_EXTRA_USERS`, `tools/web_user.py add|remove|list`).** Same access as the
  main login, stored as salted PBKDF2 hashes only; a credential that verified once is cached in memory
  so dashboard polling doesn't pay for the hash. The access log names the user. Offload workers can
  have their own login (`GATEWAY_USERNAME`/`GATEWAY_PASSWORD`).
- **No login from the home network (`WEB_LAN_NO_LOGIN`).** Judged from the connection's own address
  (LAN and Tailscale ranges), never from headers; tunnel visitors arrive through loopback and still
  log in, as do this machine's own callers. Default off.
- **MCP: 168 → 175 tools.** New `offload_workers_status`, `denoise_status`, and Speaker ID curation
  (`speaker_unlabel`, `speaker_merge`, `speaker_not_same`, `speaker_note`, `speaker_audit`,
  `speaker_undo`). Fixed tools that had drifted from the gateway: `smart_announce_status` (crashed),
  `gdrive_status` and `winlink_gateways` (printed `?`), `transcription_status` (now says PAUSED),
  `transcription_config` (current models; `log_results=false` no longer turned it on).
  `cloudflare_status` shows the short links. Retired `pihole_status` (Pi-hole is gone).
  `tests/test_mcp_tool_shapes.py` feeds the fixed tools today's payloads.

## [8.2.0] -- 2026-11-26

- **Offload workers: remote DP8 denoise and Kokoro TTS** (`docs/offload-workers.md`). Two
  services for another box (the macmini) that self-register at `/worker/register`, like the
  transcription workers, so no address goes in config. In `/routing`, each bus's denoise row gains
  a **local / remote** button (`dfn_engine` `dpdfnet_remote`). A remote bus streams 50 ms chunks over
  one TCP connection, and the output is bit-identical to local. A late reply or a lost worker plays
  that chunk dry, never local. Kokoro TTS uses a registered worker first and falls back to a
  lazily loaded local model (`TTS_REMOTE_WORKER`, default on). New: `GET /workers`,
  `rg_denoise_remote_total`, `rg_denoise_remote_rtt_ms`, `rg_tts_remote_total`.
- **Audio → Denoise page** (`/denoise`). Every bus's DP8 settings in one table: on/off,
  **Local / Remote**, mix and skip-below threshold, plus live state, cost (cores used here, or
  the remote round trip) and dry misses per poll. "All on → remote/local" bulk buttons, and
  remote worker cards (streams, temperature, load, per-stream ms). It writes the same
  `routing_config.json` keys as the Routing page. New counters per bus: `dn_sent`,
  `dn_bypassed`, `dn_busy_s`, `dn_ms_avg`. New: `GET /denoise/status`.
- **Dashboard → Endpoints: Offload Workers panel.** Shows denoise and TTS workers next to the
  transcribe workers: heartbeat, streams, temperature, load, and each bus's link (RTT, ok, dry).
  The worker heartbeats now also carry `max_streams`, `status_port`, `loadavg` and `fan_rpm`
  (plus `requests`/`errors` for TTS).

## [8.1.0] -- 2026-11-26

- **`rig.css`: the house style, shared with sibling apps.** The fonts, `--t-*` tokens, base elements,
  `.rb` buttons, status colours and form wells moved out of `common.css` into `web_pages/rig.css`
  (`common.css` imports it first, so no page changes). It also gains a small app frame (`.lamp`,
  `.rig-top`, `.rig-tabs`, `.rig-apps`) and `rig-apps.js`. tesla-tools, lan-inventory and Family
  Locator vendor a copy, so the four apps look like one family while each still runs alone.
- **Apps menu (`APP_LINKS`).** `APP_LINKS = Tesla=/tesla/, Family Locator=/family/, LAN Console=http://…`
  adds an "Apps" menu to the top bar; every entry opens inside the gateway. Blank (the default) = no
  menu. `/sysinfo` returns the list; only paths and http(s) addresses are accepted. This replaces the
  built-in Tesla entry under Data.

- **`/family/` proxy for Family Locator.** The gateway now reverse-proxies
  `/family/` to the Family Locator app on `:8790` (`handle_family_proxy`),
  so it works from a phone over the Cloudflare tunnel with no extra port.
  The gateway login still applies first. The proxy strips the prefix,
  passes the real client address in `X-Forwarded-For`, relays `Set-Cookie`,
  and allows 90 s for slow device locates. `/family` redirects to
  `/family/`, and both may be opened from links in other sites (the app's
  alert emails), like `/config`.

## [8.0.0] -- 2026-11-21

- **New look: "rig front panel".** The web UI takes its visual language
  from the radios it drives: a graphite chassis, amber readouts in a
  seven-segment face, and colour that means one thing everywhere. Green is
  receiving or healthy, red is transmitting or a fault, amber is a readout,
  the selected key or focus, yellow needs attention, and idle is neutral.
  Text is Barlow Semi Condensed, readouts DSEG7, both bundled in
  `web_pages/fonts/` (OFL) so the UI works offline. No all-caps labels;
  internal names replaced with plain ones.
- **Theme handling.** The palette lives in `common.css`; `common.js` no
  longer pushes server colours over it. A non-default `WEB_THEME` now
  changes only the accent, so green and red keep their RX/TX meaning.
  `/theme` reports the theme name; `/config` uses the same fonts and
  palette.
- **Header.** One 48px row instead of about 100px. All level meters fit a
  single label-over-bar row, and a Levels button hides them (hidden by
  default on phones).
- **Dashboard.** Live things first: subsystem lamps, activity, gateway
  state, then host. Gateway flags read as a lamp plus a plain word
  ("Keyed", "Idle", "Radio off"); host readouts no longer repeat the trend
  tiles. Activity strips draw audio green and connections grey.
- **TH-9800 and TH-D75.** Each frequency sits in an LCD-style window with
  ghosted annunciators. PTT is a wide key that says "On air" while keyed.
  The Disconnect buttons sit apart from Connect and ask first.
- **SDR, Operate, Routing.** SDR's Apply and restart is a normal filled
  key on the right with Stop on the left, and channel "X" is "Remove".
  Soundboard pads show the sound name ("Horns", not `horns_713`) with the
  slot number in the corner. Routing gains a key for the H/L/D/A/C and
  P/M/R buttons; Save is the rightmost button.
- **Fix: a powered-off TH-D75 showed as connected and flashed red.**
  `/d75status` reported `serial_connected: true` for any linked D75
  endpoint and left out `transmitting` when the radio was off; the page's
  `classList.toggle('tx', undefined)` then flipped the band windows red on
  every poll. Both now default to false, and `/status` gains
  `d75_radio_connected`, which the dashboard shows as "Radio off".

## [6.1.0] -- 2026-11-18

- **AllStar AS1/AS2 buttons play their bus.** The AS1/AS2 PCM monitor
  buttons played the raw USRP audio with no gain and no processing.
  AllStar arrives quiet: about -35 dBFS speech, measured identical through
  both hubs and both ASL installs, and passed through ASL with +0.0 dB
  change, so the level comes from the far nodes. Like SDR1/SDR2, the AS
  buttons now play the processed output of the bus the node is routed to
  (gain slider, denoise, compressor); a node on no bus falls back to its
  raw audio with the gain slider applied. `/usrp/status` reports
  `tap_bus`, `tap_chunks` and `tap_raw_chunks`.
- **Routing gain slider and mute work on plugins.** The `/routing` slider
  and mute for discovered plugins (usrp, usrp2, ...) answered "unknown
  source/sink" and changed nothing live; a gain saved to file was still
  applied at startup, which hid it.
- **Conflict cards suggest the split.** For each other call in a voice: the
  overs where it was given plus the overs that sound like them, ticked, with
  play buttons; "Move ticked to #N" when that call already has a voice, else
  "Split ticked off as CALL".
- **Introductions as evidence.** "This is Quentin ... in Pine Hollow" / "my name is
  Nora and I'm in Cedar Flat" are filed as `intro` evidence (version 5, the
  backfill re-files history). Name + city is looked up in the FCC table,
  limited to the states the named voices are licensed in; exactly one
  licensee gives a confirm card on a voice that never gave a call, or name
  support when it agrees with a self-ID. Never names a voice by itself. The
  ULS build now indexes city.
- **Thin labels.** A label the voice gave as its own call fewer than twice
  is badged on /speakers ("1 self-ID", filter "thin labels only"); conflicts
  on thin labels rank higher and say so.

- **Speaker ID: a callsign in a question is not a self-ID.** "Who is that on
  frequency? K0XYZ?" and "K0XYZ, okay?" were filed as the speaker giving
  their own call and raised false conflict cards. Evidence version 4: the
  backfill re-files history after the restart (on the live data this drops
  exactly those two of 100 self-IDs) and keeps measured call positions.
- **After a split, re-sort the rest of the voice.** The page offers the old
  voice's other overs that sound more like the new one, ticked, to move in
  one undoable change ("Move ticked"); "Find more" on a split in Recent
  changes asks again later.

- **Speaker ID accuracy trend.** `rg_speaker_id_quality{kind,window}` (1 d,
  7 d): self-IDs agreeing with their voice, self-IDs equal to the voice name,
  overs placed, overs in named voices, sample size. Grafana panel "Speaker
  ID: accuracy", 7-day line on /speakers, `quality` in the status.
- **Conflict cards: "It's <label> — keep label".** Confirms the label and
  dismisses the other calls heard in the voice (mentions, mishearings); the
  card returns only if more of them turn up. Before, it relabelled to the
  same call, saved nothing, and the card came straight back. Calls one letter
  off the label, swapped or dropped (ASR slips), no longer raise a conflict.
- **Split a mixed voice from its conflict card.** Tick the quoted overs that
  are someone else, optionally give their call, "Split ticked into a new
  voice": a new voice from just those overs, marked different people from
  the old one, labelled if a call is given; audited, undoable.
- **Nightly release step.** Overs that no longer fit their own voice (below
  the live accept) go back to "unsure"; never from a voice you labelled, an
  over you placed, or a voice's first or last over; audited, undoable.
- **`tools/speaker_rebuild.py`: re-file speaker-ID history with the current
  code.** Replays the loop recordings through a fresh service (transcriber
  VAD settings, TX Log matching keeps each over's tx_id and start time,
  Parakeet word timings, nightly at each 03:30), into a new database beside
  the live one; `--dry` checks the matching, `--topup` adds what came since.
  Swap in with `SPEAKER_ID_DB_PATH`. First run: self-IDs agreeing with their
  voice 63% -> 90%. See docs/speaker-id.md.
- **Speaker ID: tougher matching, no drift.** Accept 0.65 (was 0.60) and a
  match only teaches the voice at `SPEAKER_ID_LEARN_AT` 0.70; the nightly
  pass rebuilds each voice from those confident overs only. On 24 h of SDR1:
  2 voices that mixed two people -> none, 89% -> 100% right, at the cost of
  fewer overs placed live (36 -> 25 of 40 after the nightly pass).
- **"This sounds like the same person, is it?"** An unnamed voice that
  sounds like a named one gets a review card naming them, ranked first;
  "Same person" merges into the named voice. Each voice lists the three it
  sounds most like, with clips and Same / Different buttons.
- **Speaker-change splitting with a known-voice veto (`SPEAKER_ID_SPLIT`,
  on).** Splits an utterance at a short pause where the voice changes; each
  part gets its own voice, words (via word timings) and callsign; the TX Log
  shows "A -> B". The side fingerprints alone split 22% of ordinary long
  overs, so a cut now also needs each whole side to match a known voice
  (heard 3+ times, scoring 0.65+) and the two to be different people.
  Measured: 0 of 76 same-person joins and 1 of 300 long overs split; ~21% of
  turnarounds caught once regulars are well heard (nothing on day one).
  New keys `SPEAKER_ID_SPLIT_VETO`, `_VETO_AT`, `_VETO_MIN_N`; `SPLIT_AT`
  0.30 -> 0.40.
- Speaker ID worker: an exception in idle-time work can no longer stop the
  worker thread.

- **TX Log callsign column.** Each row shows who spoke: the voice's name
  (linked to /speakers), else the callsign said in that over (marked "?"),
  else the unnamed voice. Rows from before speaker ID get the callsign read
  from their transcript, so the whole history has one where it was said.
- **Speaker evidence: last self-ID wins, folding scoped to the voice,
  conflicts raised early.** An over with two self-IDs is a fast turnaround
  and the last call applies. A near-miss folds onto a regular only if that
  voice has given the regular's call (a rare real licence was being absorbed
  into a common one). A labelled voice that self-IDs as another call is a
  conflict card even once, and every callsign card quotes the words it is
  based on with a play-from-the-call button. (Found on the first live net: a
  voice labelled from one ambiguous over was really net control.)

- **Speakers page: play from just before the callsign, and clicks that land.**
  Play buttons marked ▶⇥ start 1 s before the call; callsign questions play
  overs where the voice actually says it. Positions come from Parakeet's
  word timings (now passed through the transcriber and the worker's
  `/transcribe` as `word_times`); for history and engines without timings,
  the text-share estimate is shifted 2 s earlier (measured 0.4-2.5 s late on
  12 real self-IDs). Curation clicks jump the speaker-ID queue (a confirm sat
  behind 7 overs and was clicked, and applied, 4 times), buttons show
  "Saving…", and a repeated identical label is a no-op.

- **Speaker ID, part 2: callsigns, curation, learning loop, offload.**
  See `docs/speaker-id.md`.
  - *Callsign evidence:* each transcript is read for callsigns (written out,
    phonetic, ASR-mangled: "Killer"/"6th"/"K06") and roles ("this is X" =
    the speaker; "thank you, X" = addressed), checked against an offline
    copy of the FCC amateur database (public weekly download, rebuilt in a
    child process, `~/.config/radio-gateway/uls.db`). Turn-taking cues
    ("thanks Jeff" names the previous speaker, "go ahead Jeff" the next) are
    matched against FCC first names. Near-miss calls fold onto an
    established regular. A voice is named once its evidence clears a bar
    (>= 70% share and 2+ self-IDs on 2+ days, or 5+, or 3+ with a matching
    name cue): on 24 h of SDR1 that named 2 voices, each with a "why".
    `SPEAKER_ID_CALLSIGNS`.
  - *`/speakers`:* voices with their evidence, FCC licence, sample clips and
    recent overs; label, "not this person", merge, move an over, "different
    people", all audited and undoable. A review queue ranks the questions
    where one click settles most traffic (confirm, conflict, same person?,
    who is this?). Chips on `/transcribe` link to the voice. Human labels
    are never overridden by automation.
  - *Nightly (`SPEAKER_ID_NIGHTLY_TIME`, also "Re-cluster now"):* re-assigns
    overs that now clearly fit another voice (>= 0.70), merges only voices
    >= `SPEAKER_ID_MERGE_AT` (0.80, complete linkage), never across a human
    "different people" or two identities, then prunes clips older than
    `SPEAKER_ID_CLIP_DAYS` except each voice's best 20. Measured: different
    people's average voices reach 0.76 on one repeater, so lower thresholds
    merged strangers (88% -> 47%); with these, 88% -> 89% and 33 -> 36 of 40
    self-ID'd overs placed, the close calls left to the review queue.
  - *Model swap:* change `SPEAKER_ID_MODEL` and the old model stays live
    while every kept clip is re-fingerprinted in idle time, then voices and
    labels switch over at once.
  - *Offload (`SPEAKER_ID_OFFLOAD=auto`):* transcribe workers gain `/embed`
    (same code, same vector: cosine 1.0000 vs local); the gateway uses a
    worker that lists the model in `/status` `embed_models`, falling back to
    local per over with a 2-minute backoff.
  - *Integrations:* `SPEAKER_ID_ALERT` emails when a listed callsign or name
    is heard (once per person per 30 min); MCP `speakers_list`,
    `speaker_whois`, `speaker_review`, `speaker_label` (168 tools);
    `rg_speaker_id_voices` and a Speaker ID row in Grafana; backups with
    `python -m speaker_id.retention backup out.tar.gz`.

- **Speaker ID, part 1: voice fingerprints on every transcribed over**
  (`speaker_id/`, off by default: `ENABLE_SPEAKER_ID`). Each over the
  transcriber cuts is fingerprinted with ERes2Net (3D-Speaker, ONNX, vendored
  in `tools/models/speaker/`) and matched live against the known voices:
  accept >= 0.60 joins a voice (and teaches it if the over is >= 3 s), below
  0.45 a long over starts a new voice, in between is stored as "unsure".
  Chosen by a bake-off on 24 h of SDR audio: ERes2Net 6.3% EER, CAM++
  zh+en 11.1% (also offered), the VoxCeleb-only CAM++/ResNet exports 30-38%.
  Replaying that day through the service: 34 voices, 91% of self-identified
  overs on the right one, 8% of real time on one low-priority thread.
  Everything is kept for later re-scoring in `~/.config/radio-gateway/speakers.db`
  (overs, embeddings, evidence, audit) plus a 12 kb/s Opus clip per over
  (~1.5 KB per second of speech). The transcriber hands over through a
  bounded queue and never waits: a stuck model drops (and counts) clips,
  never transcription. Speaker chips on `/transcribe`;
  `rg_speaker_id_events_total`. Callsign evidence, labelling, the nightly
  re-cluster and worker offload follow.
- **Several buses can feed the transcription sink.** The one-bus-per-sink
  rule exempts `transcription` (`routing_rules.MULTI_BUS_SINKS`): the
  transcriber always kept a feed queue, VAD state and worker per bus, so
  repeaters never mix. Enforced the same way on the routing page.
- **TX Log channel filter.** Chips per channel (bus + frequency) on `/txlog`
  narrow history, keyword search and both activity charts to one repeater,
  or a few with shift-click; remembered per browser. Rows carry a colour
  stripe per channel. `/transcribe` lists the newest over of every channel.
- Dashboard: CPU temp is the first system-overview graph; Net down before Net up.

## [6.0.0] -- 2026-11-14

- **Routing page: auto-arrange without crossing wires.** Buses that share a
  source or a sink form a group; each group is its own block (biggest first,
  then the buses with no sink), ordered by barycentre sweeps, with the short
  columns centred on the tall one, so a mixer sits in the middle of its
  inputs. Live graph: 6 crossings before, 0 after. Runs automatically on
  first open; nodes added since the last Save go below the saved ones.
- **Routing page visuals:** wires coloured by group, a faint labelled band
  per group (`SDR1 → Transcription`), hover a node to light up its whole
  source → bus → sink path, "Show unused (N)" folds away unwired
  sources/sinks, flowing wires thicken with level and now include wires drawn
  after the page loaded.
- **The `nul` sink is retired (breaking).** A bus never needed a sink: one
  without still runs, meters, loop-records (R) and streams (P/M). The page
  shows it with a hollow socket and a stub naming where its audio goes
  (`web · rec`, or `meter only`), grouped under "Monitor / record only — no
  sink". Configs are migrated on load (bus→nul wires and the node removed),
  stale saves are stripped, and `connect` to `nul` is refused
  (`routing_rules.RETIRED_SINKS`). The `rg_bus_audio_level{bus="nul"}`
  series is gone.

## [5.8.0] -- 2026-11-14

- **SDR: the last 43 ms dropouts fixed with rate matching in a patched
  rtl_airband.** The RSPduo's real sample rate differs from 2 MS/s by a
  different amount at every start (−156 to +160 ppm measured), while PipeWire
  reads the streams at exactly 16 kHz, so a slow start drained each stream into
  an underflow every few minutes. `tools/rtl_airband/build.sh` builds upstream
  rtl_airband (v7.0.1) with `tools/rtl_airband/0001-radio-gateway-fixes.patch`:
  per-output `rate_match` (PI loop on the stream latency, one sample at a time
  via a windowed-sinc stretch) and `buffer_ms`, a condition-variable wakeup for
  the demod instead of a 10 ms poll, an atomic stats file, and new counters
  (pulse underflows, latency, rate-match state, production/consumption).
  30 min check: 0 underflows, 0 drops. The plugin writes `rate_match = true`,
  `buffer_ms = 250` and a stats file; stock rtl_airband ignores them.
- **`scripts/install.sh` builds the patched rtl_airband** (step 7, Arch and
  Debian/Pi): official-repo / apt build deps only, no AUR helper needed,
  installs to `/usr/local/bin`, skipped when `tools/rtl_airband/build.sh
  --check` finds it. The stock package (AUR or source build) is only a
  fallback, with a warning; the health check flags a stock rtl_airband.
  Verified on a fresh Arch VM: all 16 steps, patched build installed.
- **rtl_airband counters in Prometheus** as `rg_airband_*` (stats file read at
  scrape time, stale files skipped, `rg_airband_stats_age_seconds`).
- Rate matching offered upstream: rtl-airband/RTLSDR-Airband#586.
- **rtl_airband logs again** (`journalctl -t rtl_airband`): the plugin started
  it with `-e`, which without `-F` sends every log line nowhere.
- **Only the BusManager tick thread is realtime.** Threads it started
  (TranscribeFeed, SinkDrain-*, PTT-*) inherited SCHED_RR; the tick now sets
  `SCHED_RESET_ON_FORK`.

## [5.7.0] -- 2026-11-13

- **Bus compressor (`C`) on /routing**, after the AGC. The AGC levels whole
  overs; inside an over, loud syllables still peaked ~19 dB above the speech
  and quiet words sat well under it. The compressor (-18 dBFS, 4:1, 6 dB knee,
  5/80 ms, +2 dB makeup) evens that out: on 15 min of SDR1 the in-over range
  went from 21.9 to 17.6 dB at the same loudness, and the clip guard, which
  now runs after the compressor, went from 68 trims to none. Makeup only
  applies while a chunk is above -50 dBFS, so gaps between overs are never
  lifted. Settings picked by ear from a level-matched A/B. Metric:
  `rg_comp_reduction_db`. `bus_toggle_processing` takes `comp`.
  `tests/test_bus_comp.py`.
- **/routing nodes are 240 px wide** (was 224) to fit the `C` button.

## [5.6.2] -- 2026-11-13

- **SDR audio: no more 43 ms dropouts.** rtl_airband ran with
  `continuous = false`, which skips any 125 ms audio block whose squelch reads
  closed and lets its PulseAudio stream drain and re-buffer. Mid-over that
  left holes of exact digital silence, one PipeWire cycle (2048 samples,
  42.7 ms) or more, up to 17 per 2 minutes on a busy channel (and the NR made
  them sound worse). `continuous` now defaults to on for single-mode channels
  and both dual-mode tuners (the dual-mode templates had hard-coded `false`,
  ignoring the /sdr checkbox). Measured: 17 holes per 2 minutes to 0-1. With
  the squelch closed rtl_airband writes exact zeros, so routing levels stay at
  0 between overs. Saved channels keep their own setting.

## [5.6.1] -- 2026-11-13

- **Sample Player** (was the "Fart" tab on /controls and the dashboard's
  Operate page): tab renamed "Sample", the transmit button is "Play" (with a ▶), the
  fart icons removed. Its "Pitch spread" slider is gone: it randomly sped each press up
  or down by up to ±12% so a 12-sample set wouldn't sound repetitive;
  `audio/farts/` now holds about 1,400 samples, so every press is played as
  recorded. `/fart/preview`
  and `/fart/send` take no parameters (an old client's body is read and
  ignored).

## [5.6.0] -- 2026-11-13

- **Bus AGC (`A`) replaces the bus noise gate (`G`) on /routing.** The SDRs
  hear nearby repeaters at full RF strength, but each station's audio into
  the repeater varies, so overs differ by 10-20 dB. The AGC runs last, after
  denoise, so it lifts the voice rather than the hiss. It steers speech
  toward -20 dBFS (at most +24 / -12 dB), turns down in 0.1 s and up over
  1 s, and HOLDS its gain on chunks under -50 dBFS, so the silence between
  overs is never pumped up. A clip guard cuts the gain at once if a peak
  would pass -1 dBFS. Metrics: `rg_agc_gain_db`, `rg_agc_limited_total`.
  `bus_toggle_processing` takes `agc`; `gate` is no longer a bus filter and a
  saved `gate` key is ignored. Source-level noise gates (TH-9800, SDR, KV4P,
  D75 config keys) are unchanged. `tests/test_bus_agc.py`.
- **Per-bus output delay removed.** The 0-5000 ms "dly" slider in each solo
  bus's title bar, the `set_bus_delay` routing command and the `bus_set_delay`
  MCP tool (164 tools). It was added on 2026-06-14 with no recorded use, and
  no bus had ever set it. A stale `delay_ms` key in `routing_config.json` is
  ignored.
- **Overview page: trend tiles reordered** to CPU, RAM, Gateway memory,
  CPU temp, Net up, Net down.
- **/routing: every node is the same size** (224 x 81 px, `--node-w` /
  `--node-h`), so auto-arrange gives clean rows and columns. Busses were
  290 px wide for a button row that has since lost G, N and V.
- **Notch filter removed everywhere.** It was off on every bus, every radio
  and both SDR channels, with no use case. Gone: the bus `N` button; the
  per-radio notch (`ENABLE_NOTCH_FILTER`/`NOTCH_FREQ`/`NOTCH_Q` and the
  `SDR_`/`D75_`/`KV4P_PROC_*NOTCH*` keys, 12 in all) from the schema, config
  form, `/mixer` processing toggles and the `mixer_control` MCP tool; the
  SDR per-channel rtl_airband notch on /sdr (single and dual mode); and
  `AudioProcessor._apply_notch`. Old notch keys left in `gateway_config.txt`
  or `sdr_channels.json` are ignored. The KV4P link plugin changed, so the
  endpoint takes the new bundle on its next deploy (harmless either way: it
  only stopped setting attributes nothing reads).
- **Bus `V` (VAD) button removed.** It saved a `vad` flag that nothing ever
  read; it only reached `gateway._bus_stream_flags`, a cache written in four
  places and read in none, which is also gone (with
  `BusManager.get_bus_stream_flags`). The global Mumble VAD gate
  (`ENABLE_VAD`, and the audio page's VAD flag) is a different thing and is
  unchanged. A stale `vad` key in `routing_config.json` is ignored.
- **SDR page: each channel's squelch box is labelled** ("Squelch … dBFS"). It
  was an unlabelled number with only a tooltip, easy to miss in single mode,
  where the big squelch sliders don't apply.
- **Long transmissions are cut at a pause, not inside a word.** Past 50 s the
  transcriber used to split on the first single 32 ms dip in speech
  probability, usually mid-word, and dropped the audio between that cut and
  the VAD re-opening. It now waits for 320 ms of non-speech. The hard cap
  (a backstop for a stuck-open VAD) is 120 s, up from Moonshine v1's 60 s, and
  remote workers get 180 s per request. `get_status()['utterance_close']`
  counts how utterances ended (`end` / `soft_cap` / `hard_cap`).
- **RNNoise and DeepFilterNet 3 removed; DPDFNet 8 kHz is the only denoise
  engine.** Both old engines gated narrowband radio voice out (see 5.5.0), and
  every bus already ran DP8. Gone: `pyrnnoise`, the optional native librnnoise
  build (`tools/build_rnnoise.sh`, `SKIP_RNNOISE_BUILD` / `BUILD_RNNOISE`), the
  16 MB DFN3 model (`tools/models/dfn3/`), the engine pill and attenuation-cap
  input on /routing, the `set_dfn_engine` / `set_dfn_atten` routing commands
  and the `bus_set_denoise_engine` / `bus_set_denoise_atten` MCP tools (165
  tools now). DPDFNet had no attenuation cap; the cap was a no-op for it.
  A saved `dfn_engine` of `rnnoise` or `deepfilternet` loads as `dpdfnet`
  rather than switching denoise off, and a stale `dfn_atten_db` is ignored.
  The installer health check now confirms the DPDFNet model is present.

## [5.5.0] -- 2026-11-12

- **New denoise engine: DPDFNet 8 kHz (`dpdfnet`, "DP8" on /routing).** On our
  FM radio audio RNNoise and every 48 kHz model gated the *speech* out along
  with the noise (RNNoise's own VAD sat at 0.02-0.1 through clear speech; clean
  TTS speech, band-limited speech, MP3'd speech and any level all passed, so
  it is the radio voice itself it rejects). DPDFNet's narrowband model kept
  speech level and took the gaps between overs to about -93 dB, and sounds
  good fully wet. Apache-2.0
  model bundled at `tools/models/dpdfnet/` (10 MB); loaded with onnxruntime
  directly, with stateful 48k<->8k FIRs (the pip package resamples each chunk
  statelessly). ~13 ms per 50 ms chunk, 1 thread; dry-path delay 2520 samples,
  measured on speech. `tests/test_dpdfnet_stream.py`.
- **Transcription engines replaced.** `parakeet/tdt-0.6b-v2` (NVIDIA Parakeet,
  int8 ONNX via `onnx-asr[cpu,hub]`) is the new default, with
  `moonshine2/small` / `moonshine2/medium` (Moonshine v2 via `moonshine-voice`)
  as the lighter option. **Moonshine v1 (`moonshine/*`) and Whisper
  (`whisper/*`) are removed**: on 402 s of real radio clips Parakeet recovered
  1054 words vs Moonshine base's 736 at the same speed, and v1 returned 13
  words for a 50 s transmission the others got ~180 from. A saved or
  configured old key falls back to Parakeet with a log line, on the gateway
  and on remote workers (so a worker unit still passing `--model
  whisper/medium.en` keeps serving instead of crash-looping). Weights download
  on first load (~630 MB / ~100-300 MB). Inference uses half the cores;
  `TRANSCRIBE_CPU_THREADS` overrides (`WHISPER_CPU_THREADS` still honoured).
- **Split-threshold routing removed.** It existed to keep short clips off
  Whisper's 30 s window; both remaining engines handle any length, so the pool
  now just picks the least-busy ready worker. `TRANSCRIBE_SPLIT_THRESHOLD_SECS`
  and the /transcribe slider are gone.
- **install.sh: onnxruntime now comes from `onnx-asr[cpu]`.** It used to arrive
  only as a dependency of `useful-moonshine-onnx`; without the `[cpu]` extra a
  fresh install would have had no onnxruntime and Silero VAD would not load.
- **Fix: per-chunk resample ticked every 50 ms.** The transcription feed ran a
  stateless `resample_poly` on each bus chunk, leaving a filter transient at
  every boundary (37.6 dB SNR). Each stream now has a stateful decimator with
  the same filter; output no longer depends on chunking.
- **Fix: Moonshine cut off long transmissions.** The decoder had a flat
  192-token budget (~30-40 s of speech) against a 60 s utterance cap. The budget
  now scales with clip length.
- **Transcripts record their model.** New `model` and `proc_time` columns in
  `transcriptions.db` (migrated in place; older rows are '' / 0.0).

- **Net Player.** A new routable source, `netplayer`, for the prepared opening
  of a net (preamble, rules, check-in procedure) before going to open
  discussion. Five file slots (start / stop / seek, with -10s / +10s and a
  scrub bar) and five http(s) stream slots (start / stop). Slot choices are
  remembered in `~/.config/radio-gateway/netplayer.json`. One item plays at a
  time. Files are picked from `audio/net/` and can be uploaded from the Setup
  dialog on the Operate and Controls pages (`POST /netplayer`,
  `POST /netplayer/upload`). Like the announcer it is a ducker: RX and BGM on
  the same bus get out of its way. Wire the **Net Player** node to a bus in
  /routing to use it. A stream that never connects or goes quiet is dropped
  with the reason shown, and ffmpeg only ever gets http/https.

## [5.4.0] -- 2026-11-09

The web UI gets history: charts and timelines on most pages, a shell that
remembers where you were, and a phone layout that fits the screen. A code
review fixed a filter slowdown on silence and a bus reload race, and the
web login now throttles password guessing and records who logs in.

- **Shell.** The address tracks the open page (`#/routing`), so a reload or a
  bookmark returns to it. Menus open on hover and close when you click into
  the page. The health LED follows the 1 s status poll instead of a 60 s one.
  MP3/PCM volumes are remembered. Meters gain a peak-hold tick. On a phone the
  header is three rows and the meters two columns. Fixed: removing a meter row
  referenced two undefined variables.
- **Overview.** Trend tiles for CPU, temperature, RAM, network and gateway
  memory, and an Activity timeline: audio per recorded bus (from the loop
  recorder) and up/down per endpoint and for the gateway (from Prometheus),
  over 1 h / 6 h / 24 h.
- **Dashboard pages.** Tabs across Overview / Endpoints / Services / Operate.
  Endpoint cards: one row per direction (level, mute, gain), a gain readout
  that follows the slider, gauges for CPU/temp/RAM/disk, a 24 h link strip and
  a ping trend. Services: ADS-B trend lines, loop-recorder retention gauges.
- **Fleet Manager.** A run-history strip, one block per report; click a block
  to open that report. Timestamps read `Nov 09 06:03`.
- **TX Log.** Transmissions-per-day bars (click a day to jump to it) and a
  weekday-by-hour heat map, from the new `GET /transcription/stats?days=N`.
  Rows older than today show their date.
- **GPS.** A sky plot of satellite positions. A signal of 30 dB-Hz or more now
  counts as strong; the old cut-off of 35 painted a healthy fix amber.
- **SDR.** A Channel Activity timeline per recorded SDR bus.
- **New metrics**, sampled on scrape: `rg_host_mem_pct`, `rg_host_net_rx_bps`,
  `rg_host_net_tx_bps`, `rg_adsb_aircraft`, `rg_adsb_msg_rate`, and
  `rg_link_endpoint_ping_ms` per endpoint. Until the gateway has been
  restarted with these, the matching charts show only what the page has seen
  since it was opened.
- `web_pages/charts.js`: a small dependency-free chart kit (sparkline, strip
  timeline, histogram, shared tooltip) used by all of the above.
- Fixed: Transcribe and TX Log threw `openNav is not defined` on every load;
  unstyled form fields rendered as white boxes; six pages scrolled sideways
  on a phone.

### Fixed — filters ran ~13x slower on silence

A squelched SDR delivers exact zeros. The Butterworth voice filter's state
(and the per-source HPF / LPF / notch state) then decayed into subnormal
floats and stuck there, so every later silent chunk was filtered in
microcode: 1.27 ms per chunk instead of 0.1 ms, and 60% of the BusManager
tick thread in a live profile. `audio_util.settle_filter_state` zeroes a
state that has decayed below 1e-20. Audio output is bit-identical.

### Fixed — concurrent bus reloads

`BusManager.reload()` was not serialised. Two link endpoints registering
together (or an endpoint and a routing save) interleaved their stop / clear
/ start steps: seen 2026-11-08 as "Bus reload error: dictionary changed
size during iteration", and able to leave two tick threads mixing at once.
Reloads now hold a lock, and a tick thread that has been replaced exits
instead of resuming. New counters `rg_bus_reloads_total` and
`rg_bus_stale_tick_exits_total`.

### Fixed — Broadcastify "list index out of range"

A server that closed the connection without replying raised IndexError
while the rejection was being reported, hiding the cause. It now reports
"Icecast rejected: no reply".


### Changed — swallowed exceptions around real work are now logged

55 `except Exception: pass` blocks that wrapped real work now call
`log_exc()` (one line per call site per 5 minutes): KV4P transmit encode
and receive decode, bus shutdown (which unkeys PTT), link disconnect
callbacks, loop recorder retention deletes, endpoint and Windows client
settings saves, endpoint status collection, audio restart teardown. The
three queue-full handlers now pass only on `queue.Full`. About 150 remain
on purpose: closing sockets, killing helpers and removing temp files.

Endpoints get `gateway_link.py` without `log_util`, so it carries a minimal
`log_exc` of its own; endpoint plugins import it from there.


### Added — login throttling and an access record for the web UI

Basic auth answered password guesses as fast as they arrived, and nothing
recorded who logged in. A client that sends 5 different wrong passwords
within 10 minutes is now refused with 429 for 1 minute, doubling on each
repeat up to 1 hour, and stays refused even if it then sends the right one.
Through the tunnel the client is Cloudflare's `Cf-Connecting-Ip` (an IPv6
client is its /64); this machine is never blocked.

Only different wrong passwords count. A request with no credentials is not
a failure, and a dashboard tab left open across a password change repeats
one stale password and is not locked out.

The gateway log gets a `[WebAccess]` line for the first login from each
client per day, the first wrong password, and every block. No credentials
are logged. Counters: `rg_web_auth_failures_total`,
`rg_web_auth_blocks_total`, `rg_web_auth_refused_blocked_total`.


## [5.3.2] -- 2026-11-09

The SDR restarts itself once a day, the gateway's CPU use is now graphed in
Grafana, and an offline remote-audio client no longer fills the log.

- **Remote audio: an offline client is no longer logged as an error.** The
  server's connect loop logged every timed-out retry as a swallowed exception
  (a line every 5 min all night while the client PC was off). It now prints
  one line when the client becomes unreachable and one when it is back.

- **CPU metrics + Grafana CPU row.** `/metrics` now exports
  `rg_process_cpu_seconds_total` (plus memory/fds), `rg_thread_cpu_seconds_total{thread}`
  (numbered and per-connection threads collapsed to one label),
  `rg_helper_cpu_seconds_total{proc}` / `rg_helper_processes{proc}` for
  rtl_airband, the SDRplay API, ffmpeg, lame, parec, direwolf..., and
  `rg_host_cpu_seconds_total{mode}`. The dashboard gains four panels: gateway
  vs host, by thread, helper processes, and denoise CPU by bus. About 5 ms per
  scrape.

- **SDR daily restart.** `SDR_DAILY_RESTART_TIME` (HH:MM local, default
  `04:00`, empty = never) runs the same full rtl_airband + SDRplay API restart
  as the Restart button once a day. It waits up to 15 min for both tuners to
  go quiet first; a manual restart in progress counts for the day. SDR status
  reports `daily_restart_count`, `daily_restart_last` and
  `daily_restart_deferred_s`.

## [5.3.1] -- 2026-11-06

The SDR1 / SDR2 monitor buttons now play what the bus sends out, so the
routing page's processing buttons can be heard on them. Denoise on two buses
at once no longer gives occasional drops.

### Fixed — occasional audio drops with denoise (D) on two buses

With DeepFilterNet on both SDR buses there were occasional short drops.
Either bus on its own was clean. The `rg_denoise_apply_ms` histogram showed
it: chunks over 50 ms happened only with both on (14 in 13 minutes), never
with one. There were two causes:

- Every DeepFilterNet stream shared one class-wide ONNX session with two
  threads. Two bus workers then made concurrent calls on that one session,
  which on a 4-core box sometimes pushed a chunk past the 50 ms tick. Each
  stream now builds its own single-threaded session. That costs about 4 ms
  per chunk (19.7 against 15.5 ms median) and one more copy of the 16 MB
  model per denoising bus.
- The tick gave the worker one tick per chunk. On a miss it played the
  current chunk dry and the late denoised one on the next tick, so the audio
  skipped and repeated. The input queue also held only 2 chunks and dropped
  audio silently.

The tick now hands chunk N to the worker and plays chunk N−2: denoised if
the worker has finished it, otherwise that same chunk dry. Order never
changes and the worker has 100 ms. Buses with D on are 50 ms more delayed
than before (100 ms in all). When a bus goes quiet, `AudioProcessor.flush()`
plays out what is still held, on solo and listen buses only. Turning D back
on, or a gap of more than 0.5 s, starts clean instead of replaying old audio.

New counter `rg_denoise_late_total{bus,engine}` counts chunks that missed
their slot and played dry. It was zero after the fix with both SDR buses
denoising.

### Changed — SDR1 / SDR2 taps carry the processed bus audio

The SDR1 / SDR2 monitor buttons used to play the tuner's own chunk, taken
before the bus. So the routing page's G / H / L / N / D buttons on that bus
made no difference to what you heard. A tap now carries the final output of
the bus the tuner is routed to (gate, HPF, LPF, notch, denoise and the bus
delay), which is the same audio a P sink on that bus gets. If a tuner is on
more than one bus, the tap follows the first one in routing order. The
AS1 / AS2 taps are unchanged.

`pcm_taps.tap_bus_id()` finds the bus. It has to check every place a bus
type keeps a source. A solo bus holds a routed source in `_tx_sources` (or
as its `_radio`), not in `source_slots`, and the first version checked only
`source_slots`. So SDR1, which is on a solo bus, was silent while SDR2 on a
listen bus worked. `/sdrstatus` adds `tunerN_tap_bus`.

## [5.3.0] -- 2026-11-06

You can now listen to either SDR tuner on its own from any page, the same way
as the AllStar nodes, and the SDR page no longer offers sample rates that give
choppy audio or no audio at all.

### Added — SDR1 / SDR2 monitor taps in the shell bar

Two more buttons next to AS1 / AS2 that play one SDR tuner on its own in the
browser PCM stream. They work the same way as the AllStar taps: the tap is
filled in `get_chunk()` from the chunk the bus is already pulling (after
boost, the HPF/LPF and the audio processor), so it never takes audio away
from the bus. Turning one on doesn't change `/routing`.

All four taps are exclusive now. `pcm_taps.py` holds the single list of
tappable sources, and both the tick loop and every control endpoint use it.
Before this, the AllStar endpoint only looked at `_external_plugins`, so it
could not have turned off an SDR tap. A tuner only has audio while it is
routed to a bus, because unrouted tuners have their parec stopped. So the
button only shows while that tuner is capturing, and `/sdrcmd {cmd: pcm_tap}`
refuses a tuner that isn't running, rather than lighting a button that plays
nothing. `/sdrstatus` reports `tunerN_pcm_tap` and a `tunerN_tap_chunks`
counter.

### Fixed — SDR sample rates that dropped audio or gave none

rtl_airband steps `round(sample_rate / 16000)` input samples for each NFM
audio sample. At 1 MS/s that gives 15873 Hz audio, which drops, and at
500 kS/s it gives 16129 Hz, which chops. Both rates were on the menu. The
single-tuner zero-IF rates (every rate except 2.0 MS/s) were measured on the
RSPduo. At 384 kS/s both channels read about −75 dBFS, against about −33 at
2 MS/s low-IF, so the squelch never opened and no audio came out. 768 kS/s
behaved the same. The cause is not proven.

- `sample_rate_problem()` checks a rate against the driver, the 16 kHz audio
  rate and zero-IF. Apply refuses a bad rate and says why. A bad rate saved
  by an older version falls back to 2 MS/s and logs a warning.
- `sample_rate` is written to rtl_airband's config as whole Hz.
- The single and dual menus and Auto Center offer only 2.0 MS/s.

### Docs

- `docs/web-ui.md` describes the four monitor taps: exclusivity, why a tap
  copies the chunk instead of taking it from the bus, when the SDR buttons
  appear, and the control and status endpoints.
- `docs/radio-plugins.md` said single-tuner mode could cover 10.66 MHz. It
  runs at 2.0 MS/s (about 2 MHz), and the section now says why only that rate
  is offered and mentions the SDR monitor buttons.
- README *What's new* gains v5.1, v5.2 and v5.3. The list had gone from v5.0
  straight back to v4.6.

## [5.2.0] -- 2026-11-05

The SDR's audio filters do something now, and single-tuner mode can reach
them. Windows gets a desktop client with a packaged exe, remote audio copes
with senders that go quiet, and a few fixes from running 5.1.

### Fixed — the SDR LPF/HPF never filtered anything

The SDR page's LPF and HPF fields were written into the rtl_airband config,
but rtl_airband v6 only hands `lowpass`/`highpass` to its LAME MP3 encoder
(`output.cpp`, `airlame_init`). Its PulseAudio output, which is what the
gateway reads, is never filtered, so hiss above 2.5 kHz came straight
through whatever the fields said.

- **The gateway filters each tuner itself.** A 4th-order Butterworth
  low-pass (24 dB/octave) and a 2nd-order high-pass run on each tuner's
  audio, driven by the same fields. At the default 100–2500 Hz, 5 kHz is
  more than 20 dB down and 7 kHz more than 30 dB. 0 turns a side off.
- **HPF/LPF apply live.** Changing either field sends a new
  `set_voice_filter` command. The filter changes on the next audio chunk,
  with no rtl_airband restart and no audio gap.
- **Counters in `/sdrstatus`:** `tunerN_voice_filter` (for example
  `"100-2500 Hz"` or `"off"`), `tunerN_voice_filter_rebuilds` and
  `tunerN_voice_filter_errors`.

### Fixed — channel bandwidth was a 12 GHz filter

rtl_airband reads a decimal `bandwidth` as MHz. Dual mode wrote
`bandwidth = 12000.0`, so Ch BW never narrowed anything. It's written as a
whole number of Hz now, and the field is capped at 15 kHz (rtl_airband's NFM
audio rate is 16 kHz). `notch`, `notch_q` and `ampfactor` are always written
as decimals, because rtl_airband rejects a `notch_q` whose type doesn't
match `notch`, and JSON turns `30.0` into `30`.

### Added — per-channel filters in single-tuner mode

- Each channel row has a **Filters** panel: Amp, HPF, LPF, Ch BW, Notch,
  Notch Q, De-emphasis (or the device's setting) and Continuous output. The
  plugin already supported all of these per channel, but the page only
  showed frequency, mode, squelch and label.
- Apply & Restart used to rebuild channels from those four fields and drop
  everything else; it keeps them now. Adding or removing a channel no longer
  throws away unsaved edits in the other rows.
- 750 µs is a De-emphasis option on all three tau menus.

### Added — Windows desktop client

- `windows_audio_gui.py`, a customtkinter front end for the existing engine
  in `windows_audio_client.py`: device menus with live swap, meters, mic
  gain / duck / voice effect, hold-to-talk with an optional global hotkey,
  WAV recording and a tray icon. The console client is unchanged.
- A Stats tab: TX/RX throughput, gateway round trip and jitter, level
  history, TX loop time, xruns and queue depths, CPU per thread, memory and
  GPU load. Controls and Stats sit side by side on wide windows.
- `build_windows_client.ps1` builds a one-file `RadioGatewayClient.exe`. The
  exe loads the client code from `%LOCALAPPDATA%\RadioGatewayClient\app`, so
  the gateway's self-update can replace it, and falls back to the bundled
  copy if an update fails to import.
- Starting the exe quits any copy already running. A saved audio device
  that's missing is never swapped for a stand-in. The gateway box remembers
  recent gateways and can auto-connect on start.
- While idle (program feed off, PTT released) the client sends a 2-byte
  keepalive once a second instead of ~768 kbps of zeros.

### Fixed

- **Remote audio RX tolerates silence-suppressed senders.** Keepalive frames
  reset the idle timeout (now 5 s) without reaching the queue or meter. The
  jitter buffer re-primes after 0.75 s of silence, and the meter decays when
  starved.
- **Remote audio TX dials the connected RX peer's address**, falling back to
  `REMOTE_AUDIO_HOST`, which went stale when the client's DHCP lease moved.
- **AIOC PTT recovers after USB re-enumeration.** The AIOC sometimes comes
  back as a new hidraw node; the old handle then failed every PTT with "No
  such device" until a restart. The plugin reopens the handle when a write
  fails.
- **The fleet manager's daily run can reach the web API again.** Since 5.1's
  default login its curls got 401. Each one-shot run now gets a 0600 curl
  auth file (`GW_CURL_AUTH`), deleted afterwards.
- The status email shows SDR2 and AllStar node lines; the manager alert
  email lists up to 30 findings, not 10.
- CI installs soundfile and scipy, which the web server and the SDR filter
  test import.

### Upgrading to 5.2.0

- **SDR audio sounds different at the default settings.** The 100–2500 Hz
  band that was always in the fields is applied now, so there's noticeably
  less hiss and a little less top end. Raise LPF (up to 8000) or set it to 0
  for the old sound. A gateway restart loads the new plugin.
- If you raised De-emphasis to fight hiss, try lowering it again; the
  low-pass does that job without dulling the voice as much.

## [5.1.0] -- 2026-10-23

The security half of the 2026-10-22 review. The web UI has a login and
refuses cross-site requests, the tunnel needs a password, link endpoints
authenticate with their own keys, and endpoint updates are signed. Plus the
SDR priority setting finally does something, and the docs catch up with 5.0.

### Security — web UI, link port and endpoint updates

Fixes H1, H3, H4, H5 and M3 from the 2026-10-22 review. Two of these change
behaviour on upgrade; see *Upgrading to 5.1.0* below.

- **Cross-site requests are refused.** POSTs and WebSocket upgrades whose
  `Origin` isn't the gateway, and cross-site sub-resource GETs, get a 403.
  Any web page you visited could previously drive the UI with your
  credentials, up to `/manager/save` + `/manager/run` (Claude with
  `--dangerously-skip-permissions`), `/reboothost` or `/ws_mic`.
- **The web UI has a login by default: `user` / `user`.** The user name is
  a new setting, `WEB_CONFIG_USERNAME` (it was fixed at `admin`), and
  `WEB_CONFIG_PASSWORD` used to default to blank, meaning no login at all.
  A blank line in an existing config keeps the new defaults, because the
  loader skips blank values, so every install now asks for a login. The
  MCP server and the fleet manager use the same settings, and
  `transcribe_worker.py` gained `--gateway-username`; both its options
  default to `user`.
  `/metrics` stays open to clients on the gateway itself so the local
  Prometheus scrape keeps working.
- **No password, no tunnel.** With `WEB_CONFIG_PASSWORD` blank, requests
  through the Cloudflare tunnel get a 403, except the endpoint update routes
  and `/ws/link`, so tunnel endpoints keep working. The LAN is unchanged.
  `WEB_TUNNEL_ALLOW_NO_PASSWORD = true` restores the old behaviour.
- **Link endpoints authenticate, with nothing to set up.** The gateway
  generates a master secret (or uses `LINK_SECRET`) and gives each endpoint
  its own key the first time it connects (trust on first use). From then on
  that name must answer a per-connection challenge, checked before the
  duplicate-name eviction, so a host on the network can no longer take over
  `kv4p-v` or `ic7100`. `/ws/link` skips Basic auth, so a web password
  doesn't lock tunnel endpoints out. New: `LINK_SECRET`, `LINK_ENROLL_NEW`
  (turn off once everything has enrolled), `LINK_BIND` (one interface).
- **Signed endpoint updates.** `/api/endpoint/files` is signed with the
  requesting endpoint's key, and an endpoint with a key refuses a bundle that
  isn't. Endpoints now write only the files on their update list (a `../`
  name was written anywhere before). The update routes need no web password.
- **/config hid only six secrets.** It now hides every key whose name
  contains PASSWORD, SECRET, PASSCODE or TOKEN, which adds the three Mumble
  passwords and `CAT_PASSWORD` (shown in clear before).
- The fleet manager's localhost snapshot sends the web password when one is
  set (it got 401s before).

### Upgrading to 5.1.0

- The web UI now asks for **user / user** unless you set your own
  `WEB_CONFIG_USERNAME` / `WEB_CONFIG_PASSWORD` (do). Saved browser logins
  for `admin` stop working. The room-monitor Android app sends no
  credentials and stops connecting. Remote transcribe workers need
  `--gateway-password` if you change the password from `user`.
- Link endpoints need nothing. Update the gateway; each endpoint connects as
  before, self-updates, and picks up its key on the next connect. Old
  endpoint code is accepted until then. The first key delivery is in the
  clear on the LAN, so once the gateway log shows "stored its key — enrolled"
  for every endpoint, set `LINK_ENROLL_NEW = false`. See
  [gateway_link.md](docs/gateway_link.md#authentication).
- Endpoints that share a host now keep their keys in separate
  `link_secret.<name>` files. An existing shared `link_secret` is still read,
  so nothing needs re-enrolling.

### Fixed

- `SDR_PRIORITY_ORDER` now takes effect. Both tuners were added to the listen
  bus at the same priority, so they always played together whatever the
  setting said. `sdr1` / `sdr2` now let that tuner duck the other while it has
  signal, and `equal` mixes both. Needs a gateway restart to change.
  (With `REMOTE_AUDIO_PRIORITY = 1`, remote audio now also ducks the
  lower-priority tuner, as it would any lower-priority source.)

- Endpoints sharing a host overwrote each other's link key in one shared
  `link_secret` file, so after a restart all but the last to enroll were
  refused ("enrolled name, bad key"). Each key now has its own file.
- RemoteAudioServer retried an unreachable client every few seconds; the
  delay now doubles up to 60 s and resets on connect (about 12 log lines a
  minute down to 1).

### Changed — code layout

- `audio_sources.py` (4,200 lines, 14 classes) is split into a `sources/`
  package, one family per module. `audio_sources.py` re-exports every class,
  so existing imports and plugins are unchanged.
- The HTTP request handler and server classes moved out of
  `WebConfigServer.start()` (381 lines) into `web/handler.py`. Routes, auth
  and dispatch are unchanged.
- Docstrings for `text_commands`, the IC-7100 plugin and the Windows client.
  `MEGA_PLAN.md` moved to `docs/history/mega-plan.md`.

### Docs — brought up to date with 5.0.0

- `docs/gateway_link.md` rewritten: it still described the v1 single-endpoint
  MVP. Now covers LOG frames, the WebSocket tunnel transport and the shared
  codec, the PTT time-out, routing ids, self-update and every endpoint flag.
- `docs/config-reference.md`: `config_schema.py`, in-place saving from the
  config form, `[plugin.instance]` sections, bad-value warnings, the new way to
  add a key, retired keys (`TELEGRAM_*`, `SUPERVISE_DARKICE`, ...).
- `INSTALL.md`: an *Updating an existing install* section with the 5.0.0
  steps, the real 16 installer phases (no more tmux), the startup hardware
  check and `[swallowed]` lines, HTTPS troubleshooting.
- `README.md`: v5.0 highlights, current repository layout, how to run the
  tests and lint that CI runs. `CLAUDE.md`: tests/CI and the 5.0.0 code
  conventions.
- Plugin guide, radio plugins, audio routing, mixer design, web UI, loop
  recorder, MCP, endpoint logs and Pi endpoint pages: the transmit time-out,
  BusManager tick priority and GC ownership, 48 kbps loop recording, file
  paths that had moved, TH-9800 maker (TYT, not Yaesu).
- `examples/gateway_config.txt`: header section names that didn't exist,
  retired `SDR_PRIORITY` / `SUPERVISE_DARKICE` marked as such.
- Config page: hints for `PTT_TIMEOUT_SECONDS`, `LOOP_RECORD_KBPS`,
  `WEB_CONFIG_HTTPS` and `ENABLE_ALERT_ENGINE`.
- Removed the unused `telegram.png` and `voice.png` screenshots.

## [5.0.0] -- 2026-10-23

A full code review, its fixes, and a refactor of the parts the bugs kept
coming from. Saving config no longer deletes things, every PTT path has a
time-out, the WebSocket and config code each exist once, and CI runs the
whole test suite off the box on every push. Plus the Telegram bot is gone
and alerts are emailed (below).

### Fixed — saving config deleted the kv4p sections and 14 settings

`_save_config` regenerated `gateway_config.txt` from the form layout alone, so
every save (config form, TTS engine switch, soundboard categories) dropped the
`[kv4p.*]` sections that spawn the kv4p endpoints, all comments, and keys with
no layout entry (`SUPERVISE_MUMBLE`, `PACKET_APRS_IS_PASSCODE`,
`MANAGER_CLAUDE_MODEL`, ...). It now edits the file in place: only lines whose
values change are rewritten, and missing layout keys are appended under their
section. Unmatched POSTs no longer fall through to the config save; only
`POST /config` saves, everything else is a 404.

### Fixed — HTTPS modes and the web UI in Let's Encrypt mode

- `WEB_CONFIG_HTTPS` defaulted to the bool `False`, so `self-signed` and
  `letsencrypt` were coerced to off. The default is now the string `'false'`.
- `web/certs.py` used a `_thr` alias lost in the May mixin split. In
  `letsencrypt` mode the NameError stopped `serve_forever`, taking down the
  web UI, MCP and tunnel link endpoints. Renewal now starts after the server
  is serving, in its own try.
- The MCP server had its own config parser: it kept inline comments and quotes
  in the password and spoke plain http to a TLS socket in the documented HTTPS
  modes. It now uses `parse_config_value` and maps every mode.

### Added — a transmit time-out timer on every PTT path

A manual PTT for the TH-9800, D75, KV4P or IC-7100 (web UI, keyboard, MCP tool)
stayed keyed until something unkeyed it. `PttTimeOutTimer` force-unkeys after
`PTT_TIMEOUT_SECONDS` (default 180, 0 = off) and refuses re-keys until a 5 s
pause. It covers `TH9800Plugin._set_ptt` and every endpoint PTT command.
Shutdown also runs every cleanup step now, even when an earlier one raises; a
failing loop recorder used to stop cleanup with PTT still keyed.

### Fixed — smaller bugs found in the review

- SDR filter toggles imported a module that no longer exists, so the flag
  flipped but the audio didn't change.
- `gc.disable()` is process-wide and only the bus tick re-enabled collection;
  with no busses nothing ever collected. BusManager now owns it.
- The log viewer could raise "deque mutated during iteration"; alert emails
  showed the oldest 200 log lines, not the newest; `print(a, b)` logged only
  `a`.
- Loop segments dropped their queued tail on close.
- Oversize link LOG batches raised `struct.error` and stopped that endpoint's
  log shipping for good; they are split now.
- The repeater scan recorded the previous frequency when a tune failed.
- Pre-flight `pgrep -f radio_gateway.py` SIGKILLed editors, greps and test
  runs; it now matches only real gateway processes. The CPU governor write
  ran a stray `sudo tee` with no input.
- Endpoint updates never persisted on read-only-root endpoints (missing
  `import subprocess`).
- Config: keys inside a `[plugin.instance]` section leaked into the main
  config (`MUMBLE_PORT` under `[kv4p.vhf]` overrode the real one); one bad
  value aborted loading every key after it; the section reader cut `/#` to `/`.
- WebSocket: split headers or masks desynced the stream, pongs over 125 bytes
  had a wrong length, the client sent unmasked control frames, fragments
  weren't supported, and any 64-bit length was buffered. Frames over 1 MB now
  drop the connection.

### Changed — efficiency

- `LOOP_RECORD_KBPS` (default 48, was a fixed 128): about 0.5 GiB/day per
  loop-enabled bus instead of 1.3.
- WebSocket masking is about 40x faster (0.48 ms -> 0.012 ms per audio frame).
- A repeating tick-loop error prints its traceback once, then a count once a
  minute, instead of 20 tracebacks a second.
- `/sysinfo` caches interface addresses for 30 s instead of spawning `ip`.
- The old audio transmit loop runs at normal priority; only the BusManager tick
  (which does the real audio work) is SCHED_RR.

### Changed — refactor

- **One config schema.** Defaults, types and the web form layout live in
  `config_schema.py`; `Config`, the section reader and the form all use it.
- **One WebSocket codec** in `gateway_link.py`, shared by the browser audio,
  mic, monitor and link handlers and the link client.
- **Hardware libraries are checked at startup** (`hw_deps.require()`, with
  install hints) instead of exiting at import, so every test runs off the box.
- **CI**: `.github/workflows/ci.yml` runs ruff and all tests
  (`tests/run_all.py`) on every push.
- **Swallowed exceptions are logged**: 176 silent `except: pass` blocks now
  print `[swallowed] file:line ...` once per call site per 5 minutes
  (`log_util.log_exc`).
- **Optional pinned venv**: `scripts/venv.sh freeze|build|check|use|unuse`
  runs the service from a venv built from `requirements.lock`. Nothing
  changes until you run `use`. `mcp<2` is pinned.
- IC-7100 CI-V commands, Mumble `!` commands and shutdown are table-driven
  or step-by-step instead of long if-chains.
- Removed about 400 unused imports, 17 dead functions, the legacy gateway DSP
  in `core/audio_proc.py`, and the duplicate `scripts/remote_bt_proxy.py`
  (`tools/` is the one copy).

### Upgrading to 5.0.0

Pull and restart. Watch the startup log for `WARNING: gateway_config.txt:<line>:`
lines: a bad value now warns with its line number and keeps its default
instead of silently stopping the load. Keys you had put inside a `[plugin.instance]` section no
longer affect the main config; move them to the main section if you meant
them globally. New keys: `PTT_TIMEOUT_SECONDS` (180) and `LOOP_RECORD_KBPS`
(48). If you use `scripts/remote_bt_proxy.py`, use `tools/remote_bt_proxy.py`.

### Removed — the GUI Test Bench page

`/test` (`web_pages/test.html`, 300 lines) and its System-menu link. It was a
standalone widget playground that called no endpoints and that nothing else
linked to.

### Removed — the Telegram bot; alerts are emailed instead

The bot and everything behind it are gone: `tools/telegram_bot.py`, the
`telegram-bot` and `claude-gateway` services and `claude-gateway.sh`, the
`/telegram` page, `/telegramstatus`, `/telegramcmd`, `/open_tmux`, the Telegram
dashboard chip and panel, the `telegram_reply` / `telegram_status` /
`telegram_logs` MCP tools (170 -> 167), and every `TELEGRAM_*` config key.
Voice-note-to-radio-TX went with it. Claude Code's own remote control replaces
the interactive side.

Why: the bot typed messages into a `--dangerously-skip-permissions` Claude
session, so the only lock was the Telegram account itself — a hijacked account
was a root shell (`sudo` is NOPASSWD here), with no second factor, allowlist or
confirmation.

Alerts moved to email (`EmailNotifier`, already used for startup, periodic
status, tunnel and DDNS notices):
- **Fleet Manager** reports (`elevated`/`warning`), the pre-fix "attempting"
  notice and the post-fix outcome. The notice is sent synchronously before the
  fix runs because `restart-gateway` kills the sender; SMTP is bounded at 15 s.
- **In-process alert engine** (`alerts.py`). It now defaults to **off** (`ENABLE_ALERT_ENGINE = false`): the key had dropped out of the live config while the code defaulted to on, so it was running and would have started emailing raw-threshold noise.
- **Broadcastify stream alerts** already emailed; the duplicate Telegram send
  was dropped.
- A missing or unconfigured notifier is logged as `ALERT NOT SENT (email not
  configured)` rather than swallowed, and `install.sh`'s health check now warns
  when `EMAIL_APP_PASSWORD` is unset.

Also removed with it: the Fleet Manager's tmux fallback (`MANAGER_RUN_MODE`,
`_send_to_tmux`, `_run_via_tmux`, `tests/test_manager_tmux_submit.py`) — with no
`claude-gateway` session it could only fail — and `tmux` from the installer's
package list.

### Fixed — transcription keyword alerts had been dead

`TRANSCRIPTION_ALERT_KEYWORDS` (and the keyword box on `/transcribe`) POSTed to
`/telegram_send`, a route that no longer exists, inside a bare `except: pass`,
so it silently did nothing. `check_keywords()` now returns the hit and the
transcriber emails it, at most once per keyword per 5 minutes, from a background
thread. `TRANSCRIBE_FORWARD_TELEGRAM` / `forward_telegram` (same dead route) is
removed.

### Upgrading

On an existing install, after pulling: `sudo systemctl disable --now
telegram-bot claude-gateway`, remove `/etc/systemd/system/telegram-bot.service`
and `claude-gateway.service`, then `sudo systemctl daemon-reload`. Delete the
`[telegram]` block from `gateway_config.txt` (unknown keys are harmless, but the
bot token should not sit there), revoke the bot with `@BotFather`, and remove
the `telegram-bot` and `claude-gateway` entries from your `SYSTEM_MANIFEST.md`.
Set `EMAIL_ADDRESS` and `EMAIL_APP_PASSWORD` if you have not, or nothing will
tell you when something breaks.

### Removed — the /voice page and its MCP tools

The talk-to-Claude tmux relay is gone: `web_routes_voice.py`, `voice.html`, the
`/voice`, `/voice/status`, `/voice/view`, `/voice/send` and `/voice/session`
routes, the Voice nav link, the "Voice Tmux"/"LAN Voice" lines in the status
emails, and the `voice_view` / `voice_status` / `voice_send` MCP tools
(173 -> 170). Claude Code's own remote control replaces it.

It ran in its own `claude-voice` tmux session and shared nothing with the
Telegram bot, which used `claude-gateway` (both since removed — see above). `/voice/send` typed into a
`--dangerously-skip-permissions` session, so on an install with a blank
`WEB_CONFIG_PASSWORD` it was an unauthenticated command path. That is closed.

### Added — 18 MCP tools (155 -> 173), audit of the tool layer

The BGM beds, per-bed announcer, hot-swappable TTS engine and soundboard
category picker (v4.3/v4.4) had web routes but no MCP tools: `bgm_status`,
`bgm_control`, `announcer_status`, `announcer_configure`, `tts_engine_status`,
`tts_engine_set`, `soundboard_categories`, `soundboard_set_categories`,
`soundboard_refresh` (new `mcp_server/tools/audio_beds.py`).

A dashboard-vs-tools sweep then added the panel actions that had no tool:
`gps_set_position`, `gps_switch_mode`, `transcription_search` (FTS5),
`trace_status` (the trace toggles were blind), and TH-9800 CAT
link recovery — `cat_serial_status`, `cat_reconnect`, `cat_serial_connect`,
`cat_setup_radio`. `cat_setup_radio` overwrites the radio's settings from
config; none of these key the transmitter. Still gated, not built: TH-9800
`MIC_PTT`, KV4P test tone, and IC-7100 power/mic gain (TX-side).

Deliberately NOT exposed: restart/reboot/exit routes, `/config` (carries
secrets), websocket and file-serving routes, worker self-registration.

### Removed
- `broadcastify_control` (start/stop/restart) went away with the dead DarkIce
  control surface in `e18435b`; docs and tool counts still listed it.

### Fixed — a config value could not contain a `#`

`PACKET_APRS_SYMBOL` could not be set from `gateway_config.txt` at all. Its
default `/#` — the standard APRS digipeater symbol — read back as `/`, because
the parser treated every `#` as the start of an inline comment. Quoting did not
help either: surrounding quotes were stripped *before* the comment split, so
`"/#"` truncated exactly the same way. Setting the key did something other than
what it said, with no error anywhere.

`parse_config_value()` now applies three rules in order:

1. **A quoted value is literal.** Everything between the opening quote and the
   matching closing quote is the value; anything after it is discarded. An
   unterminated quote is left as-is rather than swallowing the rest of the line.
2. **`#` starts a comment only at the start of a value or after whitespace.**
   `foo # note` comments; `/#` does not.
3. **Text inside `{braces}` is exempt**, nesting included — smart-announce
   prompts use `#` inside brace expressions.

Rule 2 is what makes this safe to land on live configs. Verified rather than
assumed: running the old and new parsers over the gateway's own
`gateway_config.txt` produces **identical values for all 384 keys**, and over
the example template the only difference is `PACKET_APRS_SYMBOL: '/' -> '/#'`
— the bug itself. `PACKET_APRS_SYMBOL = /#` is restored to the template,
uncommented.

The **write** side is the other half of the same bug. `_save_config` rewrites
the entire config file whenever the web form is saved, emitting bare
`KEY = value`, so a reader fix alone would still lose data the next time you
pressed Save. Both halves now live in a new `config_format.py`:
`format_config_value()` quotes a value exactly when `parse_config_value()`
would not give it back unchanged — using the reader itself as the oracle, so
there is no second copy of the rules to forget to update, and the other ~400
keys stay unquoted and readable.

Tests: `tests/test_config_value_parsing.py` — 18 parser cases, twelve
round-trip cases, and three end-to-end through `Config.load_config()`.
`unspaced hash kept` and `spaced comment` pin the two directions of rule 2
against each other, because a rule that fixes one by breaking the other is not
a fix.

## [4.6.0] -- 2026-08-27

Claims that used to be taken on trust now require evidence: a reconnect is not
a recovery until bytes move, a PTT is not a key until the radio hears it, and a
sink fed by two buses is refused rather than silently mangled. Plus the config
form stops handing secrets to the browser, and the manager stops burning 68M
tokens to ask a 3k-token question.

### Security — the config form was shipping secrets to the browser

`type="password"` masked the six sensitive keys **visually** while the real
value still sat in `value="..."` — readable via View Source by anyone who could
load `/config`, which has no auth. They now render as empty text inputs.

Not `type="password"` with a blank value either: that made Chrome treat
`/config` as a login page and fire password-reuse warnings on the rotating
`trycloudflare` hostname. There is no login here, so there is no password field.

Blank now means **keep the stored value** — `handle_config_form` drops empty
sensitive keys before `_save_config`, which falls back to the current config.
Without that half, every config save would have wiped all six secrets.

`DDNS_PASSWORD` was being rendered in clear and is now in `_SENSITIVE_KEYS`.

### Fixed — reconnect workers were murdering each other's connections

The 2026-08-19 flap: **1850 reconnect attempts in 3 h 42 m**, with attempt
numbers printing out of order (#79, #83, #72, #85) because ~8 workers were live
at once. `_connect()` writes shared instance state (`_encoder`,
`_icecast_sock`, `connected`), so concurrent workers corrupted each other — one
connects, the next one's `close()` drops that fresh connection, and its own
connect is then refused `403 Mountpoint in use` by the server still holding the
mount.

- `_connect_lock` serialises the destructive half (close + `_connect`). It is
  held across a network round trip, so it stays separate from `_reconnect_lock`,
  which guards a bool for microseconds — merging them would block the trigger
  path behind the connect path.
- `_reconnect_epoch` retires workers the watchdog has superseded rather than
  letting them touch a connection that is no longer theirs.
- `_reader()` binds the encoder and socket of **its** connection via default
  args. It used to re-read `self._encoder` every iteration, so a surviving
  reader from the old connection would drain the NEW encoder's stdout into the
  NEW socket — two readers, one pipe, interleaved MP3 frames.
- `superseded`/`wedged` counters are exported through `get_status()`, because
  the only other evidence the fix works is an absence of log spam, which is
  indistinguishable from the feature never running.

### Changed — manager checks run as one-shot `claude -p`

Manager runs were pasted into a long-lived Claude TUI that never exited. One
session ran Jul 29 – Aug 6 (9 days, 297 turns) with context growing
monotonically 41k → 403k tokens. It cost 42.9M cache-read + 24.9M cache-write +
266k output ≈ **68M tokens to move ~174k tokens of actual content** — roughly
390× amplification.

The cache-write half is the real cost, and it is not about verbose logs. Runs
are an hour apart, past the prompt-cache TTL, so each hourly check re-wrote the
entire accumulated history at the 1.25× premium just to ask a ~3k-token
question: single late-life runs paid 290k, 348k and 371k cache-write tokens.
Trimming log output attacks the 174k and does nothing about the 390×.

Nothing needed that continuity — `_build_prompt` already inlines the whole
snapshot and the answer returns via `manager_reports.jsonl` keyed by `run_id`.
`_run_oneshot` spawns a fresh process per run, so the growth is structurally
impossible. `MANAGER_RUN_MODE=tmux` keeps the old path as `_run_via_tmux`.

Failure handling is stricter than the polling loop it replaces: timeout,
missing binary, and clean-exit-without-report each write an elevated report
carrying the real stderr rather than hanging 600 s in silence.

New keys: `MANAGER_RUN_MODE`, `MANAGER_CLAUDE_BIN`, `MANAGER_CLAUDE_MODEL`,
`MANAGER_MAX_TURNS`. Documented in [`docs/fleet-manager.md`](docs/fleet-manager.md).

### Changed — the supervised-process table is pre-collected in the hourly snapshot

`hourly.md` requires cloudflared/mDNS state in every report — they have no
other check anywhere — but the hourly prompt tells the run not to collect data
itself. The only way to satisfy both was a `processes_status` tool call, and in
a one-shot run every tool call is another full re-read of the ~43k context.

`/api/processes` is now part of the snapshot (+520 tokens), so a healthy hourly
check needs no probes at all: read, threshold, append the report. Measured on
live runs: **4 turns / 172.7k tokens → 2 turns / 85.7k**.

### Added — Windows client: live device switching and self-update

Device switching (`i` = TX feed, `k` = mic, `o` = RX speaker) opens a modal
list over the dashboard; audio keeps running until a choice is committed.

The picker never touches a PortAudio stream. Selecting only sets
`state["<kind>_dev_pending"]`; the thread that owns that stream consumes it on
its next loop iteration and does the close/reopen itself, so a stream is only
ever manipulated from the thread that created it. Each switch rebuilds the new
device's native rate, channel count, block size and resampler, and drains the
capture queue first — bytes captured at the old rate would be garbled by the
new device's parameters. A device that won't open falls back to the one that
was working. The mic thread no longer exits when a device fails to open, which
previously made it impossible to pick a replacement without restarting.

Self-update mirrors what the Linux link endpoints already do: hash the local
files, compare with the gateway, pull the bundle and relaunch. The gateway
serves it from `/api/winclient/{version,files}`, kept as a **separate manifest**
from `_ENDPOINT_FILES` — that list is hashed as a unit and its copy in
`tools/link_endpoint.py` must stay byte-identical, so adding the Windows client
there would change the shared hash and push a useless bundle to every endpoint.

New page: [`docs/windows-client.md`](docs/windows-client.md).

### Added — the web mic ducks local playback while keyed

On a speakerphone the dashboard's own playback is acoustically coupled back
into the browser mic, so the operator hears themselves returned. Holding MIC
(or Space) now silences local output for the duration of the hold.

The PCM player's gain node covers PCM, AS1 and AS2 together — the AS taps feed
their RX audio into the PCM stream rather than playing separately — and the MP3
`<audio>` element is muted alongside it.

- `_wsApplyGain()` is the single writer of the PCM gain, so a slider drag
  mid-over can't un-duck the stream.
- A 15 ms ramp rather than a step, which would click on a live stream.
- `.muted` rather than `.volume`, leaving the user's slider value intact.
- Duck on press, not on session open, so nothing leaks while `getUserMedia` is
  still prompting.
- `micTeardown` and the `getUserMedia` rejection clear `_micKeyed` directly,
  bypassing `micRelease` — both un-duck explicitly, otherwise a dropped socket
  or a denied prompt would strand the dashboard permanently silent.

### Fixed — DDNS updated unconditionally, and could not see hostname expiry

The updater POSTed to No-IP every cycle regardless of whether the public IP had
changed, so the interval had been pushed to 30000 s (8 h 20 m) to stay under
their abuse threshold — at the cost of up to 8 h of stale DNS after a change.

It now polls the public IP via `DDNS_CHECKIP_URL` and only calls the provider
when it actually differs, plus a forced update every `DDNS_FORCE_INTERVAL` as a
safety net. The interval drops to 300 s: **change detection goes from ~8 h to
≤5 min while provider traffic falls from ~3/day to roughly one per month.**

Failures back off exponentially (6 h cap). Fatal codes (`nohost`, `badauth`,
`abuse`, …) start at the cap since they never self-heal — without this a dead
hostname would send 288 `nohost` calls/day, worse than before.

`DDNS_VERIFY_DNS` adds independent verification: resolve the hostname and
compare against our real public IP, emailing after `DDNS_MISMATCH_GRACE`
consecutive bad checks and again on recovery. This deliberately does **not**
trust the provider's response — a No-IP DDNS Key updates whatever hostname it
is bound to and ignores the hostname parameter, so an expired name can return
`nochg` while resolving to nothing. That is how the previous failure went
unnoticed.

New keys: `DDNS_CHECKIP_URL`, `DDNS_FORCE_INTERVAL`, `DDNS_VERIFY_DNS`,
`DDNS_MISMATCH_GRACE`, `DDNS_ALERT_INTERVAL`, `DDNS_UPDATE_INTERVAL`.

### Fixed — a Telegram answer composed but never sent looked identical to silence

`telegram_reply()` is the only path from the tmux session back to the phone, so
a missed call is invisible: "answered but never sent" and "never ran" both look
like silence. That cost a real answer — the session composed a full reply in
the pane and never sent it, and nothing anywhere recorded a problem.

After injecting a prompt, a watchdog thread polls the `last_reply_time` that
`telegram_reply()` stamps into the status file. If it hasn't moved within
`TELEGRAM_REPLY_TIMEOUT` (new, default 300 s, 0 disables), the bot sends the
last assistant block from the pane so the answer still reaches the user. When
nothing on screen looks like an answer it reports the silence and echoes the
question instead.

`_inject` also sends `C-u` before pasting, so a half-typed line in the prompt
box cannot get the injected prompt appended to it and submitted as one garbled
request.

### Fixed — tests exhausted /tmp's inode table, and two stubs silently disabled a suite

`test_soundboard_categories.py` called `tempfile.mkdtemp()` without cleanup, and
each case pre-creates one stub file per pool entry (~780) to keep
`_fill_soundboard_slots` off the network. One run leaked 144 directories and
~64,000 inodes.

Repeated runs filled the inode table — 2,035,767 inodes, 100% used, ~3000 stale
dirs — while `df -h` still showed **gigabytes free**, because the stub files are
empty. Every process writing to `/tmp` then failed with `No space left on
device`, and the test itself started failing because it could not create files,
which reads as a code regression rather than a full disk.

All suites now share `tests/_tmpdirs.py`, which closes a gap the earlier
per-file helpers shared: `atexit` does **not** run when a runner's timeout kills
the process, and these suites are slow enough to be killed in practice. A run
killed mid-way is exactly when the most directories are outstanding. Three
mechanisms, because one is not enough:

| Mechanism | Covers |
|-----------|--------|
| `atexit` | Normal exit, including a non-zero exit after a failure |
| `SIGTERM`/`SIGINT` | Runner timeouts; re-raised with the default handler so the exit status still reflects the signal |
| Stale sweep | `SIGKILL` cannot be trapped, so each run removes same-prefix dirs older than an hour |

Every suite now measures **+0 inodes and 0 leftover directories**, verified
including a SIGTERM mid-run.

Separately, `tests/test_stream_dead_uplink.py` pins the 2026-08-21 stall, and
adding it exposed that the two hand-rolled stubs were missing the new
attributes. Omitting them did **not** fail the suite:
`test_stream_reconnect_flap` raised `AttributeError` inside the reconnect worker
*and* inside the watchdog thread, both daemon threads, so both tracebacks were
swallowed and the suite exited 0 while the code under test was dead. The
visible symptom was the FIXED row quietly dropping to `attempts=1/wedged=0` —
which reads as an improvement. It was the watchdog never running at all.

### Fixed — "Reconnected successfully" now means bytes actually moved

`self.connected` on the Broadcastify source only ever meant "the Icecast
SOURCE handshake was accepted", but three places read it as "the stream is
up". On 2026-08-21 the uplink stalled for ten minutes and the difference
became the whole story: ten reconnect attempts each completed their handshake
and each logged `Reconnected successfully`, while `rg_stream_bytes_sent_total`
sat at a flat **+0 for 2.5 of those minutes**. TCP connected, Icecast
accepted, not one payload byte moved. The 30 s health check agreed, printing
`Stream recovered` and emailing it five times. The incident was invisible in
the log and obvious in Prometheus — and only Prometheus was right.

Two claims now require evidence:

- `_confirm_bytes_moving()` holds a fresh connection for up to
  `STREAM_CONNECT_CONFIRM` (5 s) waiting for `_bytes_sent` — which `_connect()`
  zeroes, so the advance cannot be inherited from the previous connection — to
  leave 0. It logs the success with the byte count and how long it took, or
  reports `connected but no data moved in Ns — NOT counting this as
  recovered`.
- A new `data_flowing` property requires a byte to have reached the server
  within `STREAM_FLOW_STALE_AFTER` (15 s), and the health check in
  `core/lifecycle.py` uses it in place of bare `connected`. A mount pushing
  nothing is down, and now alerts as down.

Neither path tears anything down. A blocked write already trips the 1 s
`_encoder_write` deadline, `_on_encoder_wedged` reaps and retries, and
`_supervisor_loop` backstops it; both fired correctly throughout the stall.
The recovery machinery was never the bug — the success message was. A teardown
here would only add a third path racing the two that work.

Regression test: `tests/test_stream_dead_uplink.py`. Case 4 is the load-bearing
one — it proves that a `_bytes_sent` left over from the previous connection
*would* confirm a dead link, so the zeroing in `_connect()` is what makes the
check mean anything.

The keepalive feeds the encoder every 50 ms whether or not the radio is busy,
so a healthy 32 kbps mount hands the reader a 4096-byte chunk about once a
second. 5 s is ~5x that margin and 15 s is ~15x, so a quiet channel never
trips either check. The reconnect watchdog budget gains `STREAM_CONNECT_CONFIRM`
to cover the confirmation wait, which happens inside the worker it watches.

### Fixed — recovery emails no longer arrive titled "Stream Down"

`_send_stream_alert` hardcoded the subject `Broadcastify Stream Down` for
every alert it sent, recovery included. The body was right and the subject was
wrong, and the subject is the half you see in a phone notification — so the
2026-08-21 stall sent ten "Down" mails in ten minutes, five of which were
actually announcing successful recoveries. It takes a `subject` now, and both
callers in `core/lifecycle.py` pass one.

The default is a neutral `Broadcastify Stream Alert`, not `Down`: a caller
that forgets should get a vague subject rather than a confidently false one,
which is precisely how the original read.

### Added — a sink can only be fed by one bus

The graph editor would happily draw a second bus into a sink, and nothing
checked. Two buses never mix into a sink, and what happens instead depends on
the sink:

- Queue sinks (mumble, broadcastify, transcription, remote_audio_tx, speaker)
  share ONE bounded deque keyed by sink_id in `_enqueue_sink`. Both buses
  append and the drain thread sends each in turn, so the far end gets 50 ms
  fragments of the two sources **alternating**, at twice real time, until the
  queue backs up and drops.
- `broadcastify_l` / `broadcastify_r` are a per-tick slot, not a queue: the
  second bus overwrites the first within the tick and its audio is silently
  discarded. (The two *sides* are separate sink ids, so the normal
  dual-channel feed is unaffected — that is two buses into two sinks.)
- Radio `*_tx` sinks are the worst. Every SoloBus builds its own `_PttWorker`
  while `_get_radio_plugin` returns the SHARED plugin object, so two buses put
  two PTT threads on one radio with private `_desired`/`_applied` state. When
  the first bus unkeys, the radio drops carrier — and the second worker, which
  only acts on a state CHANGE, never re-keys. The second bus then transmits
  into an unkeyed radio for the rest of its transmission, logging nothing,
  with every meter still moving.

The rule now lives in `routing_rules.py` and is enforced three times: the
editor refuses the drag and names the bus already holding the sink; the
`connect` and `save_all` API paths refuse before writing; and BusManager warns
on load but still builds the graph, because a routing mistake must not stop the
gateway booting. `nul` is exempt — it discards audio and exists to park a bus.

Mixing several sources is a within-bus operation (`mix_audio_streams`, with the
ducking and priorities that go with it). Put the sources on one bus instead.

Tests: `tests/test_routing_sink_conflicts.py`.

### Fixed — routing_connect / routing_disconnect had never worked

Both MCP tools posted `{'from', 'to'}` while `_routing_cmd_connect` reads
`source` / `bus` / `sink`, so every call fell through to the handler's
`specify source+bus or bus+sink` error. They are the only callers of those two
commands — the routing UI saves via `save_all` — so neither the tools nor those
handler branches had ever run.

Their auto-detect was separately wrong: a hardcoded sink-id list that had
already drifted, naming `kv4p_tx` (no longer a sink) and omitting
`transcription`, which was therefore classified `source-bus`. It now reads the
live graph from `/routing/status`. That also handles ids like `sdr2` and
`webmic`, which name **both** a source and a bus — the target is tested first,
since a sink target unambiguously means `bus-sink`. Unknown or illegal edges
are now named rather than guessed at, and post nothing.

Tests: `tests/test_mcp_routing_connect.py`.

### Fixed — which SINK KIND you wired decided whether PTT worked

A source that never asserts the PTT flag could key a link endpoint but never a
plugin radio. `RemoteAudioSource` ends every path with `return raw, False`, and
that was enough for the CM5, because `bus_manager`'s deliver loop keys link
endpoints from **audio level alone** (`LINK_AUTO_PTT_THRESHOLD`), consulting no
flag. A plugin radio like the TH-9800 owns no such path — it is keyed only by
`SoloBus`, from the source's flag — so the identical source on the identical
bus type produced audio, moved every meter, and never once keyed the radio.
Nothing was logged, because no key was ever *requested*.

`SoloBus.tick` Phase 2 now falls back to keying on TX audio level, using the
same 0-100 scale and the same default threshold as link endpoints, so both sink
kinds behave alike. `AUTO_PTT_THRESHOLD` overrides it; `0` restores flag-only
keying.

It belongs in the bus, not the deliver loop: the bus already owns `_PttWorker`
for its radios, and a second keyer on the same radio is the two-owners bug the
one-bus-per-sink rule exists to prevent.

Three guards, each pinned by a test:

- **`_tx_only` only.** A radio that came from a *source* is RX+TX, and keying it
  on the level of audio it just received keys it from its own receiver.
- **`tx_muted` honoured**, so this cannot newly key a muted radio.
- **Flag beats level.** A flag-asserting source still keys when quiet — the
  level trigger is a fallback, never a gate on the existing path.

The `PTT ON via <radio>` log line now names which trigger fired — `(flag)` or
`(level)` — so this is diagnosable from the first commit rather than as a
follow-up.

Link endpoints keyed by a bus switch from deliver-loop VOX to an explicit PTT
command, and their hold becomes `PTT_RELEASE_DELAY` (1.0 s) rather than
`LINK_AUTO_PTT_HOLD` (0.5 s) — a slightly longer tail, consistent with every
other bus-keyed transmission.

Tests: `tests/test_solobus_auto_ptt.py`.

### Fixed — a PTT that never reached the radio no longer reports success

`_ptt_via_software` threw the CAT server's reply away, so a key that never
happened was indistinguishable from one that did: `_set_ptt` marked the radio
keyed, `execute()` returned `{"ok": True}`, and the dashboard, `/status` and MCP
all reported a transmission that did not exist. The server had plenty to say —
`serial not connected` when the FTDI link is down, which RF ingress on 2m does
to this radio — and none of it was read.

The reply is now parsed and the verdict honoured. Replies are echoed
(`CMD{ptt[off]} False`), so the state is the **last** whitespace token; the echo
itself contains `on`/`off` and must not be matched on. A missing, empty,
unparsable or `serial not connected` reply is a failure, as is the radio
reporting the opposite of what was asked (the server's `mic_ptt` mirror and the
radio having diverged).

Two safety properties, both pinned by tests:

- **A failed attempt is retried, not swallowed.** The old `if state_on ==
  self._ptt_active: return` guard made a repeat request a no-op — the same
  stale-mirror trap the CAT server itself has. It now skips only when the
  current state actually *reached* the radio.
- **`_ptt_active` still tracks what was ASKED for**, even on failure, so the
  unkey that follows is always attempted. There is no path where the gateway
  believes it is unkeyed while the radio might still be transmitting.

`get_status()` gains `ptt_confirmed`, `ptt_failures` and `ptt_last_error`, and
failures print `PTT ON FAILED — <reason>`. Relay and AIOC paths report nothing
and are unchanged: silence still counts as applied.

Tests: `tests/test_th9800_ptt_confirm.py`.

### Added — TX-path counters on the TH-9800 (audio dropped before the radio)

`put_audio()` feeds a `deque(maxlen=16)` that **silently discards its oldest
chunk** when the writer thread falls behind, and it bypasses
`BusManager._enqueue_sink`, so `aioc_tx` never appears in `/sinkstats`. A stall
or an overflow on the TX path was completely invisible. On 2026-08-22 a 50/50
mark-space stutter while transmitting could not be attributed to queue
starvation vs USB contention, because there was no number for either.

Queue: `tx_enqueued`, `tx_drops`, `tx_depth_max`, `tx_depth_now`. The drop is
detected **before** the append — a full deque displaces silently, so checking
afterwards always reads "not full". The first overflow logs once and names the
cause; later drops go to the counter instead of spamming the log.

Hardware write: `tx_written`, `tx_write_ms_max`, `tx_write_ms_avg`,
`tx_write_errors`. Timed **even when the write raises** — a write that blocks
and then fails is exactly the USB-contention case worth seeing, and timing only
successes would hide it.

All eight are in the plugin's `get_status()` **and mirrored into `/status` as
`th9800_tx`** — `get_status()` is reachable only via
`execute({'cmd': 'status'})`, which no web route or MCP tool calls, so counters
living there alone would have been unreadable. Instrumentation nothing can read
is decoration.

Reading them:

- `tx_drops` climbing → the bus outruns the writer; audio is discarded before
  it reaches the radio.
- `tx_drops` flat but `tx_write_ms_max` in the tens of ms → the AIOC write is
  stalling. One bus tick is 50 ms, so anything near that is the `arecord` RX
  reader and the TX writer fighting over the same `hw:` device. The RX reader
  is **not** gated during PTT.
- Both quiet during a stutter → the cause is downstream of the gateway.

Instrumentation only: the RX reader is not gated, the queue depth is unchanged,
and `arecord` still uses raw `hw:`. Those are plausible fixes for something not
yet measured, and applying one now would make the next stutter harder to
attribute, not easier.

Tests: `tests/test_th9800_tx_counters.py`.

### Documentation

Every `docs/*.md` page was reviewed against the code for this release.

- **New** [`docs/windows-client.md`](docs/windows-client.md) — the Windows
  operator position had 826 lines of client code and no user-facing page.
- [`docs/fleet-manager.md`](docs/fleet-manager.md) — the architecture diagram
  still showed `tmux send-keys` as *the* execution mechanism; it now describes
  one-shot `claude -p` with the tmux path documented as a fallback.
- [`docs/audio-routing.md`](docs/audio-routing.md) — new sections for the
  one-bus-per-sink rule, the PTT sink-kind asymmetry, and Broadcastify uplink
  health (`connected` is not `flowing`).
- [`docs/plugin-development.md`](docs/plugin-development.md) — PTT keying is now
  part of the documented plugin contract.
- [`docs/web-ui.md`](docs/web-ui.md) — mic ducking.
- [`README.md`](README.md) — the "What's new" list stopped at v4.2; v4.3–v4.5
  were never added.
- [`examples/gateway_config.txt`](examples/gateway_config.txt) — **131 keys were
  missing**, including whole subsystems (KV4P, PACKET, USRP2, D75, SDR_PROC,
  AUTOMATION, GPS, USBIP, ADSB). Every key the code reads — via the defaults
  dict *or* `getattr` — is now present, in 39 sections. Three keys nothing reads
  (`START_TH9800_CAT`, `TH9800_CAT_HEADLESS` — both orphaned when `start.sh` was
  removed — and `SDR2_PRIORITY`, superseded by `SDR_PRIORITY_ORDER`) are
  commented out and marked deprecated.
- [`docs/index.md`](docs/index.md) — `endpoint_logs_design.md` and
  `windows-client-audio-investigation.md` were never listed.

## [4.5.0] -- 2026-08-03

Links you ask for stay up, the browser mic is push-to-talk, and node numbers
have names.

### Added — persistent AllStar links

A link you connect is now restored after a gateway restart, an ASL restart, a
reboot or a three-month absence, and stays gone once you Disconnect. The wanted
set lives in `usrp_desired.json`; `_reconcile_links` compares it against what
`rpt lstats` actually reports, once per AMI poll.

Links used to be one-shot `ilink 3`, which app_rpt never re-establishes — the
reason a link dropped overnight was still down in the morning with
`RECONNECTS 0`. We deliberately do **not** use app_rpt's "permanent" mode
(`12`/`13`) either: despite the name it is weaker, living only in Asterisk's
memory so it does not survive a restart, while re-dialling every ~10 s for ever
with no backoff and no way to tune it. Two retry loops fought, and only one
could be told to slow down. The reconciler now owns all retry timing.

Retries back off 30 s doubling to 30 min, then go **dormant** — once an hour,
indefinitely, still wanted. Dormant is reported loudly but is not abandonment:
a node that returns next month relinks itself. An attempt is judged on a LATER
poll, never on the AMI command's return, and a link sitting in `CONNECTING` is
counted as missing — treating presence in `lstats` as success made a node that
silently refuses us report "ok, 0 fails" for ever. The reconciler also refuses
to run against a link list it did not just read, so an AMI outage does not read
as "every link is down".

### Added — shared node address book

`usrp_nodes.json` maps node numbers to your own names for them, shared by both
AllStar panels: name 45412 once and AS2 shows it too. Sorted most-recently-used
first, so it replaces both per-instance recents dropdowns, whose contents are
migrated in on first load. Every node number on the panel — saved, kept
connected, your links, conference members, reconnect stats and the header — is
a link to that node's AllStarLink stats page.

### Changed — browser MIC is hold-to-talk

The shell's MIC button was a latch: click it, walk away, and the transmitter
stayed keyed. It is now press-and-hold (or hold Space), with the mic stream and
socket lingering 30 s after release so a second over does not re-pay the
getUserMedia + handshake latency and clip its first syllable. An open socket
therefore no longer implies a keyed transmitter.

Release is sent explicitly but is never the only thing that stops TX. Two
watchdogs run on the BUS thread, so neither depends on the browser still being
alive: a 2 s dead-man on the key refresh (covering a lost pointerup, a hidden
tab, a closed lid, dead wifi) and a 120 s time-out timer measured from the
first press, so refreshes cannot extend an over past it.

### Fixed

- The AllStar panel's entire `<script>` block failed to parse. `_PANEL_HTML` is
  a non-raw Python triple-quoted string, so `\'` inside an inline `onclick` was
  consumed by Python and reached the browser as `''`. Every button on both
  pages did nothing, with no server-side trace. Row buttons now use
  `data-act`/`data-node` with one delegated listener, and a test renders both
  panels through the real path and parses the result.
- The panel referenced `var(--t-err)` / `var(--t-warn)` but is standalone and
  does not load `common.css`, so those colours never applied — the
  link-reconnect warning had never once shown one. Theme vars are now declared
  in the page, and a test asserts every var used is declared.
- Web mic gain (`WEB_MIC_VOLUME`, 4×) hard-clipped with `np.clip` into a
  transmitter; now `apply_gain`'s tanh soft-clip.
- Connect reported success whenever Asterisk accepted the command, so a node
  that silently refuses looked identical to one that connected. It now re-reads
  `lstats` after a short settle and distinguishes connected, dialling-no-answer
  and no-link-created.

## [4.4.0] -- 2026-08-02

Monitor either AllStar node directly in the browser, without going through the
routing graph.

### Added — AS1 / AS2 monitor taps in the shell bar

Two toggles beside MP3 / PCM / MIC that play an AllStar node's RX audio
straight into the browser PCM stream.

The tap is filled in the plugin's RX path, not by a second `get_audio()` call —
that pops `_rx_queue` and would have stolen audio from the bus, causing
dropouts on the AllStar bus while monitoring. Filling it in the RX path also
means the tap works whether or not the node is wired to a bus, and it never
touches `/routing`: a listen button should not rewrite the graph.

Selection is exclusive — **PCM main, AS1 or AS2**. A tap replaces that tick's
bus contributions rather than mixing with them, so pressing AS1 gives you AS1
alone instead of AS1 plus every bus with `P` set. Enabling one tap clears the
other, and stopping the PCM player clears any tap (it exists only to feed that
stream). Button state is always re-read from the server after a toggle, so the
display cannot drift from what is actually playing.

The tap queue is bounded at 4 chunks (~200 ms), so a stalled browser cannot
grow it, and turning a tap off clears it so re-enabling never replays stale
audio.

## [4.3.1] -- 2026-08-02

AllStar panel usability: the two nodes are now distinguishable, and the panel
paints from a warm cache instead of waiting on AMI.

### Fixed — the two AllStar instances were indistinguishable

The nav labelled entries by NODE number (`AllStar 683970` / `AllStar 683971`),
which cannot be matched against the routing page's ALLSTAR 1 / ALLSTAR 2. The
`1`/`2` fallback in that expression only fired when the node was `0`, which
never happens on a working node. Instance 1's `PLUGIN_NAME` was also unnumbered
(`AllStar (USRP)`) while instance 2 already said `AllStar 2 (USRP)`.

Nav, panel title and services card now all read `AllStar 1` / `AllStar 2`,
matching `/routing`. The node number moved to the nav tooltip and stays in each
panel title.

`usrp2` carried a full copy of `_http_panel` just to swap two URLs, so a
placeholder added upstream rendered literally on that instance
(`__LABEL__ — node 683971`). Substitution moved to `_render_panel()` on the
parent; the subclass now overrides only `_panel_rewrites()`.

### Fixed — AllStar panel took ~9s to populate

The page made three serial AMI calls on load (`rpt lstats`, `rpt nodes`,
`rpt stats`), each bounded at 3s. A background poller now keeps links and node
stats warm from gateway startup, and the panel paints from `/usrp/status` — a
cheap local read — before the AMI-backed refresh returns.

Cached data is never presented as live: `/usrp/status` reports `links_age` /
`stats_age` and `links_stale` / `stats_stale`, the panel labels stale data
rather than showing it as current, and a cold cache counts as stale so a fresh
gateway never shows an empty list as "nothing connected". Caches update only on
a successful AMI call, so a failed poll ages out rather than blanking.

Three bugs found while building it:

- The poller called `self.get_links()`, which does not exist — the method is
  `link_status()`. Node stats refreshed correctly while links never did, so
  `links_age` climbed forever and the data still waited on a page visit.
- The cache paint ran once on load, so opening the page during the first ~10s
  after a restart showed "not current" and never re-checked. It is now driven
  by the existing 1.5s status poll.
- Only the direct links were cached; the indirect/conference list was computed
  and discarded, so that group still waited on AMI and the panel filled in two
  visible stages. Both are cached now, and one `renderLinks()` serves the
  cached and live paths so they cannot drift apart.

Poll failures are rate-limited: first occurrence, then at most once a minute
with a suppressed count, plus a recovery line. Unbounded, this wrote ~12k lines
a day per node during an outage.

## [4.3.0] -- 2026-08-02

Background music beds with a repeating spoken message and broadcast ducking, a
hot-swappable TTS engine with 85 more voices, a soundboard category picker, 20
playback slots — plus the audio-path fixes found while building them: a stream
deadlock that had cost 15 hours of dead air, fleet-manager auto-fixes that had
never once worked, periodic clicks on the AllStar send path, and resampling
that was ~100x slower than it needed to be.

### Fixed — routing page: `.title-box` never existed

Two `querySelector('.title-box')` call sites on `/routing` were selecting an
element nothing creates. Drawflow builds `.drawflow-node >
.drawflow_content_node`, and the page's node HTML is bare title text followed by
`<div class="box">` — there is no `.title-box` anywhere. Both call sites were
guarded by `if (el)`, so they failed silently rather than erroring.

Consequences, all long-standing:

- The **speaker-mode V/A/R buttons** have never rendered.
- The two `.title-box` CSS rules have never matched anything, so attempts to
  adjust padding above the node label had no effect.

Both injections now target `.drawflow_content_node` and insert before `.box` so
they land on the title line. The dead CSS rules are left in place — porting
their styling across would change the node appearance.

### Changed — routing node heights line up

`min-height` sat only on `.source`/`.sink`, leaving bus height purely
content-driven, so the two kinds never matched after auto-arrange. It now lives
on the shared `.drawflow-node` rule as `--node-h` (64px) with `box-sizing:
border-box`, giving one lever for all three node types.

Bus nodes were trimmed ~5px (proc buttons 14→12px, `.proc-buttons` margin-top
2→0, bus `.level-bar` margin-top 3→2px) to meet the raised floor.

The solo bus delay slider moved from a full-width body row into the title line.
As a body row it added ~14px that no other bus type had, so solo could never
align; and it used `flex: 1`, stretching to the node's 290px width. It is now a
fixed 54px control with a bare numeric readout.

### Fixed — periodic clicks on the AllStar/USRP send path

`UsrpPlugin.put_audio` downsampled 48 kHz → 8 kHz by calling `resample_poly` on
each 50 ms bus chunk independently. `resample_poly` is stateless, so the
anti-alias FIR's edge transients landed at every chunk boundary — 20 clicks a
second, heard as "sparkles" at the far end while the same audio was clean at a
PCM sink (which never resamples).

The RX path already solved this and documents it: `_feed_rx` carries
`RX_RESAMPLE_PAD` samples of context on each side with a held-back look-ahead.
TX now mirrors it via `TX_RESAMPLE_PAD`. Measured against a continuously
resampled reference: peak error **416.00 → 1.72**, rms **20.93 → 0.96**, and the
errors no longer cluster at the chunk seam.

Unkey now also clears the resampler context, not just the audio backlog —
otherwise the next key-up began by emitting the tail of the previous
transmission.

### Fixed — the gateway re-levelled deliberately levelled audio

`_decode_file` peak-normalises anything below −1 dBFS, which is right for quiet
soundboard clips but destroys an offline loudness match: each file is boosted by
its own crest factor. Three beds matched to 0.0 LU came out 2.2 dB apart.

`_decode_file` takes `normalize=True`; only `BGMSource.play()` opts out, so the
caller states the intent rather than the function guessing from filenames.
Measured spread across the beds: **2.16 dB → 0.30 dB**. The soundboard path is
untouched — a quiet clip is still lifted from −2.47 to −1.00 dBFS.

### Added — BGM runtime cap

`BGM_MAX_SECONDS` (default 120, `0` = never) stops a bed automatically so an
unattended loop cannot run for ever. Editable from the Msg dialog and persisted
with the messages; the playing pad's tooltip shows the countdown.

Reaching the cap also silences the announcer — a voice talking over music that
has ended is worse than either on its own. Timed in audio time, matching the
duck envelope, and `play()` resets the clock so switching beds gives a fresh
allowance rather than inheriting the previous bed's.

`0` is treated as a real value throughout rather than a falsy default, or "no
cap" would be impossible to set.

### Added — background music beds with a repeating spoken message

Three looping music beds and a per-bed TTS announcement, mixed together with
broadcast-style ducking.

- **`BGMSource`** and **`AnnouncerSource`** are their own routing nodes (`bgm`,
  `announcer`), each with its own decode buffer. BGM originally shared
  `FilePlaybackSource`, which plays one file at a time — so the music stopped
  the moment anything else played. Separate sources are what let a message run
  over a bed at all.
- **Per-bed messages and voices.** Each bed carries its own text and voice; the
  announcer speaks whichever bed is playing and goes quiet when BGM stops.
  State persists to `~/.config/radio-gateway/announcer.json`. Synthesis is
  cached per bed on `(text, voice, backend)`, so the repeat cycle is free and
  editing one bed does not re-render another. A voice belonging to a different
  engine is dropped rather than allowed to raise (`valid_voice`).
- **Duck envelope in `BGMSource`** — attack `BGM_DUCK_ATTACK` (0.25s), hold
  `BGM_DUCK_HOLD` (0.4s), release `BGM_DUCK_RELEASE` (1.2s), depth
  `BGM_DUCK_DB` (−12 dB, never to zero). Ramped per sample; stepping the gain
  once per chunk is audible as zipper noise on sustained music. Timed in AUDIO
  time rather than wall clock so the hold cannot drift out of step with the
  ramp when the bus stalls.

  The bed ducks itself rather than relying on bus ducking, because only
  `ListenBus` implements ducking at all, and a listen bus gates its Mumble sink
  on a bus-wide VAD flag that steady music does not hold open — routing a bed
  through one made the music vanish between announcements. Ducking in the
  source works on any bus type. The coupling is documented in `_duck_target`.
- Opt-in partial ducking in `audio_bus`: a source exposing `duck_level` is
  attenuated instead of dropped. No existing source has the attribute, so every
  live audio path keeps its exact hard-mute behaviour.
- BGM beds are excluded from the numbered soundboard slots, the same
  reservation that keeps `loop.*` out.

### Fixed — resampling was ~100x slower than it needed to be

`_decode_file` resampled with `resampy`. On a 5-minute 44.1 kHz bed that took
**25.9s**, which is why a BGM button could take half a minute to make a sound —
48 kHz files skipped the block entirely, so only some files were slow.

Now prefers `soxr` (already a dependency), falling back to resampy then linear.
Same file decodes in **1.30s**. Verified equivalent: correlation 1.000000
against resampy on a known tone, max sample difference 0.00088.

The int16 cast is now clipped. Both resamplers can ring past full scale on
transients, and the old unclipped cast wrapped that round to the opposite
polarity — an audible tick rather than a soft clip.

`_decode_file` is shared, so soundboard clips, announcements and TTS decode all
benefit whenever the source is not already 48 kHz.

### Fixed — BGM and Announcer had no meters on the routing page

`/routing/levels` lists sources explicitly and did not include the new nodes, so
they rendered with a permanently dead activity bar while producing audio.

### Fixed — the test loop's Stop button could not stop it

The Loop button was a blind toggle whose lit state lived only in the browser.
Loop state was never published in `/status`, so anything that stopped playback
server-side (the Stop button, a queued announcement, a restart) left the button
lit *and inverted* — the next click sent "toggle" to a server that was not
looping and therefore **started** a loop instead of stopping one. The same gap
left the button illuminated indefinitely after the sample ended.

- `/testloop` takes an explicit `{"action": "start"|"stop"|"toggle"}`; the
  button sends what it means instead of toggling blind.
- `loop_active` is published in `/status` and the button re-syncs from it on
  every poll, so any server-side change is reflected within one tick.
- A start that finds no `loop.*` file no longer leaves the flag asserted.
- `toggleTestLoop` moved to `common.js`; `dash_operate.html` had a second copy
  that shadowed it (the inline script loads after `common.js`).

### Fixed — loop.mp3 occupied a playback slot

The slot scanner globbed the audio directory and excluded only `station_id`, so
the test-loop bed was assigned to slot 1. Pressing Loop and pressing 1 played
the same file, which is why the loop looked like it was playing "the sample in
button 1". `loop.*` is now reserved alongside `station_id*`.

### Fixed — `handle_key` used a substring test for slot ids

`char in '0123456789'` is a substring match, so a two-digit slot id passed only
when its digits happened to be adjacent — `'12'` worked, `'13'` did not. Now an
explicit `isdigit()` plus a membership check against the real slot set.

### Added — configurable playback slots (default 20)

`PLAYBACK_SLOTS` (1-99, default 20) replaces the hardcoded nine. The web grid is
built from `/status` rather than hardcoded HTML, so the count is a config change
rather than an edit, and filename prefixes now accept multiple digits
(`12_siren.mp3` claims slot 12).

Only slots 1-9 are reachable from the **physical keyboard** — a keypress is one
character. Higher slots work from the web UI, `!play <n>` and MCP.

UI: the playback grid is sounds only, with transport (Stop / Loop / New / Cats)
on its own row beneath, and both grids use `auto-fit` columns instead of a fixed
three — twenty pads in three columns is a very tall panel.

### Fixed — every Edge/gTTS voice came out as voice 1

Voice selection has never worked on the Edge or gTTS backends. The web UI
publishes the voice as a string (`_get_tts_voices` returns `'value': str(k)`,
and JSON keeps it a string into `handle_tts`), but both branches resolved it
with `voice if isinstance(voice, int) else <config default>` — so every web
request failed the isinstance test and silently fell back to
`TTS_DEFAULT_VOICE`. Kokoro was unaffected because its branch tests for `str`,
which is why the bug stayed hidden while Kokoro was the default.

`_resolve_voice_index()` now accepts an int or a digit-string, rejects `bool`
(an int subclass), falls back cleanly for an out-of-range or stale value, and
survives a non-numeric `TTS_DEFAULT_VOICE`.

Two related fixes: `!speak <n>` validated against `TTS_VOICES` (gTTS) even when
Edge was active, so indices above the gTTS table were rejected and spoken in
the default voice; and bare `!speak` listed gTTS voices while on Edge.

### Added — hot-swappable TTS engine with a GUI dropdown

`gw._tts_backend` was resolved once in `setup_tts()` at startup, so changing
`TTS_ENGINE` needed a gateway restart.

- `apply_tts_engine()` rebuilds the backend in place. The new engine is
  constructed first and published with `_tts_backend` together under
  `_tts_lock`, so a *failed* switch leaves the previous working engine live
  rather than dropping TTS, and config is only written on success.
- `speak_text()` snapshots the `(backend, engine)` pair under the lock and then
  releases it — reading them separately mid-swap could pair `'kokoro'` with the
  edge module, and holding the lock would make a switch wait for a long
  synthesis to finish.
- `GET/POST /tts/engine` — GET reports each engine, which is active, and
  whether its package actually imports; POST swaps and persists via
  `_save_config`. Verified to survive a restart for all three engines.
- Engine dropdown on `/controls` and `/dashboard/operate`. Unavailable engines
  are shown disabled rather than hidden. The voice list repopulates itself: the
  switch changes what `/status` reports in `tts_voices` and the existing poller
  rebuilds when the value set changes.

### Added — many more TTS voices

Edge exposed 9 of the 47 English voices Microsoft actually serves, and gTTS 9
of its accents. Now 47 and 22 respectively (Kokoro was already complete at 55).
Edge labels carry Microsoft's own `VoicePersonalities` tag where it is useful —
`Ana` is tagged Cartoon/Cute, `Christopher` Authority, `Roger` Lively.

Indices 1-9 keep their positions in both tables: `TTS_DEFAULT_VOICE` is a
number, so renumbering would silently change a user's configured voice.

### Added — soundboard category picker and a clip-length cap

The Refresh button drew uniformly from all 784 sounds, so the eight biggest
categories were 41% of every draw, 78% of refreshes repeated a category, and an
average of 2.2 categories carried over from the previous refresh. The rare, more
interesting ones (`boing`, `fart`, `scream`, `squeak`, `wrong`) turned up in only
13% of refreshes.

- **`SOUNDBOARD_CATEGORIES`** — comma-separated list restricting the draw;
  prefix a name with `-` to exclude it, blank means all. Read at refresh time,
  so saving applies on the next Refresh with no gateway restart. Unknown names
  are ignored with a warning listing the valid ones, and a filter that matches
  nothing falls back to the full pool rather than leaving the soundboard silent.
- **Category picker in the GUI** — a *Cats* button beside Refresh on `/controls`
  and `/dashboard/operate` opens a tick-list of all 31 categories with sound
  counts, a live tally and All/None shortcuts. Built as a native `<dialog>` (Esc
  and focus trapping for free) and shared via `common.js`/`common.css` so
  neither page carries picker markup. Backed by `GET`/`POST
  /soundboard/categories`. Ticking everything stores blank rather than a
  31-name list, so a pool that grows later is picked up automatically.
- **`SOUNDBOARD_MAX_SECONDS`** (default 15, 0 disables) — the pool contains
  full-length music tracks that are useless as effects; id 2474 measured 72.9s
  and id 489 50s, between them a quarter of the slots. `Content-Length` over the
  worst-case MP3 bitrate gives a lower bound on duration, so oversized files are
  rejected without downloading the body; the rest are measured with `ffprobe`
  (5s timeout) and deleted if over. Lengths are memoised in
  `<playback-dir>/.soundboard_meta.json`, deliberately outside `.cache` so the
  Refresh cache wipe doesn't force a re-download just to re-learn a clip was too
  long. Rejected picks are replaced, not skipped.

### Fixed — the same soundboard clip could occupy two slots

19 sound ids are filed under more than one category (id 2891 is under `boing`,
`fart` *and* `funny`) and the download URL is built from the id alone, so the
old fixed slice could hand one clip to two slots under two different filenames.
Picking now de-duplicates by id.

### Fixed — the soundboard Refresh button under-reported

Downloads run on the `Soundboard-prefetch` thread started inside
`check_file_availability()`, so most had not landed when the handler counted
them — a good refresh could report "Refreshed 0 sounds". The response now also
carries `pending`, and both pages say how many are still loading (and which
categories are active). `/dashboard/operate` uses a toast instead of `alert()`.

### Fixed — the Broadcastify stream could deadlock and never reconnect

On 2026-07-30 the feed dropped at 22:08 and stayed dark for 15 hours having
made **zero** reconnect attempts (`_reconnect_count` was still 0 the next
afternoon). The trigger was an ordinary socket drop; the outage was ours.

The chain, confirmed live with py-spy:

1. `_reader` caught the `BrokenPipeError`, set `connected = False` and exited
   — **without killing the ffmpeg encoder**. That process was still alive 40h
   later.
2. `_reader` is ffmpeg's only stdout consumer, so its 64 KiB stdout pipe
   filled, ffmpeg blocked on write, and it therefore stopped reading stdin.
3. The bus sink thread parked forever in `self._encoder.stdin.write()` —
   while holding `_encoder_lock`.
4. `_keepalive_loop` had already passed its `if not self.connected` gate and
   was parked on that same lock, so it could never loop back to re-read the
   flag. Its `send_audio(b'')` call is the **only** reconnect trigger in the
   codebase, and it had become unreachable.

Fixes:

- The encoder's stdin is now `O_NONBLOCK`, and all writes go through
  `_encoder_write()`, which is deadline-bounded (`STREAM_ENCODER_WRITE_TIMEOUT`,
  default 1.0s) and reports a wedged encoder instead of blocking.
- `_reader` reaps the encoder (`_teardown_encoder()`) as part of the same drop
  that kills it, so ffmpeg can never outlive the connection.
- `_keepalive_loop` uses a **bounded** `acquire(timeout=1.0)`, so it can no
  longer be parked indefinitely behind a stuck writer.
- New `Broadcastify-supervisor` thread re-checks stream health every 10s and
  drives recovery on its own. It touches neither the encoder nor
  `_encoder_lock`, so it stays live no matter what the writers are doing —
  recovery no longer depends on a thread that shares the failure mode.
- Reconnect triggering is consolidated in `_trigger_reconnect()` behind a
  dedicated `_reconnect_lock`, with `_shutdown` / `_teardown_intentional`
  flags so shutdown and deliberate `reconnect()` calls don't race it.

Regression tests: `tests/test_stream_encoder_deadlock.py`.

### Fixed — every fleet-manager auto-fix had silently never worked

All four `fix` actions ran a bare `systemctl restart <unit>`. The gateway runs
as `User=user`, and polkit's default for
`org.freedesktop.systemd1.manage-units` is `auth_admin_keep`, so each one
failed `exit 1` with *"Access denied ... requires interactive
authentication"* — a check that happens **before** systemd resolves the unit
name.

- Unit restarts now use `sudo -n systemctl restart <unit>`, with matching
  rules in `/etc/sudoers.d/radio-gateway`.
- `restart-darkice` → **`restart-stream`**, which calls
  `stream_output.reconnect()`. The old action was doubly wrong: there is no
  `darkice.service` on this host, and the `stream_connected` alarm it answered
  reports the gateway's *in-process* Icecast client, which DarkIce cannot
  affect. (`restart-darkice` is kept as a deprecated alias.)
- `_apply_fix` now logs subprocess **stderr** instead of only the exit code,
  sends a second Telegram message with the real outcome, appends an
  `AUTO-FIX FAILED: ...` finding, and leaves the alert unread on failure.
  The pre-fix Telegram now says "Attempting", not "Action".

Regression tests: `tests/test_manager_fix_actions.py`.

## [4.2.0] -- 2026-07-29

Transcribe workers now dial into the gateway like every other fleet machine,
and the dashboard — which had grown status panels stacked behind tabs behind
more tabs — is split into four sub-pages where nothing is hidden. Plus a round
of web-layer cleanup: one `/status` poll instead of two, a nav that reflects
what's actually plugged in, dispatch tables instead of a 100-branch elif
chain, and escaping for the remote-supplied strings that reach `innerHTML`.

### Added — dashboard split into four sub-pages

The single `/dashboard` page had reached the point where most of its state was
invisible: seven services shared one tab strip, System and Status hid behind
another, and the Gateway Link panel split status and controls across two more.
The Dashboard nav item is now a group of four pages:

- **Overview** (`/dashboard`) — system bars and gateway status flags side by
  side, plus a subsystem **annunciator**: every subsystem (Link, Workers,
  Stream, Loop, AllStar, GPS, ADS-B, USB/IP, Telegram, Automation) is a
  status lamp that is always present — lit when running, dark when disabled,
  never hidden — and links to its sub-page.
- **Endpoints** (`/dashboard/endpoints`) — each Gateway Link endpoint is one
  card with its status readouts *and* its PTT/mute/gain controls together.
  Below it, **transcribe workers get the same endpoint-style cards**: engine
  and model tags, ready/loading/unreachable state, done/active counts,
  processing ratio, RAM/temp/fan, and for remote workers the URL, poll age
  and registration heartbeat. Card skeletons (which hold sliders) rebuild
  only on identity changes so a poll can't fight a drag.
- **Services** (`/dashboard/services`) — Broadcastify (with bitrate
  sparkline), Loop Recorder, AllStar, GPS, ADS-B, USB/IP and Telegram as
  visible panels. Disabled services ghost out instead of disappearing.
- **Operate** (`/dashboard/operate`) — Playback grid, Transmit (TTS / CW /
  AI / Fart tabs — input modes, not status), Automation engine.

Shared `web_pages/dash.css` + `dash.js` keep the four pages in lockstep;
`common.js` gained `stItem`/`stVal`/`stRow`/`stYesNo`/`stOnOff` builders so
pages stop hand-assembling the same status-row spans.

### Changed — web layer

- **One `/status` poll, not two.** The shell already polls at 1 s for the
  meter strip; it now broadcasts each payload into the content iframe via
  `postMessage`, and dashboard pages consume the broadcast instead of running
  their own 2 s poll. A page opened outside the shell falls back to fetching
  after 5 s of silence, and offline-detect/auto-reload behaviour carries over.
- **The Radios menu reflects reality.** Nav entries are driven by the same
  `/status` payload (sticky per session, so an endpoint reboot doesn't make
  menu items flicker), and AllStar entries are built from `/usrp/nodes` —
  discovered plugin instances get menu items automatically. Retired hardware
  (KV4P's old slot) no longer occupies a greyed-out entry forever.
- **`web_server.py` route dispatch is now table-driven.** The ~60-branch
  `do_GET` and ~45-branch `do_POST` elif chains became exact-match /
  query-stripped / ordered-prefix tables with one shared dispatcher. Route
  parity was replay-verified against the old chains (105 routes). The inline
  gdrive-publish block moved to `web_routes_system.handle_gdrive_publish_tunnel`.
- **Accessibility**: transmit tabs carry `role=tablist/tab/tabpanel` with
  `aria-selected` maintained; icon-only buttons and gain/volume sliders have
  `aria-label`s; the shell nav dropdowns are keyboard-operable (Tab, Enter /
  Space, Escape, `aria-expanded`).

### Fixed

- A worker that self-registered **before** the transcriber's `_run()` took its
  pool snapshot ended up in the pool twice — once via the snapshot (which also
  started a second status-poller thread for it) and once via the late-
  registrant rescue, which only filtered on `registered=True`. The orphan twin
  was unexpirable because TTL expiry matches engines by identity through the
  registration map, which only held one of the two. The rescue now identity-
  filters against the loaded set, and already-running engines are not started
  twice.
- The TH-D75 memory-channel table interpolated radio-supplied channel names
  into `innerHTML` unescaped — remote content from a fleet device reaching the
  gateway UI. Now escaped, along with `/controls` smart-announce activity
  strings (which can embed upstream error text). The `ic7100` and `kv4p`
  pages were audited and only render locally-computed values.

### Added — transcription workers register themselves

Remote transcribe workers were the only machines in the fleet the gateway had
to be *told* about: link endpoints dial into :9700 and REGISTER, but a worker
sat passive behind a URL pinned in `.transcribe_settings.json`. macmini's DHCP
lease moved three times (`.109` → `.132` → `.143`) and each move silently
emptied the remote half of the pool until someone edited a file — the daily
fleet check spent weeks reporting "macmini SSH refused" while actually probing
an address macmini had left.

Workers started with `--gateway http://<gateway>:8080` now POST
`/transcribe_worker/register` on a heartbeat, and the gateway takes the
worker's address **off the socket** — so the worker never needs to know its own
IP, and the gateway needs no worker address in config.

- `RemoteEngine` gained `name` / `registered`; `start(blocking_first_poll=False)`
  keeps the first `/status` poll off the caller's thread, so registering an
  unreachable worker can't park a web thread (or the pool lock) for the 5 s
  socket timeout.
- The pool is now mutable at runtime under `_pool_lock`, and the executor is
  sized with headroom because it can't be resized after construction.
- TTL expiry (`TRANSCRIBE_WORKER_TTL_SECS`, default 90) drops silent workers.
  Config-pinned URLs are never expired — an operator-pinned worker that is down
  stays visible as `unreachable`.
- Discovered addresses are deliberately **not** persisted to
  `.transcribe_settings.json`; writing them back would recreate the same stale-
  address failure.
- With an empty pool the transcriber now stays up waiting for registrations
  instead of stopping, and drops utterances with a counter rather than crashing
  on `_pick_worker` returning `None`.
- New: `transcription_workers` MCP tool, `registration` block in
  `get_status()` (accept/refresh/reject/expire/drop counters), `self-reg` badge
  on the `/transcribe` Workers row, `TRANSCRIBE_ALLOW_WORKER_REGISTRATION`.

### Fixed — three MCP tools dead since the 2026-05-28 split

`config_read`, `automation_scheme_read` and `automation_scheme_edit` resolved
repo files against their own `__file__`. The mega-refactor moved them from
`gateway_mcp.py` at the root down into `mcp_server/tools/`, so they had been
looking for `gateway_config.txt` and `automation_scheme.txt` two directories
too deep for two months. Each failed with a *"not found"* string rather than an
exception, which is exactly why nobody noticed.

`mcp_server/server.py` now exports `GW_ROOT`, and every tool module resolves
repo files against it. Secret redaction in `config_read` was verified against
the real file once it could actually read it.

### Added — 21 MCP tools (134 -> 155)

Gaps found by diffing the routing command dispatch table, the packet plugin's
`execute()` actions, and the served HTTP routes against the registered tools.

- **Routing (3)** — `bus_set_denoise_mix`, `bus_set_denoise_bypass`,
  `bus_set_delay`. All three were reachable from the routing UI only;
  `set_dfn_bypass` is the CPU knob added in the 2026-07-27 review-fix pass.
- **Packet (7)** — `packet_bbs_connect`, `packet_bbs_disconnect`,
  `packet_bbs_send`, `packet_bbs_buffer`, `packet_aprs_beacon`,
  `packet_force_audio`, `packet_set_endpoint`. `packet_mode('bbs')` could enter
  BBS mode but nothing could then hold a session.
- **Fleet Manager (8)** — new `mcp_server/tools/manager.py`: `manager_status`,
  `manager_reports`, `manager_doc_read`, `manager_doc_write`, `manager_toggle`,
  `manager_config`, `manager_ack`, `manager_run`. The subsystem has had a web
  page since 2026-05-18 and zero MCP coverage. `manager_run` is documented as a
  recursion hazard — it starts a Claude session, so it must not be looped on.
- **Voice relay + USB/IP (3)** — `voice_status`, `voice_send`, `usbip_status`.

### Changed

- `broadcastify_status` was still written in DarkIce terms. There is no DarkIce
  process any more — the audio is encoded in-process — so the tool now reports
  the encoder format, the L/R dual-channel state, throughput and `last_error`
  as named fields instead of dumping a raw JSON blob. The `darkice_*` keys in
  `/status` keep their historical names; the tool relabels them.
- Docs: the "142 MCP tools" figure in `README.md`, `docs/mcp.md` and the v4.0
  changelog entry was never correct — the real count at v4.0.0 was 134. The
  v4.0 entry is corrected to 134 and the current figures read 155. The category
  table in `docs/mcp.md` now covers every registered tool (`mixer_control` and
  `pihole_status` had never been listed).
- `gateway_mcp.py`'s module map listed 4 of the 12 tool modules and described a
  `routing.py` that still owned transcription, link endpoints and the loop
  recorder — all split out on 2026-05-30. Rewritten, with a note that a new
  module is invisible until it is added to `_register_all_tools`.

### Fixed — the installer, and four things a fresh install got wrong

`scripts/install.sh` had not been touched since v4.0.0 while two releases
shipped, so its guidance had drifted and two features were unreachable on a
clean box. Fixing that meant actually running it on a fresh Arch VM for the
first time in a while, which turned up four bugs that were invisible on the
live gateway — every one of them because **.140 works on historical packages
a fresh install never gets**. The installer's output was describing a system
nobody had built from scratch in a month.

- **A first install could not reach Mumble.** `pymumble` pins
  `protobuf==3.12.2`; `onnxruntime` and `faster-whisper` both pull a modern
  protobuf later in the same run, and protobuf 4+ refuses to load pymumble's
  pre-generated `mumble_pb2.py`. Run 1 ended on 7.35.1 with pymumble
  unimportable; a *second* installer run silently fixed it by reinstalling
  pymumble last. There is now a pin-repair step as the final pip action.
  3.12.2 satisfies pymumble, onnxruntime, moonshine and faster-whisper
  together. .140 never saw this — it has been on 3.12.2 for years.
- **Silero VAD did not work at all on a fresh install.** `_SileroVAD` runs
  the bundled ONNX through onnxruntime and needs no torch, but both of its
  model-path lookups went *through* the package, whose `__init__` imports
  torch — which the installer deliberately skips (`--no-deps`, to avoid
  ~2 GB). Now resolved with `find_spec` on the top-level name, which locates
  the package without executing it. Worked on .140 only because of torch
  left over from the Whisper era.
- **Every `whisper/*` model failed to load.** `016defa` swapped the
  installer's pip line from `faster-whisper` to `useful-moonshine-onnx`
  instead of adding to it, but `_VALID_MODELS` kept the whisper keys and
  `/transcribe` still offers them in both dropdowns — where Whisper is the
  starred recommendation. Moonshine is the default engine, not the only one;
  both are installed again.
- **Observability was wired up with no data in it.** `metrics.py` imports
  `prometheus-client`, which `install.sh` never installed, while that same
  installer set up Prometheus, set up Grafana and provisioned the dashboard.
  Invisible because every `import metrics` call site sits inside
  `try/except: pass` — instrumentation just no-opped and `/metrics` 500'd.

Also fixed in passing: `tools/build_rnnoise.sh` could never have run
anywhere. Its `cp .libs/librnnoise.so.*` globs to two paths (libtool leaves a
symlink beside the real file), so `cp` demanded a directory target, and it
needs `wget`, which the installer treats as optional elsewhere. It is now
wired into the installer as an optional step — a `-march=native` librnnoise
runs the denoise hot path at ~0.22 ms/frame against the wheel's ~0.9 ms,
which no fresh install had ever had.

New in the installer: `tools/check_deps_drift.py` diffs `requirements.txt`
against what `install.sh` actually installs and exits non-zero on drift —
`install.sh` does not read `requirements.txt` (several packages need handling
a flat `pip install -r` gets wrong), and those two hand-maintained lists are
how faster-whisper and prometheus-client both went missing. The health check
runs it, claims `import metrics` explicitly, and now also checks stream
sample-rate/bitrate coherence, transcription-engine importability, optimized
librnnoise presence, and the v4.2.0 dashboard sub-page files so a partial
deploy fails loudly instead of 404ing. `examples/gateway_config.txt` gains
`STREAM_MOUNT_WAIT`, a `[transcription]` section (there was none) covering
worker self-registration, and `SUPERVISE_DARKICE`/`SUPERVISE_MUMBLE`.

Verified end to end: a pristine Arch cloud image, one installer run, exit 0 —
then Kokoro TTS → Silero VAD → both ASR engines returning the exact reference
sentence, and `/metrics` rendering 16 series.

## [4.1.0] -- 2026-07-28

Broadcastify goes dual-channel, and a round of measurement-led cleanup across the
audio path. The theme of this release is that several things were quietly wrong
in the *reporting* rather than the audio — a metric fed from a web handler, a
bitrate that was never applied, stream metadata that was never sent — and fixing
the instrumentation is what exposed the rest.

### Added — dual-channel Broadcastify feed

Broadcastify accepts a stereo feed carrying a different receiver on each channel.
`STREAM_DUAL_CHANNEL` swaps the single `Broadcastify` routing node for a
`Broadcastify [L]` / `Broadcastify [R]` pair; route a different bus to each.

- The mono node and the L/R pair are **mutually exclusive by construction**, so an
  invalid routing graph cannot be expressed and there is nothing to validate. A
  third "both" node was considered and rejected — routing one bus to L and R is
  already equivalent, and it was the sole source of the invalid state.
- L and R arrive from different buses, so they are parked in per-tick slots and
  interleaved at the **end of the tick** into a single enqueue. Both channels
  therefore share one bounded queue: with a queue each, a drop on one side would
  offset the channels permanently and the drift would stay invisible until the
  receivers had separated by seconds. A short buffer is zero-padded, never
  truncated, for the same reason.
- Encoder uses `-joint_stereo 0`. Joint stereo codes mid/side to exploit L/R
  similarity that two independent receivers do not have.
- Per-channel meters (`stream_audio_l` / `_r`) on the routing page; a shared meter
  would show identical bars and hide the asymmetry a dual feed exists to show.

### Added — stream diagnostics

- **Dashboard**: last stream error with local timestamp and relative age, retained
  after recovery so an overnight drop is still visible; plus an inline sparkline
  of the last hour of bitrate, read through the gateway's own `/prometheus/` proxy.
- **ffmpeg stderr is captured** rather than sent to `/dev/null`. An encoder exit
  previously logged "Reader thread exited" with no reason. Drained on a dedicated
  thread — an unread pipe fills its ~64 KB buffer and blocks the encoder.

### Fixed — Broadcastify

- **`STREAM_BITRATE` had never taken effect.** At 48 kHz the encoder is MPEG-1
  Layer III, whose lowest Layer III bitrate is 32 kbps, so lame silently clamped
  16 up to 32. The feed ran at double Broadcastify's single-scanner spec. Output is
  now resampled to `STREAM_SAMPLE_RATE` (22050, MPEG-2 Layer III) where 16 kbps
  exists — verified 16.3 kbps, `sample_rate=22050 bit_rate=16000`. 22.05 kHz
  carries 11 kHz of audio against ~3 kHz of narrowband FM voice, so nothing
  audible is lost and upstream bandwidth halves.
- **False "feed has failed" alerts, 4–11 a day, on a healthy stream.**
  `rg_stream_bytes_sent_total` was incremented inside a web status handler with no
  background caller, so it only advanced while somebody had the dashboard open —
  flat, then one 86 MB step. `rate()` read zero in every gap. Now incremented
  where the bytes are written to the socket. Also corrects
  `manager_engine` `stream_throughput_kbps`, which derives from the same counter.
- **Every reconnect wasted its first attempt on `403 Mountpoint in use`** — the
  server had not yet reaped our own previous connection. A drop or a 403 now makes
  the worker wait `STREAM_MOUNT_WAIT` (15 s) instead of 5 s. Recovery went from
  10 s across two attempts to 15 s on one clean attempt.
- **No format metadata was sent.** The feed page showed Sample Rate 0, Bitrate 0,
  Channels 1 — unknown, not misread. `ice-audio-info` (both the `ice-` prefixed and
  bare key dialects) plus `ice-description` are now sent; the page reads
  22050 / 32 / 2.
- Routing UI meters on the new L/R nodes were permanently dead — `/routing/levels`
  keyed only on the old `broadcastify` sink id.

### Fixed — elsewhere

- **Google Drive showed "Not yet connected" indefinitely.** The startup probe ran
  once with no retry, so a single transient timeout stuck for the life of the
  process. Uploads were unaffected throughout — nothing but the status display read
  that flag. Now retries with backoff, 60 s timeout, and re-probes lazily from
  `get_status()` without blocking the request.
- Audio/PTT/CPU review findings — 12 items plus 3 found while fixing. Highlights:
  LoopRecorder filesystem work moved off the tick (rotation worst case 8.35 ms →
  0.047 ms), endpoint DSP vectorised (RX path 0.429 → 0.015 ms), TH-9800 PTT
  serialised with RTS restore on every exit path, per-endpoint jitter prefill made
  configurable.

### Performance — GC pauses

The gateway's SCHED_RR tick had a full collection overrunning its 50 ms budget
every 10 minutes, 100% of the time.

- `gc.freeze()` ran as the tick thread's first act, which only captured what
  existed at that instant. The transcriber loads Silero VAD + Moonshine ONNX on its
  own thread ~2 s later, so the expensive graphs escaped it. The freeze is now
  **deferred to a one-shot 60 s in**, after async startup work has settled.
- **gen-2 ~63 ms → ~4 ms**, measured over 14 hours and 85 collects with zero
  overruns and zero link-audio underruns. gen-1 3.080 → 0.566 ms, gen-0 0.336 →
  0.113 ms.
- The GC callback was appended on every tick-loop entry and never removed, so each
  routing reload left another live copy inflating `rg_gc_pause_ms_count` and
  `rg_gc_pause_overrun_total`. The counter read 8 for 4 real overruns.
- Moving `gc.collect()` off the tick thread was considered and rejected: CPython
  collects with the GIL held, so a collect from any thread stops every thread.

### Removed

- **Legacy SDR rebroadcast** — the `sdr_rebroadcast` toggle (`b` key, `/mixer`
  `flag=rebroadcast`, `SDR_REBROADCAST_PTT_HOLD`, and the BusManager
  `drain_sdr_rebroadcast` queue) is gone. It keyed the transmitter from the main
  loop and wrote its audio to `gw.output_stream`, which has been permanently
  `None` since AIOC TX moved into `TH9800Plugin` (2026-03-30) — so enabling it
  put a **dead carrier** on the air. The supported equivalent is routing: wire
  the receiver to a solo bus carrying the radio's `*_tx` sink, which does PTT and
  TX audio properly through `SoloBus`. See
  [docs/audio-routing.md](docs/audio-routing.md#rebroadcasting-a-receiver-onto-a-radio).
  The `/mixer` endpoint still accepts `flag=rebroadcast` but returns an error
  pointing at the routing page rather than silently doing nothing.

## [4.0.0] -- 2026-06-26

AllStar integration, Kokoro offline TTS, USRP2 dual-node support, IC-7100 squelch fix, and a complete MCP tool overhaul. The plugin platform is now fully generic over discovered plugins — routing UI, bus radio resolution, meters, and `web_routes` dispatch all enumerate `_external_plugins` rather than hardcoded radio names. Any future plugin gets full UI and MCP coverage for free.

### Added — AllStarLink (USRP) bridge

The gateway can now bridge into the AllStar network as a first-class audio source/sink and connect to any node on demand — without running a radio node on the gateway box. A headless ASL3 "bridge node" (no RF hardware) speaks the USRP (DVSwitch) protocol to a new in-gateway plugin; everything else (Mumble, web player, other radios) routes to/from AllStar like any other bus endpoint.

- **`plugins/usrp.py`** — in-gateway USRP/DVSwitch plugin. Full-duplex 8 kHz↔48 kHz bridge (scipy `resample_poly` ×6), paced 20 ms sender with keyup/unkey framing, bounded RX/TX queues, RX + TX level meters. Wire format: 32 B header (`USRP` + 7 big-endian int32) + 160×int16 LE @ 8 kHz.
- **`plugins/usrp2.py`** — second USRP plugin instance for a second ASL3 bridge node. Shares the same codebase with independent config keys (`ENABLE_USRP2`, `USRP2_*`). Both appear as separate bus sources/sinks with independent `/usrp` and `/usrp2` panels.
- **Runtime node control via AMI** — short-lived authenticated sessions to the bridge node's Asterisk Manager Interface issue `rpt cmd <node> ilink …`: connect (transceive/monitor), disconnect one, disconnect all, and `rpt lstats`/`rpt nodes` for status. The target node is chosen at runtime, not baked into config.
- **`/usrp` control panel** — connect to any node, **per-node Disconnect** on your *direct* links, a read-only "in conference (via a hub)" list for nodes reached *through* a hub, most-recently-connected link sorted to the top, and live RX/TX/COS status. Plus a **nav link** (Radios ▸ AllStar) and a dual-lane **"ASL"** RX/TX meter in the top frame.
- **`/usrp` recent-nodes dropdown** — the panel remembers the last 10 connected nodes (persisted to `usrp_recent.json`).
- **AllStar dashboard section** — `/usrp` status (node, bridge AMI, RX/TX, packets, connected nodes) in the dashboard service panel next to USB/IP and Telegram.
- **Dynamic multi-node AllStar dashboard panels** — enumerate both USRP instances dynamically; no hardcoded ASL1/ASL2 labels.
- **Link quality stats** — pps (packets per second) and packet loss % visible per node in the panel. Local and remote stats compared.
- **Solo bus output delay slider** — `/routing` UI gains a latency-compensation slider per solo bus output; manager snapshot pre-collects before delivery.
- **Bridge-node recipe** — [`docs/allstar_bridge.md`](docs/allstar_bridge.md): a headless ASL3 container (`asl3-asterisk`, no DAHDI), `rxchannel = USRP/…`, registered node, AMI user, reboot-persistent. Node-to-node linking is permissionless, so it reaches the whole ASL3 network.
- **Config** — `ENABLE_USRP`, `USRP_REMOTE_HOST/PORT`, `USRP_LISTEN_PORT`, `USRP_NODE`, `USRP_AMI_HOST/PORT/USER/SECRET`; and `ENABLE_USRP2` / `USRP2_*` equivalents.

### Added — Kokoro ONNX offline TTS (new default engine)

- **Kokoro ONNX TTS engine** — offline, high-quality neural TTS is now the default engine (`TTS_ENGINE = kokoro`). 54 voices across 9 languages (US/GB English, Japanese, Mandarin, Spanish, French, Hindi, Italian, Brazilian Portuguese). No internet required at runtime. Voice dropdown in `/controls` and `/dashboard` auto-populates from the active engine's voice list.
- Per-message voice override: `!speak af_bella Hello` (Kokoro string IDs) or `!speak 2 Hello` (gTTS/Edge numeric accents).
- New config key: `KOKORO_DEFAULT_VOICE` (default `af_heart`). Smart Announce voice fields accept Kokoro IDs.
- Model files (~340 MB) gitignored, downloaded by `scripts/install.sh` into `tools/models/kokoro/`.

### Added — MCP tool overhaul (134 tools, up from 95+)

- **AllStar/USRP tools** (`mcp_server/tools/usrp.py`) — `usrp_nodes`, `usrp_status`, `usrp_connect`, `usrp_disconnect`, `usrp_disconnect_all`, `usrp_links`, `usrp_node_stats`. Cover both USRP instances via `node_id` param.
- **Broadcastify tools** — `broadcastify_status`, `broadcastify_control` (start/stop/restart).
- **Smart Announce tools** — `smart_announce_status` (slots, countdowns, activity), `smart_announce_trigger` (fire any slot immediately).
- **Relay/GPIO tools** — `relay_status`, `relay_charger_toggle`.
- **ADS-B tool** — `adsb_status` (dump1090-fa health, aircraft count, message rate, FR24 feed).
- **Bug fixes** — `audio_trace_toggle` and `stream_trace_toggle` called `_auth_headers()` which wasn't imported (NameError on every call); fixed. `stream_trace_read` resolved to `mcp_server/tools/tools/stream_trace.txt` (wrong); now globs `{gateway_root}/tools/stream_trace_*.txt` for the most recent timestamped dump. `loop_recorder_export` and `loop_recorder_download_all` hardcoded `http://127.0.0.1:8080`; replaced with `GW_BASE_URL` + auth headers.

### Changed — plugin platform is now generic over discovered plugins

- **`web_routes()` dispatch is finally wired.** Registration existed since the Phase-2 refactor but `web_server` never consulted `_plugin_web_routes`; `do_GET` **and** `do_POST` now do, so any plugin can serve its own pages/endpoints.
- **Routing UI, level meters, and bus radio resolution enumerate `_external_plugins`** (capability-driven) instead of hardcoded `sdr_plugin`/`th9800_plugin` refs — a discovered plugin with `audio_rx`/`audio_tx` now appears as an RX source and `<id>_tx` sink, gets node meters (`/routing/levels`, `/status`), and is reachable as a bus TX radio. Future in-tree plugins get all of this for free.

### Fixed

- **AllStar TX was dead (`pkts_tx=0`)** — buses are built *before* plugin discovery; a solo/duplex bus whose TX radio is an external plugin resolved to `None` at creation and never attached its radio. `core/lifecycle.py` now calls `bus_manager.reload()` after discovery so external-plugin radios attach.
- **USRP RX audio crackle eliminated** — the upsampler ran `resample_poly` per 20 ms frame, leaving ~7% edge-taper glitches at every boundary (~50 Hz crackle). Now a continuous resampler carries filter context across frames (~8 ms added latency, crackle gone).
- **IC-7100 false squelch underruns** — CIV squelch-closed state gated audio and caused ~1200 false underruns/minute after the CIV connection came up (~12h runtime). Fixed with a 2 s silence timeout before downgrading the primed flag.
- Plugin **discovery aborted** ("`'X' object has no attribute 'name'`") when an external plugin lacked a `.name` attr. Plugins now require it.
- `/usrp` **link list parsed empty** — app_rpt prefixes nodes with a status letter (`T55553`), defeating a `\b(\d+)\b` regex. Now matches digit runs not bordered by digits.
- **No Disconnect buttons** — AMI wraps CLI output as `Output: <line>`, so the `rpt lstats` line-parser saw `Output:` as token 0 and found zero direct links. The `Output:` envelope is now stripped in `_ami_command`.
- **External-plugin TX meter froze** — the bus only decays built-in radios' `tx_audio_level`; the USRP plugin now self-decays its own.

### Added — soundboard

- Real-sample soundboard on `/controls`; `tools/fetch_freesound_farts.py` fetches CC0 clips via the Freesound API (key from env / `gateway_config.txt`, `audio/farts/` gitignored).

### Notes

- One interop limitation: nodes running older/HamVOIP-style app_rpt can drop the link (~10 s) when the app_rpt `newkey` handshake doesn't complete — a remote-node-side issue, not the bridge (verified: the bridge connects and holds to ASL3 nodes/hubs across both monitor and transceive).
- Kokoro model files (~340 MB) are not in git — run `scripts/install.sh` or download manually into `tools/models/kokoro/`.

## [3.8.5] -- 2026-05-25

Follow-up to 3.8.0 — the IC-7100 panel hit the bench and the gaps showed up immediately. This release closes them: TX audio actually leaves the radio, PTT refusals are visible in the GUI, the dashboard meter no longer lies when the squelch closes.

### Fixed — IC-7100 TX path

- **USB audio codec detection by VID:PID** — the PCM2901 in the IC-7100 doesn't put "IC-7100" in its ALSA name, so the endpoint's name-matching `_find_alsa_card()` was returning `None` and TX audio went to the void. Now reads `/proc/asound/cardN/usbid` and matches `08bb:2901`.
- **Auto DATA-mode toggle around gateway-initiated PTT** — the radio's DATA-OFF MOD source is the front-panel mic; DATA-ON MOD is the USB codec. Gateway PTT now flips DATA on before keying and off after release, so the operator's manual mic still works between transmissions.
- **Split-mode aware DATA toggle** — DATA mode is per-VFO/mode, so in split the gateway has to set it on both VFOs before keying. Plugin swaps VFOs, sets DATA on the inactive side, swaps back. Fixed silent carrier on split-mode TX.

### Fixed — Visibility & feedback

- **PTT route surfaces real ACKs** — `gateway_link.send_command_to_and_wait()` with `_cmd_id` correlation; refused PTT (TX interlock blocks HF) now returns `ok:false` to the GUI instead of optimistic `ok:true`. Previously the dashboard claimed PTT was engaged when the endpoint had rejected it.
- **TX interlock state persists across endpoint restart** — `tx_allow_hf` and `vu` saved alongside other settings; surviving the link-endpoint restart cycle.
- **Dashboard outer-frame meter stops freezing at last pre-squelch level** — `LinkAudioSource.audio_level` is only decayed inside `get_audio()` (called by the bus tick). The IC-7100 is wired as a sink-only endpoint, so the bus tick never touches it and the level froze at whatever `push_audio` last computed — which scales with signal strength, hence the "stuck S-meter" impression. New `meter_level()` returns 0 if no `push_audio` in the last 250 ms; `/status` uses it.
- **RX audio gated on squelch state** — the IC-7100's USB codec streams unconditionally (no internal squelch like the kv4p/D75). Plugin's `get_audio()` now gates on `civ.squelch_open` so the bus meters track operator-relevant audio instead of the radio's open-codec noise floor.
- **Faster S-meter on `/ic7100`** — piggybacked `get_smeter()` onto the meter loop's RX cadence (~3 Hz). Was unusably slow before.

### Changed

- **Interlock dashboard dots** — orange when TX is blocked, blue when enabled. Matches the rest of the panel's status-pill vocabulary.

### Notes

- `PTT_ACTIVATION_DELAY`, `PTT_TTS_DELAY`, `PTT_ANNOUNCEMENT_DELAY` bumped to 0.75 s in the gateway config to give the IC-7100 a touch more carrier-stabilize time before the first sample plays. Config tweak only; not a code change.
- Restart the gateway after upgrading (Python modules load at start). The IC-7100 plugin needs redeployment to the endpoint host that runs it.

## [3.7.0] -- 2026-05-18

### Added — Distributed transcription pool

The transcription system is now multi-machine. VAD continues to run locally, but ASR inference can be local, remote, or routed between both per utterance.

- **`transcribe_engine.py`** — shared module: `LocalInferenceEngine` (Moonshine or Whisper via faster-whisper in-process), `RemoteEngine` (HTTP POST to a worker with background `/status` polling), `_pick_worker()` dispatcher with length-based tier routing and least-busy fallback.
- **`tools/transcribe_worker.py`** — standalone HTTP server wrapping `LocalInferenceEngine`. Endpoints: `POST /transcribe` (raw float32 audio in, JSON `{text, proc_time}` out), `POST /model` (runtime model swap with old-model release + `malloc_trim`), `GET /status` (model state, CPU temp, fan RPM, RAM, last switch error). Reads `WHISPER_CPU_THREADS` from env to cap CPU thread count on thermally constrained boxes.
- **Pool modes**: `off`, `local`, `remote`, `pool`. Pool mode adds length-based routing — clips under `TRANSCRIBE_SPLIT_THRESHOLD_SECS` prefer Moonshine engines (no fixed-window cost); longer clips prefer Whisper engines. Soft fallback to the other tier on outage.
- **New config keys**: `TRANSCRIBE_MODE`, `TRANSCRIBE_REMOTE_URLS` (comma-separated), `TRANSCRIBE_SPLIT_THRESHOLD_SECS` (default 10). `TRANSCRIBE_REMOTE_URL` accepted as alias.
- **Out-of-order result handling** — utterances inserted into the log sorted by `start_time` (VAD close time) not arrival order, so pool completions stay chronologically correct.
- **Per-engine telemetry** — `dispatched`, `inflight`, `avg_ratio`, `ram_mb`, `cpu_temp_c`, `fan_rpm`, `last_switch_error` on every worker card.
- **Web UI** at **/transcribe** rebuilt: numbered sections (`01 / Signal`, `02 / Throughput`, `03 / Resources`, `04 / Workers`, …), fixed-width tabular numerics so values never push neighbouring elements, worker cards with stable slots, mode selector + split threshold slider.

### Added — Audio meter unification (RG.vu)

System-wide upgrade of every audio level / VAD meter to hardware-VU physics.

- **`web_pages/common.js`** — `RG.vu` engine: rAF interpolator with asymmetric attack (~50ms) / decay (~500ms) envelope, peak-hold sliver, clip-path based gradient reveal so green→amber→red zones only become visible when the bar actually reaches their tick locations (no more whole-bar colour flipping).
- **Adoption** in dashboard link bars, sdr level + per-channel bars, monitor, d75, packet, kv4p, transcribe, and the outer-frame shell.html strip (AIOC, KV4P, SDR1/2, REMOTE, AN, SP, MON, link endpoints). All polls at 1Hz but render at 60fps via the rAF loop.
- **System bars** (sysBar — CPU/RAM/Swap/Disk) fixed: was flipping the whole bar to yellow/red when crossing 60%/80%; now uses a fixed-width gradient revealed by width, so amber/red zones only appear when the bar fills past their tick positions.

### Added — Gateway docs persistence

- **`scripts/radio-gateway-backup.service`** + `.timer` — 6-hourly rclone push of operational docs (`hourly.md`, `daily.md`, `SYSTEM_MANIFEST.md`) and state files (`manager_state.json`, `manager_reports.jsonl`, `.transcribe_settings.json`) to `gdrive:radio-gateway/manager/`. Secrets (`gateway_config.txt`) deliberately excluded.
- **Manager reports JSONL** retention is open-ended on disk (was un-bounded; the 7-day prune got reverted at user request — reports persist across reboots and the manager UI reads up to the last 100).

### Fixed

- **`install.sh` package-manager detection** ([#3](https://github.com/ukbodypilot/radio-gateway/issues/3)) — was matching the Debian-shipped `pacman` arcade-game package and assuming Arch on a Raspberry Pi OS install. Now reads `/etc/os-release` first; command-existence fallback checks for `/etc/pacman.d` before accepting pacman.
- **`radio-gateway-powersave.service`** — was failing since May 10 because USB devices (GPS dongle, RTL2838) had migrated to a different bus. Rewritten to match devices by `idVendor:idProduct` not hardcoded path; checked into repo + installed by the installer.
- **D75 watchdog silent death** — the BT serial reconnect loop's outer thread had no `try/except`, so a stray exception killed the watchdog and left the plugin in a half-broken state (audio still flowing, serial dead, no recovery attempts, multiple reconnects per day). Wrapped the loop body, added a 60-second heartbeat log, switched the spawn to `python3 -u` so any future failure prints reach the journal immediately.
- **dell-smm-hwmon module** loaded + persisted on the gateway Optiplex so the local LocalInferenceEngine's fan RPM telemetry populates (CPU fan + chassis fan are now visible alongside core temp).
- **Manager reports rendering** — newer reports use a dict for `findings` while older ones used a list; the renderer assumed list and silently crashed on dicts, leaving the page blank. Handles both shapes now.
- **Pool-aware fallback** — `_pick_worker()` filters to ready engines before tier selection. If the long-tier remote is offline, long clips fall back to the local Moonshine engine instead of vanishing into a failed HTTP POST.

## [3.6.0] -- 2026-05-08

### Added — Fleet Manager

A **document-driven autonomous monitoring and maintenance system**. Instead of hard-coded checks and alert rules, the Fleet Manager works by sending plain-English task documents to the `claude-gateway` tmux session on a schedule, then reading back a structured JSON report. The entire monitoring behaviour is plain text editable in a browser — no code changes, no restarts.

- **`manager_engine.py`** — background scheduler thread. Fires hourly tasks at the top of each hour and daily tasks at a configurable time (default 06:00). Embeds a `run_id` in each prompt and polls `manager_reports.jsonl` for a matching response (10-minute timeout). Thread-safe state in `manager_state.json`.
- **`SYSTEM_MANIFEST.md`** — authoritative fleet reference document. Hardware, roles, LAN/Tailscale IPs, service contracts, known failure modes for every node. Read by the agent before each daily run. Written by the agent when a node relocates to a new IP. Gitignored — never committed.
- **`hourly.md`** / **`daily.md`** — plain-English task lists. Hourly covers services, SDR, stream, disk, memory. Daily adds fleet-wide ping sweep, subnet node-discovery when a known IP is unreachable (SSH fingerprint identification + automatic manifest update), Docker stack check on Mac Mini, log error counts, housekeeping. Both fully editable in the browser.
- **Web UI** at **System → Manager**: ON/OFF toggle, daily run time, Run Now buttons, View (rendered markdown) and Edit (in-browser textarea, Ctrl+S saves) for all three documents, persistent scrollable report list with expandable findings.
- **Red alert dot** on the System menu label. Lights on unacknowledged elevated reports; clears when Manager page is opened.
- **Telegram escalation** on `severity: elevated` reports.
- All manager runtime files added to `.gitignore`.

### Changed

- Shell nav System dropdown: Manager added as first item.

## [3.5.0] -- 2026-05-03

Two big things this release: a **persistent transcription log with natural-language search**, and a **bus tick refactor** that pushes every sink off the audio hot path. Plus an installer overhaul, several UI redesigns, and a handful of fixes for bugs that surfaced along the way.

### Added — Transcription log + AI search

- **Persistent transcription log** (`transcription_log.py`). SQLite database with FTS5 full-text search. Every transcript Moonshine produces is stored with its timestamp, source bus, frequency tag, duration, and text. Survives restarts.
- **Natural-language query via Claude CLI.** `POST /transcription/query` takes plain English ("What was said on 446.76 today?", "Any emergency traffic this week?") and returns a plain-English answer. The gateway translates the question to SQL via the local Claude CLI, runs it against the FTS5 index, summarises the matching rows.
- **MCP tools** `transcription_log_query(question)` and `transcription_log_recent(limit=20)` — same surface area, callable from any MCP client (e.g. the Telegram bot).
- **Web UI** for the log: search box, answer box, recent-transcripts list. Lives on the Transcribe page.
- **Alert keywords** (`TRANSCRIPTION_ALERT_KEYWORDS` config + runtime-persisted edit). Comma-separated list of words to watch for. When a transcript matches, the keyword check fires (current path: pluggable callback into the gateway; in this release wired up for log highlighting).
- **Per-transcript forwarding toggles**: `forward_mumble` and `forward_telegram` (runtime-persisted via the Transcribe page). Lets you mirror live transcripts into the Mumble channel as text, or into a Telegram chat, without rewiring routing.

### Added — Bus tick refactor (v3.5-A through E.1)

The audio path off-tick rework. Five planned refactors; the fifth was instrumented and the data showed it wasn't worth doing. Headline numbers: noise gate 12-24 ms/call → 0.011 ms/call. No sink call blocks the bus tick anymore.

- **Per-sink off-tick drain queues.** `BusManager._enqueue_sink` stages a sink call into a bounded deque (`maxlen=8`, drop-oldest); a per-sink daemon thread named `SinkDrain-<id>` drains and dispatches via `_do_sink_send`. Sinks converted: **broadcastify, mumble, automation_recorder, echolink_legacy**. Audit found that transcriber, speaker, link TX, loop_recorder, and remote_audio_tx were already off-tick by design.
- **Per-sink drain stats** — `enqueued / drops / drained / errors / drain_total_ms / drain_max_ms / depth_max / depth_now / drain_avg_ms / idle_s / thread_alive` per sink, surfaced via `BusManager.get_sink_stats()`, `GET /sinkstats`, and the `bus_sink_stats` MCP tool. Closes the diagnostic blind spot the off-tick model created.
- **Per-source `get_audio()` timing** — `audio_bus._timed_get_audio` wraps every call site (ListenBus / SoloBus / DuplexRepeater / SimplexRepeater). Counters surfaced via `BusManager.get_source_stats()`, `GET /sourcestats`, and the `bus_source_stats` MCP tool.
- **`TickContext` (frozen dataclass)** — read-side gateway state snapshotted once per tick. `_deliver_audio` and `_handle_listen_tick` consume it instead of probing `self.gateway` live, so a routing reload or config flip mid-tick can no longer half-apply.
- **Tick-owned level meters** — `BusManager._meters` and `_link_tx_meters` own the canonical values; one post-tick mirror copies them to gw so existing UI consumers keep working without learning new attribute paths.
- **Numba-jit noise gate.** `_apply_noise_gate` inner loop moved into `@numba.njit(cache=True)` (`audio_util._gate_loop`). Bit-identical output verified against synthetic transient signal. JIT warmup runs in a daemon thread at module import (`GateJITWarmup`) so the first audio tick that needs the gate never sees the compile cost. Pure-Python fallback present.
- **Mumble sink-side VAD** — `BusManager._mumble_sink_vad(audio)` envelope-follower for non-listen-bus mumble routings. Squelch hiss off the AIOC mic no longer shows as continuous TX when mumble is wired off a solo bus.

### Added — UI

- **Dashboard tabbed redesign.** Controls and dashboard merged into a unified tabbed layout. Smart button status rows, declutter pass on status blocks, panel reordering. Routing page gain via mouse-wheel.
- **Shell redesign.** Site-wide shell template overhauled. Source name normalisation, TTS pre-key PTT, routing-port wiring polish.
- **Recorder page** — upstream RX frequency now shown next to bus name on each segment.

### Changed

- **Bus tick service** uses `python3 radio_gateway.py` directly. The `start.sh` shim was already removed from the repo; the systemd service template still pointed at it. Cleaned up alongside the v3.5 work.
- **Loop playback** streams `/loop/play` directly from ffmpeg now instead of writing a temp file first — lower disk churn, faster preview start.
- **Per-decode transcriber timing log** (`X.Xs audio → Y.Ys process (Z.ZZx realtime)`) gated under `config.VERBOSE_LOGGING`. Was firing on every decode in production logs.
- **Transcriber inference thread** runs at `nice +10` so it can't preempt BusManager.

### Fixed

- **Loop recorder 820 ms BusManager stall.** Old segment close ran synchronously at the rotation boundary and could block the bus tick for hundreds of ms. Now closed asynchronously in a background thread so the tick doesn't see it.
- **Stream auto-reconnect when radio is quiet.** Reconnect was only tried from `send_audio()`, but when the radio is silent that path doesn't fire — so a broken Icecast connection during quiet periods stayed broken. Reconnect now also fires from the keepalive loop.
- **TX level bars decay in the tick.** Previously only HTTP-poll-driven, so the bars stayed lit when the routing page was closed. Decay now happens per-tick.
- **Broadcastify level meter** updates regardless of bus type. Was gated on `_is_listen` from the v1 era — caused the meter to stay at 0 when broadcastify lived on a non-listen bus, even though audio was flowing.
- **`StreamOutputSource` ffmpeg encoder stdin race.** Two threads write PCM into the encoder's stdin: `send_audio()` and `_keepalive_loop()`. After v3.5-A moved broadcastify off-tick, occasional concurrent writes interleaved bytes mid-sample and the MP3 decoded as static. Fixed by serialising both write sites on `_encoder_lock`.
- **`BusManager.reload()` orphaned drain threads.** `stop()` joined the SinkDrain threads but `start()` didn't recreate them, so the next enqueue appended to a deque nothing was draining. Fixed by clearing `_sink_queues / _sink_events / _sink_threads / _sink_stats` after the join.
- **Bus-id tag on source → solo → sink routings** for the transcribe path — was reporting the bus id where the upstream source-id was the right tag.

### Investigated and explicitly skipped

- **E.2 — convert decode-on-demand sources to push-from-reader-thread.** After E.1 instrumentation ran in production for a few minutes, combined source overhead measured ~20 ms/sec (2 % of one core). The supposedly-slow sources (SDR1/SDR2) cost what they cost because of inline IIR filter processing in their per-source `AudioProcessor`, not because they decode on demand inside `get_audio()`. KV4P, the theoretical worst case, isn't routed in production. Pushing `get_audio()` off the tick would have changed nothing measurable. Decision recorded in `docs/v3.5-refactor.md`.

### Installer

- `scripts/install.sh` overhauled. ALSA loopback reduced to a single card (only the packet plugin uses it now). Step counter cleaned up — sections renumbered to a contiguous 1-15. SoapySDRPlay3 AUR build patched to inject `-DCMAKE_POLICY_VERSION_MINIMUM=3.5` (CMake 4.x rejects pre-3.5 minimums). FlightRadar24 makepkg now passes `--nodeps` (the `dump1090` dep has no pacman provider). Stale sudoers rule for `modprobe snd-aloop` removed (snd-aloop is loaded at boot via `/etc/modules-load.d/`; gateway uses `os.nice` directly). New `scripts/darkice.cfg.example` ships in the repo so install.sh's auto-copy step actually has a template to copy. Telegram-bot service install moved out from inside the gateway-service install block.
- Smoke-tested end-to-end on a clean Arch QEMU VM (`Arch-Linux-x86_64-cloudimg`). Documented in install.sh comments.

## [3.4.0] -- 2026-04-22

Deployability release. First version where a fresh clone on a clean Arch / Debian box can be driven to a working install without hand-holding.

### Added
- **`INSTALL.md`** — full fresh-install walkthrough: prereqs, AUR helper setup, credential acquisition (Mumble / Broadcastify / Telegram / GDrive), pre-flight checklist, expected first-start output, runtime-state map, troubleshooting, manual uninstall, companion-repo pointers (TH9800_CAT, kv4p-ht-python, D75-CAT-Control).
- **`requirements.txt`** covering the full Python dep set so `pip install -r requirements.txt` works alongside (or instead of) `scripts/install.sh`.
- **`scripts/install.sh` post-install health check** — surfaces the usual "why won't it start?" problems immediately: snd-aloop loaded, audio group membership, USB device detection (`/dev/kv4p`, `/dev/relay_*`, `/dev/gps`), config placeholders still in place, runtime-binary availability, Python import smoke test.
- **`scripts/install.sh` AUR-helper fail-fast** — detects `yay`/`paru` up front on Arch; prompts before continuing so users know which optional features will be skipped.
- **Annotated `examples/gateway_config.txt`** — "Fresh install minimum" block at the top lists REQUIRED / RECOMMENDED / HARDWARE fields and points at INSTALL.md for per-credential instructions.
- **Loop playback: source-owned clock + meter**, independent of routing. `LoopPlaybackSource` advances position and updates the meter in its reader thread now, so clicking play without wiring `loop_playback` to a bus still ticks the clock and shows activity. Wiring mid-play taps the ongoing stream. Reader paces itself at real-time via `time.sleep`; queue drops oldest on full instead of stalling ffmpeg.
- **Per-bus Export mode on the recorder page** — new Export button replaces the old "Export:" label. Click-drag selects a time range (populates start/end fields) and the cursor becomes a crosshair. Right-click drag still selects anywhere. Bare click in export mode clears rather than plays.
- **Explicit Play / Stop buttons** for loop playback, separate from the Playback mode toggle. Stop no longer exits mode; Play resumes from the last server position.
- **`tunnel_link_url` + `voice_view` MCP tools** — expose the cloudflared tunnel URL (with derived wss:// link target) and the live `claude-voice` tmux pane.
- **Routing page mouse-wheel zoom** on the drawflow canvas; respects Drawflow's `zoom_min`/`zoom_max`.
- **NUL sink** — drop-only bus destination; lets a bus exist (recording, routing anchor) without forwarding audio anywhere.

### Changed
- **CLAUDE.md no longer mandates `/home/user/Downloads/radio-gateway` as the clone path.** Memory sync snippet now derives the auto-memory path from `$(pwd)` so any clone location works.
- **`.mcp.json` uses repo-relative paths** (`cwd: "."`, `args: ["./gateway_mcp.py"]`). No hand-edit required on a new machine.
- **Audio level bars redesigned** across shell / dashboard / routing pages: 18 px track with inset shadow + 70/95 % zone ticks, 8 px centered fill with glow, asymmetric CSS transition (80 ms rise / 250 ms fall) driven by JS exponential smoothing (instant attack / 0.15 decay) for a VU-meter feel.
- **Dashboard layout** — PWRB and the Net/TCP/temps blocks no longer force row breaks; short items flow into the same auto-fill grid.
- **Routing page level-meter bars** ported the shell/dashboard VU-meter aesthetic in miniature (8 px track / 4 px fill).
- **Routing page: selected flowing connections** recolor to the accent stroke like selected inactive ones while keeping the dashed animation, so selection is visible on active lines.
- **TX / RX mute independence** — `kv4p_plugin` / `th9800_plugin` gain a separate `tx_muted` flag. Muting a radio's TX sink no longer silences its RX source.
- **Lazy MP3 encoder** — WS streaming encoder starts on first subscriber and stops when the last leaves, rather than running flat-out from gateway startup.
- **Richer CPU metrics** in `/sysinfo` — split into `cpu_critical_pct` (us+sy+hi+si, real-time pressure), `cpu_background_pct` (nice), `cpu_iowait_pct`, and `load_per_core`.
- **Denoise inference moved off the bus tick** — per-bus neural inference (RNNoise / DFN3) now runs on its own thread so a slow tick doesn't stall audio.
- **SDR: 2 s libusb grace period** between `killall -9 sdrplay_apiService` and `systemctl start sdrplay.service` so the next start doesn't re-claim still-pending USB handles and SEGV.

### Fixed
- **Broadcastify auto-reconnect latched off** after `_connect()` raised — `_reconnecting` stayed True forever. Now wrapped in `try/finally`; a DNS blip or Icecast refusal no longer kills reconnection indefinitely.
- **Routing page TX sink level leak** — client mirrored source RX level onto `<source>_tx` sink bars, poisoning the smoothed history with RX audio. TH9800 TX on a different bus than TH9800 RX now shows only what's actually flowing to the TX, not what RX is hearing.
- **Transcribe bus-id tag** on source → solo → sink routings now correctly identifies the upstream source.
- **`.gitignore`** covers `tools/*_trace.txt` so runtime diagnostic outputs don't keep reappearing as untracked.
- **`tools/kv4p_raw_capture.py`** output paths are now `__file__`-derived instead of hardcoded to `/home/user/Downloads/...`.

### Removed
- **`recording_playback` MCP tool** — was a "not yet implemented" stub with no route behind it.
- **Client-side RX → TX bar mirror** on the routing page (replaced by the server's explicit TX sink levels).

## [3.3.0] -- 2026-04-19

### Added
- **DeepFilterNet 3 denoise engine** — second neural denoiser alongside RNNoise, selectable per bus.
  - `_DFN3Stream` in `audio_util.py`: stateful streaming ONNX (16 MB) via existing onnxruntime. No new Python deps, no numpy conflict. ~40 dB cut on white noise. Model vendored in-repo at `tools/models/dfn3/denoiser_model.onnx` — no runtime download.
  - Engine abstraction: `DenoiseStream` duck-type, `make_denoise_stream(engine)` factory, shared `_mix_with_dry_delay()` helper. `_RNNoiseStream` conforms to the same interface.
  - Per-bus engine selector: routing-page pill (`RNN` / `DFN`) next to the mix slider, click to swap live. Hidden when denoise is off. Per-bus `dfn_atten_db` input (default 18 dB) to cap neural-gate pumping.
  - **Phase-aligned wet/dry mix** with engine-specific dry-path delay (RNN 960 samples / DFN3 1440 samples). Killed the chorus/reverb smear the naive add produced at any mix < 1.0.
  - HTTP: `set_dfn_engine`, `set_dfn_atten`, `set_dfn_mix` handlers. MCP: `bus_set_denoise_engine`, `bus_set_denoise_atten` tools.
  - ONNX session warmup (80 frames, ~350 ms) runs synchronously at startup — eliminates the cold-start bus-tick spikes that caused "first-few-minutes-of-stutters".
  - ORT `intra_op_num_threads = 2` (optimum per benchmark; 3+ regresses on DFN's sequential GRU graph).
- **Per-stream transcription feed workers** — each bus wired to the transcription sink gets its own worker thread (`TranscribeFeed-<bus_id>`). Two buses' audio no longer serialises through one worker. Combined with the D7 refactor, transcription feed-worker load dropped from 25.6 ms mean / 1185 ms max → **1.9 ms / 9 ms**.
- **Moonshine repetition-suppressed decoder** — custom greedy decoder wraps `MoonshineOnnxModel.generate()` with no-repeat-3-gram logit masking + low-diversity early exit. Eliminates the "Anno, Anno, Anno, Anno, …" loops that upstream's pure argmax produced on ambiguous audio.
- **Multi-radio TX on a single solo bus** — `SoloBus.add_extra_tx_radio()` + fan-out in `_fire_ptt` and Phase 3 audio push. Announce → grunge → ftm_tx + aioc_tx now keys both radios simultaneously. Caveat: slight lead/lag possible if the two radios have very different TX settle times.
- **Dominant-source attribution for transcripts** — when multiple sources feed one bus (e.g. SDR1 + SDR2 on the same listen bus), each utterance is now tagged with the actual upstream tuner's frequency rather than the bus id. Tracks per-frame RMS at mix time, picks the mode across the VAD window.
- **Shared `apply_gain()` with tanh soft-clip** — hoisted to `audio_util.py`. All five routing-path gain sites (listen ducker/duckee, solo TX mix, solo RX boost, per-sink gain) now route through it. Gain > 100% saturates smoothly instead of flat-topping into square-wave harmonics.
- **File playback peak-normalisation on decode** — `FilePlaybackSource` now brings quiet files up to −1 dBFS before the gain slider path. Solves "announcements too quiet" complaint without boosting noise.
- **Telemetry** — `transcription_status` exposes per-stream VAD state, per-queue depth, `proc_mean_ms / max_ms`, `worker_count`. Feed-health readout on the transcribe page surfaces it live.
- **Design pass** — phosphor/instrument-panel aesthetic across all pages:
  - Radial vignette + 3% fractal-noise grain overlay
  - 44 px tall level-meter strip in shell bar with inset channels + 70/95% zone ticks + per-channel glow
  - Identity plate: beacon LED (green/warn/dead), callsign, display-font clock
  - Dashboard 2-column layout ≥1400px
  - `.empty-live` scanning sweep + breathing glyph
  - Routing: widened bus nodes (230 → 290 px) + tightened padding; colour-coded sockets (green=source, cyan=bus, red=sink); `.flowing` animated signal flow on active connections
  - SkyAware (ADS-B) iframe styled to match (grey nav + buttons instead of PiAware blue)
  - Logs: Danger dropdown removed; Restart Gateway + Reboot Host buttons inline
  - Transcribe: fixed-width Audio / Speech meters; status-line 110 px pin to stop jitter

### Fixed
- **Chorus / volume pumping on denoise** — see "Phase-aligned wet/dry mix" above. Measured delays: RNN 960, DFN3 1440.
- **NameError in bus_manager transcription dispatch** — referenced `bus` where only `bus_id` was in scope. Silently caught by try/except, so feed() was never called. Transcription appeared dead.
- **Dual-tuner SDR2 not capturing when wired to a solo bus** — `sync_listen_bus` only counted listen-bus connections, so tuner2 got stopped as "not routed". Now splits into `tuner_needed` (any bus → keeps tuner alive) vs `should_be_on` (listen bus only → add to listen-bus mix).
- **Removed Recording sink stub** — was a v1 leftover that never got a v2.0 implementation (`pass` in the dispatcher, level hardcoded to 0). Loop Recorder's per-bus R button is the actual mechanism. One-time migration strips dangling `bus → recording` connections on load.
- **WCAG AA contrast** — `--t-text-mute` raised from `#4d5a68` (2.7:1) to `#6b7a8a` (4.5:1).
- **Concurrency** — feed-stats lock, non-blocking `_update_lock` in link_endpoint, GIL-safe deque docs.
- **Resource leaks** — ONNX session + per-stream denoise state released in `transcriber.stop()`.

### Removed
- **ASR-path denoise duplicate** — D7 refactor collapsed the two denoise paths into one. Transcription sink inherits whatever the bus already processed. One knob (per-bus D + engine + mix + cap). No more double-denoise footgun; ~200 lines of duplicate code gone.
- **Recording sink node + handlers** — see "Removed Recording sink stub" above.

## [3.2.0] -- 2026-04-19

### Added
- **Moonshine ASR** — replaced Whisper with Moonshine ONNX (`useful-moonshine-onnx`). English-only, CPU-efficient. Real-time on Haswell i5 at base model. `StreamingTranscriber` removed; single utterance-close path.
- **Silero VAD** — replaced dBFS envelope follower with Silero v5 ML speech classifier. Probability threshold (0.0–1.0, default 0.5) with hysteresis (exit = threshold − 0.15). Ignores squelch tails, DTMF, pilot tones, carrier noise. Smoothed probability bar for UI polling (fast-attack 0.5, slow-decay 0.05).
- **RNNoise neural denoise** — per-bus "D" toggle button in routing page with wet/dry mix slider. Shared singleton via pyrnnoise ctypes binding; per-bus stream state. Also available on ASR path via transcribe controls. Soft-clip (tanh) on audio boost path to prevent Silero detection regression.
- **Anti-aliased ASR resampling** — `scipy.signal.resample_poly(audio_48k, 1, 3)` replaces bare `audio_48k[::3]` decimation.
- **Hallucination blocklist** — post-transcription filter drops common no-speech outputs.
- **30-second utterance cap** — hard buffer limit independent of `TRANSCRIBE_MAX_BUFFER`; prevents OOM on stuck-open VAD.
- **Transcript source + frequency** — each entry shows radio name and tuned frequency (e.g. `SDR1 · 446.760 MHz`). TH-9800 reads left VFO from `cat_client._vfo_text['LEFT']`.
- **SDR single-tuner multi-channel mode** — RSPduo one tuner at configurable sample rate (up to 10.66 MHz BW) with up to 2 demodulated channels. Band overview visualisation. Auto-center. 57% CPU reduction vs dual-tuner at equivalent channel count.
- **SDR1/SDR2 as independent routing nodes** — each tuner channel independently routable to any bus.
- **Google Drive integration** — Cloudflare tunnel URL published to Drive as `tunnel_url.json`. Drive file list, storage stats, and publish button on `/gdrive`.
- **Packet auto-discovery** — Gateway Link AIOC endpoint discovered via mDNS. Internal AGWPE proxy eliminates per-endpoint Pat configuration.
- **Gateway Link** — endpoint self-update; internet WebSocket transport with auto-upgrade to LAN TCP; Pi Zero 2W support; jitter buffer; async TX sends.
- **Broadcastify health monitoring** — byte-rate and RTT tracking with alerts.
- **Bus rename** — double-click bus name on routing page for inline editing.
- **Gain slider reset** — double-click any gain slider to reset to 100%.
- **UI redesign** — phosphor/instrument-panel theme across all 20 pages. JetBrains Mono throughout, cyan reserved for live signals, green/amber/red signal vocabulary. See commit history `ui-redesign` series.

### Fixed
- **Routing: selected node background** — overrides Drawflow's bundled `background:red`.
- **Packet AGWPE session cap** — `_AGWPE_MAX_SESSIONS = 10` prevents unbounded sessions.
- **Loop recorder toggle-off** — `stop(bus_id)` called immediately; disabled buses filtered from API.
- **Link endpoint noise gate** — default threshold raised −48 → −40 dB; settings persist.
- **PCM WebSocket stutter** — audio pushed from bus tick thread; duplicate main-loop push removed.
- **Stuck PTT** — level threshold, bus reload cleanup, 60s safety timeout.

### Removed
- **Whisper / faster-whisper / ctranslate2** — fully replaced by Moonshine.
- **Streaming transcription mode** — `StreamingTranscriber` and `mode` config field removed.
- **Legacy D75 plugin** — `d75_plugin.py` deleted; D75 is link-endpoint-only.

## [3.1.0] -- 2026-04-09

### Added
- **SDR single-tuner mode** — RSPduo runs one tuner with multi-channel demodulation
  - Mode selector on `/sdr` page and `sdr_set_mode` MCP tool
  - Configurable sample rate (0.25–10.66 MHz) and center frequency
  - Bandwidth visualization showing channel positions within tunable band
  - Per-channel audio level bars in channel editor
  - Auto-center button calculates optimal center freq and sample rate
  - Max 2 channels with independent PipeWire sinks for per-channel routing
  - SDR CPU reduced 57% (31% → 13%) at 1 MHz sample rate
  - Mode, channels, and device settings persist across restarts
  - Closed-loop controls: every action verifies and reports outcome
  - Full stream trace instrumentation (overflow, underrun, slow drain, timing)
- **SDR1/SDR2 as separate routing nodes** — each tuner channel independently routable
  to any bus (no more internal-only ducking)
- **Bus rename** — double-click bus name on routing page for inline editing
- **Gain slider reset** — double-click any gain slider to reset to 100%
- **Alphabetical bus sort** in routing auto-arrange
- **`audio_util.py`** — shared level metering module (`pcm_level`, `pcm_db`, `pcm_rms`,
  `rms_to_level`, `update_level`), AudioProcessor, and CW generation extracted from
  audio_sources.py; used by all plugins
- **`_resolve_source()`** in web_routes_post.py — unified plugin + link endpoint
  attribute lookup for duck/boost/mute
- **Web UI shared code** — `common.js` expanded with `postJson`, `getJson`,
  `createPoller`, `sendKey`, `openTmux`, formatting helpers; `common.css` expanded
  with status colors, layout grid, level bars
- **Bus display names** shown in loop recorder dashboard and recorder page

### Fixed
- **Loop recorder toggle-off** — `stop(bus_id)` called immediately when loop flag
  toggled off; disabled buses filtered from API
- **Link endpoint noise gate** — default threshold raised -48 → -40 dB (AIOC noise
  floor was passing through); gate settings now persist in endpoint `settings.json`
- **LinkAudioSource TX metering** — `put_audio()` now updates `tx_audio_level` so
  TX nodes show activity on routing page (affects all link endpoints)
- **common.js load order** — fixed controls.html and recordings.html where common.js
  loaded after inline scripts that depend on it
- **Duplicate kv4p_plugin init** and no-op self-assignment in reconnect handler
- **Controls page responsive layout** — fixed-width tiles replaced with flex:1 tiles;
  inline container styles moved to CSS classes

### Removed
- **Legacy D75 plugin** — `d75_plugin.py` (730 lines) deleted; all d75_plugin
  references removed from 11 files (~1,136 lines total). D75 is now link-endpoint-only.
- **Duplicate level metering** — ~55 inline RMS→dB→level→decay patterns replaced
  with `audio_util` calls across 10 files (-282 lines)

## [3.0.0] -- 2026-04-07

### Architecture
- **Listen bus unified into BusManager** — single code path for all bus types
  - Primary listen bus moved from gateway_core main loop into BusManager
  - All buses (listen, solo, duplex, simplex) share one tick loop and delivery path
  - Main loop simplified to SDR rebroadcast TX and WebSocket push
  - Net reduction of ~500 lines from gateway_core.py

### Added
- **Loop Recorder** — per-bus continuous recording with visual waveform review
  - Enable with "R" button per bus in routing UI
  - Segmented MP3 storage (5-min chunks) with configurable retention (1h to 7d)
  - Canvas-based waveform viewer with zoom, pan, click-to-play
  - Right-click drag to select time range for export (MP3 or WAV)
  - Stacked multi-bus view with independent playback per bus
  - Dashboard panel with per-bus stats (segments, disk usage, write rate)
  - Real-time waveform from active segments (no delay for segment close)
  - HTTP Range support for native browser seeking
  - See [docs/loop-recorder.md](docs/loop-recorder.md) for full guide
- **Plugin auto-discovery** — drop a .py file in `plugins/`, add config flag, restart
  - No gateway code changes needed to add a new radio
  - Template at `plugins/example_radio.py` with detailed comments
  - Developer guide at [docs/plugin-development.md](docs/plugin-development.md)

### Fixed
- Status API: darkice_pid, darkice_restarts, stream_restarts were hardcoded
- TH9800: audio_level computed after processing (noise gate now squelches level bar)
- Shell nav bar: fixed-width buttons (no layout shift when streaming)

### Changed
- Shell nav bar: stream timer shown inside button, indicator dots removed
- Default volume sliders at 50% (was 100%)

## [2.0.0] -- 2026-03-31

### Architecture
- Bus-based audio routing replacing monolithic AudioMixer
  - 4 bus types: Listen, Solo, Duplex Repeater, Simplex Repeater
  - Per-bus audio processing, ducking, and stream controls
  - Bus mute, sink mute, source mute with visual feedback
- All radios refactored as plugins: SDRPlugin, TH9800Plugin, D75Plugin, KV4PPlugin
  - Standard `get_audio()`/`put_audio()` interface for bus routing
  - Hardware-specific methods for UI controls
  - Per-plugin processing chains (gate/HPF/LPF/notch/gain)
- All sinks gated by routing connections (no implicit audio flow)
- Visual routing UI with Drawflow node editor (sources | busses | sinks)
  - Live level bars in source/sink nodes
  - Mute buttons and gain sliders in nodes
  - Save/load routing configurations

### Added
- Full duplex Remote Audio (Windows client on ports 9600/9602)
- Direct Icecast streaming (replaced DarkIce/FFmpeg/ALSA loopback pipeline)
- Mumble as routable source and sink (MumbleSource with PTT control)
- Room Monitor as routable source with VAD
- Web Mic in nav bar (accessible from all pages)
- Speaker virtual mode (prevents PipeWire feedback loops)
- 14 new MCP tools for routing and automation
- BusManager: runs routing-configured busses alongside main loop

### Removed
- Console/terminal UI: StatusBar, keyboard handler, ANSI display (~650 lines)
- Old AudioMixer and AIOCRadioSource (~900 lines)
- 13 `_generate_*` web methods (~5400 lines from web_server.py)
- Dead PTT code and old AIOC audio paths
- Diagnostic trace prints
- Backward compatibility aliases (d75_cat, d75_audio_source, kv4p_cat, kv4p_audio_source)

### Changed
- Web pages extracted to static HTML (13 pages in web_pages/)
- Controls page streamlined
- 13 static page routes consolidated to single `_STATIC_PAGES` lookup
- Utility classes extracted to gateway_utils.py (DDNSUpdater, EmailNotifier, CloudflareTunnel)
- TH-9800 AIOC init replaced with TH9800Plugin
- SDR init simplified (~80 lines to ~15 lines via SDRPlugin)
- Main loop 8-tuple replaced with BusOutput consumption
- Blocking audio reader replaces PortAudio callback

## [1.7.0] -- 2026-03-27

### Added
- Gateway Link: duplex audio + command protocol with plugin architecture (`gateway_link.py`)
  - Framed TCP protocol: `[type 1B][length 2B][payload]` -- 5 frame types (AUDIO/COMMAND/STATUS/REGISTER/ACK)
  - `RadioPlugin` base class for hardware abstraction (setup/teardown/get_audio/put_audio/execute/get_status)
  - `AudioPlugin`: generic sound card via PyAudio (any ALSA/PipeWire device)
  - `AIOCPlugin`: finds AIOC device via `/proc/asound/cards` (not PyAudio)
  - `tools/link_endpoint.py`: standalone endpoint script with plugin registry, gain control, status reporter
  - `LinkAudioSource`: mixer integration with level metering, audio boost, duck support
  - Config: `ENABLE_GATEWAY_LINK`, `LINK_PORT`, `LINK_AUDIO_PRIORITY`, `LINK_AUDIO_DUCK`, `LINK_AUDIO_BOOST`, `LINK_AUDIO_DISPLAY_GAIN`
- Multi-endpoint support: N simultaneous connections, dict keyed by endpoint name
  - Dynamic `LinkAudioSource` creation/destruction per endpoint
  - Per-endpoint controls on `/controls` page (PTT button, RX/TX level bars, gain sliders, mute buttons)
  - Per-endpoint settings persisted to `~/.config/radio-gateway/link_endpoints.json`
  - RX/TX gain controls in dB (-10 to +10), persisted per endpoint
  - RX/TX mute (gateway-side, per-endpoint)
  - VAD-gated level bars
- Command language: `ptt`, `rx_gain`, `tx_gain`, `status` + ACK responses
- PTT safety timeout (60s auto-unkey)
- Bidirectional heartbeat (5s interval) with dead peer detection (15s)
- 10s socket timeout on both sides for cable-pull detection
- mDNS auto-discovery: gateway publishes `_radiogateway._tcp`, endpoint discovers via `avahi-browse`
- Zero-config endpoint usage: `python3 link_endpoint.py --name pi-aioc --plugin aioc`
- `docs/gateway_link.md`: comprehensive architecture and protocol documentation
- LINK audio bar (orange) on dashboard

### Fixed
- Client deadlock: `_send` calling `_close` while holding lock
- Reader cleanup: only calls `on_disconnect` if it owns the entry
- `/linkcmd` missing `return` caused config wipes on POST
- Config page `_CONFIG_LAYOUT` must include all sections or Save wipes unlisted ones

## [1.6.0] -- 2026-03-26

### Added
- D75 BT TX audio via SCO (48-byte frame splitting + paced TX thread at 3ms interval)
- D75 memory channel load via FO (ME-to-FO field mapping with lockout field skip)
- Room Monitor: browser page (`/monitor`) + Android APK (`tools/room-monitor-app/`)
  - `WebMonitorSource`: no PTT, priority 5, `/ws_monitor` WebSocket endpoint
  - Browser: getUserMedia with processing disabled, gain 1x-50x, client-side VAD
  - Wake Lock API + silent audio loop to prevent tab suspension
  - Android Kotlin app with foreground service, UNPROCESSED mic, partial wake lock
  - `/monitor-apk` route serves APK download
- SDR click suppressor (>800 sample jump interpolation, per-source + output)
- Broadcast-style additive audio mixing with soft tanh limiter (knee 24000, max 32767)
- Cloudflare tunnel URL displayed in System Status and startup email
- Broadcastify status panel on dashboard (uptime/sent/rate/RTT/health/PID)
- `/controls` page (control groups moved from dashboard)
- Audio level bars in shell frame (always visible across all pages)
- ADS-B dark mode with NEXRAD weather overlay, centered Santa Ana CA, US mil layers
- Telegram status checks bot process regardless of `ENABLE_TELEGRAM` flag
- D75 proxy: battery level, TNC status, beacon type status reporting
- 15s btstart retry loop for D75 BT reconnection
- TX Talkback config (`TX_TALKBACK` in `[ptt]` section, default off)

### Changed
- Web UI restructure: compact 0.8em nav, no page titles, no footer, inline MP3/PCM controls
- Audio bars reordered: RX, TX, KV4P, D75, SDR1, SDR2, SV, AN, SP, MON, LINK
- D75 PTT: fire-and-forget `sendall()` (no audio thread blocking via `_send_cmd`)
- D75 proxy SM poll: 0.5s to 3s with exponential backoff (up to 30s after failures)
- D75 proxy init: deferred FO/SM/PC queries (skip on fresh BT connect)
- KV4P logging gated behind `VERBOSE_LOGGING`
- Email linkifier supports `wss://` and `ws://` URLs
- README rewritten: 2822 to 1073 lines with collapsible detail sections
- Code defaults updated to match production config (ENABLE_ADSB, ENABLE_DDNS, etc.)

### Fixed
- D75 `connected` status showed TCP as radio-connected (now requires `serial_connected`)
- D75 `_recv_line` EOF did not set `_connected=False` (poll thread never reconnected)
- D75 `close()` killed poll thread reconnect loop (added `_disconnect_for_reconnect`)
- D75 reconnect handler: missing `D75CATClient` import in `web_server.py`
- D75 ME-to-FO lockout field shift (ME[14] not present in FO 21-field format)
- D75 ME field[2] dual meaning (offset vs TX freq for cross-band repeater)
- D75 TX audio silent (SCO SEQPACKET requires 48-byte frames, not arbitrary sizes)
- D75 TX stutter (burst delivery replaced by paced TX thread)
- D75 playback JS newline syntax error
- MON bar: float percentage values and stuck level after WebSocket disconnect
- ADS-B map broken by stray `false` in `layers.js` europe.push calls
- Config file damage from `Edit` tool `replace_all` on multi-line values
- `btstart` non-blocking: proxy returns immediately, BT connects in background
- `btstart` button shown during auto-connect (added `_btstart_in_progress` flag)

## [1.5.0] -- 2026-03-25

### Added
- MCP server (`gateway_mcp.py`): 31 stdio tools for AI control of the gateway
  - 20 core tools: gateway_status, sdr_status/tune/restart/stop, cat_status, radio_ptt/tts/cw/ai_announce/set_tx/get_tx, recordings_list/delete, gateway_logs/key, automation_trigger, audio_trace_toggle, telegram_reply, system_info
  - 11 additional tools: radio_frequency, d75_status/command/frequency, kv4p_status/command, mixer_control, recording_playback (stub), config_read, telegram_status, process_control
- `/mixer` HTTP endpoint: dedicated mixer control (7 actions: status/mute/unmute/toggle/volume/duck/boost/flag/processing)
- D75/KV4P per-source audio processing buttons (Gate/HPF/LPF/Notch) with live highlighting
- HEADLESS_MODE in start.sh (skips Mumble GUI launch)

### Changed
- Mixer sources list expanded: global, tx, rx, sdr1, sdr2, d75, kv4p, remote, announce, speaker

## [1.4.0] -- 2026-03-24

### Added
- TH-D75 Bluetooth radio integration (`D75CATClient` in `cat_client.py`)
  - Remote BT proxy (`scripts/remote_bt_proxy.py`) on ports 9750 (CAT) / 9751 (audio)
  - FO command support (21-field format, LA3QMA/Hamlib spec)
  - Channel load via `d75GoChannel` with band switching
- Telegram bot (`tools/telegram_bot.py`): phone control via text and voice
  - Voice notes: ffmpeg-to-PCM at real-time rate via ANNIN port 9601
  - Text messages injected into Claude tmux session for MCP processing
- Smart Announcements rewritten: single `claude -p` backend (replaced 5 old backends)
  - `smart_announce.py`: 300 lines (down from 1300), no external dependencies
- D75 starts muted by default (prevents SDR ducking from idle noise)

### Changed
- SDR_SIGNAL_THRESHOLD raised from -70 to -45 dBFS (D75 noise at -65 was permanently ducking SDRs)

### Fixed
- ANNIN level bar stuck at last value after voice note (reset to 0 when queue drains)
- D75 btstart blocking caused protocol desync (made non-blocking with background thread)
- D75 `_do_btstart` skipped `serial.connect()` step
- D75 poll thread self-join crash in `close()` (thread identity check added)
- D75 tone/shift/offset wrong FO indices (4 layered bugs: 11-field vs 21-field, wrong positions, gateway timeout crash)

## [1.3.0] -- 2026-03-23

### Added
- SDR post-duck audio handling improvements
- Re-duck inhibit timer (REDUCK_INHIBIT_TIME = 2.0s)

### Fixed
- SDR post-duck stutter: removed aioc_ducks_sdrs gate, added re-duck inhibit + fade-in reset
- MCP sdr_tune wrong payload keys

## [1.2.0] -- 2026-03-21

### Added
- ADS-B aircraft tracking (dump1090-fa + lighttpd + FlightRadar24 feed)
- Gateway reverse proxy for ADS-B (`/adsb/*`)
- TH-9800 auto serial connect on startup

### Fixed
- TH-9800 PTT blind toggle state inversion (switched to explicit `!ptt on`/`!ptt off`)

## [1.1.0] -- 2026-03-19

### Added
- KV4P HT radio support (`KV4PAudioSource`, CP2102 USB-serial, Opus codec)

### Fixed
- KV4P TX 20% audio dropout
- KV4P CTCSS off-by-one (DRA818 uses 38 tones, not TH-9800's 39-tone list)

## [1.0.0] -- 2026-03-13

### Fixed
- DISPLAY_TEXT VFO misattribution (vfo_byte from packet, not stale `_channel_vfo`)
- RTS change corrupts display text
