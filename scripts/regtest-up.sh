#!/usr/bin/env bash
# A private Zcash chain with real software, to try Adal end to end without any money:
#   zebrad 8.0.1 in regtest mode (proof of work off, blocks mined on demand),
#   a donor zecd generated locally, which owns the coinbase,
#   an organizer zecd: the campaign's spending wallet, plus fleet watch-only wallets for the site,
#   a miner that adds a block every REGTEST_BLOCK_SECONDS (default 10).
#
#   scripts/regtest-up.sh [DIR]          start (or resume) everything; DIR defaults to ./regtest-data
#   scripts/regtest-down.sh [DIR]        stop it
#
# Then run the site and register a campaign (the script prints the exact commands), or run the
# whole scenario at once with: scripts/regtest-up.sh && scripts/regtest-e2e.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$(realpath -m "${1:-$ROOT/regtest-data}")"
ZEBRA_RPC="${ZEBRA_RPC_PORT:-18234}"
ZEBRA_P2P="${ZEBRA_P2P_PORT:-18344}"
ORG_RPC="${ORGANIZER_RPC_PORT:-28232}"
DONOR_RPC="${DONOR_RPC_PORT:-28242}"
BLOCK_SECONDS="${REGTEST_BLOCK_SECONDS:-10}"
export ZECD_REGTEST_NU63_HEIGHT=8   # must match the NU6.3 height in zebrad.toml below

cd "$ROOT"
[ -x bin/zecd ] || scripts/get-zecd.sh
[ -x bin/zebrad ] || scripts/get-zebrad.sh
ZECD="$ROOT/bin/zecd"
umask 077
mkdir -p "$DIR/zebra-state" "$DIR/donor" "$DIR/organizer"
[ -f "$DIR/rpc.password" ] || head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$DIR/rpc.password"
PASS="$(cat "$DIR/rpc.password")"

alive() { [ -f "$DIR/$1.pid" ] && kill -0 "$(cat "$DIR/$1.pid")" 2>/dev/null; }
launch() {  # name, command...
  local name="$1"; shift
  alive "$name" && return 0
  nohup "$@" >> "$DIR/$name.log" 2>&1 &
  echo $! > "$DIR/$name.pid"
}
zebra() { curl -s -m 120 -H 'content-type: application/json' \
  --data-binary "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"$1\",\"params\":$2}" "http://127.0.0.1:$ZEBRA_RPC/"; }
zecd_rpc() {  # port, method, params-json
  curl -s -m 600 -u "zec:$PASS" --data-binary "{\"jsonrpc\":\"1.0\",\"id\":1,\"method\":\"$2\",\"params\":$3}" \
    "http://127.0.0.1:$1/"; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {'d': d}))" "$1"; }
wait_for() {  # description, command... (retries for up to 2 minutes; functions work too)
  local what="$1"; shift
  for _ in $(seq 120); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done
  echo "timed out waiting for $what" >&2; exit 1
}
zebra_up() { zebra getblockcount '[]' | grep -q '"result"'; }
zecd_synced() { zecd_rpc "$1" waitforsync '[1000]' | grep -q '"synced":true'; }

write_zecd_toml() {  # dir, wallet, rpc port, health port, extra
  cat > "$1/zecd.toml" <<EOF
network = "regtest"
datadir = "$1"
default_wallet = "$2"

[wallets.$2]
dir = "$1/$2"

[backend]
server = "zebra://127.0.0.1:$ZEBRA_RPC"

[rpc]
bind = "127.0.0.1"
port = $3
user = "zec"
password_file = "$DIR/rpc.password"

[keys]
auto_unlock = true

[sync]
interval_secs = 2

[health]
enabled = true
bind = "127.0.0.1"
port = $4

[spend]
trusted_confirmations = 1
untrusted_confirmations = 1
target_note_count = 4
min_split_output_value = 400000
$5
EOF
}

echo "== donor zecd (local keys, owns the coinbase)"
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3
if [ ! -f "$DIR/donor/default/keys.toml" ]; then
  write_zecd_toml "$DIR/donor" default "$DONOR_RPC" $((DONOR_RPC + 1001)) '
[pools]
enabled = ["sapling", "orchard"]
default_receivers = ["orchard"]
transparent = true'
  # The node needs a mining address before zecd can initialize. Keep the
  # ephemeral restoration phrase out of arguments, environment and logs.
  set +x
  phrase="$("$PY" -c 'from mnemonic import Mnemonic; print(Mnemonic("english").generate(256))')"
  MINER_TADDR="$(printf '%s\n' "$phrase" | "$ZECD" --conf /dev/null --regtest derive-address --mnemonic \
    --address-type transparent --index 0 2>/dev/null | tail -1)"
else
  MINER_TADDR="$("$ZECD" --conf "$DIR/donor/zecd.toml" --regtest derive-address \
    --address-type transparent --index 0 2>/dev/null | tail -1)"
fi
echo "== zebrad (regtest)"
cat > "$DIR/zebrad.toml" <<EOF
# Same schedule as zecd's own regtest harness: NU5/NU6 from genesis, NU6.1/6.2 at 4, NU6.3 at 8.
[network]
network = "Regtest"
listen_addr = "127.0.0.1:$ZEBRA_P2P"

