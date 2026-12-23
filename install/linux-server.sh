#!/usr/bin/env bash
# Installs or updates the Plank server on a Linux computer with systemd, such as Ubuntu, Debian or Fedora:
#   sudo bash install/linux-server.sh [--address 192.168.1.10] [--port 8420]
# NixOS uses deploy/linux/plank.nix instead. Both are explained in docs/server-setup.md.
#
#   /opt/plank      the program and a Python of its own     /etc/plank      settings, which an update never changes
#   /var/lib/plank  database, CAD files and logs            plank-server    the command for whoever runs the server
set -euo pipefail
umask 022

UV_VERSION=0.14.0 # to use a newer one, change it and both hashes (github.com/astral-sh/uv/releases)
UV_HASH_x86_64=faea6f7a44be208b108a0356a889cad02491e558920276c8622cf8c9d2caca08
UV_HASH_aarch64=b2e6fd5c9810c7a510850c23d53b673c46c38cbdf88c20c20a4e2f2fcc6c699c

stop() { echo "Not installed. $*" >&2; exit 1; }

address="" port=8420
while [ $# -gt 0 ]; do
    case "$1" in
        --address) address="${2:?--address needs a value}"; shift 2 ;;
        --port) port="${2:?--port needs a value}"; shift 2 ;;
        *) stop "Unknown option: $1" ;;
    esac
done

source_folder="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ "$(id -u)" = 0 ] || stop "Run it with sudo."
[ ! -e /etc/NIXOS ] || stop "On NixOS, use deploy/linux/plank.nix: see docs/server-setup.md."
[ -d /run/systemd/system ] || stop "This computer does not run systemd."
[ -f "$source_folder/pyproject.toml" ] || stop "Run it from the whole Plank folder."
[[ "$port" =~ ^[0-9]+$ ]] || stop "The port must be a number."
[[ "$address" =~ ^[A-Za-z0-9.-]*$ ]] || stop "The address must be a name or an IP address, without http://."
for tool in curl tar sha256sum runuser; do
    command -v "$tool" >/dev/null || stop "The program $tool is missing."
done
machine="$(uname -m)"
hash_name="UV_HASH_$machine"
[ -n "${!hash_name:-}" ] || stop "Plank has no installer for a $machine processor."

# --- The program ---
temporary="$(mktemp -d)"
was_running=no
finish() {
    result=$?
    rm -rf "$temporary"
    if [ "$result" != 0 ] && [ "$was_running" = yes ]; then
        echo "The update failed. The server is started again, but run this script again soon." >&2
        systemctl start plank || true
    fi
}
trap finish EXIT

curl -fsSL -o "$temporary/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$machine-unknown-linux-musl.tar.gz"
echo "${!hash_name}  $temporary/uv.tar.gz" | sha256sum --check --quiet || stop "The download of uv is damaged or was changed."
tar -xzf "$temporary/uv.tar.gz" -C "$temporary" --strip-components=1

id plank >/dev/null 2>&1 || useradd --system --user-group --home-dir /var/lib/plank --shell /usr/sbin/nologin plank
install -d -o plank -g plank -m 700 /var/lib/plank # the database holds password hashes
install -d /opt/plank /etc/plank

if systemctl is-active --quiet plank; then
    was_running=yes
    systemctl stop plank
fi
if [ -e /var/lib/plank/plank.sqlite3 ]; then # older code cannot open a database that newer code brought up to date
    before="/var/lib/plank/before-update-$(date +%Y%m%d-%H%M%S)"
    install -d -o plank -g plank -m 700 "$before"
    cp -a /var/lib/plank/plank.sqlite3* "$before/"
    echo "The database was copied to $before"
fi

# Built from a copy, so that no files of root stay in the folder of whoever downloaded Plank
mkdir "$temporary/plank"
cp -r "$source_folder/src" "$source_folder/pyproject.toml" "$source_folder/README.md" "$source_folder/LICENSE" "$temporary/plank/"
export UV_CACHE_DIR="$temporary/cache" UV_PYTHON_INSTALL_DIR=/opt/plank/python UV_NO_CONFIG=1 UV_LINK_MODE=copy
"$temporary/uv" venv --quiet --allow-existing --managed-python --python 3.13 /opt/plank/venv
"$temporary/uv" pip install --python /opt/plank/venv/bin/python --reinstall-package plank "plank[server] @ file://$temporary/plank"

