#!/bin/bash
set -e
cd "$(dirname "$0")"
exec /bin/bash scripts/macos.sh start "$@"
