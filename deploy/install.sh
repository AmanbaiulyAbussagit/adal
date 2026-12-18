#!/usr/bin/env bash
# Set up Adal on a fresh Ubuntu 24.04 or Debian 12 server, as root:
#
#   git clone <repository> /tmp/adal && /tmp/adal/deploy/install.sh adal.example.org <repository>
#
# Point the domain's A/AAAA record at the server first: Caddy fetches the HTTPS certificate on start.
# What it does: installs Python, git and Caddy; creates the system user "adal"; clones the repository to
# /home/adal/adal; downloads zecd (checksum-verified) and prepares a mainnet watch-only node; installs the
# zecd and adal systemd services and the Caddy site. The server only ever holds viewing keys.
# Safe to run again: existing files, the database and the zecd data are kept.
set -euo pipefail

DOMAIN="${1:?usage: install.sh DOMAIN [REPOSITORY_URL] [open|closed]}"
REPO="${2:-https://github.com/AmanbaiulyAbussagit/adal}"
REGISTRATION="${3:-open}"
HOME_DIR=/home/adal
APP="$HOME_DIR/adal"

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
as_adal() { runuser -u adal -- env HOME="$HOME_DIR" "$@"; }
case "$REGISTRATION" in open|closed) ;; *) echo "registration must be open or closed" >&2; exit 1 ;; esac

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3-venv git curl caddy

echo "== user and code"
id adal >/dev/null 2>&1 || useradd --system --create-home --home-dir "$HOME_DIR" --shell /bin/bash adal
if [ ! -d "$APP/.git" ]; then
  as_adal git clone -q "$REPO" "$APP"
else
  as_adal git -C "$APP" pull -q --ff-only
fi
as_adal bash -c "cd '$APP' && python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt"

echo "== zecd (mainnet, light client, watch-only)"
as_adal "$APP/scripts/mainnet-setup.sh"

echo "== services"
install -m 644 "$APP/deploy/zecd.service" /etc/systemd/system/zecd.service
sed -e "s|^Environment=ADAL_REPO_URL=.*|Environment=ADAL_REPO_URL=$REPO|" \
    -e "/^Environment=ADAL_REPO_URL=/a Environment=ADAL_REGISTRATION=$REGISTRATION" \
    "$APP/deploy/adal.service" > /etc/systemd/system/adal.service
chmod 644 /etc/systemd/system/adal.service
sed "s|adal.example.org|$DOMAIN|" "$APP/deploy/Caddyfile" > /etc/caddy/Caddyfile
systemctl daemon-reload
systemctl enable --now zecd adal
systemctl restart adal
systemctl reload caddy || systemctl restart caddy

if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp && ufw allow 443/tcp
fi

echo "== checks"
for _ in $(seq 30); do curl -sf http://127.0.0.1:8000/healthz >/dev/null && break; sleep 2; done
curl -s http://127.0.0.1:8000/healthz && echo
curl -s http://127.0.0.1:9233/readyz | head -c 200 && echo
echo "done: https://$DOMAIN (the certificate may take a minute)."
echo "Add a campaign at https://$DOMAIN/new, or: runuser -u adal -- bash -c 'cd $APP && ADAL_DB=$APP/adal.db" \
     "ADAL_ZECD_PASSWORD_FILE=$APP/rpc.password .venv/bin/python -m adal campaign-add --title ... --ufvk ... --birthday ...'"
