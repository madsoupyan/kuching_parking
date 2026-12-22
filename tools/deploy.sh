#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copy the firmware to the mounted CIRCUITPY drive.
#
# Usage:
#   tools/deploy.sh                 # auto-detect the CIRCUITPY drive
#   tools/deploy.sh /media/$USER/CIRCUITPY
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../firmware" && pwd)"
DEST="${1:-}"

if [[ -z "${DEST}" ]]; then
    for candidate in \
        "/media/${USER}/CIRCUITPY" \
        "/run/media/${USER}/CIRCUITPY" \
        "/mnt/CIRCUITPY" \
        "/Volumes/CIRCUITPY"; do
        if [[ -d "${candidate}" ]]; then
            DEST="${candidate}"
            break
        fi
    done
fi

if [[ -z "${DEST}" || ! -d "${DEST}" ]]; then
    echo "CIRCUITPY drive not found. Connect the board and/or pass the path:" >&2
    echo "  $0 /media/${USER}/CIRCUITPY" >&2
    exit 1
fi

# CircuitPython prefers code.py over main.py - remove any stale copy so our
# main.py actually runs (e.g. left over from Cytron's factory firmware).
for stale in code.py code.txt main.txt; do
    if [[ -f "${DEST}/${stale}" ]]; then
        echo "Removing stale ${stale} (it would take precedence over main.py)"
        rm -f "${DEST}/${stale}"
    fi
done

echo "Copying ${SRC}/ -> ${DEST}/"
cp "${SRC}/main.py" "${SRC}/panel.py" "${SRC}/logger.py" "${SRC}/settings.toml" "${DEST}/"

if [[ ! -d "${DEST}/lib/adafruit_httpserver" ]]; then
    echo
    echo "WARNING: ${DEST}/lib/adafruit_httpserver not found."
    echo "         Copy the adafruit_httpserver folder from the Adafruit CircuitPython"
    echo "         bundle (matching your CircuitPython version) into ${DEST}/lib/"
fi

echo
echo "Done. The board reloads automatically."
echo "Watch the logs via Thonny, or:  screen /dev/ttyACM0 115200"
echo "Review settings.toml (network + panel settings) if this is a fresh board."
