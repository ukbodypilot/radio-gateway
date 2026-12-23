# Touchscreen panel for a Raspberry Pi

A small native (Tk) status and listening panel for the gateway, made for a 480x320 touchscreen on a
Pi 4B with 1 GB of RAM. It used about 40 MB there. No browser, and no changes to the gateway.

![The panel](screenshot.png)

The levels in the picture are examples.

- Level meters for TH-9800, D75, Pi4b (the AIOC on the panel's own Pi), IC-7100, SDR1, SDR2 and both AllStar nodes, drawn
  like the web page's level strip: receive on top (green, yellow, red), transmit below in red, and a
  mark that holds the last peak. With link and TX lamps.
- The dot beside each name is the radio's power: green = on, grey = off, red = transmitting. A green
  ring means the radio is connected but its power cannot be known. An AIOC (TH-9800, Pi4b) only
  carries audio and PTT, so those are green for 15 minutes after the radio last gave audio or CAT
  data, and a ring after that.
- The title bar shows the Pi itself on one line: temperature (yellow from 70 C, red from 80), CPU
  load, free memory, Wi-Fi signal bars (or LAN) and traffic in and out. If the traffic figures get
  too wide, only the download is shown.
- **MP3** and **PCM** play the gateway's two web audio feeds on the Pi. **AS1 / AS2 / SDR1 / SDR2**
  are the web UI's monitor taps. A tap is gateway-wide: browser PCM listeners hear it too.
- Volume for the default audio output (headphone jack, Bluetooth speaker, ...). Hold **−** to mute,
  **+** for 100%. Holding a brightness button jumps to the dimmest (still readable) or full.
- Brightness buttons that darken the whole panel (a lit red TX lamp stays full),
  for displays whose backlight cannot be controlled. It does not dim the desktop or the backlight.
- **_** minimises to the taskbar and keeps playing; **X** closes.

It has no PTT, transmit or mute control. The only thing it changes on the gateway is the monitor tap.

## Requirements

- Raspberry Pi OS with the desktop (tested on Debian 13 "trixie", labwc).
- The gateway's web port reachable without a login from the Pi: `WEB_LAN_NO_LOGIN = true`, or no web
  password. The panel does not send credentials.
- The channel list is written for my station. Edit `CHANNELS` and `BUTTONS` in `rgpanel.py` for yours.

## Install

On the Pi:

```bash
git clone https://github.com/ukbodypilot/radio-gateway.git
radio-gateway/tools/pi_panel/install.sh http://<gateway-host>:8080
```

The panel then starts at login. Its log is `/tmp/rgpanel.log`.

## As a display endpoint

```bash
radio-gateway/tools/pi_panel/install.sh http://<gateway-host>:8080 desk-panel
```

Adding a name makes the Pi join the gateway over the link, like the radio endpoints:

- it is listed under **Displays** on the dashboard's Endpoints page, with what it is playing, its
  audio output, temperature, CPU, memory and disk, and buttons to restart the endpoint or reboot
- it updates itself from the gateway; the panel notices new code and reloads, resuming what it was
  playing
- it has no audio or PTT as far as the gateway is concerned: no routing nodes, meters or mutes

The gateway needs to be running a version with display support (restart it after updating) before
the Pi connects. An older gateway would take it for a radio.

## The screen it was built on

Full setup notes, an installer and a touch calibration script are in
[mhs35-trixie](https://github.com/ukbodypilot/mhs35-trixie). In short:

An "MHS35" 3.5 inch SPI display works with the kernel's own driver; the vendor's `LCD-show` script
is not needed. In `/boot/firmware/config.txt`:

```
dtparam=spi=on
dtoverlay=piscreen,drm,speed=64000000,rotate=0
```

84000000 was also clean on my panel, but that is well past conservative. The driver reports a
0.007 Hz refresh rate, which left idle windows not redrawing; `~/.config/kanshi/config` fixes it:

```
profile {
	output SPI-1 enable mode --custom 480x320@30Hz position 0,0 transform normal
}
```

Touch needs a `LIBINPUT_CALIBRATION_MATRIX` udev rule fitted to your own panel.
