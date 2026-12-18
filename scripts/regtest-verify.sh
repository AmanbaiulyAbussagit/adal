#!/usr/bin/env bash
# Second zecd, separate database, no signing keys. Pin the registration address locally;
# the verifier checks ownership via z_validateaddress. Uses the same private Zebra chain.
set -euo pipefail
cd "$(dirname "$0")/.."
DIR="$(realpath "${1:-regtest-data}")"
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3
export ZECD_REGTEST_NU63_HEIGHT=8 ADAL_ZECD_PASSWORD_FILE="$DIR/rpc.password"
port="${AUDITOR_RPC_PORT:-28252}"
conf="$DIR/auditor/zecd.toml"
umask 077
mkdir -p "$DIR/auditor"
cat > "$conf" <<EOF
network = "regtest"
datadir = "$DIR/auditor"
default_wallet = "check"
[wallets.check]
dir = "$DIR/auditor/check"
[backend]
server = "zebra://127.0.0.1:${ZEBRA_RPC_PORT:-18234}"
[rpc]
bind = "127.0.0.1"
port = $port
user = "zec"
password_file = "$DIR/rpc.password"
[sync]
interval_secs = 1
[health]
enabled = false
EOF
ufvk="$(cat "$DIR/organizer.ufvk")"
if [ ! -f "$DIR/auditor/check/keys.toml" ]; then
  bin/zecd --conf "$conf" --regtest init --wallet check --ufvk "$ufvk" --birthday "$(cat "$DIR/organizer.birthday")" >/dev/null
fi
if ! [ -f "$DIR/auditor.pid" ] || ! kill -0 "$(cat "$DIR/auditor.pid")" 2>/dev/null; then
  nohup bin/zecd --conf "$conf" --regtest >"$DIR/auditor.log" 2>&1 & echo $! > "$DIR/auditor.pid"
  sleep 2
fi
address="$("$PY" - "$DIR" <<'PY'
from pathlib import Path
import sys
from adal.store import Store
print(Store(str(Path(sys.argv[1])/'adal.db')).get('regtest').address)
PY
)"
for _ in {1..15}; do
  rc=0
  "$PY" -m adal verify --zecd-url "http://127.0.0.1:$port" --wallet check --ufvk "$ufvk" \
    --address "$address" --compare "http://127.0.0.1:${ADAL_PORT:-8002}/api/c/regtest" || rc=$?
  if [ "$rc" != 4 ]; then exit "$rc"; fi
  sleep 2
done
exit 4
