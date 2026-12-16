#!/usr/bin/env bash
# Prepare a mainnet zecd for Adal in the current directory:
#   bin/zecd, zecd.toml, rpc.password, and a watch-only "anchor" wallet.
# The anchor is the viewing key of a throwaway seed that is deleted right away:
# it never holds funds and only gives the daemon a default wallet.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x bin/zecd ] || scripts/get-zecd.sh
umask 077
[ -f zecd.toml ] || cp deploy/zecd.example.toml zecd.toml
[ -f rpc.password ] || head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > rpc.password
if [ ! -f zecd-data/anchor/keys.toml ]; then
  # Start scanning at the current tip: without a birthday zecd would scan from Orchard activation.
  BIRTHDAY="$(bin/zecd chain-info --conf zecd.toml --json 2>/dev/null | sed -n 's/.*"suggested_birthday": *\([0-9]*\).*/\1/p')"
  [ -n "$BIRTHDAY" ] || { echo "cannot reach the chain (zecd chain-info failed)" >&2; exit 1; }
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  bin/zecd init --network main --server zecrocks --datadir "$TMP" --wallet throwaway > /dev/null 2>&1
  UFVK="$(bin/zecd export-ufvk --network main --datadir "$TMP" --wallet throwaway 2>/dev/null)"
  rm -rf "$TMP"
  bin/zecd init --conf zecd.toml --wallet anchor --ufvk "$UFVK" --birthday "$BIRTHDAY" > /dev/null
fi
echo "ready. start:  bin/zecd --conf zecd.toml"
echo "then:         ADAL_ZECD_PASSWORD=\$(cat rpc.password) .venv/bin/python -m adal serve"
