#!/usr/bin/env bash
# Download Zebra's zebrad (https://github.com/ZcashFoundation/zebra) into ./bin and verify its SHA-256.
# Only needed for the private regtest chain (scripts/regtest-up.sh).
set -euo pipefail
VERSION="8.0.1"
case "$(uname -m)" in
  x86_64|amd64) TRIPLE=x86_64-unknown-linux-gnu; SHA=bcca8c8d6b88b9e7dbba4244f14a5104cdbe906bd09f7c714045f94b4c551e4a ;;
  aarch64|arm64) TRIPLE=aarch64-unknown-linux-gnu; SHA=f130c6a7144b28c607b58351dabbacc60038cb1c017d9b9d8611357d10534199 ;;
  *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
URL="https://github.com/ZcashFoundation/zebra/releases/download/v${VERSION}/zebrad-${VERSION}-${TRIPLE}.tar.gz"
cd "$(dirname "$0")/.."
mkdir -p bin
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "downloading $URL"
curl -fsSL "$URL" -o "$TMP/zebrad.tar.gz"
echo "$SHA  $TMP/zebrad.tar.gz" | sha256sum -c -
tar -xzf "$TMP/zebrad.tar.gz" -C "$TMP"
install -m 755 "$(find "$TMP" -type f -name zebrad | head -1)" bin/zebrad
bin/zebrad --version
