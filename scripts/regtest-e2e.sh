#!/usr/bin/env bash
# Run Adal on the private regtest chain (scripts/regtest-up.sh) and play the whole scenario with real
# wallets: donation, claim, proposal, signed vote, news, explained spend, silent spend, late explanation.
#   scripts/regtest-e2e.sh [DIR]   (the site stays up at http://127.0.0.1:8002 afterwards)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$(realpath -m "${1:-$ROOT/regtest-data}")"
ORG_RPC="${ORGANIZER_RPC_PORT:-28232}"
DONOR_RPC="${DONOR_RPC_PORT:-28242}"
PORT="${ADAL_PORT:-8002}"
HOST="${ADAL_HOST:-127.0.0.1}"
BLOCK_SECONDS="${REGTEST_BLOCK_SECONDS:-10}"
cd "$ROOT"
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3   # containers install the requirements into the system Python
export ADAL_ZECD_PASSWORD_FILE="$DIR/rpc.password"
if ! curl -sf "http://127.0.0.1:$PORT/healthz" > /dev/null; then
  nohup "$PY" -m adal serve --zecd-url "http://127.0.0.1:$ORG_RPC" --db "$DIR/adal.db" --regtest-pay \
    --regtest-donor-url "http://127.0.0.1:$DONOR_RPC" \
    --host "$HOST" --port "$PORT" --block-seconds "$BLOCK_SECONDS" >> "$DIR/adal.log" 2>&1 &
  echo $! > "$DIR/adal.pid"
  for _ in $(seq 30); do curl -sf "http://127.0.0.1:$PORT/healthz" > /dev/null && break; sleep 1; done
fi
if ! curl -sf "http://127.0.0.1:$PORT/api/c/regtest" > /dev/null; then
  "$PY" -m adal campaign-add --zecd-url "http://127.0.0.1:$ORG_RPC" --db "$DIR/adal.db" \
    --slug regtest --title "Adal on a private Zcash regtest chain" --organizer "Adal" \
    --description "Real zebrad and zecd wallets on a local chain; the coins have no value." \
    --ufvk "$(cat "$DIR/organizer.ufvk")" --birthday "$(cat "$DIR/organizer.birthday")"
fi
"$PY" -m adal e2e --site "http://127.0.0.1:$PORT" --slug regtest \
  --zecd-url "http://127.0.0.1:$ORG_RPC" --organizer-wallet organizer \
  --donor-url "http://127.0.0.1:$DONOR_RPC" --donor-wallet default --close-blocks 30 --yes "${@:2}"
echo "site: http://127.0.0.1:$PORT/c/regtest"
