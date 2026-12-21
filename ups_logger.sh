#!/bin/bash
LOGDIR="$HOME/ups_logs"
UPS="${UPS:-tsshara@localhost}"   # NUT name of the UPS; override with the UPS environment variable
HEADER="Timestamp,Status,Input_Voltage,Output_Voltage,Battery_Charge,Battery_Voltage,Load_Percent,Temp_C"
mkdir -p "$LOGDIR" || exit 1
last_error=""

while true; do
    error=""
    if DATA=$(timeout 5s upsc "$UPS" 2>&1); then
        TIMESTAMP=$(date '+%Y-%m-%d %H:%M:%S') || exit 1
        LOGFILE="$LOGDIR/ups_${TIMESTAMP%% *}.csv"
        ROW=$(awk -v timestamp="$TIMESTAMP" '
            /^ups.status: /       { status = $2 }
            /^input.voltage: /    { input_voltage = $2 }
            /^output.voltage: /   { output_voltage = $2 }
            /^battery.charge: /   { charge = $2 }
            /^battery.voltage: /  { battery_voltage = $2 }
            /^ups.load: /         { load = $2 }
            /^ups.temperature: /  { temperature = $2 }
            END {
                if (status == "") exit 1
                printf "%s,%s,%s,%s,%s,%s,%s,%s", timestamp, status,
                       input_voltage, output_voltage, charge, battery_voltage, load, temperature
            }
        ' <<< "$DATA") || ROW=""
        if [ -n "$ROW" ]; then
            if [ ! -s "$LOGFILE" ]; then
                printf '%s\n' "$HEADER" >> "$LOGFILE" || exit 1
            fi
            printf '%s\n' "$ROW" >> "$LOGFILE" || exit 1
            if [ -n "$last_error" ]; then
                printf 'UPS polling recovered for %s\n' "$UPS" >&2
                last_error=""
            fi
        else
            error="UPS response is missing ups.status"
        fi
    else
        result=$?
        error="upsc exited with status $result"
        if [ -n "$DATA" ]; then
            error="$error: $DATA"
        fi
    fi

    if [ -n "$error" ] && [ "$error" != "$last_error" ]; then
        printf 'UPS polling failed for %s: %s\n' "$UPS" "$error" >&2
        last_error="$error"
    fi
    sleep 2
done
