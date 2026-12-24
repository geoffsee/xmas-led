#!/bin/sh
set -eu
cd "$(dirname "$0")"
test -s /etc/xmas-fm-watchdog.conf || {
    echo "Configure /etc/xmas-fm-watchdog.conf first (see README.md)" >&2
    exit 1
}
install -D -m 0644 recover.py /usr/local/libexec/xmas-fm-watchdog.py
install -m 0644 xmas-fm-watchdog.service xmas-fm-watchdog.timer /etc/systemd/system/
systemctl daemon-reload
systemctl start xmas-fm-watchdog.service
systemctl enable --now xmas-fm-watchdog.timer