[network.testnet_parameters]
disable_pow = true

[network.testnet_parameters.activation_heights]
NU5 = 1
NU6 = 1
"NU6.1" = 4
"NU6.2" = 4
"NU6.3" = 8

[[network.testnet_parameters.funding_streams]]
[network.testnet_parameters.funding_streams.height_range]
start = 1
end = 1_000_000
[[network.testnet_parameters.funding_streams.recipients]]
receiver = "Deferred"
numerator = 12
addresses = []

[[network.testnet_parameters.lockbox_disbursements]]
address = "t27eWDgjFYJGVXmzrXeVjnb5J3uXDM9xH9v"
amount = 1

[mining]
miner_address = "$MINER_TADDR"

[state]
ephemeral = false
cache_dir = "$DIR/zebra-state"

[rpc]
listen_addr = "127.0.0.1:$ZEBRA_RPC"
enable_cookie_auth = false
EOF
launch zebrad "$ROOT/bin/zebrad" -c "$DIR/zebrad.toml" start
wait_for "zebrad RPC" zebra_up
height="$(zebra getblockcount '[]' | json 'd["result"]')"
if [ "$height" -lt 130 ]; then
  zebra generate "[$((130 - height))]" > /dev/null   # 20 coinbases for the donor + 110 to mature them
fi

if [ -n "${phrase:-}" ]; then
  printf '%s\n' "$phrase" | "$ZECD" --conf "$DIR/donor/zecd.toml" --regtest init --restore --birthday 2 >/dev/null 2>&1
  unset phrase
fi
launch donor "$ZECD" --conf "$DIR/donor/zecd.toml" --regtest
wait_for "donor zecd" zecd_synced "$DONOR_RPC"
balance="$(zecd_rpc "$DONOR_RPC" getbalances '[]' | json 'float(d["result"]["mine"]["trusted"]) - float(d["result"]["mine"].get("coinbase", 0))')"
if python3 -c "import sys; sys.exit(0 if float('$balance') < 1 else 1)"; then
  ua="$(zecd_rpc "$DONOR_RPC" getnewaddress '[]' | json 'd["result"]')"
  opid="$(zecd_rpc "$DONOR_RPC" z_shieldcoinbase "[\"*\", \"$ua\", null, 10]" | json 'd["result"]["opid"]')"
  for _ in $(seq 120); do
    st="$(zecd_rpc "$DONOR_RPC" z_getoperationstatus "[[\"$opid\"]]" | json 'd["result"][0]["status"]')"
    [ "$st" = success ] && break
    [ "$st" = failed ] && { echo "shielding failed" >&2; exit 1; }
    sleep 2
  done
  zebra generate '[3]' > /dev/null
fi

echo "== organizer zecd (campaign wallet + fleet)"
if [ ! -f "$DIR/organizer/organizer/keys.toml" ]; then
  write_zecd_toml "$DIR/organizer" organizer "$ORG_RPC" $((ORG_RPC + 1001)) '
[fleet]
enabled = true'
  "$ZECD" --conf "$DIR/organizer/zecd.toml" --regtest init --wallet organizer >/dev/null 2>&1
  "$ZECD" --conf "$DIR/organizer/zecd.toml" --regtest export-ufvk --wallet organizer > "$DIR/organizer.ufvk" 2>/dev/null
fi
launch organizer "$ZECD" --conf "$DIR/organizer/zecd.toml" --regtest
wait_for "organizer zecd" zecd_synced "$ORG_RPC"
birthday="$(curl -s "http://127.0.0.1:$((ORG_RPC + 1001))/readyz" | json 'd["wallets"]["organizer"]["birthday"]')"
echo "$birthday" > "$DIR/organizer.birthday"

echo "== miner (a block every ${BLOCK_SECONDS}s)"
launch miner env ZEBRA_RPC="$ZEBRA_RPC" DONOR_RPC="$DONOR_RPC" PASS_FILE="$DIR/rpc.password" \
  BLOCK_SECONDS="$BLOCK_SECONDS" "$ROOT/scripts/regtest-miner.sh"

cat <<EOF

Regtest chain ready at height $(zebra getblockcount '[]' | json 'd["result"]'). Data: $DIR
  site:      ADAL_ZECD_PASSWORD_FILE=$DIR/rpc.password .venv/bin/python -m adal serve \\
               --zecd-url http://127.0.0.1:$ORG_RPC --db $DIR/adal.db --port 8002 --block-seconds $BLOCK_SECONDS
  campaign:  ADAL_ZECD_PASSWORD_FILE=$DIR/rpc.password .venv/bin/python -m adal campaign-add \\
               --zecd-url http://127.0.0.1:$ORG_RPC --db $DIR/adal.db --title "Regtest campaign" \\
               --ufvk "\$(cat $DIR/organizer.ufvk)" --birthday $birthday
  wallets:   organizer (campaign) RPC :$ORG_RPC wallet "organizer"; donor RPC :$DONOR_RPC wallet "default"
  stop:      scripts/regtest-down.sh $DIR
EOF
