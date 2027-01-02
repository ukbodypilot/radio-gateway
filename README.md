# Radio Gateway

A full-stack Linux radio gateway that bridges analog and digital two-way radios to the internet: Mumble VoIP, Broadcastify streaming, Winlink email over packet radio, APRS tracking, email alerting, AI-powered announcements, distributed AI transcription, and scheduled fleet health checks — all driven from a single Python process with a 20+ page web UI. Bus-based audio routing with a visual drag-and-drop editor, plugin-based radio support that scales across multiple machines via the link endpoint protocol, per-stream diagnostic tracing, and 175 MCP tools for AI control.

**Radios:** TH-9800 (AIOC USBIP), TH-D75 (Bluetooth RFCOMM + SCO), KV4P (USB serial), FTM-150 (remote AIOC endpoint), IC-7100 (CI-V remote endpoint), RSPduo dual SDR receiver.

## Screenshots

| Dashboard | Radio desk | Routing editor |
|:-:|:-:|:-:|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Radio desk](docs/screenshots/desk.png) | ![Routing editor](docs/screenshots/routing.png) |

| TH-9800 | KV4P | SDR |
|:-:|:-:|:-:|
| ![TH-9800](docs/screenshots/th9800.png) | ![KV4P](docs/screenshots/kv4p.png) | ![SDR](docs/screenshots/sdr.png) |

| Loop recorder | Endpoints | Denoise |
|:-:|:-:|:-:|
| ![Loop recorder](docs/screenshots/recorder.png) | ![Endpoints](docs/screenshots/endpoints.png) | ![Denoise](docs/screenshots/denoise.png) |

| Operate | TX Log |
|:-:|:-:|
| ![Operate](docs/screenshots/operate.png) | ![TX Log](docs/screenshots/txlog.png) |

Taken from a running gateway on 2026-12-21. Private details are masked with gray boxes.

## What it does

**Radio hardware** — TH-9800 (AIOC USB + CAT control), TH-D75 over Bluetooth, KV4P HT (SA818/DRA818), RSPduo SDR (single-tuner multi-channel *or* dual-tuner master/slave), plus any AIOC/CI-V-equipped radio as a remote endpoint via [Gateway Link](docs/gateway_link.md).

