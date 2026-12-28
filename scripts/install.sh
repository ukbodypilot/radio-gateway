#!/bin/bash
# ============================================================
# Radio Gateway — Installation Script
# Supports: Raspberry Pi, Debian/Ubuntu, Arch Linux
# ============================================================

set -e

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
GATEWAY_DIR="$( cd "$SCRIPT_DIR/.." && pwd )"

echo "============================================================"
echo "Radio Gateway - Installation"
echo "============================================================"
echo "Gateway directory: $GATEWAY_DIR"
echo

# ── Detect platform ──────────────────────────────────────────
ARCH=$(uname -m)
IS_PI=false
if [ -f /proc/device-tree/model ] && grep -qi "raspberry" /proc/device-tree/model 2>/dev/null; then
    IS_PI=true
fi

echo "Platform: $ARCH"
if $IS_PI; then
    echo "Detected: Raspberry Pi"
else
    echo "Detected: Standard Linux PC"
fi

# ── Detect distro / package manager ─────────────────────────
# /etc/os-release is the reliable signal. Falling back on "command -v
# pacman" was wrong because Debian ships an unrelated "pacman" arcade-
# game package — if that's installed the older check thought we were
# on Arch and tried `pacman -Sy` on a system with no Arch repos
# (see issue #3).
DISTRO="unknown"
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    case "$ID $ID_LIKE" in
        *debian*|*ubuntu*|*raspbian*) DISTRO="debian" ;;
        *arch*|*manjaro*|*endeavouros*) DISTRO="arch" ;;
    esac
fi
# Fallback by command if /etc/os-release was inconclusive. apt-get is
# tried first because Debian-with-pacman-arcade-game is the trap above.
if [ "$DISTRO" = "unknown" ]; then
    if command -v apt-get &>/dev/null; then
        DISTRO="debian"
    elif command -v pacman &>/dev/null && [ -d /etc/pacman.d ]; then
        DISTRO="arch"
    else
        echo "ERROR: No supported package manager found (need apt-get or pacman)"
        exit 1
    fi
fi
echo "Package manager: $DISTRO"

# ── Detect AUR helper (Arch only) ───────────────────────────
# Several optional components (cloudflared, darkice, SDRplay drivers,
# rtl_airband) live in the AUR. Without a helper the installer will skip
# them mid-run, which is confusing. Warn up front so the user can bail
# out and install one before proceeding.
AUR_HELPER=""
if [ "$DISTRO" = "arch" ]; then
    # AUR helpers refuse to run as root; check under the target user.
    AUR_USER=${SUDO_USER:-$USER}
    for helper in yay paru; do
        if sudo -u "$AUR_USER" bash -c "command -v $helper" &>/dev/null; then
            AUR_HELPER="$helper"
            break
        fi
    done
    if [ -n "$AUR_HELPER" ]; then
        echo "AUR helper: $AUR_HELPER"
    else
        echo
        echo "⚠ No AUR helper found (yay/paru). The following optional features"
        echo "  will be SKIPPED because their packages live in the AUR:"
        echo "    - cloudflared     (Cloudflare tunnel for HTTPS access)"
        echo "    - darkice         (legacy Broadcastify encoder — NOT used by default;"
        echo "                       the gateway streams to Icecast in-process via ffmpeg)"
        echo "    - SDRplay drivers (required only if using RSPduo SDR)"
        echo "    - rtl_airband     (required only for SDR channels)"
        echo
        echo "  To install them, exit now, install an AUR helper, and re-run."
        echo "  Install yay:  sudo pacman -S --needed base-devel git && \\"
        echo "                git clone https://aur.archlinux.org/yay.git /tmp/yay && \\"
        echo "                (cd /tmp/yay && makepkg -si)"
        echo
        read -rp "  Continue without an AUR helper? [y/N] " _yn
        case "$_yn" in
            [yY]*) echo "  Proceeding — AUR packages will be skipped." ;;
            *)     echo "  Exiting. Install an AUR helper and re-run this script."; exit 0 ;;
        esac
    fi
fi
echo

# ── 1. System packages ───────────────────────────────────────
echo "[ 1/16 ] Installing system packages..."
if [ "$DISTRO" = "arch" ]; then
    sudo pacman -Sy --noconfirm --needed \
        python \
        python-pip \
        python-pyaudio \
        portaudio \
        hidapi \
        libsndfile \
        ffmpeg \
        opus \
        alsa-utils \
        git \
        avahi \
        nss-mdns
else
    sudo apt-get update -qq
    sudo apt-get install -y \
        python3 \
        python3-pip \
        python3-pyaudio \
        portaudio19-dev \
        libhidapi-libusb0 \
        libhidapi-dev \
        libsndfile1 \
        ffmpeg \
        libopus0 \
        libopus-dev \
        git \
        alsa-utils \
        avahi-daemon \
        avahi-utils
fi

echo "  ✓ System packages installed"

# cloudflared — Cloudflare tunnel for free public HTTPS access (optional)
echo "  Installing cloudflared..."
if command -v cloudflared &>/dev/null; then
    echo "  ✓ cloudflared already installed"
elif [ "$DISTRO" = "arch" ]; then
    # Try AUR helper first, fall back to manual binary
    if command -v yay &>/dev/null; then
        yay -S --noconfirm cloudflared-bin 2>/dev/null \
            && echo "  ✓ cloudflared installed (AUR)" \
            || echo "  ⚠ cloudflared install failed — Cloudflare tunnel will not work"
    elif command -v paru &>/dev/null; then
        paru -S --noconfirm cloudflared-bin 2>/dev/null \
            && echo "  ✓ cloudflared installed (AUR)" \
            || echo "  ⚠ cloudflared install failed — Cloudflare tunnel will not work"
    else
        echo "  ⚠ No AUR helper found — install cloudflared manually:"
        echo "    yay -S cloudflared-bin"
    fi
else
    # Debian/Ubuntu/RPi — official Cloudflare repo
    set +e
    if curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null 2>&1 \
        && echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/cloudflared.list >/dev/null 2>&1 \
        && sudo apt-get update -qq 2>/dev/null \
        && sudo apt-get install -y cloudflared 2>/dev/null; then
        echo "  ✓ cloudflared installed (Cloudflare repo)"
    else
        echo "  ⚠ cloudflared install failed — Cloudflare tunnel will not work"
        echo "    See: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
    fi
    set -e
fi
echo

# ── 2. ALSA loopback module ──────────────────────────────────
echo "[ 2/16 ] Setting up ALSA loopback (for SDR input)..."

# Write modprobe options first:
#   enable=1   → enable a single loopback card (used by packet radio + DarkIce)
#   index=4    → pin it to hw:4 on every machine
echo "options snd-aloop enable=1 index=4" | sudo tee /etc/modprobe.d/snd-aloop.conf > /dev/null
echo "  ✓ /etc/modprobe.d/snd-aloop.conf → enable=1 index=4"

# Show what parameters this kernel's snd-aloop actually supports
echo "  Supported module parameters:"
modinfo snd-aloop 2>/dev/null | grep "^parm:" | sed 's/^/    /' || echo "    (modinfo not available)"

# Stop audio services that may hold the module open
sudo systemctl stop pulseaudio.service pulseaudio.socket \
    pipewire.service pipewire.socket wireplumber.service 2>/dev/null || true

# Unload — try modprobe -r then rmmod -f as fallback
UNLOADED=false
if lsmod | grep -q snd_aloop; then
    if sudo modprobe -r snd-aloop 2>/dev/null; then
        UNLOADED=true
    elif sudo rmmod -f snd_aloop 2>/dev/null; then
        UNLOADED=true
    else
        echo "  ⚠ Could not unload snd-aloop — a reboot will apply the new settings"
    fi
    sleep 1
fi

# Load with explicit parameters
if ! lsmod | grep -q snd_aloop; then
    if sudo modprobe snd-aloop enable=1 index=4; then
        echo "  ✓ snd-aloop loaded"
    else
        echo "  ✗ Failed to load snd-aloop"
        exit 1
    fi
fi

# Show what the kernel actually applied
echo "  Active module parameters:"
printf "    enable = "; cat /sys/module/snd_aloop/parameters/enable 2>/dev/null || echo "(unavailable)"
printf "    index  = "; cat /sys/module/snd_aloop/parameters/index  2>/dev/null || echo "(unavailable)"

# Make it load on boot
if [ "$DISTRO" = "arch" ]; then
    if [ ! -f /etc/modules-load.d/snd-aloop.conf ] || ! grep -q "snd-aloop" /etc/modules-load.d/snd-aloop.conf 2>/dev/null; then
        echo "snd-aloop" | sudo tee /etc/modules-load.d/snd-aloop.conf > /dev/null
        echo "  ✓ Added snd-aloop to /etc/modules-load.d/ (auto-load on boot)"
    else
        echo "  ✓ snd-aloop already in /etc/modules-load.d/"
    fi
else
    if ! grep -q "snd-aloop" /etc/modules 2>/dev/null; then
        echo "snd-aloop" | sudo tee -a /etc/modules > /dev/null
        echo "  ✓ Added snd-aloop to /etc/modules (auto-load on boot)"
    else
        echo "  ✓ snd-aloop already in /etc/modules"
    fi
fi

# Verify — single card pinned at hw:4
# Card may take a moment to appear after modprobe — retry up to 3s
LOOPBACK_COUNT=0
for _wait in 1 2 3 4 5 6; do
    LOOPBACK_LINES=$(aplay -l 2>/dev/null | grep "Loopback" | grep "device 0" || true)
    LOOPBACK_COUNT=$(echo "$LOOPBACK_LINES" | grep -c "Loopback" || true)
    [ -z "$LOOPBACK_LINES" ] && LOOPBACK_COUNT=0
    [ "$LOOPBACK_COUNT" -ge 1 ] && break
    sleep 0.5
done
echo "  Loopback cards visible: $LOOPBACK_COUNT (expected 1 at hw:4)"
echo "$LOOPBACK_LINES" | grep "Loopback" | sed 's/^/    /' || true
echo

# ── 3. Python packages ───────────────────────────────────────
echo "[ 3/16 ] Installing Python packages..."

# Helper: try --break-system-packages (Debian 12+), then plain pip
_pip() {
    pip3 install "$@" --break-system-packages 2>/dev/null \
        || pip3 install "$@" 2>/dev/null
}

# Ensure setuptools is present — required by legacy setup.py packages (e.g. pymumble)
# Only install if missing (skip upgrade check — slow on Pi)
set +e
if ! python3 -c "import setuptools" 2>/dev/null; then
    _pip setuptools 2>/dev/null
fi
set -e

# Core packages (excluding pymumble — handled separately due to PyPI name variants)
# Only install packages that are missing — avoids slow pip index checks on re-run
# prometheus-client backs metrics.py. It was missing here until 2026-07-29
# while this same installer provisioned Prometheus AND a Grafana dashboard:
# every `import metrics` call site is inside try/except, so instrumentation
# silently no-opped and /metrics returned 500 with an empty dashboard on top.
# tools/check_deps_drift.py exists to catch exactly this.
CORE_PKGS="hid numpy scipy pyaudio soundfile resampy psutil gtts edge-tts pyserial opuslib prometheus-client"
MISSING_PKGS=""
for pkg in $CORE_PKGS; do
    # Map pip names to Python import names where they differ
    case "$pkg" in
        pyaudio)     imp="pyaudio" ;;
        soundfile)   imp="soundfile" ;;
        gtts)        imp="gtts" ;;
        edge-tts)    imp="edge_tts" ;;
        pyserial)    imp="serial" ;;
        opuslib)     imp="opuslib" ;;
        prometheus-client) imp="prometheus_client" ;;
        *)           imp="$pkg" ;;
    esac
    if ! python3 -c "import $imp" 2>/dev/null; then
        MISSING_PKGS="$MISSING_PKGS $pkg"
    fi
done

set +e
if [ -n "$MISSING_PKGS" ]; then
    echo "  Installing missing packages:$MISSING_PKGS"
    _pip $MISSING_PKGS
    CORE_STATUS=$?
    if [ $CORE_STATUS -eq 0 ]; then
        echo "  ✓ Core Python packages installed"
    else
        echo "  ⚠ Some core packages may have failed — check output above"
    fi
else
    echo "  ✓ All core Python packages already installed"
fi

# pymumble: try pymumble-py3 first (Python-3 fork), fall back to pymumble
MUMBLE_OK=false
if python3 -c "import pymumble_py3" 2>/dev/null || python3 -c "import pymumble" 2>/dev/null; then
    echo "  ✓ pymumble already installed"
    MUMBLE_OK=true
elif _pip "pymumble-py3>=1.0.0" 2>/dev/null; then
    echo "  ✓ pymumble-py3 installed"
    MUMBLE_OK=true
elif _pip pymumble 2>/dev/null; then
    echo "  ✓ pymumble installed (fallback package name)"
    MUMBLE_OK=true
fi
set -e
if ! $MUMBLE_OK; then
    echo "  ✗ Could not install pymumble automatically"
    echo "    Try manually: pip3 install pymumble --break-system-packages"
    echo "              or: pip3 install pymumble-py3 --break-system-packages"
fi

echo

# ── 3b. KV4P HT Python driver ────────────────────────────────
echo "       Installing KV4P HT Python driver..."
KV4P_DIR="$HOME/kv4p-ht-python"
if [ -d "$KV4P_DIR" ]; then
    echo "  ✓ kv4p-ht-python already exists at $KV4P_DIR"
    # Pull latest
    (cd "$KV4P_DIR" && git pull --ff-only 2>/dev/null) \
        && echo "  ✓ Updated to latest" \
        || echo "  ⚠ Could not update — using existing version"
else
    if git clone https://github.com/ukbodypilot/kv4p-ht-python.git "$KV4P_DIR" 2>/dev/null; then
        echo "  ✓ Cloned kv4p-ht-python to $KV4P_DIR"
    else
        echo "  ⚠ Could not clone kv4p-ht-python — KV4P radio support will not work"
        echo "    Clone manually: git clone https://github.com/ukbodypilot/kv4p-ht-python.git $KV4P_DIR"
    fi
