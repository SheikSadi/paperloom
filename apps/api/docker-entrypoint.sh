#!/bin/sh
# Own the data volume, then drop root before the server starts.
set -eu
data_dir="${DATA_DIR:-/app/data}"
mkdir -p "$data_dir"
chown -R paperloom:paperloom "$data_dir"
chmod 700 "$data_dir"
exec gosu paperloom "$@"
