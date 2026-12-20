# Deploying Adal on a small server

Tested layout: Ubuntu 24.04, 1 vCPU, 1 GB RAM. zecd runs as a light client (zec.rocks), so no
full node and no large disk are needed. The server holds **viewing keys only**.

**One command** (as root, after the domain's DNS record points at the server):

```bash
git clone <repository> /tmp/adal && /tmp/adal/deploy/install.sh adal.example.org <repository> [open|closed]
```

It installs Python, git and Caddy, creates the `adal` user, prepares a mainnet watch-only zecd and starts
both services behind HTTPS. The steps below are what it does, for a manual install. Tested so far:
`scripts/mainnet-setup.sh` on a fresh copy (zecd download, watch-only node, campaign onboarding on
mainnet); the systemd and Caddy parts have not been run on a server yet.

```bash
# as root
apt-get install -y python3-venv git curl
apt-get install -y caddy                     # https://caddyserver.com/docs/install
useradd --system --create-home --shell /bin/bash adal

# as the adal user
sudo -iu adal
git clone <repository> adal && cd adal
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
scripts/mainnet-setup.sh                     # bin/zecd, zecd.toml, rpc.password, anchor wallet
exit

# as root
cp /home/adal/adal/deploy/zecd.service /home/adal/adal/deploy/adal.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now zecd adal
cp /home/adal/adal/deploy/Caddyfile /etc/caddy/Caddyfile   # put your domain in it
systemctl reload caddy
```

Check: `curl -s 127.0.0.1:9233/readyz` (zecd) and `curl -s 127.0.0.1:8000/healthz` (Adal).
Back up `zecd-data/fleet/zec/wallets.d/` and `adal.db`: they hold the campaigns' viewing keys
and page texts. Everything else is rebuilt from the chain.

**Who can create campaigns.** By default anyone can register a campaign at `/new` (rate-limited, birthday
no older than `ADAL_BIRTHDAY_WINDOW` blocks). Every campaign adds a watch-only wallet that zecd keeps
scanning. On a small server, or for a curated list, set `Environment=ADAL_REGISTRATION=closed` in
`adal.service` and add campaigns yourself with `python -m adal campaign-add`.

**Regtest demo image (`deploy/hf-space`).** Organizer demo buttons need a key that `start.sh` generates at
each start and prints in the container log for local Docker runs only; on Hugging Face (`SPACE_ID` set) it is
never printed, so organizer actions stay closed on the public Space.
