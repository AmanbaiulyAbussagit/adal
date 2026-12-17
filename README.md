# Adal — fundraisers that cannot fake their books

**Private donors, public money.** Who gave stays private. How much came in, where every coin went and
what donors decided can be checked by anyone, against the Zcash blockchain, without trusting the organizer
or our server.

*Adal* (адал) is Kazakh for "honest". The organizer publishes the campaign wallet's viewing key; donors
pay from any Zcash wallet with a QR code; the page, the report and every vote are recomputed from the chain.

**What a page built on a viewing key alone would not give you, and Adal does:**

- **Hidden withdrawals are caught.** Money that leaves without a readable record (a send built without the
  outgoing viewing key) breaks the balance check, and the page shows *hidden outflow: X ZEC* in red.
- **Every spend must be explained**, in its own memo with a receipt hash; a silent spend turns red until an
  explanation follows, and the delay stays visible.
- **Organizer messages cannot be forged.** Claims, news, votes and explanations count only in transactions
  that spend the campaign's own notes; anyone else's memo is flagged as spoofed.
- **Donor votes cannot be forged either**: Ed25519 signatures over the campaign ID, weighted by what each
  donor key gave, newest vote per key wins.
- **The report writes itself**: a printable report and a CSV ledger that balances to the last zatoshi
  (income − spends − fees = balance), plus an RSS feed for the organizer's Telegram channel.
- **Donors can prove a gift selectively**: a signed "proof of donation" shows one person (an accountant,
  an employer) that a donation was theirs; everyone else still sees an anonymous donor.
- **Don't trust us**: `adal verify --compare` recomputes everything from your own node and prints MATCH or
  MISMATCH. `adal e2e` runs the whole scenario with two real wallets against a live site.

> Сборы, которые нельзя подделать. Донор остаётся анонимным, а каждый тенге на виду: скрытый вывод денег
> и траты без пояснения сразу видны, голоса доноров подписаны, отчёт для проверки строится сам.

**Category:** IV. Governance & Coordination (Collective Resource Allocation)

| Honest campaign | Campaign with red flags | Report |
| --- | --- | --- |
| ![Campaign page](docs/img/campaign.png) | ![Red flags](docs/img/red-flags.png) | ![Report](docs/img/report.png) |

## 1. Team

- Name: Amanbaiuly Abussagit — Role: development lead: directed and reviewed the AI-assisted development
- Name: Bissen Abilmansur — Role: testing
- Name: Kunsakov Ansar — Role: infrastructure

