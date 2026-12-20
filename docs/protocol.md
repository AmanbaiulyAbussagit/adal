# Adal protocol, version 1

Adal is a convention for reading one Zcash account as a public fundraiser. It needs
no smart contract, no token and no server that anyone must trust: the campaign is the
account, its Unified Full Viewing Key (UFVK) is published, and every rule below can be
re-run by anyone who imports that key.

The reference implementation is [`adal/protocol.py`](../adal/protocol.py) (grammar) and
[`adal/tally.py`](../adal/tally.py) (rules). Both are covered by the test suite.

## 1. Objects

| Object | Definition |
| --- | --- |
| Campaign | One Zcash account (a fresh wallet or a separate account). |
| Campaign key | The account's UFVK. Published on the campaign page. |
| Campaign ID (`cid`) | First 16 hex characters of `SHA-256(UFVK as ASCII)`. Binds signatures to one campaign. |
| Campaign address | Any address derived from the campaign key. Adal uses Orchard-only unified addresses. |
| Donor key | An Ed25519 key pair the donor's browser creates per campaign. A pseudonym, not a wallet key. |
| Authored transaction | A transaction that spends notes of the campaign account. Only the holder of the spending key can create one. A watch-only wallet recognises it by its nullifiers and decrypts its outputs with the outgoing viewing key. |

## 2. Messages

Every message is a ZIP 302 text memo on **one line**. Protocol tokens are printable ASCII
separated by single spaces; free text, when present, comes last and may be UTF-8. The
Applied Zcash wallet survey (November 2026) found that wallets send one line of printable
ASCII unchanged, so a wallet that mangles non-ASCII text cannot break the tokens.

| Type | Memo | Sender | Counted when |
| --- | --- | --- | --- |
| Claim | `ADAL1 C <slug>` | organizer | in an authored transaction |
| News | `ADAL1 N <text>` | organizer | in an authored transaction |
| Proposal | `ADAL1 P <pid> <close_height> <question>\|<opt1>\|<opt2>[\|...]` | organizer | in an authored transaction |
| Spend note | `ADAL1 S <pid\|-> <sha256\|-> <description>` | organizer | on an output of an authored transaction to someone else |
| Explanation | `ADAL1 E <txid> <pid\|-> <sha256\|-> <description>` | organizer | in an authored transaction |
| Donation | `ADAL1 D <pk> [message]` | donor | on an incoming payment |
| Vote | `ADAL1 V <pid> <choice> <seq> <pk> <sig>` | donor | on an incoming payment, if the signature verifies |

Field rules:

- `slug`: `[a-z0-9][a-z0-9-]{1,38}[a-z0-9]`.
- `pid`, `close_height`, `choice`, `seq`: decimal, 1 to 999 999 999, no leading zeros.
- `choice` is 1-based. A proposal has 2 to 8 options; `|` is reserved.
- `pk`: 32-byte Ed25519 public key, canonical unpadded base64url (43 characters).
- `sig`: 64-byte Ed25519 signature, canonical unpadded base64url (86 characters).
- `sha256`: 64 lowercase hex characters (hash of a receipt or invoice file), or `-`.
- `txid`: 64 lowercase hex characters.
- Control characters in free text are read as spaces. The whole memo is at most 512 bytes.

A memo that starts with `ADAL1 ` but breaks these rules is **invalid**: its payment still
counts as money, but the message is ignored.

### Vote signature

The donor signs these ASCII bytes with the donor key:

```
ADAL1 VOTE <cid> <pid> <choice> <seq>
```

The campaign ID stops a vote from being replayed into another campaign. `seq` lets a donor
change their mind: the reference client uses `max(last_seq + 1, seconds since 2026-01-01)`.

## 3. Payment requests (ZIP 321)

Donors and organizers act by paying a single-payment ZIP 321 URI from their own wallet:

```
zcash:<address>?amount=<decimal ZEC>&memo=<base64url(memo), no padding>
```

Adal never uses multiple payments, `label`, `message` or `req-` parameters: the wallet
survey found wallets that pay only the first payment or reject unknown parameters. Amounts
are never zero, because some wallets refuse zero.

- Donation: any amount to the campaign address, memo `ADAL1 D ...`.
- Vote: at least 0.0001 ZEC to the campaign address, memo `ADAL1 V ...`.
- Claim, news, proposal, explanation: 0.0001 ZEC from the campaign wallet to its own address. That is
  above the 5000-zatoshi ZIP 317 marginal fee, so the note stays spendable (see the balance check).
