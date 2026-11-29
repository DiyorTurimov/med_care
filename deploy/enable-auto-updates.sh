#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

if (( EUID != 0 )); then
    printf 'Run this command as root on the MedCare VPS\n' >&2
    exit 2
fi
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
test -x /opt/medcare/current/venv/bin/uvicorn
systemctl is-active --quiet medcare.service
systemctl is-active --quiet prokat.service
curl -fsS --max-time 5 http://127.0.0.1:8081/health/ready >/dev/null
install -d -m 0755 /usr/local/libexec

exec 9>/opt/medcare/.release.lock
flock -n 9
# Replace the installer only after validating the new copy and acquiring its lock.
installer=$(mktemp /usr/local/sbin/.medcare-install-release.XXXXXXXX)
trap 'rm -f -- "$installer"' EXIT
install -m 0755 "$project/install-release.sh" "$installer"
bash -n "$installer"
mv -Tf -- "$installer" /usr/local/sbin/medcare-install-release
install -m 0644 "$project/auto_update.py" /usr/local/libexec/medcare-auto-update.py
install -m 0644 "$project/medcare-update.service" /etc/systemd/system/medcare-update.service
install -m 0644 "$project/medcare-update.timer" /etc/systemd/system/medcare-update.timer
systemctl daemon-reload
systemctl enable medcare.service
systemctl enable --now medcare-update.timer
systemctl is-active medcare-update.timer
