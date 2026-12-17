# Threat model

Adal's claim is narrow: **who gave stays private; how much came in, where it went and what
donors decided can be checked by anyone.** This page lists who could attack that claim,
what stops them, and what does not.

## What enforces what

| Guarantee | Enforced by |
| --- | --- |
| Donor identity and address are hidden | Zcash shielded protocol (Orchard) |
| Only the organizer can spend or publish organizer messages | Zcash: spending needs the spending key; Adal counts organizer messages only in transactions that spend the campaign's notes |
| A viewing key cannot spend | Zcash key hierarchy |
| History cannot be rewritten | Zcash consensus |
| Votes cannot be forged, altered or replayed into another campaign | Ed25519 signatures over `cid`, `pid`, `choice`, `seq`; checked by every verifier |
| Hidden withdrawals are noticed | Adal balance check (`raised − spent − fees` against the wallet balance) |
| Every number on the page is reproducible | Published UFVK + open protocol + `adal verify --compare` |
| Money bought what the memo says | **Nobody.** A receipt hash in the memo lets the organizer prove a document later |
| The organizer follows the vote | **Nobody.** Whether they did is public |

## Attackers

### A dishonest organizer

| Attack | Result |
| --- | --- |
| Spend without explaining | The spend is marked "not explained" in red, with amount and recipient address. |
| Spend with a send that hides its outputs (no OVK) | The spend leaves no history entry, but the balance drops: the page shows a **hidden outflow** with the amount. |
| Explain a spend afterwards | Allowed (`E` memo), but the delay is shown next to the spend. |
| Rewrite an old explanation or proposal | Impossible: the first message counts; later duplicates are flagged. |
| Close or change a vote early | The close height is inside the signed-by-spending proposal transaction and cannot change. |
| Vote for themselves by donating from another wallet | **Not prevented.** The money is real while it is in the campaign; a large donation followed by a large spend is visible to everyone. Votes are advisory. |
| Pretend to be a known foundation | "Verified organizer" proves control of the wallet, not identity. The page says so. |
| Use an old personal wallet | Its whole history becomes public with the UFVK. The creation form warns to use a fresh wallet; the birthday limits what the server scans. |

### A dishonest donor or outsider

| Attack | Result |
| --- | --- |
| Send a memo that looks like a proposal, claim or spend note | Ignored and counted as "spoofed": only authored transactions carry organizer messages. |
| Forge or alter a vote | Fails signature verification; not counted. The server also refuses to build a request for a vote that does not verify. |
| Replay someone's old vote | The newest `seq` of each key wins; a replayed older vote changes nothing. |
| Claim someone else's donation with a fake proof of donation | Fails: the proof must be signed by the donor key named in that donation's memo, and it binds the campaign, transaction and amount. |
| Replay a vote from another campaign | The signature covers the campaign ID; it fails here. |
| Split one donation into many keys | No gain: weight is linear in money. |
| Inject HTML or script through a memo | All memo text is escaped by the template engine; a strict Content-Security-Policy forbids inline scripts. Tested. |
| Flood the campaign with tiny payments | Each costs a network fee and adds to the campaign. |
| Send one zatoshi to make an honest campaign look like it hides money | Fails: notes worth no more than the marginal fee are left out of both the wallet balance and the expected balance (found on a real regtest chain, covered by tests). |

### A dishonest or compromised Adal server

| Attack | Result |
| --- | --- |
| Show wrong totals or hide a spend | Anyone can import the UFVK into their own zecd or wallet; `adal verify --compare <page JSON>` reports MISMATCH. |
| Steal funds | Impossible: the public server holds viewing keys only. Spending keys stay in the organizer's wallet. |
| Swap the donation address | Detected, not prevented: payments to a swapped address never appear in a tally computed from the UFVK, so `adal verify --compare` reports a mismatch and the donor does not see their gift arrive. The Verify tab shows the campaign address for comparison in any wallet that imports the UFVK. |
| Log visitors' IP addresses | Possible for any website. Run your own instance or use Tor. The exchange rate is fetched by the server, so visitors' browsers never contact a price API. |

### A network observer or chain analyst

- Shielded payments reveal neither sender nor receiver.
- With the public UFVK, amounts and times of donations are public. A donation of an unusual
  amount right after a withdrawal from an exchange can point to a person. Round amounts
  and paying from a shielded balance help.
- A donor key links one donor's donations and votes within one campaign (a pseudonym). The
  browser creates a new key for each campaign, so campaigns cannot be linked by key.

## Known gaps

- Votes are public by design (verifiable tally). Secret ballots need a different protocol,
  such as the Zcash Shielded Voting Protocol.
- The donor key lives in browser storage. If it is lost, the donation stays valid but the
  donor cannot vote. The page offers a backup file.
- WebCrypto needs a secure context (HTTPS or localhost).
