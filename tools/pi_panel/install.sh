#!/bin/sh
# Install the touchscreen panel on a Raspberry Pi desktop (run on the Pi, from a clone).
#   ./install.sh http://<gateway-host>:8080 [display-name]
# With a display name the Pi also joins the gateway as a display endpoint: it shows
# on the dashboard and takes its code updates from the gateway (link port 9700,
# or set LINK_PORT).
set -eu
url=${1:?usage: install.sh http://<gateway-host>:8080 [display-name]}
name=${2:-}
case $url in *[!A-Za-z0-9.:/_-]*) echo "unexpected characters in URL" >&2; exit 1;; esac
case $name in *[!A-Za-z0-9_-]*) echo "display name: letters, digits, - and _ only" >&2; exit 1;; esac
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

if [ -n "$name" ]; then
    root=$src/../..
    cp "$root/gateway_link.py" "$root/tools/link_endpoint.py" "$root/tools/log_shipper.py" \
       "$root/tools/display_link_plugin.py" "$root/tools/d75_link_plugin.py" \
       "$root/tools/remote_bt_proxy.py" "$dest/"
    host=${url#*://}
    host=${host%%[:/]*}
    mkdir -p "$HOME/.config/systemd/user"
    cat > "$HOME/.config/systemd/user/link-endpoint.service" <<EOF
[Unit]
Description=Radio gateway link endpoint (display)

[Service]
ExecStart=/usr/bin/python3 -u $dest/link_endpoint.py --server $host:${LINK_PORT:-9700} --name $name --plugin display
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF
    sudo loginctl enable-linger "$(id -un)"
    systemctl --user daemon-reload
    systemctl --user enable link-endpoint.service
    systemctl --user restart link-endpoint.service
    echo "Display endpoint '$name' started."
fi

echo "Installed. Open 'Radio panel' on the desktop, or log in again."
