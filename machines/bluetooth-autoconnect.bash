#!/usr/bin/env bash
# Connect to the first trusted Bluetooth audio device that answers.
# Dependencies: bluetoothctl (BlueZ), busctl (systemd), timeout (coreutils)
set -euo pipefail

audio_sink_uuid=0000110b-0000-1000-8000-00805f9b34fb
attempts=6

for ((attempt = 1; attempt <= attempts; attempt++)); do
    devices=$(timeout 10 bluetoothctl devices Trusted </dev/null || true)
    while read -r kind address name; do
        [[ $kind == Device ]] || continue
        info=$(timeout 10 bluetoothctl info "$address" </dev/null || true)
        [[ $info == *"$audio_sink_uuid"* ]] || continue
        if [[ $info == *"Connected: yes"* ]]; then
            echo "$name is connected"
            exit 0
        fi
        echo "Connecting to $name (attempt $attempt of $attempts)"
        # `bluetoothctl connect` can hang when it has no terminal.
        if busctl --system --timeout=20 call org.bluez \
            "/org/bluez/hci0/dev_${address//:/_}" org.bluez.Device1 Connect; then
            exit 0
        fi
    done <<<"$devices"
    sleep 5
done

# Headphones that are off are not an error. They connect when they turn on.
echo "No trusted audio device answered"