- Spend: the payment itself, from the campaign wallet to the recipient, memo `ADAL1 S ...`.

## 4. Rules (what `tally()` computes)

1. Read the account history (every output the account received, every output it sent).
   Drop expired sends. Group outputs by transaction, in block order.
2. **Authored transactions.** Receive entries are the organizer's own outputs (a send entry
   with the same amount and memo is their twin and is not a spend). Their memos may carry
   claims, news, proposals and explanations. Every other send entry is a **spend**. The fee
   of an authored transaction counts once.
3. **Other transactions** are donations. Every incoming output adds to *raised*. A `D` memo
   credits its amount to the donor key. A `V` memo with a valid signature credits its amount
   to the key and records a vote; with an invalid signature it is an anonymous donation.
   Organizer message types received from outside are ignored ("spoofed").
4. **Spends.** A spend with an `S` memo is *explained*. A spend without one is *unexplained*
   until an authored `E` memo names its txid. A spend whose memo the node has not fetched yet
   is *checking*, never flagged.
5. **Balance check.** `expected = raised − spent − fees`. When nothing is unmined and every
   memo is loaded, compare `expected − dust` with the wallet's total balance, where `dust` is
   the value of every mined incoming or self-sent output worth no more than 5000 zatoshis (the
   ZIP 317 marginal fee). zecd, like librustzcash, leaves such notes out of its balances because
   spending one costs more than it is worth, and never selects them. If the balance is lower, the
   difference is a **hidden outflow**: money left without a readable output (for example a send
   built without the outgoing viewing key). This rule was found and checked on a real regtest
   chain: without it, anyone could send an honest campaign one zatoshi and trigger a false alarm.
6. **Proposals.** The first proposal with a given `pid` wins; later ones are duplicates. A
   vote counts if it is mined at or after the proposal's height and at or before
   `close_height`, and its choice exists. For each donor key the vote with the highest `seq`
   counts (on a tie, the earliest). Its weight is everything that key donated at or before
   `close_height`. A proposal is closed once the scanned height reaches `close_height`.
7. **Claim.** A campaign page is *verified* when an authored `C` memo names its slug.

Weights are linear in money on purpose. Square-root weighting would reward splitting one
donation over many keys, and donor keys are free to create.

**Weight follows the key named in the memo, not the person who paid.** A `D` tag is not
signed, so any payer can name any key, and rule 3 credits the amount to that key. A copy of
someone's valid `V` memo, which every viewing-key holder can read, also credits its amount to
that key (the vote itself does not change: same `seq`, and the earliest counts). So weight can
be given away, delegated or bought: a buyer pays and names the seller's key, or the seller hands
over the browser key. Signing the tag would not help. A signature over campaign and key is the
same in every payment and public in the memo, so anyone could copy it. A one-time signed tag
would stop strangers adding weight to a key, but not a sale: the key holder can still sign tags
for whoever pays, or give the key away. Adding weight to someone else's key also buys nothing
that the same money under one's own key would not. Adal therefore counts the money behind each
key and does not try to say who paid it.

## 5. Donation proofs (selective disclosure)

A donor can share evidence of control of a key tagged in a donation. Tokens are transferable and not proof of payer identity. The browser signs with the
donor key:

```
ADAL1 PROOF <cid> <txid> <zat>
```

and hands out the token `adalproof1.<cid>.<txid>.<zat>.<pk>.<sig>` (base64url key and signature). A
verifier checks the signature and that the campaign's history holds a mined donation in `txid` of `zat`
zatoshis tagged with `pk` (`/proof` page, `/api/proof?t=...`). The proof binds the campaign, the
transaction and the amount, so it cannot be moved to another donation. It reveals no name and no wallet,
but it links every donation and vote made with the same key in that campaign.

## 6. Test vectors

Ed25519 seed `000102…1f` (bytes 0 to 31), UFVK string `uview1example`:

```
cid   900bdb46d1afc22f
pk    A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg
sign  "ADAL1 VOTE 900bdb46d1afc22f 1 2 1"
vote  ADAL1 V 1 2 1 A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg wH8l_x6AiEMwCilYG81DE8bnl3FoTEohx6T2wTw35Q5_71WAM3dhX3QSC8mJbjWdTtP0WYPOoXidIAdjYXKzBw
```

ZIP 321 memo encoding, from the ZIP's own example: memo `This is a simple memo.` encodes
as `VGhpcyBpcyBhIHNpbXBsZSBtZW1vLg`.
