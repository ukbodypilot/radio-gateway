#!/bin/sh
# Start the panel, or bring it back if it is already running (minimised).
cd "$(dirname "$0")" || exit 1
exec 9>/tmp/rgpanel.lock
if ! flock -n 9; then
    exec pkill -USR1 -f '^python3 rgpanel\.py'
fi
if [ -f gateway.env ]; then
    . ./gateway.env
    export GATEWAY
fi
exec python3 rgpanel.py > /tmp/rgpanel.log 2>&1
