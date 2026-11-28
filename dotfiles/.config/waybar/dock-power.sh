#!/usr/bin/env bash
set -euo pipefail

# Waybar custom module: warn when the machine is docked but runs on battery.
# A dock that stops giving power can let the battery go flat without notice.
#
# "Docked" means a USB-C partner that supports USB Power Delivery is attached
# (/sys/class/typec). "No power" means a battery reports "Discharging".
# The warning shows after the state continues for DOCK_POWER_DELAY seconds.
# A USB-C device that this machine charges (for example a phone) while it is
# on battery also counts as docked.
#
# Environment:
#   DOCK_POWER_DELAY     seconds before the warning shows (default 30)
#   DOCK_POWER_INTERVAL  seconds between checks (default 5)
#   DOCK_POWER_SYSFS     sysfs root, for tests (default /sys)
#
# Prints one JSON line per change, for "return-type": "json" without an
# interval.

delay=${DOCK_POWER_DELAY:-30}
interval=${DOCK_POWER_INTERVAL:-5}
sysfs=${DOCK_POWER_SYSFS:-/sys}

# Prints the names of the USB-C partners that support USB PD.
pd_partners() {
    local partner
    for partner in "$sysfs"/class/typec/port*-partner; do
        [[ -r "$partner/supports_usb_power_delivery" ]] || continue
        if [[ "$(<"$partner/supports_usb_power_delivery")" == yes ]]; then
            printf '%s ' "${partner##*/}"
        fi
    done
}

on_battery() {
    local supply
    for supply in "$sysfs"/class/power_supply/*; do
        [[ -r "$supply/type" && "$(<"$supply/type")" == Battery ]] || continue
        if [[ -r "$supply/status" && "$(<"$supply/status")" == Discharging ]]; then
            return 0
        fi
    done
    return 1
}

since=""
last=""
while true; do
    partners=$(pd_partners)
    now=$(date +%s)
    if [[ -n "$partners" ]] && on_battery; then
        since=${since:-$now}
    else
        since=""
    fi

    if [[ -n "$since" ]] && ((now - since >= delay)); then
        started=$(date -d "@$since" +%H:%M:%S)
        tooltip="Docked (${partners% }), but on battery since $started"
        line=$(printf '{"text":"󱐤 no dock power","tooltip":"%s","class":"alert"}' "$tooltip")
    else
        line='{"text":""}'
    fi

    if [[ "$line" != "$last" ]]; then
        printf '%s\n' "$line"
        last=$line
    fi
    sleep "$interval"
done
