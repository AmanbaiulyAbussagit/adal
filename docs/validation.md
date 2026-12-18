# Reproduction notes · December 18, 2026

Linux x86-64, Python 3.14.10, zebrad 8.0.1, zecd 0.11.0-rc1, 4-second local blocks.
The scripts require no paid services. Run the root README's install step first.

## Regtest

On a clean local chain the scenario mined a donation (200,000 zat), claim, proposal, signed vote
(10,000 zat), news, explained spend (50,000 zat), silent spend (20,000 zat), then a late explanation.
The test asserts the missing explanation before publishing the late one. Expected totals on the first
run: 210,000 raised, 70,000 spent, 60,000 in organizer fees, 80,000 remaining with this pinned backend.
The still-running site can be used to make further regtest transactions. Totals are cumulative.

The independent scanner imports the public UFVK into its own zecd process and database, using the same
Zebra chain. A different derived receiving address can be valid for the same key: the script pins the
registered address, and `z_validateaddress` must return `ismine` for the local watching wallet. A clean
second run produced `MATCH` at height 150. Heights, addresses, keys and transaction IDs will vary.
To check a different site obtain its UFVK, birthday and expected address independently, import them into
a trusted watch-only wallet, and run `python -m adal verify --help` for RPC and comparison options.

To repeat without deleting anything, stop the previous instance before starting a new one:

```bash
scripts/regtest-down.sh
R=$(mktemp -d)
export REGTEST_BLOCK_SECONDS=4
scripts/regtest-up.sh "$R"
scripts/regtest-e2e.sh "$R"
scripts/regtest-verify.sh "$R"
scripts/regtest-down.sh "$R"
```

Wait for node synchronization if the first comparison is inconclusive. API state is cached briefly.
Use `tests/test_integrity.py` to reproduce MISMATCH, INCONCLUSIVE and malformed payment rejection.

## Browser

Run on a fresh offline simulator. Use separate terminals from the project root:

```bash
.venv/bin/python -m adal demo --port 8001 --block-seconds 1
```

```bash
.venv/bin/python -m pip install -r requirements-browser.txt
.venv/bin/python -m playwright install chromium --only-shell
PYTHONPATH=. .venv/bin/python scripts/browser-check.py
```

Expected: `PASS`. Chromium renders a donation with Kazakh text, signs a vote, and pays with the
simulator. ZXing reads both screen QR images; the test compares the wallet links, verifies the signature,
checks the new totals and rejects any external browser request or server-side QR request. This is not a
compatibility test with any particular mobile wallet.