fi

# Install in editable mode so gateway can import it
if [ -d "$KV4P_DIR" ]; then
    set +e
    _pip -e "$KV4P_DIR" 2>/dev/null \
        && echo "  ✓ kv4p-ht-python installed (editable)" \
        || echo "  ⚠ Could not pip install kv4p-ht-python — gateway will use sys.path fallback"
    set -e
fi

# MCP Python package — required for gateway_mcp.py (AI control interface)
set +e
_pip "mcp>=1.30,<2" "starlette>=1.3.1" "python-multipart>=0.0.31" 2>/dev/null \
    && echo "  ✓ mcp installed (MCP server for AI control)" \
    || echo "  ⚠ Could not pip install mcp — gateway_mcp.py will not work (run: pip install 'mcp>=1.30,<2')"
set -e

# sounddevice — CFFI-based audio I/O (used as fallback for direct ALSA access)
set +e
_pip sounddevice 2>/dev/null \
    && echo "  ✓ sounddevice installed" \
    || echo "  ⚠ Could not pip install sounddevice — not critical, arecord used as primary"
set -e

# Pat Winlink client — packet radio email (optional)
if command -v pat &>/dev/null; then
    echo "  ✓ Pat Winlink client already installed ($(pat version 2>/dev/null | head -1))"
else
    echo "  Installing Pat Winlink client..."
    _PAT_VER="1.1.0"
    _PAT_ARCH="$(uname -m)"
    case "$_PAT_ARCH" in
        x86_64)  _PAT_ARCH="amd64" ;;
        aarch64) _PAT_ARCH="arm64" ;;
        armv7l)  _PAT_ARCH="armhf" ;;
        armv6l)  _PAT_ARCH="armhf" ;;
    esac
    _PAT_URL="https://github.com/la5nta/pat/releases/download/v${_PAT_VER}/pat_${_PAT_VER}_linux_${_PAT_ARCH}.tar.gz"
    if curl -sL "$_PAT_URL" -o /tmp/pat.tar.gz && tar xzf /tmp/pat.tar.gz -C /tmp/; then
        _PAT_BIN="$(find /tmp -name pat -type f -executable 2>/dev/null | head -1)"
        if [ -z "$_PAT_BIN" ]; then
            _PAT_BIN="$(find /tmp/pat_* -name pat -type f 2>/dev/null | head -1)"
        fi
        if [ -n "$_PAT_BIN" ]; then
            sudo cp "$_PAT_BIN" /usr/local/bin/pat
            sudo chmod +x /usr/local/bin/pat
            echo "  ✓ Pat v${_PAT_VER} installed to /usr/local/bin/pat"
        else
            echo "  ⚠ Pat binary not found in archive"
        fi
        rm -f /tmp/pat.tar.gz
    else
        echo "  ⚠ Could not download Pat — Winlink email will not work"
        echo "    Download manually: https://github.com/la5nta/pat/releases"
    fi
fi

# Transcription engines. Moonshine v1 and Whisper were removed 2026-11-12
# (Parakeet beat both on our radio audio); existing hosts may still have
# useful-moonshine-onnx / faster-whisper installed, which is harmless.
set +e

# Parakeet (NVIDIA TDT 0.6B v2, int8 ONNX) — parakeet/* model keys. Best
# accuracy measured on our radio audio (2026-11-12). Default engine.
# onnx-asr is pure Python on onnxruntime, no torch. [cpu] pulls onnxruntime —
# which Silero VAD needs too, and which nothing else here installs since
# useful-moonshine-onnx was dropped — and [hub] pulls huggingface-hub. The
# ~630MB weights are fetched on first use, not here.
if python3 -c "import onnx_asr, huggingface_hub, onnxruntime" 2>/dev/null; then
    echo "  ✓ onnx-asr already installed"
else
    _pip 'onnx-asr[cpu,hub]' 2>/dev/null \
        && echo "  ✓ onnx-asr installed (parakeet/* model keys, default engine)" \
        || echo "  ⚠ Could not pip install onnx-asr — transcription will not work"
fi

# Moonshine v2 (moonshine-voice) — moonshine2/* model keys. Ships its own
# libmoonshine.so (bundled ORT); weights (~100-300MB) fetched on first use.
if python3 -c "import moonshine_voice" 2>/dev/null; then
    echo "  ✓ moonshine-voice already installed"
else
    _pip moonshine-voice 2>/dev/null \
        && echo "  ✓ moonshine-voice installed (moonshine2/* model keys)" \
        || echo "  ⚠ Could not pip install moonshine-voice — moonshine2/* models will not work"
fi

# Silero VAD — ML speech classifier (bundled ONNX model, ~2MB).
# Install --no-deps to skip torch; we use the bundled .onnx directly via onnxruntime.
if python3 -c "import silero_vad.data" 2>/dev/null; then
    echo "  ✓ silero-vad already installed"
else
    _pip --no-deps 'silero-vad>=6.3' 2>/dev/null \
        && echo "  ✓ silero-vad installed (VAD bundled ONNX model)" \
        || echo "  ⚠ Could not pip install silero-vad — transcription VAD will not work"
fi

# Kokoro ONNX — offline TTS engine (default, 28 English voices, no internet required).
# Python package is lightweight; the ONNX model files (~340 MB) are fetched below.
if python3 -c "import kokoro_onnx" 2>/dev/null; then
    echo "  ✓ kokoro-onnx already installed"
else
    _pip kokoro-onnx 2>/dev/null \
        && echo "  ✓ kokoro-onnx installed (offline TTS engine)" \
        || echo "  ⚠ Could not pip install kokoro-onnx — TTS will fall back to edge-tts/gtts"
fi

# Kokoro ONNX model files — downloaded once into tools/models/kokoro/.
# kokoro-v1.0.onnx (~311 MB) + voices-v1.0.bin (~27 MB). Gitignored.
KOKORO_DIR="$GATEWAY_DIR/tools/models/kokoro"
KOKORO_MODEL="$KOKORO_DIR/kokoro-v1.0.onnx"
KOKORO_VOICES="$KOKORO_DIR/voices-v1.0.bin"
if [ -f "$KOKORO_MODEL" ] && [ -f "$KOKORO_VOICES" ]; then
    echo "  ✓ Kokoro model files already present"
else
    mkdir -p "$KOKORO_DIR"
    echo "  Downloading Kokoro ONNX model files (~340 MB)..."
    _BASE="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
    if command -v wget &>/dev/null; then
        wget -q --show-progress -O "$KOKORO_MODEL" "$_BASE/kokoro-v1.0.onnx" 2>&1 | tail -1 \
            && echo "  ✓ kokoro-v1.0.onnx downloaded" \
            || echo "  ⚠ Failed to download kokoro-v1.0.onnx"
        wget -q --show-progress -O "$KOKORO_VOICES" "$_BASE/voices-v1.0.bin" 2>&1 | tail -1 \
            && echo "  ✓ voices-v1.0.bin downloaded" \
            || echo "  ⚠ Failed to download voices-v1.0.bin"
    elif command -v curl &>/dev/null; then
        curl -L --progress-bar -o "$KOKORO_MODEL" "$_BASE/kokoro-v1.0.onnx" \
            && echo "  ✓ kokoro-v1.0.onnx downloaded" \
            || echo "  ⚠ Failed to download kokoro-v1.0.onnx"
        curl -L --progress-bar -o "$KOKORO_VOICES" "$_BASE/voices-v1.0.bin" \
            && echo "  ✓ voices-v1.0.bin downloaded" \
            || echo "  ⚠ Failed to download voices-v1.0.bin"
    else
        echo "  ⚠ No wget or curl found — cannot download Kokoro model files"
        echo "    Download manually to $KOKORO_DIR:"
        echo "      $_BASE/kokoro-v1.0.onnx"
        echo "      $_BASE/voices-v1.0.bin"
    fi
fi

# ── protobuf pin repair — MUST be the last pip action in this step ──
#
# pymumble requires protobuf==3.12.2 exactly. onnxruntime (pulled in above by
# onnx-asr[cpu]; originally by useful-moonshine-onnx) requires a modern protobuf and pip happily upgrades
# it to 7.x AFTER pymumble is already installed. protobuf 4+ refuses to load
# pymumble's pre-generated mumble_pb2.py:
#
#   TypeError: Descriptors cannot be created directly
#
# so a fresh install used to finish with a gateway that could not import
# pymumble at all — i.e. could not connect to Mumble — while a SECOND run of
# this installer silently fixed it by reinstalling pymumble last. Measured on
# a clean Arch box 2026-07-29: run 1 ended on protobuf 7.35.1 (pymumble
# broken), run 2 ended on 3.12.2 (everything working).
#
# 3.12.2 satisfies both at runtime: pymumble, onnxruntime, onnx_asr and
# moonshine_voice all import fine on it (the last two checked 2026-11-12) (verified on the clean VM and on the live gateway,
# which has been running 3.12.2 all along). So the resolution is to let the
# ML stack install whatever it wants and then put the pin back.
echo "  Verifying pymumble / protobuf compatibility..."
if python3 -c "import pymumble_py3" 2>/dev/null || python3 -c "import pymumble" 2>/dev/null; then
    echo "  ✓ pymumble imports (protobuf $(python3 -c 'import google.protobuf as p; print(p.__version__)' 2>/dev/null))"
else
    echo "  ⚠ pymumble cannot import — restoring its pinned protobuf==3.12.2"
    _pip 'protobuf==3.12.2' 2>/dev/null
    if python3 -c "import pymumble_py3" 2>/dev/null || python3 -c "import pymumble" 2>/dev/null; then
        echo "  ✓ pymumble imports after the protobuf downgrade"
    else
        echo "  ✗ pymumble STILL cannot import — the gateway will not reach Mumble."
        echo "    Try: pip install --break-system-packages 'protobuf==3.12.2'"
    fi
fi
set -e

# UDEV rule for CP2102 (KV4P HT USB-serial chip) — stable /dev/kv4p symlink
KV4P_UDEV='SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", SYMLINK+="kv4p", MODE="0666"'
if [ ! -f /etc/udev/rules.d/99-kv4p.rules ]; then
    echo "$KV4P_UDEV" | sudo tee /etc/udev/rules.d/99-kv4p.rules > /dev/null
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=tty
    echo "  ✓ UDEV rule installed — KV4P HT will appear as /dev/kv4p"
else
    echo "  ✓ KV4P UDEV rule already exists"
fi
echo

# ── 4. UDEV rules for AIOC ──────────────────────────────────
echo "[ 4/16 ] Setting up UDEV rules for AIOC USB device..."
UDEV_RULE='SUBSYSTEM=="usb", ATTRS{idVendor}=="1209", ATTRS{idProduct}=="7388", MODE="0666", GROUP="audio"
SUBSYSTEM=="hidraw", SUBSYSTEMS=="usb", ATTRS{idVendor}=="1209", ATTRS{idProduct}=="7388", MODE="0666", GROUP="audio"
SUBSYSTEM=="tty", SUBSYSTEMS=="usb", ATTRS{idVendor}=="1209", ATTRS{idProduct}=="7388", MODE="0666", GROUP="uucp"'

if [ ! -f /etc/udev/rules.d/99-aioc.rules ]; then
    echo "$UDEV_RULE" | sudo tee /etc/udev/rules.d/99-aioc.rules > /dev/null
    sudo udevadm control --reload-rules
    sudo udevadm trigger
    echo "  ✓ UDEV rules installed — AIOC accessible without sudo"
else
    echo "  ✓ UDEV rules already exist"
fi
echo

# ── 4b. UDEV rules for CH340 USB relay ───────────────────────
echo "       Setting up UDEV rules for USB relay (optional)..."

# Always re-detect relays — hardware or purpose may have changed between runs
# Find CH340-style USB serial devices (product="USB Serial", vendor 1a86)
#
# RELAY_MATCH holds the udev match for each one. It must never contain a
# KERNELS=="1-1.3:1.0" style path: the leading number is the USB bus, which the
# kernel assigns at boot, so such a rule stops matching when the buses renumber
# and /dev/relay_* vanishes with the relay plugged in and healthy.
#   one device:  its USB vendor/product ID, so it works in any port
#   several:     ID_PATH (controller + port, no bus number). CH340s have no
#                serial number, so the port is the only thing telling them apart
RELAY_PORTS=()
RELAY_DEVS=()
RELAY_MATCH=()
for tty in /dev/ttyUSB*; do
    [ -e "$tty" ] || continue
    prod="$(udevadm info -a -n "$tty" 2>/dev/null | grep -m1 'ATTRS{product}==' | sed 's/.*"\(.*\)"/\1/')"
    mfr="$(udevadm info -a -n "$tty" 2>/dev/null | grep -m1 'ATTRS{manufacturer}==' | sed 's/.*"\(.*\)"/\1/')"
    # CH340 typically shows product="USB Serial" with no manufacturer (or vendor "1a86")
    if [ "$prod" = "USB Serial" ] || echo "$mfr" | grep -qi "1a86"; then
        idpath="$(udevadm info -q property -n "$tty" 2>/dev/null | sed -n 's/^ID_PATH=//p')"
        if [ -n "$idpath" ]; then
            RELAY_PORTS+=("$idpath")
            RELAY_DEVS+=("$tty")
            RELAY_MATCH+=("ENV{ID_PATH}==\"$idpath\"")
        fi
    fi
