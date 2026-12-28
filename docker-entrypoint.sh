#!/bin/sh
set -e

DATA_DIR="${DATA_DIR:-/data}"
mkdir -p "$DATA_DIR/uploads" "$DATA_DIR/staging"
chown -R appuser:appuser "$DATA_DIR"

exec gosu appuser "$@"
