#!/bin/bash
# ExecStartPre of radio-gateway.service: wait until PipeWire can be used.
# Always exits 0: the gateway is better off starting without it than not at all.

# At boot the sound server answers before all its devices have appeared, so
# keep the fixed wait there. On a restart it has been running all along.
read -r uptime _ < /proc/uptime
if [ "${uptime%.*}" -lt 120 ] || ! command -v pactl >/dev/null; then
    sleep 5
fi

for _ in $(seq 20); do
    timeout 1 pactl list short sinks 2>/dev/null | grep -q . && exit 0
    sleep 0.25
done
echo "PipeWire is not answering; starting anyway"
exit 0