done
if [ ${#RELAY_DEVS[@]} -eq 1 ]; then
    relay_vid="$(udevadm info -q property -n "${RELAY_DEVS[0]}" 2>/dev/null | sed -n 's/^ID_VENDOR_ID=//p')"
    relay_pid="$(udevadm info -q property -n "${RELAY_DEVS[0]}" 2>/dev/null | sed -n 's/^ID_MODEL_ID=//p')"
    if [ -n "$relay_vid" ] && [ -n "$relay_pid" ]; then
        RELAY_MATCH[0]="ATTRS{idVendor}==\"$relay_vid\", ATTRS{idProduct}==\"$relay_pid\""
    fi
fi

if [ ${#RELAY_PORTS[@]} -eq 0 ]; then
    echo "  ⚠ No CH340 USB relay detected (skipping — plug in relay and re-run installer)"
    # Remove stale rules if hardware is gone
    if [ -f /etc/udev/rules.d/99-relay-udev.rules ]; then
        sudo rm -f /etc/udev/rules.d/99-relay-udev.rules
        sudo udevadm control --reload-rules
        echo "  ✓ Removed stale relay udev rules"
    fi
else
    # Helper: click a relay on then off (visible/audible identification)
    # Uses python3 for reliable binary serial I/O (bash can't handle null bytes)
    relay_identify() {
        local dev="$1"
        python3 -c "
import serial, time
try:
    s = serial.Serial('$dev', 9600, timeout=1)
    for _ in range(3):
        s.write(b'\xA0\x01\x01\xA2')  # ON
        time.sleep(0.3)
        s.write(b'\xA0\x01\x00\xA1')  # OFF
        time.sleep(0.3)
    s.close()
except Exception as e:
    print(f'    ⚠ Could not click relay: {e}')
" 2>/dev/null
    }

    echo "  Found ${#RELAY_PORTS[@]} CH340 USB serial device(s):"
    for i in "${!RELAY_PORTS[@]}"; do
        echo "    $((i+1)). ${RELAY_DEVS[$i]} (USB port ${RELAY_PORTS[$i]})"
    done
    echo ""

    if [ ${#RELAY_PORTS[@]} -eq 1 ]; then
        # Single relay — just ask what it's for
        echo "  Assign this relay a purpose:"
        echo "    r = Radio power button (/dev/relay_radio)"
        echo "    c = Charger control    (/dev/relay_charger)"
        echo "    p = PTT control        (/dev/relay_ptt)"
        echo "    t = Test (click relay to confirm it works)"
        echo "    s = Skip (don't assign)"
        echo ""
        while true; do
            echo -n "  ${RELAY_DEVS[0]} — purpose? [r/c/p/t/s]: "
            read -r purpose
            case "$purpose" in
                t|T)
                    echo "    Clicking relay 3 times..."
                    relay_identify "${RELAY_DEVS[0]}"
                    echo "    Did you see/hear it? Choose purpose now."
                    continue
                    ;;
                r|R)
                    printf 'SUBSYSTEM=="tty", %s, SYMLINK+="relay_radio", MODE="0666"\n' \
                        "${RELAY_MATCH[0]}" | sudo tee /etc/udev/rules.d/99-relay-udev.rules > /dev/null
                    echo "    → /dev/relay_radio"
                    break
                    ;;
                c|C)
                    printf 'SUBSYSTEM=="tty", %s, SYMLINK+="relay_charger", MODE="0666"\n' \
                        "${RELAY_MATCH[0]}" | sudo tee /etc/udev/rules.d/99-relay-udev.rules > /dev/null
                    echo "    → /dev/relay_charger"
                    break
                    ;;
                p|P)
                    printf 'SUBSYSTEM=="tty", %s, SYMLINK+="relay_ptt", MODE="0666"\n' \
                        "${RELAY_MATCH[0]}" | sudo tee /etc/udev/rules.d/99-relay-udev.rules > /dev/null
                    echo "    → /dev/relay_ptt"
                    break
                    ;;
                s|S|"")
                    echo "    → skipped"
                    sudo rm -f /etc/udev/rules.d/99-relay-udev.rules
                    break
                    ;;
                *)  echo "    Invalid — enter r, c, p, t, or s" ;;
            esac
        done
    else
        # Multiple relays — identify before assigning
        echo "  Multiple relays detected — you need to identify which is which."
        echo "  Press a number to click that relay (3 on/off pulses), then assign purposes."
        echo ""

        # Identification loop — let user click relays until they know which is which
        while true; do
            echo "  Identify relays (click to find which is which):"
            for i in "${!RELAY_PORTS[@]}"; do
                echo "    $((i+1)) = Click relay at ${RELAY_DEVS[$i]}"
            done
            echo "    d = Done identifying, assign purposes now"
            echo -n "  Choice: "
            read -r id_choice
            if [ "$id_choice" = "d" ] || [ "$id_choice" = "D" ]; then
                break
            elif [ "$id_choice" -ge 1 ] 2>/dev/null && [ "$id_choice" -le ${#RELAY_PORTS[@]} ]; then
                idx=$((id_choice - 1))
                echo "    Clicking relay $id_choice (${RELAY_DEVS[$idx]})..."
                relay_identify "${RELAY_DEVS[$idx]}"
                echo "    Done."
            else
                echo "    ⚠ Invalid — enter a relay number or d"
            fi
            echo ""
        done

        # Assignment loop
        echo ""
        echo "  Now assign each relay a purpose:"
        echo "    r = Radio power button (/dev/relay_radio)"
        echo "    c = Charger control    (/dev/relay_charger)"
        echo "    p = PTT control        (/dev/relay_ptt)"
        echo "    s = Skip (don't assign)"
        echo ""

        RULES=""
        ASSIGNED_RADIO=false
        ASSIGNED_CHARGER=false
        ASSIGNED_PTT=false
        for i in "${!RELAY_PORTS[@]}"; do
            while true; do
                echo -n "  Relay $((i+1)) (${RELAY_DEVS[$i]}) — purpose? [r/c/p/s]: "
                read -r purpose
                case "$purpose" in
                    r|R)
                        if $ASSIGNED_RADIO; then
                            echo "    Radio relay already assigned — pick another"
                            continue
                        fi
                        RULES="${RULES}SUBSYSTEM==\"tty\", ${RELAY_MATCH[$i]}, SYMLINK+=\"relay_radio\", MODE=\"0666\"\n"
                        ASSIGNED_RADIO=true
                        echo "    → /dev/relay_radio"
                        break
                        ;;
                    c|C)
                        if $ASSIGNED_CHARGER; then
                            echo "    Charger relay already assigned — pick another"
                            continue
                        fi
                        RULES="${RULES}SUBSYSTEM==\"tty\", ${RELAY_MATCH[$i]}, SYMLINK+=\"relay_charger\", MODE=\"0666\"\n"
                        ASSIGNED_CHARGER=true
                        echo "    → /dev/relay_charger"
                        break
                        ;;
                    p|P)
                        if $ASSIGNED_PTT; then
                            echo "    PTT relay already assigned — pick another"
                            continue
                        fi
                        RULES="${RULES}SUBSYSTEM==\"tty\", ${RELAY_MATCH[$i]}, SYMLINK+=\"relay_ptt\", MODE=\"0666\"\n"
                        ASSIGNED_PTT=true
                        echo "    → /dev/relay_ptt"
                        break
                        ;;
                    s|S|"")
                        echo "    → skipped"
                        break
                        ;;
                    *)  echo "    Invalid — enter r, c, p, or s" ;;
                esac
            done
        done

        if [ -n "$RULES" ]; then
            printf "$RULES" | sudo tee /etc/udev/rules.d/99-relay-udev.rules > /dev/null
        else
            echo "  ⚠ No relays assigned — removing udev rules"
            sudo rm -f /etc/udev/rules.d/99-relay-udev.rules
        fi
    fi

    # Reload and verify
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=tty
    sleep 1
    if [ -f /etc/udev/rules.d/99-relay-udev.rules ]; then
        echo "  ✓ Relay UDEV rules installed"
        [ -L /dev/relay_radio ] && echo "    /dev/relay_radio   → $(readlink -f /dev/relay_radio)"
        [ -L /dev/relay_charger ] && echo "    /dev/relay_charger → $(readlink -f /dev/relay_charger)"
        [ -L /dev/relay_ptt ] && echo "    /dev/relay_ptt     → $(readlink -f /dev/relay_ptt)"
    fi
fi
echo

# ── 5. Audio group, realtime limits, and sudoers ─────────────────
echo "[ 5/16 ] Setting up audio permissions..."
set +e   # None of this should abort the install

# Determine the real (non-root) user running this script
ACTUAL_USER=${SUDO_USER:-$USER}

# Add user to audio group (ALSA device access + darkice realtime scheduling)
if id -nG "$ACTUAL_USER" 2>/dev/null | grep -qw audio; then
    echo "  ✓ $ACTUAL_USER already in audio group"
else
    if sudo usermod -aG audio "$ACTUAL_USER" 2>/dev/null; then
        echo "  ✓ Added $ACTUAL_USER to audio group (takes effect on next login)"
    else
        echo "  ⚠ Could not add $ACTUAL_USER to audio group — run manually: sudo usermod -aG audio $ACTUAL_USER"
    fi
fi

# Add user to serial group (uucp on Arch, dialout on Debian — for AIOC ttyACM access)
SERIAL_GROUP=""
if getent group uucp > /dev/null 2>&1; then
    SERIAL_GROUP="uucp"
elif getent group dialout > /dev/null 2>&1; then
    SERIAL_GROUP="dialout"
fi
if [ -n "$SERIAL_GROUP" ]; then
    if id -nG "$ACTUAL_USER" 2>/dev/null | grep -qw "$SERIAL_GROUP"; then
        echo "  ✓ $ACTUAL_USER already in $SERIAL_GROUP group"
    else
        if sudo usermod -aG "$SERIAL_GROUP" "$ACTUAL_USER" 2>/dev/null; then
            echo "  ✓ Added $ACTUAL_USER to $SERIAL_GROUP group (takes effect on next login)"
        else
            echo "  ⚠ Could not add $ACTUAL_USER to $SERIAL_GROUP group — run manually: sudo usermod -aG $SERIAL_GROUP $ACTUAL_USER"
        fi
    fi
fi

# Allow audio group to use realtime scheduling (required by darkice without sudo)
sudo mkdir -p /etc/security/limits.d
if [ ! -f /etc/security/limits.d/audio-realtime.conf ]; then
    printf '@audio\t-\trtprio\t95\n@audio\t-\tmemlock\tunlimited\n' \
        | sudo tee /etc/security/limits.d/audio-realtime.conf > /dev/null \
        && echo "  ✓ Realtime scheduling limits configured for audio group" \
        || echo "  ⚠ Could not write audio-realtime.conf — darkice may need sudo"
else
    echo "  ✓ /etc/security/limits.d/audio-realtime.conf already exists"
fi

# Remove legacy sudoers rule (modprobe snd-aloop / nice) — no longer used at runtime.
# snd-aloop is loaded at boot via /etc/modules-load.d/, and Python uses os.nice(-10)
# directly; the gateway never shells out to either.
if [ -f /etc/sudoers.d/mumble-gateway ]; then
    sudo rm -f /etc/sudoers.d/mumble-gateway \
        && echo "  ✓ Removed stale /etc/sudoers.d/mumble-gateway (no longer needed)"
fi

set -e
echo

# ── 5b. Fix /run/user runtime directory permissions (RPi only) ───
if $IS_PI; then
    echo "       Fixing /run/user runtime directory permissions (RPi)..."
    # systemd-logind creates /run/user/1000 with 0770 on some RPi configs,
    # but XDG_RUNTIME_DIR requires 0700 — Qt/Mumble warns on every launch
    TMPFILES_RULE="/etc/tmpfiles.d/run-user-perms.conf"
    if [ ! -f "$TMPFILES_RULE" ]; then
        echo 'd /run/user/%U 0700 - - -' | sudo tee "$TMPFILES_RULE" > /dev/null
        echo "  ✓ Created $TMPFILES_RULE (fixes 0770 → 0700 on boot)"
    else
        echo "  ✓ $TMPFILES_RULE already exists"
    fi
    # Fix it right now too
    chmod 0700 /run/user/$(id -u) 2>/dev/null || true
fi
echo

# ── 6. Darkice (optional — LEGACY external encoder) ───
#
# Since v4.1.0 the default Broadcastify/Icecast path does NOT use darkice:
# StreamOutputSource (sources/stream_output.py) pipes PCM -> in-process ffmpeg MP3
# encoder -> Icecast HTTP SOURCE, with credentials read from the STREAM_*
# keys in gateway_config.txt. No external process, no ALSA loopback.
#
# darkice is still installed because the legacy path remains supported for
# operators who opt in with SUPERVISE_DARKICE = true (gateway_setup.py
# registers it with ProcessSupervisor) or who drive darkice from their own
# systemd unit. It is dormant, not dead — but a fresh install will never
# touch /etc/darkice.cfg unless that opt-in is set.
echo "[ 6/16 ] Darkice streaming (optional — legacy encoder, off by default)..."
set +e
if [ "$DISTRO" = "arch" ]; then
    if sudo pacman -S --noconfirm --needed lame 2>/dev/null; then
        echo "  ✓ lame (MP3 encoder) installed"
    else
        echo "  ⚠ Could not install lame — streaming may not work"
    fi
    if command -v darkice &>/dev/null; then
        echo "  ✓ Darkice already installed"
        DARKICE_STATUS=0
    else
        # AUR helpers refuse to run as root — run as the real user
        AUR_USER=${SUDO_USER:-$USER}
        AUR_HELPER=""
        for helper in yay paru; do
            if sudo -u "$AUR_USER" bash -c "command -v $helper" &>/dev/null; then
                AUR_HELPER="$helper"
                break
            fi
        done
        if [ -n "$AUR_HELPER" ]; then
            echo "  Installing darkice from AUR via $AUR_HELPER..."
            # Remove any pre-existing /etc/darkice.cfg to avoid pacman file conflict
            if [ -f /etc/darkice.cfg ]; then
                sudo rm -f /etc/darkice.cfg
            fi
            if sudo -u "$AUR_USER" $AUR_HELPER -S --noconfirm darkice 2>/dev/null; then
                echo "  ✓ Darkice installed from AUR"
                DARKICE_STATUS=0
            else
                echo "  ⚠ Skipping darkice — AUR install via $AUR_HELPER failed"
                echo "    Try manually: $AUR_HELPER -S darkice"
                echo "    Safe to skip: Broadcastify/Icecast streaming does NOT need darkice"
                echo "    (the gateway encodes in-process); only SUPERVISE_DARKICE uses it."
                DARKICE_STATUS=1
            fi
        else
            echo "  ⚠ Skipping darkice — no AUR helper found (yay/paru)"
            echo "    Install an AUR helper, then run: yay -S darkice"
            echo "    Safe to skip: Broadcastify/Icecast streaming does NOT need darkice"
            echo "    (the gateway encodes in-process); only SUPERVISE_DARKICE uses it."
            DARKICE_STATUS=1
        fi
    fi
