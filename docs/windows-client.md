# Windows client

A desktop program for an operator position: hear any of the gateway's radios on
a Windows PC and talk through one of them, with an optional program feed mixed
in (audio from another program, ducked under your voice) and voice effects.

## Install

Run `RadioGatewayClient.exe`, then enter the gateway's address in Settings.
Windows asks once whether the program may accept connections: allow it, because
the gateway connects *to* the PC for the audio you hear.

On the gateway:

| Key | Value |
|-----|-------|
| `REMOTE_AUDIO_ROLE` | `server` |
| `REMOTE_AUDIO_HOST` | the PC's address. It may go stale: the gateway follows the address the client connects from |
| `REMOTE_AUDIO_PORT` | `9600` |
| `WEB_LAN_NO_LOGIN` | `true`, or the client can't show the radios (audio works either way) |

The exe needs the Edge WebView2 runtime, which Windows 11 has. Without it the
window opens as an Edge app window instead.

## Use

- **Hear** on a radio plays it on your speaker. **Talk** makes it the radio your
  voice goes to. Only one of each; press again for none. The gateway rebuilds
  its buses for this, which interrupts all its audio for a moment.
- Hold the large key, the space bar, or a key you choose in Settings that works
  from any window. "On air" in red appears only when the gateway reports the
  radio keyed; "Talking" means your voice reaches the gateway and no further.
- **Microphone** Off keeps your voice from being sent, whichever talk key is
  pressed. The program feed is not affected. Windows still shows the microphone
  in use: the device stays open so that On works at once.
- The **program feed** transmits for as long as it is on and a radio is chosen,
  without the talk key. The client asks first.
- **Voice effect** has a mix: 0% is your plain voice, 100% the effect alone.
- Recording writes two WAV files: what you heard and what you sent.
- Closing the window leaves the client in the tray. Change that in Settings.

### What ends a transmission

Letting go, leaving the window (not for the any-window key), changing a radio or
the microphone, turning the microphone off, disconnecting, closing the window,
the time limit in Settings (3 minutes unless changed), and a window that stops
responding for 1.2 s. The gateway adds its own: talk that isn't confirmed for
1.5 s, and 3 minutes.

## Meters

The same method as the [Pi panel](../tools/pi_panel/rgpanel.py): new levels 20 times a
second, drawn 30 times, up at once and down with a 250 ms time constant. A radio's
bar is red and shows the transmit level while it is keyed. In the tray the client
asks the gateway once a second.

## Sound devices

Only the WASAPI entries are listed, so each device appears once with its full
name. "Windows default" uses the device that is the default when it is opened.
A device that stops or is unplugged is reopened by itself; plugging one back in
pauses the other two for a moment, because PortAudio reads the device list only
when it starts. Each device works without the others: the microphone doesn't
need a program feed.

## How it connects

```
   PC                                           Gateway
   mic + program feed ── connects to ─────────▶ 9602
   speaker            ◀───────── connects to ── 9600 on the PC
   window             ── polls / posts ───────▶ web port, /routing/client and /routing/cmd
```

Audio frames are `[4-byte big-endian length][48 kHz mono s16le PCM]`. A payload
under 256 bytes is not audio: two zero bytes are a keepalive, and `RGC1`
followed by JSON (`{"talk": true}`) carries the talk key, repeated twice a
second while it is down. The gateway keys a radio for the client's voice only
while those arrive; a client that never sends one is handled by level, as
before. "Hear" and "Talk" are two buses of their own, `pc_hear` and `pc_talk`,
unless the radio already has a bus the client can join
([`pc_client.py`](../pc_client.py)).

## Updates

The client asks the gateway for its version at start and once an hour
(`GET /api/winclient/version`, then `/files`). A new version is downloaded,
checked against its hash, compiled, and swapped in as a whole folder, at the
next start only. If a version fails to show its window twice, the client goes
back to the one inside the exe and skips the failed one.

The bundle is made from the checkout by
[`bundle.py`](../windows_client/bundle.py), so **merging a change to
`windows_client/rgclient/`, `web_pages/rig.css` or `web_pages/fonts/` is
deploying it**. Updates are not signed. `launcher.py` and the libraries are
fixed in the exe: changing those needs a new build.

## Files on the PC

`%LOCALAPPDATA%\RadioGatewayClient`: `settings.json`, `client.log`, `client\`
(the code in use), `web\` (the window's browser data). The settings of the
client before version 2 are read from `app\` the first time.

## Build and develop

```
powershell -ExecutionPolicy Bypass -File windows_client\build.ps1
```

On any system, `python3 windows_client/launcher.py --browser` runs the client
from the checkout and prints the address of its page.

| File in `windows_client/rgclient/` | |
|---|---|
| `app.py`, `win.py` | window, tray, single copy, any-window key |
| `core.py` | state for the page, and its commands |
| `server.py`, `ui/` | the page, on 127.0.0.1 with a random token |
| `devices.py` | one thread that owns PortAudio |
| `audio.py`, `fx.py`, `talk.py` | mixer, player, recorder, effects, talk key |
| `link.py`, `gateway.py` | audio connections, gateway status |
| `update.py`, `config.py` | self-update, settings |

Tests: `tests/test_windows_client_audio.py`, `test_windows_client_app.py` and
`test_pc_client_gateway.py`. They use fake sound devices, so a change to
`devices.py`, `win.py` or `app.py` still needs a try on Windows.