**Audio routing** — the [Radio desk](docs/audio-routing.md#radio-desk) at `/desk` sets what each radio does (listen, record, transcribe, stream) and what goes on air, with undo and saved scenes. Behind it is a bus-based mixer with a visual drag-and-drop editor at `/routing`. Four bus types (Listen / Solo / Duplex / Simplex Repeater), per-bus processing chain (HPF / LPF / **neural denoise** with DPDFNet 8 kHz / AGC / compressor), per-bus PCM + MP3 streaming; a bus needs no sink — one without shows as monitor/record only. Independent TX/RX muting per radio.

**Transcription** — distributed pool. NVIDIA Parakeet TDT 0.6B (int8 ONNX, CPU) by default, Moonshine v2 as the lighter option. Local engine or [remote workers](docs/transcription-pool.md) on other Linux boxes. Silero v5 VAD. Per-utterance frequency tagging and Mumble cross-posting and keyword email alerts.

**Loop recorder** — per-bus continuous recording (1h – 7d retention), canvas waveform with click-to-play and drag-select export. Server-owned playback so it survives browser close.

**Packet radio + Winlink** — Direwolf TNC on an FTM-150 link endpoint, automatic audio/data mode switching. APRS decode + Leaflet map. Winlink email via [Pat](https://getpat.io). BBS terminal.

**AllStarLink** — bridge into the AllStar network without running a radio node on the gateway. An in-gateway USRP (DVSwitch) plugin talks to a headless ASL3 bridge node; a `/usrp` panel connects to any node on demand (per-node disconnect, conference view), and AllStar audio routes to/from any bus like another radio. See [docs/allstar_bridge.md](docs/allstar_bridge.md).

**Streaming** — Broadcastify / Icecast via internal ffmpeg pipe (no DarkIce, no ALSA loopback). Auto-reconnect. Cloudflare quick-tunnel for free public HTTPS with URL discovery via Google Drive.

**Control surfaces** — 20+ page web UI, 175 MCP tools, Mumble chat commands (`!speak`, `!cw`), web mic + Android room monitor.

**Fleet Manager** — document-driven autonomous monitoring. Plain-English tasks in `hourly.md` / `daily.md` are handed to a one-shot Claude run on a schedule; structured reports come back, with an email alert on `elevated` or `warning` severity. Auto-discovers nodes that change DHCP IP. See [docs/fleet-manager.md](docs/fleet-manager.md).

**Telemetry, AI, automation** — Smart Announcements (Claude CLI → Kokoro/Edge TTS → broadcast on schedule), scheduled automation tasks, live transcription, dashboard CPU breakdown (real-time critical / background nice / iowait / per-core load avg).

**Smaller features** — Kokoro ONNX offline TTS (28 English voices, default) + Edge TTS + gTTS; voice dropdown auto-populated per engine; soundboard with 10 announcement slots; EchoLink via named pipes; optional embedded Mumble server (1 or 2 instances); GPS receiver; ARD repeater directory with proximity search and SDR auto-tune; ADS-B aircraft tracking; DDNS; Gmail notifications.

## What's new

See [CHANGELOG.md](CHANGELOG.md) for the detailed release history. Highlights:

- **v9.1.0** (2026-12-28) — Hold-to-talk on every radio page with a 2.5 s dead-man release, and test tone buttons on every radio that can transmit. The SDR recovers by itself from a crash or an unplugged receiver, and an RSPduo gets a driver mode that ended the choppy audio in testing. Speech falls back to Kokoro when Edge is slow or fails. Security hardening throughout, message text stays out of the log, and the gateway stops in about 4 s.
- **v9.0.0** (2026-12-21) — Radio desk (`/desk`): pick what each radio does and what goes on air, and the busses are made for you, with undo and scenes. A routing change restarts only the busses it touches. TX mute now really stops link radios transmitting. Level meters update five times a second. The UV-32 pages are removed.
- **v8.5.0** (2026-12-17) — IC-7100 hold-to-talk with a dead-man release: the endpoint unkeys by itself 2 s after the page stops answering.
- **v8.4.0** (2026-12-16) — Transmit safety: an endpoint radio unkeys when its link drops, failed unkeys are retried, and manual PTT and busses no longer cut each other off. New Windows client, KV4P firmware 2.x support, a touchscreen panel for a Raspberry Pi, and a gateway restart takes about 20 s instead of 46.
- **v8.3.0** (2026-12-03) — Remote MCP server for claude.ai connectors, extra web logins, optional no-login access from the home network, and short tunnel links in emails.
- **v8.2.0** (2026-11-26) — Offload workers: run DP8 denoise per bus and Kokoro TTS on another box (self-registering, a late reply plays dry, never local), a new Audio → Denoise page to control every bus's denoise in one place, and an Offload Workers panel on the Endpoints page.
- **v8.1.0** (2026-11-26) — One house style (`rig.css`) shared with tesla-tools, lan-inventory and Family Locator, plus an optional Apps menu (`APP_LINKS`) that opens your other apps inside the gateway; `/family/` proxy for Family Locator.
- **v8.0.0** (2026-11-21) — New "rig front panel" web UI: amber seven-segment readouts, colour that means RX/TX/attention, a one-row header with collapsible meters, a live-first dashboard, LCD-style radio pages with a big PTT key, and plain labels throughout. Fixes a powered-off TH-D75 showing as connected and flashing red.
- **v6.1.0** (2026-11-18) — Speaker ID: voice fingerprints on every transcribed over, callsign and introduction evidence, a `/speakers` curation page with conflict cards that suggest splits, and a nightly re-cluster; the TX Log gains a callsign column and channel filter, and several buses can feed transcription. AllStar AS1/AS2 buttons now play their processed bus (gain + denoise) instead of the quiet raw feed, and the routing gain slider works on plugins.
- **v6.0.0** (2026-11-14) — Routing page redesign: auto-arrange groups related buses into labelled, colour-coded blocks with no crossing wires, hover lights up a whole path, unused nodes fold away. The `nul` sink is retired — a bus with no sink simply shows where its audio goes (web / rec / meter only); old configs migrate on load.
- **v5.8.0** (2026-11-14) — No more SDR dropouts: the RSPduo's sample clock is off by a different amount every start (up to ±160 ppm), which drained rtl_airband's audio stream into a 43 ms gap every few minutes. A patched rtl_airband (`tools/rtl_airband/`, built by the installer) now rate-matches each stream, inaudibly; 30 min with a busy channel: 0 drops. rtl_airband's counters are in Prometheus (`rg_airband_*`) and its log in the journal.
- **v5.7.0** (2026-11-13) — New per-bus compressor (`C`) after the AGC: evens out loud and quiet syllables within an over at the same loudness (in-over range 21.9 → 17.6 dB on SDR1), and the clip guard, now after it, went from 68 trims to none. Makeup gain only while speech is present, so gaps stay silent. Routing nodes 240 px wide.
- **v5.6.2** (2026-11-13) — SDR dropouts fixed: rtl_airband continuous output now on by default, ending the 43 ms holes mid-over (17 per 2 min → 0-1); dual-mode tuners now honour the Continuous checkbox.
- **v5.6.1** (2026-11-13) — Fart tab renamed Sample Player ("Sample" tab, "▶ Play" button); pitch-spread slider removed, every sample plays as recorded.
- **v5.6.0** (2026-11-13) — New per-bus AGC (`A`, replaces the bus noise gate): levels quiet and loud stations after denoise, holds between overs, never clips — on SDR2 the spread of over levels went from ~10 dB to ~4 dB. DPDFNet 8 kHz is now the only denoise engine (RNNoise, DeepFilterNet 3 and their libraries removed). Unused features removed: bus delay, bus `V` button, notch filter everywhere. Routing page nodes all one size; SDR channel squelch labelled; long transmissions transcribed whole, cut at a pause.
- **v5.5.0** (2026-11-12) — Transcription runs on NVIDIA Parakeet (CPU, int8): far more of each over is transcribed, long transmissions included; Moonshine v2 is the lighter option and Moonshine v1 / Whisper are gone. New DP8 denoise engine (DPDFNet 8 kHz), the only one that keeps FM radio voice instead of gating it out with the noise. Net Player for prerecorded net intros and network streams.
- **v5.4.0** (2026-11-09) — Web UI overhaul: history charts on most pages (Overview trends and activity timeline, endpoint link and ping history, Fleet Manager run history, TX Log bars and heat map, GPS sky plot, SDR channel activity), deep links, hover menus, phone layout, peak-hold meters. Filters no longer run ~13x slower on a squelched SDR; concurrent bus reloads are serialised. The web login blocks repeated wrong passwords and logs each new client.
- **v5.3.2** (2026-11-09) — SDR restarts itself daily at `SDR_DAILY_RESTART_TIME` (default 04:00, waits for the tuners to go quiet). CPU by process, thread, helper and host on `/metrics` and a CPU row in Grafana. An offline remote-audio client is logged once per outage, not every retry.
- **v5.3.1** (2026-11-06) — SDR1 / SDR2 taps play the tuner's bus after its processing, so G / H / L / N / D are audible on them. Denoise (D) on two buses no longer gives occasional drops: each bus has its own denoise session and 100 ms to finish each chunk.
- **v5.3** (2026-11-06) — SDR1 / SDR2 monitor taps beside AS1 / AS2: listen to either tuner on its own from any page. AS1, AS2, SDR1 and SDR2 are one exclusive set. The SDR page offers only 2.0 MS/s, because the other rates gave choppy audio (1 MS/s, 500 kS/s) or none (single-tuner zero-IF).
- **v5.2** (2026-11-05) — the SDR's LPF/HPF actually filter now. rtl_airband only applied them to its MP3 encoder, never to the audio the gateway reads, so the gateway runs its own Butterworth HPF/LPF on each tuner. Single-tuner mode gets per-channel filters. Ch BW narrows again: it had been written as 12 GHz. New Windows desktop client with a packaged exe. Remote audio copes with senders that suppress silence, and AIOC PTT recovers after USB re-enumeration. **SDR audio sounds different at the default settings** (less hiss).
- **v5.1** (2026-10-23) — security fixes from the 2026-10-22 code review. The web UI has a login by default (**`user` / `user`**) and refuses cross-site requests. The tunnel won't serve anything without a password. Link endpoints authenticate with their own keys, with nothing to set up, and endpoint updates are signed. `/config` hides every secret-looking key, not just six. `SDR_PRIORITY_ORDER` takes effect at last.
- **v5.0** (2026-10-23) — a full code review and its fixes: saving the config form no longer deletes the `[kv4p.*]` sections and keys the form doesn't show; every manual PTT path (TH-9800, D75, KV4P, IC-7100) has a transmit time-out (`PTT_TIMEOUT_SECONDS`, default 180 s); `self-signed` / `letsencrypt` HTTPS modes actually load; loop recording at 48 kbps (`LOOP_RECORD_KBPS`, ~0.5 GiB/day per bus instead of 1.3). Refactor: one config schema (`config_schema.py`), one WebSocket codec (`gateway_link.py`), hardware libraries checked at startup so the whole test suite runs off the box, CI on every push, swallowed exceptions logged. The Telegram bot is gone; alerts are emailed.
- **v4.6** (2026-08-27) — evidence-based health: a Broadcastify reconnect isn't "successful" until bytes reach the wire, and reconnect workers are serialised so they stop killing each other's connections; a sink can now only be fed by one bus; plugin radios key on audio level as well as the PTT flag, closing a gap where the same source keyed a link endpoint but never the TH-9800; the config form stopped shipping secrets to the browser; manager checks run as one-shot `claude -p` (68M → ~86k tokens per run); Windows client gained live device switching and self-update; DDNS only updates on IP change and alarms on hostname expiry.
- **v4.5** (2026-08-03) — persistent AllStar links with a backoff/dormant reconciler (`ilink 3` is one-shot; app_rpt never re-establishes it); shared node address book (`usrp_nodes.json`); browser mic is now hold-to-talk with a dead-man release and a 120 s time-out timer.
- **v4.4** (2026-08-02) — AS1 / AS2 monitor taps in the shell bar: listen to either AllStar instance from any page.
- **v4.3** (2026-08-02) — background music beds with per-bed spoken announcements over a broadcast duck envelope; hot-swappable TTS engine with a GUI dropdown and 85 more voices; soundboard category picker with a 15 s clip cap; playback slots configurable (default 20); resampling made ~100× faster; Broadcastify encoder-pipe deadlock that made reconnect unreachable; all four fleet-manager auto-fix actions, which had silently never worked (polkit denial reported as success).
- **v4.2** (2026-07-29) — transcribe workers self-register with the gateway (no worker address in config; DHCP-proof); dashboard split into four sub-pages (Overview with subsystem annunciator / Endpoints with worker cards / Services / Operate); Radios nav driven by live plugin state; single shared `/status` poll; table-driven route dispatch; 156 MCP tools.
- **v4.1** (2026-07-28) — dual-channel Broadcastify feed (a different receiver on each of L/R); measurement-led audio-path cleanup — metrics fed from the wrong place, a stream bitrate that was never applied, and stream metadata that was never sent.
- **v4.0** (2026-06-26) — AllStarLink integration (USRP bridge + USRP2 dual-node, `/usrp` panel, link quality stats, AMI node control); Kokoro ONNX offline TTS (54 voices, 9 languages, new default engine); IC-7100 squelch underrun fix; MCP tool overhaul (134 tools, 13 new — AllStar, broadcastify, smart announce, relay, ADS-B); plugin platform made fully generic over discovered plugins.
- **v3.7** (2026-05-18) — distributed transcription pool, audio meter unification (RG.vu), Fleet Manager docs, 6-hourly gdrive backup of operational docs, install.sh package-manager detection fix (#3).
- **v3.6** (2026-05-08) — Fleet Manager: document-driven autonomous monitoring with scheduled Claude-driven checks, manifest-based fleet topology, Telegram escalation.
- **v3.5** (2026-05-03) — persistent transcription log with FTS5 + plain-English search; tabbed dashboard; bus tick refactor with per-sink drain threads.
- **v3.3** (2026-04-19) — DeepFilterNet 3 denoise, phase-aligned wet/dry, per-stream transcription workers.
- **v3.2** (2026-04-19) — Moonshine ASR + Silero VAD + RNNoise.
- **v3.0** (2026-04-08) — Unified audio engine + Loop Recorder + plugin auto-discovery.
- **v2.0** (2026-04-01) — Bus-based routing + visual UI + plugin architecture.

## Quick start

> Full walkthrough in **[INSTALL.md](INSTALL.md)** — prereqs, credential setup, per-feature checklists, troubleshooting. Summary below covers the happy path.

```bash
git clone https://github.com/ukbodypilot/radio-gateway.git
cd radio-gateway
bash scripts/install.sh
```

The installer walks 16 numbered phases (system packages, ALSA loopback, Python packages, KV4P driver, UDEV rules, audio + realtime groups, optional legacy DarkIce / SDR / ADS-B / Mumble server, config, systemd unit, Prometheus + Grafana). Ends with a health check that flags anything off, including email alerts that aren't configured.

After it finishes:

1. **Log out and back in** (or `newgrp audio`) so group memberships take effect.
2. Edit `gateway_config.txt` — at minimum `[mumble] MUMBLE_SERVER / MUMBLE_PORT / MUMBLE_USERNAME / MUMBLE_PASSWORD`. The example config opens with a Fresh-Install-Minimum block.
3. Start: `sudo systemctl enable --now radio-gateway && sudo journalctl -u radio-gateway -n 100 --no-pager`. A missing hardware library (hidapi, pyaudio, pymumble) stops the service at startup with the command to install it; a config value that can't be read prints `WARNING: gateway_config.txt:<line>:` and keeps its default.
4. Open `http://<host>:8080/dashboard`.

**Updating:** `git pull`, then `sudo systemctl restart radio-gateway`. Read the release's *Upgrading* notes in [CHANGELOG.md](CHANGELOG.md) first; 5.0.0 has steps for removing the Telegram services.

## Documentation

Start at **[docs/index.md](docs/index.md)** — pages grouped by audience (install / operate / extend / understand decisions).

A few that are likely the most useful:

- [docs/web-ui.md](docs/web-ui.md) — the shell + the four dashboard sub-pages (Overview / Endpoints / Services / Operate)
- [docs/transcription-pool.md](docs/transcription-pool.md) — distributed ASR architecture + deploying a remote worker
- [docs/fleet-manager.md](docs/fleet-manager.md) — document-driven monitoring with worked English-task examples
- [docs/gateway_link.md](docs/gateway_link.md) — link endpoint protocol for remote radios
- [docs/allstar_bridge.md](docs/allstar_bridge.md) — AllStarLink bridge node + in-gateway USRP plugin + `/usrp` panel
- [docs/plugin-development.md](docs/plugin-development.md) — writing a new radio plugin
- [docs/config-reference.md](docs/config-reference.md) — every `gateway_config.txt` key, grouped by feature

## Repository layout

```
radio-gateway/
├── radio_gateway.py            entry point
├── gateway_core.py             RadioGateway class, main loop
├── gateway_setup.py            phased initialization helpers
├── core/                       lifecycle, monitor loop, transmit loop, PTT, Mumble I/O, endpoint log store
├── hw_deps.py                  hardware-library check at startup (hidapi, pyaudio, pymumble) + pymumble SSL shims
├── gateway_mcp.py              MCP server entry point (175 tools, stdio); tools in mcp_server/tools/
├── web_server.py               HTTP/WS server + config UI
├── config_schema.py            every setting: default, type, and its place on the config form
├── config_format.py            gateway_config.txt value read/write rules (quoting, inline comments)
├── log_util.py                 log_exc(): rate-limited logging for caught-and-ignored exceptions
├── web_routes_*.py             per-domain handlers (get / stream / transcribe / radio / audio / text / system / manager / automation / loop / packet)
├── audio_bus.py, bus_manager.py        bus mixer (the BusManager tick thread does all audio work)
├── radio_desk.py, routing_rules.py     Radio desk planner; the rules every routing change is checked against
├── web/                        request handler, reverse proxy for other apps, routing + desk commands, certificates
├── sources/                    audio source/sink classes, one module per family (audio_sources.py re-exports them)
├── transcriber.py, transcribe_engine.py    ASR + pool dispatcher
├── manager_engine.py           Fleet Manager scheduler
├── email_notifier.py, alerts.py         email alerts; optional Prometheus-threshold alert engine
├── plugins/                    radio plugins (th9800, sdr, packet, usrp, usrp2), auto-discovered
├── gateway_link.py             link endpoint protocol, client, WebSocket codec (ships to endpoints)
├── link_server.py              link server, endpoint keys, PTT time-out timer (gateway only)
├── kv4p_endpoints.py           helpers for the KV4P link endpoints (gateway_setup.py spawns one per [kv4p.<name>] section)
├── loop_recorder.py            per-bus continuous recording
├── packet_tnc.py, packet/      Direwolf TNC, APRS, Winlink (Pat), BBS
├── smart_announce.py, radio_automation.py
├── web_pages/                  HTML pages + common.css/.js (shell) + dash.css/.js (dashboard family)
├── docs/                       feature docs grouped by audience (see docs/index.md)
├── scripts/                    install.sh, venv.sh (optional pinned virtualenv), systemd unit templates
├── tools/                      link_endpoint.py + *_link_plugin.py (deployed to endpoint hosts), transcribe_worker.py, remote_bt_proxy.py, freeze_lock.py
│   └── pi_panel/               touchscreen status and listening panel for a Raspberry Pi (own README)
├── tests/                      standalone test scripts; run_all.py runs them all with hardware stubs
├── .github/workflows/ci.yml    ruff + every test on each push
└── examples/gateway_config.txt the canonical config template (read this once)
```

## License

MIT.

## Contributing

Issues and PRs welcome. See [docs/plugin-development.md](docs/plugin-development.md) for the plugin contract — adding a new radio is the most common contribution shape.

Before sending a change, run what CI runs. Neither needs radio hardware: missing hardware libraries are stubbed by `tests/_hwstubs.py`.

```bash
pip install numpy "mcp<2" edge-tts gtts soundfile ruff    # what CI installs (plus ffmpeg and lame)
ruff check .                                     # syntax errors, undefined names, unused imports
python3 tests/run_all.py                         # every tests/test_*.py, each in its own process
python3 tests/run_all.py ptt config              # only tests whose name contains these words
```

Each test is a plain script that prints PASS/FAIL lines and exits non-zero on failure, so `python3 tests/test_x.py` runs one on its own. Adding a config key, an MCP tool or a WebSocket path has a test watching it; see the relevant doc.