else
    sudo apt-get install -y darkice lame 2>/dev/null
    DARKICE_STATUS=$?
    if [ $DARKICE_STATUS -eq 0 ]; then
        echo "  ✓ Darkice + lame installed"
    else
        echo "  ⚠ Skipping darkice — could not install from apt"
        echo "    To install manually: sudo apt-get install darkice lame"
        echo "    Safe to skip: Broadcastify/Icecast streaming does NOT need darkice"
        echo "    (the gateway encodes in-process); only SUPERVISE_DARKICE uses it."
    fi
fi

# Create /etc/darkice.cfg from example if it doesn't exist
DARKICE_CFG=/etc/darkice.cfg
DARKICE_EXAMPLE="$GATEWAY_DIR/scripts/darkice.cfg.example"
if [ $DARKICE_STATUS -eq 0 ]; then
    if [ ! -f "$DARKICE_CFG" ]; then
        if [ -f "$DARKICE_EXAMPLE" ]; then
            sudo cp "$DARKICE_EXAMPLE" "$DARKICE_CFG" \
                && echo "  ✓ Created $DARKICE_CFG (legacy path only — the default" \
                && echo "    in-process ffmpeg->Icecast streamer ignores this file; configure" \
                && echo "    STREAM_* in gateway_config.txt instead)" \
                || echo "  ⚠ Could not create $DARKICE_CFG — copy manually from $DARKICE_EXAMPLE"
        else
            echo "  ⚠ Example not found — create $DARKICE_CFG manually"
        fi
    else
        echo "  ✓ $DARKICE_CFG already exists (not overwritten)"
    fi
else
    echo "  Skipping darkice.cfg setup — darkice not installed"
fi

# Configure WirePlumber to not manage ALSA loopback devices
# (prevents it locking them to S32_LE and blocking DarkIce)
WIREPLUMBER_CONF_DIR="$HOME/.config/wireplumber/wireplumber.conf.d"
WIREPLUMBER_CONF="$WIREPLUMBER_CONF_DIR/99-disable-loopback.conf"
WIREPLUMBER_SRC="$GATEWAY_DIR/scripts/99-disable-loopback.conf"
if command -v wireplumber &>/dev/null || systemctl --user is-active wireplumber &>/dev/null; then
    mkdir -p "$WIREPLUMBER_CONF_DIR"
    if [ ! -f "$WIREPLUMBER_CONF" ]; then
        if [ -f "$WIREPLUMBER_SRC" ]; then
            cp "$WIREPLUMBER_SRC" "$WIREPLUMBER_CONF" \
                && echo "  ✓ WirePlumber loopback exclusion installed" \
                || echo "  ⚠ Could not install WirePlumber config — DarkIce may fail to open audio device"
        else
            echo "  ⚠ $WIREPLUMBER_SRC not found — skipping WirePlumber config"
        fi
    else
        echo "  ✓ WirePlumber loopback config already exists (not overwritten)"
    fi
    systemctl --user restart wireplumber 2>/dev/null || true
else
    echo "  Skipping WirePlumber config — wireplumber not running"
fi

set -e
echo

# ── 7. SDR stack (optional — for SDR receiver input via rtl_airband) ──
echo "[ 7/16 ] Installing SDR receiver stack (optional — for web-controlled SDR input)..."
set +e

SDR_INSTALLED=false

# The gateway needs the PATCHED rtl_airband (tools/rtl_airband/): its
# `rate_match` keeps each SDR stream's buffer steady against the RSPduo's
# per-start clock offset (up to +/-160 ppm). Stock rtl_airband ignores the
# setting and drops 43 ms of audio every few minutes. Installs to
# /usr/local/bin, ahead of any distro copy on the service's PATH.
install_patched_rtl_airband() {
    local build="$GATEWAY_DIR/tools/rtl_airband/build.sh"
    if [ ! -x "$build" ]; then
        echo "  ⚠ $build missing — cannot build the patched rtl_airband"
        return 1
    fi
    if "$build" --check; then
        echo "  ✓ patched rtl_airband already installed (/usr/local/bin/rtl_airband)"
        return 0
    fi
    echo "  Building patched rtl_airband (upstream + rate_match; ~2 min)..."
    local flags=""
    if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "armv7l" ]; then
        flags="-DPLATFORM=rpiv2"
    fi
    if RTL_AIRBAND_CMAKE_FLAGS="$flags" "$build" >/tmp/rtl_airband_build.log 2>&1 && "$build" --check; then
        echo "  ✓ patched rtl_airband installed: $(/usr/local/bin/rtl_airband -v 2>&1 | head -1)"
        return 0
    fi
    echo "  ⚠ patched rtl_airband build failed — see /tmp/rtl_airband_build.log"
    return 1
}

if [ "$DISTRO" = "arch" ]; then
    # SDR packages are in AUR — need an AUR helper
    AUR_USER=${SUDO_USER:-$USER}
    AUR_HELPER=""
    for helper in yay paru; do
        if sudo -u "$AUR_USER" bash -c "command -v $helper" &>/dev/null; then
            AUR_HELPER="$helper"
            break
        fi
    done

    if [ -n "$AUR_HELPER" ]; then
        # Install SDRplay API library (provides sdrplay_apiService daemon)
        if command -v sdrplay_apiService &>/dev/null || pacman -Q libsdrplay 2>/dev/null | grep -q libsdrplay; then
            echo "  ✓ SDRplay API (libsdrplay) already installed"
        else
            echo "  Installing SDRplay API (libsdrplay) from AUR..."
            if sudo -u "$AUR_USER" $AUR_HELPER -S --noconfirm libsdrplay 2>/dev/null; then
                echo "  ✓ libsdrplay installed"
            else
                echo "  ⚠ Could not install libsdrplay — install manually: $AUR_HELPER -S libsdrplay"
            fi
        fi

        # Install SoapySDR + SDRplay plugin (SoapySDR bridge for rtl_airband)
        if python3 -c "import SoapySDR" 2>/dev/null || pacman -Q soapysdr 2>/dev/null | grep -q soapysdr; then
            echo "  ✓ SoapySDR already installed"
        else
            echo "  Installing SoapySDR from AUR..."
            if sudo -u "$AUR_USER" $AUR_HELPER -S --noconfirm soapysdr 2>/dev/null; then
                echo "  ✓ SoapySDR installed"
            else
                echo "  ⚠ Could not install SoapySDR — install manually: $AUR_HELPER -S soapysdr"
            fi
        fi

        # SoapySDRPlay3 in USB bulk mode, see tools/soapysdrplay3/README.md: the
        # stock build lost samples and got choppy after a few hours. An installed
        # stock build is replaced. The AUR package is only the fallback.
        _SOAPY_BUILD="$GATEWAY_DIR/tools/soapysdrplay3/build.sh"
        if "$_SOAPY_BUILD" --check; then
            echo "  ✓ SoapySDRPlay3 plugin (USB bulk mode) already installed"
        elif echo "  Building SoapySDRPlay3 plugin (USB bulk mode)..." \
            && sudo -u "$AUR_USER" "$_SOAPY_BUILD" >/tmp/soapysdrplay3_build.log 2>&1 \
            && "$_SOAPY_BUILD" --check; then
            echo "  ✓ SoapySDRPlay3 (USB bulk mode) installed; restart the SDR to use it"
        elif pacman -Q soapysdrplay3-git 2>/dev/null | grep -q soapysdrplay3; then
            echo "  ⚠ Bulk-mode build failed (/tmp/soapysdrplay3_build.log) — keeping the installed SoapySDRPlay3"
        else
            # Upstream CMakeLists.txt declares cmake_minimum_required < 3.5,
            # which CMake 4.x rejects. Patch the PKGBUILD to inject
            # -DCMAKE_POLICY_VERSION_MINIMUM=3.5 before invoking makepkg.
            echo "  ⚠ Bulk-mode build failed (/tmp/soapysdrplay3_build.log)"
            echo "  Installing the stock SoapySDRPlay3 plugin from AUR instead (with CMake 4.x compat patch)..."
            _SOAPY_PKG=$(mktemp -d)
            sudo chown "$AUR_USER:$AUR_USER" "$_SOAPY_PKG"
            if sudo -u "$AUR_USER" bash -c "cd '$_SOAPY_PKG' && $AUR_HELPER -G soapysdrplay3-git" 2>/dev/null \
                && sudo -u "$AUR_USER" sed -i 's|cmake -DCMAKE_INSTALL_PREFIX=/usr|cmake -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_INSTALL_PREFIX=/usr|' "$_SOAPY_PKG/soapysdrplay3-git/PKGBUILD" \
                && sudo -u "$AUR_USER" bash -c "cd '$_SOAPY_PKG/soapysdrplay3-git' && makepkg -si --noconfirm" 2>/dev/null; then
                echo "  ✓ SoapySDRPlay3 installed"
            else
                echo "  ⚠ Could not install SoapySDRPlay3 — install manually: $AUR_HELPER -S soapysdrplay3-git"
            fi
            rm -rf "$_SOAPY_PKG"
        fi

    else
        echo "  ⚠ No AUR helper found (yay/paru) — cannot install the SDRplay driver"
        echo "    Install an AUR helper, then run:"
        echo "      yay -S libsdrplay soapysdrplay3-git"
    fi

    # rtl_airband: the patched build (official-repo deps only, no AUR needed).
    # Falls back to the stock AUR package, which works but keeps the drops.
    sudo pacman -S --needed --noconfirm base-devel cmake git pkgconf libconfig lame libshout \
        libvorbis fftw libpulse rtl-sdr soapysdr >/dev/null 2>&1 \
        || echo "  ⚠ Could not install rtl_airband build dependencies"
    if install_patched_rtl_airband; then
        SDR_INSTALLED=true
    elif command -v rtl_airband &>/dev/null; then
        echo "  ⚠ Using the existing (unpatched) rtl_airband — expect a 43 ms SDR dropout every few minutes"
        SDR_INSTALLED=true
    elif [ -n "$AUR_HELPER" ] && sudo -u "$AUR_USER" $AUR_HELPER -S --noconfirm rtlsdr-airband-git 2>/dev/null; then
        echo "  ⚠ Installed the stock AUR rtl_airband instead (no rate_match)"
        SDR_INSTALLED=true
    else
        echo "  ⚠ No rtl_airband installed — SDR channels will not work"
    fi
else
    # Debian/Ubuntu — SoapySDR is in apt, others built/downloaded automatically
    echo "  Installing SoapySDR from apt..."
    sudo apt-get install -y soapysdr-tools libsoapysdr-dev 2>/dev/null \
        && echo "  ✓ SoapySDR installed" \
        || echo "  ⚠ Could not install SoapySDR — install manually"

    # ── rtl_airband: the patched build (see install_patched_rtl_airband) ──
    sudo apt-get install -y build-essential cmake git pkg-config \
        libmp3lame-dev libshout3-dev 'libconfig++-dev' \
        libfftw3-dev librtlsdr-dev libpulse-dev libsoapysdr-dev 2>/dev/null
    if install_patched_rtl_airband; then
        SDR_INSTALLED=true
    elif command -v rtl_airband &>/dev/null; then
        echo "  ⚠ Using the existing (unpatched) rtl_airband — expect a 43 ms SDR dropout every few minutes"
        SDR_INSTALLED=true
    else
        echo "  Falling back to the stock rtl_airband source build (no rate_match)..."

        # Raspberry Pi GPU support (optional, non-fatal if missing)
        if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "armv7l" ]; then
            sudo apt-get install -y libraspberrypi-dev 2>/dev/null || true
        fi

        RTLAIRBAND_BUILD_DIR=$(mktemp -d)
        if git clone --depth 1 https://github.com/charlie-foxtrot/RTLSDR-Airband.git "$RTLAIRBAND_BUILD_DIR/RTLSDR-Airband" 2>/dev/null; then
            cd "$RTLAIRBAND_BUILD_DIR/RTLSDR-Airband"
            mkdir -p build && cd build

            # Determine cmake platform flag for Pi
            RTLAIRBAND_CMAKE_FLAGS="-DSOAPYSDR=ON -DPULSEAUDIO=ON -DNFM=ON"
            if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "armv7l" ]; then
                RTLAIRBAND_CMAKE_FLAGS="$RTLAIRBAND_CMAKE_FLAGS -DPLATFORM=rpiv2"
            fi

            if cmake $RTLAIRBAND_CMAKE_FLAGS ../ 2>/dev/null && make -j"$(nproc)" 2>/dev/null; then
                sudo make install 2>/dev/null
                if command -v rtl_airband &>/dev/null; then
                    echo "  ✓ rtl_airband built and installed"
                    SDR_INSTALLED=true
                else
                    echo "  ⚠ rtl_airband build succeeded but binary not found in PATH"
                fi
            else
                echo "  ⚠ rtl_airband build failed — install manually from:"
                echo "    https://github.com/charlie-foxtrot/RTLSDR-Airband"
            fi
            cd "$GATEWAY_DIR"
        else
            echo "  ⚠ Could not clone RTLSDR-Airband repo — check network connection"
        fi
        rm -rf "$RTLAIRBAND_BUILD_DIR"
    fi

    # ── SDRplay API: download and install if not present ──
    if command -v sdrplay_apiService &>/dev/null; then
        echo "  ✓ SDRplay API already installed"
    else
        echo "  Installing SDRplay API..."
        SDRPLAY_RUN="SDRplay_RSP_API-Linux-3.15.2.run"
        SDRPLAY_URL="https://www.sdrplay.com/software/$SDRPLAY_RUN"
        SDRPLAY_TMP=$(mktemp -d)

        if curl -fSL -o "$SDRPLAY_TMP/$SDRPLAY_RUN" "$SDRPLAY_URL" 2>/dev/null \
           || wget -q -O "$SDRPLAY_TMP/$SDRPLAY_RUN" "$SDRPLAY_URL" 2>/dev/null; then
            chmod +x "$SDRPLAY_TMP/$SDRPLAY_RUN"
            # The .run installer is interactive — feed it 'yes' + enter to accept license
            if echo -e "y\ny" | sudo "$SDRPLAY_TMP/$SDRPLAY_RUN" --noexec --target "$SDRPLAY_TMP/extracted" 2>/dev/null; then
                # Run the inner install script non-interactively
                if [ -f "$SDRPLAY_TMP/extracted/install.sh" ]; then
                    cd "$SDRPLAY_TMP/extracted"
                    echo -e "y\ny" | sudo bash install.sh 2>/dev/null
                    cd "$GATEWAY_DIR"
                fi
            else
                # Fallback: try running directly (some versions don't support --noexec)
                echo -e "y\ny" | sudo "$SDRPLAY_TMP/$SDRPLAY_RUN" 2>/dev/null || true
            fi

            if command -v sdrplay_apiService &>/dev/null; then
                echo "  ✓ SDRplay API installed"
                sudo systemctl enable sdrplay.service 2>/dev/null || true
            else
                echo "  ⚠ SDRplay API install may have failed — verify with: command -v sdrplay_apiService"
                echo "    Manual download: https://www.sdrplay.com/downloads/"
            fi
        else
            echo "  ⚠ Could not download SDRplay API — install manually from:"
            echo "    https://www.sdrplay.com/downloads/"
        fi
        rm -rf "$SDRPLAY_TMP"
    fi
