# SoapySDRPlay3 in USB bulk mode

The driver between the SDRplay API and `rtl_airband`: [SoapySDRPlay3](https://github.com/pothosware/SoapySDRPlay3)
at a fixed commit, built with its own `STREAMING_USB_MODE_BULK` option and three small patches. Arch only.

**Why bulk mode.** In the default (isochronous) mode an RSPduo here lost a few samples now and then. After most losses
the stream fell behind by about 83 or 160 ppm, and when it was about one second late the samples of two moments came out mixed
for minutes: choppy audio, every 3 to 6 hours. Measured 2026-12-27 with a test program directly on the SDRplay API:

| Mode | Run | Lost samples | Bursts of mixed audio |
|---|---|---|---|
| isochronous | about 3 h | 4 times | 1 |
| bulk | 4 h | none | none |

That is one run of each, on one RSPduo and one computer. Which part loses the samples (USB, radio or SDRplay's service) is
not known.

| Patch | What it does |
|---|---|
| `soapysdrplay3-agc-timings.patch` | Sets the AGC attack and decay times. The API's defaults are 0, which lets the gain hunt. |
| `soapysdrplay3-cbmon.patch` | Logs lost or misplaced samples (`cbmon` lines). Changes nothing. |
| `soapysdrplay3-resync.patch` | Restarts the stream before it is a second late (`resync` lines). A safety net: with bulk mode it should never act. |

**Use**

    tools/soapysdrplay3/build.sh            # build + install, then restart sdrplay.service and rtl_airband
    tools/soapysdrplay3/build.sh --check    # is a bulk-mode driver installed?
    journalctl -t rtl_airband | grep -E 'cbmon.*jump [+-]|resync' | grep -v 'jump -143165576'    # should stay empty

A `jump -1431655765` (or `...766`) line about every 12 minutes is normal at 2 MS/s: the API's sample counter starting over,
which it does at 2^32 / 3. No samples are lost. The last-minute and last-hour summaries count these too.

A system update can replace it with the plain driver. To prevent that, add `IgnorePkg = soapysdrplay3-git` to
`/etc/pacman.conf`; after a new SoapySDR version, build again.

**Go back** to the plain driver: `yay -S soapysdrplay3-git`, then restart the same two.
