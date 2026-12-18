#!/usr/bin/env bash
# Stop the private regtest chain started by scripts/regtest-up.sh (its data stays in DIR).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$(realpath -m "${1:-$ROOT/regtest-data}")"
for name in adal auditor miner organizer donor zebrad; do
  if [ -f "$DIR/$name.pid" ] && kill "$(cat "$DIR/$name.pid")" 2>/dev/null; then echo "stopped $name"; fi
  rm -f "$DIR/$name.pid"
done
