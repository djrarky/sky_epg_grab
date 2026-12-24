#!/bin/bash

REGION="${REGION:-1}"
EPG_DAYS="${EPG_DAYS:-7}"
REFRESH_HOURS="${REFRESH_HOURS:-6}"
XML_FILE="/app/sky.xml"
GRABBER_ARGS=("$@")

cd /app || exit 1

shutdown() {
    # Ignore further stop requests while terminating and reaping our children.
    trap '' TERM INT
    echo "[INFO] Stopping EPG container..."

    local pid
    while read -r pid; do
        kill -TERM "$pid" 2>/dev/null || true
    done < <(jobs -p)
    wait
    exit 0
}

trap shutdown TERM INT

# Start HTTP server in background
python3 -m http.server 8855 &

function update_epg {
    echo "[INFO] Updating EPG XML for region $REGION with $EPG_DAYS day(s)..."
    # Bash can interrupt wait to handle a stop signal immediately.
    python3 sky_epg_grab.py "$XML_FILE" "${GRABBER_ARGS[@]}" &
    if ! wait "$!"; then
        echo "[ERROR] EPG refresh failed. Next scheduled attempt in ${REFRESH_HOURS}h." >&2
    fi
}

# First run
update_epg

# Repeat every X hours
while true; do
    sleep "${REFRESH_HOURS}h" &
    wait "$!"
    update_epg
done