**Work before the event and AI use.** The rules allow starting early. The first version of Adal was built
on 16–18 December 2026, before the event opened, and is extended during Build Weekend; the commit history
shows the timeline. Most of the code was written with an AI coding assistant (Claude Code) directed and
reviewed by the team. Reused: [zecd](https://zecd.org) (wallet server, MIT/Apache-2.0, not vendored),
FastAPI, Jinja2, `cryptography`, `qrcode` (see `requirements.txt`), and the PT Serif typeface by ParaType
(SIL Open Font License, subset in `adal/static/fonts/`). The protocol builds on the
[Applied Zcash](https://appliedzcash.com) patterns "watch-only keys", "payment links", "wallet-native orders"
and "verified address".

## 2. Project Description

**Problem.** In Kazakhstan most fundraising happens through bank cards posted on social networks. The
Financial Monitoring Agency found about 140 cards that collected 6 billion ₸ in donations, a third of them
with signs of fraud ([24.kz, 2024](https://24.kz/ru/news/social/643172-2-mlrd-perechislili-kazakhstantsy-na-psevdopomoshch)).
From 1 January 2027 charities must disclose income and spending ([24.kz, 2026](https://24.kz/ru/news/social/805140-blagotvoritelnye-fondy-obyazhut-otchityvatsya-o-raskhodakh)).
Today a donor has two bad options: trust a screenshot, or give up privacy (a card transfer shows names
on both sides). Neither side can prove anything.

**Who it is for.** Volunteers, foundations, student and community groups who collect money; donors who
want privacy and proof; journalists and regulators who want to check.

**How it works.**
1. The organizer creates a fresh wallet and registers its Unified Full Viewing Key (UFVK) on Adal. Adal
   never sees the spending key.
2. A donor scans a ZIP 321 QR code with any Zcash wallet. The memo carries a donor key made in the
   browser: a pseudonym for voting, not an identity.
3. The campaign page updates within a block (≈25 s): raised, every donation (amount and time, no
   identity), every spend with its explanation, organizer updates, and the balance check.
4. The organizer explains each payment in its memo (description and receipt hash). A spend without an
   explanation turns red. Money that leaves without any readable record shows up as a **hidden outflow**,
   because the balance no longer matches the history.
5. The organizer opens a vote ("what should we buy first?"). Donors vote from their wallet with a signed
   memo; a vote weighs what that donor key gave. The tally is public and cannot be forged by anyone,
   including the server.
6. The organizer prints the report (or saves it as PDF) and gives the CSV ledger to an accountant; both
   come from the same computation as the page.
7. Anyone can recompute the page from the UFVK with their own node: `adal verify --compare`.

## 3. Zcash Integration

**How Adal uses Zcash**

| Zcash feature | Use in Adal |
| --- | --- |
| Shielded payments (Orchard) | Donors stay anonymous, even to the organizer. |
| Unified Full Viewing Key | Published as the campaign's audit key: income, spends (via the outgoing viewing key) and balance, without spending power. |
| Nullifiers / watch-only spend detection | Spends are detected even when built without the outgoing viewing key: the balance check reports them as hidden outflow. |
| ZIP 321 payment requests | Every action (donate, vote, claim, update, proposal, spend) is a QR code any wallet can pay. |
| ZIP 302 memos | An append-only message log. Organizer messages count only in transactions that spend the campaign's notes, so only the key holder can write them. |
| Diversified unified addresses | The watch-only node derives the campaign address from the viewing key. |
| [zecd](https://zecd.org) 0.11.0-rc1 | Watch-only wallets in fleet mode (one per campaign, added at runtime), light client against zec.rocks, ready for NU8. |

```mermaid
flowchart LR
  D["Donor's wallet<br/>(Zashi, Zingo, ...)"] -->|"ZIP 321 QR: donation or signed vote in the memo"| A[("Campaign account<br/>Orchard, organizer holds the spending key")]
  A -->|"spend + memo: explanation, receipt hash"| R["Supplier"]
  A -->|"self-send: claim, news, proposal, late explanation"| A
  A -.->|"UFVK (viewing only)"| Z["zecd watch-only wallet<br/>(fleet, light client)"]
  Z --> T["Adal tally:<br/>accounting, balance check, votes"]
  T --> P["Page · report · CSV · RSS · JSON"]
  A -.->|"same UFVK"| V["Anyone's own node:<br/>adal verify --compare"]
  V -->|"MATCH / MISMATCH"| P
```

The full message format is in [docs/protocol.md](docs/protocol.md), with test vectors.

**What stays private and who can see what**

| Data | Who can see it |
| --- | --- |
| Donor's identity and address | Nobody (when paying from a shielded wallet) |
| Amount and time of each donation | Everyone: the UFVK is public |
| Memos: donor messages, donor keys, votes | Everyone with the UFVK |
| Spends: amount, recipient address, explanation | Everyone with the UFVK |
| Link between a donation and a vote | Everyone, through the donor key, which is a pseudonym (a new one per campaign) |
| Spending key | Only the organizer, in their own wallet |
| Visitors' IP addresses | The server operator (as for any website); the exchange rate is fetched server-side |

**What Zcash enforces and what you trust.** Zcash enforces sender privacy, that only the organizer can
spend or publish organizer messages, and that history is final. Adal (and anyone re-running it) checks
the arithmetic, the signatures and the balance. Nobody can enforce that the money bought what the memo
says, or that the organizer follows the vote; the page makes both visible. Details:
[docs/threat-model.md](docs/threat-model.md).

## 4. Installation

- **Prerequisites:** Python 3.10+ and git. For real Zcash: Linux x86-64 or arm64 and the zecd binary
  (downloaded by a script, checksum-verified).
- **Dependencies:** `requirements.txt` (FastAPI, Uvicorn, Jinja2, httpx, cryptography, qrcode, pytest);
  exact versions in `requirements.lock`.
- **Installation steps:**

```bash
git clone https://github.com/SteplerThePartisan/adal.git && cd adal
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 5. Running the Project

### Option A: offline demo (no ZEC, no node)

```bash
.venv/bin/python -m adal demo            # http://127.0.0.1:8000 (add --lang ru for Russian campaigns)
```

Or with Docker: `docker build -t adal . && docker run --rm -p 8000:8000 adal`.

A simulated chain mines a block every 4 seconds. Next to every QR code a yellow **Pay (demo)** button
stands in for a wallet. Two campaigns are preloaded: an honest one (verified organizer, explained spends,
a finished vote and an open vote) and one with red flags (unverified, an unexplained spend, a hidden
outflow).

### Option B: Zcash mainnet

```bash
scripts/mainnet-setup.sh        # downloads zecd 0.11.0-rc1 (SHA-256 checked), writes zecd.toml,
                                # rpc.password and a watch-only "anchor" wallet
bin/zecd --conf zecd.toml &     # light client against zec.rocks, fleet mode on
ADAL_ZECD_PASSWORD_FILE=rpc.password .venv/bin/python -m adal serve --port 8000
```

Then open `/new` and register a campaign with its UFVK and birthday height (the form suggests the
current tip), or use `python -m adal campaign-add --title ... --ufvk ... --birthday ...`. Adal adds a
watch-only zecd wallet for the campaign at runtime; no restart is needed.

The same steps as `make setup`, `make test`, `make demo`, `make mainnet`, `make serve`. A server setup
with systemd and Caddy (HTTPS) is in [deploy/README.md](deploy/README.md).

**Configuration** (environment variables): `ADAL_ZECD_URL` (default `http://127.0.0.1:8232`),
`ADAL_ZECD_USER`, `ADAL_ZECD_PASSWORD` or `ADAL_ZECD_PASSWORD_FILE`, `ADAL_DB` (SQLite path, default
`adal.db`), `ADAL_RATES=off` to hide tenge amounts, `ADAL_BIRTHDAY_WINDOW` (oldest accepted birthday,
in blocks below the tip), `ADAL_REPO_URL` (link in the footer), `ADAL_REGISTRATION=closed` (only the operator adds campaigns). Serve it over HTTPS: browsers only
allow WebCrypto in a secure context.

### Option C: private regtest chain (real Zcash software, no money)

```bash
scripts/regtest-up.sh       # downloads zebrad 8.0.1 and zecd (checksums verified), starts a local chain,
                            # a donor wallet that mined the coins and the campaign's organizer wallet
scripts/regtest-e2e.sh      # Adal on http://127.0.0.1:8002 + the whole scenario with real transactions
scripts/regtest-down.sh     # stop
```

Everything is real except the chain's value: Zebra validates every Orchard/Ironwood transaction and proof,
zecd builds and scans them. On regtest the site's "Pay (demo)" buttons pay with the donor and campaign
wallets (`adal serve --regtest-pay`, refused on any other network), so you can click through donations,
votes and organizer actions with real transactions. The same setup runs in a free Hugging Face Space:
`deploy/hf-space/publish.sh https://huggingface.co/spaces/<user>/<space>`. The donor wallet uses the public all-"abandon" BIP-39 test mnemonic on
purpose; never use it on mainnet.

**Guide for organizers:** [English](docs/organizer-guide.md) · [Русский](docs/organizer-guide.ru.md).

**Organizer actions** need the campaign's spending wallet. Scan the organizer QR codes with that wallet,
or pay them from a zecd spending wallet: `python -m adal pay --wallet organizer "zcash:..."`.

## 6. Testing

```bash
.venv/bin/python -m pytest -q
```

**Expected result:** all tests pass (105 at the time of writing). They cover the memo grammar and ZIP 321
encoding (including the ZIP's own test vector), vote signatures (tampering, other campaign, other key),
accounting (self-sends, fees, explained, unexplained and late-explained spends, hidden outflow,
spoofed organizer messages), voting (weights, vote changes, replays, late votes, snapshot at close,
duplicate proposals), and the web app (pages, escaping of hostile memos, payment requests, organizer
tools, campaign onboarding, rate limits, node outage).

**Manual test (demo):**
1. `python -m adal demo`, open the honest campaign.
2. Enter 0.05 ZEC and a message, press **Create payment QR**, then **Pay (demo)**. Expected: within a few
   seconds the donation appears, marked "your gift", and the raised total grows by 0.05.
3. Open vote #2, choose an option, press **Sign and create QR**, then **Pay (demo)**. Expected: one voter,
   weight 0.0501 ZEC (the donation plus the vote payment).
4. Open the red-flag campaign. Expected: "Hidden outflow: 0.4001 ZEC" and "Spending without an
   explanation: 0.5 ZEC".

**Live end-to-end check (real wallets, tiny amounts):** `python -m adal e2e` pays a tagged donation and
a signed vote from a donor wallet, then a claim, a proposal, news, an explained spend, a spend without a
memo and its later explanation from the campaign wallet. After every step it waits until the public JSON
shows the result, then checks the accounting (raised, spent, fees, balance, no hidden outflow):

```bash
python -m adal e2e --site http://127.0.0.1:8000 --slug <campaign> \
  --zecd-url http://127.0.0.1:8232 --organizer-wallet organizer \
  --donor-url http://127.0.0.1:8242 --donor-wallet donor --save-fixture mainnet.json --yes
```

Without real ZEC the same scenario runs against `python -m adal fakezecd`, a zecd-compatible RPC server
on the simulated chain; the test suite does this on every run (`tests/test_zecd_rpc.py`).

**Real Zcash software, no money:** we ran `adal e2e` on a private regtest chain with zebrad 8.0.1 and two
zecd 0.11.0-rc1 wallets (real Orchard/Ironwood transactions, proofs and memos). It passed every step and
found one bug the simulator could not: zecd leaves notes worth ≤ 5000 zatoshis out of its balance, so a
one-zatoshi donation could fake a hidden-outflow alarm. Fixed; the captured history is a regression test
(`tests/fixtures/regtest-live.json`). Public testnet faucets were broken after NU8 at the time (one builds
pre-NU8 transactions, the other is on a stale fork), so regtest was the free option.

**Independent check on mainnet:** create a watch-only wallet from the campaign's UFVK in your own zecd,
then `python -m adal verify --wallet <name> --ufvk <UFVK> --compare https://<host>/api/c/<slug>`.
Expected: `MATCH`.

## 7. Project Limitations

- **Incomplete features:** Telegram notifications; showing a campaign inside a mobile wallet; secret
  ballots (votes are public by design; a private ballot would need the Zcash Shielded Voting Protocol).
- **Known issues:**
  - Votes are advisory and an organizer can buy influence by donating to themselves from another wallet
    (visible, not preventable).
  - Amounts and times of donations are public; unusual amounts can be correlated with exchange withdrawals.
  - The donor key lives in browser storage; lose it and you cannot vote (the page offers a backup file).
  - zecd fleet mode is marked experimental by its authors.
  - The organizer's wallet must export a UFVK and pay its own address (claims, news, proposals and late
    explanations are self-sends). zecd documents both; Zingo and YWallet export UFVKs, but paying their
    own address with a memo has not been tested yet, nor has Zashi.
  - The interface is in Russian, Kazakh and English. The Kazakh text was written with AI help and needs
    review by a native speaker.
  - The testnet split after NU8 (December 2026) makes testnet faucets unreliable; the live demo runs on
    mainnet with small amounts.

## 8. Demo

- Link to your video presentation: _to be added_
- Link to your application: _to be added_ (offline: `python -m adal demo`)
