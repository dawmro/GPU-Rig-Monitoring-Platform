#!/bin/bash
# Alert check wrapper — called by cron every minute.
# flock -n makes overlapping runs impossible (one check pass at a time).
cd /opt/gpu_monitor
. venv/bin/activate
# Source .env safely — export only KEY=VALUE lines, skip comments and empty lines
while IFS='=' read -r key value; do
    [[ "$key" =~ ^[[:space:]]*# ]] && continue
    [[ -z "$key" ]] && continue
    key=$(echo "$key" | xargs)
    export "$key=$value"
done < .env
flock -n /tmp/gpu_monitor_check_alerts.lock \
    python manage.py check_alerts >> /opt/gpu_monitor/logs/alerts.log 2>&1