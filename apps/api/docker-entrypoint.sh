#!/bin/sh
# Own the data volume when this process is root, then drop root with gosu
# before the server starts. A runtime that already enforces a non-root uid
# skips the chown and execs the server as that uid.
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
