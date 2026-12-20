#!/usr/bin/env bash
# Container entry point: bring up the regtest chain, serve Adal on $ADAL_PORT and play one full
# scenario so the page starts with real history. The chain lives in /tmp and starts fresh on reboot.
set -euo pipefail
cd /app
DIR=/tmp/regtest-data
# Organizer demo buttons spend from the campaign wallet, so they need this key (X-Adal-Organizer header).
# A fresh random key per container start; `adal serve` reads it from the environment, never from argv.
if [ -z "${ADAL_ORGANIZER_TOKEN:-}" ]; then
  ADAL_ORGANIZER_TOKEN="$(head -c 18 /dev/urandom | od -An -tx1 | tr -d ' \n')"
fi
export ADAL_ORGANIZER_TOKEN
show_key() {
  # Hugging Face sets SPACE_ID. Space logs may be visible to visitors, so the key is not printed there
  # and organizer buttons stay closed on the public Space.
  if [ -n "${SPACE_ID:-}" ]; then
    echo "demo organizer key: not printed on a Hugging Face Space"
  else
    echo "demo organizer key (paste it on a campaign's organizer page): $ADAL_ORGANIZER_TOKEN"
  fi
}
show_key
scripts/regtest-up.sh "$DIR"
# The site comes up first; the scenario then fills it while visitors watch. Keep serving afterwards.
scripts/regtest-e2e.sh "$DIR" || echo "scenario failed; the site keeps running"
show_key
tail -f "$DIR/adal.log"