# --- Settings: made once, then yours ---
if [ ! -e /etc/plank/server.yaml ]; then
    if [ -z "$address" ]; then
        address="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)"
    fi
    [ -n "$address" ] || stop "This computer's address was not found. Give it with --address."
    cat >/etc/plank/server.yaml <<END
# The settings of this server. config/server.yaml in Plank's repository explains every one, also those not here.
# After a change: sudo systemctl restart plank
address: 0.0.0.0
port: $port
public_url: http://$address:$port
data_folder: /var/lib/plank
convention_file: /etc/plank/convention.yaml
gear_words_file: /etc/plank/gears.yaml
# A folder on another disk. After setting it, run the installer again, which then makes a backup every night
backup_folder:
END
elif [ -n "$address" ] || [ "$port" != 8420 ]; then
    echo "Kept /etc/plank/server.yaml as it is. Change the address or the port there."
fi
for name in convention.yaml gears.yaml; do
    if [ ! -e "/etc/plank/$name" ]; then
        install -m 644 "$source_folder/config/$name" "/etc/plank/$name"
    elif ! cmp -s "$source_folder/config/$name" "/etc/plank/$name"; then
        install -m 644 "$source_folder/config/$name" "/etc/plank/$name.new"
        echo "Kept your /etc/plank/$name. Plank's own version is beside it as $name.new"
    fi
done
read -r port backup_folder < <(/opt/plank/venv/bin/python - <<'END'
import yaml
settings = yaml.safe_load(open("/etc/plank/server.yaml", encoding="utf-8"))
print(settings.get("port", 8420), settings.get("backup_folder") or "")
END
)

# --- The service, with the same limits as in deploy/linux/plank.nix ---
service() { # DESCRIPTION, then more lines for [Service]
    cat <<END
[Unit]
Description=$1
After=network.target

[Service]
User=plank
Group=plank
WorkingDirectory=/var/lib/plank
StateDirectory=plank
StateDirectoryMode=0700
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
$2
END
}
run="/opt/plank/venv/bin/python -m plank.server --settings /etc/plank/server.yaml"
service "Plank server" "ExecStart=$run run
Restart=always
RestartSec=5
MemoryMax=75%

[Install]
WantedBy=multi-user.target" >/etc/systemd/system/plank.service

cat >/usr/local/bin/plank-server <<END
#!/bin/sh
# Plank's commands for whoever runs the server, as the user that owns the data: sudo plank-server --help
[ "\$(id -u)" = 0 ] || { echo "Run it with sudo." >&2; exit 1; }
umask 077
cd /var/lib/plank && exec runuser -u plank -- $run "\$@"
END
chmod 755 /usr/local/bin/plank-server

if [ -n "$backup_folder" ]; then
    service "Plank backup" "Type=oneshot
ExecStart=$run backup
ReadWritePaths=-\"$backup_folder\"" >/etc/systemd/system/plank-backup.service
    cat >/etc/systemd/system/plank-backup.timer <<END
[Unit]
Description=Plank backup every night

[Timer]
OnCalendar=03:00
Persistent=true

[Install]
WantedBy=timers.target
END
fi
systemctl daemon-reload
[ -z "$backup_folder" ] || systemctl enable --quiet --now plank-backup.timer
systemctl enable --quiet --now plank

# --- Does it answer? ---
for _ in $(seq 30); do
    if curl -s -o /dev/null "http://127.0.0.1:$port/"; then
        answers=yes
        break
    fi
    sleep 1
done
[ "${answers:-no}" = yes ] || { echo "The server does not answer. Look at: journalctl -u plank" >&2; exit 1; }

echo
echo "The Plank server runs: $(sed -n 's/^public_url: *//p' /etc/plank/server.yaml)"
if [ -z "$(find /var/lib/plank -maxdepth 1 -name 'before-update-*' -print -quit)" ]; then
    echo "Make the first admin, who gets a link to choose a password:  sudo plank-server create-admin NAME"
fi
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    echo "Your firewall is on. To let your own network in:  sudo ufw allow from 192.168.0.0/16 to any port $port proto tcp"
elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    echo "Your firewall is on. To open the port:  sudo firewall-cmd --permanent --add-port=$port/tcp && sudo firewall-cmd --reload"
fi
[ -n "$backup_folder" ] || echo "There is no backup yet: docs/server-setup.md"