fi

# Create rtl_airband config directory
sudo mkdir -p /etc/rtl_airband
echo "  ✓ /etc/rtl_airband/ directory ready"

# Enable sdrplay.service (the API daemon that rtl_airband talks to)
if systemctl list-unit-files sdrplay.service &>/dev/null 2>&1; then
    sudo systemctl enable sdrplay.service 2>/dev/null || true
    echo "  ✓ sdrplay.service enabled (starts on boot)"
else
    echo "  ⚠ sdrplay.service not found — SDRplay API not installed yet"
fi

# Deploy WirePlumber null-audio-sink config for SDR capture
# Creates sdr_capture + sdr_capture2 PipeWire sinks that the gateway reads via FFmpeg
WIREPLUMBER_SDR_SRC="$GATEWAY_DIR/scripts/90-sdr-capture-sink.conf"
WIREPLUMBER_SDR_DEST="$WIREPLUMBER_CONF_DIR/90-sdr-capture-sink.conf"
if [ -d "$WIREPLUMBER_CONF_DIR" ] || mkdir -p "$WIREPLUMBER_CONF_DIR" 2>/dev/null; then
    if [ ! -f "$WIREPLUMBER_SDR_DEST" ]; then
        if [ -f "$WIREPLUMBER_SDR_SRC" ]; then
            cp "$WIREPLUMBER_SDR_SRC" "$WIREPLUMBER_SDR_DEST" \
                && echo "  ✓ WirePlumber SDR capture sinks configured (sdr_capture + sdr_capture2)" \
                || echo "  ⚠ Could not install WirePlumber SDR sink config"
        else
            echo "  ⚠ $WIREPLUMBER_SDR_SRC not found — skipping SDR sink config"
        fi
    else
        echo "  ✓ WirePlumber SDR capture sink config already exists"
    fi
    systemctl --user restart wireplumber 2>/dev/null || true
else
    echo "  ⚠ Could not create WirePlumber config directory — SDR audio routing needs manual setup"
fi

# Sudoers: allow passwordless sudo for SDR operations
# rtl_airband config writes, process management, sdrplay service control
SUDOERS_SDR="/etc/sudoers.d/radio-gateway-sdr"
KILLALL_BIN=$(which killall 2>/dev/null || echo /usr/bin/killall)
SYSTEMCTL_SDR=$(which systemctl 2>/dev/null || echo /usr/bin/systemctl)
TEE_BIN=$(which tee 2>/dev/null || echo /usr/bin/tee)
if [ -n "$ACTUAL_USER" ]; then
    cat > /tmp/_sudoers_sdr <<SUDOERS_EOF
# Radio Gateway — SDR operations (passwordless)
# The three config files plugins/sdr.py writes, by exact name. A wildcard
# (tee /etc/rtl_airband/*) also matched ../sudoers.d/x, i.e. root for anything
# running as this user.
$ACTUAL_USER ALL=(ALL) NOPASSWD: $TEE_BIN /etc/rtl_airband/rspduo_gateway.conf
$ACTUAL_USER ALL=(ALL) NOPASSWD: $TEE_BIN /etc/rtl_airband/rspduo_gateway2.conf
$ACTUAL_USER ALL=(ALL) NOPASSWD: $TEE_BIN /etc/rtl_airband/rspduo_single.conf
$ACTUAL_USER ALL=(ALL) NOPASSWD: $KILLALL_BIN rtl_airband
$ACTUAL_USER ALL=(ALL) NOPASSWD: $KILLALL_BIN -9 rtl_airband
$ACTUAL_USER ALL=(ALL) NOPASSWD: $KILLALL_BIN -9 sdrplay_apiService
$ACTUAL_USER ALL=(ALL) NOPASSWD: $SYSTEMCTL_SDR start sdrplay.service
$ACTUAL_USER ALL=(ALL) NOPASSWD: $SYSTEMCTL_SDR stop sdrplay.service
$ACTUAL_USER ALL=(ALL) NOPASSWD: $SYSTEMCTL_SDR restart sdrplay.service
SUDOERS_EOF
    if visudo -cf /tmp/_sudoers_sdr > /dev/null 2>&1; then
        sudo cp /tmp/_sudoers_sdr "$SUDOERS_SDR"
        sudo chmod 440 "$SUDOERS_SDR"
        echo "  ✓ Passwordless sudo configured for SDR operations"
    else
        echo "  ⚠ Could not validate SDR sudoers rule"
    fi
    rm -f /tmp/_sudoers_sdr
fi

set -e
echo

# ── 8. ADS-B stack (optional — dump1090-fa + FlightRadar24 feeder) ─
echo "[ 8/16 ] Installing ADS-B stack (optional — dump1090-fa + fr24feed)..."
set +e

DUMP1090_PORT=30080   # Avoids conflict with gateway default port 8080

if [ "$DISTRO" = "arch" ]; then
    # ── RTL-SDR SoapySDR plugin (from official extra repo) ──
    if pacman -Q soapyrtlsdr &>/dev/null; then
        echo "  ✓ soapyrtlsdr already installed"
    else
        sudo pacman -S --noconfirm soapyrtlsdr \
            && echo "  ✓ soapyrtlsdr installed" \
            || echo "  ⚠ Could not install soapyrtlsdr"
    fi

    # ── lighttpd (serves dump1090-fa web UI) ──
    if command -v lighttpd &>/dev/null; then
        echo "  ✓ lighttpd already installed"
    else
        sudo pacman -S --noconfirm lighttpd \
            && echo "  ✓ lighttpd installed" \
            || echo "  ⚠ Could not install lighttpd"
    fi

    # ── dump1090-fa: build from source (AUR package fails on modern GCC) ──
    if command -v dump1090-fa &>/dev/null; then
        echo "  ✓ dump1090-fa already installed"
    else
        echo "  Building dump1090-fa from source (FlightAware GitHub)..."
        _D1090_BUILD=$(mktemp -d)
        if git clone --depth 1 https://github.com/flightaware/dump1090.git "$_D1090_BUILD" 2>/dev/null; then
            # Remove -Werror so it builds on newer GCC without warnings-as-errors
            sed -i 's/-Werror //' "$_D1090_BUILD/Makefile"
            sed -i 's/-Werror$//' "$_D1090_BUILD/Makefile"
            if make -C "$_D1090_BUILD" -j"$(nproc)" RTLSDR=yes 2>/dev/null; then
                sudo install -Dm755 "$_D1090_BUILD/dump1090" /usr/bin/dump1090-fa
                sudo install -Dm755 "$_D1090_BUILD/view1090" /usr/bin/view1090
                sudo mkdir -p /usr/share/dump1090-fa
                # CARTO's maps need an API key now; leave OpenStreetMap and Esri
                python3 "$SCRIPT_DIR/skyaware_drop_carto.py" "$_D1090_BUILD/public_html" || true
                sudo cp -r "$_D1090_BUILD/public_html" /usr/share/dump1090-fa/html
                echo "  ✓ dump1090-fa built and installed"
            else
                echo "  ⚠ dump1090-fa build failed — check build deps: sudo pacman -S base-devel librtlsdr"
            fi
        else
            echo "  ⚠ Could not clone dump1090-fa from GitHub"
        fi
        rm -rf "$_D1090_BUILD"
    fi

    # ── fr24feed: AUR package 'flightradar24' (pre-built binary from FR24) ──
    # Requires --nodeps because 'dump1090' generic dep has no pacman provider
    AUR_USER=${SUDO_USER:-$USER}
    AUR_HELPER=""
    for helper in yay paru; do
        if sudo -u "$AUR_USER" bash -c "command -v $helper" &>/dev/null; then
            AUR_HELPER="$helper"
            break
        fi
    done

    if command -v fr24feed &>/dev/null || pacman -Q flightradar24 &>/dev/null; then
        echo "  ✓ fr24feed (flightradar24) already installed"
    elif [ -n "$AUR_HELPER" ]; then
        echo "  Installing fr24feed from AUR (flightradar24)..."
        _FR24_PKG=$(mktemp -d)
        if sudo -u "$AUR_USER" bash -c "cd '$_FR24_PKG' && $AUR_HELPER -G flightradar24 --getpkgbuild" 2>/dev/null \
            && sudo -u "$AUR_USER" bash -c "cd '$_FR24_PKG/flightradar24' && makepkg --noconfirm --skipchecksums --nodeps" 2>/dev/null; then
            _PKG_FILE=$(ls "$_FR24_PKG"/flightradar24/flightradar24-*.pkg.tar.zst 2>/dev/null | head -1)
            if [ -n "$_PKG_FILE" ]; then
                sudo pacman -U "$_PKG_FILE" --nodeps --nodeps --noconfirm \
                    && echo "  ✓ fr24feed installed" \
                    || echo "  ⚠ Could not install fr24feed package"
            else
                echo "  ⚠ fr24feed package file not found after build"
            fi
        else
            echo "  ⚠ Could not build fr24feed from AUR"
            echo "    Manual: $AUR_HELPER -G flightradar24 && cd flightradar24 && makepkg -si --nodeps"
        fi
        rm -rf "$_FR24_PKG"
    else
        echo "  ⚠ No AUR helper found — cannot install fr24feed"
        echo "    Install yay/paru, then: yay -G flightradar24 && cd flightradar24 && makepkg -si --nodeps"
    fi

    # ── dump1090 user and rtlsdr group membership ──
    id dump1090 &>/dev/null || sudo useradd -r -s /sbin/nologin -d /var/lib/dump1090-fa dump1090
    sudo usermod -aG rtlsdr dump1090 2>/dev/null || true
    sudo mkdir -p /var/lib/dump1090-fa
    sudo chown dump1090:dump1090 /var/lib/dump1090-fa 2>/dev/null || true

    # ── lighttpd config for dump1090-fa on port 30080 ──
    sudo mkdir -p /etc/dump1090-fa
    if [ ! -f /etc/dump1090-fa/lighttpd.conf ]; then
        sudo tee /etc/dump1090-fa/lighttpd.conf > /dev/null << LIGHTTPD_EOF
server.port = $DUMP1090_PORT
server.bind = "0.0.0.0"
server.document-root = "/usr/share/dump1090-fa/html"
server.pid-file = "/run/dump1090-fa/lighttpd.pid"
server.errorlog = "/var/log/dump1090-fa-lighttpd.log"
server.modules = ( "mod_alias", "mod_setenv", "mod_staticfile", "mod_dirlisting" )
index-file.names = ( "index.html" )
alias.url = ( "/data/" => "/run/dump1090-fa/" )
\$HTTP["url"] =~ "^/data/.*\\.json\$" {
    setenv.set-response-header = ( "Access-Control-Allow-Origin" => "*" )
}
mimetype.assign = (
    ".html" => "text/html", ".js" => "application/javascript",
    ".css"  => "text/css",  ".json" => "application/json",
    ".png"  => "image/png", ".gif" => "image/gif", ".ico" => "image/x-icon"
)
LIGHTTPD_EOF
        echo "  ✓ lighttpd config written for port $DUMP1090_PORT"
    else
        echo "  ✓ lighttpd config already exists"
    fi

    # ── systemd service: dump1090-fa decoder ──
    if [ ! -f /etc/systemd/system/dump1090-fa.service ]; then
        sudo tee /etc/systemd/system/dump1090-fa.service > /dev/null << SVCEOF
[Unit]
Description=dump1090-fa ADS-B receiver
After=network.target

[Service]
User=dump1090
Group=rtlsdr
RuntimeDirectory=dump1090-fa
RuntimeDirectoryMode=0755
ExecStart=/usr/bin/dump1090-fa --device-type rtlsdr --net --net-ro-port 30002 --net-sbs-port 30003 --net-bi-port 30004 --write-json /run/dump1090-fa --quiet
Type=simple
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
SVCEOF
        echo "  ✓ dump1090-fa.service created"
    fi

    # ── systemd service: dump1090-fa web (lighttpd) ──
    if [ ! -f /etc/systemd/system/dump1090-fa-web.service ]; then
        sudo tee /etc/systemd/system/dump1090-fa-web.service > /dev/null << WEBSVCEOF
