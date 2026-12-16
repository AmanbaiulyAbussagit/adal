#!/usr/bin/env bash
# Download the zecd wallet server (https://zecd.org) into ./bin and verify its SHA-256.
set -euo pipefail
VERSION="0.11.0-rc1"
case "$(uname -m)" in
  x86_64|amd64) ARCH=amd64; SHA=ec47faf897bc0a0319e21d823424e368c3a3a4f1fa345ba6cde7a33cc1c348d9 ;;
  aarch64|arm64) ARCH=arm64; SHA=8fefeb87f0843532b403f14fc9bebf259c5a97389bb1e019e8760ab3b66e9e33 ;;
  *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
NAME="zecd-${VERSION}-linux-${ARCH}"
URL="https://github.com/zecrocks/zecd/releases/download/v${VERSION}/${NAME}.tar.gz"
cd "$(dirname "$0")/.."
mkdir -p bin
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "downloading $URL"
curl -fsSL "$URL" -o "$TMP/zecd.tar.gz"
echo "$SHA  $TMP/zecd.tar.gz" | sha256sum -c -
tar -xzf "$TMP/zecd.tar.gz" -C "$TMP"
install -m 755 "$TMP/$NAME/zecd" bin/zecd
bin/zecd --version
