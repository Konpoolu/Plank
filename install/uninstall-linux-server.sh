#!/usr/bin/env bash
# Removes the Plank server that install/linux-server.sh installed: sudo bash install/uninstall-linux-server.sh
# The CAD, the database and the settings stay.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run it with sudo." >&2; exit 1; }
[ -e /etc/systemd/system/plank.service ] || { echo "The Plank server is not installed here." >&2; exit 1; }

for unit in plank.service plank-backup.timer plank-backup.service; do
    if [ -e "/etc/systemd/system/$unit" ]; then
        systemctl disable --quiet --now "$unit" 2>/dev/null || systemctl stop "$unit"
        rm "/etc/systemd/system/$unit"
    fi
done
systemctl daemon-reload
rm -rf /opt/plank
rm -f /usr/local/bin/plank-server
echo "The Plank server is removed. These stay, and only you should delete them:"
echo "  /var/lib/plank  all pushed CAD, the database and the logs"
echo "  /etc/plank      the settings"
echo "  the user 'plank', who owns them"
