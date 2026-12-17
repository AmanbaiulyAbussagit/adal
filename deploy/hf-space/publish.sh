#!/usr/bin/env bash
# Publish the current commit to a Hugging Face Space (create a Docker Space on huggingface.co first).
#   deploy/hf-space/publish.sh https://huggingface.co/spaces/<user>/<space>
# git asks for your Hugging Face username and an access token with write permission.
set -euo pipefail
SPACE="${1:?usage: publish.sh https://huggingface.co/spaces/<user>/<space>}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
git -C "$ROOT" archive HEAD | tar -x -C "$TMP"
cp "$ROOT/deploy/hf-space/Dockerfile" "$TMP/Dockerfile"
cp "$ROOT/deploy/hf-space/README.md" "$TMP/README.md"
rm -rf "$TMP/docs/img"   # Spaces reject binary files pushed without Git LFS
cd "$TMP"
git init -q -b main
git add -A
git -c user.name="Adal" -c user.email="adal@users.noreply.huggingface.co" commit -q -m "Adal $(git -C "$ROOT" rev-parse --short HEAD)"
git push --force "$SPACE" main
echo "pushed; the Space builds in a few minutes: $SPACE"
