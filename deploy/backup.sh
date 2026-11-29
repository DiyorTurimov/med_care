#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 2 ]]; then
    printf 'Usage: %s BACKUP_DIRECTORY AGE_RECIPIENTS_FILE\n' "$0" >&2
    exit 2
fi
destination=$1
recipients=$2
[[ -d "$destination" && -r "$recipients" ]]
[[ "$(stat -c %a "$destination")" == 700 ]] || {
    printf 'Backup directory must have mode 0700\n' >&2
    exit 2
}
temporary=$(mktemp "$destination/.medcare-backup.XXXXXXXX")
trap 'rm -f -- "$temporary"' EXIT
# libpq reads the connection and credentials from PGSERVICE/PGPASSFILE when configured.
# The database name is supplied explicitly and overrides a service-file default.
pg_dump --dbname=medcare_db --format=custom --no-owner --no-privileges |
    age --encrypt --recipients-file "$recipients" > "$temporary"
test -s "$temporary"
name="medcare-$(date -u +%Y%m%dT%H%M%SZ)-${temporary##*.}.dump.age"
mv -- "$temporary" "$destination/$name"
printf '%s\n' "$destination/$name"
