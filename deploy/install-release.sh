#!/usr/bin/env bash
# Invoke as a dedicated sudo command with only an approved CI release archive on stdin.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022

if (( EUID != 0 || $# != 0 )); then
    printf 'MedCare release installation requires the configured operator command\n' >&2
    exit 2
fi
root=/opt/medcare
unit=medcare.service
port=8081
automatic_commit=${MEDCARE_AUTOMATIC_COMMIT:-}
if [[ -n "$automatic_commit" && ! "$automatic_commit" =~ ^[a-f0-9]{40}$ ]]; then
    printf 'Invalid commit for automatic MedCare installation\n' >&2
    exit 2
fi
[[ -d "$root/releases" && -s /etc/medcare/medcare.env ]]
runtime_python=''
for candidate in /opt/medcare/python/bin/python3.11 python3.11 python3.12 python3.13 python3.14 python3; do
    executable=$(command -v "$candidate" || true)
    if [[ -n "$executable" ]] && "$executable" -c '
import ensurepip
import sys
import venv
sys.exit(0 if sys.version_info >= (3, 11) else 1)
' >/dev/null 2>&1; then
        runtime_python=$executable
        break
    fi
done
if [[ -z "$runtime_python" ]]; then
    printf 'MedCare requires Python 3.11 or newer with its venv and ensurepip packages\n' >&2
    exit 2
fi
exec 9>"$root/.release.lock"
flock -n 9
systemctl is-active --quiet prokat.service
prokat_before=$(systemctl show prokat.service -p MainPID -p ActiveEnterTimestampMonotonic -p NRestarts)
[[ "$(systemctl show "$unit" -p LoadState --value)" == loaded ]]

previous=''
if [[ -L "$root/current" ]]; then
    previous=$(readlink -f "$root/current")
    [[ "$previous" == "$root/releases/"* && -x "$previous/venv/bin/uvicorn" ]]
elif [[ -e "$root/current" ]]; then
    printf 'Unexpected MedCare current path\n' >&2
    exit 2
fi
listeners=$(ss -H -ltnp "sport = :$port")
if [[ -n "$listeners" ]]; then
    current_pid=$(systemctl show "$unit" -p MainPID --value)
    if [[ -z "$previous" || "$current_pid" == 0 || "$listeners" == *$'\n'* || "$listeners" != *"pid=$current_pid,"* ]]; then
        printf 'Port %s belongs to another listener\n' "$port" >&2
        exit 2
    fi
fi

release=$(mktemp -d "$root/releases/$(date -u +%Y%m%dT%H%M%S)-XXXXXX")
switch_link="$root/.current.${release##*/}"
activated=false
provisioned=false

health() {
    for ((attempt=0; attempt<30; attempt++)); do
        if systemctl is-active --quiet "$unit" &&
            curl --fail --silent --max-time 2 "http://127.0.0.1:$port/health/ready" >/dev/null; then
            return 0
        fi
        sleep 2
    done
    return 1
}

switch_to() {
    ln -s -- "$1" "$switch_link"
    mv -Tf -- "$switch_link" "$root/current"
}

rollback() {
    local status=$?
    local restored=false
    trap - EXIT
    if ((status != 0)); then
        if [[ $activated == true ]]; then
            if [[ -n "$previous" ]]; then
                if switch_to "$previous" && systemctl restart "$unit" && health; then
                    restored=true
                    printf 'Rolled back MedCare release\n' >&2
                else
                    printf 'MedCare rollback requires operator attention\n' >&2
                fi
            else
                if systemctl stop "$unit"; then
                    rm -f -- "$root/current"
                    restored=true
                fi
            fi
        fi
        if [[ $provisioned == false || ( -n "$automatic_commit" && $restored == true ) ]]; then
            rm -rf -- "$release"
        fi
    fi
    rm -f -- "$switch_link"
    exit "$status"
}
trap rollback EXIT

if [[ -n "$automatic_commit" ]]; then
    printf '%s\n' "$automatic_commit" > "$release/.medcare-auto-commit"
fi

python3 -c '
import pathlib
import shutil
import sys
import tarfile

release = pathlib.Path(sys.argv[1])
archive = release / ".incoming.tar.gz"
cap = 24 * 1024 * 1024
with archive.open("xb") as output:
    remaining = cap
    while chunk := sys.stdin.buffer.read(65536):
        remaining -= len(chunk)
        if remaining < 0:
            raise SystemExit("Release archive exceeds size limit")
        output.write(chunk)

with tarfile.open(archive, mode="r:gz") as bundle:
    remaining = 48 * 1024 * 1024
    seen = set()
    for item in bundle:
        path = pathlib.PurePosixPath(item.name)
        if (
            path.is_absolute() or not path.parts or ".." in path.parts
            or path.parts[0] not in {"backend", "frontend"}
            or not (item.isdir() or item.isfile()) or path in seen
        ):
            raise SystemExit("Unexpected release archive entry")
        seen.add(path)
        target = release.joinpath(*path.parts)
        if item.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        remaining -= item.size
        if remaining < 0:
            raise SystemExit("Expanded release exceeds size limit")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output, bundle.extractfile(item) as source:
            shutil.copyfileobj(source, output, length=65536)
archive.unlink()
' "$release"

[[ -f "$release/backend/pyproject.toml" && -f "$release/frontend/index.html" ]]
chmod 0755 "$release"
install -d -o medcare -g medcare -m 0755 "$release/venv"
runuser -u medcare -- "$runtime_python" -m venv "$release/venv"
runuser -u medcare -- "$release/venv/bin/python" -m pip --no-cache-dir install \
    --require-hashes --requirement "$release/backend/requirements.txt" >/dev/null

# Approved revisions must be readable by the previous release after additive migrations.
systemd-run --quiet --wait --collect --pipe \
    -p User=medcare -p Group=medcare -p EnvironmentFile=/etc/medcare/medcare.env \
    -p "WorkingDirectory=$release/backend" \
    "$release/venv/bin/alembic" upgrade head
provisioned=true
switch_to "$release"
activated=true
systemctl restart "$unit"
health
systemctl is-active --quiet prokat.service
[[ "$(systemctl show prokat.service -p MainPID -p ActiveEnterTimestampMonotonic -p NRestarts)" == "$prokat_before" ]]
printf 'MedCare release %s is ready\n' "${release##*/}"

if [[ -n "$automatic_commit" ]]; then
    for marker in "$root"/releases/*/.medcare-auto-commit; do
        old_release=${marker%/*}
        if [[ -f "$marker" && ! -L "$marker" && ! -L "$old_release" &&
            "$old_release" != "$release" && "$old_release" != "$previous" ]]; then
            rm -rf -- "$old_release" ||
                printf 'Unable to remove old automatic MedCare release %s\n' "${old_release##*/}" >&2
        fi
    done
fi
