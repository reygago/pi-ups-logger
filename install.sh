#!/bin/bash
# Installs and starts the logger, the dashboard and the daily report as systemd services.
# Run from the repository folder:  sudo ./install.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo:  sudo ./install.sh" >&2
    exit 1
fi
DIR="$(cd "$(dirname "$0")" && pwd)"
RUN_AS="${SUDO_USER:-}"
if [ -z "$RUN_AS" ] || [ "$RUN_AS" = root ]; then
    echo "Run this with sudo from your normal user account, so the services run as that user." >&2
    exit 1
fi

chmod +x "$DIR/ups_logger.sh" "$DIR/ups_viewer.py" "$DIR/ups_daily_report.py"
for unit in ups-logger.service ups-viewer.service ups-report.service ups-report.timer; do
    sed -e "s|@USER@|$RUN_AS|g" -e "s|@DIR@|$DIR|g" "$DIR/systemd/$unit" > "/etc/systemd/system/$unit"
    echo "Installed /etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now ups-logger.service ups-viewer.service ups-report.timer
echo
echo "Done. Logs go to /home/$RUN_AS/ups_logs; the dashboard is at http://$(hostname).local:8080"