[Unit]
Description=dump1090-fa web interface (lighttpd on port $DUMP1090_PORT)
After=dump1090-fa.service
Requires=dump1090-fa.service

[Service]
Type=forking
PIDFile=/run/dump1090-fa/lighttpd.pid
ExecStart=/usr/bin/lighttpd -f /etc/dump1090-fa/lighttpd.conf
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
WEBSVCEOF
        echo "  ✓ dump1090-fa-web.service created"
    fi

else
    # Debian/Ubuntu/Raspberry Pi — use FlightAware apt repo for dump1090-fa
    # and FlightRadar24 apt repo for fr24feed

    # dump1090-fa via FlightAware piaware apt repository
    if command -v dump1090-fa &>/dev/null; then
        echo "  ✓ dump1090-fa already installed"
    else
        echo "  Adding FlightAware apt repository and installing dump1090-fa..."
        FA_DEB_URL="https://flightaware.com/adsb/piaware/files/packages/pool/piaware/p/piaware-support"
        FA_DEB="piaware-support_10.0_all.deb"
        if curl -fsSL "${FA_DEB_URL}/${FA_DEB}" -o "/tmp/${FA_DEB}" 2>/dev/null; then
            if sudo dpkg -i "/tmp/${FA_DEB}" 2>/dev/null && sudo apt-get install -y dump1090-fa 2>/dev/null; then
                echo "  ✓ dump1090-fa installed"
            else
                echo "  ⚠ Could not install dump1090-fa via FlightAware repo"
                echo "    Manual install: https://flightaware.com/adsb/piaware/install"
            fi
            rm -f "/tmp/${FA_DEB}"
        else
            echo "  ⚠ Could not download FlightAware apt package"
            echo "    Manual install: https://flightaware.com/adsb/piaware/install"
        fi
    fi

    # Configure dump1090-fa HTTP port to avoid conflict with gateway on 8080
    DUMP1090_DEFAULT="/etc/default/dump1090-fa"
    if [ -f "$DUMP1090_DEFAULT" ]; then
        if grep -q "net-http-port" "$DUMP1090_DEFAULT"; then
            sudo sed -i "s/--net-http-port [0-9]*/--net-http-port $DUMP1090_PORT/" "$DUMP1090_DEFAULT" \
                && echo "  ✓ dump1090-fa HTTP port updated to $DUMP1090_PORT" \
                || echo "  ⚠ Could not update HTTP port in $DUMP1090_DEFAULT"
        else
            # Append http port to NET_OPTIONS line, or add it
            if grep -q "NET_OPTIONS" "$DUMP1090_DEFAULT"; then
                sudo sed -i "s/NET_OPTIONS=\"\(.*\)\"/NET_OPTIONS=\"\1 --net-http-port $DUMP1090_PORT\"/" "$DUMP1090_DEFAULT" \
                    && echo "  ✓ dump1090-fa HTTP port set to $DUMP1090_PORT" \
                    || echo "  ⚠ Could not set HTTP port in $DUMP1090_DEFAULT — add --net-http-port $DUMP1090_PORT to NET_OPTIONS manually"
            else
                echo "NET_OPTIONS=\"--net --net-http-port $DUMP1090_PORT --net-ro-port 30002 --net-sbs-port 30003 --net-bi-port 30004,30104\"" \
                    | sudo tee -a "$DUMP1090_DEFAULT" > /dev/null \
                    && echo "  ✓ dump1090-fa HTTP port set to $DUMP1090_PORT" \
                    || echo "  ⚠ Could not write to $DUMP1090_DEFAULT"
            fi
        fi
    else
        echo "  ⚠ $DUMP1090_DEFAULT not found — configure dump1090-fa HTTP port to $DUMP1090_PORT manually"
    fi

    # fr24feed via FlightRadar24 apt repository
    if command -v fr24feed &>/dev/null; then
        echo "  ✓ fr24feed already installed"
    else
        echo "  Adding FlightRadar24 apt repository and installing fr24feed..."
        curl -s https://repo-feed.flightradar24.com/flightradar24.key \
            | sudo gpg --dearmor -o /usr/share/keyrings/flightradar24.gpg 2>/dev/null
        echo "deb [signed-by=/usr/share/keyrings/flightradar24.gpg] https://repo-feed.flightradar24.com rpi-stable main" \
            | sudo tee /etc/apt/sources.list.d/fr24feed.list > /dev/null
        if sudo apt-get update -qq 2>/dev/null && sudo apt-get install -y fr24feed 2>/dev/null; then
            echo "  ✓ fr24feed installed"
        else
            echo "  ⚠ Could not install fr24feed from apt"
            echo "    Manual install: https://www.flightradar24.com/share-your-data"
        fi
    fi
fi

# Enable and start dump1090-fa service
if systemctl list-unit-files dump1090-fa.service &>/dev/null 2>&1; then
    sudo systemctl enable dump1090-fa.service 2>/dev/null \
        && echo "  ✓ dump1090-fa.service enabled (starts on boot)" \
        || echo "  ⚠ Could not enable dump1090-fa.service"
    sudo systemctl restart dump1090-fa.service 2>/dev/null \
        && echo "  ✓ dump1090-fa started" \
        || echo "  ⚠ Could not start dump1090-fa.service — check: journalctl -u dump1090-fa -n 20"
else
    echo "  ⚠ dump1090-fa.service not found — install dump1090-fa first"
fi

# fr24feed requires interactive account signup — print instructions
echo ""
echo "  ── FlightRadar24 signup (run once to activate feeding) ──────────────"
echo "  fr24feed is installed but needs your FR24 account credentials."
echo "  Run this command and follow the prompts:"
echo "    sudo fr24feed --signup"
echo "  Then enable the service:"
echo "    sudo systemctl enable --now fr24feed"
echo "  ─────────────────────────────────────────────────────────────────────"
echo ""
echo "  To enable ADS-B in the gateway set in gateway_config.txt:"
echo "    ENABLE_ADSB = true"
echo "    ADSB_PORT   = $DUMP1090_PORT"

set -e
echo

# ── 9. Mumble GUI client ─────────────────────────────────────
echo "[ 9/16 ] Installing Mumble client..."
set +e
if [ "$DISTRO" = "arch" ]; then
    sudo pacman -S --noconfirm --needed mumble 2>/dev/null
else
    sudo apt-get install -y mumble 2>/dev/null
fi
if [ $? -eq 0 ]; then
    echo "  ✓ Mumble client installed"
else
    echo "  ⚠ Could not install mumble — install manually"
fi
set -e
echo

# ── 10. Mumble server (murmurd) ──────────────────────────────
echo "[ 10/16 ] Installing Mumble server (optional — for local server instances)..."
set +e
if [ "$DISTRO" = "arch" ]; then
    if sudo pacman -S --noconfirm --needed mumble-server 2>/dev/null; then
        echo "  ✓ mumble-server installed"
        # Create the _mumble-server system user and directories
        sudo systemd-sysusers /usr/lib/sysusers.d/mumble-server.conf 2>/dev/null || true
        sudo systemd-tmpfiles --create /usr/lib/tmpfiles.d/mumble-server.conf 2>/dev/null || true
        # Disable the default mumble-server service — gateway manages its own instances
        sudo systemctl stop mumble-server.service 2>/dev/null || true
        sudo systemctl disable mumble-server.service 2>/dev/null || true
        echo "  ✓ Default mumble-server service disabled (gateway manages its own instances)"
    else
        echo "  ⚠ Could not install mumble-server — install manually if needed"
        echo "    This is optional: only needed if ENABLE_MUMBLE_SERVER_1/2 = true"
    fi
else
    if sudo apt-get install -y mumble-server 2>/dev/null; then
        echo "  ✓ mumble-server installed"
        # Disable the default mumble-server service — gateway manages its own instances
        sudo systemctl stop mumble-server.service 2>/dev/null || true
        sudo systemctl disable mumble-server.service 2>/dev/null || true
        echo "  ✓ Default mumble-server service disabled (gateway manages its own instances)"
    else
        echo "  ⚠ Could not install mumble-server — install manually if needed"
        echo "    This is optional: only needed if ENABLE_MUMBLE_SERVER_1/2 = true"
    fi
fi

# Ensure required directories exist with correct ownership
for MSDIR in /var/lib/mumble-server /var/log/mumble-server /var/run/mumble-server; do
    sudo mkdir -p "$MSDIR" 2>/dev/null || true
done
# Set ownership — Arch uses '_mumble-server', Debian uses 'mumble-server'
if id _mumble-server &>/dev/null; then
    MS_USER=_mumble-server
elif id mumble-server &>/dev/null; then
    MS_USER=mumble-server
else
    MS_USER=""
fi
if [ -n "$MS_USER" ]; then
    sudo chown "$MS_USER:$MS_USER" /var/lib/mumble-server /var/log/mumble-server /var/run/mumble-server 2>/dev/null || true
    echo "  ✓ Mumble server directories created (owned by $MS_USER)"
fi
set -e
echo

# ── 11. OpenSSL TLS compatibility (for older Mumble servers) ─
echo "[ 11/16 ] Configuring OpenSSL for TLS 1.0 compatibility..."
OPENSSL_CNF="/etc/ssl/openssl.cnf"
if [ -f "$OPENSSL_CNF" ]; then
    # Check if already patched
    if grep -q "MinProtocol = TLSv1" "$OPENSSL_CNF" 2>/dev/null; then
        echo "  ✓ OpenSSL TLS 1.0 compatibility already configured"
    else
        # Back up original
        sudo cp "$OPENSSL_CNF" "${OPENSSL_CNF}.bak"
        echo "  ✓ Backed up $OPENSSL_CNF to ${OPENSSL_CNF}.bak"

        # Add ssl_conf directive under [openssl_init] if not present
        if ! grep -q "^ssl_conf" "$OPENSSL_CNF" 2>/dev/null; then
            sudo sed -i '/^\[openssl_init\]/a ssl_conf = ssl_sect' "$OPENSSL_CNF"
        fi

        # Add [ssl_sect] and [system_default_sect] sections before [provider_sect]
        if ! grep -q "^\[ssl_sect\]" "$OPENSSL_CNF" 2>/dev/null; then
            sudo sed -i '/^\[provider_sect\]/i \[ssl_sect\]\nsystem_default = system_default_sect\n\n[system_default_sect]\nMinProtocol = TLSv1\nCipherString = DEFAULT:@SECLEVEL=0\n' "$OPENSSL_CNF"
        fi

        echo "  ✓ OpenSSL patched: TLS 1.0 + SECLEVEL=0 (needed for older Mumble servers)"
    fi
else
    echo "  ⚠ $OPENSSL_CNF not found — skipping TLS compatibility patch"
fi
echo

# ── 12. Gateway configuration ────────────────────────────────
echo "[ 12/16 ] Setting up configuration..."

CONFIG_DEST="$GATEWAY_DIR/gateway_config.txt"
CONFIG_SRC="$GATEWAY_DIR/examples/gateway_config.txt"

if [ ! -f "$CONFIG_DEST" ]; then
    if [ -f "$CONFIG_SRC" ]; then
        cp "$CONFIG_SRC" "$CONFIG_DEST"
        echo "  ✓ Created gateway_config.txt from example"
    else
        echo "  ⚠ Example config not found — you will need to create gateway_config.txt manually"
    fi
else
    echo "  ✓ gateway_config.txt already exists (not overwritten)"
fi

# Create audio directory for announcements
mkdir -p "$GATEWAY_DIR/audio"
echo "  ✓ audio/ directory ready (place announcement files here)"
echo

# ── 13. Make scripts executable ──────────────────────────────
echo "[ 13/16 ] Setting permissions..."
chmod +x "$GATEWAY_DIR/radio_gateway.py" 2>/dev/null || true
chmod +x "$GATEWAY_DIR/scripts/"*.sh 2>/dev/null || true
chmod +x "$GATEWAY_DIR/scripts/install.sh" 2>/dev/null || true
echo "  ✓ Scripts are executable"
echo

# ── 14. Systemd service ──────────────────────────────────────
echo "[ 14/16 ] Installing systemd service..."
ACTUAL_USER=${SUDO_USER:-$USER}
ACTUAL_HOME=$(eval echo "~$ACTUAL_USER")
ACTUAL_UID=$(id -u "$ACTUAL_USER")
SYSTEMCTL_BIN=$(command -v systemctl 2>/dev/null || echo /usr/bin/systemctl)

SERVICE_DEST="/etc/systemd/system/radio-gateway.service"
SERVICE_TEMPLATE="$SCRIPT_DIR/radio-gateway.service.template"
if [ -f "$SERVICE_TEMPLATE" ]; then
    sed -e "s|__USER__|$ACTUAL_USER|g" \
        -e "s|__GATEWAY_DIR__|$GATEWAY_DIR|g" \
        -e "s|__HOME__|$ACTUAL_HOME|g" \
        -e "s|__UID__|$ACTUAL_UID|g" \
        "$SERVICE_TEMPLATE" | sudo tee "$SERVICE_DEST" > /dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable radio-gateway.service 2>/dev/null || true
    echo "  ✓ radio-gateway.service installed and enabled"
    echo "    Start:   sudo systemctl start radio-gateway"
    echo "    Stop:    sudo systemctl stop radio-gateway"
    echo "    Restart: sudo systemctl restart radio-gateway"
    echo "    Logs:    journalctl -u radio-gateway -f"
else
    echo "  ⚠ Service template not found ($SERVICE_TEMPLATE) — skipping"
fi

# Install power-save service — sets schedutil governor + USB autosuspend
# on safely-suspendable devices (GPS dongle, unused RTL2838). Matches by
# VID:PID so port-swaps don't break it.
PS_SERVICE_SRC="$SCRIPT_DIR/radio-gateway-powersave.service"
PS_SERVICE_DEST="/etc/systemd/system/radio-gateway-powersave.service"
if [ -f "$PS_SERVICE_SRC" ]; then
    sudo cp "$PS_SERVICE_SRC" "$PS_SERVICE_DEST"
    sudo systemctl daemon-reload
    sudo systemctl enable radio-gateway-powersave.service 2>/dev/null || true
    sudo systemctl restart radio-gateway-powersave.service 2>/dev/null || true
    echo "  ✓ radio-gateway-powersave.service installed and enabled"
