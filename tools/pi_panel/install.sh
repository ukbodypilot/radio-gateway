#!/bin/sh
# Install the touchscreen panel on a Raspberry Pi desktop (run on the Pi, from a clone).
#   ./install.sh http://<gateway-host>:8080
set -eu
url=${1:?usage: install.sh http://<gateway-host>:8080}
case $url in *[!A-Za-z0-9.:/_-]*) echo "unexpected characters in URL" >&2; exit 1;; esac
src=$(cd "$(dirname "$0")" && pwd)
dest=$HOME/rgpanel

sudo apt-get install -y python3-tk ffmpeg pipewire-bin wireplumber wlrctl

mkdir -p "$dest" "$HOME/.fonts" "$HOME/.config/autostart" "$HOME/Desktop" "$HOME/.config/wf-panel-pi"
cp "$src/rgpanel.py" "$src/listen.py" "$src/run.sh" "$dest/"
chmod +x "$dest/run.sh"
echo "GATEWAY=${url%/}" > "$dest/gateway.env"

# The panel's fonts are the web UI's; without them it falls back to a system face.
for f in BarlowSemiCondensed-400 BarlowSemiCondensed-700 DSEG7Classic-Regular; do
    if [ -f "$src/../../web_pages/fonts/$f.woff2" ]; then
        cp "$src/../../web_pages/fonts/$f.woff2" "$HOME/.fonts/"
    fi
done
fc-cache -f

cat > "$dest/rgpanel.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Radio panel
Exec=$dest/run.sh
Icon=network-wireless
Terminal=false
EOF
cp "$dest/rgpanel.desktop" "$HOME/.config/autostart/"
cp "$dest/rgpanel.desktop" "$HOME/Desktop/"
chmod +x "$HOME/Desktop/rgpanel.desktop"

# Make room for the window list on a 480 px wide taskbar, unless it is already customised.
ini=$HOME/.config/wf-panel-pi/wf-panel-pi.ini
if [ ! -s "$ini" ] || cmp -s "$ini" "$src/wf-panel-pi.ini"; then
    cp "$src/wf-panel-pi.ini" "$ini"
else
    echo "Left your taskbar settings alone ($ini); see wf-panel-pi.ini for the compact version."
fi

echo "Installed. Open 'Radio panel' on the desktop, or log in again."
