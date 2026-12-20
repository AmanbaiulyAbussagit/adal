# Adal · Community funding on Zcash

**Category IV — Governance & Coordination · Collective resource allocation**

A club raises money, asks donors what to buy, and publishes its spending record. Adal counts
signed, contribution-weighted votes and reconciles the campaign account. The organizer keeps
spending authority. A second wallet can check the result with only a public viewing key.

**[Run the demo](#5-running)** · **[Demo video](https://t.me/zcashkz/595/1795)** ·
[Protocol](docs/protocol.md) · [Trust boundaries](docs/threat-model.md) · [Reproduction notes](docs/validation.md)

## 1. Team

| Member | Role |
|---|---|
| Amanbaiuly Abussagit | Development lead, AI-assisted implementation and review |
| Bissen Abilmansur | Technical lead, QA engineer |
| Kunsakov Ansar | Developer, tester, demonstrator |

**Timeline and reuse.** The main version was prepared on December 16–18, 2026, before Build Weekend.
During Build Weekend (December 19–20) the team applied fixes from its own audit:

- FIX-1 (`aa27d63`): organizer payments on a public demo are protected by a demo organizer key.
- FIX-2 (`ea2ea13`): the organizer wallet only pays for its own campaign.
- FIX-5 (`5af6e46`): per-visitor rate limits behind the Hugging Face proxy (`ADAL_PROXY_HOPS`).
- FIX-7 (`3cb3d99`): documented that vote weight can be gifted through unsigned `D` tags.
- FIX-4 (`52d2f57`): Windows commands and Docker instructions for the real-chain run.
- FIX-8 (`29ab57b`): the rate limiter forgets idle visitor IPs, so its memory stays bounded.

Most implementation
was AI-assisted (Claude Code and OpenAI assistance), including tests, hardening, translations and
documentation. No runtime LLM.
Reused: zecd, Zebra, established Zcash payment and watch-only patterns, third-party Python libraries
and a vendored browser QR encoder. See [licenses and credits](docs/third-party.md). Adal is [MIT](LICENSE).

## 2. Project Description

Donation screenshots are difficult for donors to audit. Kazakhstan's [24.kz reported a case involving
140 payment cards and roughly ₸6 billion in collections](https://24.kz/ru/news/social/643172-2-mlrd-perechislili-kazakhstantsy-na-psevdopomoshch).
Adal helps volunteer groups, student clubs and their donors check the campaign **account**, not a charity's identity.

**Collect → propose → vote → spend → check.** The shelter example asks whether to prioritize blankets
or food. Donors sign their choice. The spending tab shows explanations, missing documentation and
late explanations. A printable report and a CSV help a treasurer reconcile the money. No escrow,
no enforcement of the vote and no claim that a payment proves delivery.

## 3. Zcash Integration

- Zebra provides a private **regtest** chain. zecd provides donor, organizer and watch-only wallet RPC.
  `adal/zecd.py` restricts programmatic sends to a verified regtest network. Real-money transfers are
  not required or recommended. Offline `demo` uses a separate, clearly labeled simulation.
- A dedicated account's **UFVK** allows read-only scanning. `adal/tally.py` interprets transaction
  history, memo tags and spent campaign notes. Organizer messages require a spend from that account.
  A shortfall between recorded inflows minus expenses, fees and wallet dust adjustments and observed balance
  is a discrepancy to investigate, not proof of fraud. Incomplete scans do not certify a balance.
- The browser builds **single-recipient** [ZIP-321](https://zips.z.cash/zip-0321) requests and QR codes
  locally. [ZIP-302](https://zips.z.cash/zip-0302) text memos carry Adal messages. The parser supports
  only the application's amount + UTF-8 memo subset, not general multi-payment or optional metadata.
- Browser WebCrypto signs votes with Ed25519 over the campaign ID, proposal, choice and sequence.
  The last valid vote per key counts, weighted by contributions before close. The vote payment is itself
  a 0.0001 ZEC contribution; network fees are separate. A donation proof establishes key control only.

**What stays private and who can access it** (details in [trust boundaries](docs/threat-model.md)
and [protocol](docs/protocol.md)):

| Data | Who can access it |
|---|---|
| Campaign spending key | Only the organizer's wallet. The published UFVK does not authorize spending. |
| Donor's wallet and shielded source address | Only the donor. Fully shielded transfers do not directly reveal a shielded source address. |
| Donor voting key (private part) | Only the donor's browser storage or its exported backup, both unencrypted. A pseudonym, not a wallet key. |
| Campaign history: amounts, times, memos, votes | Anyone with the published UFVK, by design. Not a secret ballot. |
| Visitor IP, user agent, timing, page URLs | The web host, proxies and logs. No anonymity guarantee. |

**What each party can see:**

| Who | What is visible |
|---|---|
| Anyone with the published UFVK | Accessible account history, amounts, times, readable memos, pseudonyms, votes and recoverable outgoing information. Use a fresh, dedicated account. |
| Chain observer without that key | Public transaction and block metadata; shielded sender addresses and amounts are not directly published by fully shielded transfers. |
| Web operator | IP, requested pages, organizer forms, proof requests, public history and any explicit simulator/regtest payment submissions. Browser request construction by itself sends no gift or vote details. |
| Donor | A per-campaign signing key in browser storage. Its unencrypted backup is sensitive. This is **not** a spending key. |
| Organizer | Controls spending. May correlate public amounts, timing and identifying messages. A voting key is not a person. |

## 4. Installation

From the repository root, use a recent Python (tested on **3.14**, Linux x86-64), venv and pip.
No API token, seed phrase or existing wallet is needed. Use a current Chromium browser on localhost.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
```

On **Windows** (PowerShell), write `.venv\Scripts\python` wherever this README says `.venv/bin/python`.
The offline simulation and the tests run there too:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
```

To activate the venv instead, first allow local scripts for the current PowerShell window only:
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`, then `.venv\Scripts\Activate.ps1`.

## 5. Running

**Fast offline simulation** after installation (no blockchain or real money):

```bash
.venv/bin/python -m adal demo --port 8000 --block-seconds 2
```

Open [the shelter campaign](http://127.0.0.1:8000/c/warm-winter-shelter). Ctrl+C stops it.
Alternatively `docker build -t adal .` then `docker run --rm -p 127.0.0.1:8000:8000 adal`.

**Real software, valueless coins** (Linux x86-64, bash, curl, tar, sha256sum, standard GNU tools;
first run downloads pinned binaries from GitHub and checks their SHA-256). Use a fresh checkout:

```bash
export REGTEST_BLOCK_SECONDS=4
scripts/regtest-up.sh
scripts/regtest-e2e.sh
scripts/regtest-verify.sh
```

Open [the regtest campaign](http://127.0.0.1:8002/c/regtest). Leave the processes running while reviewing.
The miner and wallets are local. Stop with `scripts/regtest-down.sh`. Keep `regtest-data/` private;
it contains local test wallets. For a repeat **from zero**, see [validation](docs/validation.md).

**Real chain on macOS/Windows with Docker.** The regtest image in `deploy/hf-space` runs the same pinned
zebrad and zecd inside a Linux container. The download scripts pick x86-64 or arm64 binaries at build time.
On startup the container brings up the chain and plays the regtest scenario. Run these in a fresh clone,
with Docker Desktop running:

```bash
docker build -f deploy/hf-space/Dockerfile -t adal-regtest .
docker run --rm --name adal-regtest -p 127.0.0.1:7860:7860 adal-regtest
```

Open [the regtest campaign](http://127.0.0.1:7860/c/regtest). The site comes up first, and the scenario's
payments appear as blocks are mined. The container log prints a fresh **demo organizer key** at startup and
again after the scenario. To use the organizer Pay buttons, paste it into the demo organizer key field on the
campaign's organizer page. Donor Pay buttons need no key. The key is not printed when the image runs as a
Hugging Face Space. Stop with `docker stop adal-regtest` from another terminal. The chain lives inside the
container, so it is gone after that.

## 6. Testing

1. `.venv/bin/python -m pytest -q` — all tests should pass offline, including the saved regtest history,
   invalid signatures, replay, malformed URIs, simulated shortfalls, bad prices and tampered reports.
2. In the offline shelter campaign donate **0.05** and click **Pay (demo)**. After confirmation the
   raised total increases by 0.05. Vote on the open proposal using that same browser. The new key has
   **0.0501 ZEC** voting weight. Open Spending and the [CSV](http://127.0.0.1:8000/c/warm-winter-shelter/report.csv).
   The second sample campaign illustrates warnings. Reloading the server resets the simulation.
3. On regtest expect eight submitted transactions and `"ok": true`. A silent expense is flagged before a
   separate explanation arrives. `regtest-verify.sh` starts a **second watch-only database**. Expect
   `MATCH` after synchronization. It compares the campaign identity, wallet ownership of the specified
   address and **all computed State fields**, not server HTML, the title, off-chain files or fiat quotes.
   `MISMATCH` (3) means different evidence. `INCONCLUSIVE` (4) means retry at equal, synchronized heights.
4. Optional: [Chromium test with an independent QR decoder](docs/validation.md#browser).

## 7. Project Limitations

Experimental, not audited for real funds. The published viewing key cannot be made private again.
No personhood check, secret ballot, receipt authentication, custody protection or automatic execution.
A self-funded organizer can influence outcomes. The server supplies JavaScript; use an independent
checkout to verify. Amounts and network metadata may link donors. The API comparison is a snapshot,
not a block-hash finality proof. Hidden-outflow handling without OVK is demonstrated on synthetic data,
not a live no-OVK spend. No independent mobile-wallet compatibility claim. Organizer self-send and memo
support depend on the wallet. KZT estimates, if enabled on mainnet, are current indications only.
The app reads up to one million history entries; large campaigns and chain reorganizations need more testing.
Kazakh translations still need native review. No external field pilot is claimed.

## 8. Demo

- https://t.me/zcashkz/595/1795
- Both demo modes below are available locally.
- App: [local regtest](http://127.0.0.1:8002/c/regtest) ([port 7860](http://127.0.0.1:7860/c/regtest) with Docker)
  or [local simulation](http://127.0.0.1:8000/c/warm-winter-shelter) after section 5. No public mainnet instance is advertised.
- [Organizer guide](docs/organizer-guide.md) · [Инструкция организатора](docs/organizer-guide.ru.md).