fi

# Install backup service + timer — pushes operational docs + state files to
# gdrive every 6 hours (only if rclone gdrive remote is configured).
BK_SVC_SRC="$SCRIPT_DIR/radio-gateway-backup.service"
BK_TIM_SRC="$SCRIPT_DIR/radio-gateway-backup.timer"
if [ -f "$BK_SVC_SRC" ] && [ -f "$BK_TIM_SRC" ]; then
    sudo cp "$BK_SVC_SRC" /etc/systemd/system/radio-gateway-backup.service
    sudo cp "$BK_TIM_SRC" /etc/systemd/system/radio-gateway-backup.timer
    sudo systemctl daemon-reload
    if rclone listremotes 2>/dev/null | grep -q '^gdrive:'; then
        sudo systemctl enable --now radio-gateway-backup.timer 2>/dev/null || true
        echo "  ✓ radio-gateway-backup.timer installed and active (every 6h)"
    else
        echo "  ⚠ radio-gateway-backup.timer installed but NOT enabled (no rclone gdrive: remote configured)"
    fi
fi

# Passwordless sudo for systemctl start/stop/restart (needed by desktop shortcuts)
SUDOERS_GW="/etc/sudoers.d/radio-gateway"
printf '%s ALL=(ALL) NOPASSWD: %s start radio-gateway.service\n' \
    "$ACTUAL_USER" "$SYSTEMCTL_BIN" > /tmp/_sudoers_gw
printf '%s ALL=(ALL) NOPASSWD: %s stop radio-gateway.service\n' \
    "$ACTUAL_USER" "$SYSTEMCTL_BIN" >> /tmp/_sudoers_gw
printf '%s ALL=(ALL) NOPASSWD: %s restart radio-gateway.service\n' \
    "$ACTUAL_USER" "$SYSTEMCTL_BIN" >> /tmp/_sudoers_gw
REBOOT_BIN="$(command -v reboot 2>/dev/null || echo /sbin/reboot)"
printf '%s ALL=(ALL) NOPASSWD: %s\n' \
    "$ACTUAL_USER" "$REBOOT_BIN" >> /tmp/_sudoers_gw
if visudo -cf /tmp/_sudoers_gw > /dev/null 2>&1; then
    sudo cp /tmp/_sudoers_gw "$SUDOERS_GW"
    sudo chmod 440 "$SUDOERS_GW"
    echo "  ✓ Passwordless sudo configured for gateway service commands"
else
    echo "  ⚠ Could not validate sudoers rule — desktop shortcuts will prompt for password"
fi
rm -f /tmp/_sudoers_gw
echo

# ── 15. Desktop shortcuts ────────────────────────────────────
echo "[ 15/16 ] Creating desktop shortcuts..."
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [ -d "$DESKTOP_DIR" ] || mkdir -p "$DESKTOP_DIR" 2>/dev/null; then
    # Remove old manual-launch shortcut (replaced by systemd service shortcuts)
    rm -f "$DESKTOP_DIR/radio-gateway.desktop" 2>/dev/null

    SHORTCUTS_OK=0
    for tmpl in gateway-start gateway-stop gateway-restart; do
        SRC="$SCRIPT_DIR/${tmpl}.desktop.template"
        DEST="$DESKTOP_DIR/${tmpl}.desktop"
        if [ -f "$SRC" ]; then
            cp "$SRC" "$DEST"
            chmod +x "$DEST"
            SHORTCUTS_OK=$((SHORTCUTS_OK + 1))
        fi
    done

    if [ $SHORTCUTS_OK -eq 3 ]; then
        echo "  ✓ Desktop shortcuts created:"
        echo "    Gateway Start   — start the service"
        echo "    Gateway Stop    — stop the service"
        echo "    Gateway Restart — restart the service"
    else
        echo "  ⚠ Some shortcut templates missing ($SHORTCUTS_OK/3 created)"
    fi
else
    echo "  ⚠ Desktop directory not found (skipping shortcuts)"
fi
echo

# ── 16. Observability stack (Prometheus + Grafana) ───────────
# Local-only TSDB + dashboard. Scrapes the gateway's /metrics endpoint,
# stores 30 days of history, exposes the Radio Gateway dashboard at
# http://localhost:3000 (admin / radio). Native packages on Arch;
# best-effort on Debian/Ubuntu — Grafana's own repo is required there.
echo "[ 16/16 ] Installing observability stack (Prometheus + Grafana)..."
_obs_ok=true
if [ "$DISTRO" = "arch" ]; then
    sudo pacman -S --noconfirm --needed prometheus grafana \
        || { echo "  ⚠ pacman failed to install prometheus/grafana — observability stack skipped"; _obs_ok=false; }
else
    # Debian/Ubuntu: prometheus is in main; grafana needs the upstream repo.
    sudo apt-get install -y prometheus 2>/dev/null \
        || { echo "  ⚠ apt install prometheus failed"; _obs_ok=false; }
    if ! command -v grafana-server >/dev/null && ! command -v grafana >/dev/null; then
        set +e
        if curl -fsSL https://apt.grafana.com/gpg.key | sudo tee /usr/share/keyrings/grafana.gpg >/dev/null 2>&1 \
           && echo "deb [signed-by=/usr/share/keyrings/grafana.gpg] https://apt.grafana.com stable main" | sudo tee /etc/apt/sources.list.d/grafana.list >/dev/null 2>&1 \
           && sudo apt-get update -qq 2>/dev/null \
           && sudo apt-get install -y grafana 2>/dev/null; then
            echo "  ✓ grafana installed (upstream repo)"
        else
            echo "  ⚠ grafana install failed — skipping observability stack"
            _obs_ok=false
        fi
        set -e
    fi
fi

if [ "$_obs_ok" = "true" ]; then
    # Prometheus config — scrape localhost:8080/metrics every 15s
    sudo install -m 644 "$GATEWAY_DIR/docs/prometheus/prometheus.yml" /etc/prometheus/prometheus.yml \
        && sudo chown prometheus:prometheus /etc/prometheus/prometheus.yml 2>/dev/null || true
    # Prometheus subpath for same-origin reverse proxy from the gateway.
    # The native systemd unit reads PROMETHEUS_ARGS from /etc/conf.d/prometheus.
    if [ -f /etc/conf.d/prometheus ] || [ -d /etc/conf.d ]; then
        sudo mkdir -p /etc/conf.d
        # NOTE: --web.external-url is deliberately NOT set. If it bakes in
        # an absolute host (e.g. localhost:9090), the Prometheus SPA fires
        # CORS-blocked XHRs when reached via gateway:8080, Tailscale, or
        # the CF tunnel. --web.route-prefix alone is enough — the UI uses
        # relative paths.
        echo 'PROMETHEUS_ARGS="--web.route-prefix=/prometheus"' \
            | sudo tee /etc/conf.d/prometheus >/dev/null
    fi
    # Grafana provisioning (Arch + Debian both ship grafana with
    # provisioning rooted at /var/lib/grafana/conf/provisioning on Arch
    # and /etc/grafana/provisioning on Debian — handle both.)
    if [ -d /etc/grafana/provisioning ]; then
        _gf_prov=/etc/grafana/provisioning
        _gf_dash=/var/lib/grafana/dashboards
    else
        _gf_prov=/var/lib/grafana/conf/provisioning
        _gf_dash=/var/lib/grafana/dashboards
    fi
    sudo install -d -o grafana -g grafana "$_gf_prov/datasources" "$_gf_prov/dashboards" "$_gf_dash"
    sudo install -m 644 -o grafana -g grafana "$GATEWAY_DIR/docs/grafana/provisioning/datasources/prometheus.yml" "$_gf_prov/datasources/"
    sudo install -m 644 -o grafana -g grafana "$GATEWAY_DIR/docs/grafana/provisioning/dashboards/dashboards.yml" "$_gf_prov/dashboards/"
    sudo install -m 644 -o grafana -g grafana "$GATEWAY_DIR/docs/grafana/dashboards/radio-gateway.json" "$_gf_dash/"
    # Default admin password — change later via Grafana UI if exposed beyond LAN.
    _gf_ini=/etc/grafana.ini
    [ -f /etc/grafana/grafana.ini ] && _gf_ini=/etc/grafana/grafana.ini
    if [ -f "$_gf_ini" ] && ! sudo grep -q "^admin_password = radio" "$_gf_ini"; then
        sudo sed -i 's/^;\?admin_password = .*/admin_password = radio/' "$_gf_ini"
    fi
    # Allow iframe embedding so the gateway's /grafana page can host the
    # dashboard inline. Enable anonymous Viewer so the iframe doesn't prompt
    # for login. Safe because Grafana is bound to localhost-reachable routes
    # only and the data it shows is the same /metrics already exposed.
    if [ -f "$_gf_ini" ]; then
        sudo sed -i 's/^;\?allow_embedding = .*/allow_embedding = true/' "$_gf_ini"
        sudo sed -i '/^\[auth.anonymous\]/,/^\[/{s/^;\?enabled = false/enabled = true/}' "$_gf_ini"
        # Serve Grafana under /grafana/ so the gateway can reverse-proxy it
        # from the same origin (works over CF tunnel, Tailscale, LAN, all
        # without an extra port mapping).
        sudo sed -i 's|^;\?root_url = .*|root_url = %(protocol)s://%(domain)s/grafana/|' "$_gf_ini"
        sudo sed -i 's|^;\?serve_from_sub_path = .*|serve_from_sub_path = true|' "$_gf_ini"
    fi
    sudo systemctl enable --now prometheus grafana 2>&1 | grep -v "Created symlink" || true
    echo "  ✓ Prometheus on :9090, Grafana on :3000 (admin / radio)"
fi
echo

# ── Start the gateway service ─────────────────────────────────
echo "Starting radio-gateway service..."
if sudo systemctl start radio-gateway.service 2>/dev/null; then
    sleep 2
    if systemctl is-active --quiet radio-gateway.service; then
        echo "  ✓ radio-gateway is running"
    else
        echo "  ⚠ radio-gateway started but may have exited — check: journalctl -u radio-gateway -n 50"
    fi
else
    echo "  ⚠ Could not start radio-gateway — check: journalctl -u radio-gateway -n 50"
fi
echo

# ── Post-install health check ────────────────────────────────
# Surface the most common "why won't it start?" problems before the user
# sees a mile of NEXT STEPS. Each check is a one-liner with a clear
# pass/fail/warn indicator. No hard exits — this is informational.
echo "============================================================"
echo "Post-install health check"
echo "============================================================"
_hc_pass() { echo "  ✓ $*"; }
_hc_warn() { echo "  ⚠ $*"; }
_hc_fail() { echo "  ✗ $*"; }

# ALSA loopback module
if lsmod 2>/dev/null | grep -q '^snd_aloop'; then
    _hc_pass "snd-aloop kernel module loaded"
else
    _hc_warn "snd-aloop NOT currently loaded — reboot or run: sudo modprobe snd-aloop"
fi

# rtl_airband: the gateway needs the patched build (rate_match) for clean SDR audio
if "$GATEWAY_DIR/tools/rtl_airband/build.sh" --check 2>/dev/null; then
    _hc_pass "patched rtl_airband (rate_match) at /usr/local/bin/rtl_airband"
elif command -v rtl_airband &>/dev/null; then
    _hc_warn "rtl_airband is the stock build (no rate_match) — SDR audio drops 43 ms every few minutes; run: tools/rtl_airband/build.sh"
fi

# Audio group membership — takes effect on next login
_TARGET_USER=${SUDO_USER:-$USER}
if id -nG "$_TARGET_USER" 2>/dev/null | grep -qw audio; then
    _hc_pass "$_TARGET_USER is in the 'audio' group"
else
    _hc_warn "$_TARGET_USER NOT in 'audio' group — log out and back in before starting"
fi

# USB devices (symlinks + autodetected)
echo "  USB / serial devices detected:"
for _dev in /dev/kv4p /dev/gps /dev/relay_radio /dev/relay_charger /dev/relay_ptt /dev/ttyACM0 /dev/ttyACM1; do
    [ -e "$_dev" ] && echo "      $_dev  ->  $(readlink -f "$_dev" 2>/dev/null || echo "(direct)")"
done

