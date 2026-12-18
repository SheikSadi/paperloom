#!/bin/sh
# Own the data volume when started as root, then drop to paperloom.
# Cloud Run starts as paperloom (uid 10001) and skips the chown.
set -eu
data_dir="${DATA_DIR:-/app/data}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$data_dir"
  chown -R paperloom:paperloom "$data_dir"
  chmod 700 "$data_dir"
  exec gosu paperloom "$@"
fi
mkdir -p "$data_dir"
chmod 700 "$data_dir" 2>/dev/null || true
exec "$@"
