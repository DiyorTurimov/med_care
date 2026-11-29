#!/usr/bin/env bash
set -euo pipefail
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
output=${1:-"$project/medcare-release.tar.gz"}
if [[ $output != /* ]]; then
    output="$PWD/$output"
fi
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/backend" "$stage/frontend"
cp -R "$project/backend/medcare" "$project/backend/migrations" "$stage/backend/"
cp "$project/backend/"{alembic.ini,pyproject.toml,requirements.txt} "$stage/backend/"
cp -R "$project/frontend/dist/." "$stage/frontend/"
[[ -f "$stage/frontend/index.html" ]]
tar --exclude=__pycache__ -czf "$output" -C "$stage" backend frontend