# gateway_config.txt exists and has non-empty required fields
if [ -f "$GATEWAY_DIR/gateway_config.txt" ]; then
    _hc_pass "gateway_config.txt exists at $GATEWAY_DIR/gateway_config.txt"
    _mumble_srv=$(grep -E '^\s*MUMBLE_SERVER\s*=' "$GATEWAY_DIR/gateway_config.txt" | head -1 | cut -d= -f2- | sed 's/^\s*//;s/\s*$//')
    _mumble_pw=$(grep -E '^\s*MUMBLE_PASSWORD\s*=' "$GATEWAY_DIR/gateway_config.txt" | head -1 | cut -d= -f2- | sed 's/^\s*//;s/\s*$//')
    if [ -z "$_mumble_srv" ] || [ "$_mumble_srv" = "your.mumble.server" ]; then
        _hc_warn "MUMBLE_SERVER is unset or still a placeholder — edit gateway_config.txt"
    fi
    if [ -z "$_mumble_pw" ]; then
        _hc_warn "MUMBLE_PASSWORD is empty — set it if your server requires one"
    fi
    if ! grep -qE '^\s*EMAIL_APP_PASSWORD\s*=\s*[^#[:space:]]+' "$GATEWAY_DIR/gateway_config.txt"; then
        _hc_warn "EMAIL_APP_PASSWORD not set — stream, fleet-manager and keyword alerts are emailed, so they will NOT be sent"
    fi
    # Streaming config sanity. These two mistakes are silent at runtime: the
    # encoder just clamps or the feed goes mono, and nothing logs an error.
    _cfg_get() {
        grep -E "^\s*$1\s*=" "$GATEWAY_DIR/gateway_config.txt" 2>/dev/null \
            | head -1 | cut -d= -f2- | sed 's/#.*//; s/^\s*//; s/\s*$//'
    }
    if [ "$(_cfg_get ENABLE_STREAM_OUTPUT)" = "true" ]; then
        _srate=$(_cfg_get STREAM_SAMPLE_RATE)
        _brate=$(_cfg_get STREAM_BITRATE)
        _dual=$(_cfg_get STREAM_DUAL_CHANNEL)
        if [ -n "$_srate" ] && [ "$_srate" -ge 32000 ] 2>/dev/null; then
            _hc_warn "STREAM_SAMPLE_RATE=$_srate is >= 32000 — MPEG-1 Layer III has a"
            _hc_warn "  32 kbps floor, so STREAM_BITRATE will be silently ignored."
            _hc_warn "  Use 22050 for a 16 kbps-per-scanner Broadcastify feed."
        fi
        if [ "$_dual" = "true" ] && [ -n "$_brate" ] && [ "$_brate" != "32" ]; then
            _hc_warn "STREAM_DUAL_CHANNEL=true but STREAM_BITRATE=$_brate — a dual feed"
            _hc_warn "  needs 32 (16k per scanner). Broadcastify must also have the"
            _hc_warn "  feed provisioned for two sources."
        elif [ "$_dual" = "false" ] && [ -n "$_brate" ] && [ "$_brate" != "16" ]; then
            _hc_warn "STREAM_DUAL_CHANNEL=false but STREAM_BITRATE=$_brate — a mono feed"
            _hc_warn "  should be 16."
        fi
        if [ -z "$(_cfg_get STREAM_PASSWORD)" ] \
                || [ "$(_cfg_get STREAM_PASSWORD)" = "your_feed_password" ]; then
            _hc_warn "STREAM_PASSWORD is unset or still the placeholder"
        fi
    fi
    # Transcription needs an engine actually importable, or the feature is a
    # dead switch. Which engine depends on TRANSCRIBE_MODEL.
    if [ "$(_cfg_get ENABLE_TRANSCRIPTION)" = "true" ]; then
        _tmodel=$(_cfg_get TRANSCRIBE_MODEL)
        case "$_tmodel" in
            moonshine2/*)
                python3 -c "import moonshine_voice" 2>/dev/null \
                    && _hc_pass "moonshine-voice importable (TRANSCRIBE_MODEL=$_tmodel)" \
                    || _hc_fail "TRANSCRIBE_MODEL=$_tmodel needs moonshine-voice — pip install --break-system-packages moonshine-voice"
                ;;
            *)
                # Unset, parakeet/*, or a removed key (which falls back to Parakeet).
                python3 -c "import onnx_asr, huggingface_hub" 2>/dev/null \
                    && _hc_pass "onnx-asr importable (TRANSCRIBE_MODEL=${_tmodel:-parakeet/tdt-0.6b-v2})" \
                    || _hc_fail "TRANSCRIBE_MODEL=${_tmodel:-parakeet/tdt-0.6b-v2} needs onnx-asr — pip install --break-system-packages 'onnx-asr[cpu,hub]'"
                ;;
        esac
    fi
else
    _hc_fail "gateway_config.txt is missing — copy from examples/gateway_config.txt"
fi

# Neural denoise model (DPDFNet 8 kHz) is vendored in the repo, not
# downloaded — a missing file means a partial checkout.
if [ -f "$GATEWAY_DIR/tools/models/dpdfnet/dpdfnet2_8khz.onnx" ]; then
    _hc_pass "DPDFNet 8 kHz denoise model present"
else
    _hc_warn "tools/models/dpdfnet/dpdfnet2_8khz.onnx missing — bus denoise (D) will pass audio through dry"
fi

# Web UI assets — v4.2.0 split the dashboard into sub-pages. A partial deploy
# (rsync with a stale exclude, half-copied tree) shows up as a 404 sub-page
# rather than an error, so claim the files explicitly.
_missing_pages=""
for _pg in dashboard.html dash.css dash.js dash_endpoints.html \
           dash_services.html dash_operate.html routing.html routing.js; do
    [ -f "$GATEWAY_DIR/web_pages/$_pg" ] || _missing_pages="$_missing_pages $_pg"
done
if [ -z "$_missing_pages" ]; then
    _hc_pass "web UI assets present (dashboard sub-pages + routing)"
else
    _hc_fail "web_pages missing:$_missing_pages — incomplete deploy"
fi

# Claim the core binaries a running gateway will reach for
echo "  Runtime binaries:"
for _bin in ffmpeg lame pactl parec direwolf pat rclone cloudflared; do
    if command -v "$_bin" &>/dev/null; then
        printf "      ✓ %s\n" "$_bin"
    else
        printf "      ⚠ %s  (missing — install only if you use the related feature)\n" "$_bin"
    fi
done

# Python imports — quick smoke test so missing pip packages surface here
echo "  Python imports:"
for _mod in numpy scipy pyaudio soundfile serial opuslib psutil mcp prometheus_client; do
    if python3 -c "import $_mod" 2>/dev/null; then
        printf "      ✓ %s\n" "$_mod"
    else
        printf "      ✗ %s  (install: pip install %s)\n" "$_mod" "$_mod"
    fi
done
if ! python3 -c "import pymumble_py3" 2>/dev/null && ! python3 -c "import pymumble" 2>/dev/null; then
    _hc_fail "pymumble not importable — gateway cannot connect to Mumble"
fi
# metrics.py is imported inside try/except everywhere, so a missing
# prometheus-client shows up as silently absent instrumentation and a 500 on
# /metrics rather than an error. Claim it explicitly.
if python3 -c "import metrics" 2>/dev/null; then
    _hc_pass "metrics module imports — /metrics and Grafana will have data"
else
    _hc_fail "metrics module does NOT import — instrumentation is dead and"
    _hc_fail "  /metrics will 500 (the Grafana dashboard will be empty)"
fi

# requirements.txt vs install.sh drift. The installer does not read
# requirements.txt, so the two hand-maintained lists can diverge — that is how
# faster-whisper and prometheus-client both went missing.
if [ -f "$GATEWAY_DIR/tools/check_deps_drift.py" ]; then
    if python3 "$GATEWAY_DIR/tools/check_deps_drift.py" >/dev/null 2>&1; then
        _hc_pass "requirements.txt and install.sh agree (no dependency drift)"
    else
        _hc_warn "requirements.txt and install.sh have drifted — run:"
        _hc_warn "  python3 tools/check_deps_drift.py"
    fi
fi

# Observability stack
if systemctl is-active --quiet prometheus 2>/dev/null; then
    _hc_pass "prometheus is active on :9090"
else
    _hc_warn "prometheus is not running — observability disabled"
fi
if systemctl is-active --quiet grafana 2>/dev/null; then
    _hc_pass "grafana is active on :3000 (admin / radio)"
else
    _hc_warn "grafana is not running — dashboard unavailable"
fi

echo "============================================================"
echo

# ── Summary ──────────────────────────────────────────────────
echo "============================================================"
echo "Installation complete!"
echo "============================================================"
echo
echo "NEXT STEPS:"
echo
echo "  (Full walkthrough: see INSTALL.md in the repo root —"
echo "   covers credential acquisition, troubleshooting, and per-feature setup.)"
echo
echo "  1. Edit gateway_config.txt:"
echo "       MUMBLE_SERVER   = your.mumble.server"
echo "       MUMBLE_PORT     = 64738"
echo "       MUMBLE_USERNAME = RadioGateway"
echo
echo "  2. If using Broadcastify streaming, edit gateway_config.txt (NOT darkice.cfg):"
echo "       ENABLE_STREAM_OUTPUT = true"
echo "       STREAM_SERVER        = audio<N>.broadcastify.com"
echo "       STREAM_PORT          = 80"
echo "       STREAM_MOUNT         = /YOUR_MOUNT"
echo "       STREAM_PASSWORD      = YOUR_STREAM_PASSWORD"
echo "       STREAM_DUAL_CHANNEL  = true   (two scanners: sdr1->L, sdr2->R)"
echo "     The encoder runs in-process (PCM -> ffmpeg MP3 -> Icecast). There is no"
echo "     ALSA loopback and no darkice process in the default path."
echo
echo "  2b. Grafana dashboard:"
echo "       Open  http://localhost:3000  (admin / radio)"
echo "       Dashboard auto-provisioned: 'Radio Gateway'"
echo "       Change the admin password from the Grafana UI before exposing beyond LAN."
echo
echo "  3. Connect your AIOC USB device and/or KV4P HT"
echo "     (unplug and replug after install so udev rules take effect)"
echo "     KV4P HT will appear as /dev/kv4p (set KV4P_PORT = /dev/kv4p)"
echo
echo "  4. Log out and back in so audio group membership takes effect"
echo "     (needed for ALSA device access and realtime scheduling without sudo)"
echo
echo "  5. Start the gateway (use desktop shortcuts or systemctl):"
echo "       sudo systemctl start radio-gateway"
echo "     Or use the Gateway Start shortcut on your desktop"
echo
echo "SDR RECEIVER (optional — RSPduo / RTL-SDR via rtl_airband):"
echo "  The installer configured rtl_airband, SoapySDR, and PipeWire SDR sinks."
echo "  Set ENABLE_SDR = true and SDR_DEVICE_TYPE = sdrplay in gateway_config.txt"
echo "  Use the SDR Control page (http://<gateway-ip>:8080/sdr) to tune and manage"
echo "  Audio chain: RSPduo → SoapySDR → rtl_airband → PulseAudio → sdr_capture sink → gateway"
echo "  Verify SDR sinks: pw-cli list-objects | grep sdr_capture"
echo
echo "ADS-B AIRCRAFT TRACKING (optional — RTL-SDR + dump1090-fa + FlightRadar24):"
echo "  dump1090-fa is installed and configured on port $DUMP1090_PORT"
echo "  Enable in gateway_config.txt:"
echo "    ENABLE_ADSB = true"
echo "    ADSB_PORT   = $DUMP1090_PORT"
echo "  ADS-B map will appear as an 'ADS-B' tab in the gateway web UI"
echo "  To feed FlightRadar24, run: sudo fr24feed --signup"
echo "  then: sudo systemctl enable --now fr24feed"
echo "  Status: sudo systemctl status dump1090-fa fr24feed"
echo
echo "STREAMING — BROADCASTIFY / ICECAST (optional):"
echo "  Set ENABLE_STREAM_OUTPUT = true in gateway_config.txt and fill in the"
echo "  STREAM_* keys (server, port, mount, password). The gateway encodes and"
echo "  connects in-process: PCM -> ffmpeg MP3 -> Icecast HTTP SOURCE."
echo "  Dual-channel (two scanners) is on by default: STREAM_DUAL_CHANNEL = true"
echo "  routes sdr1 -> left and sdr2 -> right at STREAM_BITRATE = 32 (16k/scanner)."
echo "  Keep STREAM_SAMPLE_RATE below 32000 — MPEG-1 has a 32 kbps floor, so a"
echo "  16 kbps feed is only reachable via MPEG-2 rates (16/22.05/24 kHz)."
echo "  Route audio to the Broadcastify sinks on http://<gateway-ip>:8080/routing"
echo
echo "  LEGACY: darkice is installed but unused unless you set"
echo "  SUPERVISE_DARKICE = true, which makes the gateway supervise an external"
echo "  darkice process reading /etc/darkice.cfg. Leave it off for the normal path."
echo
echo "LOCAL MUMBLE SERVER (optional):"
echo "  Set ENABLE_MUMBLE_SERVER_1 = true in gateway_config.txt"
echo "  Configure port, password, and max users as needed"
echo "  The gateway will create and manage the server instance via systemd"
echo "  Firewall: sudo ufw allow 64738/tcp && sudo ufw allow 64738/udp"
echo
echo "WEB CONFIGURATION UI & LIVE DASHBOARD (optional):"
echo "  Set ENABLE_WEB_CONFIG = true in gateway_config.txt"
echo "  Config editor: http://<gateway-ip>:8080/"
echo "  Radio control:  http://<gateway-ip>:8080/radio"
echo "  SDR control:    http://<gateway-ip>:8080/sdr"
echo "  Log viewer:     http://<gateway-ip>:8080/logs"
echo "  Routing editor: http://<gateway-ip>:8080/routing"
echo "  Dashboard (v4.2.0 split it into four sub-pages):"
echo "      Overview   http://<gateway-ip>:8080/dashboard"
echo "      Endpoints  http://<gateway-ip>:8080/dashboard/endpoints"
echo "                 (link endpoints + transcribe-worker cards)"
echo "      Services   http://<gateway-ip>:8080/dashboard/services"
echo "                 (Broadcastify status and last error live here)"
echo "      Operate    http://<gateway-ip>:8080/dashboard/operate"
echo "  Web UI login is user / user: change WEB_CONFIG_USERNAME / WEB_CONFIG_PASSWORD"
echo "  Firewall: sudo ufw allow 8080/tcp"
echo
echo "EMAIL ALERTS (recommended):"
echo "  Stream outages, Fleet Manager reports and auto-fix notices, and transcription"
echo "  keyword hits are sent by email. Set in gateway_config.txt:"
echo "       ENABLE_EMAIL         = true"
echo "       EMAIL_ADDRESS        = <gmail address>"
echo "       EMAIL_APP_PASSWORD   = <16-char Gmail app password>"
echo "  Without these, alerts are logged as NOT SENT and nothing else notifies you."
echo
echo "DYNAMIC DNS (optional):"
echo "  Set ENABLE_DDNS = true in gateway_config.txt"
echo "  Configure DDNS_USERNAME, DDNS_PASSWORD, DDNS_HOSTNAME"
echo "  Updates on startup and then every DDNS_UPDATE_INTERVAL seconds"
echo
echo "DOCS:"
echo "  README.md                       — full documentation"
echo "  docs/TTS_TEXT_COMMANDS_GUIDE.md — Mumble text commands"
echo
