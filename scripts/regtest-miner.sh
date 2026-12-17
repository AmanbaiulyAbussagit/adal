#!/usr/bin/env bash
# Started by scripts/regtest-up.sh: mines a regtest block every $BLOCK_SECONDS seconds and, every 100
# blocks, shields up to ten mature coinbase outputs into the donor's wallet, so a long-running public
# demo never runs out of (valueless) coins. Settings come from the environment.
set -u
: "${ZEBRA_RPC:?}" "${DONOR_RPC:?}" "${PASS_FILE:?}" "${BLOCK_SECONDS:=10}"
rpc() { curl -s -m 600 -u "zec:$(cat "$PASS_FILE")" \
  --data-binary "{\"jsonrpc\":\"1.0\",\"id\":1,\"method\":\"$1\",\"params\":$2}" "http://127.0.0.1:$DONOR_RPC/"; }
n=0
while true; do
  sleep "$BLOCK_SECONDS"
  curl -s -m 60 -H 'content-type: application/json' \
    --data-binary '{"jsonrpc":"2.0","id":1,"method":"generate","params":[1]}' "http://127.0.0.1:$ZEBRA_RPC/" > /dev/null
  n=$((n + 1))
  if [ $((n % 100)) -eq 0 ]; then
    ua="$(rpc getnewaddress '[]' | python3 -c 'import json,sys; print(json.load(sys.stdin)["result"])' 2>/dev/null)"
    [ -n "$ua" ] && rpc z_shieldcoinbase "[\"*\", \"$ua\", null, 10]" > /dev/null
  fi
done
