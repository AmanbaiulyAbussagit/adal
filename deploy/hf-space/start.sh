#!/usr/bin/env bash
# Container entry point: bring up the regtest chain, serve Adal on $ADAL_PORT and play one full
# scenario so the page starts with real history. The chain lives in /tmp and starts fresh on reboot.
set -euo pipefail
cd /app
DIR=/tmp/regtest-data
scripts/regtest-up.sh "$DIR"
# The site comes up first; the scenario then fills it while visitors watch. Keep serving afterwards.
scripts/regtest-e2e.sh "$DIR" || echo "scenario failed; the site keeps running"
tail -f "$DIR/adal.log"
